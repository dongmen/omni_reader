"""OmniReader Lite - 文本模式标注叠加层（EPUB / TXT）

``TextAnnotationLayer`` 是一个**透明子控件**，覆盖在 ``ReaderView._text_browser``
（EPUB/TXT 模式使用的 ``QTextBrowser``）之上，镜像 ``_text_mask_widget`` 的
覆盖模式，但只服务于标注。

设计要点（对照 PDF 模式的 ``AnnotationOverlay``）：
- PDF 模式把标注画在 ``QGraphicsScene`` 里；文本模式渲染在 ``QTextBrowser``，
  二者是完全独立的渲染通道。本层在文本浏览器之上再叠一层透明 ``QWidget``，
  用 ``QPainter`` 把标注画在这层控件上，从而复用同一套数据模型 / 存储 / 面板 /
  导出。
- 坐标模型：标注的 ``rect`` 是**相对全书文档内容区**的归一化四元组
  ``(nx0, ny0, nx1, ny1)``（范围 ``[0,1]``）。任何时刻都可由当前滚动位置把归一化
  坐标重投影到视口坐标，因此字体 / 窗口宽度变化后调用 ``rebuild()`` / ``sync()``
  即可重新定位。

事件捕获门控（对照 PDF 的 ``eventFilter``）：
- 默认 ``WA_TransparentForMouseEvents = True``：鼠标事件穿透到 ``QTextBrowser``，
  文本选择 / 滚动完全正常。
- 进入标注模式时该属性置 ``False``：本层开始接收鼠标事件，捕获左键拖拽（仅标注模式
  内）/ 右键拖拽（始终作为画线快捷通道），右键单击（位移 < 阈值）则命中已有标注
  弹菜单。

末端浮动按钮（对照 ``AnnotationOverlay.show_end_button`` 单例规则）：唯一一个
``QPushButton``，锚定在标注末端视口坐标。为保证在「标注模式开 / 关」两种状态下都
可点击，本层按当前激活态把按钮在「本层（激活时，置顶可点）」与「视口（未激活时，
穿透层下方可点）」之间重定父，坐标空间一致（视口局部 == 本层局部）。
"""

from datetime import datetime, timezone
from typing import Optional
import uuid

from PyQt6.QtCore import Qt, QEvent, QPoint
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QWidget, QPushButton, QMenu

from src.constants import HIGHLIGHT_COLORS
from src.core.annotation_store import save_annotation, load_annotations
from src.core.book_manager import Annotation
from src.renderers.epub_renderer import EpubRenderer
from src.renderers.txt_renderer import TxtRenderer


