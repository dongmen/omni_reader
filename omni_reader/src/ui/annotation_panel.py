"""OmniReader Lite - 标注管理面板

设计依据：`docs/annotation_design.md` §6.3 / §10.3。

职责：
- 按需弹出（默认隐藏，不常驻）的 ``QDockWidget``，列出当前书籍的全部标注
  （列：页码 / 类型 / 颜色 / 笔记摘要）；
- 提供 删除 / 编辑笔记 / 导出 Markdown / 导出 JSON / 关闭；
- 通过 ``reader_view.annotation_added`` 与 ``annotation_removed`` 保持与阅读区同步；
- 导出动作只发信号 ``export_requested(fmt, book_id)``，落盘由 MainWindow 调用
  ``annotation_exporter`` 完成（面板不直接依赖导出实现）。
"""

from typing import Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor
from PyQt6.QtWidgets import (
    QAbstractItemView, QDialog, QDockWidget, QHBoxLayout, QHeaderView,
    QLabel, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from src.constants import HIGHLIGHT_COLORS
from src.core.annotation_store import (
    delete_annotation, load_annotations, update_annotation,
)
from src.core.book_manager import Annotation
from src.ui.annotation_toolbar import CommentDialog


# 标注类型 -> 中文标签（与 annotation_exporter.TYPE_LABELS 语义一致）
TYPE_LABELS: dict[str, str] = {
    "underline": "划线",
    "highlight": "高亮",
}

# 笔记摘要最大显示长度
_SUMMARY_MAX_LEN: int = 40


class AnnotationPanel(QDockWidget):
    """标注管理面板（按需弹出，默认隐藏）。

    Signals:
        export_requested(str, str): 导出请求，参数为 (fmt, book_id)，
            ``fmt`` 取 ``"md"`` 或 ``"json"``。
    """

    export_requested = pyqtSignal(str, str)

    #: 列索引
    COL_PAGE: int = 0
    COL_TYPE: int = 1
    COL_COLOR: int = 2
    COL_SUMMARY: int = 3

    def __init__(self, reader_view=None, parent=None) -> None:
        """初始化面板。

        Args:
            reader_view: ``ReaderView`` 实例（可为 None，便于单测）。
            parent: 父窗口。
        """
        super().__init__("标注列表", parent)
        self.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea
            | Qt.DockWidgetArea.RightDockWidgetArea
            | Qt.DockWidgetArea.BottomDockWidgetArea
        )
        self.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetClosable
            | QDockWidget.DockWidgetFeature.DockWidgetFloatable
        )
        self.setMinimumWidth(300)

        self._reader_view = reader_view
        self._book_id: str = ""
        self._annotations: list[Annotation] = []

        self._init_ui()

        # 默认不可见（按需弹出，设计 §6.3）
        self.hide()

        if reader_view is not None:
            self.attach_reader_view(reader_view)

    # ============================================================
    # 构建 UI
    # ============================================================

    def _init_ui(self) -> None:
        """初始化 UI。"""
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        self._title_label = QLabel("共 0 条标注")
        layout.addWidget(self._title_label)

        self._table = QTableWidget(0, 4)
        self._table.setHorizontalHeaderLabels(["页码", "类型", "颜色", "笔记摘要"])
        self._table.verticalHeader().setVisible(False)
        self._table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self._table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self._table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self._table.setAlternatingRowColors(True)
        self._table.doubleClicked.connect(lambda _idx: self._on_edit())

        header = self._table.horizontalHeader()
        header.setSectionResizeMode(
            self.COL_PAGE, QHeaderView.ResizeMode.ResizeToContents
        )
        header.setSectionResizeMode(
            self.COL_TYPE, QHeaderView.ResizeMode.ResizeToContents
        )
        header.setSectionResizeMode(
            self.COL_COLOR, QHeaderView.ResizeMode.ResizeToContents
        )
        header.setSectionResizeMode(
            self.COL_SUMMARY, QHeaderView.ResizeMode.Stretch
        )
        layout.addWidget(self._table)

        # 操作栏 1：删除 / 编辑
        row1 = QHBoxLayout()
        row1.setSpacing(6)
        self._delete_btn = QPushButton("删除")
        self._delete_btn.setToolTip("删除选中的标注")
        self._delete_btn.clicked.connect(self._on_delete)
        row1.addWidget(self._delete_btn)

        self._edit_btn = QPushButton("编辑")
        self._edit_btn.setToolTip("编辑选中标注的笔记")
        self._edit_btn.clicked.connect(self._on_edit)
        row1.addWidget(self._edit_btn)
        row1.addStretch()
        layout.addLayout(row1)

        # 操作栏 2：导出 / 关闭
        row2 = QHBoxLayout()
        row2.setSpacing(6)
        self._export_md_btn = QPushButton("导出 Markdown")
        self._export_md_btn.setToolTip("导出全部标注为 Markdown（系统文档库）")
        self._export_md_btn.clicked.connect(lambda: self._on_export("md"))
        row2.addWidget(self._export_md_btn)

        self._export_json_btn = QPushButton("导出 JSON")
        self._export_json_btn.setToolTip("导出全部标注为 JSON（系统文档库）")
        self._export_json_btn.clicked.connect(lambda: self._on_export("json"))
        row2.addWidget(self._export_json_btn)
        row2.addStretch()

        self._close_btn = QPushButton("关闭")
        self._close_btn.setToolTip("关闭标注列表")
        self._close_btn.clicked.connect(self.hide)
        row2.addWidget(self._close_btn)
        layout.addLayout(row2)

        self.setWidget(container)

    # ============================================================
    # 与 ReaderView 的同步
    # ============================================================

    def attach_reader_view(self, reader_view) -> None:
        """绑定 ReaderView，并连接标注增删信号以保持列表同步。

        Args:
            reader_view: ``ReaderView`` 实例，需具备
                ``annotation_added`` / ``annotation_removed`` 信号。
        """
        self._reader_view = reader_view
        if reader_view is None:
            return
        added = getattr(reader_view, "annotation_added", None)
        removed = getattr(reader_view, "annotation_removed", None)
        if added is not None:
            added.connect(self._on_reader_annotation_changed)
        if removed is not None:
            removed.connect(self._on_reader_annotation_changed)

    def _on_reader_annotation_changed(self, *_args) -> None:
        """阅读区标注增删回调：忽略参数，整表刷新。"""
        self.refresh()

    def set_book_id(self, book_id: str) -> None:
        """显式设置当前书籍 ID 并刷新列表。

        Args:
            book_id: 书籍 ID。
        """
        self._book_id = book_id or ""
        self.refresh()

    def get_book_id(self) -> str:
        """返回当前面板所绑定的书籍 ID（可能为空串）。"""
        return self._book_id

    def _resolve_book_id(self) -> str:
        """解析当前书籍 ID：优先取 reader_view 当前书籍，其次沿用缓存值。"""
        book = getattr(self._reader_view, "_book", None)
        book_id = getattr(book, "book_id", "") or ""
        if book_id:
            return book_id
        return self._book_id

    # ============================================================
    # 数据刷新
    # ============================================================

    def refresh(self) -> None:
        """从存储重新加载当前书籍标注并重建列表。"""
        book_id = self._resolve_book_id()
        self._book_id = book_id
        if not book_id:
            self.populate([])
            return
        self.populate(load_annotations(book_id))

    def populate(self, annotations: list[Annotation]) -> None:
        """用给定标注列表重建表格。

        Args:
            annotations: Annotation 列表（按页码 → 创建时间排序后展示）。
        """
        items = sorted(
            list(annotations or []),
            key=lambda a: (self._page_of(a), str(getattr(a, "created_at", "") or "")),
        )
        self._annotations = items

        self._table.setRowCount(0)
        self._table.setRowCount(len(items))
        for row, ann in enumerate(items):
            page_item = QTableWidgetItem(str(self._page_of(ann) + 1))
            page_item.setData(Qt.ItemDataRole.UserRole, ann.annotation_id)
            page_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self._table.setItem(row, self.COL_PAGE, page_item)

            type_label = TYPE_LABELS.get(
                getattr(ann, "annotation_type", "") or "", "标注"
            )
            self._table.setItem(row, self.COL_TYPE, QTableWidgetItem(type_label))

            color_name = getattr(ann, "highlight_color", "") or "yellow"
            color_item = QTableWidgetItem(color_name)
            color_hex = HIGHLIGHT_COLORS.get(color_name)
            if color_hex:
                color_item.setBackground(QBrush(QColor(color_hex)))
            self._table.setItem(row, self.COL_COLOR, color_item)

            summary_item = QTableWidgetItem(self._summary_of(ann))
            full_comment = (getattr(ann, "comment", "") or "").strip()
            if full_comment:
                summary_item.setToolTip(full_comment)
            self._table.setItem(row, self.COL_SUMMARY, summary_item)

        self._title_label.setText(f"共 {len(items)} 条标注")
        self._update_buttons_enabled()

    def _update_buttons_enabled(self) -> None:
        """根据数据量启用/禁用操作按钮。"""
        has_items = bool(self._annotations)
        self._delete_btn.setEnabled(has_items)
        self._edit_btn.setEnabled(has_items)
        self._export_md_btn.setEnabled(has_items)
        self._export_json_btn.setEnabled(has_items)

    @staticmethod
    def _page_of(annotation: Annotation) -> int:
        """安全取 0-indexed 页码。"""
        try:
            return int(getattr(annotation, "page", 0) or 0)
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _summary_of(annotation: Annotation) -> str:
        """生成笔记摘要（取首行，超长截断；无笔记时回退 selected_text）。"""
        text = (getattr(annotation, "comment", "") or "").strip()
        if not text:
            text = (getattr(annotation, "selected_text", "") or "").strip()
        if not text:
            return "（无笔记）"
        first_line = text.splitlines()[0].strip()
        if len(first_line) > _SUMMARY_MAX_LEN:
            return first_line[:_SUMMARY_MAX_LEN] + "…"
        return first_line

    # ============================================================
    # 事件
    # ============================================================

    def showEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        """面板显示时刷新（按需弹出，保证内容为最新）。"""
        super().showEvent(event)
        self.refresh()

    # ============================================================
    # 操作槽
    # ============================================================

    def _selected_annotation(self) -> Optional[Annotation]:
        """返回当前选中行对应的 Annotation（无选中则 None）。"""
        row = self._table.currentRow()
        if row < 0 or row >= len(self._annotations):
            return None
        return self._annotations[row]

    def _on_delete(self) -> None:
        """删除选中标注：持久化删除 + 移除叠加图元 + 通知阅读区。"""
        ann = self._selected_annotation()
        if ann is None:
            QMessageBox.information(self, "删除标注", "请先选择一条标注。")
            return
        book_id = self._book_id or ann.book_id
        if not book_id:
            return

        reply = QMessageBox.question(
            self,
            "删除标注",
            f"确认删除第 {self._page_of(ann) + 1} 页的这条标注？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        delete_annotation(ann.annotation_id, book_id)

        overlay = getattr(self._reader_view, "_annotation_overlay", None)
        if overlay is not None:
            overlay.remove(ann.annotation_id)

        removed_signal = getattr(self._reader_view, "annotation_removed", None)
        if removed_signal is not None:
            # 该信号已连回 refresh()，列表随之更新
            removed_signal.emit(ann.annotation_id)
        else:
            self.refresh()

    def _on_edit(self) -> None:
        """编辑选中标注的笔记：CommentDialog -> update_annotation -> 重绘。"""
        ann = self._selected_annotation()
        if ann is None:
            QMessageBox.information(self, "编辑标注", "请先选择一条标注。")
            return
        book_id = self._book_id or ann.book_id
        if not book_id:
            return

        dialog = CommentDialog(self)
        dialog.set_comment(getattr(ann, "comment", "") or "")
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        update_annotation(
            ann.annotation_id, book_id, comment=dialog.get_comment()
        )
        self._refresh_overlay_item(ann.annotation_id, book_id)
        self.refresh()

    def _refresh_overlay_item(self, annotation_id: str, book_id: str) -> None:
        """刷新阅读区中该标注的叠加图元（优先精准刷新，否则整体重建）。"""
        refresh_item = getattr(
            self._reader_view, "_refresh_annotation_item", None
        )
        if callable(refresh_item):
            refresh_item(annotation_id)
            return
        overlay = getattr(self._reader_view, "_annotation_overlay", None)
        if overlay is not None:
            overlay.rebuild(load_annotations(book_id))

    def _on_export(self, fmt: str) -> None:
        """发出导出请求（落盘由 MainWindow 执行）。

        Args:
            fmt: ``"md"`` 或 ``"json"``。
        """
        book_id = self._resolve_book_id()
        self._book_id = book_id
        if not book_id:
            QMessageBox.information(self, "导出标注", "请先打开一本书。")
            return
        self.export_requested.emit(fmt, book_id)
