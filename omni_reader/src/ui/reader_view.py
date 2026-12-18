"""OmniReader Lite - 主阅读区

核心功能：
- PDF：连续滚动显示，所有页面垂直拼接，裁边后无缝衔接
- 翻页 = 滚动一个整屏（EPUB/TXT 与 PDF 文字版按整行、PDF 扫描版按整屏连续跨页）
- EPUB/TXT：QTextBrowser 流式显示
- 缩放模式：适合页面/适合宽度/适合内容/自定义
- 窗口 resize 自动重排
"""

import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from PyQt6.QtCore import Qt, pyqtSignal, QRectF, QUrl, QEvent, QTimer, QPointF
from PyQt6.QtGui import QPixmap, QPainter, QWheelEvent, QColor, QFont, QTextCursor, QPen
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QGraphicsView, QGraphicsScene,
    QGraphicsPixmapItem, QGraphicsRectItem, QGraphicsLineItem, QTextBrowser,
    QSizePolicy, QLabel, QMenu, QDialog,
)

from src.constants import (
    DEFAULT_FONT_FAMILY, DEFAULT_FONT_SIZE, CACHE_PRELOAD_PAGES,
    ZOOM_FIT_PAGE, ZOOM_FIT_WIDTH, ZOOM_FIT_CONTENT, ZOOM_CUSTOM,
    DEFAULT_ZOOM_MODE, DEFAULT_ZOOM_SCALE,
    CONTINUOUS_SEPARATOR_HEIGHT, THEME_LIGHT,
    DEFAULT_SCANNED_PDF_LINE_HEIGHT, HIGHLIGHT_COLORS, ANNOTATION_DEFAULT_COLOR,
)
from src.ui.styles import get_reader_background_color
from src.core.book_manager import Book, Annotation
from src.renderers.base_renderer import BaseRenderer
from src.renderers.pdf_renderer import PdfRenderer
from src.renderers.epub_renderer import EpubRenderer
from src.renderers.txt_renderer import TxtRenderer
from src.renderers.markdown_renderer import MarkdownRenderer
from src.renderers.pdf_reflow_renderer import PdfReflowRenderer
from src.core.pdf_ocr import create_tesseract_ocr
from src.ui.annotation_overlay import AnnotationOverlay
from src.ui.text_annotation_layer import TextAnnotationLayer
from src.core.annotation_store import (
    load_annotations, save_annotation, delete_annotation, update_annotation,
)
from src.ui.annotation_toolbar import CommentDialog

# 文本模式渲染器集合（QTextBrowser + 标注叠加层 + 虚拟页码）。
# 新增 Markdown 后，凡是与「EPUB/TXT 文本模式」语义一致的 isinstance 判断，
# 一律用此元组，避免散落各处逐一补充 MarkdownRenderer。
TEXT_MODE_RENDERERS = (EpubRenderer, TxtRenderer, MarkdownRenderer, PdfReflowRenderer)
# 全文一次性渲染（get_full_book_html + setHtml）的渲染器集合。
# Markdown / PDF 文字重排复用与 EPUB 完全相同的全文显示路径。
FULL_HTML_RENDERERS = (EpubRenderer, MarkdownRenderer, PdfReflowRenderer)

logger = logging.getLogger(__name__)