class TextAnnotationLayer(QWidget):
    """文本模式标注透明叠加层。

    持有 ``annotation_id -> Annotation`` 的映射（Annotation.rect 即归一化坐标），
    以及唯一一个末端浮动按钮（单例）。本层是 ``ReaderView._text_browser`` 的子控件。
    """

    # 末端浮动按钮尺寸（与 PDF 叠加层一致）
    END_BUTTON_SIZE: int = 22
    # 右键「拖拽 vs 点击」判定阈值（像素位移）；小于该值视为点击（弹菜单）
    DRAG_THRESHOLD_PX: int = 4
    # 命中测试时纵向放宽容差（像素），使细划线也能被点中
    HIT_TOLERANCE_V_PX: float = 6.0

    def __init__(self, reader_view, text_browser) -> None:
        """构造文本模式标注叠加层。

        Args:
            reader_view: 持有本层的 ``ReaderView``（提供 _book / _renderer /
                _annotation_mode / _annotation_tool / _annotation_color 及
                _delete_annotation / _edit_annotation_comment /
                _change_annotation_color / _open_comment_dialog 回调）。
            text_browser: 被叠加的 ``QTextBrowser``（同时作为本层父控件）。
        """
        super().__init__(text_browser)
        self._reader_view = reader_view
        self._text_browser = text_browser

        # 默认透明穿透：文本选择 / 滚动正常
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation, False)

        # 标注存储（annotation_id -> Annotation，rect 为归一化坐标）
        self._annotations: dict[str, Annotation] = {}
        # 当前拖拽状态（None 表示无拖拽）
        self._drag: Optional[dict] = None
        # 激活态（仅标注模式 + 文本模式 + 有书时为真）
        self._active: bool = False
        # 末端浮动按钮（单例）
        self._end_button: Optional[QPushButton] = None
        self._end_button_ann_id: Optional[str] = None

        # 覆盖视口区域（与视口局部坐标一致），初始 0，激活 / resize 时同步
        self._sync_geometry()
        self.hide()

        # 监听文本浏览器（及其视口）resize，自动重定位（自包含，无需 reader_view 改动）
        self._text_browser.installEventFilter(self)

    # ============================================================
    # 几何 / 坐标换算
    # ============================================================
    def _sync_geometry(self) -> None:
        """把本层覆盖到文本浏览器视口区域（视口局部坐标 == 本层局部坐标）。"""
        vp = self._text_browser.viewport()
        if vp is not None:
            self.setGeometry(vp.geometry())

    def _get_content_size(self) -> tuple[float, float]:
        """返回全文档内容尺寸 (content_w, content_h)。

        宽度优先取 ``QTextDocument.textWidth()``（QTextBrowser 会把它设为视口宽度），
        回退 ``idealWidth()``，再回退视口宽度；高度取 ``document().size().height()``
        （全书内容高度，与滚动无关）。全部保证 >= 1，避免除零。
        """
        doc = self._text_browser.document()
        content_w = 1.0
        content_h = 1.0
        if doc is not None:
            tw = doc.textWidth()
            if tw is None or tw <= 0:
                tw = doc.idealWidth()
            if tw is not None and tw > 0:
                content_w = float(tw)
            ch = doc.size().height()
            if ch is not None and ch > 0:
                content_h = float(ch)
        # 兜底：文档尚未布局时退回视口尺寸
        vp = self._text_browser.viewport()
        if vp is not None:
            if content_w <= 1.0:
                content_w = max(float(vp.width()), 1.0)
            if content_h <= 1.0:
                content_h = max(float(vp.height()), 1.0)
        return content_w, content_h

    def _viewport_to_content(self, vx: float, vy: float) -> tuple[float, float]:
        """视口局部坐标 -> 内容坐标（加滚动条偏移）。"""
        hbar = self._text_browser.horizontalScrollBar()
        vbar = self._text_browser.verticalScrollBar()
        cx = vx + (hbar.value() if hbar is not None else 0)
        cy = vy + (vbar.value() if vbar is not None else 0)
        return cx, cy

    def _content_to_viewport(self, cx: float, cy: float) -> tuple[float, float]:
        """内容坐标 -> 视口局部坐标（减滚动条偏移）。"""
        hbar = self._text_browser.horizontalScrollBar()
        vbar = self._text_browser.verticalScrollBar()
        vx = cx - (hbar.value() if hbar is not None else 0)
        vy = cy - (vbar.value() if vbar is not None else 0)
        return vx, vy

    def _clamp01(self, value: float) -> float:
        return max(0.0, min(1.0, value))

    def _text_normalized_for(self, viewport_x: float, viewport_y: float) -> tuple[float, float]:
        """视口局部坐标 -> 归一化坐标 (nx, ny)，并 clamp 到 [0,1]。

        用于坐标数学测试与命中测试：先转内容坐标，再除以全文内容尺寸。
        """
        cx, cy = self._viewport_to_content(viewport_x, viewport_y)
        content_w, content_h = self._get_content_size()
        nx = self._clamp01(cx / content_w)
        ny = self._clamp01(cy / content_h)
        return nx, ny

    def _content_for_normalized(self, nx: float, ny: float) -> tuple[float, float]:
        """归一化坐标 -> 内容坐标 (cx, cy)。"""
        content_w, content_h = self._get_content_size()
        return nx * content_w, ny * content_h

    def viewport_for_normalized(self, nx: float, ny: float) -> tuple[float, float]:
        """归一化坐标 -> 当前视口局部坐标（供绘制 / 定位按钮）。"""
        cx, cy = self._content_for_normalized(nx, ny)
        return self._content_to_viewport(cx, cy)

    def virtual_page_at(self, viewport_y: float) -> int:
        """由视口局部 y 计算虚拟页码（0-99），与 reader_view._get_text_virtual_page
        对齐：取内容 y 的归一化值 *100 后 clamp。"""
        vbar = self._text_browser.verticalScrollBar()
        cy = viewport_y + (vbar.value() if vbar is not None else 0)
        _, content_h = self._get_content_size()
        ny = 0.0 if content_h <= 0 else self._clamp01(cy / content_h)
        return min(int(ny * 100), 99)

    # ============================================================
    # 激活 / 公共 API（reader_view 调用）
    # ============================================================
    def set_active(self, on: bool) -> None:
        """进入 / 退出标注模式叠加捕获。

        仅当 reader_view 处于文本模式（Epub/Txt 渲染器）且已打开书籍时生效；
        否则安全 no-op（保持隐藏 + 透明穿透）。
        """
        rv = self._reader_view
        is_text_mode = (
            rv is not None
            and rv._book is not None
            and isinstance(rv._renderer, (EpubRenderer, TxtRenderer))
        )
        if not on or not is_text_mode:
            self._active = False
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self._text_browser.viewport().setCursor(Qt.CursorShape.IBeamCursor)
            self._drag = None
            self.hide()
            # 未激活：末端按钮重定父到视口（穿透层下方，可点击）
            self._reparent_end_button()
            return

        self._active = True
        self._sync_geometry()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self._text_browser.viewport().setCursor(Qt.CursorShape.CrossCursor)
        self.show()
        # 激活：末端按钮重定父到本层（置顶，可点击）
        self._reparent_end_button()
        self.update()

    def add(self, ann: Annotation) -> None:
        """加入一条标注（存入私有归一化副本并触发重绘）。"""
        self._annotations[ann.annotation_id] = ann
        self.update()

    def refresh_item(self, ann: Annotation) -> None:
        """更新某条标注的内存副本并重绘（笔记/颜色变更后调用）。"""
        if ann.annotation_id in self._annotations:
            self._annotations[ann.annotation_id] = ann
            self.update()

    def remove(self, annotation_id: str) -> None:
        """移除某条标注；若其正绑定末端按钮则一并移除按钮。"""
        self._annotations.pop(annotation_id, None)
        if self._end_button_ann_id == annotation_id:
            self.hide_end_button()
        self.update()

    def clear(self) -> None:
        """清空全部标注与末端按钮。"""
        self._annotations.clear()
        self._drag = None
        self.hide_end_button()
        self.update()

    def rebuild(self) -> None:
        """清空并依据存储重新加载当前书籍的全部标注（开书 / 字体变更时调用）。"""
        self.clear()
        rv = self._reader_view
        if rv is None or rv._book is None:
            return
        if not isinstance(rv._renderer, (EpubRenderer, TxtRenderer)):
            return
        for ann in load_annotations(rv._book.book_id):
            self._annotations[ann.annotation_id] = ann
        self.update()

    def sync(self) -> None:
        """滚动 / resize / 字体变更后重定位并重绘。"""
        self._sync_geometry()
        self.update()

    # ============================================================
    # 末端浮动按钮（单例）
    # ============================================================
    def _end_button_parent(self) -> QWidget:
        """末端按钮的当前父控件：激活时为本层，未激活时为视口。"""
        if self._active:
            return self
        vp = self._text_browser.viewport()
        return vp if vp is not None else self

    def _reparent_end_button(self) -> None:
        """按当前激活态把末端按钮重定父，并保持坐标（视口局部 == 本层局部）。"""
        if self._end_button is None:
            return
        parent = self._end_button_parent()
        if self._end_button.parent() is not parent:
            self._end_button.setParent(parent)
        self._place_end_button()

    def _place_end_button(self) -> None:
        """把末端按钮定位到当前绑定标注末端的视口坐标。"""
        if self._end_button is None or self._end_button_ann_id is None:
            return
        ann = self._annotations.get(self._end_button_ann_id)
        if ann is None:
            return
        vx, vy = self.viewport_for_normalized(ann.rect[2], ann.rect[3])
        half = self.END_BUTTON_SIZE // 2
        self._end_button.move(int(round(vx - half)), int(round(vy - half)))
        self._end_button.show()

    def show_end_button(self, ann: Annotation) -> None:
        """在标注末端放置唯一一个浮动按钮（已存在则先移除，保证单例）。"""
        if self._end_button is not None:
            self.hide_end_button()

        button = QPushButton("✎", self._end_button_parent())
        button.setFixedSize(self.END_BUTTON_SIZE, self.END_BUTTON_SIZE)
        button.setToolTip("添加/编辑笔记")
        button.clicked.connect(
            lambda checked=False, a=ann: self._reader_view._open_comment_dialog(a)
        )
        self._end_button = button
        self._end_button_ann_id = ann.annotation_id
        self._place_end_button()

    def hide_end_button(self) -> None:
        """移除末端浮动按钮（若存在）。"""
        if self._end_button is not None:
            # 先脱离父控件（立即从控件树移除，避免 deleteLater 延时期间
            # findChildren 仍命中旧按钮），再异步析构
            try:
                self._end_button.setParent(None)
            except Exception:
                pass
            try:
                self._end_button.deleteLater()
            except Exception:
                pass
            self._end_button = None
        self._end_button_ann_id = None

    # ============================================================
    # 鼠标事件：拖拽画线 / 右键菜单
    # ============================================================
    def _is_blocked(self) -> bool:
        """非激活态（或非法上下文）时不处理标注鼠标手势。"""
        rv = self._reader_view
        if not self._active or rv is None:
            return True
        if rv._book is None or not isinstance(
            rv._renderer, (EpubRenderer, TxtRenderer)
        ):
            return True
        return False

    def mousePressEvent(self, event) -> None:
        if self._is_blocked():
            event.ignore()
            return
        if event.button() not in (
            Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton
        ):
            event.ignore()
            return
        # 左键仅在标注模式内处理；右键始终处理（含后续 drag/click 区分）
        if event.button() == Qt.MouseButton.LeftButton and not self._reader_view._annotation_mode:
            event.ignore()
            return

        pos = event.position().toPoint()
        self._drag = {
            "button": event.button(),
            "start_vx": pos.x(),
            "start_vy": pos.y(),
            "start_global": event.globalPosition().toPoint(),
            "preview": None,
        }
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag is None:
            event.ignore()
            return
        if not (event.buttons() & self._drag["button"]):
            event.ignore()
            return

        pos = event.position().toPoint()
        sx, sy = self._drag["start_vx"], self._drag["start_vy"]
        tool = self._reader_view._annotation_tool
        self._drag["preview"] = (sx, sy, pos.x(), pos.y(), tool)
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if self._drag is None:
            event.ignore()
            return
        drag = self._drag
        self._drag = None

        start_global = drag["start_global"]
        pos = event.position().toPoint()
        end_global = event.globalPosition().toPoint()
        dx = end_global.x() - start_global.x()
        dy = end_global.y() - start_global.y()
        displacement = (dx * dx + dy * dy) ** 0.5

        # 右键单击（位移 < 阈值）-> 命中测试弹菜单
        if drag["button"] == Qt.MouseButton.RightButton and \
                displacement < self.DRAG_THRESHOLD_PX:
            ann_id = self._hit_test(drag["start_vx"], drag["start_vy"])
            if ann_id is not None:
                self._show_context_menu(ann_id, end_global)
            self.update()
            event.accept()
            return

        # 位移过小视为无操作（左键单击 / 右键极小拖拽）
        if displacement < self.DRAG_THRESHOLD_PX:
            self.update()
            event.accept()
            return

        # 拖拽画线（左键模式内 或 右键拖拽）：提交标注
        self._commit_drag(drag, pos)
        self.update()
        event.accept()

    def _commit_drag(self, drag: dict, end_pos: QPoint) -> None:
        """由拖拽起止点构建 Annotation 并落库 + 通知面板。"""
        rv = self._reader_view
        if rv._book is None:
            return

        sx, sy = drag["start_vx"], drag["start_vy"]
        ex, ey = end_pos.x(), end_pos.y()
        # 起点归一化（用于虚拟页码与 rect）
        n0 = self._text_normalized_for(sx, sy)
        n1 = self._text_normalized_for(ex, ey)
        rect = (n0[0], n0[1], n1[0], n1[1])
        page = self.virtual_page_at(sy)

        ann = Annotation(
            annotation_id=uuid.uuid4().hex,
            book_id=rv._book.book_id,
            annotation_type=rv._annotation_tool,
            page=page,
            rect=rect,
            selected_text="",
            highlight_color=rv._annotation_color,
            comment="",
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        save_annotation(ann)
        self.add(ann)
        self.show_end_button(ann)
        rv.annotation_added.emit(ann)

    def _hit_test(self, vx: float, vy: float) -> Optional[str]:
        """返回包含该视口点的标注 id（用于右键单击命中判定）。"""
        cx, cy = self._viewport_to_content(vx, vy)
        content_w, content_h = self._get_content_size()
        tol_v = max(self.HIT_TOLERANCE_V_PX, content_h * 0.01)
        for ann in self._annotations.values():
            x0, y0, x1, y1 = ann.rect
            ax0, ax1 = min(x0, x1), max(x0, x1)
            ay0, ay1 = min(y0, y1), max(y0, y1)
            c_x0 = ax0 * content_w
            c_y0 = ay0 * content_h - tol_v
            c_x1 = ax1 * content_w
            c_y1 = ay1 * content_h + tol_v
            if c_x0 <= cx <= c_x1 and c_y0 <= cy <= c_y1:
                return ann.annotation_id
        return None

    def _build_context_menu(self, ann_id: str) -> QMenu:
        """构建右键菜单（删除 / 编辑笔记 / 改高亮色），动作连回 reader_view 回调。"""
        menu = QMenu(self)
        delete_action = menu.addAction("删除")
        edit_action = menu.addAction("编辑笔记")
        color_menu = menu.addMenu("改高亮色")
        for color_name in HIGHLIGHT_COLORS:
            act = color_menu.addAction(color_name)
            act.setData(color_name)
            act.triggered.connect(
                lambda checked, c=color_name, aid=ann_id: (
                    self._reader_view._change_annotation_color(aid, c)
                )
            )
        delete_action.triggered.connect(
            lambda checked, aid=ann_id: self._reader_view._delete_annotation(aid)
        )
        edit_action.triggered.connect(
            lambda checked, aid=ann_id: self._reader_view._edit_annotation_comment(aid)
        )
        return menu

    def _show_context_menu(self, ann_id: str, global_pos) -> None:
        menu = self._build_context_menu(ann_id)
        menu.exec(global_pos)

    # ============================================================
    # 滚轮：标注模式下仍允许滚动文本
    # ============================================================
    def wheelEvent(self, event) -> None:
        # 直接委托 QTextBrowser 处理（含普通滚动；覆盖 reader_view 的缩放分支属可接受的取舍）
        self._text_browser.wheelEvent(event)

    # ============================================================
    # 事件过滤器：文本浏览器 resize 时自动重定位
    # ============================================================
    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Resize:
            if watched is self._text_browser or watched is self._text_browser.viewport():
                self._sync_geometry()
                if self._active:
                    self._place_end_button()
                    self.update()
        return False

    # ============================================================
    # 绘制
    # ============================================================
    def _project_rect(self, ann: Annotation) -> tuple[float, float, float, float]:
        p0 = self.viewport_for_normalized(ann.rect[0], ann.rect[1])
        p1 = self.viewport_for_normalized(ann.rect[2], ann.rect[3])
        return p0[0], p0[1], p1[0], p1[1]

    def _text_highlight_segments(self, cx0: float, cy0: float, cx1: float, cy1: float):
        """文本感知高亮的逐行矩形（视口坐标）。

        遍历文档文字行，取与选区纵向重叠、且横向裁剪到选区范围的每一行，
        返回一条视口坐标矩形。用于 EPUB/TXT 高亮——让底色贴合文字行几何，
        而非整块蒙版（更像 Kindle / Adobe 的逐行高亮）。

        Args:
            cx0, cy0, cx1, cy1: 选区在**内容像素坐标**中的矩形（调用方负责展开 min/max）。
        Returns:
            list[tuple[float, float, float, float]]，视口局部坐标矩形
            (vx0, vy0, vx1, vy1)。无文字布局 / 无命中行则返回空列表（调用方回退整块）。
        """
        doc = self._text_browser.document()
        if doc is None:
            return []
        segments = []
        block = doc.firstBlock()
        while block.isValid():
            layout = block.layout()
            if layout is not None:
                top = layout.position().y()
                # 文档按 y 升序排列：当前块已在选区之下，后续块不再重叠，提前退出
                if top > cy1:
                    break
                for li in range(layout.lineCount()):
                    line = layout.lineAt(li)
                    lrect = line.rect()
                    ly0 = top + lrect.top()
                    ly1 = top + lrect.bottom()
                    if ly1 < cy0 or ly0 > cy1:
                        continue
                    lx0 = layout.position().x() + lrect.left()
                    lx1 = layout.position().x() + lrect.right()
                    seg_x0 = max(lx0, cx0)
                    seg_x1 = min(lx1, cx1)
                    if seg_x1 <= seg_x0:
                        continue
                    v0 = self._content_to_viewport(seg_x0, ly0)
                    v1 = self._content_to_viewport(seg_x1, ly1)
                    segments.append((v0[0], v0[1], v1[0], v1[1]))
            block = block.next()
        return segments

    def _draw_annotation(self, painter: QPainter, ann: Annotation) -> None:
        color_hex = HIGHLIGHT_COLORS.get(
            ann.highlight_color, HIGHLIGHT_COLORS["yellow"]
        )
        qcolor = QColor(color_hex)
        vx0, vy0, vx1, vy1 = self._project_rect(ann)
        x0, x1 = min(vx0, vx1), max(vx0, vx1)
        y0, y1 = min(vy0, vy1), max(vy0, vy1)

        if ann.annotation_type == "underline":
            # 划线：在选区底缘画一条横线（鼠标拖拽语义与 PDF 叠加层一致）
            pen = QPen(qcolor, 3)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            baseline = y1
            painter.drawLine(int(round(x0)), int(round(baseline)),
                             int(round(x1)), int(round(baseline)))
        else:  # highlight —— 文本感知逐行填色（EPUB/TXT）
            fill = QColor(qcolor)
            fill.setAlpha(120)
            painter.setBrush(fill)
            painter.setPen(QPen(qcolor, 1.5))
            content_w, content_h = self._get_content_size()
            cx0 = min(ann.rect[0], ann.rect[2]) * content_w
            cy0 = min(ann.rect[1], ann.rect[3]) * content_h
            cx1 = max(ann.rect[0], ann.rect[2]) * content_w
            cy1 = max(ann.rect[1], ann.rect[3]) * content_h
            segs = self._text_highlight_segments(cx0, cy0, cx1, cy1)
            if segs:
                for (vx0, vy0, vx1, vy1) in segs:
                    painter.drawRect(
                        int(round(min(vx0, vx1))), int(round(min(vy0, vy1))),
                        int(round(abs(vx1 - vx0))), int(round(abs(vy1 - vy0))),
                    )
            else:
                # 回退：无文字布局时整块矩形
                painter.drawRect(
                    int(round(x0)), int(round(y0)),
                    int(round(x1 - x0)), int(round(y1 - y0)),
                )

    def _draw_preview(self, painter: QPainter) -> None:
        preview = self._drag.get("preview") if self._drag else None
        if preview is None:
            return
        sx, sy, ex, ey, tool = preview
        color_hex = HIGHLIGHT_COLORS.get(
            self._reader_view._annotation_color, HIGHLIGHT_COLORS["yellow"]
        )
        qcolor = QColor(color_hex)
        x0, x1 = min(sx, ex), max(sx, ex)
        y0, y1 = min(sy, ey), max(sy, ey)

        if tool == "underline":
            pen = QPen(qcolor, 3)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawLine(int(round(x0)), int(round(y1)),
                             int(round(x1)), int(round(y1)))
        else:
            fill = QColor(qcolor)
            fill.setAlpha(120)
            painter.setBrush(fill)
            painter.setPen(QPen(qcolor, 1.5))
            csx0, csy0 = self._viewport_to_content(sx, sy)
            csx1, csy1 = self._viewport_to_content(ex, ey)
            ccx0, ccy0 = min(csx0, csx1), min(csy0, csy1)
            ccx1, ccy1 = max(csx0, csx1), max(csy0, csy1)
            segs = self._text_highlight_segments(ccx0, ccy0, ccx1, ccy1)
            if segs:
                for (vx0, vy0, vx1, vy1) in segs:
                    painter.drawRect(
                        int(round(min(vx0, vx1))), int(round(min(vy0, vy1))),
                        int(round(abs(vx1 - vx0))), int(round(abs(vy1 - vy0))),
                    )
            else:
                painter.drawRect(
                    int(round(x0)), int(round(y0)),
                    int(round(x1 - x0)), int(round(y1 - y0)),
                )

    def paintEvent(self, event) -> None:
        """绘制全部标注 + 当前拖拽预览（实时）。"""
        super().paintEvent(event)
        if not self._annotations and not (self._drag and self._drag.get("preview")):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for ann in self._annotations.values():
            self._draw_annotation(painter, ann)
        self._draw_preview(painter)
