"""OmniReader Lite - 主窗口框架

功能：
- 工具栏 + 阅读区 + 状态栏
- 打开文件、导航开关、搜索、缩放、设置、最近阅读
- 状态栏：页码、进度条、字号调节
- 支持拖放文件打开
- 键盘事件：Space/PageUp/PageDown 翻页（连续模式为行级滚动）
- 打开文件后自动恢复阅读进度
- 缩放比例可编辑输入
"""

from pathlib import Path
from typing import Optional

from PyQt6.QtCore import Qt, QUrl, QSize, pyqtSignal, QThread
from PyQt6.QtGui import QAction, QKeySequence, QDragEnterEvent, QDropEvent, QIcon, QIntValidator
from PyQt6.QtWidgets import (
    QMainWindow, QApplication, QToolBar, QStatusBar, QFileDialog,
    QProgressBar, QLabel, QHBoxLayout, QWidget, QMessageBox,
    QSplitter, QComboBox, QPushButton, QLineEdit, QMenu, QToolButton,
)

from src.constants import (
    APP_NAME, DEFAULT_FONT_SIZE, DEFAULT_FONT_FAMILY, FONT_SIZE_MIN, FONT_SIZE_MAX,
    THEME_LIGHT,
    ZOOM_FIT_PAGE, ZOOM_FIT_WIDTH, ZOOM_FIT_CONTENT, ZOOM_CUSTOM,
    DEFAULT_ZOOM_MODE, ZOOM_PRESETS,
)
from src.renderers.epub_renderer import EpubRenderer
from src.renderers.txt_renderer import TxtRenderer
from src.renderers.pdf_reflow_renderer import PdfReflowRenderer
from src.core.book_manager import Book, open_book, identify_format
from src.core.progress_store import load_progress, save_progress, ReadingProgress
from src.core.history_store import (
    load_history, add_to_history, update_history_page, HistoryEntry,
)
from src.core.annotation_store import load_annotations
from src.core.annotation_exporter import export_json, export_markdown
from src.ui.reader_view import ReaderView, PdfScrollProxy
from src.ui.nav_panel import NavPanel
from src.ui.search_panel import SearchPanel
from src.ui.settings_dialog import SettingsDialog, JumpSlider
from src.ui.annotation_toolbar import AnnotationToolbar
from src.ui.annotation_panel import AnnotationPanel
from src.ui.styles import get_stylesheet


class BookLoaderWorker(QThread):
    """后台打开书籍（含可能的 MOBI/AZW3 转换），避免阻塞 UI（缺陷 D-3）。

    MOBI/AZW3 首次转换耗时 5–7 秒，原先在 ``open_book()`` 同步调用会令界面
    假死；此处放到独立线程，主线程仅负责打开前的状态提示与打开后的 UI 装配。
    """

    book_ready = pyqtSignal(object)   # Book
    book_error = pyqtSignal(str)      # 错误描述

    def __init__(self, file_path: str, parent=None) -> None:
        super().__init__(parent)
        self._file_path = file_path

    def run(self) -> None:
        """执行打开（含转换）。"""
        try:
            book = open_book(self._file_path)
            self.book_ready.emit(book)
        except Exception as e:  # noqa: BLE001 - 跨线程异常需转交主线程提示
            self.book_error.emit(str(e))