class ReaderView(QWidget):
    """主阅读区容器。

    PDF 使用连续滚动模式：所有页面垂直拼接在 QGraphicsScene 中，
    用户通过滚动浏览，翻页=滚动一个窗口高度。

    EPUB/TXT 使用 QTextBrowser 内置滚动。

    Signals:
        page_changed(int): 当前页码变化时发出
        text_selected(str): 文字被选中时发出
        zoom_changed(str, float): 缩放模式或比例变化时发出
    """

    page_changed = pyqtSignal(int)
    text_selected = pyqtSignal(str)
    zoom_changed = pyqtSignal(str, float)

    # 标注增删（供主窗口/面板刷新；T03 接入 AnnotationPanel）
    annotation_added = pyqtSignal(object)
    annotation_removed = pyqtSignal(str)

    # 自由滚动（滚轮/拖拽）停止后对齐 snap 的 debounce 延迟（毫秒）。
    # 每次滚动事件都会重启该定时器，只有连续滚动停止达到该时长后才触发一次对齐，
    # 滚动进行中仍实时更新遮罩、不每帧 snap，避免抖动。
    SETTLE_SNAP_DELAY_MS = 200

    # 右键「拖拽 vs 点击」判定阈值（像素位移）；小于该值视为点击（弹菜单）
    ANNOTATION_DRAG_THRESHOLD_PX = 4

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._book: Optional[Book] = None
        self._renderer: Optional[BaseRenderer] = None
        self._current_page: int = 0
        self._font_family: str = DEFAULT_FONT_FAMILY
        self._font_size: int = DEFAULT_FONT_SIZE
        self._crop_mode: str = "per_page"
        self._current_theme: str = THEME_LIGHT

        # 缩放模式
        self._zoom_mode: str = DEFAULT_ZOOM_MODE
        self._zoom_scale: float = DEFAULT_ZOOM_SCALE

        # 布局
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)

        # PDF 连续滚动显示组件
        self._graphics_view = QGraphicsView()
        self._graphics_scene = QGraphicsScene()
        self._graphics_view.setScene(self._graphics_scene)
        self._graphics_view.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self._graphics_view.setRenderHint(QPainter.RenderHint.Antialiasing)
        # 注意：不启用 SmoothPixmapTransform，因为 PDF 已按物理像素渲染
        # 启用反而会在 DPR != 1.0 时导致文字发虚
        self._graphics_view.setDragMode(QGraphicsView.DragMode.NoDrag)
        self._graphics_view.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._graphics_view.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOn
        )
        # PDF 画布背景跟随主题：不再硬编码灰色。旧实现用 per-widget setStyleSheet
        # 硬编码 #808080，会覆盖全局 QSS 中已主题化的 QGraphicsView 规则，导致
        # 深色/护眼主题下画布仍是灰色、与已主题化的 PDF 底部遮罩出现色差 bar
        # （INC-12）。改为由 _apply_graphics_view_theme_background 依据当前主题
        # 显式设置，确保画布与底部半行遮罩取同一套颜色（无缝衔接）。
        self._apply_graphics_view_theme_background(self._current_theme)
        self._graphics_view.hide()
        self._layout.addWidget(self._graphics_view)

        # EPUB/TXT 显示组件
        self._text_browser = QTextBrowser()
        self._text_browser.setOpenExternalLinks(False)
        self._text_browser.setOpenLinks(False)
        self._text_browser.hide()
        self._layout.addWidget(self._text_browser)

        # EPUB/TXT 底部半行遮罩（跟随主题背景色，与 PDF 模式体验一致）
        self._text_mask_widget = QLabel(self._text_browser)
        self._text_mask_widget.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents
        )
        self._text_mask_widget.hide()

        # PDF 页面布局数据：每页的 y 偏移和高度
        self._page_layouts: list[dict] = []  # [{"y": int, "height": int}, ...]
        # 已渲染的 pixmap items
        self._rendered_pages: dict[int, QGraphicsPixmapItem] = {}
        self._render_width: int = 0
        # 扫描件文字加深强度（0=关闭，100=完全拉伸）；跨书保持当前选择
        self._pdf_enhance_strength: int = 0
        # PDF 文字流式重排开关（P0 MVP，路线 A：重排模式只读）
        self._pdf_reflow_enabled: bool = False

        # PDF 按整行翻页：场景坐标行表 (line_top_scene, line_bottom_scene)
        self._pdf_lines: list[tuple[int, int]] = []
        # 行表已覆盖的页区间 [first_page, last_page]（含两端，闭区间）。
        # _pdf_lines 是"可见页 ± _LINE_BUFFER_PAGES"的按需窗口而非全书（INC-14），
        # 只有这个区间内的页才能区分"扫描页"与"尚未提取文字行的页"（INC-24）。
        # None = 区间未知（例如外部直接给 _pdf_lines 赋值的测试），此时相关判定
        # 退化为"首行所在页 / 末页"的保守行为。
        self._pdf_lines_page_range: Optional[tuple[int, int]] = None
        # 底部半行遮罩图元（懒创建，scene.clear() 后置 None 重建）。
        # INC-18：视口跨页时可能需要两段不相交的遮罩（文字页段 + 扫描页段），
        # 故有主/次两个图元。
        self._pdf_mask_item: Optional[QGraphicsRectItem] = None
        self._pdf_mask_item2: Optional[QGraphicsRectItem] = None
        # 扫描版/无文字 PDF：按页缓存"由已渲染图像反推的真实行距"（场景像素）
        self._scanned_line_h_cache: dict[int, int] = {}

        # 自由滚动（滚轮/拖拽）停止后的对齐 snap 状态
        self._settle_timer: Optional[QTimer] = None
        # settle 自身触发滚动时置位，避免在 scroll_proxy / 文本滚动回调中重复排程
        self._settling_snap: bool = False

        # EPUB/TXT 连接滚动信号，用于更新进度
        self._text_browser.verticalScrollBar().valueChanged.connect(
            self._on_text_scroll_changed
        )

        # EPUB 视觉行表缓存（文档坐标 (top, bottom) 升序）+ 其失效键。
        # 必须只通过 _text_visual_lines() 访问，切勿在滚动回调里调用
        # cursorForPosition()——那会触发 Qt 重入并让进程直接崩溃（无 traceback）。
        self._text_lines_cache: Optional[list] = None
        self._text_lines_cache_key: Optional[tuple] = None

        # 安装导航键事件过滤器：拦截 QTextBrowser / QGraphicsView 原生消费的
        # PageDown/PageUp/Home/End/Space，统一路由到 handle_key_navigation，
        # 保证所有翻页路径（含行对齐 / PDF overlap）行为一致。
        self._install_nav_event_filter()

        # 标注功能状态（T01/T02）
        self._annotation_mode: bool = False
        self._annotation_tool: str = "underline"   # "underline" | "highlight"
        self._annotation_color: str = "black"       # HIGHLIGHT_COLORS 键名（划线默认黑色）
        self._annotation_overlay: AnnotationOverlay = AnnotationOverlay(self)
        self._annotation_drag: Optional[dict] = None  # 临时拖拽状态

        # 文本模式（EPUB/TXT）标注透明叠加层：覆盖在 _text_browser 之上，
        # 复用同一套数据模型 / 存储 / 面板 / 导出（T05）。默认隐藏 + 透明穿透。
        self._text_annotation_layer: TextAnnotationLayer = TextAnnotationLayer(
            self, self._text_browser
        )

    # ============================================================
    # 公共接口
    # ============================================================

    def open_book(self, book: Book, initial_page: int = 0) -> None:
        """打开书籍并显示。"""
        # INC-26：切书前取消尚未触发的 settle-snap 防抖，避免旧定时器对新书误吸附
        self._cancel_pending_settle_snap()
        self._book = book

        if book.format == "pdf":
            if self._pdf_reflow_enabled:
                self._renderer = PdfReflowRenderer(self, ocr_fn=create_tesseract_ocr())
                self._show_text_mode()
            else:
                self._renderer = PdfRenderer(self)
                self._show_pdf_mode()
        elif book.format == "epub":
            self._renderer = EpubRenderer(self)
            self._show_text_mode()
        elif book.format == "txt":
            self._renderer = TxtRenderer(self)
            self._show_text_mode()
        elif book.format == "md":
            self._renderer = MarkdownRenderer(self)
            self._show_text_mode()
        else:
            self._show_unsupported_format()
            return

        if isinstance(self._renderer, PdfReflowRenderer):
            self._renderer.ocr_progress.connect(self._on_ocr_progress)
            self._renderer.ocr_finished.connect(self._on_ocr_finished)

        self._renderer.load(book.file_path)

        # Markdown / PDF 重排主题色写入全文 HTML，需在构建时应用当前主题
        if isinstance(self._renderer, (MarkdownRenderer, PdfReflowRenderer)):
            self._renderer.set_theme(self._current_theme)

        if isinstance(self._renderer, TEXT_MODE_RENDERERS):
            self._renderer.set_font(self._font_family, self._font_size)

        if isinstance(self._renderer, PdfRenderer):
            self._renderer.crop_completed.connect(self._on_crop_completed)
            # 跨书保持用户的"扫描件加深"选择
            self._renderer.set_enhance_strength(self._pdf_enhance_strength)

        self._current_page = initial_page

        if isinstance(self._renderer, PdfRenderer):
            self._layout_pdf_pages()
            # 滚动到初始页面
            self._scroll_to_page(initial_page)
        elif isinstance(self._renderer, FULL_HTML_RENDERERS):
            # EPUB / Markdown：一次性加载全文到 QTextBrowser，实现连续阅读
            self._display_epub_full()
            # 文本模式：重建标注叠加层（从存储加载本书标注）
            self._text_annotation_layer.rebuild()
        else:
            self._display_current_page()
            # 文本模式：重建标注叠加层（从存储加载本书标注）
            self._text_annotation_layer.rebuild()

    def _on_ocr_progress(self, done: int, total: int) -> None:
        """扫描页 OCR 进度：状态栏提示，关键批次顺带刷新重排 HTML。"""
        window = self.window()
        statusbar = getattr(window, "statusBar", None)
        if callable(statusbar):
            try:
                statusbar().showMessage(f"正在识别 {done}/{total} 页…")
            except Exception:  # noqa: BLE001 - 进度提示失败不影响阅读
                pass
        if done == total or done % 10 == 0:
            self._display_epub_full()

    def _on_ocr_finished(self) -> None:
        """全书 OCR 完成：清理状态栏并做最终刷新。"""
        window = self.window()
        statusbar = getattr(window, "statusBar", None)
        if callable(statusbar):
            try:
                statusbar().clearMessage()
            except Exception:  # noqa: BLE001
                pass
        self._display_epub_full()
    def close_book(self) -> None:
        """关闭当前书籍。"""
        # INC-26：关书前取消尚未触发的 settle-snap 防抖（书已清空，定时器不得再触发）
        self._cancel_pending_settle_snap()
        if self._renderer:
            self._renderer.close()
            self._renderer = None
        self._book = None
        self._current_page = 0
        self._page_layouts = []
        self._rendered_pages = {}
        self._scanned_line_h_cache = {}
        self._pdf_lines = []
        self._pdf_lines_page_range = None
        # 先清空标注叠加层（移除其图元引用，避免 scene.clear() 后悬空）
        self._annotation_overlay.clear()
        # 文本模式标注叠加层一并清空（T05）
        self._text_annotation_layer.clear()
        self._graphics_scene.clear()
        # scene.clear() 销毁了遮罩图元，置空避免悬空引用
        self._pdf_mask_item = None
        self._pdf_mask_item2 = None
        self._text_browser.clear()
        self._graphics_view.hide()
        self._text_browser.hide()
        self._text_mask_widget.hide()

    def get_current_page(self) -> int:
        """获取当前页码。

        EPUB/TXT 模式：基于滚动位置计算虚拟页码（把全书视为 100 页）。
        PDF 模式：返回实际页码。
        """
        if isinstance(self._renderer, TEXT_MODE_RENDERERS):
            return self._get_text_virtual_page()
        return self._current_page

    def get_page_count(self) -> int:
        """获取总页数。

        EPUB/TXT 模式：虚拟总页数固定为 100（百分比形式）。
        PDF 模式：返回实际页数。
        """
        if isinstance(self._renderer, TEXT_MODE_RENDERERS):
            return 100
        if self._renderer:
            return self._renderer.get_page_count()
        return 0

    def _get_text_virtual_page(self) -> int:
        """EPUB/TXT 模式：根据滚动位置返回虚拟页码（0-99）。"""
        vbar = self._text_browser.verticalScrollBar()
        max_val = vbar.maximum()
        if max_val <= 0:
            return 0
        ratio = vbar.value() / max_val
        return min(int(ratio * 100), 99)

    def get_scroll_position(self) -> float:
        """获取当前滚动位置（0.0-1.0）。"""
        if isinstance(self._renderer, TEXT_MODE_RENDERERS):
            vbar = self._text_browser.verticalScrollBar()
            max_val = vbar.maximum()
            if max_val <= 0:
                return 0.0
            return vbar.value() / max_val
        if self._renderer is None:
            return 0.0
        total = self._renderer.get_page_count()
        if total <= 0:
            return 0.0
        return self._current_page / total

    def get_renderer(self) -> Optional[BaseRenderer]:
        """获取当前渲染器。"""
        return self._renderer

    def _pdf_anchor_page_index(self, top: int) -> int:
        """返回滚动位置 top 处（视口顶部）所对应的 PDF 页索引。

        即最后一个满足 layout['y'] <= top 的页；若 top 落在页间隔里，
        仍返回间隔上方的那一页（其顶 <= top）。
        """
        if not self._page_layouts:
            return 0
        idx = 0
        for i, lay in enumerate(self._page_layouts):
            if lay["y"] <= top:
                idx = i
            else:
                break
        return idx

    # ============================================================
    # 标注：坐标换算辅助（设计 §5.2，沿用 _pdf_anchor_page_index 数学）
    # ============================================================

    def _page_at_scene_y(self, scene_y: float) -> int:
        """返回场景 y 坐标所在的 PDF 页索引（复用 _pdf_anchor_page_index 逻辑）。"""
        if not self._page_layouts:
            return 0
        idx = 0
        for i, lay in enumerate(self._page_layouts):
            if lay["y"] <= scene_y:
                idx = i
            else:
                break
        return idx

    def _normalized_for(self, scene_pos: QPointF, page: int) -> tuple[float, float]:
        """场景坐标 -> 归一化坐标（相对裁边内容区 [0,1]），并 clamp 到 [0,1]。"""
        lay = self._page_layouts[page]
        render_width = self._render_width if self._render_width > 0 else 1
        height = lay["height"] if lay["height"] > 0 else 1
        nx = max(0.0, min(1.0, scene_pos.x() / render_width))
        ny = max(0.0, min(1.0, (scene_pos.y() - lay["y"]) / height))
        return (nx, ny)

    def _scene_coords_for(
        self, rect, page
    ) -> tuple[float, float, float, float]:
        """归一化坐标 (x0,y0,x1,y1) -> 场景像素坐标，供叠加层渲染。"""
        lay = self._page_layouts[page]
        x0 = rect[0] * self._render_width
        y0 = lay["y"] + rect[1] * lay["height"]
        x1 = rect[2] * self._render_width
        y1 = lay["y"] + rect[3] * lay["height"]
        return (x0, y0, x1, y1)

    # ============================================================
    # 标注：拖拽手势 / 右键菜单（设计 §4）
    # ============================================================

    def set_annotation_mode(self, on: bool) -> None:
        """进入/退出标注模式。"""
        self._annotation_mode = on
        if not on:
            self._annotation_overlay.hide_end_button()
            self._annotation_drag = None
        self._graphics_view.setCursor(
            Qt.CursorShape.CrossCursor if on else Qt.CursorShape.ArrowCursor
        )
        # 文本模式叠加层：进入/退出同步激活（内部对非文本模式/无书安全 no-op）
        self._text_annotation_layer.set_active(on)

    def set_annotation_tool(self, tool: str) -> None:
        """设置当前标注工具（"underline" | "highlight"）。

        同时把当前颜色复位为该工具的默认色（划线=黑、高亮=黄），
        避免上一工具的颜色残留到新工具上。
        """
        self._annotation_tool = tool
        self._annotation_color = ANNOTATION_DEFAULT_COLOR.get(tool, "black")

    def set_annotation_color(self, color: str) -> None:
        """设置当前高亮颜色键名（HIGHLIGHT_COLORS 的键）。"""
        self._annotation_color = color

    def _handle_annotation_mouse_press(self, event) -> bool:
        """鼠标按下：记录起点（左键仅标注模式内；右键始终作为画线快捷通道）。"""
        if event.button() not in (
            Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton
        ):
            return False
        # 左键仅在标注模式内处理；右键始终处理（含后续 drag/click 区分）
        if event.button() == Qt.MouseButton.LeftButton and not self._annotation_mode:
            return False

        scene_pos = self._graphics_view.mapToScene(event.position().toPoint())
        self._annotation_drag = {
            "button": event.button(),
            "start_scene": scene_pos,
            "start_global": event.globalPosition().toPoint(),
            "preview_item": None,
            "page": self._page_at_scene_y(scene_pos.y()),
        }
        return True

    def _handle_annotation_mouse_move(self, event) -> bool:
        """鼠标移动：实时预览临时线/矩形。"""
        if self._annotation_drag is None:
            return False
        if not (event.buttons() & self._annotation_drag["button"]):
            return False

        scene_pos = self._graphics_view.mapToScene(event.position().toPoint())
        start = self._annotation_drag["start_scene"]
        preview = self._annotation_drag.get("preview_item")
        if preview is not None:
            self._graphics_scene.removeItem(preview)
            preview = None

        color_hex = HIGHLIGHT_COLORS.get(
            self._annotation_color, HIGHLIGHT_COLORS["yellow"]
        )
        qcolor = QColor(color_hex)
        if self._annotation_tool == "underline":
            preview = QGraphicsLineItem(
                start.x(), start.y(), scene_pos.x(), scene_pos.y()
            )
            preview.setPen(QPen(qcolor, 3))
        else:  # highlight
            bx = min(start.x(), scene_pos.x())
            by = min(start.y(), scene_pos.y())
            bw = abs(scene_pos.x() - start.x())
            bh = abs(scene_pos.y() - start.y())
            preview = QGraphicsRectItem(bx, by, bw, bh)
            fill = QColor(qcolor)
            fill.setAlpha(120)
            preview.setBrush(fill)
            preview.setPen(QPen(qcolor, 1.5))
        preview.setZValue(AnnotationOverlay.ITEM_Z)
        self._graphics_scene.addItem(preview)
        self._annotation_drag["preview_item"] = preview
        return True

    def _handle_annotation_mouse_release(self, event) -> bool:
        """鼠标释放：提交标注（拖拽）或弹出右键菜单（点击）。"""
        if self._annotation_drag is None:
            return False
        drag = self._annotation_drag
        self._annotation_drag = None

        start_global = drag["start_global"]
        start = drag["start_scene"]
        preview = drag.get("preview_item")
        if preview is not None:
            self._graphics_scene.removeItem(preview)
            preview = None

        scene_pos = self._graphics_view.mapToScene(event.position().toPoint())
        end_global = event.globalPosition().toPoint()
        dx = end_global.x() - start_global.x()
        dy = end_global.y() - start_global.y()
        displacement = (dx * dx + dy * dy) ** 0.5

        # 右键点击（位移 < 阈值）-> 判定为菜单
        if drag["button"] == Qt.MouseButton.RightButton and \
                displacement < self.ANNOTATION_DRAG_THRESHOLD_PX:
            ann_id = self._annotation_at(scene_pos)
            if ann_id is not None:
                self._show_annotation_context_menu(ann_id, end_global)
                return True
            return False  # 右键点击空白：无操作

        # 拖拽画线（左键模式内 或 右键拖拽）
        if displacement < self.ANNOTATION_DRAG_THRESHOLD_PX:
            return False  # 位移过小，视为无操作

        page = drag["page"]
        if page < 0 or page >= len(self._page_layouts) or self._book is None:
            return False

        n0 = self._normalized_for(start, page)
        n1 = self._normalized_for(scene_pos, page)
        rect = (n0[0], n0[1], n1[0], n1[1])

        ann = Annotation(
            annotation_id=uuid.uuid4().hex,
            book_id=self._book.book_id,
            annotation_type=self._annotation_tool,
            page=page,
            rect=rect,
            selected_text="",
            highlight_color=self._annotation_color,
            comment="",
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        save_annotation(ann)
        self._annotation_overlay.add(ann)
        self._annotation_overlay.show_end_button(ann)
        self.annotation_added.emit(ann)
        return True

    def _annotation_at(self, scene_pos: QPointF) -> Optional[str]:
        """返回包含该场景点的标注 id（用于右键点击命中判定）。"""
        for ann_id, item in self._annotation_overlay._items.items():
            if item.contains(item.mapFromScene(scene_pos)):
                return ann_id
        return None

    def _show_annotation_context_menu(self, ann_id: str, global_pos) -> None:
        """右键菜单：删除 / 编辑笔记 / 改高亮色。"""
        menu = QMenu(self)
        delete_action = menu.addAction("删除")
        edit_action = menu.addAction("编辑笔记")
        color_menu = menu.addMenu("改高亮色")
        for color_name in HIGHLIGHT_COLORS:
            act = color_menu.addAction(color_name)
            act.setData(color_name)
            act.triggered.connect(
                lambda checked, c=color_name, aid=ann_id: (
                    self._change_annotation_color(aid, c)
                )
            )

        action = menu.exec(global_pos)
        if action is None:
            return
        if action is delete_action:
            self._delete_annotation(ann_id)
        elif action is edit_action:
            self._edit_annotation_comment(ann_id)

    def _delete_annotation(self, ann_id: str) -> None:
        """删除标注：持久化 + 移除叠加图元 + 发信号。"""
        if self._book is None:
            return
        delete_annotation(ann_id, self._book.book_id)
        self._annotation_overlay.remove(ann_id)
        # 文本模式叠加层一并移除（T05）
        self._text_annotation_layer.remove(ann_id)
        self.annotation_removed.emit(ann_id)

    def _edit_annotation_comment(self, ann_id: str) -> None:
        """编辑笔记：弹 CommentDialog -> update_annotation。"""
        if self._book is None:
            return
        ann = self._find_annotation(ann_id)
        if ann is None:
            return
        dialog = CommentDialog(self)
        dialog.set_comment(ann.comment)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            update_annotation(
                ann_id, self._book.book_id, comment=dialog.get_comment()
            )
            self._refresh_annotation_item(ann_id)

    def _change_annotation_color(self, ann_id: str, color_name: str) -> None:
        """改高亮色：update_annotation + 重绘该图元。"""
        if self._book is None:
            return
        update_annotation(ann_id, self._book.book_id, highlight_color=color_name)
        self._refresh_annotation_item(ann_id)

    def _open_comment_dialog(self, ann) -> None:
        """末端浮动按钮点击：弹 CommentDialog 编写/编辑笔记。"""
        if self._book is None:
            return
        dialog = CommentDialog(self)
        dialog.set_comment(ann.comment)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            update_annotation(
                ann.annotation_id, self._book.book_id, comment=dialog.get_comment()
            )
            self._refresh_annotation_item(ann.annotation_id)

    def _find_annotation(self, ann_id: str):
        """从存储中按 id 取出标注对象（无则 None）。"""
        if self._book is None:
            return None
        for a in load_annotations(self._book.book_id):
            if a.annotation_id == ann_id:
                return a
        return None

    def _refresh_annotation_item(self, ann_id: str) -> None:
        """重新加载某条标注并重绘其叠加图元（颜色/笔记变更后调用）。"""
        if self._book is None:
            return
        ann = self._find_annotation(ann_id)
        if ann is None:
            return
        if self._renderer is not None and isinstance(
            self._renderer, (EpubRenderer, TxtRenderer)
        ):
            # 文本模式：视觉由 TextAnnotationLayer 管理，更新内存副本并重绘
            self._text_annotation_layer.refresh_item(ann)
        else:
            # PDF 模式：刷新场景图元
            self._annotation_overlay.remove(ann_id)
            self._annotation_overlay.add(ann)

    def next_page(self) -> None:
        """翻到下一页（PDF连续模式：按整行翻页，底部半行用遮罩盖住）。

        优先使用文字行表 _pdf_lines 做行级翻页（无重叠、不丢内容）；
        行表为空（扫描版/无文字）时回退到页边界对齐。
        """
        if isinstance(self._renderer, PdfRenderer):
            if not self._page_layouts:
                return
            vbar = self._graphics_view.verticalScrollBar()
            vp = self._graphics_view.viewport().height()
            top = vbar.value()

            # ---- 行级翻页（文字版 PDF）----
            if self._current_page_has_text_lines(top):
                last_full = self._pdf_last_fully_visible_index(top, vp)
                # 目标 = 下一行（第一条未完整显示的行）的行顶
                if last_full + 1 < len(self._pdf_lines):
                    new_top = self._pdf_lines[last_full + 1][0]
                else:
                    new_top = vbar.maximum()
                # 保证前进（行比视口高时 last_full 可能是当前行，next 仍是下一行）
                if new_top <= top:
                    k = self._pdf_first_visible_line_index(top + 1)
                    new_top = (
                        self._pdf_lines[k][0]
                        if k < len(self._pdf_lines)
                        else vbar.maximum()
                    )
                # INC-24：混合文档（文字页与扫描页交替）——落点是"行表中当前页之后的
                # 下一条文字行"，而在跨页合并行表里扫描页不产生任何条目，故该落点可能
                # 直接跳到下下个文字页，中间的扫描页被整段跳过、键盘翻页永远到不了。
                # 若 top -> new_top 之间跨越了无文字页，则改为落到最先遇到的那个扫描页
                # 页顶（下一轮再从该页起走扫描版连续滚动）。
                scanned_top = self._pdf_first_textless_page_top(top, new_top)
                if scanned_top is not None and top < scanned_top < new_top:
                    new_top = scanned_top
                vbar.setValue(int(new_top))
                self._update_current_page_from_scroll()
                self._update_pdf_line_mask()
                return

            # ---- 回退：连续滚动翻页（扫描版/无文字 PDF）----
            # 无文字行可对齐，按整屏（视口高度）连续向下滚动，可跨页接续显示；
            # 不截断于页底。翻页后视口顶对齐估算行网格，确保下一页首行完整。
            new_top = min(top + vp, vbar.maximum())
            if new_top <= top:
                new_top = vbar.maximum()
            # 扫描版/无文字 PDF：对齐到估算行网格（倒退 0~1 行），首行完整
            snapped = self._snap_scanned_top_to_line(new_top)
            if snapped > top:
                new_top = snapped
            vbar.setValue(int(new_top))
            self._update_current_page_from_scroll()
            self._update_pdf_line_mask()
        elif self._renderer:
            total = self._renderer.get_page_count()
            if self._current_page < total - 1:
                self._current_page += 1
                self._display_current_page()
                self.page_changed.emit(self._current_page)

    def prev_page(self) -> None:
        """翻到上一页（PDF连续模式：按整行翻页，向后 N 行）。

        优先使用文字行表 _pdf_lines 做行级翻页（无重叠、不丢内容）；
        行表为空（扫描版/无文字）时回退到页边界对齐。
        """
        if isinstance(self._renderer, PdfRenderer):
            if not self._page_layouts:
                return
            vbar = self._graphics_view.verticalScrollBar()
            vp = self._graphics_view.viewport().height()
            top = vbar.value()

            # ---- 行级翻页（文字版 PDF）----
            if self._current_page_has_text_lines(top):
                k = self._pdf_first_visible_line_index(top)  # 视口顶所在行
                if k <= 0:
                    # 文档开头：既有行为是回到 0。混合文档下若 0 与当前位置之间还有
                    # 已加载窗口内的扫描页，则先落到最靠近当前位置的那个扫描页页顶，
                    # 否则一次 PageUp 会整段跳过它们（INC-24 的对称方向）。
                    head_top = self._pdf_last_textless_page_top(0, top)
                    vbar.setValue(int(head_top) if head_top is not None else 0)
                else:
                    last_full = self._pdf_last_fully_visible_index(top, vp)
                    n_visible = max(1, last_full - k + 1) if last_full >= k else 1
                    j = max(0, k - n_visible)
                    new_top = self._pdf_lines[j][0]
                    # INC-24 对称方向：new_top -> top 之间的扫描页不得被跳过，
                    # 落到最靠近 top 且严格小于 top 的那个扫描页页顶。
                    scanned_top = self._pdf_last_textless_page_top(new_top, top)
                    if scanned_top is not None and new_top < scanned_top < top:
                        new_top = scanned_top
                    vbar.setValue(int(new_top))
                self._update_current_page_from_scroll()
                self._update_pdf_line_mask()
                return

            # ---- 回退：连续滚动翻页（扫描版/无文字 PDF）----
            # 无文字行可对齐，按整屏（视口高度）连续向上滚动，可跨页接续。
            # 翻页后视口顶对齐估算行网格，确保上一页首行完整。
            new_top = max(top - vp, 0)
            new_top = self._snap_scanned_top_to_line(new_top)
            vbar.setValue(int(new_top))
            self._update_current_page_from_scroll()
            self._update_pdf_line_mask()
        elif self._renderer:
            if self._current_page > 0:
                self._current_page -= 1
                self._display_current_page()
                self.page_changed.emit(self._current_page)

    def go_to_page(self, page: int) -> None:
        """跳转到指定页。"""
        if self._renderer is None:
            return
        page = max(0, min(page, self._renderer.get_page_count() - 1))

        if isinstance(self._renderer, PdfRenderer):
            self._scroll_to_page(page)
        else:
            if page != self._current_page:
                self._current_page = page
                self._display_current_page()
                self.page_changed.emit(self._current_page)

    def set_font_size(self, size: int) -> None:
        """设置字号。"""
        self._font_size = size
        if self._renderer and isinstance(self._renderer, TEXT_MODE_RENDERERS):
            font = QFont(self._font_family, size)
            self._text_browser.setFont(font)
            self._text_browser.document().setDefaultFont(font)
            self._renderer.set_font(self._font_family, size)
            if isinstance(self._renderer, FULL_HTML_RENDERERS):
                # EPUB 需要重新生成全书的 HTML（CSS 中字号变了）
                self._display_epub_full()
            else:
                self._display_current_page()
            # 文本模式：字体变化后重建标注叠加层（归一化坐标重投影，T05）
            self._text_annotation_layer.rebuild()

    def set_font_family(self, family: str) -> None:
        """设置字体族。"""
        self._font_family = family
        if self._renderer and isinstance(self._renderer, TEXT_MODE_RENDERERS):
            font = QFont(family, self._font_size)
            self._text_browser.setFont(font)
            self._text_browser.document().setDefaultFont(font)
            self._renderer.set_font(family, self._font_size)
            if isinstance(self._renderer, FULL_HTML_RENDERERS):
                # EPUB 需要重新生成全书的 HTML（CSS 中字体族变了）
                self._display_epub_full()
            else:
                self._display_current_page()
            # 文本模式：字体变化后重建标注叠加层（归一化坐标重投影，T05）
            self._text_annotation_layer.rebuild()

    def set_crop_mode(self, mode: str) -> None:
        """设置裁边模式。

        注意：不在此处直接调用 _layout_pdf_pages()。PdfRenderer.set_crop_mode
        会同步 emit crop_completed，经 _on_crop_completed 统一完成重布局与滚动
        位置恢复，避免重复布局（大 PDF 切裁边模式卡顿，INC-10）。
        """
        self._crop_mode = mode
        if self._renderer and isinstance(self._renderer, PdfRenderer):
            self._renderer.set_crop_mode(mode)

    def set_pdf_enhance_strength(self, strength: int) -> None:
        """设置扫描件文字加深强度（0=关闭，100=最强）并即时重渲可见页。

        强度变化只需重渲位图，不改变页面布局/滚动位置，因此不走
        ``_layout_pdf_pages`` 的重布局路径。
        """
        value = max(0, min(100, int(strength)))
        self._pdf_enhance_strength = value
        if not isinstance(self._renderer, PdfRenderer):
            return
        self._renderer.set_enhance_strength(value)
        # 丢弃已渲染页（其位图来自旧强度），随后按当前视口重渲
        for item in self._rendered_pages.values():
            self._graphics_scene.removeItem(item)
        self._rendered_pages.clear()
        self._render_visible_pages()

    def get_pdf_enhance_strength(self) -> int:
        """当前扫描件文字加深强度（0~100）。"""
        return self._pdf_enhance_strength

    def set_theme(self, theme: str) -> None:
        """设置当前主题，并刷新底部半行遮罩以跟随主题背景色。

        PDF 画布背景与底部半行遮罩均依据主题动态取色（同一套颜色源），
        确保切换主题即时生效、二者无色差 bar（INC-12）。
        """
        self._current_theme = theme
        # PDF 画布背景同步跟随主题（与底部半行遮罩取同一套颜色）
        self._apply_graphics_view_theme_background(theme)
        if isinstance(self._renderer, (MarkdownRenderer, PdfReflowRenderer)):
            # Markdown / PDF 重排主题色已写入全文 HTML，需重新生成并刷新
            self._renderer.set_theme(theme)
            self._display_epub_full()
        elif isinstance(self._renderer, TEXT_MODE_RENDERERS):
            self._update_text_line_mask()
        else:
            self._update_pdf_line_mask()

    def set_pdf_reflow(self, enabled: bool) -> None:
        """切换 PDF 文字流式重排（手动开关），保留当前阅读位置。

        重排模式复用 QTextBrowser 全文管线（路线 A：只读）；关闭时恢复
        PdfRenderer 的原版分页显示。未打开书籍时只更新开关状态。
        """
        self._pdf_reflow_enabled = bool(enabled)
        book = self._book
        if book is None or book.format != "pdf" or self._renderer is None:
            return

        current = self.get_current_page()
        # 从重排模式（虚拟百分比页码）切回原版分页时，按比例映射回真实页。
        if isinstance(self._renderer, PdfReflowRenderer):
            total = max(self._renderer.get_page_count(), 1)
            current = max(0, min(int(current / 100 * total), total - 1))

        old_renderer = self._renderer
        old_renderer.close()
        self.open_book(book, initial_page=current)

        if isinstance(self._renderer, PdfReflowRenderer):
            self.set_theme(self._current_theme)

    def _apply_graphics_view_theme_background(self, theme: str) -> None:
        """设置 PDF 画布（QGraphicsView）背景色，跟随主题并与 PDF 底部半行
        遮罩取同一套颜色（get_reader_background_color(theme, for_text=False)）。

        旧实现用 per-widget setStyleSheet 硬编码 #808080，会覆盖全局 QSS 中已
        主题化的 QGraphicsView 规则，导致深色/护眼主题下画布仍为灰色、与已主题化
        的 PDF 底部遮罩出现色差 bar（INC-12）。此处改为依据主题动态设置，确保：
        1. 画布背景与 PDF 底部遮罩完全一致（同一取色源），无色差 bar；
        2. 切换主题时即时生效，不依赖全局 QSS 重应用时机。
        """
        color = get_reader_background_color(theme, for_text=False)
        self._graphics_view.setStyleSheet(
            f"QGraphicsView {{ background-color: {color.name()}; }}"
        )

    def handle_key_navigation(self, key) -> bool:
        """处理键盘导航（由 MainWindow / 事件过滤器调用）。

        快捷键映射（v1.6 起调整）：
        - 左 / 右箭头：向前 / 向后翻页（替代原上 / 下箭头）
        - 上 / 下箭头：在当前位置按『行间距高度』向上 / 向下移动一行
        - Space / PageDown / PageUp：保留为整页翻动（PDF 连续滚动、EPUB 整屏、
          TXT 上下页）
        - Home / End：跳到首页 / 末页

        PDF 模式：左右箭头走 next_page/prev_page（按整行翻页）；上下箭头走
        _scroll_by_line 按行间距精确滚动一行。
        EPUB/TXT 模式：左右箭头走整页翻动（EPUB 连续滚动一屏 / TXT 上下页）；
        上下箭头走 _scroll_by_line 逐行移动。
        """
        if self._renderer is None or self._book is None:
            return False

        is_text_mode = isinstance(self._renderer, TEXT_MODE_RENDERERS)

        if not is_text_mode:
            # ---------- PDF 模式 ----------
            # 左右箭头 = 翻页（替代原上下箭头）；上下箭头 = 按行间距上下移一行
            if key in (Qt.Key.Key_Space, Qt.Key.Key_PageDown, Qt.Key.Key_Right):
                self.next_page()
                return True
            elif key in (Qt.Key.Key_PageUp, Qt.Key.Key_Left):
                self.prev_page()
                return True
            elif key == Qt.Key.Key_Down:
                self._scroll_by_line(1)
                return True
            elif key == Qt.Key.Key_Up:
                self._scroll_by_line(-1)
                return True
            elif key == Qt.Key.Key_Home:
                self.go_to_page(0)
                return True
            elif key == Qt.Key.Key_End:
                self.go_to_page(self.get_page_count() - 1)
                return True
            return False

        # ---------- EPUB / TXT 模式 ----------
        # 左右箭头 = 整页翻动；上下箭头 = 逐行移动
        if key == Qt.Key.Key_Right:
            self._text_page_nav(1)
            return True
        elif key == Qt.Key.Key_Left:
            self._text_page_nav(-1)
            return True
        elif key == Qt.Key.Key_Down:
            self._scroll_by_line(1)
            return True
        elif key == Qt.Key.Key_Up:
            self._scroll_by_line(-1)
            return True

        vbar = self._text_browser.verticalScrollBar()
        is_forward = key in (Qt.Key.Key_Space, Qt.Key.Key_PageDown)
        is_backward = key in (Qt.Key.Key_PageUp,)

        if not is_forward and not is_backward:
            if key == Qt.Key.Key_Home:
                vbar.setValue(0)
                return True
            elif key == Qt.Key.Key_End:
                vbar.setValue(vbar.maximum())
                return True
            return False

        # EPUB 整页翻动：与左右箭头同一套精确逻辑（含"行高于视口"保护）。
        # 原简单路径用 _snap_scroll_to_line 把视口顶对齐行顶，遇到高于视口的大图
        # 时会把刚向下滚的位移又吸回图顶，导致 Space/PageDown "翻不动"。
        # TXT 为单页切换，保留原逐行 step 行为；EPUB 统一走精确路径。
        if isinstance(self._renderer, TxtRenderer):
            line_h = self._text_line_height()
            vp_h = self._text_browser.viewport().height()
            lines_per_page = max(1, int(vp_h / line_h))
            step = lines_per_page * line_h
            if is_forward:
                vbar.setValue(vbar.value() + step)
                self._snap_scroll_to_line()
            else:
                vbar.setValue(vbar.value() - step)
                self._snap_scroll_to_line()
            return True
        self._scroll_text_by_viewport(1 if is_forward else -1)
        return True

    def _text_page_nav(self, direction: int) -> None:
        """EPUB/TXT 模式『整页翻动』（左右箭头触发）。

        direction: +1 = 向前（下一页/向下一屏），-1 = 向后（上一页/向上一屏）。
        - TXT 为单页显示，翻动 = 切换上一页/下一页（next_page/prev_page）；
        - EPUB 为连续全文显示，翻动 = 按整屏连续滚动并对齐行顶。
        """
        if isinstance(self._renderer, TxtRenderer):
            if direction > 0:
                self.next_page()
            else:
                self.prev_page()
            return
        # EPUB：连续滚动一屏
        self._scroll_text_by_viewport(direction)

    def _scroll_text_by_viewport(self, direction: int) -> None:
        """EPUB 连续模式：按**真实视觉行**精确翻页（不倒退、与上一屏零重叠）。

        与文字版 PDF 同一套思路：
        - 前进：视口顶对齐到『第一条未完整显示的行』的行顶。当前视口底部那
          条被切断的行，正好成为下一屏的首行并完整显示，其余残留由底部遮罩
          盖住。**不再**先冲过头再 snap 倒退，因此不会与上一屏重叠。
        - 后退：向上退『当前视口完整显示的行数』行并落在该行行顶，使新视口
          底部恰好接在旧视口顶部。

        取不到真实行信息时（无布局 / 行对象缺失 / 图片块等）自动回退到旧的
        『整屏滚动 + snap 对齐』，保证不劣化。
        """
        vbar = self._text_browser.verticalScrollBar()
        vp = self._text_browser.viewport().height()
        v = vbar.value()

        if direction > 0:
            target = self._text_precise_forward_top(v, vp)
        else:
            target = self._text_precise_backward_top(v, vp)

        if target is None:
            # 回退：整屏滚动 + snap 对齐（旧行为）
            line_h = self._text_line_height()
            n = max(1, int(vp / max(1, line_h)))
            vbar.setValue(v + direction * n * line_h)
            self._snap_scroll_to_line()
            return

        target = int(max(0, min(vbar.maximum(), target)))
        if target == v:
            return
        # 翻页本身已精确对齐到行顶，跳过 settle 的再次对齐（避免重复排程）
        self._settling_snap = True
        try:
            vbar.setValue(target)
        finally:
            self._settling_snap = False
        self._update_text_line_mask()

    # ============================================================
    # EPUB 精确翻页：视觉行表查询辅助
    #
    # 全部基于 QTextDocument 的**只读布局查询**，绝不使用
    # cursorForPosition()——后者若在滚动回调（valueChanged）中调用会触发
    # Qt 重入，导致进程直接崩溃（无 Python traceback）。视口坐标与文档坐标
    # 的换算只是简单加法（doc_y = v + offset），不需要控件参与。
    # ============================================================

    def _text_visual_lines(self) -> list:
        """返回全部视觉行的 (top, bottom)（文档坐标，升序），带缓存。

        缓存键含文档 revision 与文本宽度：内容或布局宽度变化时自动重建。

        Returns:
            [(top, bottom), ...]；无文档 / 无布局时返回空列表
        """
        doc = self._text_browser.document()
        if doc is None:
            return []
        layout = doc.documentLayout()
        if layout is None:
            return []
        key = (
            id(doc),
            doc.revision(),
            round(float(doc.textWidth()), 1),
            self._text_browser.viewport().width(),
        )
        if self._text_lines_cache_key == key and self._text_lines_cache is not None:
            return self._text_lines_cache

        rows: list = []
        block = doc.begin()
        while block.isValid():
            bl = block.layout()
            r = layout.blockBoundingRect(block)
            if bl is not None:
                for i in range(bl.lineCount()):
                    ln = bl.lineAt(i)
                    y = r.top() + ln.y()
                    rows.append((y, y + ln.height()))
            block = block.next()
        rows.sort()
        self._text_lines_cache = rows
        self._text_lines_cache_key = key
        return rows

    @staticmethod
    def _text_line_index_at(rows: list, doc_y: float) -> int:
        """返回最后一个 top <= doc_y 的视觉行索引；空表 / 越界返回 -1。"""
        lo, hi, idx = 0, len(rows) - 1, -1
        while lo <= hi:
            mid = (lo + hi) // 2
            if rows[mid][0] <= doc_y:
                idx = mid
                lo = mid + 1
            else:
                hi = mid - 1
        return idx

    def _text_precise_forward_top(self, v: int, vp: int) -> Optional[float]:
        """前进：返回『第一条未完整显示的行』的行顶（文档坐标），失败返回 None。"""
        rows = self._text_visual_lines()
        if not rows or vp <= 0:
            return None
        view_bottom = v + vp
        idx = self._text_line_index_at(rows, view_bottom)
        if idx < 0:
            return None
        top, bottom = rows[idx]
        if bottom <= view_bottom + 0.5:
            # 该行完整可见 -> 目标 = 它的下一行行顶
            if idx + 1 >= len(rows):
                return None  # 已是最后一行：交给调用方回退
            return rows[idx + 1][0]
        # 该行被视口底切断
        if bottom - top > vp:
            # 高于视口的大图：前进一个视口高度，但不越过该行底部，
            # 这样 Space/PageDown 可逐屏"翻看"完整大图，而不是跳到图底漏掉中段。
            return min(v + vp, bottom)
        # 普通被切断行：它就是要完整显示的下一屏首行
        return top

    def _text_precise_backward_top(self, v: int, vp: int) -> Optional[float]:
        """后退：返回『上退当前视口完整显示行数』后那一行的行顶，失败返回 None。"""
        rows = self._text_visual_lines()
        if not rows or vp <= 0:
            return None
        # 大图（行高于视口）：视口顶落在图内或图顶时，按整屏逐步退，不越过图顶
        idx = self._text_line_index_at(rows, v)
        if idx >= 0:
            top, bottom = rows[idx]
            if bottom - top > vp:
                if v > top + 0.5:
                    return max(top, v - vp)   # 图内：退一屏，但不出图顶
                return max(0, v - vp)         # 已贴图顶：退入上方内容
        view_bottom = v + vp
        # 第一条**完整**可见的行（top >= v 且 bottom <= view_bottom）
        first = -1
        for i, (top, bottom) in enumerate(rows):
            if top >= v - 0.5:
                if bottom <= view_bottom + 0.5:
                    first = i
                break
        if first < 0:
            # 视口顶落在某行中间（该行不完整）-> 从下一行开始算
            idx = self._text_line_index_at(rows, v)
            if idx < 0:
                return None
            first = min(idx + 1, len(rows) - 1)
        # 数当前视口内完整可见的行数
        n = 0
        i = first
        while i < len(rows) and rows[i][1] <= view_bottom + 0.5:
            n += 1
            i += 1
        if n <= 0:
            n = 1
        t = first - n
        if t <= 0:
            # 已退到文档顶端：落点回到真正的文档顶，露出顶部边距
            # （与文字版 PDF go_to_page(0) 的 setValue(0) 一致）
            return 0.0
        return rows[t][0]

    def _text_bottom_partial(self, v: int, vp: int) -> Optional[int]:
        """视口底部残留的『不足一行』高度（按真实视觉行），失败返回 None。

        取代旧的 ``(v + vp) % line_h``——后者用"视口顶部行高"外推全文，隐含
        行高均匀假设，遇到标题/图片就会偏（INC-19）。返回 int，可直接用于
        setGeometry（传 float 会触发 TypeError）。
        """
        rows = self._text_visual_lines()
        if not rows or vp <= 0:
            return None
        view_bottom = v + vp
        idx = self._text_line_index_at(rows, view_bottom)
        if idx < 0:
            return None
        partial = rows[idx][1] - view_bottom
        if partial <= 0.5:
            return 0
        return int(min(partial, vp))


    def _scroll_by_line(self, direction: int) -> None:
        """在当前位置按『一个行间距高度』向上/向下滚动一行。

        direction: -1 = 向上（内容上移，scroll value 减小）；+1 = 向下。
        用于上/下箭头：精确逐行浏览，不做整页翻动，也不强制 snap 对齐
        （保留手动逐行定位能力；自由滚动停止后的 settle 仍会按需对齐）。
        """
        if self._renderer is None:
            return
        if isinstance(self._renderer, TEXT_MODE_RENDERERS):
            vbar = self._text_browser.verticalScrollBar()
            line_h = self._text_line_height()
            if line_h <= 0:
                return
            new_val = max(0, min(vbar.maximum(), vbar.value() + direction * line_h))
            vbar.setValue(int(new_val))
            self._update_text_line_mask()
            return

        if not self._page_layouts:
            return
        vbar = self._graphics_view.verticalScrollBar()
        top = vbar.value()
        line_h = self._pdf_line_spacing(top)
        if line_h <= 0:
            return
        new_top = max(0, min(vbar.maximum(), top + direction * line_h))
        if new_top == top:
            return
        vbar.setValue(int(new_top))
        self._update_current_page_from_scroll()
        self._update_pdf_line_mask()

    def _pdf_line_spacing(self, top: int) -> int:
        """当前 PDF 视口位置处的『行间距』（场景像素），供上下箭头按行滚动。

        - 文字版 PDF（_pdf_lines 非空）：取所有相邻行顶间距的中位数（同一文档
          行距基本均匀），最贴近真实视觉行距；
        - 扫描版/无文字 PDF：复用 _estimate_scanned_pdf_line_height 反推的真实
          行距（与翻页/底部遮罩同源，保证按一行滚动恰为真实一行）。
        结果夹在合理区间 [8, 200]，失败回退默认行高。
        """
        if self._pdf_lines and len(self._pdf_lines) >= 2:
            diffs = []
            for i in range(1, len(self._pdf_lines)):
                d = self._pdf_lines[i][0] - self._pdf_lines[i - 1][0]
                if d > 0:
                    diffs.append(d)
            if diffs:
                diffs.sort()
                mid = diffs[len(diffs) // 2]
                if len(diffs) % 2 == 0:
                    mid = (mid + diffs[len(diffs) // 2 - 1]) // 2
                if 8 <= mid <= 200:
                    return mid
        est = self._estimate_scanned_pdf_line_height(top)
        if est and 8 <= est <= 200:
            return est
        return DEFAULT_SCANNED_PDF_LINE_HEIGHT

    # ============================================================
    # 缩放模式
    # ============================================================

    def set_zoom_mode(self, mode: str, scale: float = 1.0) -> None:
        """设置缩放模式。"""
        # 记住当前页面
        current = self._current_page

        self._zoom_mode = mode
        if mode == ZOOM_CUSTOM:
            self._zoom_scale = max(0.1, min(scale, 10.0))

        if self._book and self._renderer and isinstance(self._renderer, PdfRenderer):
            self._layout_pdf_pages()
            self._scroll_to_page(current)

        self.zoom_changed.emit(mode, self._zoom_scale)

    def get_zoom_mode(self) -> str:
        return self._zoom_mode

    def get_zoom_scale(self) -> float:
        return self._zoom_scale

    def zoom_in(self) -> None:
        """放大。"""
        if self._zoom_mode != ZOOM_CUSTOM:
            self._zoom_scale = self._calculate_current_scale()
            self._zoom_mode = ZOOM_CUSTOM

        new_scale = round((self._zoom_scale + 0.25) * 4) / 4
        new_scale = min(new_scale, 10.0)
        if new_scale != self._zoom_scale:
            self._zoom_scale = new_scale
            if self._book and self._renderer and isinstance(self._renderer, PdfRenderer):
                current = self._current_page
                self._layout_pdf_pages()
                self._scroll_to_page(current)
            self.zoom_changed.emit(self._zoom_mode, self._zoom_scale)

    def zoom_out(self) -> None:
        """缩小。"""
        if self._zoom_mode != ZOOM_CUSTOM:
            self._zoom_scale = self._calculate_current_scale()
            self._zoom_mode = ZOOM_CUSTOM

        new_scale = round((self._zoom_scale - 0.25) * 4) / 4
        new_scale = max(new_scale, 0.1)
        if new_scale != self._zoom_scale:
            self._zoom_scale = new_scale
            if self._book and self._renderer and isinstance(self._renderer, PdfRenderer):
                current = self._current_page
                self._layout_pdf_pages()
                self._scroll_to_page(current)
            self.zoom_changed.emit(self._zoom_mode, self._zoom_scale)

    def reset_zoom(self) -> None:
        """重置缩放为默认模式。"""
        self._zoom_mode = DEFAULT_ZOOM_MODE
        self._zoom_scale = DEFAULT_ZOOM_SCALE
        if self._book and self._renderer and isinstance(self._renderer, PdfRenderer):
            current = self._current_page
            self._layout_pdf_pages()
            self._scroll_to_page(current)
        self.zoom_changed.emit(self._zoom_mode, self._zoom_scale)

    # ============================================================
    # PDF 连续显示核心逻辑
    # ============================================================

    def _calculate_render_width(self) -> int:
        """根据缩放模式计算 PDF 渲染的目标宽度（逻辑像素）。

        注意：DPR 缩放由 _render_single_page() 统一处理（渲染物理像素，
        设置 setDevicePixelRatio），此处仅计算逻辑像素宽度，
        不再使用 logicalDotsPerInch() 避免与 DPR 双重缩放。
        """
        if not isinstance(self._renderer, PdfRenderer):
            return 800

        viewport_width = max(self._graphics_view.viewport().width() - 20, 400)
        viewport_height = max(self._graphics_view.viewport().height() - 20, 300)

        # 使用第一页的尺寸作为参考（大多数PDF页面尺寸一致）
        page_w, page_h = self._renderer.get_page_size(0)
        cropped_w, cropped_h = self._renderer.get_cropped_page_size(0)

        if page_w <= 0 or page_h <= 0:
            return viewport_width

        if self._zoom_mode == ZOOM_FIT_PAGE:
            # 适合页面：整页缩放至视口内（宽高都适配）
            if cropped_w > 0 and cropped_h > 0:
                scale_w = viewport_width / cropped_w
                scale_h = viewport_height / cropped_h
                scale = min(scale_w, scale_h)
                return max(int(cropped_w * scale), 100)
            return viewport_width

        elif self._zoom_mode == ZOOM_FIT_WIDTH:
            # 适合宽度：原始页面宽度填满视口
            if page_w > 0:
                scale = viewport_width / page_w
                return max(int(page_w * scale), 100)
            return viewport_width

        elif self._zoom_mode == ZOOM_FIT_CONTENT:
            # 适合内容：裁边后内容宽度填满视口
            if cropped_w > 0:
                scale = viewport_width / cropped_w
                return max(int(cropped_w * scale), 100)
            return viewport_width

        elif self._zoom_mode == ZOOM_CUSTOM:
            # 自定义缩放比例：1.0x = 内容正好填满视口宽度
            if cropped_w > 0:
                return max(int(viewport_width * self._zoom_scale), 50)
            return viewport_width

        return viewport_width

    def _calculate_current_scale(self) -> float:
        """计算当前实际缩放比例。"""
        if not isinstance(self._renderer, PdfRenderer):
            return 1.0
        render_width = self._calculate_render_width()
        cropped_w, _ = self._renderer.get_cropped_page_size(self._current_page)
        if cropped_w <= 0:
            return 1.0
        viewport_width = max(self._graphics_view.viewport().width() - 20, 400)
        return render_width / viewport_width if viewport_width > 0 else 1.0

    def _layout_pdf_pages(self) -> None:
        """计算所有 PDF 页面的布局（y偏移、高度），并设置 scene 尺寸。"""
        if not isinstance(self._renderer, PdfRenderer):
            return

        render_width = self._calculate_render_width()
        self._render_width = render_width
        total_pages = self._renderer.get_page_count()

        # 计算每页裁边后的渲染高度（整数对齐，避免亚像素偏移导致模糊）
        self._page_layouts = []
        y_offset = 0
        for page_num in range(total_pages):
            cropped_w, cropped_h = self._renderer.get_cropped_page_size(page_num)
            if cropped_w > 0 and cropped_h > 0:
                # 按比例计算渲染后的高度（取整避免亚像素偏移）
                scale = render_width / cropped_w
                rendered_height = round(cropped_h * scale)
            else:
                # 回退：使用原始页面
                page_w, page_h = self._renderer.get_page_size(page_num)
                if page_w > 0 and page_h > 0:
                    scale = render_width / page_w
                    rendered_height = round(page_h * scale)
                else:
                    rendered_height = 800

            self._page_layouts.append({
                "y": y_offset,
                "height": rendered_height,
            })
            y_offset += rendered_height + CONTINUOUS_SEPARATOR_HEIGHT

        total_height = y_offset - CONTINUOUS_SEPARATOR_HEIGHT if self._page_layouts else 0
        total_height = max(total_height, 1)

        # 设置 scene rect
        self._graphics_scene.setSceneRect(0, 0, render_width, total_height)

        # 清除旧的渲染结果
        self._graphics_scene.clear()
        self._rendered_pages = {}
        self._scanned_line_h_cache = {}
        # scene.clear() 销毁了所有图元（含遮罩），置空以便后续重建
        self._pdf_mask_item = None
        self._pdf_mask_item2 = None

        # 重置视图变换
        self._graphics_view.resetTransform()

        # 渲染可见页面
        self._render_visible_pages()

        # 重建场景坐标行表（仅可见窗口，增量补齐其余页见 _ensure_visible_pdf_lines）
        # + 更新底部半行遮罩
        self._rebuild_pdf_lines()
        self._update_pdf_line_mask()

        # 重建标注叠加层（缩放/裁边/resize 后依据归一化坐标重新定位）
        if self._book is not None:
            try:
                self._annotation_overlay.rebuild(
                    load_annotations(self._book.book_id)
                )
            except Exception:
                pass

    def _render_visible_pages(self) -> None:
        """渲染当前视口中可见的 PDF 页面。"""
        if not isinstance(self._renderer, PdfRenderer) or not self._page_layouts:
            return

        # 获取可见区域
        viewport_rect = self._graphics_view.viewport().rect()
        visible_top = self._graphics_view.mapToScene(0, 0).y()
        visible_bottom = self._graphics_view.mapToScene(
            viewport_rect.width(), viewport_rect.height()
        ).y()

        # 增加缓冲区（前后各多渲染2页）
        buffer_height = (visible_bottom - visible_top) * 2 if visible_bottom > visible_top else 1000
        render_top = visible_top - buffer_height
        render_bottom = visible_bottom + buffer_height

        # 确定哪些页面需要渲染
        pages_to_render = set()
        for page_num, layout in enumerate(self._page_layouts):
            page_top = layout["y"]
            page_bottom = page_top + layout["height"]
            if page_bottom >= render_top and page_top <= render_bottom:
                pages_to_render.add(page_num)

        # 移除不再需要的渲染页面
        pages_to_remove = set(self._rendered_pages.keys()) - pages_to_render
        for page_num in pages_to_remove:
            item = self._rendered_pages.pop(page_num)
            self._graphics_scene.removeItem(item)

        # 获取设备像素比（HiDPI 支持）
        dpr = self._graphics_view.devicePixelRatio()
        if dpr <= 0:
            dpr = 1.0

        # 渲染需要的页面
        render_width = self._render_width
        for page_num in pages_to_render:
            if page_num in self._rendered_pages:
                continue

            layout = self._page_layouts[page_num]
            try:
                pixmap = self._renderer.render_page(page_num, render_width, dpr)
            except Exception as exc:
                # 单页异常隔离（INC-29）：单页渲染失败（如退化裁边触发位图分配
                # 失败）不得中断整个滚动渲染循环，跳过该页并记录，其余页照常渲染。
                logger.warning(
                    "页面渲染失败，已跳过（page=%d）：%s: %s",
                    page_num + 1,
                    type(exc).__name__,
                    exc,
                )
                continue

            if pixmap.isNull():
                continue

            item = self._graphics_scene.addPixmap(pixmap)
            item.setPos(0, layout["y"])
            self._rendered_pages[page_num] = item

    def _scroll_to_page(self, page: int) -> None:
        """滚动到指定页面的起始位置。"""
        if not self._page_layouts or page < 0 or page >= len(self._page_layouts):
            return

        y = self._page_layouts[page]["y"]
        self._graphics_view.verticalScrollBar().setValue(int(y))
        self._update_current_page_from_scroll()

    def _update_current_page_from_scroll(self) -> None:
        """根据当前滚动位置更新 _current_page。"""
        if not self._page_layouts:
            return

        # 视口中心对应的y坐标
        viewport_rect = self._graphics_view.viewport().rect()
        center_y = self._graphics_view.mapToScene(
            viewport_rect.width() // 2, viewport_rect.height() // 2
        ).y()

        # 二分查找中心位置所在的页面
        new_page = 0
        for page_num, layout in enumerate(self._page_layouts):
            page_top = layout["y"]
            page_bottom = page_top + layout["height"]
            if center_y >= page_top and center_y < page_bottom:
                new_page = page_num
                break
            elif center_y >= page_bottom:
                new_page = page_num

        if new_page != self._current_page:
            self._current_page = new_page
            self.page_changed.emit(self._current_page)

    # ============================================================
    # PDF 按整行翻页：行表构建与查询
    # ============================================================

    def _ensure_pdf_lines_for_range(self, start_page: int, end_page: int) -> None:
        """为 [start_page, end_page] 区间（闭区间）内的页面，把文字行表并入
        ``_pdf_lines``（场景坐标）。

        这是首屏/滚动时**按需增量**构建行表的核心。``get_page_line_spans`` 本身按
        page 缓存，重复调用免费；本函数只把"尚未纳入``_pdf_lines``"的页补进来，
        并维持整体升序。

        性能关键：开书时**只提取当前可见页 + 相邻缓冲页**（见 ``_rebuild_pdf_lines``
        默认窗口），而非对全书 663 页全量 ``get_text("dict")``——后者在 UI 线程同步
        执行会卡死十几秒（杨奎松书实测 66s）。滚动到新页时由
        ``_ensure_visible_pdf_lines`` 增量补齐，用户无感。
        """
        if not isinstance(self._renderer, PdfRenderer) or not self._page_layouts:
            return

        start_page = max(0, start_page)
        end_page = min(len(self._page_layouts) - 1, max(start_page, end_page))

        # INC-24：记录行表已覆盖的页区间（闭区间）。注意这里记的是"**被提取过的页**"
        # 而不是"首行所在页"——文档/窗口开头连续的扫描页不产生行条目，但它们的页属性
        # 是已知的（确属本窗口、确无文字行），必须计入，否则向上翻页会把它们整段跳过。
        if not self._pdf_lines:
            self._pdf_lines_page_range = (start_page, end_page)
        else:
            lo, hi = self._pdf_lines_page_range
            self._pdf_lines_page_range = (min(lo, start_page), max(hi, end_page))

        # 按页顺序并入（_pdf_lines 本身是 pages 升序、pages 内行升序，故整体仍升序）
        for page_num in range(start_page, end_page + 1):
            lay = self._page_layouts[page_num]
            spans = self._renderer.get_page_line_spans(page_num)
            cropped_w, cropped_h = self._renderer.get_cropped_page_size(page_num)
            if cropped_w <= 0 or not spans:
                continue  # 该页无文字行 -> 不产生条目

            # 渲染缩放（点 → 逻辑像素）
            scale = self._render_width / cropped_w
            page_top = lay["y"]

            for rel_top, rel_bottom in spans:
                top_scene = int(page_top + rel_top * scale)
                # 行底 = 真实文字底（所有行，含末行，均用真实 rel_bottom，不再用页底）
                bottom_scene = int(page_top + rel_bottom * scale)
                self._pdf_lines.append((top_scene, bottom_scene))

    def _ensure_visible_pdf_lines(self) -> None:
        """滚动/翻页时按需重建"当前可见页 + 缓冲页"的行表。

        调用前需先 ``_render_visible_pages`` 已更新 ``_rendered_pages``（可见页集合）。
        行表只服务于"当前可见区域的整行翻页 + 底部半行遮罩对齐"，不需要全局历史，
        因此这里**先清空再按当前窗口重建**（而非 append），避免滚动累计重复条目、
        导致 ``_pdf_lines`` 无限膨胀并污染翻页 snap 的二分查找。
        """
        if not isinstance(self._renderer, PdfRenderer) or not self._page_layouts:
            return
        if not self._rendered_pages:
            return

        visible = sorted(self._rendered_pages.keys())
        start = max(0, visible[0] - self._LINE_BUFFER_PAGES)
        end = min(len(self._page_layouts) - 1, visible[-1] + self._LINE_BUFFER_PAGES)
        self._pdf_lines = []
        self._pdf_lines_page_range = None
        self._ensure_pdf_lines_for_range(start, end)

    # 行表按需提取时的缓冲页半径（可见页前后各多提 N 页，覆盖翻页/滚动预判）
    _LINE_BUFFER_PAGES: int = 3

    def _rebuild_pdf_lines(self) -> None:
        """根据 _page_layouts + 当前可见页文字行，构建场景坐标的行表 _pdf_lines。

        性能修复（INC-14）：**不再对全书每一页都提取文字行**。开书时只提取
        当前可见页 + 前后各 ``_LINE_BUFFER_PAGES`` 页（默认窗口几十页量级，相较于
        全书 663 页大幅缩减），``get_text("dict")`` 在 UI 线程同步执行的耗时从
        实测 66s 降到 < 0.5s。其余页在滚动/翻页到时由 ``_ensure_visible_pdf_lines``
        增量补齐——该行表仅用于"整行翻页 + 底部半行遮罩对齐"，不需要一开书就全量齐备。

        每项 (line_top_scene, line_bottom_scene)，整体升序。
        行表仅在 PDF 模式有意义；EPUB/TXT 保持空。
        某页无文字行时该页不产生条目，翻页到此页时回退页边界。
        """
        self._pdf_lines = []
        self._pdf_lines_page_range = None
        if not isinstance(self._renderer, PdfRenderer) or not self._page_layouts:
            return

        # 首屏窗口：以初始滚动位置所在的当前页为中心，扩 [_LINE_BUFFER_PAGES]
        current = max(0, min(self._current_page, len(self._page_layouts) - 1))
        start = max(0, current - self._LINE_BUFFER_PAGES)
        end = min(len(self._page_layouts) - 1, current + self._LINE_BUFFER_PAGES)
        self._ensure_pdf_lines_for_range(start, end)

    def _pdf_first_visible_line_index(self, top: int) -> int:
        """返回 _pdf_lines 中第一条 top >= 当前视口顶 的行索引。

        用二分查找。若 top 超过所有行的 top，返回 len（调用方需检查越界）。

        Args:
            top: 当前视口顶（场景 y 坐标）

        Returns:
            行索引（可能 == len(self._pdf_lines)）
        """
        # _pdf_lines 按 top 升序；二分找第一个 top >= top
        lo, hi = 0, len(self._pdf_lines)
        while lo < hi:
            mid = (lo + hi) // 2
            if self._pdf_lines[mid][0] < top:
                lo = mid + 1
            else:
                hi = mid
        return lo

    def _pdf_last_fully_visible_index(self, top: int, vp: int) -> int:
        """返回最后一条整行在视口内的行索引。

        条件：line_top >= top 且 line_bottom <= top + vp。
        无完整行时返回 -1。

        Args:
            top: 视口顶（场景 y）
            vp: 视口高度（像素）

        Returns:
            最后一条完整可见行的索引，无则 -1
        """
        last = -1
        for i, (lt, lb) in enumerate(self._pdf_lines):
            if lt < top:
                continue
            if lb <= top + vp:
                last = i
            else:
                break
        return last

    def _detect_scanned_line_height(self, page_idx: int) -> Optional[int]:
        """从已渲染页面 pixmap 反推真实行距（场景像素）。

        扫描版/无文字 PDF 没有文字层，无法提取行坐标；但文字行在渲染图像上
        表现为周期性暗带。取逐行暗度信号，用**自相关**取基频周期作为行距
        （对相邻文字带重叠也稳健、精度高于简单数间距）。失败（页面未渲染 /
        无明显周期 / 依赖缺失 / 任何异常）返回 None，由调用方回退到 page_h/40
        经验值。整个探测包裹在 try/except 中，绝不影响阅读流程。
        """
        try:
            import numpy as np
            from PyQt6.QtGui import QImage

            item = self._rendered_pages.get(page_idx)
            if item is None:
                return None
            pix = item.pixmap()
            if pix is None or pix.isNull() or pix.height() < 60:
                return None
            img = pix.toImage().convertToFormat(QImage.Format.Format_RGB32)
            h = img.height()
            w = img.width()
            if w <= 0 or h <= 0:
                return None
            bits = img.constBits()
            bits.setsize(img.sizeInBytes())
            arr = np.frombuffer(bits, dtype=np.uint8)
            arr = arr.reshape(h, img.bytesPerLine() // 4, 4)
            arr = arr[:, :w, :3]  # 去行 padding 与 alpha
            gray = arr.astype(np.float32).mean(axis=2)
            dark = 1.0 - gray / 255.0  # 逐像素暗度 0..1
            row = dark.mean(axis=1)  # 逐行暗度 0..1
            # 轻度平滑，使每条文字行合成一个凸包
            k = max(1, h // 80)
            if k > 1:
                row = np.convolve(row, np.ones(k) / k, mode="same")
            sig = row - row.mean()
            if sig.std() <= 1e-6:
                return None
            # 自相关：acf[lag] 在 lag=行距 处出现首个显著峰
            acf_full = np.correlate(sig, sig, mode="full")
            acf = acf_full[len(sig) - 1 :]  # acf[lag], lag=0,1,...
            lo = max(4, int(h * 0.004))
            hi = min(h // 2, 200)
            if lo >= hi or acf[0] <= 0:
                return None
            seg = acf[lo : hi + 1]
            # 取 [lo,hi] 内**首个**超过振幅阈值的局部极大（最小周期=基频）。
            # 不能用全局 argmax：周期信号的 ACF 在基频及其整数倍处均有峰，且细黑条
            # /稀疏行(占空比小)的各次谐波幅值相近，argmax 会误取 2x/3x 谐波，导致
            # 行高成倍高估（缺陷 B：紧排、表格线、稀疏扫描件常见）。首峰即基频，正确。
            thr = 0.25 * acf[0]
            peak = None
            for i in range(1, len(seg) - 1):
                if seg[i] >= thr and seg[i] > seg[i - 1] and seg[i] >= seg[i + 1]:
                    peak = lo + i
                    break
            if peak is None:
                return None
            line_h = int(round(peak))
            if line_h < 8 or line_h > 200:
                return None
            # 换算到**场景坐标**：行距必须与 _snap_scanned_top_to_line /
            # _update_pdf_line_mask 使用的视口顶（场景 y）处于同一坐标系。
            # 页面在场景中的高度为 page_layouts[page_idx]["height"]，而 pixmap 图像
            # 跨越同一页共有 img.height() 行像素，故：
            #     场景行高 = 检测行数 * 场景页高 / 图像行数
            # 与 devicePixelRatio 无关——无论 toImage 按逻辑像素还是物理像素返回都正确
            # （物理像素时 img.height() = 逻辑高 × dpr，比值自动抵消 dpr）。
            try:
                scene_h = self._page_layouts[page_idx]["height"]
                if scene_h > 0 and img.height() > 0:
                    line_h = int(round(line_h * scene_h / img.height()))
                if line_h < 4 or line_h > 200:
                    return None
            except Exception:
                return None
            return line_h
        except Exception:
            return None

    def _estimate_scanned_pdf_line_height(self, top: int) -> int:
        """扫描版/无文字 PDF 无法提取文字行时，估算行高（场景像素）。

        优先用当前可见页（由 _pdf_anchor_page_index 确定）已渲染图像反推的真实
        行距（见 _detect_scanned_line_height，按页缓存于 _scanned_line_h_cache）；
        反推失败再回退到"页面高/40"经验值（夹 [16,40]）。两种来源都用于
        _snap_scanned_top_to_line 与 _update_pdf_line_mask，保证翻页首行对齐与
        底部遮罩使用同一套行距。
        """
        line_h = DEFAULT_SCANNED_PDF_LINE_HEIGHT
        if not self._page_layouts:
            return line_h
        anchor_idx = self._pdf_anchor_page_index(top)
        if not (0 <= anchor_idx < len(self._page_layouts)):
            return line_h
        cached = self._scanned_line_h_cache.get(anchor_idx)
        if cached is not None:
            return cached
        # 优先检测当前锚定页（top 所在页）的真实行高，并写入缓存
        detected = self._detect_scanned_line_height(anchor_idx)
        if detected is not None:
            self._scanned_line_h_cache[anchor_idx] = detected
            return detected
        # 锚定页在翻页瞬间尚未渲染（PdfScrollProxy 的渲染晚于本函数调用）时，
        # 借用任意已渲染页的检测结果**仅作本次返回**，不写入锚定页缓存——
        # 否则会把他页行高永久污染锚定页（缺陷 A：混合行高文档如标题页/正文、
        # 不同字号扫描页），待锚定页渲染后下次调用会重新反推其真实行高。
        for pid in sorted(self._rendered_pages.keys()):
            if pid == anchor_idx:
                continue
            d = self._detect_scanned_line_height(pid)
            if d is not None:
                return d
        page_h = self._page_layouts[anchor_idx]["height"]
        if page_h > 0:
            line_h = max(16, min(40, int(page_h / 40)))
        return line_h

    def _snap_scanned_top_to_line(self, top: int) -> int:
        """扫描版/无文字 PDF 翻页时，将视口顶对齐到估算行网格（倒退 0~1 行）。

        无文字层无法精确遮蔽底部半行（用户接受底部露半行），但翻页后**首行绝不能
        仍是半行**：用估算行高把视口顶倒退到最近的行网格起点，确保下一页首行完整。

        Args:
            top: 当前连续滚动计算出的目标视口顶（场景 y）

        Returns:
            对齐后的视口顶（场景 y）；若估算行高无效（<=0）则原样返回 top
        """
        line_h = self._estimate_scanned_pdf_line_height(top)
        if line_h <= 0:
            return top
        # 网格基准从场景原点(0)改为"当前页顶"：每页在场景中的 y 起点是任意的
        # （_page_layouts[i]["y"]），以 0 为基准的 (top % line_h) 并不对齐到该页真实
        # 行网格；翻页/自由滚动后视口顶仍可能停在半行上。改为以当前页顶为基准，
        # 使视口顶落在 page_top + k*line_h 上，首行（从页顶起算的第一行）完整显示。
        if not self._page_layouts:
            return top - (top % line_h)
        anchor = self._pdf_anchor_page_index(top)
        if not (0 <= anchor < len(self._page_layouts)):
            return top - (top % line_h)
        page_top = self._page_layouts[anchor]["y"]
        offset = top - page_top
        if offset < 0:
            offset = 0
        # 对齐到"页顶 + k*行高"网格；结果 <= top（只倒退，绝不向下推）
        return page_top + (offset - (offset % line_h))

    def _current_page_has_text_lines(self, top: int) -> bool:
        """当前可见页（top 所在页）是否含文字行。

        混合文档翻页判定的关键：不能只看整个文档 _pdf_lines 是否非空，而必须针对
        当前 top 所在的页单独判断。_pdf_lines 是跨页合并的列表，某页无文字时不产生
        条目；若当前视口停在扫描/无文字页上，即便文档其它页有文字，也应走扫描版
        回退路径（否则 _pdf_last_fully_visible_index / _pdf_first_visible_line_index
        会落到其它文字页的无关行，导致翻页处半行 + 内容被跳过）。

        判定依据：在 _pdf_lines 中是否存在 top 落在 [page_top, next_page_top) 区间的
        行条目（即属于当前页的文字行）。纯场景坐标判定，不依赖渲染器内部状态。
        """
        if not self._pdf_lines or not self._page_layouts:
            return False
        anchor = self._pdf_anchor_page_index(top)
        if not (0 <= anchor < len(self._page_layouts)):
            return False
        return self._pdf_page_has_text_lines(anchor)

    def _pdf_page_has_text_lines(self, page_idx: int) -> bool:
        """页 ``page_idx`` 在跨页合并行表 ``_pdf_lines`` 中是否含文字行条目。

        与 :meth:`_current_page_has_text_lines` 同一判定规则（页区间归属），只是入口
        从"滚动位置"改为"页索引"，供混合文档翻页时按页索引扫描使用。

        判定：行表升序，二分找到第一条 ``line_top >= page_top`` 的行，若其 < 下一页
        页顶，则该行属于本页 -> 有文字。纯场景坐标判定，不依赖渲染器内部状态。

        Args:
            page_idx: PDF 页索引（0-based）

        Returns:
            该页是否有文字行条目；行表/布局为空或索引越界时返回 False
        """
        if not self._pdf_lines or not self._page_layouts:
            return False
        if not (0 <= page_idx < len(self._page_layouts)):
            return False
        page_top = self._page_layouts[page_idx]["y"]
        next_top = (
            self._page_layouts[page_idx + 1]["y"]
            if page_idx + 1 < len(self._page_layouts)
            else float("inf")
        )
        idx = self._pdf_first_visible_line_index(page_top)
        if idx >= len(self._pdf_lines):
            return False
        return page_top <= self._pdf_lines[idx][0] < next_top

    def _pdf_known_lines_first_page(self) -> int:
        """行表 ``_pdf_lines`` 已覆盖的**首个页索引**（按需提取窗口的下界）。

        ``_pdf_lines`` 是"可见页 ± _LINE_BUFFER_PAGES"的按需窗口（见
        ``_ensure_visible_pdf_lines``），不是全书全量。窗口之外的页没有条目，无法
        区分"扫描页"与"尚未提取的文字页"。故判定"某页无文字行"时只在**窗口内**
        进行，避免把未提取的文字页误判成扫描页而提前停下（纯文字 PDF 行为不变）。

        注意下界取的是"**被提取过的页**"而不是"首行所在页"：文档/窗口开头连续的
        扫描页不产生行条目（首行属于其后的第一个文字页），但它们确实在窗口内且
        确实无文字行，必须计入，否则向上翻页会把开头那段扫描页整段跳过（INC-24）。

        行表窗口未知时（``_pdf_lines_page_range is None``）退化为"首行所在页"，
        与历史行为一致。
        """
        if not self._pdf_lines or not self._page_layouts:
            return 0
        if self._pdf_lines_page_range is not None:
            return max(0, min(self._pdf_lines_page_range[0], len(self._page_layouts) - 1))
        return self._pdf_anchor_page_index(self._pdf_lines[0][0])

    def _pdf_known_lines_last_page(self) -> int:
        """行表 ``_pdf_lines`` 已覆盖的**最后页索引**（按需提取窗口的上界）。

        与 :meth:`_pdf_known_lines_first_page` 对称，用于前进方向的拦截上界：窗口
        之后尚未提取的页无从判断是否有文字，一律不拦截，否则会把"未提取的文字页"
        误判成扫描页而**少翻一大段**（纯文字 PDF 的落点会被无谓地提前截断）。

        窗口未知时退化为"末页"（即不设上界），与历史行为一致。
        """
        if not self._pdf_lines or not self._page_layouts:
            return max(0, len(self._page_layouts) - 1)
        if self._pdf_lines_page_range is not None:
            return max(0, min(self._pdf_lines_page_range[1], len(self._page_layouts) - 1))
        return len(self._page_layouts) - 1

    def _pdf_first_textless_page_top(self, from_top: int, to_top: int) -> Optional[int]:
        """（INC-24 前进方向）返回 (from_top, to_top] 内**最先遇到**的无文字页页顶。

        混合文档（文字页与扫描页交替）中，行级翻页的落点是"当前页之后的下一条文字
        行"，而扫描页在跨页合并行表里不产生条目，该落点会整段跳过中间的扫描页。
        本函数给出应当先停下的那个扫描页页顶：从 from_top 所在页起按页序扫描到
        to_top 所在页，取第一个满足"页顶 > from_top 且该页无文字行"的页顶。

        上界：只在行表已覆盖的窗口内判定（见 :meth:`_pdf_known_lines_last_page`），
        与后退方向的窗口下界对称，避免把未提取的文字页误判成扫描页。

        Args:
            from_top: 起始（当前）视口顶，扫描不含其所在页之前的页
            to_top: 行级翻页算出的目标视口顶（含）

        Returns:
            最先遇到的扫描页页顶（场景 y）；区间内无扫描页则返回 None
        """
        if not self._page_layouts or to_top <= from_top:
            return None
        end_idx = min(
            self._pdf_anchor_page_index(to_top),
            len(self._page_layouts) - 1,
            self._pdf_known_lines_last_page(),
        )
        for i in range(self._pdf_anchor_page_index(from_top), end_idx + 1):
            page_top = self._page_layouts[i]["y"]
            if page_top <= from_top:
                continue
            if page_top > to_top:
                break
            if not self._pdf_page_has_text_lines(i):
                return int(page_top)
        return None

    def _pdf_last_textless_page_top(self, from_top: int, to_top: int) -> Optional[int]:
        """（INC-24 后退方向）返回 [from_top, to_top) 内**最靠近 to_top** 的无文字页页顶。

        与 :meth:`_pdf_first_textless_page_top` 对称：后退时若落点与当前位置之间存在
        扫描页，应停在离当前位置最近（严格小于 to_top）的那个扫描页页顶，而非一次
        退过整段扫描页。

        下界只在行表已覆盖的窗口内（见 :meth:`_pdf_known_lines_first_page`）：窗口
        之外的页无从判断是否有文字，一律不拦截，保证纯文字 PDF 仍回到文档开头。
        注意"最靠近"这个语义不可换成"最先"：连续 N 个扫描页时逐个 PageUp 才不会跳号。

        Args:
            from_top: 行级翻页算出的目标视口顶（含）
            to_top: 当前视口顶（不含）

        Returns:
            最靠近 to_top 的扫描页页顶（场景 y）；无则返回 None
        """
        if not self._page_layouts or to_top <= from_top:
            return None
        end_idx = min(self._pdf_anchor_page_index(to_top), len(self._page_layouts) - 1)
        start_idx = max(self._pdf_anchor_page_index(from_top), self._pdf_known_lines_first_page())
        found: Optional[int] = None
        for i in range(start_idx, end_idx + 1):
            page_top = self._page_layouts[i]["y"]
            if page_top < from_top:
                continue
            if page_top >= to_top:
                break
            if not self._pdf_page_has_text_lines(i):
                found = int(page_top)
        return found

    def _nearest_pdf_line_top_up(self, top: int, vp: int) -> int:
        """文字版 PDF：把视口顶对齐到 _pdf_lines 中最近的行顶（仅向上，绝不向下推）。

        自由滚动停止后调用：找到 top 所在的"半行"——即 top 上方最近的那条行顶
        （_pdf_lines 中小于 top 的最大 top_i），把视口顶回退到该行顶，使该行完整显示
        （用户期待的"回退多显示半行"）。若 top 已对齐到某行顶则原样返回（幂等）。

        Args:
            top: 当前视口顶（场景 y）
            vp: 视口高度（保留参数，供后续扩展）

        Returns:
            对齐后的视口顶（保证 <= top，绝不向下推）
        """
        if not self._pdf_lines:
            return top
        # 第一个 top_i >= top 的行索引
        idx = self._pdf_first_visible_line_index(top)
        # 已对齐到某行顶 -> 不跳（保证幂等，避免 settle 时反复回退）
        if idx < len(self._pdf_lines) and self._pdf_lines[idx][0] == top:
            return top
        if idx <= 0:
            # top 位于所有行之上：向上对齐会向下推，违反约束 -> 不动
            return top
        # idx 是第一个 top_i >= top 且不相等 -> 上方最近行 = idx-1（唯一合法向上目标）
        candidate = self._pdf_lines[idx - 1][0]
        return candidate if candidate < top else top

    def _cancel_pending_settle_snap(self) -> None:
        """取消尚未触发的 settle-snap 防抖（INC-26）。

        自由滚动停止前 SETTLE_SNAP_DELAY_MS 窗口内若发生 open_book/close_book，
        旧定时器仍会触发 `_apply_settle_snap`，对**新书**的行表做一次向上吸附，
        可能把刚恢复的进度位置上推最多一行。开书/关书入口必须先取消。
        """
        if self._settle_timer is not None:
            self._settle_timer.stop()

    def _schedule_settle_snap(self) -> None:
        """自由滚动（滚轮/拖拽）停止后，debounce 触发一次对齐 snap。

        每次滚动事件（来自 PdfScrollProxy 或 EPUB/TXT 滚动回调）都会（重新）启动一个
        singleShot 定时器；只有连续滚动停止 SETTLE_SNAP_DELAY_MS 毫秒后，定时器才触发
        _apply_settle_snap 做一次性对齐。滚动进行中仍实时更新遮罩（由调用方负责），
        不每帧 snap，避免抖动。
        """
        if not isinstance(
            self._renderer, (PdfRenderer, EpubRenderer, TxtRenderer)
        ):
            return
        if self._settle_timer is None:
            self._settle_timer = QTimer(self)
            self._settle_timer.setSingleShot(True)
            self._settle_timer.timeout.connect(self._apply_settle_snap)
        self._settle_timer.start(self.SETTLE_SNAP_DELAY_MS)

    def _apply_settle_snap(self) -> None:
        """自由滚动停止后的对齐：把视口顶 snap 到最近行网格（仅向上，绝不向下推）。

        这是"自由滚动/拖拽后首行完整"的核心不变量。分两种情形：

        - 文字版 PDF（当前页有文字行）：视口顶对齐到 _pdf_lines 中最近的行顶；
        - 扫描版/无文字 PDF：视口顶对齐到"当前页顶"为基准的估算行网格
          （见 _snap_scanned_top_to_line 的页顶锚定）；
        - EPUB/TXT：复用 _snap_scroll_to_line（仅向上对齐到视觉行行顶）。

        对齐只在本次滚动"停止"时触发一次；显式翻页（next_page/prev_page）已对齐，
        此处仅"确认"对齐、不会改变位置（幂等）。
        """
        if self._renderer is None:
            return
        if isinstance(self._renderer, TEXT_MODE_RENDERERS):
            # 文本模式：向上对齐到当前视觉行行顶（幂等、绝不向下推）
            self._settling_snap = True
            try:
                self._snap_scroll_to_line()
            finally:
                self._settling_snap = False
            return
        if not isinstance(self._renderer, PdfRenderer):
            return

        vbar = self._graphics_view.verticalScrollBar()
        vp = self._graphics_view.viewport().height()
        top = vbar.value()

        if self._current_page_has_text_lines(top):
            snapped = self._nearest_pdf_line_top_up(top, vp)
        else:
            snapped = self._snap_scanned_top_to_line(top)

        if snapped < top:
            self._settling_snap = True
            try:
                vbar.setValue(int(snapped))
            finally:
                self._settling_snap = False
            self._update_pdf_line_mask()

    def _update_pdf_line_mask(self) -> None:
        """用跟随主题背景色的矩形盖住视口底部不足一行的部分，使视口只显示完整行。

        矩形覆盖场景区间 [view_bottom - partial, view_bottom]，颜色取当前主题阅读区
        背景色（而非固定白色），避免暗色/护眼主题下出现突兀白条（INC-02）。

        INC-18：分流判定由全局 `not self._pdf_lines` 改为**按当前可见页**
        `_current_page_has_text_lines(top)`（与 next_page/prev_page/_apply_settle_snap
        一致）。混合文档（文字页与扫描页交替）此前两种失效——视口完全落在扫描页时
        遮罩隐藏（底部半行裸露）、视口跨页时文字段遮罩越过页边界吞掉扫描页开头——
        均由此修复。修复后遮罩可由**至多两段**组成（主段 + 次段，分别对应视口跨页
        时两个页各自的底部不足一行部分），段永不跨越页边界。

        两种页内模式：
        - 文字页：基于行表精确计算该页可见区间内最后一条完整行的底，
          遮罩覆盖 [last_full_line_bottom, 页边界或视口底]。
        - 扫描页：用估算行高（见 _estimate_scanned_pdf_line_height）按页顶锚定
          网格计算底部不足一行部分并遮盖，与文本模式体验一致。

        无页面布局信息、非 PDF 模式、或底部恰好对齐（partial <= 0）时隐藏遮罩。
        """
        # PDF 模式下确保文本遮罩隐藏
        self._text_mask_widget.hide()

        # 非 PDF 模式：PDF 遮罩无意义，隐藏并返回
        if not isinstance(self._renderer, PdfRenderer):
            self._hide_pdf_mask_items()
            return

        vbar = self._graphics_view.verticalScrollBar()
        top = vbar.value()
        vp = self._graphics_view.viewport().height()

        segments = self._compute_pdf_mask_segments(top, vp)
        self._apply_pdf_mask_segments(segments)

    # ============================================================
    # INC-18：遮罩分段计算与渲染
    # ============================================================

    def _compute_pdf_mask_segments(self, top: int, vp: int) -> list:
        """计算底部半行遮罩的场景区间，返回升序 [(y0, y1), ...]（至多两段）。

        分流与 never-cross-page 规则见 _update_pdf_line_mask docstring。
        """
        view_bottom = top + vp
        if not self._page_layouts:
            # 无页面布局信息：无法做页边界钳制/扫描网格。与修复前行为一致——
            # 有行表时按纯文字分支（不钳制）计算；无行表时隐藏遮罩。
            if not self._pdf_lines:
                return []
            last_full = self._pdf_last_fully_visible_index(top, vp)
            if last_full < 0:
                return []
            clip_bottom = int(self._pdf_lines[last_full][1])
            return [(clip_bottom, view_bottom)] if clip_bottom < view_bottom else []
        anchor = self._pdf_anchor_page_index(top)
        if not (0 <= anchor < len(self._page_layouts)):
            return []

        segments: list = []
        if self._current_page_has_text_lines(top):
            # ---- 文字页：行表精确计算 ----
            last_full = self._pdf_last_fully_visible_index(top, vp)
            if last_full < 0:
                return []
            clip_bottom = int(self._pdf_lines[last_full][1])
            seg_bottom = view_bottom
            if anchor + 1 < len(self._page_layouts):
                next_top = int(self._page_layouts[anchor + 1]["y"])
                if (
                    view_bottom > next_top
                    and not self._pdf_page_has_text_lines(anchor + 1)
                ):
                    # 下页是扫描页：文字段遮罩绝不越过页边界（否则吞下页开头）
                    seg_bottom = min(seg_bottom, next_top)
                    tail = self._scanned_tail_segment(anchor + 1, view_bottom)
                    if tail is not None:
                        segments.append(tail)
            if clip_bottom < seg_bottom:
                segments.insert(0, (clip_bottom, seg_bottom))
            return segments

        # ---- 扫描页：估算行高网格 ----
        line_h = self._estimate_scanned_pdf_line_height(top)
        if line_h <= 0:
            return []
        page_top = int(self._page_layouts[anchor]["y"])
        seg_bottom = view_bottom
        if anchor + 1 < len(self._page_layouts):
            next_top = int(self._page_layouts[anchor + 1]["y"])
            if (
                view_bottom > next_top
                and self._pdf_page_has_text_lines(anchor + 1)
            ):
                # 下页是文字页：扫描段同样不越界；文字页区域由行表精确计算
                seg_bottom = min(seg_bottom, next_top)
                last_lb = None
                for lt, lb in self._pdf_lines:
                    if lt < next_top:
                        continue
                    if lb > view_bottom:
                        break
                    last_lb = int(lb)
                if last_lb is not None and last_lb < view_bottom:
                    segments.append((last_lb, view_bottom))
        partial = (seg_bottom - page_top) % line_h
        if partial > 0:
            segments.insert(0, (seg_bottom - partial, seg_bottom))
        return segments

    def _scanned_tail_segment(self, page_idx: int, view_bottom: int) -> Optional[tuple]:
        """扫描页 page_idx 在视口底（view_bottom）处的底部半行遮罩段，无则 None。"""
        if not (0 <= page_idx < len(self._page_layouts)):
            return None
        page_top = int(self._page_layouts[page_idx]["y"])
        line_h = self._estimate_scanned_pdf_line_height(page_top)
        if line_h <= 0:
            return None
        partial = (view_bottom - page_top) % line_h
        if partial <= 0:
            return None
        return (view_bottom - partial, view_bottom)

    def _hide_pdf_mask_items(self) -> None:
        """隐藏全部（主/次）PDF 遮罩图元。"""
        for attr in ("_pdf_mask_item", "_pdf_mask_item2"):
            item = getattr(self, attr, None)
            if item is not None:
                item.setVisible(False)

    def _apply_pdf_mask_segments(self, segments: list) -> None:
        """把至多两段遮罩区间渲染到主/次图元；空列表则全部隐藏。"""
        if not segments:
            self._hide_pdf_mask_items()
            return

        w = (
            self._render_width
            if self._render_width > 0
            else self._graphics_scene.sceneRect().width()
        )
        mask_color = get_reader_background_color(self._current_theme, for_text=False)

        for i, (y0, y1) in enumerate(segments[:2]):
            item = self._lazy_mask_item(i, w)
            item.setBrush(mask_color)
            item.setRect(0, int(y0), w, int(y1) - int(y0))
            item.setVisible(True)
        if len(segments) < 2 and self._pdf_mask_item2 is not None:
            self._pdf_mask_item2.setVisible(False)

    def _lazy_mask_item(self, idx: int, w: int) -> QGraphicsRectItem:
        """惰性取第 idx 个遮罩图元（0=主 _pdf_mask_item，1=次 _pdf_mask_item2）。"""
        attr = "_pdf_mask_item" if idx == 0 else "_pdf_mask_item2"
        item = getattr(self, attr)
        if item is None:
            item = QGraphicsRectItem(0, 0, w, 1)
            item.setPen(QPen(Qt.PenStyle.NoPen))
            item.setZValue(1000)  # 盖在页面 pixmap 之上
            self._graphics_scene.addItem(item)
            setattr(self, attr, item)
        return item

    # ============================================================
    # 显示模式切换
    # ============================================================

    def _text_line_height(self) -> int:
        """实测当前文档的单行（视觉行）像素高度。"""
        from PyQt6.QtCore import QPoint

        doc = self._text_browser.document()
        if doc is not None:
            layout = doc.documentLayout()
            if layout is not None:
                cursor = self._text_browser.cursorForPosition(QPoint(0, 0))
                block = cursor.block()
                if block.isValid():
                    bl = block.layout()
                    if bl is not None and bl.lineCount() > 0:
                        return max(1, int(bl.lineAt(0).height()))
        return max(1, self._text_browser.fontMetrics().lineSpacing())

    def _snap_scroll_to_line(self) -> None:
        """翻页后将视口顶部对齐到文本行（视觉行）顶部，避免顶部/底部出现半行。

        仅向上（向文档起始方向）微调到当前顶部所在视觉行的行顶；绝不向下
        推进，因此不会产生“上一页末行残留到下一页”的重叠。
        """
        from PyQt6.QtCore import QPoint

        doc = self._text_browser.document()
        if doc is None:
            return
        layout = doc.documentLayout()
        if layout is None:
            return

        cursor = self._text_browser.cursorForPosition(QPoint(0, 0))
        block = cursor.block()
        if not block.isValid():
            return

        block_rect = layout.blockBoundingRect(block)
        block_top = block_rect.top()
        line_top = block_top
        block_layout = block.layout()
        if block_layout is not None:
            pos_in_block = cursor.position() - block.position()
            text_line = block_layout.lineForTextPosition(pos_in_block)
            if text_line is not None:
                line_top = block_top + text_line.y()
        vbar = self._text_browser.verticalScrollBar()
        # 仅当视口顶部落在某行中间（line_top < 当前值）时，向上对齐到该行行顶
        if line_top < vbar.value():
            vbar.setValue(int(line_top))

    def _update_text_line_mask(self) -> None:
        """文本模式：在视口底部叠加与主题背景同色的遮罩，盖住最底部不足一行的部分。

        与 PDF 模式「底部半行用主题色遮罩盖住」体验一致，避免翻页后底部出现
        悬空半行（INC-11）。遮罩颜色跟随当前主题（QTextBrowser 背景色）。
        """
        if not isinstance(self._renderer, TEXT_MODE_RENDERERS):
            self._text_mask_widget.hide()
            return

        vbar = self._text_browser.verticalScrollBar()
        vp = self._text_browser.viewport().height()
        v = vbar.value()
        if vp <= 0:
            self._text_mask_widget.hide()
            return

        # 优先按**真实视觉行**算底部不足一行的高度（INC-19）：旧的
        # ``(v + vp) % line_h`` 用"视口顶部行高"外推全文、隐含行高均匀假设，
        # 遇标题/图片即偏。取不到行信息时回退到旧估算，保证不劣化。
        partial = self._text_bottom_partial(v, vp)
        if partial is None:
            line_h = self._text_line_height()
            if line_h <= 0:
                self._text_mask_widget.hide()
                return
            partial = (v + vp) % line_h
        if partial <= 0:
            self._text_mask_widget.hide()
            return

        tb = self._text_browser
        w = tb.width()
        h = tb.height()
        if w <= 0 or h <= 0:
            self._text_mask_widget.hide()
            return

        mask_color = get_reader_background_color(self._current_theme, for_text=True)
        self._text_mask_widget.setStyleSheet(
            f"background-color: {mask_color.name()}; border: none;"
        )
        self._text_mask_widget.setGeometry(0, h - partial, w, partial)
        self._text_mask_widget.raise_()
        self._text_mask_widget.show()

    def _show_pdf_mode(self) -> None:
        self._text_browser.hide()
        self._text_mask_widget.hide()
        self._graphics_view.show()

    def _show_text_mode(self) -> None:
        self._graphics_view.hide()
        self._text_browser.show()
        # 文本模式：立即按需刷新底部半行遮罩（布局完成后几何有效）
        self._update_text_line_mask()

    def _show_unsupported_format(self) -> None:
        self._graphics_view.hide()
        self._text_browser.show()
        self._text_browser.setHtml(
            "<div style='text-align:center; padding: 40px;'>"
            "<h2>不支持的格式</h2>"
            "<p>请安装 calibre 以支持 MOBI/AZW3 格式。</p>"
            "<p>下载地址：<a href='https://calibre-ebook.com/download'>"
            "https://calibre-ebook.com/download</a></p>"
            "</div>"
        )

    def _display_current_page(self) -> None:
        """显示当前页面内容（TXT 使用）。"""
        if self._renderer is None or self._book is None:
            return

        if isinstance(self._renderer, TxtRenderer):
            self._display_txt_page()

    def _display_epub_full(self) -> None:
        """EPUB：一次性加载全部章节到 QTextBrowser，实现连续阅读。"""
        if not isinstance(self._renderer, FULL_HTML_RENDERERS):
            return

        html = self._renderer.get_full_book_html()
        if html:
            # 设置 QTextBrowser 的默认字体作为后备
            font = QFont(self._font_family, self._font_size)
            self._text_browser.setFont(font)
            self._text_browser.document().setDefaultFont(font)
            self._text_browser.setHtml(html)
        else:
            self._text_browser.setHtml(
                "<div style='text-align:center; padding: 40px; color: #888;'>"
                "<p>本书没有可显示的文字内容</p>"
                "</div>"
            )

    def _display_txt_page(self) -> None:
        if not isinstance(self._renderer, TxtRenderer):
            return
        text = self._renderer.get_page_text(self._current_page)
        if text:
            escaped = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            self._text_browser.setHtml(
                f"<pre style='font-family: {self._font_family}; "
                f"font-size: {self._font_size}px; white-space: pre-wrap; "
                f"word-wrap: break-word; margin: 1em;'>{escaped}</pre>"
            )

    # ============================================================
    # 事件处理
    # ============================================================

    def _on_text_scroll_changed(self, value: int) -> None:
        """EPUB/TXT 模式：滚动位置变化时更新虚拟页码并发出信号。"""
        if not isinstance(self._renderer, TEXT_MODE_RENDERERS):
            return
        virtual_page = self._get_text_virtual_page()
        # 只有虚拟页码变化才发信号，避免频繁刷新
        if virtual_page != self._current_page:
            self._current_page = virtual_page
            self.page_changed.emit(self._current_page)
        # 更新底部半行遮罩（跟随主题背景色，盖住视口底部不足一行的部分）
        self._update_text_line_mask()
        # 文本模式标注叠加层随滚动重定位（T05）
        self._text_annotation_layer.sync()
        # 自由滚动（滚轮/拖拽）停止后对齐 snap：仅在本次滚动"停止"时由 debounce
        # 定时器触发一次；settle 自身触发的滚动需跳过以免重复排程。
        if not self._settling_snap:
            self._schedule_settle_snap()

    def _on_crop_completed(self) -> None:
        """裁边完成回调，重新布局并渲染。"""
        if isinstance(self._renderer, PdfRenderer):
            current = self._current_page
            self._layout_pdf_pages()
            # 裁边变化后行表需基于新裁边重建（仍是可见窗口增量提取）
            self._scroll_to_page(current)

    def resizeEvent(self, event) -> None:
        """窗口大小变化时重新渲染。"""
        super().resizeEvent(event)
        if self._book and self._renderer and isinstance(self._renderer, PdfRenderer):
            current = self._current_page
            self._layout_pdf_pages()
            self._scroll_to_page(current)
        elif isinstance(self._renderer, TEXT_MODE_RENDERERS):
            # 文本模式：视口高度变化，刷新底部半行遮罩
            self._update_text_line_mask()

    def wheelEvent(self, event: QWheelEvent) -> None:
        """鼠标滚轮事件。"""
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            # Ctrl + 滚轮 → 缩放
            delta = event.angleDelta().y()
            if delta > 0:
                self.zoom_in()
            else:
                self.zoom_out()
            event.accept()
        else:
            # 普通滚轮 → 正常滚动
            super().wheelEvent(event)

    # ============================================================
    # 导航键事件过滤器
    # ============================================================

    # 需要统一拦截并路由到 handle_key_navigation 的导航键集合。
    # QTextBrowser / QGraphicsView 会“原生消费”这些键（按其自身 pageStep
    # 滚动并 accept 事件），导致它们到不了 MainWindow.keyPressEvent。
    # 通过事件过滤器在更底层拦截，强制走统一翻页路径，保证高度一致。
    NAV_KEYS = frozenset({
        Qt.Key.Key_Space, Qt.Key.Key_PageDown, Qt.Key.Key_PageUp,
        Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_Home, Qt.Key.Key_End,
        Qt.Key.Key_Left, Qt.Key.Key_Right,
    })

    def _install_nav_event_filter(self) -> None:
        """对阅读区核心视图组件安装导航键事件过滤器。

        注意：QAbstractScrollArea 及其 viewport 两处都要安装——原生键盘事件
        会先到达 viewport（焦点所在），但也可能到达滚动区本身，二者都需拦截。
        每个对象都判空，避免某种显示模式下组件尚未创建而报错。
        """
        targets = [
            self._text_browser,
            self._text_browser.viewport() if self._text_browser is not None else None,
            self._graphics_view,
            self._graphics_view.viewport() if self._graphics_view is not None else None,
        ]
        for widget in targets:
            if widget is not None:
                widget.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        """拦截导航键与标注鼠标手势。

        - 标注相关鼠标事件（仅 PDF 模式）：转交 _handle_annotation_mouse_*；
          仅当真正处理（画线/右键菜单）时返回 True 消费事件，否则返回 False
          让既有导航/滚动逻辑继续运行，保证正常阅读滚动不被破坏。
        - 导航键：调用 handle_key_navigation(key)；若已处理则 accept 事件并返回
          True（过滤掉事件，阻止原生滚动处理）；否则返回 False 让原生处理兜底。
        - 其他事件：返回 False 正常传播。
        """
        # ---- 标注相关鼠标事件（仅 PDF 模式）----
        if event.type() == QEvent.Type.MouseButtonPress:
            if isinstance(self._renderer, PdfRenderer):
                return self._handle_annotation_mouse_press(event)
        elif event.type() == QEvent.Type.MouseMove:
            if isinstance(self._renderer, PdfRenderer):
                return self._handle_annotation_mouse_move(event)
        elif event.type() == QEvent.Type.MouseButtonRelease:
            if isinstance(self._renderer, PdfRenderer):
                return self._handle_annotation_mouse_release(event)

        # ---- 导航键 ----
        if event.type() == QEvent.Type.KeyPress:
            if event.key() in self.NAV_KEYS:
                handled = self.handle_key_navigation(event.key())
                if handled:
                    event.accept()
                    return True
                return False
        return False


class PdfScrollProxy:
    """拦截 QGraphicsView 的滚动事件，更新当前页面并触发懒渲染。"""

    @staticmethod
    def install(reader_view: ReaderView) -> None:
        """在 ReaderView 的 QGraphicsView 上安装滚动代理。"""
        graphics_view = reader_view._graphics_view

        original_scroll = graphics_view.scrollContentsBy

        def scroll_proxy(dx, dy):
            original_scroll(dx, dy)
            # 更新当前页码
            reader_view._update_current_page_from_scroll()
            # 懒渲染可见页面
            reader_view._render_visible_pages()
            # 按需补齐"可见页 + 缓冲页"的行表（增量，不重算已提取页）
            reader_view._ensure_visible_pdf_lines()
            # 更新底部半行遮罩（跟随自由滚动）
            reader_view._update_pdf_line_mask()
            # 自由滚动（滚轮/拖拽）停止后对齐 snap：仅在本次滚动"停止"时由 debounce
            # 定时器触发一次；settle 自身触发的滚动需跳过以免重复排程。
            if not reader_view._settling_snap:
                reader_view._schedule_settle_snap()

        graphics_view.scrollContentsBy = scroll_proxy
