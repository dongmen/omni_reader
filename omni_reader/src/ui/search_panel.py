"""OmniReader Lite - 搜索侧栏

功能：
- 右侧搜索面板，宽度约 280px
- 搜索输入框 + 结果列表
- 每条结果显示：页码 + 关键词高亮的上下文
- 点击结果跳转到对应位置
- "返回列表"按钮
"""

from typing import Optional

from PyQt6.QtCore import Qt, pyqtSignal, QThread
from PyQt6.QtGui import QColor, QTextCharFormat, QFont
from PyQt6.QtWidgets import (
    QDockWidget, QWidget, QVBoxLayout, QHBoxLayout,
    QLineEdit, QPushButton, QListWidget, QListWidgetItem,
    QLabel, QProgressBar,
)

from src.core.book_manager import Book, SearchResult
from src.core.search_engine import search
from src.renderers.base_renderer import BaseRenderer


class SearchWorker(QThread):
    """后台搜索线程。

    Signals:
        search_completed(list): 搜索完成，返回 SearchResult 列表
    """

    search_completed = pyqtSignal(list)

    def __init__(
        self,
        book: Book,
        renderer: BaseRenderer,
        keyword: str,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._book = book
        self._renderer = renderer
        self._keyword = keyword

    def run(self) -> None:
        """执行搜索。"""
        try:
            results = search(self._book, self._renderer, self._keyword)
            self.search_completed.emit(results)
        except Exception:
            self.search_completed.emit([])


class SearchPanel(QDockWidget):
    """搜索面板。

    Signals:
        result_clicked(int, float): 搜索结果被点击，参数为页码和位置
    """

    result_clicked = pyqtSignal(int, float)

    def __init__(self, parent=None) -> None:
        super().__init__("搜索", parent)
        self.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea)
        self.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetClosable
        )
        self.setMinimumWidth(240)
        self.setMaximumWidth(360)

        self._book: Optional[Book] = None
        self._renderer: Optional[BaseRenderer] = None
        self._search_worker: Optional[SearchWorker] = None
        self._results: list[SearchResult] = []

        self._init_ui()

    def _init_ui(self) -> None:
        """初始化 UI。"""
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        # 搜索输入栏
        search_layout = QHBoxLayout()

        self._search_input = QLineEdit()
        self._search_input.setPlaceholderText("输入关键词搜索...")
        self._search_input.returnPressed.connect(self._on_search)
        search_layout.addWidget(self._search_input)

        self._search_btn = QPushButton("搜索")
        self._search_btn.clicked.connect(self._on_search)
        search_layout.addWidget(self._search_btn)

        layout.addLayout(search_layout)

        # 进度指示
        self._progress_label = QLabel("")
        layout.addWidget(self._progress_label)

        # 结果列表
        self._result_list = QListWidget()
        self._result_list.itemClicked.connect(self._on_result_clicked)
        layout.addWidget(self._result_list)

        # 返回列表按钮（查看结果详情时显示）
        self._back_btn = QPushButton("← 返回列表")
        self._back_btn.hide()
        self._back_btn.clicked.connect(self._show_result_list)
        layout.addWidget(self._back_btn)

        self.setWidget(container)

    def set_book(self, book: Book, renderer: BaseRenderer) -> None:
        """设置当前书籍和渲染器。"""
        self._book = book
        self._renderer = renderer
        self._clear_results()

    def focus_search(self) -> None:
        """聚焦搜索输入框。"""
        self._search_input.setFocus()
        self._search_input.selectAll()

    # ============================================================
    # 内部方法
    # ============================================================

    def _on_search(self) -> None:
        """执行搜索。"""
        keyword = self._search_input.text().strip()
        if not keyword:
            return

        if self._book is None or self._renderer is None:
            return

        # 取消正在进行的搜索
        if self._search_worker is not None and self._search_worker.isRunning():
            self._search_worker.terminate()
            self._search_worker.wait(2000)

        self._clear_results()
        self._progress_label.setText("搜索中...")

        # 启动后台搜索
        self._search_worker = SearchWorker(
            self._book, self._renderer, keyword, self
        )
        self._search_worker.search_completed.connect(self._on_search_completed)
        self._search_worker.start()

    def _on_search_completed(self, results: list) -> None:
        """搜索完成回调。"""
        self._results = results
        self._progress_label.setText(f"找到 {len(results)} 个结果")

        for result in results:
            # 显示：页码 + 上下文
            page_text = f"第 {result.page + 1} 页"
            context = f"...{result.context_before}【{result.matched_text}】{result.context_after}..."
            display_text = f"{page_text}\n{context}"

            item = QListWidgetItem(display_text)
            item.setData(Qt.ItemDataRole.UserRole, result)
            self._result_list.addItem(item)

    def _on_result_clicked(self, item: QListWidgetItem) -> None:
        """搜索结果点击跳转。"""
        result = item.data(Qt.ItemDataRole.UserRole)
        if result:
            self.result_clicked.emit(result.page, result.position)

    def _show_result_list(self) -> None:
        """显示结果列表。"""
        self._result_list.show()
        self._back_btn.hide()

    def _clear_results(self) -> None:
        """清空搜索结果。"""
        self._results = []
        self._result_list.clear()
        self._progress_label.setText("")
