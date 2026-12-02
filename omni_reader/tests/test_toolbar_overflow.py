"""工具栏溢出折叠单测（竖屏/窄窗口下「…」菜单）

覆盖点：
- 宽窗口下不折叠：标注模式/列表仍在工具栏，省略号隐藏；
- 窄窗口下折叠：标注模式/列表收进「…」菜单，省略号可见，核心阅读按钮保留；
- 窗口由窄变宽后恢复：标注项迁回工具栏，菜单清空，省略号隐藏。
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src.ui.main_window import MainWindow  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _set_width(mw, width):
    mw.resize(width, 720)
    mw.show()
    QApplication.processEvents()
    mw._update_toolbar_overflow()


def test_overflow_hidden_when_wide(qapp):
    mw = MainWindow()
    _set_width(mw, 1200)
    assert mw._overflow_btn.isVisible() is False
    assert mw._annotate_action in mw._toolbar.actions()
    assert mw._annotate_action not in mw._overflow_menu.actions()
    assert mw._annotation_list_action in mw._toolbar.actions()


def test_overflow_collapses_annotate_when_narrow(qapp):
    mw = MainWindow()
    _set_width(mw, 320)
    # 窄窗口下标注模式/列表应收进「…」菜单，省略号可见
    assert mw._overflow_btn.isVisible() is True
    assert mw._annotate_action not in mw._toolbar.actions()
    assert mw._annotate_action in mw._overflow_menu.actions()
    assert mw._annotation_list_action in mw._overflow_menu.actions()
    # 核心阅读按钮应仍在工具栏（固定项不被收）
    assert mw._nav_action in mw._toolbar.actions()
    assert mw._search_action in mw._toolbar.actions()


def test_overflow_restores_on_widen(qapp):
    mw = MainWindow()
    _set_width(mw, 320)
    assert mw._annotate_action not in mw._toolbar.actions()
    _set_width(mw, 1200)
    assert mw._annotate_action in mw._toolbar.actions()
    assert mw._annotate_action not in mw._overflow_menu.actions()
    assert mw._overflow_btn.isVisible() is False


def test_overflow_action_state_preserved_when_moved(qapp):
    """标注模式是可勾选项，移入/移出菜单后 checkable 状态与连接应保留。"""
    mw = MainWindow()
    _set_width(mw, 320)
    assert mw._annotate_action.isCheckable() is True
    # 从菜单触发进入标注模式，应正常工作（不抛异常）
    mw._annotate_action.trigger()
    assert mw._annotate_action.isChecked() is True
    assert mw._reader_view._annotation_mode is True


def test_annotation_subtoolbar_visibility_toggle(qapp):
    """标注模式开关应可靠显隐子工具条（修复 QWidgetAction show/hide 不排布问题）。

    用 action 可见性控制显隐：进入时子工具条条目可见且被正常排布（尺寸≥sizeHint），
    退出时条目隐藏。同时 isChecked 应随点击翻转，配合 :checked 样式即可见状态区分。
    """
    mw = MainWindow()
    _set_width(mw, 1200)
    assert mw._annotation_toolbar_action.isVisible() is False
    assert mw._annotation_toolbar.isVisible() is False

    # 进入标注模式
    mw._annotate_action.trigger()
    QApplication.processEvents()
    assert mw._annotate_action.isChecked() is True
    assert mw._reader_view._annotation_mode is True
    assert mw._annotation_toolbar_action.isVisible() is True
    assert mw._annotation_toolbar.isVisible() is True
    # 子工具条应被正常排布（尺寸接近 sizeHint，而非占位 0 尺寸）
    assert mw._annotation_toolbar.width() >= mw._annotation_toolbar.sizeHint().width() - 1

    # 退出标注模式
    mw._annotate_action.trigger()
    QApplication.processEvents()
    assert mw._annotate_action.isChecked() is False
    assert mw._reader_view._annotation_mode is False
    assert mw._annotation_toolbar_action.isVisible() is False
    assert mw._annotation_toolbar.isVisible() is False

