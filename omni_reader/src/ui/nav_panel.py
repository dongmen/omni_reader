"""OmniReader Lite - 导航侧栏（目录+书签）

功能：
- 左侧导航侧栏，宽度约 240px
- 双 Tab：目录（QTreeWidget）+ 书签（QListWidget）
- 目录项点击跳转
- 书签支持添加/删除/重命名
- 可展开/收起
"""

from typing import Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QDockWidget, QTreeWidget, QTreeWidgetItem, QListWidget,
    QListWidgetItem, QTabWidget, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLineEdit, QMenu, QInputDialog, QLabel,
)

from src.constants import HIGHLIGHT_COLORS
from src.core.book_manager import Book, TocItem, Bookmark
from src.core.annotation_store import load_bookmarks, save_bookmark, delete_bookmark
from src.renderers.base_renderer import BaseRenderer


class NavPanel(QDockWidget):
    """导航侧栏。

    Signals:
        navigate_to(int): 目录项被点击，参数为页码
        bookmark_jump(int, float): 书签被点击，参数为页码和位置
    """

    navigate_to = pyqtSignal(int)
    bookmark_jump = pyqtSignal(int, float)

    def __init__(self, parent=None) -> None:
        super().__init__("导航", parent)
        self.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea)
        self.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetClosable
        )
        self.setMinimumWidth(220)
        self.setMaximumWidth(320)

        self._book: Optional[Book] = None
        self._renderer: Optional[BaseRenderer] = None
        self._bookmarks: list[Bookmark] = []

        self._init_ui()

    def _init_ui(self) -> None:
        """初始化 UI。"""
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Tab 容器
        self._tab_widget = QTabWidget()
        layout.addWidget(self._tab_widget)

        # 目录 Tab
        self._toc_widget = QWidget()
        toc_layout = QVBoxLayout(self._toc_widget)
        toc_layout.setContentsMargins(4, 4, 4, 4)

        self._toc_tree = QTreeWidget()
        self._toc_tree.setHeaderHidden(True)
        self._toc_tree.itemClicked.connect(self._on_toc_item_clicked)
        toc_layout.addWidget(self._toc_tree)

        self._tab_widget.addTab(self._toc_widget, "目录")

        # 书签 Tab
        self._bookmark_widget = QWidget()
        bm_layout = QVBoxLayout(self._bookmark_widget)
        bm_layout.setContentsMargins(4, 4, 4, 4)

        # 书签操作栏
        bm_toolbar = QHBoxLayout()
        self._add_bookmark_btn = QPushButton("+ 添加书签")
        self._add_bookmark_btn.clicked.connect(self._on_add_bookmark)
        bm_toolbar.addWidget(self._add_bookmark_btn)
        bm_toolbar.addStretch()
        bm_layout.addLayout(bm_toolbar)

        # 书签列表
        self._bookmark_list = QListWidget()
        self._bookmark_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._bookmark_list.customContextMenuRequested.connect(self._on_bookmark_context_menu)
        self._bookmark_list.itemDoubleClicked.connect(self._on_bookmark_double_clicked)
        bm_layout.addWidget(self._bookmark_list)

        self._tab_widget.addTab(self._bookmark_widget, "书签")

        self.setWidget(container)

    def load_book(self, book: Book, renderer: Optional[BaseRenderer] = None) -> None:
        """加载书籍的目录和书签。

        Args:
            book: Book 数据对象
            renderer: 渲染器实例（用于获取目录）
        """
        self._book = book
        self._renderer = renderer

        # 加载目录
        self._load_toc()

        # 加载书签
        self._load_bookmarks()

    def update_toc(self) -> None:
        """更新目录显示。"""
        self._load_toc()

    def update_bookmarks(self) -> None:
        """更新书签显示。"""
        self._load_bookmarks()

    def add_bookmark_at(self, page: int, position: float = 0.0) -> None:
        """在指定位置添加书签。

        Args:
            page: 页码
            position: 位置
        """
        if self._book is None:
            return

        from datetime import datetime, timezone
        import uuid

        bookmark = Bookmark(
            bookmark_id=str(uuid.uuid4()),
            book_id=self._book.book_id,
            name=f"书签 {page + 1}",
            page=page,
            position=position,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        save_bookmark(bookmark)
        self._load_bookmarks()

    # ============================================================
    # 内部方法
    # ============================================================

    def _load_toc(self) -> None:
        """加载目录到树形控件。"""
        self._toc_tree.clear()

        if self._renderer is None:
            return

        toc = self._renderer.get_toc()
        if not toc:
            item = QTreeWidgetItem(self._toc_tree, ["（无目录信息）"])
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
            return

        for toc_item in toc:
            self._add_toc_item(self._toc_tree, toc_item)

        self._toc_tree.expandAll()

    def _add_toc_item(self, parent, toc_item: TocItem) -> None:
        """递归添加目录项。"""
        tree_item = QTreeWidgetItem(parent, [toc_item.title])
        tree_item.setData(0, Qt.ItemDataRole.UserRole, toc_item.page)

        for child in toc_item.children:
            self._add_toc_item(tree_item, child)

    def _load_bookmarks(self) -> None:
        """加载书签列表。"""
        self._bookmark_list.clear()

        if self._book is None:
            return

        self._bookmarks = load_bookmarks(self._book.book_id)

        for bm in self._bookmarks:
            display_text = f"{bm.name} (第{bm.page + 1}页)"
            item = QListWidgetItem(display_text)
            item.setData(Qt.ItemDataRole.UserRole, bm)
            self._bookmark_list.addItem(item)

    def _on_toc_item_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        """目录项点击跳转。"""
        page = item.data(0, Qt.ItemDataRole.UserRole)
        if page is not None and isinstance(page, int):
            self.navigate_to.emit(page)

    def _on_add_bookmark(self) -> None:
        """添加书签。"""
        if self._book is None:
            return

        # 弹出输入框让用户输入书签名称
        name, ok = QInputDialog.getText(
            self, "添加书签", "书签名称:", text=f"书签"
        )
        if ok and name:
            # 默认在当前页添加
            from datetime import datetime, timezone
            import uuid

            bookmark = Bookmark(
                bookmark_id=str(uuid.uuid4()),
                book_id=self._book.book_id,
                name=name,
                page=0,
                position=0.0,
                created_at=datetime.now(timezone.utc).isoformat(),
            )
            save_bookmark(bookmark)
            self._load_bookmarks()

    def _on_bookmark_double_clicked(self, item: QListWidgetItem) -> None:
        """书签双击跳转。"""
        bookmark = item.data(Qt.ItemDataRole.UserRole)
        if bookmark:
            self.bookmark_jump.emit(bookmark.page, bookmark.position)

    def _on_bookmark_context_menu(self, pos) -> None:
        """书签右键菜单。"""
        item = self._bookmark_list.itemAt(pos)
        if item is None:
            return

        bookmark = item.data(Qt.ItemDataRole.UserRole)
        if bookmark is None:
            return

        menu = QMenu(self)
        rename_action = menu.addAction("重命名")
        delete_action = menu.addAction("删除")

        action = menu.exec(self._bookmark_list.mapToGlobal(pos))

        if action == rename_action:
            new_name, ok = QInputDialog.getText(
                self, "重命名书签", "新名称:", text=bookmark.name
            )
            if ok and new_name:
                bookmark.name = new_name
                save_bookmark(bookmark)
                self._load_bookmarks()

        elif action == delete_action:
            delete_bookmark(bookmark.bookmark_id, bookmark.book_id)
            self._load_bookmarks()
