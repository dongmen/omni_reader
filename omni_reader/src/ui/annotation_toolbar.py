"""OmniReader Lite - 标注模式工具条

功能：
- 标注模式下常驻的工具条：划线/高亮切换、高亮取色、退出标注模式
- 保留 CommentDialog 用于编写/编辑笔记
"""

from PyQt6.QtCore import Qt, pyqtSignal, QSize
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QPushButton, QMenu, QTextEdit,
    QDialog, QVBoxLayout, QLabel, QDialogButtonBox,
    QToolButton, QButtonGroup, QScrollArea, QWidget, QSizePolicy,
)

from src.constants import HIGHLIGHT_COLORS, ANNOTATION_DEFAULT_COLOR


class AnnotationToolbar(QFrame):
    """标注模式工具条。

    在标注模式开启时由 MainWindow 显示，提供：
    - 划线 / 高亮 工具切换（``tool_changed``）
    - 高亮颜色选择（``color_changed``）
    - 退出标注模式（``exit_mode_requested``）

    Signals:
        tool_changed(str): 工具切换，参数为 "underline" | "highlight"
        color_changed(str): 颜色切换，参数为 HIGHLIGHT_COLORS 的键名
        exit_mode_requested(): 退出标注模式请求
    """

    tool_changed = pyqtSignal(str)
    color_changed = pyqtSignal(str)
    exit_mode_requested = pyqtSignal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self._current_tool: str = "underline"
        self._init_ui()

    def _init_ui(self) -> None:
        """初始化 UI。

        内部用横向滚动区包裹按钮：进入标注模式且窗口极窄时，划线/高亮/
        取色/退出等按钮仍可通过横向滚动条完整访问，而不会被裁切到无法点。
        """
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        scroll.setWidgetResizable(False)
        # 水平用 Preferred（而非 Expanding）：让工具条按内容自然宽度排布，
        # 避免 QToolBar 在有余量时仍压缩其宽度（导致内部出现不必要的横向滚动条）；
        # 极窄窗口下若分配宽度 < 内容宽，仍由 QScrollArea 提供横向滚动。
        scroll.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred
        )

        content = QWidget()
        layout = QHBoxLayout(content)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(6)

        # 工具切换：划线 / 高亮（互斥）
        tool_label = QLabel("工具:")
        layout.addWidget(tool_label)

        self._tool_group = QButtonGroup(self)
        self._tool_group.setExclusive(True)

        underline_btn = QToolButton()
        underline_btn.setText("划线")
        underline_btn.setCheckable(True)
        underline_btn.setChecked(True)
        underline_btn.clicked.connect(lambda: self._on_tool("underline"))
        self._tool_group.addButton(underline_btn)
        layout.addWidget(underline_btn)

        highlight_btn = QToolButton()
        highlight_btn.setText("高亮")
        highlight_btn.setCheckable(True)
        highlight_btn.clicked.connect(lambda: self._on_tool("highlight"))
        self._tool_group.addButton(highlight_btn)
        layout.addWidget(highlight_btn)

        layout.addSpacing(8)

        # 高亮取色（下拉）
        color_btn = QToolButton()
        color_btn.setText("颜色")
        color_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        color_menu = QMenu(color_btn)
        for color_name, _color_hex in HIGHLIGHT_COLORS.items():
            action = color_menu.addAction(color_name)
            action.setData(color_name)
            action.triggered.connect(
                lambda checked, cn=color_name: self._on_color(cn)
            )
        color_btn.setMenu(color_menu)
        color_btn.clicked.connect(
            lambda: self._on_color(
                ANNOTATION_DEFAULT_COLOR.get(self._current_tool, "black")
            )
        )
        layout.addWidget(color_btn)

        layout.addSpacing(8)

        # 退出标注模式
        exit_btn = QPushButton("退出标注模式")
        exit_btn.clicked.connect(self._on_exit)
        layout.addWidget(exit_btn)

        scroll.setWidget(content)
        outer.addWidget(scroll)

    def minimumSizeHint(self) -> QSize:
        """让 QToolBar 按内容自然宽度排布（而非压缩到 minimumSizeHint）。

        QToolBar 对 QWidgetAction 默认按 minimumSizeHint 分配宽度，会把内部
        QScrollArea 压到远小于其 sizeHint（即使主窗口宽度充裕），导致宽窗下也
        出现多余横向滚动条；返回 sizeHint 可避免此压缩。窗口过窄时由 MainWindow
        的溢出折叠将其收进「⋯」菜单，不在此处强行限制最小宽。
        """
        return self.sizeHint()

    def _on_tool(self, tool: str) -> None:
        """工具切换。"""
        self._current_tool = tool
        self.tool_changed.emit(tool)

    def _on_color(self, color_name: str) -> None:
        """颜色切换。"""
        self.color_changed.emit(color_name)

    def _on_exit(self) -> None:
        """退出标注模式。"""
        self.exit_mode_requested.emit()


class CommentDialog(QDialog):
    """批注输入对话框。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("添加批注")
        self.setFixedSize(360, 200)
        self._init_ui()

    def _init_ui(self) -> None:
        """初始化 UI。"""
        layout = QVBoxLayout(self)

        label = QLabel("批注内容:")
        layout.addWidget(label)

        self._text_edit = QTextEdit()
        self._text_edit.setPlaceholderText("在此输入批注内容...")
        layout.addWidget(self._text_edit)

        # 按钮
        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        button_box.accepted.connect(self.accept)
        button_box.rejected.connect(self.reject)
        layout.addWidget(button_box)

    def set_comment(self, text: str) -> None:
        """预填批注内容（编辑已有笔记时调用）。"""
        self._text_edit.setPlainText(text)

    def get_comment(self) -> str:
        """获取批注内容。"""
        return self._text_edit.toPlainText().strip()