class MainWindow(QMainWindow):
    """OmniReader Lite 主窗口。"""

    book_opened = pyqtSignal(object)

    def __init__(self) -> None:
        super().__init__()
        self._current_book: Optional[Book] = None
        self._current_theme: str = THEME_LIGHT
        self._font_size: int = DEFAULT_FONT_SIZE
        self._font_family: str = DEFAULT_FONT_FAMILY
        self._zoom_mode: str = DEFAULT_ZOOM_MODE
        self._zoom_scale: float = 1.0
        # 扫描件文字加深强度（0=关闭），跨书保持
        self._pdf_enhance_strength: int = 0
        # 标注管理面板在 _init_dock_widgets 中创建；工具栏动作先行，故此处占位
        self._annotation_panel: Optional[AnnotationPanel] = None

        self._init_ui()
        self._init_toolbar()
        self._init_statusbar()
        self._init_dock_widgets()
        self._init_shortcuts()
        self._apply_theme(self._current_theme)

    def _init_ui(self) -> None:
        self.setWindowTitle(APP_NAME)
        self.resize(1024, 768)
        self.setAcceptDrops(True)

        self._reader_view = ReaderView(self)
        self.setCentralWidget(self._reader_view)

        # 设置窗口图标（开发态取 assets/icon.ico，打包态取 sys._MEIPASS 内资源）
        self._resolve_and_set_window_icon()

        # 安装 PDF 滚动代理（懒渲染 + 页码追踪）
        PdfScrollProxy.install(self._reader_view)

        self._reader_view.page_changed.connect(self._on_page_changed)
        self._reader_view.zoom_changed.connect(self._on_zoom_changed)

    def _resolve_and_set_window_icon(self) -> None:
        """解析图标路径并设置窗口图标。

        开发态：基于本文件位置（src/ui/main_window.py）向上两级到项目根，
        取 assets/icon.ico。
        打包态（PyInstaller）：图标由 build.spec 通过 datas 打入。
        onedir 下依赖与资源位于 <exe_dir>/_internal/，故图标实际路径为
        <exe_dir>/_internal/assets/icon.ico；onefile 下位于 sys._MEIPASS/assets/icon.ico。
        这里按多个候选路径兜底查找，命中第一个存在的即可，兼容两种打包模式。
        """
        import os
        import sys
        from pathlib import Path

        candidates: list[str] = []
        if getattr(sys, "frozen", False):
            exe_dir = os.path.dirname(sys.executable)
            meipass = getattr(sys, "_MEIPASS", exe_dir)
            for base in (meipass, exe_dir):
                candidates.append(os.path.join(base, "assets", "icon.ico"))
                candidates.append(os.path.join(base, "_internal", "assets", "icon.ico"))
        else:
            # main_window.py -> src/ui -> omni_reader(根)
            base = Path(__file__).resolve().parents[2]
            candidates.append(os.path.join(base, "assets", "icon.ico"))

        for icon_path in candidates:
            if os.path.exists(icon_path):
                self.setWindowIcon(QIcon(icon_path))
                break

    def _init_toolbar(self) -> None:
        toolbar = QToolBar("主工具栏")
        toolbar.setMovable(False)
        toolbar.setIconSize(QSize(20, 20))
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.addToolBar(toolbar)

        # 打开文件
        open_action = QAction("打开", self)
        open_action.setToolTip("打开电子书 (Ctrl+O)")
        open_action.setShortcut(QKeySequence("Ctrl+O"))
        open_action.triggered.connect(self._on_open_file)
        toolbar.addAction(open_action)
        self._open_action = open_action

        # 最近阅读菜单按钮
        self._recent_menu = QMenu("最近阅读", self)
        self._recent_button = QPushButton("最近阅读")
        self._recent_button.setMenu(self._recent_menu)
        self._recent_button.setFlat(True)
        self._recent_button.setStyleSheet("padding: 4px 8px;")
        self._recent_action = toolbar.addWidget(self._recent_button)
        self._refresh_recent_menu()

        toolbar.addSeparator()

        # 导航面板开关
        nav_action = QAction("导航", self)
        nav_action.setToolTip("显示/隐藏导航面板 (Ctrl+L)")
        nav_action.setShortcut(QKeySequence("Ctrl+L"))
        nav_action.setCheckable(True)
        nav_action.setChecked(False)
        nav_action.toggled.connect(self._toggle_nav_panel)
        toolbar.addAction(nav_action)
        self._nav_action = nav_action

        # 搜索面板开关
        search_action = QAction("搜索", self)
        search_action.setToolTip("显示/隐藏搜索面板 (Ctrl+F)")
        search_action.setShortcut(QKeySequence("Ctrl+F"))
        search_action.setCheckable(True)
        search_action.setChecked(False)
        search_action.toggled.connect(self._toggle_search_panel)
        toolbar.addAction(search_action)
        self._search_action = search_action

        toolbar.addSeparator()

        # ============================================================
        # 缩放控件
        # ============================================================
        self._zoom_combo = QComboBox()
        self._zoom_combo.setFixedWidth(110)
        self._zoom_combo.addItem("适合内容", ZOOM_FIT_CONTENT)
        self._zoom_combo.addItem("适合页面", ZOOM_FIT_PAGE)
        self._zoom_combo.addItem("适合宽度", ZOOM_FIT_WIDTH)
        self._zoom_combo.addItem("自定义比例", ZOOM_CUSTOM)

        default_idx = self._zoom_combo.findData(DEFAULT_ZOOM_MODE)
        if default_idx >= 0:
            self._zoom_combo.setCurrentIndex(default_idx)

        self._zoom_combo.currentIndexChanged.connect(self._on_zoom_mode_changed)
        toolbar.addWidget(self._zoom_combo)

        # 缩小按钮
        zoom_out_action = QAction("−", self)
        zoom_out_action.setToolTip("缩小 (Ctrl+-)")
        zoom_out_action.triggered.connect(self._on_zoom_out)
        toolbar.addAction(zoom_out_action)

        # 缩放比例可编辑输入框
        self._zoom_edit = QLineEdit("100%")
        self._zoom_edit.setFixedWidth(52)
        self._zoom_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._zoom_edit.setStyleSheet("font-size: 12px; padding: 1px 2px;")
        self._zoom_edit.returnPressed.connect(self._on_zoom_edit_confirmed)
        self._zoom_edit.editingFinished.connect(self._on_zoom_edit_confirmed)
        toolbar.addWidget(self._zoom_edit)

        # 放大按钮
        zoom_in_action = QAction("+", self)
        zoom_in_action.setToolTip("放大 (Ctrl++)")
        zoom_in_action.triggered.connect(self._on_zoom_in)
        toolbar.addAction(zoom_in_action)

        toolbar.addSeparator()

        # 设置
        settings_action = QAction("设置", self)
        settings_action.setToolTip("设置 (Ctrl+,)")
        settings_action.setShortcut(QKeySequence("Ctrl+,"))
        settings_action.triggered.connect(self._on_settings)
        toolbar.addAction(settings_action)

        # PDF 文字流式重排（路线 A：重排模式只读）
        reflow_action = QAction("重排", self)
        reflow_action.setToolTip("PDF 文字流式重排（只读）/ 切回原版分页")
        reflow_action.setCheckable(True)
        reflow_action.setChecked(False)
        reflow_action.toggled.connect(self._toggle_pdf_reflow)
        toolbar.addAction(reflow_action)
        self._reflow_action = reflow_action

        toolbar.addSeparator()

        # ============================================================
        # 标注功能（T02 模式工具条 + T03 标注列表面板/导出入口）
        # ============================================================
        self._annotation_toolbar = AnnotationToolbar(self)
        # 注意：标注工具条初始通过「action 可见性」隐藏（见下方 _annotation_toolbar_action），
        # 不要对 QWidgetAction 的默认控件直接 show()/hide()——在 QToolBar 中常不重新排布/不显示。
        self._annotation_toolbar.tool_changed.connect(
            self._reader_view.set_annotation_tool
        )
        self._annotation_toolbar.color_changed.connect(
            self._reader_view.set_annotation_color
        )
        self._annotation_toolbar.exit_mode_requested.connect(
            lambda: self._reader_view.set_annotation_mode(False)
        )
        # 标注增删 -> 刷新标注列表面板（面板尚未创建时安全跳过）
        self._reader_view.annotation_added.connect(self._on_annotation_changed)
        self._reader_view.annotation_removed.connect(self._on_annotation_changed)
        self._annotation_toolbar_action = toolbar.addWidget(self._annotation_toolbar)
        self._annotation_toolbar_action.setVisible(False)  # 初始隐藏标注工具条（用 action 可见性控制）

        annotate_action = QAction("标注模式", self)
        annotate_action.setToolTip("进入/退出标注模式 (划线/高亮)")
        annotate_action.setCheckable(True)
        annotate_action.setChecked(False)
        annotate_action.toggled.connect(self._toggle_annotation_mode)
        toolbar.addAction(annotate_action)
        self._annotate_action = annotate_action

        # 标注列表面板开关（面板本体在 _init_dock_widgets 创建，默认隐藏）
        annotation_list_action = QAction("标注列表", self)
        annotation_list_action.setToolTip("显示/隐藏标注列表面板（含导出）")
        annotation_list_action.setCheckable(True)
        annotation_list_action.setChecked(False)
        annotation_list_action.toggled.connect(self._toggle_annotation_panel)
        toolbar.addAction(annotation_list_action)
        self._annotation_list_action = annotation_list_action

        # ============================================================
        # 工具栏溢出折叠（竖屏/窄窗口下，放不下的项收进「…」菜单）
        # ============================================================
        self._toolbar = toolbar

        # 为可勾选工具按钮（标注模式/导航/搜索/标注列表）提供明确的「已选中」视觉，
        # 否则 checkable 动作在 QToolBar 上看不出是否进入。仅作用于主工具条自身。
        self._toolbar.setStyleSheet(
            "QToolButton:checked {"
            " background-color: #1e88e5;"
            " color: #ffffff;"
            " border-radius: 4px;"
            " padding: 2px 6px;"
            "}"
        )

        self._overflow_menu = QMenu("更多", self)
        self._overflow_btn = QToolButton(self)
        self._overflow_btn.setText("…")
        self._overflow_btn.setToolTip("更多工具")
        self._overflow_btn.setMenu(self._overflow_menu)
        self._overflow_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._overflow_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self._overflow_btn.setAutoRaise(True)
        self._overflow_action = toolbar.addWidget(self._overflow_btn)
        self._overflow_btn.setVisible(False)

        # 登记参与溢出的工具条项：除固定锚点（打开/最近阅读/标注工具条/省略号）
        # 外，其余项在窄窗口下均可收进「…」菜单
        fixed = {
            self._open_action,
            self._recent_action,
            self._annotation_toolbar_action,
            self._overflow_action,
        }
        self._overflow_actions = [a for a in toolbar.actions() if a not in fixed]

        # 初始按当前宽度整理一次；窗口显示后 resizeEvent 会再次触发
        self._update_toolbar_overflow()

    def _init_statusbar(self) -> None:
        statusbar = QStatusBar()
        self.setStatusBar(statusbar)

        self._page_label = QLabel("无打开文件")
        statusbar.addWidget(self._page_label)

        self._progress_bar = QProgressBar()
        self._progress_bar.setRange(0, 100)
        self._progress_bar.setValue(0)
        self._progress_bar.setFixedWidth(200)
        self._progress_bar.setFormat("%v%")
        statusbar.addPermanentWidget(self._progress_bar)

        font_widget = QWidget()
        font_layout = QHBoxLayout(font_widget)
        font_layout.setContentsMargins(8, 0, 8, 0)

        font_label = QLabel("字号:")
        font_layout.addWidget(font_label)

        self._font_slider = JumpSlider(Qt.Orientation.Horizontal)
        self._font_slider.setRange(FONT_SIZE_MIN, FONT_SIZE_MAX)
        self._font_slider.setValue(self._font_size)
        self._font_slider.setFixedWidth(120)
        self._font_slider.valueChanged.connect(self._on_font_size_changed)
        font_layout.addWidget(self._font_slider)

        self._font_size_label = QLabel(str(self._font_size))
        self._font_size_label.setFixedWidth(24)
        font_layout.addWidget(self._font_size_label)

        statusbar.addPermanentWidget(font_widget)

    def _init_dock_widgets(self) -> None:
        self._nav_panel = NavPanel(self)
        self._nav_panel.hide()
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self._nav_panel)
        self._nav_panel.navigate_to.connect(self._on_navigate_to)
        self._nav_panel.bookmark_jump.connect(self._on_bookmark_jump)

        self._search_panel = SearchPanel(self)
        self._search_panel.hide()
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self._search_panel)
        self._search_panel.result_clicked.connect(self._on_search_result_clicked)

        # 标注列表面板（按需弹出，默认隐藏）
        self._annotation_panel = AnnotationPanel(self._reader_view, self)
        self._annotation_panel.hide()
        self.addDockWidget(
            Qt.DockWidgetArea.RightDockWidgetArea, self._annotation_panel
        )
        self._annotation_panel.export_requested.connect(self._on_annotation_export)
        self._annotation_panel.visibilityChanged.connect(
            self._on_annotation_panel_visibility_changed
        )

    def _init_shortcuts(self) -> None:
        pass

    def _apply_theme(self, theme: str) -> None:
        self._current_theme = theme
        self.setStyleSheet(get_stylesheet(theme))
        # 同步主题到阅读区，使底部半行遮罩跟随主题背景色
        if self._reader_view is not None:
            self._reader_view.set_theme(theme)

    # ============================================================
    # 最近阅读菜单
    # ============================================================

    def _refresh_recent_menu(self) -> None:
        """刷新最近阅读菜单。"""
        self._recent_menu.clear()
        entries = load_history()

        if not entries:
            empty_action = self._recent_menu.addAction("（无最近阅读）")
            empty_action.setEnabled(False)
            return

        for entry in entries:
            # 检查文件是否还存在
            path = Path(entry.file_path)
            if not path.exists():
                continue

            label = f"{entry.title} — {path.name}"
            action = self._recent_menu.addAction(label)
            action.setToolTip(entry.file_path)
            action.setData(entry.file_path)
            action.triggered.connect(self._on_recent_book_clicked)

    def _on_recent_book_clicked(self) -> None:
        """点击最近阅读的书籍。"""
        action = self.sender()
        if action is None:
            return
        file_path = action.data()
        if file_path and Path(file_path).exists():
            self._load_book(file_path)

    # ============================================================
    # 键盘事件
    # ============================================================

    def keyPressEvent(self, event) -> None:
        if self._current_book is None:
            super().keyPressEvent(event)
            return

        modifiers = event.modifiers()
        key = event.key()

        if modifiers & Qt.KeyboardModifier.ControlModifier:
            if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
                self._on_zoom_in()
                return
            elif key == Qt.Key.Key_Minus:
                self._on_zoom_out()
                return

        # 导航键：委托给 ReaderView 处理（PDF 连续滚动 / EPUB 章节内滚动+跳转）
        if key in (Qt.Key.Key_Space, Qt.Key.Key_PageDown, Qt.Key.Key_Down,
                   Qt.Key.Key_PageUp, Qt.Key.Key_Up,
                   Qt.Key.Key_Left, Qt.Key.Key_Right,
                   Qt.Key.Key_Home, Qt.Key.Key_End):
            if self._reader_view.handle_key_navigation(key):
                return

        super().keyPressEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            for url in urls:
                if url.isLocalFile():
                    try:
                        identify_format(url.toLocalFile())
                        event.acceptProposedAction()
                        return
                    except ValueError:
                        continue
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        urls = event.mimeData().urls()
        for url in urls:
            if url.isLocalFile():
                file_path = url.toLocalFile()
                try:
                    identify_format(file_path)
                    self._load_book(file_path)
                    return
                except ValueError:
                    continue

    def closeEvent(self, event) -> None:
        self._save_current_progress()
        if self._reader_view:
            self._reader_view.close_book()
        super().closeEvent(event)

    # ============================================================
    # 操作槽
    # ============================================================

    def _on_open_file(self) -> None:
        file_filter = "电子书 (*.pdf *.epub *.mobi *.azw3 *.txt);;所有文件 (*.*)"
        file_path, _ = QFileDialog.getOpenFileName(
            self, "打开电子书", "", file_filter
        )
        if file_path:
            self._load_book(file_path)

    def _load_book(self, file_path: str) -> None:
        """加载并打开一本书（转换放到后台线程，避免界面假死，缺陷 D-3）。"""
        try:
            self._save_current_progress()
        except Exception:
            pass
        if self._reader_view:
            self._reader_view.close_book()

        # 启动后台加载：MOBI/AZW3 首次转换 5–7s，必须离开主线程
        self.statusBar().showMessage(
            f"正在打开：{Path(file_path).name} …（首次转换 MOBI 可能较慢）"
        )
        self._set_busy(True)
        self._pending_file_path = file_path
        self._loader = BookLoaderWorker(file_path)
        self._loader.book_ready.connect(self._on_book_ready)
        self._loader.book_error.connect(self._on_book_error)
        self._loader.finished.connect(self._on_loader_finished)
        self._loader.start()

    def _set_busy(self, busy: bool) -> None:
        """切换加载中状态：禁用打开动作并显示等待光标。"""
        if self._open_action is not None:
            self._open_action.setEnabled(not busy)
        if busy:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        else:
            QApplication.restoreOverrideCursor()

    def _on_loader_finished(self) -> None:
        """后台线程结束：清除忙碌状态与状态栏提示。"""
        self._set_busy(False)
        self.statusBar().clearMessage()

    def _on_book_ready(self, book: Book) -> None:
        """后台打开成功：在主线程装配 UI。"""
        try:
            self._finish_load(book)
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "打开失败", f"无法打开文件：\n{e}")

    def _on_book_error(self, msg: str) -> None:
        """后台打开失败：展示真实错误（修缺陷 D-4，含 DRM 提示）。"""
        QMessageBox.critical(self, "打开失败", f"无法打开文件：\n{msg}")

    def _finish_load(self, book: Book) -> None:
        """在主线程完成书籍 UI 装配（在后台线程打开成功后调用）。"""
        self._current_book = book

        # 加载阅读进度
        progress = load_progress(book.book_id)
        initial_page = 0
        if progress:
            initial_page = progress.current_page

        # 显示书籍
        self._reader_view.open_book(book, initial_page)

        # 加载目录和书签
        self._nav_panel.load_book(book, self._reader_view.get_renderer())

        # 关联搜索面板（必须在 open_book 后调用，此时 renderer 已就绪）
        self._search_panel.set_book(book, self._reader_view.get_renderer())

        # 标注列表面板切换到新书（面板可能隐藏，刷新仍需执行）
        if self._annotation_panel is not None:
            self._annotation_panel.set_book_id(book.book_id)

        # 更新状态栏
        self._update_page_info()
        self.setWindowTitle(f"{APP_NAME} - {book.title}")

        # 添加到阅读历史
        add_to_history(
            file_path=self._pending_file_path,
            title=book.title,
            author=book.author,
            fmt=book.format,
            book_id=book.book_id,
            last_page=initial_page,
        )
        self._refresh_recent_menu()

        self.book_opened.emit(book)

    def _save_current_progress(self) -> None:
        if self._current_book is None:
            return

        current_page = self._reader_view.get_current_page()
        scroll_pos = self._reader_view.get_scroll_position()

        progress = ReadingProgress(
            book_id=self._current_book.book_id,
            current_page=current_page,
            scroll_position=scroll_pos,
            current_chapter="",
            updated_at="",
        )
        save_progress(progress)

        # 更新阅读历史中的页码
        update_history_page(self._current_book.file_path, current_page)

    def _on_page_changed(self, page: int) -> None:
        self._update_page_info()
        self._save_current_progress()

    def _update_page_info(self) -> None:
        if self._current_book is None:
            self._page_label.setText("无打开文件")
            self._progress_bar.setValue(0)
            return

        renderer = self._reader_view.get_renderer()
        is_text_mode = isinstance(renderer, (EpubRenderer, TxtRenderer, PdfReflowRenderer))

        if is_text_mode:
            # EPUB/TXT：显示阅读进度百分比（滚动位置）
            virtual_page = self._reader_view.get_current_page()  # 0-99
            self._page_label.setText(f"进度 {virtual_page}%")
            self._progress_bar.setValue(virtual_page)
        else:
            # PDF：显示实际页码
            current = self._reader_view.get_current_page()
            total = self._reader_view.get_page_count()
            self._page_label.setText(f"第 {current + 1} 页 / 共 {total} 页")
            if total > 0:
                progress = int((current + 1) / total * 100)
                self._progress_bar.setValue(progress)

    def _on_font_size_changed(self, size: int) -> None:
        self._font_size = size
        self._font_size_label.setText(str(size))
        if self._reader_view:
            self._reader_view.set_font_size(size)

    def _toggle_nav_panel(self, checked: bool) -> None:
        if checked:
            self._nav_panel.show()
        else:
            self._nav_panel.hide()

    # ============================================================
    # 标注模式
    # ============================================================

    def _toggle_annotation_mode(self, checked: bool) -> None:
        """标注模式开关：进入/退出模式并显隐标注工具条。"""
        self._reader_view.set_annotation_mode(checked)
        # 切换整个工具栏条目（含其内嵌控件）的可见性，比直接对 QWidgetAction
        # 默认控件 show()/hide() 更可靠——后者在 QToolBar 中常出现不重新排布/不显示。
        self._annotation_toolbar_action.setVisible(checked)
        # 标注工具条显隐会改变工具栏占用宽度，重新整理溢出折叠
        self._update_toolbar_overflow()

    def _toggle_pdf_reflow(self, checked: bool) -> None:
        """切换 PDF 文字流式重排（路线 A：重排模式标注只读）。"""
        book = getattr(self._reader_view, "_book", None) or self._current_book
        if book is None or book.format != "pdf":
            if checked:
                QMessageBox.information(self, "无法重排", "当前书籍不支持重排")
                self._reflow_action.setChecked(False)
            return

        self._reader_view.set_pdf_reflow(checked)
        if checked:
            renderer = getattr(self._reader_view, "_renderer", None)
            if (
                isinstance(renderer, PdfReflowRenderer)
                and getattr(renderer, "ocr_started", False)
                and not getattr(self, "_ocr_cache_notice_shown", False)
            ):
                QMessageBox.information(
                    self,
                    "扫描页 OCR",
                    "扫描页首次识别较慢，结果会缓存到 userdata/cache/ocr/，"
                    "再次打开即可秒开。",
                )
                self._ocr_cache_notice_shown = True
        if checked and self._annotate_action.isChecked():
            self._annotate_action.setChecked(False)
        # 重排模式只读：禁用标注模式入口，关闭重排后恢复
        self._annotate_action.setEnabled(not checked)
        self._update_page_info()

    # ============================================================
    # 工具栏溢出折叠
    # ============================================================
    def _update_toolbar_overflow(self) -> None:
        """窄窗口下把放不下的「可溢出」工具条项收进「…」菜单。

        采用各 action 对应控件的自然宽度（``widgetForAction().sizeHint()``）
        做累计判断，与布局/平台无关，避免依赖 ``actionGeometry`` 在溢出态下的
        不可靠取值。同一 ``QAction`` 对象在工具栏与菜单间迁移，保留文本/图标/
        checkable 状态与全部连接。固定锚点（打开/最近阅读/标注工具条/省略号）
        始终保留在工具栏。
        """
        toolbar = self._toolbar
        if toolbar is None or not toolbar.isVisible() or toolbar.width() <= 0:
            return

        ellipsis_action = self._overflow_action
        menu = self._overflow_menu
        overflowable = set(self._overflow_actions)

        # 1) 复位：把所有可溢出项从菜单迁回工具栏（插到省略号前），并设为可见
        for act in self._overflow_actions:
            menu.removeAction(act)
            toolbar.insertAction(ellipsis_action, act)
            act.setVisible(True)

        # 各 action 的宽度估计：优先采用工具栏已布局的真实几何（actionGeometry，
        # x>0 表示已正常排布），这样未溢出时判定精确；对被裁切（x==0）的项退回
        # 控件 sizeHint。隐藏的 action（如未进入标注模式时的标注工具条）不占空间。
        # 注意用 QAction 自身可见性判断，而非工具按钮的屏幕可见性。
        def nat_w(act) -> int:
            if not act.isVisible():
                return 0
            geo = toolbar.actionGeometry(act)
            if not geo.isNull() and geo.x() > 0:
                return max(geo.width(), 1)
            w = toolbar.widgetForAction(act)
            if w is None:
                return 24
            return max(w.sizeHint().width(), 1)

        ellipsis_w = max(self._overflow_btn.sizeHint().width(), 1)
        available = toolbar.width() - ellipsis_w - 6
        if available < ellipsis_w:
            # 连省略号都放不下时不折叠，避免误收
            self._overflow_btn.setVisible(False)
            return

        # 2) 按工具栏顺序累计自然宽度，超出可用区即可溢出项起收进菜单，
        #    其后的可溢出项一并收起
        overflowed: list = []
        used = 0
        started = False
        for act in list(toolbar.actions()):
            if act is ellipsis_action:
                continue
            w = nat_w(act)
            if started:
                if act in overflowable:
                    overflowed.append(act)
                continue
            if act in overflowable and used + w > available:
                started = True
                overflowed.append(act)
                continue
            used += w

        # 3) 迁移溢出的项到菜单，并按需显隐省略号
        for act in overflowed:
            toolbar.removeAction(act)
            menu.addAction(act)
        self._overflow_btn.setVisible(bool(overflowed))

    def resizeEvent(self, event) -> None:
        """窗口尺寸变化（含竖屏/横屏切换）时重新整理工具条溢出折叠。"""
        super().resizeEvent(event)
        self._update_toolbar_overflow()

    def _on_annotation_changed(self, *args) -> None:
        """标注增删回调：刷新标注列表面板（面板未创建时安全跳过）。

        标注本身已由 ``annotation_store`` 在阅读区侧持久化，这里只做视图同步。
        """
        if self._annotation_panel is not None:
            self._annotation_panel.refresh()

    def _toggle_annotation_panel(self, checked: bool) -> None:
        """标注列表面板开关。"""
        if self._annotation_panel is None:
            return
        if checked:
            self._annotation_panel.refresh()
            self._annotation_panel.show()
        else:
            self._annotation_panel.hide()

    def _on_annotation_panel_visibility_changed(self, visible: bool) -> None:
        """面板显隐变化时同步工具栏开关状态（避免信号回环）。"""
        action = getattr(self, "_annotation_list_action", None)
        if action is None or action.isChecked() == visible:
            return
        action.blockSignals(True)
        action.setChecked(visible)
        action.blockSignals(False)

    def _on_annotation_export(self, fmt: str, book_id: str) -> None:
        """执行标注导出（Markdown / JSON）到系统文档库。

        Args:
            fmt: ``"md"`` 或 ``"json"``。
            book_id: 书籍 ID（由面板给出）。
        """
        book = getattr(self._reader_view, "_book", None) or self._current_book
        if book is None or not book_id:
            self.statusBar().showMessage("标注导出失败：未打开书籍", 5000)
            return

        try:
            annotations = load_annotations(book_id)
            if fmt == "md":
                file_path = export_markdown(book, annotations)
            elif fmt == "json":
                file_path = export_json(book, annotations)
            else:
                self.statusBar().showMessage(
                    f"标注导出失败：未知格式 {fmt}", 5000
                )
                return
        except Exception as e:
            self.statusBar().showMessage(f"标注导出失败：{e}", 5000)
            return

        QMessageBox.information(
            self, "导出完成", f"标注已导出到：\n{file_path}"
        )

    def _toggle_search_panel(self, checked: bool) -> None:
        if checked:
            self._search_panel.show()
            self._search_panel.focus_search()
        else:
            self._search_panel.hide()

    # ============================================================
    # 缩放操作
    # ============================================================

    def _on_zoom_mode_changed(self, index: int) -> None:
        mode = self._zoom_combo.itemData(index)
        if mode == ZOOM_CUSTOM:
            self._reader_view.set_zoom_mode(ZOOM_CUSTOM, self._zoom_scale)
        else:
            self._reader_view.set_zoom_mode(mode)

    def _on_zoom_in(self) -> None:
        self._reader_view.zoom_in()

    def _on_zoom_out(self) -> None:
        self._reader_view.zoom_out()

    def _on_zoom_edit_confirmed(self) -> None:
        """用户在缩放输入框中按 Enter 或编辑完成时触发。"""
        text = self._zoom_edit.text().strip().rstrip("%")
        try:
            scale = float(text) / 100.0
            scale = max(0.1, min(scale, 10.0))
        except ValueError:
            # 输入无效，恢复显示当前值
            self._update_zoom_edit_display(self._zoom_mode, self._zoom_scale)
            return

        self._zoom_mode = ZOOM_CUSTOM
        self._zoom_scale = scale
        self._reader_view.set_zoom_mode(ZOOM_CUSTOM, scale)

        # 更新下拉框
        self._zoom_combo.blockSignals(True)
        idx = self._zoom_combo.findData(ZOOM_CUSTOM)
        if idx >= 0:
            self._zoom_combo.setCurrentIndex(idx)
        self._zoom_combo.blockSignals(False)

    def _update_zoom_edit_display(self, mode: str, scale: float) -> None:
        """更新缩放输入框的显示文本。"""
        if mode == ZOOM_CUSTOM:
            self._zoom_edit.setText(f"{int(scale * 100)}%")
        elif mode == ZOOM_FIT_PAGE:
            self._zoom_edit.setText("页面")
        elif mode == ZOOM_FIT_WIDTH:
            self._zoom_edit.setText("宽度")
        elif mode == ZOOM_FIT_CONTENT:
            self._zoom_edit.setText("内容")
        else:
            self._zoom_edit.setText("100%")

    def _on_zoom_changed(self, mode: str, scale: float) -> None:
        """缩放模式或比例变化回调。"""
        self._zoom_mode = mode
        self._zoom_scale = scale

        # 更新下拉框
        self._zoom_combo.blockSignals(True)
        idx = self._zoom_combo.findData(mode)
        if idx >= 0:
            self._zoom_combo.setCurrentIndex(idx)
        self._zoom_combo.blockSignals(False)

        # 更新缩放输入框
        self._update_zoom_edit_display(mode, scale)

    # ============================================================
    # 其他操作槽
    # ============================================================

    def _on_settings(self) -> None:
        dialog = SettingsDialog(
            self,
            current_theme=self._current_theme,
            current_font_size=self._font_size,
            current_font_family=self._font_family,
            current_enhance=self._pdf_enhance_strength,
        )
        if dialog.exec() == SettingsDialog.DialogCode.Accepted:
            theme = dialog.get_selected_theme()
            font_size = dialog.get_font_size()
            font_family = dialog.get_font_family()
            crop_mode = dialog.get_crop_mode()
            enhance = dialog.get_enhance_strength()

            if theme != self._current_theme:
                self._apply_theme(theme)

            if font_size != self._font_size:
                self._font_size = font_size
                self._font_slider.setValue(font_size)

            if font_family != self._font_family:
                self._font_family = font_family

            if self._reader_view:
                self._reader_view.set_font_family(font_family)
                self._reader_view.set_font_size(font_size)
                self._reader_view.set_crop_mode(crop_mode)

            if enhance != self._pdf_enhance_strength:
                self._pdf_enhance_strength = enhance
                if self._reader_view:
                    self._reader_view.set_pdf_enhance_strength(enhance)

    def _on_navigate_to(self, page: int) -> None:
        if self._reader_view:
            self._reader_view.go_to_page(page)

    def _on_bookmark_jump(self, page: int, position: float) -> None:
        if self._reader_view:
            self._reader_view.go_to_page(page)

    def _on_search_result_clicked(self, page: int, position: float) -> None:
        if self._reader_view:
            self._reader_view.go_to_page(page)

    # ============================================================
    # 公共接口
    # ============================================================

    def get_current_book(self) -> Optional[Book]:
        return self._current_book

    def get_reader_view(self) -> ReaderView:
        return self._reader_view
