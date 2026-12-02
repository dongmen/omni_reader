"""标注工具条内部横向滚动的单测。

验证点：
- ``AnnotationToolbar`` 重构为「外层布局 + 内部 QScrollArea」结构后，
  极窄窗口下按钮可被横向滚动访问而不被裁切（结构上确有 QScrollArea）。
- 重构不破坏交互：点「划线 / 高亮」仍正确 emit ``tool_changed``。
"""

import os
import sys
from pathlib import Path

# 必须在 import PyQt6 之前设置离屏平台
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402
from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import (  # noqa: E402
    QApplication,
    QScrollArea,
    QToolButton,
)

from src.ui.annotation_toolbar import AnnotationToolbar  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    """整个测试会话只创建一个 QApplication（Qt 要求进程内唯一）。"""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def test_toolbar_has_internal_scroll_area(qapp):
    """标注工具条内部确实包裹了一个横向滚动区（极窄窗口可滚动访问按钮）。"""
    tb = AnnotationToolbar()
    scroll = tb.findChild(QScrollArea)
    assert scroll is not None, "AnnotationToolbar 应包含内部 QScrollArea"
    # 纵向不滚动，横向按需出现滚动条
    assert scroll.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    assert scroll.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAsNeeded


def test_toolbar_tool_buttons_emit_after_refactor(qapp):
    """重构后点击「划线 / 高亮」仍正确 emit tool_changed 信号。"""
    tb = AnnotationToolbar()
    received = []
    tb.tool_changed.connect(received.append)

    buttons = tb.findChildren(QToolButton)
    labels = {b.text() for b in buttons}

    underline_btn = next(b for b in buttons if b.text() == "划线")
    highlight_btn = next(b for b in buttons if b.text() == "高亮")

    underline_btn.click()
    assert received == ["underline"], f"期望 emit underline，实际 {received}"

    highlight_btn.click()
    assert received == ["underline", "highlight"], (
        f"期望 underline->highlight，实际 {received}"
    )

    # 菜单按钮（颜色）也应存在
    assert "颜色" in labels
