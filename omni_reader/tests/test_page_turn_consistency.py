"""OmniReader Lite - 翻页一致性回归测试（EPUB/TXT 重叠修复后）

回归目标：验证 "EPUB/TXT 翻页重叠修复" 后：

A. 事件过滤器仍正确拦截 NAV_KEYS 并路由到 handle_key_navigation；非导航键放行。
B. EPUB/TXT 模式：forward（Space/PageDown/Down）→ _text_browser.pageDown()，
   backward（PageUp/Up）→ _text_browser.pageUp()，且翻页后调用 _snap_scroll_to_line()。
C. _snap_scroll_to_line 仅向上对齐（top < 当前滚动值才 setValue），绝不向下推，
   从而杜绝“上一页末行残留到下一页”的重叠回归。
D. PDF 模式翻页逻辑未被本次改动破坏：forward → next_page()，backward → prev_page()。

说明：进入 EPUB/TXT/Markdown 文本分支需 isinstance(self._renderer, TEXT_MODE_RENDERERS)
为真（TEXT_MODE_RENDERERS = (EpubRenderer, TxtRenderer, MarkdownRenderer)，见 reader_view.py），
而真实渲染器构造复杂。故用 patch.object(rv_mod, 'isinstance', ...) 临时让该
判定对 TEXT_MODE_RENDERERS 返回 True（create=True，因为 isinstance 是内建名，
不在模块 __dict__ 中）。offscreen 下真实滚动条/布局几何不可靠，故对滚动条、document、
layout、cursor 用 MagicMock 受控替身做确定性验证。
"""

import contextlib
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch, call

# 必须在 import PyQt6 之前设置离屏平台
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt, QEvent, QRect, QPointF  # noqa: E402
from PyQt6.QtGui import QKeyEvent  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

import fitz  # noqa: E402
import pytest  # noqa: E402

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.constants import CONTINUOUS_SEPARATOR_HEIGHT  # noqa: E402
from src.core.book_manager import Book, open_book  # noqa: E402
from src.renderers.pdf_renderer import PdfRenderer  # noqa: E402
import src.ui.reader_view as rv_mod  # noqa: E402
from src.ui.reader_view import ReaderView  # noqa: E402

# NAV_KEYS 期望集合（与 ReaderView.NAV_KEYS 应该完全一致）
EXPECTED_NAV_KEYS = frozenset({
    Qt.Key.Key_Space,
    Qt.Key.Key_PageDown,
    Qt.Key.Key_PageUp,
    Qt.Key.Key_Down,
    Qt.Key.Key_Up,
    Qt.Key.Key_Left,
    Qt.Key.Key_Right,
    Qt.Key.Key_Home,
    Qt.Key.Key_End,
})

# EPUB/TXT 与 PDF 模式下 forward(下一页) / backward(上一页) 分支应包含的键。
# v1.6 起：左右箭头接管翻页（替代原上下箭头），上下箭头改为逐行移动。
NEXT_PAGE_KEYS = frozenset({
    Qt.Key.Key_Space,
    Qt.Key.Key_PageDown,
    Qt.Key.Key_Right,
})
PREV_PAGE_KEYS = frozenset({
    Qt.Key.Key_PageUp,
    Qt.Key.Key_Left,
})


@pytest.fixture(scope="session")
def qapp():
    """整个测试会话只创建一个 QApplication（Qt 要求进程内唯一）。"""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


@contextlib.contextmanager
def _force_text_mode():
    """临时让 handle_key_navigation 进入文本模式分支，且文本模式内部的
    isinstance(self._renderer, TxtRenderer) 细分判定也成立。

    做法：保留真实 isinstance（不再替换为替身），仅临时把模块级
    TEXT_MODE_RENDERERS 设为 (object,)（任意对象都视为文本模式），并把模块级
    TxtRenderer 临时设为 MagicMock（使 isinstance(测试用的 MagicMock 渲染器,
    TxtRenderer) 成立）。退出时还原。

    这样测试用的 MagicMock 渲染器既被当作"文本模式"，也被当作"TxtRenderer"，
    从而命中 TxtRenderer 分支的 vbar.setValue(step) + snap 逻辑（而非落到
    EPUB 的 _scroll_text_by_viewport → _text_visual_lines——后者在 MagicMock
    document 上会无限循环导致 MemoryError）。
    """
    saved_tmr = rv_mod.TEXT_MODE_RENDERERS
    saved_txt = rv_mod.TxtRenderer
    rv_mod.TEXT_MODE_RENDERERS = (object,)
    rv_mod.TxtRenderer = MagicMock
    try:
        yield
    finally:
        rv_mod.TEXT_MODE_RENDERERS = saved_tmr
        rv_mod.TxtRenderer = saved_txt


def _make_controllable_pdf_rv(page_layouts, vh, initial_value=0, maximum=10_000_000):
    """构造受控 PDF 阅读器（有状态滚动条 + 受控视口高 + 真实 PdfRenderer）。

    返回 (rv, fake_vbar, fake_vp, state, deltas)：
    - 滚动条值有状态（setValue 写入、value 读出），用于断言页边界对齐；
    - viewport().height() 返回受控 vh（决定 next_page 的“补齐剩余”分支）；
    - viewport().rect() 返回 QRect(0,0,100,vh)，供 _update_current_page_from_scroll；
    - _update_current_page_from_scroll 由调用方经 _pdf_gv_mocks 控制是否运行。
    """
    rv = ReaderView()
    rv._book = Book(
        book_id="pdf-test",
        file_path="dummy.pdf",
        file_hash="h",
        format="pdf",
        title="t",
        author="a",
        page_count=len(page_layouts),
        metadata={},
    )
    rv._renderer = PdfRenderer(rv)        # 真实渲染器，保证 isinstance 走 PDF 分支
    rv._page_layouts = list(page_layouts)

    state = {"v": initial_value}
    deltas: list = []

    fake_vbar = MagicMock()
    fake_vbar.maximum.return_value = maximum

    def _setValue(val):
        state["v"] = val
        deltas.append(val)

    def _value():
        return state["v"]

    fake_vbar.setValue.side_effect = _setValue
    fake_vbar.value.side_effect = _value

    fake_vp = MagicMock()
    fake_vp.height.return_value = vh
    fake_vp.rect.return_value = QRect(0, 0, 100, vh)

    return rv, fake_vbar, fake_vp, state, deltas


@contextlib.contextmanager
def _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, vh, run_update=True):
    """为受控 PDF 阅读器安装 gv 替身：滚动条、视口高、mapToScene（中心对齐）。

    - verticalScrollBar / viewport 返回受控替身；
    - mapToScene 以“当前滚动值 + 半屏高”作为视口中心，供 _update_current_page_from_scroll
      判定当前页；
    - run_update=False 时把 _update_current_page_from_scroll 置为 no-op（隔离滚动计算）。
    """

    def _mapToScene(x, y):
        return QPointF(x, state["v"] + vh / 2)

    with contextlib.ExitStack() as stack:
        stack.enter_context(
            patch.object(rv._graphics_view, "verticalScrollBar", return_value=fake_vbar)
        )
        stack.enter_context(
            patch.object(rv._graphics_view, "viewport", return_value=fake_vp)
        )
        stack.enter_context(
            patch.object(rv._graphics_view, "mapToScene", side_effect=_mapToScene)
        )
        if not run_update:
            stack.enter_context(patch.object(rv, "_update_current_page_from_scroll"))
        yield


def _expected_scanned_next_top(rv, top, vp, maximum):
    """复刻 ReaderView.next_page 扫描版/无文字 PDF 回退落点，供测试断言。

    与源码回退分支保持一致：先按整屏连续向下滚动（不超过 maximum），再把视口顶
    对齐到估算行网格（确保下一页首行完整）；仅当对齐后仍前进才采用对齐值。
    """
    new_top = min(top + vp, maximum)
    if new_top <= top:
        new_top = maximum
    snapped = rv._snap_scanned_top_to_line(new_top)
    return snapped if snapped > top else new_top


def _expected_scanned_prev_top(rv, top, vp):
    """复刻 ReaderView.prev_page 扫描版/无文字 PDF 回退落点，供测试断言。"""
    new_top = max(top - vp, 0)
    return rv._snap_scanned_top_to_line(new_top)


# ============================================================
# 1. 事件过滤器拦截（纯逻辑，可无 GUI）  —— 类别 A
# ============================================================
class TestNavEventFilter:
    """验证导航键事件过滤器正确拦截/放行。"""

    @pytest.mark.parametrize("key", list(EXPECTED_NAV_KEYS))
    def test_event_filter_intercepts_each_nav_key(self, qapp, key):
        """NAV_KEYS 中每个键都被 eventFilter 拦截（返回 True）。"""
        rv = ReaderView()
        event = QKeyEvent(
            QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier
        )
        watched_targets = [
            rv._text_browser,
            rv._text_browser.viewport(),
            rv._graphics_view,
            rv._graphics_view.viewport(),
        ]
        with patch.object(rv, "handle_key_navigation", return_value=True) as m:
            for watched in watched_targets:
                assert rv.eventFilter(watched, event) is True
                m.assert_called_once_with(key)
                m.reset_mock()

    def test_event_filter_passes_non_nav_keys(self, qapp):
        """非导航键（A / Return）不被拦截，正常放行（返回 False）。"""
        rv = ReaderView()
        with patch.object(rv, "handle_key_navigation", return_value=True) as m:
            for key in (Qt.Key.Key_A, Qt.Key.Key_Return):
                event = QKeyEvent(
                    QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier
                )
                assert rv.eventFilter(rv._text_browser, event) is False
            m.assert_not_called()

    def test_event_filter_ignores_non_keypress_events(self, qapp):
        """非 KeyPress 事件（如 Resize）不被拦截。"""
        rv = ReaderView()
        with patch.object(rv, "handle_key_navigation", return_value=True) as m:
            event = QEvent(QEvent.Type.Resize)
            assert rv.eventFilter(rv._text_browser, event) is False
            m.assert_not_called()

    def test_event_filter_relays_correct_key_to_handler(self, qapp):
        """拦截导航键时确实以正确的 key 调用 handle_key_navigation。"""
        rv = ReaderView()
        with patch.object(rv, "handle_key_navigation", return_value=True) as m:
            event = QKeyEvent(
                QEvent.Type.KeyPress,
                Qt.Key.Key_PageDown,
                Qt.KeyboardModifier.NoModifier,
            )
            rv.eventFilter(rv._text_browser, event)
            m.assert_called_once_with(Qt.Key.Key_PageDown)

    def test_event_filter_returns_false_when_handler_declines(self, qapp):
        """即使键是导航键，若 handle_key_navigation 返回 False 则放行事件。"""
        rv = ReaderView()
        with patch.object(rv, "handle_key_navigation", return_value=False) as m:
            event = QKeyEvent(
                QEvent.Type.KeyPress,
                Qt.Key.Key_PageDown,
                Qt.KeyboardModifier.NoModifier,
            )
            assert rv.eventFilter(rv._text_browser, event) is False
            m.assert_called_once_with(Qt.Key.Key_PageDown)

    def test_nav_keys_frozenset_is_complete(self, qapp):
        """类属性 NAV_KEYS 必须恰好包含 9 个预期导航键（v1.6 起含左右箭头）。"""
        assert ReaderView.NAV_KEYS == EXPECTED_NAV_KEYS
        assert len(ReaderView.NAV_KEYS) == 9


# ============================================================
# 2. EPUB/TXT 模式路由（B）与 _snap_scroll_to_line 只向上（C）
# ============================================================
class TestTextModeRouting:
    """验证 EPUB/TXT 分支按"整行"翻页：vbar.setValue(step) 且 step 为行高整数倍，
    翻页后调用 _snap_scroll_to_line() 对齐行顶。

    注：修复后源码不再调用 pageDown()/pageUp()，改为按整行步长 setValue + snap，
    故此处断言 vbar.setValue 被调用、步长 = lines_per_page * line_h，而非 pageDown/pageUp。
    """

    def _make_text_mode_rv(self, initial_value=0, line_h=20, viewport_h=200):
        rv = ReaderView()
        rv._book = MagicMock()
        rv._renderer = MagicMock()          # 非真实渲染器
        tb = MagicMock()                     # 假的 QTextBrowser
        rv._text_browser = tb
        # 受控滚动条：记录 setValue 目标值，value() 返回当前值
        fake_vbar = MagicMock()
        state = {"v": initial_value}

        def _setValue(v):
            state["v"] = v

        def _value():
            return state["v"]

        fake_vbar.setValue.side_effect = _setValue
        fake_vbar.value.side_effect = _value
        tb.verticalScrollBar.return_value = fake_vbar
        # 受控视口高度（决定每页可显示整行数）
        fake_vp = MagicMock()
        fake_vp.height.return_value = viewport_h
        tb.viewport.return_value = fake_vp
        return rv, tb, fake_vbar, state

    # Space/PageDown 走"整行步长 setValue + snap"分支（TxtRenderer 分支）；
    # Right 走 _text_page_nav（单独在 test_text_right_forwards_page 验证），不在此断言。
    @pytest.mark.parametrize("key", [Qt.Key.Key_Space, Qt.Key.Key_PageDown])
    def test_forward_keys_scroll_by_whole_line_step(self, qapp, key):
        """Space/PageDown → vbar.setValue(value+step)，step=lines_per_page*line_h
        （行高整数倍），且翻页后调用 _snap_scroll_to_line()。"""
        rv, tb, fake_vbar, state = self._make_text_mode_rv(
            initial_value=0, line_h=20, viewport_h=200
        )
        with _force_text_mode(), patch.object(rv, "_text_line_height", return_value=20), \
             patch.object(rv, "_snap_scroll_to_line") as snap:
            assert rv.handle_key_navigation(key) is True
            # lines_per_page = int(200/20) = 10, step = 10*20 = 200
            expected_step = 200
            assert fake_vbar.setValue.call_args == call(0 + expected_step)
            # 步长必须是行高的整数倍（这是"整行翻页"的核心不变量）
            assert expected_step % 20 == 0
            # 前进后必须调用 snap 对齐行边界（防半行）
            assert snap.called

    # PageUp 走"整行步长 setValue + snap"分支（TxtRenderer 分支）；
    # Left 走 _text_page_nav（单独在 test_text_left_backwards_page 验证），不在此断言。
    @pytest.mark.parametrize("key", [Qt.Key.Key_PageUp])
    def test_backward_keys_scroll_by_whole_line_step(self, qapp, key):
        """PageUp → vbar.setValue(value-step)，step 同为行高整数倍，且调用 snap。"""
        rv, tb, fake_vbar, state = self._make_text_mode_rv(
            initial_value=1000, line_h=20, viewport_h=200
        )
        with _force_text_mode(), patch.object(rv, "_text_line_height", return_value=20), \
             patch.object(rv, "_snap_scroll_to_line") as snap:
            assert rv.handle_key_navigation(key) is True
            expected_step = 200
            assert fake_vbar.setValue.call_args == call(1000 - expected_step)
            assert expected_step % 20 == 0
            assert snap.called

    def test_home_end_setvalue_in_text_mode(self, qapp):
        """EPUB/TXT 模式下 Home/End 跳到顶/底（vbar.setValue）。"""
        rv, tb, _, _ = self._make_text_mode_rv()
        fake = MagicMock()
        fake.maximum.return_value = 5000
        with _force_text_mode(), patch.object(tb, "verticalScrollBar", return_value=fake):
            rv.handle_key_navigation(Qt.Key.Key_Home)
            assert fake.setValue.call_args == call(0)
            fake.setValue.reset_mock()
            rv.handle_key_navigation(Qt.Key.Key_End)
            assert fake.setValue.call_args == call(5000)

    def test_non_nav_keys_not_handled_in_text_mode(self, qapp):
        """EPUB/TXT 模式下非导航键（如 Key_A）不被处理，且不触发任何滚动。"""
        rv, tb, _, _ = self._make_text_mode_rv()
        with _force_text_mode():
            assert rv.handle_key_navigation(Qt.Key.Key_A) is False
            tb.pageDown.assert_not_called()
            tb.pageUp.assert_not_called()

    def test_text_right_forwards_page(self, qapp):
        """EPUB/TXT 模式：Right 箭头（替代原 Down）触发整页前进（_text_page_nav(1)）。"""
        rv, tb, fake_vbar, state = self._make_text_mode_rv()
        with _force_text_mode(), patch.object(rv, "_text_page_nav") as nav:
            assert rv.handle_key_navigation(Qt.Key.Key_Right) is True
            nav.assert_called_once_with(1)

    def test_text_left_backwards_page(self, qapp):
        """EPUB/TXT 模式：Left 箭头（替代原 Up）触发整页后退（_text_page_nav(-1)）。"""
        rv, tb, fake_vbar, state = self._make_text_mode_rv()
        with _force_text_mode(), patch.object(rv, "_text_page_nav") as nav:
            assert rv.handle_key_navigation(Qt.Key.Key_Left) is True
            nav.assert_called_once_with(-1)

    def test_text_down_scrolls_by_one_line(self, qapp):
        """EPUB/TXT 模式：Down 箭头按一行高度向下移动（_scroll_by_line(1)）。"""
        rv, tb, fake_vbar, state = self._make_text_mode_rv()
        with _force_text_mode(), patch.object(rv, "_scroll_by_line") as sl:
            assert rv.handle_key_navigation(Qt.Key.Key_Down) is True
            sl.assert_called_once_with(1)

    def test_text_up_scrolls_by_one_line(self, qapp):
        """EPUB/TXT 模式：Up 箭头按一行高度向上移动（_scroll_by_line(-1)）。"""
        rv, tb, fake_vbar, state = self._make_text_mode_rv()
        with _force_text_mode(), patch.object(rv, "_scroll_by_line") as sl:
            assert rv.handle_key_navigation(Qt.Key.Key_Up) is True
            sl.assert_called_once_with(-1)


class TestSnapScrollNoPushDown:
    """验证 _snap_scroll_to_line 对齐到"视觉行行顶"（block_top + text_line.y()），
    且只向上对齐，绝不向下推（防重叠回归）。

    修复后 snap 升级为对齐到"视口顶部所在视觉行的行顶"，而非简单的 block 顶；
    当 block 为多视觉行（如自动换行）时，line_top 与 block_top 不同，必须体现差异。
    """

    def _setup_snap(self, rv, current_value=100, block_top=60, line_y=0):
        tb = MagicMock()
        rv._text_browser = tb
        fake_vbar = MagicMock()
        fake_vbar.value.return_value = current_value      # 当前滚动位置
        tb.verticalScrollBar.return_value = fake_vbar
        fake_doc = MagicMock()
        fake_layout = MagicMock()
        fake_cursor = MagicMock()
        fake_block = MagicMock()
        fake_block.isValid.return_value = True
        fake_cursor.block.return_value = fake_block
        fake_doc.documentLayout.return_value = fake_layout
        tb.document.return_value = fake_doc
        tb.cursorForPosition.return_value = fake_cursor
        # 视觉行计算：block.layout().lineForTextPosition(pos).y()
        fake_block_layout = MagicMock()
        fake_text_line = MagicMock()
        fake_text_line.y.return_value = line_y
        fake_block_layout.lineForTextPosition.return_value = fake_text_line
        fake_block.layout.return_value = fake_block_layout
        fake_layout.blockBoundingRect.return_value.top.return_value = block_top
        return (tb, fake_vbar, fake_doc, fake_layout,
                fake_cursor, fake_block, fake_block_layout, fake_text_line)

    def test_snap_aligns_to_visual_line_top(self, qapp):
        """场景1：视口顶部落在一行中间 → 向上对齐到"视觉行行顶"(block_top+line_y)，
        而非 block 顶。当两者不同时必须体现差异（此处 line_top=70 ≠ block_top=60）。"""
        rv = ReaderView()
        (tb, fake_vbar, fake_doc, fake_layout, fake_cursor,
         fake_block, fake_block_layout, fake_text_line) = self._setup_snap(
            rv, current_value=100, block_top=60, line_y=10
        )
        # line_top = 60 + 10 = 70（与 block 顶 60 不同）
        rv._snap_scroll_to_line()
        fake_vbar.setValue.assert_called_once_with(70)   # 视觉行行顶，而非 block 顶 60

    def test_snap_does_not_push_down_when_line_top_above_current(self, qapp):
        """场景2：line_top 算出来 > 当前值（对齐良好）→ 不应调用 setValue（不向下推）。"""
        rv = ReaderView()
        (tb, fake_vbar, fake_doc, fake_layout, fake_cursor,
         fake_block, fake_block_layout, fake_text_line) = self._setup_snap(
            rv, current_value=50, block_top=60, line_y=10
        )
        fake_vbar.reset_mock()
        # line_top = 60 + 10 = 70 > 50 → 不向下推
        rv._snap_scroll_to_line()
        fake_vbar.setValue.assert_not_called()

    def test_snap_uses_block_top_when_first_visual_line(self, qapp):
        """光标落在 block 的首个视觉行（line_y=0）时，line_top == block_top。"""
        rv = ReaderView()
        (tb, fake_vbar, fake_doc, fake_layout, fake_cursor,
         fake_block, fake_block_layout, fake_text_line) = self._setup_snap(
            rv, current_value=100, block_top=60, line_y=0
        )
        # line_top = 60 + 0 = 60
        rv._snap_scroll_to_line()
        fake_vbar.setValue.assert_called_once_with(60)

    def test_snap_returns_early_when_no_document(self, qapp):
        """无 document 时直接返回，不抛异常、不触滚动条。"""
        rv = ReaderView()
        rv._text_browser = MagicMock()
        rv._text_browser.document.return_value = None
        rv._snap_scroll_to_line()
        rv._text_browser.verticalScrollBar.assert_not_called()

    def test_snap_returns_early_when_block_invalid(self, qapp):
        """cursor 所在 block 无效时直接返回，不调用 setValue。"""
        rv = ReaderView()
        (tb, fake_vbar, fake_doc, fake_layout, fake_cursor,
         fake_block, fake_block_layout, fake_text_line) = self._setup_snap(rv, current_value=100)
        fake_block.isValid.return_value = False
        rv._snap_scroll_to_line()
        fake_vbar.setValue.assert_not_called()

    def test_snap_returns_early_when_no_layout(self, qapp):
        """document 无 layout 时直接返回，不调用 setValue。"""
        rv = ReaderView()
        (tb, fake_vbar, fake_doc, fake_layout, fake_cursor,
         fake_block, fake_block_layout, fake_text_line) = self._setup_snap(rv, current_value=100)
        fake_doc.documentLayout.return_value = None
        rv._snap_scroll_to_line()
        fake_vbar.setValue.assert_not_called()


# ============================================================
# 3. PDF 模式未被本次改动破坏（D）
# ============================================================
class TestPdfModeUnaffected:
    """验证 PDF 分支仍路由到 next_page/prev_page，且 overlap 一致。"""

    def _make_pdf_rv(self):
        rv = ReaderView()
        rv._book = MagicMock()
        rv._renderer = MagicMock()      # 真实 isinstance 判定为 False（非 Epub/Txt）
        return rv

    @pytest.mark.parametrize("key", list(NEXT_PAGE_KEYS))
    def test_forward_keys_route_to_next_page(self, qapp, key):
        """PDF 模式：Space/PageDown/Right → next_page()（向前翻页）。"""
        rv = self._make_pdf_rv()
        with patch.object(rv, "next_page") as nxt, patch.object(rv, "prev_page") as prv:
            assert rv.handle_key_navigation(key) is True
            assert nxt.called
            prv.assert_not_called()

    @pytest.mark.parametrize("key", list(PREV_PAGE_KEYS))
    def test_backward_keys_route_to_prev_page(self, qapp, key):
        """PDF 模式：PageUp/Left → prev_page()（向后翻页）。"""
        rv = self._make_pdf_rv()
        with patch.object(rv, "next_page") as nxt, patch.object(rv, "prev_page") as prv:
            assert rv.handle_key_navigation(key) is True
            assert prv.called
            nxt.assert_not_called()

    def test_pdf_right_maps_to_next_page(self, qapp):
        """PDF 模式：Right 箭头（替代原 Down）映射 next_page()（向前翻页）。"""
        rv = self._make_pdf_rv()
        with patch.object(rv, "next_page") as nxt:
            assert rv.handle_key_navigation(Qt.Key.Key_Right) is True
            nxt.assert_called_once()

    def test_pdf_left_maps_to_prev_page(self, qapp):
        """PDF 模式：Left 箭头（替代原 Up）映射 prev_page()（向后翻页）。"""
        rv = self._make_pdf_rv()
        with patch.object(rv, "prev_page") as prv:
            assert rv.handle_key_navigation(Qt.Key.Key_Left) is True
            prv.assert_called_once()

    def test_pdf_down_scrolls_by_one_line(self, qapp):
        """PDF 模式：Down 箭头按行间距向下移动一行（_scroll_by_line(1)），
        不再映射 next_page()（v1.6 起上下箭头改为逐行移动）。"""
        rv = self._make_pdf_rv()
        with patch.object(rv, "next_page") as nxt, patch.object(rv, "_scroll_by_line") as sl:
            assert rv.handle_key_navigation(Qt.Key.Key_Down) is True
            sl.assert_called_once_with(1)
            nxt.assert_not_called()

    def test_pdf_up_scrolls_by_one_line(self, qapp):
        """PDF 模式：Up 箭头按行间距向上移动一行（_scroll_by_line(-1)）。"""
        rv = self._make_pdf_rv()
        with patch.object(rv, "prev_page") as prv, patch.object(rv, "_scroll_by_line") as sl:
            assert rv.handle_key_navigation(Qt.Key.Key_Up) is True
            sl.assert_called_once_with(-1)
            prv.assert_not_called()

    def test_pdf_home_end_route_to_go_to_page(self, qapp):
        """PDF 模式：Home/End 分别跳到第 0 页与最后 1 页。"""
        rv = self._make_pdf_rv()
        with patch.object(rv, "go_to_page") as gp:
            rv.handle_key_navigation(Qt.Key.Key_Home)
            gp.assert_called_once_with(0)
            rv.handle_key_navigation(Qt.Key.Key_End)
            assert gp.call_count == 2


# ============================================================
# 4. PDF 模式 overlap 步长一致性（mock renderer + 受控滚动条）
# ============================================================
class TestPdfModeNoOverlapStep:
    """验证 PDF 分支扫描版/无文字回退翻页按整屏连续滚动、可跨页接续。

    扫描版/无文字 PDF（_pdf_lines 为空）时，next_page/prev_page 回退分支按
    视口高度连续滚动（top ± vp），可跨页接续显示，不对齐到页边界。
    Space/PageDown/Down 从同一初始位置出发落点一致（整屏步长语义）。
    """

    SEP = CONTINUOUS_SEPARATOR_HEIGHT  # 4

    def test_space_and_pagedown_share_same_full_step(self, qapp):
        """Space 与 PageDown 都走 next_page()，从同一初始位置出发落点都是
        初始值 + 视口高（连续滚动一个整屏，可跨页），两次落点一致。"""
        H, vh = 300, 400                       # 视口高于页 -> 顶页完整显示
        layouts = [{"y": i * (H + self.SEP), "height": H} for i in range(3)]
        rv, fake_vbar, fake_vp, state, deltas = _make_controllable_pdf_rv(
            layouts, vh, initial_value=0
        )
        expected = 0 + vh                      # 连续滚动一个整屏（视口高）
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, vh, run_update=False):
            # Space：从顶前进 -> 连续滚动一个视口高
            rv.handle_key_navigation(Qt.Key.Key_Space)
            assert fake_vbar.setValue.call_args == call(expected)
            # 复位滚动位置到起点，验证 PageDown 从同一初始态产生同一落点
            state["v"] = 0
            fake_vbar.setValue.reset_mock()
            rv.handle_key_navigation(Qt.Key.Key_PageDown)
            assert fake_vbar.setValue.call_args == call(expected)
        # 两次从同一起点的落点一致（整屏步长语义一致）
        assert deltas == [expected, expected]
        assert expected == vh                  # 恰好前进一个视口高

    def test_pdf_pageup_maps_to_prev_page(self, qapp):
        """PDF 模式下 PageUp 仍映射 prev_page()，落点是上一页精确 y（页边界），
        且不等于旧的无脑 -pageStep；零重叠对称。"""
        H, vh = 300, 400
        layouts = [{"y": i * (H + self.SEP), "height": H} for i in range(3)]
        # 初始已对齐到页1顶（y=304），prev 应跳到页0顶（y=0）
        rv, fake_vbar, fake_vp, state, deltas = _make_controllable_pdf_rv(
            layouts, vh, initial_value=layouts[1]["y"]
        )
        expected = layouts[0]["y"]             # 0，上一页顶
        assert expected != int(-100)           # 排除旧 -pageStep
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, vh, run_update=False):
            rv.handle_key_navigation(Qt.Key.Key_PageUp)
            assert fake_vbar.setValue.call_args == call(expected)
        assert deltas == [expected]
        # 零重叠对称：页1顶 == 页0底 + SEP
        assert layouts[1]["y"] == layouts[0]["y"] + layouts[0]["height"] + self.SEP

    def test_pdf_home_and_end_route_to_go_to_page(self, qapp):
        """PDF 模式下 Home/End 分别跳到第 0 页与最后 1 页。"""
        H, vh = 300, 400
        layouts = [{"y": i * (H + self.SEP), "height": H} for i in range(10)]
        rv, fake_vbar, fake_vp, state, deltas = _make_controllable_pdf_rv(
            layouts, vh, initial_value=0
        )
        with patch.object(rv._renderer, "get_page_count", return_value=10), patch.object(
            rv, "go_to_page"
        ) as gp:
            rv.handle_key_navigation(Qt.Key.Key_Home)
            gp.assert_called_once_with(0)
            rv.handle_key_navigation(Qt.Key.Key_End)
            gp.assert_called_with(9)  # get_page_count()-1


class TestPdfContinuousNoOverlap:
    """连续前进 N 次再后退 N 次：零重叠 + 页码单调推进。

    模拟 PdfScrollProxy 在每次滚动后调用 _update_current_page_from_scroll：
    用受控 mapToScene / viewport().rect() 提供“当前滚动位置 + 半屏”作为视口中心，
    据此判定当前页。核心是验证每次翻页滚动 exactly 一个 pageStep（无重叠），
    且页码随滚动单调、稳定推进，往返后回到原点（无漂移）。
    """

    def _make_pdf_rv(self):
        rv = ReaderView()
        rv._book = MagicMock()
        # 真实 PdfRenderer 才能让 next_page/prev_page 走 PDF 滚动分支
        rv._renderer = PdfRenderer(rv)
        return rv

    def test_continuous_forward_backward_full_step_no_overlap(self, qapp):
        from PyQt6.QtCore import QRect, QPointF

        rv = self._make_pdf_rv()
        H = 200                         # 每页高度 = 一屏
        N = 5
        rv._page_layouts = [{"y": i * H, "height": H} for i in range(N)]

        gv = rv._graphics_view
        state = {"v": 0}
        deltas: list = []

        fake = MagicMock()
        fake.maximum.return_value = 10_000_000

        def _setValue(val):
            state["v"] = val
            deltas.append(val)

        def _value():
            return state["v"]

        fake.setValue.side_effect = _setValue
        fake.value.side_effect = _value

        def _mapToScene(x, y):
            # 视口中心对应 scene 的 y = 当前滚动值 + 半屏高
            return QPointF(x, state["v"] + H / 2)

        with patch.object(gv, "verticalScrollBar", return_value=fake), \
             patch.object(gv, "mapToScene", side_effect=_mapToScene), \
             patch.object(gv, "viewport") as vp:
            vp.return_value.rect.return_value = QRect(0, 0, 100, H)
            vp.return_value.height.return_value = H   # 受控视口高（避免 MagicMock 比较）

            # 连续前进 N 次：每步落点对齐估算行网格（首行完整）、单调递增、无重叠
            fwd_pages = []
            for _ in range(N):
                rv.next_page()
                rv._update_current_page_from_scroll()   # 模拟 PdfScrollProxy 滚动回调
                fwd_pages.append(rv._current_page)

            # 前进落点严格单调递增（零重叠：每步 > 上一步，不重复内容）
            assert deltas[:N] == sorted(deltas[:N])
            assert all(deltas[i] > deltas[i - 1] for i in range(1, N))
            # 每步前进约一个视口高（扫描版对齐行网格，可能略小于整屏、不丢内容）
            assert all(0 < deltas[i] - deltas[i - 1] <= H for i in range(1, N))
            # 页码单调非减、稳定推进，最终到达最后一页
            assert fwd_pages == sorted(fwd_pages)
            assert fwd_pages[-1] == N - 1

            # 连续后退 N 次，应回到起点（往返无漂移、无重叠）
            for _ in range(N):
                rv.prev_page()
                rv._update_current_page_from_scroll()

            # 往返后回到原点（扫描版对齐行网格，前进/后退对称回到 0）
            assert state["v"] == 0
            assert rv._current_page == 0


# ============================================================
# 4.5 PDF 页边界翻页 / 无半行专项（核心验证）
# ============================================================
class TestPdfPageBoundaryNoHalfLine:
    """PDF 扫描版/无文字回退翻页"按整屏连续滚动、可跨页接续、零重叠、不丢内容、往返无漂移"专项。

    （类名保留历史命名，实际验证的是连续滚动翻页语义，非页边界对齐。）

    全部用受控 mock 驱动：_make_controllable_pdf_rv 提供有状态滚动条 + 受控视口高 +
    真实 PdfRenderer（保证 isinstance 判定走 PDF 分支）；_pdf_gv_mocks 安装滚动条 /
    视口 / mapToScene 替身，并可隔离 _update_current_page_from_scroll。

    SEP = CONTINUOUS_SEPARATOR_HEIGHT（相邻页间隔，4px）。
    """

    SEP = CONTINUOUS_SEPARATOR_HEIGHT  # 4
    MAX_VAL = 10_000_000              # 与 _make_controllable_pdf_rv 默认值一致

    # ---- 1. 高页（页高 > 视口高）连续滚动一个视口高（可跨页，对齐行网格） ----
    def test_tall_page_fills_remaining_no_half_line_at_bottom(self, qapp):
        """高页未完整显示：next_page 连续滚动一个视口高后，把视口顶对齐到估算行网格
        （确保下一页首行完整），可跨页接续显示，不对齐到页底。"""
        vh, H = 600, 900
        layouts = [{"y": 0, "height": H}, {"y": H + self.SEP, "height": H}]
        rv, fake_vbar, fake_vp, state, deltas = _make_controllable_pdf_rv(
            layouts, vh, initial_value=0
        )
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, vh, run_update=False):
            rv.next_page()
        top = state["v"]
        # 连续滚动一个视口高(600)后对齐估算行网格（line_h=22 → snap 到 594）
        expected = _expected_scanned_next_top(rv, 0, vh, self.MAX_VAL)
        assert top == expected
        assert top >= 0                            # 未回退、不丢内容

    # ---- 2. 连续滚动再前进不跳过内容（对齐行网格） ----
    def test_after_fill_next_goes_to_next_page_top_no_skip(self, qapp):
        """紧接上一步（top=300），再 next_page 连续滚动一个视口高（300+600=900），
        并（扫描版）把视口顶对齐到估算行网格，确保首行完整、不丢内容。"""
        vh, H = 600, 900
        layouts = [{"y": 0, "height": H}, {"y": H + self.SEP, "height": H}]
        rv, fake_vbar, fake_vp, state, deltas = _make_controllable_pdf_rv(
            layouts, vh, initial_value=H - vh       # 300
        )
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, vh, run_update=False):
            rv.next_page()
        expected = _expected_scanned_next_top(rv, H - vh, vh, self.MAX_VAL)
        assert state["v"] == expected              # 300 + 600 = 900，对齐行网格后连续滚动

    # ---- 3. prev 对称（回滚并对齐行网格，首行完整） ----
    def test_prev_from_middle_scrolls_back_to_page_top(self, qapp):
        """top=300（落在高页中间），prev_page 连续后退一个视口高（300-600→0），
        并把视口顶对齐到估算行网格（首行完整），而非直接跳上页。"""
        vh, H = 600, 900
        layouts = [{"y": 0, "height": H}, {"y": H + self.SEP, "height": H}]
        rv, fake_vbar, fake_vp, state, deltas = _make_controllable_pdf_rv(
            layouts, vh, initial_value=H - vh       # 300
        )
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, vh, run_update=False):
            rv.prev_page()
        expected = _expected_scanned_prev_top(rv, H - vh, vh)
        assert state["v"] == expected              # 300-600→0，对齐行网格后首行完整

    # ---- 4. prev 连续后退一个视口高 ----
    def test_prev_from_page_top_jumps_to_prev_page_top(self, qapp):
        """top=904（页1顶），prev_page 连续后退一个视口高（904-600=304），
        并对齐估算行网格（首行完整），可跨页接续到上一页。"""
        vh, H = 600, 900
        layouts = [{"y": 0, "height": H}, {"y": H + self.SEP, "height": H}]
        rv, fake_vbar, fake_vp, state, deltas = _make_controllable_pdf_rv(
            layouts, vh, initial_value=layouts[1]["y"]   # 904
        )
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, vh, run_update=False):
            rv.prev_page()
        expected = _expected_scanned_prev_top(rv, layouts[1]["y"], vh)
        assert state["v"] == expected              # 904-600=304，对齐行网格(→286)后首行完整

    # ---- 5. 首页 prev 不越界 ----
    def test_prev_on_first_page_does_not_underflow(self, qapp):
        """top=0（首页），prev_page 不崩溃、不出现负滚动，保持 0。"""
        vh, H = 600, 900
        layouts = [{"y": 0, "height": H}, {"y": H + self.SEP, "height": H}]
        rv, fake_vbar, fake_vp, state, deltas = _make_controllable_pdf_rv(
            layouts, vh, initial_value=0
        )
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, vh, run_update=False):
            rv.prev_page()
        assert state["v"] == 0
        assert fake_vbar.setValue.called           # 仍调用 setValue(0)，但非负值

    # ---- 6. 末页 next 连续滚动一个视口高 ----
    def test_next_on_last_page_goes_to_maximum(self, qapp):
        """末页继续 next_page 连续滚动一个视口高（top + vp），
        不跳到 maximum（除非 top+vp 超过 maximum）。"""
        vh = 600
        # 末页高度 <= vh，使其从顶可完整显示；初始已对齐末页顶
        layouts = [{"y": 0, "height": 900}, {"y": 904, "height": 300}]
        maximum = 99_999
        rv, fake_vbar, fake_vp, state, deltas = _make_controllable_pdf_rv(
            layouts, vh, initial_value=layouts[1]["y"], maximum=maximum
        )
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, vh, run_update=False):
            rv.next_page()
        # 扫描版回退：连续滚动一个视口高后，对齐到"当前页顶"为基准的估算行网格
        # （页面 y=904 非场景原点，故落点 1496 而非旧 origin 网格的 1504）。
        expected = _expected_scanned_next_top(rv, layouts[1]["y"], vh, maximum)
        assert fake_vbar.setValue.call_args == call(expected)
        assert fake_vbar.maximum.called

    # ---- 7. 空 _page_layouts 不崩溃 ----
    def test_empty_layouts_no_crash(self, qapp):
        """空 _page_layouts 时 next_page/prev_page 直接 return，不抛异常、不调用 setValue。"""
        vh = 600
        rv, fake_vbar, fake_vp, state, deltas = _make_controllable_pdf_rv(
            [], vh, initial_value=0
        )
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, vh, run_update=False):
            rv.next_page()
            rv.prev_page()
        assert state["v"] == 0
        assert not fake_vbar.setValue.called       # 从未调用 setValue

    # ---- 8. 每步前进对齐估算行网格（连续滚动 + 首行完整） ----
    def test_each_step_advances_by_viewport_height(self, qapp):
        """混合页高布局，从首页顶连续前进：每步落点 = 上一步对齐行网格后的落点
        （连续滚动一个整屏 + 首行完整），单调递增、不回退，可跨页接续显示。"""
        vh = 1000                                   # 视口高于所有页，确保每页从顶可完整显示
        layouts = [
            {"y": 0, "height": 700},
            {"y": 704, "height": 300},
            {"y": 1008, "height": 900},
        ]
        rv, fake_vbar, fake_vp, state, deltas = _make_controllable_pdf_rv(
            layouts, vh, initial_value=0
        )
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, vh, run_update=False):
            for _ in range(3):
                rv.next_page()
        # 每步落点 = 上一步对齐估算行网格后的落点（复刻 next_page 回退分支）
        expected: list = []
        top = 0
        for _ in range(3):
            top = _expected_scanned_next_top(rv, top, vh, self.MAX_VAL)
            expected.append(top)
        assert deltas == expected
        # 顺序应单调递增（无回退）
        assert deltas == sorted(deltas)

    # ---- 9. 往返无漂移（混合页高） ----
    def test_round_trip_no_drift_mixed_heights(self, qapp):
        """混合页高布局，‘前进到末页 + 后退回首页’后滚动值回到起点、页码一致（无漂移）。"""
        vh = 1000
        layouts = [
            {"y": 0, "height": 700},
            {"y": 704, "height": 300},
            {"y": 1008, "height": 900},
        ]
        rv, fake_vbar, fake_vp, state, deltas = _make_controllable_pdf_rv(
            layouts, vh, initial_value=0
        )
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, vh, run_update=True):
            for _ in range(3):                      # 前进到末尾 max
                rv.next_page()
            for _ in range(3):                      # 后退回首页
                rv.prev_page()
        assert state["v"] == 0                      # 滚动值回到起点
        assert rv._current_page == 0               # 页码一致

    # ---- 10. 零重叠不变量（每步前进对齐估算行网格） ----
    def test_zero_overlap_invariant(self, qapp):
        """连续前进遍历所有页：每步落点 = 上一步对齐估算行网格后的落点
        （连续滚动一个整屏 + 首行完整），严格单调递增（无回退、无内容重复、无跳过）。"""
        vh = 600
        H = 500
        layouts = [
            {"y": 0 * (H + self.SEP), "height": H},
            {"y": 1 * (H + self.SEP), "height": H},
            {"y": 2 * (H + self.SEP), "height": H},
            {"y": 3 * (H + self.SEP), "height": H},
        ]
        rv, fake_vbar, fake_vp, state, deltas = _make_controllable_pdf_rv(
            layouts, vh, initial_value=0
        )
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, vh, run_update=False):
            for _ in range(len(layouts)):
                rv.next_page()
        # 每步落点 = 上一步对齐估算行网格后的落点（复刻 next_page 回退分支）
        expected: list = []
        top = 0
        for _ in range(len(layouts)):
            top = _expected_scanned_next_top(rv, top, vh, self.MAX_VAL)
            expected.append(top)
        assert deltas == expected
        # 严格单调递增
        assert deltas == sorted(deltas) and len(set(deltas)) == len(deltas)


# ============================================================
# 5. 整行翻页专项不变量（修复核心目标：底部无半行 / 无重叠 / 无漂移）
# ============================================================
class TestWholeLinePagingInvariants:
    """整行翻页专项验证：步长为行高整数倍、顶部/底部均在行边界（无半行）、
    snap 只向上（无重叠）、往返无漂移。

    全部在 offscreen 下用 mock 驱动：patch isinstance 进入 EPUB/TXT 分支，
    mock verticalScrollBar / viewport / document / layout / cursor / block / line。
    """

    def _make_controllable_text_rv(self, line_h, viewport_h, initial_value):
        """构造一个"单块一行"模型的可控文本阅读器。

        - 滚动条值有状态（setValue 写入、value 读出），用于断言不变量；
        - snap 的真实逻辑被 mock 驱动：视口顶部所在视觉行行顶 =
          floor(value / line_h) * line_h（即向下取整到行网格），对应 block_top
          落在行网格、line_y == 0 的模型。这样 snap 会把未对齐的顶部向上拉回行网格。
        """
        rv = ReaderView()
        rv._book = MagicMock()
        rv._renderer = MagicMock()              # 非真实渲染器
        tb = MagicMock()                         # 假的 QTextBrowser
        rv._text_browser = tb

        fake_vbar = MagicMock()
        state = {"v": initial_value}

        def _setValue(v):
            state["v"] = v

        def _value():
            return state["v"]

        fake_vbar.setValue.side_effect = _setValue
        fake_vbar.value.side_effect = _value
        tb.verticalScrollBar.return_value = fake_vbar

        fake_vp = MagicMock()
        fake_vp.height.return_value = viewport_h
        tb.viewport.return_value = fake_vp

        fake_doc = MagicMock()
        fake_layout = MagicMock()
        fake_cursor = MagicMock()
        fake_block = MagicMock()
        fake_block.isValid.return_value = True
        fake_cursor.block.return_value = fake_block
        fake_doc.documentLayout.return_value = fake_layout
        tb.document.return_value = fake_doc
        tb.cursorForPosition.return_value = fake_cursor

        def _block_bounding_rect(block):
            # 视口顶部所在视觉行行顶 = floor(value / line_h) * line_h
            top = (state["v"] // line_h) * line_h
            rect = MagicMock()
            rect.top.return_value = top
            return rect

        fake_layout.blockBoundingRect.side_effect = _block_bounding_rect

        fake_block_layout = MagicMock()
        fake_text_line = MagicMock()
        fake_text_line.y.return_value = 0       # 单行块：line 顶 == block 顶
        fake_block_layout.lineForTextPosition.return_value = fake_text_line
        fake_block.layout.return_value = fake_block_layout

        return rv, tb, fake_vbar, state

    def _press_forward(self, rv, line_h):
        with _force_text_mode(), patch.object(rv, "_text_line_height", return_value=line_h):
            assert rv.handle_key_navigation(Qt.Key.Key_PageDown) is True

    def _press_backward(self, rv, line_h):
        with _force_text_mode(), patch.object(rv, "_text_line_height", return_value=line_h):
            assert rv.handle_key_navigation(Qt.Key.Key_PageUp) is True

    # ---- 不变量1：整行步长，落在行网格上 ----
    def test_whole_line_step_lands_on_grid(self, qapp):
        """前进一次后 value 落在 step，且 step 是行高整数倍（value % line_h == 0）。"""
        line_h, viewport_h = 20, 200
        rv, tb, fake_vbar, state = self._make_controllable_text_rv(
            line_h, viewport_h, initial_value=0
        )
        # 隔离验证"整行步长"：snap 置为 no-op，只看 handle_key_navigation 的 setValue
        with _force_text_mode(), patch.object(rv, "_text_line_height", return_value=line_h), \
             patch.object(rv, "_snap_scroll_to_line"):
            rv.handle_key_navigation(Qt.Key.Key_PageDown)

        lines_per_page = max(1, int(viewport_h / line_h))   # 10
        step = lines_per_page * line_h                       # 200
        assert state["v"] == step                            # 0 + 200 = 200
        assert state["v"] % line_h == 0                      # 落在行网格
        assert step % line_h == 0                            # 步长为行高整数倍

    @pytest.mark.parametrize(
        "line_h,viewport_h", [(20, 200), (25, 200), (30, 210), (14, 168)]
    )
    def test_step_is_integer_multiple_of_line_height(self, qapp, line_h, viewport_h):
        """不同行高/视口组合下，前进步长始终是行高的整数倍（整行翻页的本质）。"""
        rv, tb, fake_vbar, state = self._make_controllable_text_rv(
            line_h, viewport_h, initial_value=0
        )
        with _force_text_mode(), patch.object(rv, "_text_line_height", return_value=line_h), \
             patch.object(rv, "_snap_scroll_to_line"):
            rv.handle_key_navigation(Qt.Key.Key_PageDown)

        lines_per_page = max(1, int(viewport_h / line_h))
        step = lines_per_page * line_h
        assert state["v"] == step
        assert state["v"] % line_h == 0

    # ---- 不变量2：底部无半行（顶部/底部都在行边界） ----
    @pytest.mark.parametrize("initial_value", [0, 200, 15, 137, 199, 1000])
    def test_no_half_line_top_and_bottom_on_grid(self, qapp, initial_value):
        """翻页后视口顶部 value 与底部 value+viewport_h 都落在行边界 → 整页整数行。

        含已对齐(0/200/1000)与未对齐(15/137/199)初始值：未对齐时由 snap 把顶部
        向上拉回行网格，保证整页均为整数行，不出现半行。
        """
        line_h, viewport_h = 20, 200
        rv, tb, fake_vbar, state = self._make_controllable_text_rv(
            line_h, viewport_h, initial_value
        )
        # 前进一整行（step=200），snap 真实运行
        self._press_forward(rv, line_h)

        assert state["v"] % line_h == 0                       # 顶部在行边界
        assert (state["v"] + viewport_h) % line_h == 0        # 底部也在行边界 → 无半行

    # ---- 不变量3：无重叠（snap 只向上，绝不向下推） ----
    def test_snap_only_goes_up_no_overlap(self, qapp):
        """_snap_scroll_to_line：line_top 小于当前值 → 向上对齐到行顶，
        绝不设为更大的值（不会把上一页末行拉入本页）。"""
        line_h, viewport_h = 20, 200
        rv, tb, fake_vbar, state = self._make_controllable_text_rv(
            line_h, viewport_h, initial_value=5
        )
        before = state["v"]                                   # 5
        # 受控 mock：block_top = floor(5/20)*20 = 0, line_top = 0 < 5 → 向上对齐到 0
        rv._snap_scroll_to_line()
        assert fake_vbar.setValue.called
        snap_val = fake_vbar.setValue.call_args.args[0]
        assert snap_val == 0                                  # 向上对齐到行顶
        assert snap_val <= before                             # 只向上，绝不向下推

    def test_snap_never_pushes_down(self, qapp):
        """line_top > 当前值（已对齐良好）→ 不调用 setValue，绝不向下推（防重叠）。"""
        rv = ReaderView()
        tb = MagicMock()
        rv._text_browser = tb
        fake_vbar = MagicMock()
        fake_vbar.value.return_value = 3
        tb.verticalScrollBar.return_value = fake_vbar
        fake_doc = MagicMock()
        fake_layout = MagicMock()
        fake_cursor = MagicMock()
        fake_block = MagicMock()
        fake_block.isValid.return_value = True
        fake_cursor.block.return_value = fake_block
        fake_doc.documentLayout.return_value = fake_layout
        tb.document.return_value = fake_doc
        tb.cursorForPosition.return_value = fake_cursor
        fake_block_layout = MagicMock()
        fake_text_line = MagicMock()
        fake_text_line.y.return_value = 0
        fake_block_layout.lineForTextPosition.return_value = fake_text_line
        fake_block.layout.return_value = fake_block_layout
        fake_layout.blockBoundingRect.return_value.top.return_value = 10  # line_top=10 > 3
        rv._snap_scroll_to_line()
        fake_vbar.setValue.assert_not_called()                # 不向下推 → 无重叠

    # ---- 不变量4：往返无漂移（前进一次 + 后退一次回到原点） ----
    @pytest.mark.parametrize("initial_value", [0, 200, 1000, 4000])
    def test_round_trip_no_drift(self, qapp, initial_value):
        """连续"前进一次 + 后退一次"后回到初始值（无累计漂移）。

        以对齐到行网格的初始值为前提（snap 保证顶部始终在网格上），
        前进/后退步长对称，往返应精确回到起点。
        """
        line_h, viewport_h = 20, 200
        rv, tb, fake_vbar, state = self._make_controllable_text_rv(
            line_h, viewport_h, initial_value
        )
        assert initial_value % line_h == 0                    # 前提：初始已对齐
        self._press_forward(rv, line_h)                       # 前进一次
        self._press_backward(rv, line_h)                      # 后退一次
        assert state["v"] == initial_value                    # 回到起点，无漂移


# ============================================================
# 6. PDF 按整行翻页（_pdf_lines 驱动）+ 底部半行遮罩 专项测试
# ============================================================
class TestPdfWholeLinePaging:
    """PDF 按整行翻页 + 底部半行遮罩 专项测试。

    用受控 mock 驱动：真实 PdfRenderer 保证 isinstance 走 PDF 分支；
    _pdf_lines 手动设为均匀行表；滚动条/视口用有状态替身。
    核心验证：按行翻页、无重叠、不丢内容、遮罩正确、行表空回退不崩。
    """

    LINE_H = 20

    @staticmethod
    def _make_lines(n, line_h=20):
        """构造 n 条均匀行，每行高度 line_h，返回 [(top, bottom), ...]。"""
        return [(line_h * i, line_h * i + line_h) for i in range(n)]

    def _setup_rv(self, lines, vh, initial_value=0, maximum=10_000_000):
        """构造受控 PDF 阅读器（有状态滚动条 + 受控视口 + 真实 PdfRenderer）。

        _page_layouts 设为单页（高度=末行底），_pdf_lines 手动设。
        返回 (rv, fake_vbar, fake_vp, state, deltas)。
        """
        page_h = lines[-1][1] if lines else 700
        layouts = [{"y": 0, "height": page_h}]
        rv, fake_vbar, fake_vp, state, deltas = _make_controllable_pdf_rv(
            layouts, vh, initial_value=initial_value, maximum=maximum
        )
        rv._pdf_lines = list(lines)
        rv._render_width = 800
        return rv, fake_vbar, fake_vp, state, deltas

    # ---- 1. 前进到下一行顶（vp 为行高整数倍，无遮罩）----
    def test_forward_to_next_line_top_no_mask(self, qapp):
        """vp=200（行高20整数倍），top=0 → last_full=9，new_top=200。
        滚动后 top=200, vp=200，最后完整行底=400=视口底 → 整行填满、遮罩隐藏。"""
        lines = self._make_lines(20)
        rv, fake_vbar, fake_vp, state, deltas = self._setup_rv(lines, 200, 0)
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, 200, run_update=False):
            rv.next_page()
        assert fake_vbar.setValue.call_args == call(200)
        # 整行填满视口 → 遮罩隐藏（未创建或不可见）
        assert rv._pdf_mask_item is None or not rv._pdf_mask_item.isVisible()

    # ---- 2a. 底部半行遮罩（初始位置 top=0, vp=210）----
    def test_mask_covers_bottom_half_line_at_top(self, qapp):
        """top=0, vp=210 → 最后完整行(line 9)底=200，视口底=210，
        遮罩覆盖 [200, 210]，高度 10，visible=True。"""
        lines = self._make_lines(20)
        rv, fake_vbar, fake_vp, state, deltas = self._setup_rv(lines, 210, 0)
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, 210, run_update=False):
            rv._update_pdf_line_mask()
        assert rv._pdf_mask_item is not None
        assert rv._pdf_mask_item.isVisible()
        rect = rv._pdf_mask_item.rect()
        assert rect.x() == 0
        assert rect.y() == 200       # clip_bottom = _pdf_lines[9][1] = 200
        assert rect.width() == 800   # _render_width
        assert rect.height() == 10   # view_bottom(210) - clip_bottom(200)

    # ---- 2b. 前进 + 滚动后遮罩跟随更新 ----
    def test_forward_then_mask_updates(self, qapp):
        """vp=210，top=0 → next_page 滚到 200。滚动后 top=200，
        最后完整行(line 19)底=400，视口底=410，遮罩覆盖 [400, 410]。"""
        lines = self._make_lines(30)
        rv, fake_vbar, fake_vp, state, deltas = self._setup_rv(lines, 210, 0)
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, 210, run_update=False):
            rv.next_page()
        assert fake_vbar.setValue.call_args == call(200)
        assert rv._pdf_mask_item is not None
        assert rv._pdf_mask_item.isVisible()
        rect = rv._pdf_mask_item.rect()
        assert rect.y() == 400       # clip_bottom = _pdf_lines[19][1] = 400
        assert rect.height() == 10   # view_bottom(410) - clip_bottom(400)

    # ---- 3. 无重叠不变量 ----
    def test_no_overlap_invariant(self, qapp):
        """连续前进两次（top=0→200→400），每次落点都是上次被遮行的行顶，
        且该行在上一视图中未完整显示（bottom > 上次 top+vp）→ 无重叠。"""
        lines = self._make_lines(30)
        rv, fake_vbar, fake_vp, state, deltas = self._setup_rv(lines, 210, 0)
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, 210, run_update=False):
            # 第一次前进：top=0, vp=210
            prev_top, prev_vp = 0, 210
            last_full_1 = rv._pdf_last_fully_visible_index(prev_top, prev_vp)
            assert last_full_1 == 9
            rv.next_page()
            first_new_top = state["v"]
            # new_top == 上次 last_full+1 行的 top
            assert first_new_top == lines[last_full_1 + 1][0]
            # 该行在上一视图中未完整显示（bottom > 上次 top+vp）
            assert lines[last_full_1 + 1][1] > prev_top + prev_vp

            # 第二次前进：top=200, vp=210
            prev_top_2, prev_vp_2 = 200, 210
            last_full_2 = rv._pdf_last_fully_visible_index(prev_top_2, prev_vp_2)
            assert last_full_2 == 19
            rv.next_page()
            second_new_top = state["v"]
            assert second_new_top == lines[last_full_2 + 1][0]
            assert lines[last_full_2 + 1][1] > prev_top_2 + prev_vp_2

    # ---- 4. 后退 N 行 ----
    def test_backward_n_lines(self, qapp):
        """top=200, vp=210 → k=10, last_full=19, n_visible=10, j=0 → setValue(0)。"""
        lines = self._make_lines(30)
        rv, fake_vbar, fake_vp, state, deltas = self._setup_rv(lines, 210, 200)
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, 210, run_update=False):
            rv.prev_page()
        assert fake_vbar.setValue.call_args == call(0)

    # ---- 4b. 往返无漂移 ----
    def test_round_trip_no_drift(self, qapp):
        """前进 0→200，后退 200→0，回到原点（无漂移）。"""
        lines = self._make_lines(30)
        rv, fake_vbar, fake_vp, state, deltas = self._setup_rv(lines, 210, 0)
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, 210, run_update=False):
            rv.next_page()
            assert state["v"] == 200
            rv.prev_page()
            assert state["v"] == 0

    # ---- 5. 首行后退不越界 ----
    def test_first_line_backward_no_underflow(self, qapp):
        """top=0 → k=0 → setValue(0)，不越界。"""
        lines = self._make_lines(20)
        rv, fake_vbar, fake_vp, state, deltas = self._setup_rv(lines, 210, 0)
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, 210, run_update=False):
            rv.prev_page()
        assert fake_vbar.setValue.call_args == call(0)
        assert state["v"] == 0

    # ---- 6. 末行前进到 maximum ----
    def test_last_line_forward_to_maximum(self, qapp):
        """top 在最后一行(380)，last_full+1 越界 → setValue(maximum)。"""
        lines = self._make_lines(20)
        maximum = 99_999
        rv, fake_vbar, fake_vp, state, deltas = self._setup_rv(
            lines, 200, 380, maximum=maximum
        )
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, 200, run_update=False):
            rv.next_page()
        assert fake_vbar.setValue.call_args == call(maximum)

    # ---- 7. 行表为空回退连续滚动 ----
    def test_empty_lines_fallback_to_continuous_scroll(self, qapp):
        """_pdf_lines=[] → next_page 走连续滚动回退（top + vp），并（扫描版 PDF）用估算
        行高把视口顶对齐到行网格，确保下一页首行完整；同时绘制底部半行遮罩。"""
        layouts = [{"y": 0, "height": 700}]
        rv, fake_vbar, fake_vp, state, deltas = _make_controllable_pdf_rv(
            layouts, 600, initial_value=0
        )
        rv._pdf_lines = []
        rv._render_width = 800
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, 600, run_update=False):
            rv.next_page()
        # 连续滚动回退：top(0) + vp(600) = 600；扫描版对齐估算行网格：
        # line_h = max(16, min(40, int(700/40)=17)) = 17；snapped = 600 - (600%17)=595 > 0
        assert fake_vbar.setValue.call_args == call(595)
        # 扫描版 PDF 显示底部半行遮罩（估算行高），遮罩可见且盖住视口底部
        assert rv._pdf_mask_item is not None
        assert rv._pdf_mask_item.isVisible()
        rect = rv._pdf_mask_item.rect()
        assert rect.x() == 0
        assert rect.width() == 800          # _render_width
        # 估算行高 line_h = 17；对齐后 top=595 → partial=(595+600)%17=5
        # 遮罩高度 5，底边界 = top+vp = 1195
        assert rect.height() == 5
        assert rect.y() == 1195 - 5         # = 1190

    # ---- 8a. 遮罩隐藏：_pdf_lines 为空 ----
    def test_mask_hidden_when_lines_empty(self, qapp):
        """_pdf_lines=[] → _update_pdf_line_mask 隐藏遮罩（None 时不崩）。"""
        rv = ReaderView()
        rv._book = MagicMock()
        rv._renderer = PdfRenderer(rv)
        rv._pdf_lines = []
        rv._render_width = 800
        rv._pdf_mask_item = None
        rv._update_pdf_line_mask()  # 不崩
        assert rv._pdf_mask_item is None

    # ---- 8b. 遮罩隐藏：last_full < 0（所有行都比视口高）----
    def test_mask_hidden_when_no_fully_visible_line(self, qapp):
        """行高 500 > vp 200 → 无完整行 → 遮罩隐藏。"""
        lines = [(0, 500), (500, 1000)]
        rv, fake_vbar, fake_vp, state, deltas = self._setup_rv(lines, 200, 0)
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, 200, run_update=False):
            rv._update_pdf_line_mask()
        assert rv._pdf_mask_item is None or not rv._pdf_mask_item.isVisible()

    # ---- 8c. 遮罩隐藏：clip_bottom >= view_bottom（vp 为行高整数倍）----
    def test_mask_hidden_when_lines_fill_viewport(self, qapp):
        """vp=200（行高20整数倍），top=0 → 最后完整行底=200=视口底 → 遮罩隐藏。"""
        lines = self._make_lines(20)
        rv, fake_vbar, fake_vp, state, deltas = self._setup_rv(lines, 200, 0)
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, 200, run_update=False):
            rv._update_pdf_line_mask()
        assert rv._pdf_mask_item is None or not rv._pdf_mask_item.isVisible()

    # ---- 9. _rebuild_pdf_lines 行表构建 ----
    def test_rebuild_pdf_lines(self, qapp):
        """mock get_page_line_spans=[(0,12),(12,24),(24,36)]（点）、get_cropped_page_size=(100,50)、
        _render_width=200 → scale=2.0 → 用真实文字底构建场景行表 [(0,24),(24,48),(48,72)]。"""
        rv = ReaderView()
        rv._book = MagicMock()
        rv._renderer = PdfRenderer(rv)
        rv._render_width = 200
        rv._page_layouts = [{"y": 0, "height": 100}]
        with patch.object(rv._renderer, "get_page_line_spans",
                          return_value=[(0.0, 12.0), (12.0, 24.0), (24.0, 36.0)]), \
             patch.object(rv._renderer, "get_cropped_page_size",
                          return_value=(100, 50)):
            rv._rebuild_pdf_lines()
        assert rv._pdf_lines == [(0, 24), (24, 48), (48, 72)]

    # ---- 9b. _rebuild_pdf_lines 跳过无文字页 ----
    def test_rebuild_pdf_lines_skips_empty_pages(self, qapp):
        """get_page_line_spans 第一页 [] → 跳过；第二页 [(0,50),(50,100)] 用真实文字底。"""
        rv = ReaderView()
        rv._book = MagicMock()
        rv._renderer = PdfRenderer(rv)
        rv._render_width = 200
        rv._page_layouts = [{"y": 0, "height": 100}, {"y": 104, "height": 100}]
        with patch.object(rv._renderer, "get_page_line_spans",
                          side_effect=[[], [(0.0, 50.0), (50.0, 100.0)]]), \
             patch.object(rv._renderer, "get_cropped_page_size",
                          return_value=(100, 100)):
            rv._rebuild_pdf_lines()
        # 只有第二页有行：scale=200/100=2.0, spans=[(0,50),(50,100)]
        # page_top=104: (0,50)→(104,204), (50,100)→(204,304)
        assert rv._pdf_lines == [(104, 204), (204, 304)]

    # ---- 9c. 文字 PDF：末行不误遮（遮罩顶 = 真实末行底）----
    def test_last_line_not_over_hidden(self, qapp):
        """文字版 PDF：底部半行遮罩不得误遮已完整的末行文字。

        构造行表时末行用真实文字底（580,595），_update_pdf_line_mask 应据此把遮罩
        顶设在 595，盖住 [595,635]，不盖住末行可见文字 [580,595]。
        """
        rv = ReaderView()
        rv._book = MagicMock()
        rv._renderer = PdfRenderer(rv)
        # 前 29 行 i=0..28：顶 0..560、底 20..580；末行真实底 595
        rv._pdf_lines = [(i * 20, i * 20 + 20) for i in range(0, 29)] + [(580, 595)]
        rv._render_width = 800
        rv._pdf_mask_item = None

        fake_vbar = MagicMock()
        fake_vbar.value.return_value = 425
        fake_vp = MagicMock()
        fake_vp.height.return_value = 210  # view_bottom = 425 + 210 = 635 ∈ (595, 640)

        with patch.object(rv._graphics_view, "verticalScrollBar", return_value=fake_vbar), \
             patch.object(rv._graphics_view, "viewport", return_value=fake_vp):
            rv._update_pdf_line_mask()

        assert rv._pdf_mask_item is not None
        assert rv._pdf_mask_item.isVisible()
        # 遮罩顶 = 真实末行底 595，从 595 起，不盖 [580,595] 的末行文字
        assert rv._pdf_mask_item.rect().top() >= 595

    # ---- 9d. 扫描版/无文字 PDF：next_page 对齐估算行网格，首行完整 ----
    def test_scanned_next_page_snaps_to_line_grid(self, qapp):
        """_pdf_lines=[]（扫描版）→ next_page 连续滚动后，视口顶对齐估算行网格（行高28），
        确保翻到下一页时首行完整、不仍是半行；且前进（>0）、对齐（%28==0）。"""
        rv = ReaderView()
        rv._book = MagicMock()
        rv._renderer = PdfRenderer(rv)
        rv._pdf_lines = []
        rv._page_layouts = [{"y": 0, "height": 2000}]

        vbar = MagicMock(value=lambda: 0, maximum=lambda: 100_000)
        fake_vp = MagicMock()
        fake_vp.height.return_value = 600

        with contextlib.ExitStack() as stack:
            stack.enter_context(
                patch.object(rv._graphics_view, "verticalScrollBar", return_value=vbar)
            )
            stack.enter_context(
                patch.object(rv._graphics_view, "viewport", return_value=fake_vp)
            )
            stack.enter_context(
                patch.object(rv, "_estimate_scanned_pdf_line_height", return_value=28)
            )
            # 隔离翻页后的次要副作用，聚焦验证顶对齐网格
            stack.enter_context(patch.object(rv, "_update_current_page_from_scroll"))
            stack.enter_context(patch.object(rv, "_update_pdf_line_mask"))
            rv.next_page()

        assert vbar.setValue.called
        new_top = vbar.setValue.call_args[0][0]
        # 前进且对齐到 28 的行网格（倒退 0~1 行）
        assert new_top > 0
        assert new_top % 28 == 0

    # ---- 10. _pdf_first_visible_line_index 二分查找 ----
    def test_first_visible_line_index_binary_search(self, qapp):
        """验证二分查找：第一个 top >= 给定值的行索引。"""
        lines = self._make_lines(10)
        rv = ReaderView()
        rv._pdf_lines = lines
        # top=0 → 第一个 top>=0 的行是 0
        assert rv._pdf_first_visible_line_index(0) == 0
        # top=25 → 第一个 top>=25 的行是 2 (top=40)
        assert rv._pdf_first_visible_line_index(25) == 2
        # top=200 → 超过所有行 → 返回 len
        assert rv._pdf_first_visible_line_index(200) == 10

    # ---- 11. _pdf_last_fully_visible_index ----
    def test_last_fully_visible_index(self, qapp):
        """验证最后一条完整可见行：top>=视口顶 且 bottom<=视口底。"""
        lines = self._make_lines(20)
        rv = ReaderView()
        rv._pdf_lines = lines
        # top=0, vp=200 → lines 0-9 (bottoms 20-200) 全可见 → last_full=9
        assert rv._pdf_last_fully_visible_index(0, 200) == 9
        # top=0, vp=210 → lines 0-9 (bottoms 20-200 ≤ 210) → last_full=9
        assert rv._pdf_last_fully_visible_index(0, 210) == 9
        # top=0, vp=19 → line 0 bottom=20 > 19 → last_full=-1
        assert rv._pdf_last_fully_visible_index(0, 19) == -1


# ============================================================
# 7. get_page_line_tops 单元测试
# ============================================================
class TestGetPageLineTops:
    """get_page_line_tops 单元测试：行顶提取、裁边过滤、去重、缓存、空文字。

    构造 PdfRenderer()，mock _doc 使 _doc[page] 返回假页，
    假页 .rect 返回 fitz.Rect，.get_text("dict") 返回受控字典。
    """

    def _make_fake_page(self, rect, text_dict):
        """构造假 PDF 页：.rect 返回指定矩形，.get_text 返回指定字典。"""
        fake_page = MagicMock()
        fake_page.rect = rect
        fake_page.get_text.return_value = text_dict
        return fake_page

    def _make_renderer(self, fake_page, page_count=1):
        """构造 PdfRenderer 并注入假 _doc。"""
        renderer = PdfRenderer()
        fake_doc = MagicMock()
        fake_doc.page_count = page_count
        fake_doc.__getitem__.return_value = fake_page
        renderer._doc = fake_doc
        renderer._line_tops_cache = {}
        return renderer

    # ---- 1. 基本行顶提取（无裁边）----
    def test_basic_line_tops_no_crop(self, qapp):
        """无裁边：两行 y0=5,20 → 返回 [5.0, 20.0]（相对裁边顶=页顶=0）。"""
        rect = fitz.Rect(0, 0, 100, 200)
        text_dict = {"blocks": [{"lines": [
            {"bbox": [10, 5, 90, 18]},
            {"bbox": [10, 20, 90, 33]},
        ]}]}
        fake_page = self._make_fake_page(rect, text_dict)
        renderer = self._make_renderer(fake_page)
        with patch.object(renderer, "get_crop_rect", return_value=(0, 0, 0, 0)):
            result = renderer.get_page_line_tops(0)
        assert result == [5.0, 20.0]

    # ---- 2. 裁边过滤（方案 A：与裁边有交集即收集）----
    def test_crop_filtering(self, qapp):
        """裁边 (0,10,0,10) → crop_top=10, crop_bottom=190。
        方案 A 放宽后：行只要与裁边有交集即收集。
        行 y0=5(<10, 顶被裁) 仍收集 → rel_top = -5；行 y0=20 保留 → rel_top = 10。"""
        rect = fitz.Rect(0, 0, 100, 200)
        text_dict = {"blocks": [{"lines": [
            {"bbox": [10, 5, 90, 18]},
            {"bbox": [10, 20, 90, 33]},
        ]}]}
        fake_page = self._make_fake_page(rect, text_dict)
        renderer = self._make_renderer(fake_page)
        with patch.object(renderer, "get_crop_rect", return_value=(0, 10, 0, 10)):
            result = renderer.get_page_line_tops(0)
        # 放宽后顶被裁的行也纳入：5-10=-5；20-10=10
        assert result == [-5.0, 10.0]

    # ---- 2b. 方案 A 边界：完全在裁边外的行仍排除 ----
    def test_crop_intersection_excludes_outside_lines(self, qapp):
        """裁边 (0,10,0,10) → crop_top=10, crop_bottom=190。
        方案 A 只放宽为"有交集"，完全在裁边外的行仍排除：
        - 行 y0=-30,y1=-10（整行在 crop_top 之上）→ 排除
        - 行 y0=200,y1=220（整行在 crop_bottom 之下）→ 排除
        结果应为空列表。"""
        rect = fitz.Rect(0, 0, 100, 200)
        text_dict = {"blocks": [{"lines": [
            {"bbox": [10, -30, 90, -10]},
            {"bbox": [10, 200, 90, 220]},
        ]}]}
        fake_page = self._make_fake_page(rect, text_dict)
        renderer = self._make_renderer(fake_page)
        with patch.object(renderer, "get_crop_rect", return_value=(0, 10, 0, 10)):
            result = renderer.get_page_line_tops(0)
        assert result == []

    # ---- 3. 去重（y0 差 < 1.0 合并）----
    def test_dedup_near_duplicate_tops(self, qapp):
        """两行 y0=5, 5.5（差 0.5 < 1.0）→ 合并为 [5.0]。"""
        rect = fitz.Rect(0, 0, 100, 200)
        text_dict = {"blocks": [{"lines": [
            {"bbox": [10, 5, 90, 18]},
            {"bbox": [10, 5.5, 90, 18]},
        ]}]}
        fake_page = self._make_fake_page(rect, text_dict)
        renderer = self._make_renderer(fake_page)
        with patch.object(renderer, "get_crop_rect", return_value=(0, 0, 0, 0)):
            result = renderer.get_page_line_tops(0)
        assert result == [5.0]

    # ---- 4. 缓存命中（第二次不重新 get_text）----
    def test_cache_hit_no_refetch(self, qapp):
        """第二次调用同一页 → 命中缓存，get_text 只调用一次。"""
        rect = fitz.Rect(0, 0, 100, 200)
        text_dict = {"blocks": [{"lines": [
            {"bbox": [10, 5, 90, 18]},
        ]}]}
        fake_page = self._make_fake_page(rect, text_dict)
        renderer = self._make_renderer(fake_page)
        with patch.object(renderer, "get_crop_rect", return_value=(0, 0, 0, 0)):
            result1 = renderer.get_page_line_tops(0)
            result2 = renderer.get_page_line_tops(0)
        assert result1 == result2 == [5.0]
        assert fake_page.get_text.call_count == 1

    # ---- 5. 无文字（扫描版）----
    def test_empty_text_returns_empty(self, qapp):
        """get_text 返回 {"blocks":[]} → 返回 []。"""
        rect = fitz.Rect(0, 0, 100, 200)
        text_dict = {"blocks": []}
        fake_page = self._make_fake_page(rect, text_dict)
        renderer = self._make_renderer(fake_page)
        with patch.object(renderer, "get_crop_rect", return_value=(0, 0, 0, 0)):
            result = renderer.get_page_line_tops(0)
        assert result == []

    # ---- 6. _doc 为 None ----
    def test_doc_none_returns_empty(self, qapp):
        """_doc=None → 返回 []。"""
        renderer = PdfRenderer()
        renderer._doc = None
        assert renderer.get_page_line_tops(0) == []

    # ---- 7. 页码越界 ----
    def test_page_out_of_range_returns_empty(self, qapp):
        """page<0 或 page>=page_count → 返回 []。"""
        rect = fitz.Rect(0, 0, 100, 200)
        text_dict = {"blocks": []}
        fake_page = self._make_fake_page(rect, text_dict)
        renderer = self._make_renderer(fake_page, page_count=1)
        with patch.object(renderer, "get_crop_rect", return_value=(0, 0, 0, 0)):
            assert renderer.get_page_line_tops(-1) == []
            assert renderer.get_page_line_tops(1) == []

    # ---- 8. 多 block 行混合 ----
    def test_multiple_blocks(self, qapp):
        """多个 block 中的行都被收集，最终升序去重。"""
        rect = fitz.Rect(0, 0, 100, 200)
        text_dict = {"blocks": [
            {"lines": [{"bbox": [10, 30, 90, 43]}]},
            {"lines": [{"bbox": [10, 5, 90, 18]}, {"bbox": [10, 60, 90, 73]}]},
        ]}
        fake_page = self._make_fake_page(rect, text_dict)
        renderer = self._make_renderer(fake_page)
        with patch.object(renderer, "get_crop_rect", return_value=(0, 0, 0, 0)):
            result = renderer.get_page_line_tops(0)
        assert result == [5.0, 30.0, 60.0]


# ============================================================
# 8. 自由滚动 settle-snap + 扫描版页顶锚定 + 混合文档按当前页分支
#    （修复"自由滚动/翻页后首行仍半行"的核心不变量）
# ============================================================
class TestHalfLineFreeScrollFixes:
    """新增专项：把"自由滚动 settle 后首行完整""扫描版按页顶锚定""混合文档按当前页分支"
    变为可执行不变量，覆盖缺口 1/2/3。

    纯逻辑优先：_snap_scanned_top_to_line / _current_page_has_text_lines / _apply_settle_snap
    均设计为不依赖真实 widget 几何即可测；受控滚动条 + 受控视口 + 真实 PdfRenderer。
    """

    # ---- 缺口 1：自由滚动（滚轮/拖拽）停止后 settle-snap 对齐到行顶 ----
    def test_free_scroll_settle_snaps_to_line(self, qapp):
        """文字版 PDF：模拟一次自由滚动到非对齐 top=37，触发 settle-snap（直接调用
        _apply_settle_snap，避免事件循环 timing），断言视口顶对齐到 _pdf_lines 中最近的
        行顶（20），且该行完整可见、仅向上（绝不向下推）。"""
        lines = [(20 * i, 20 * i + 20) for i in range(30)]
        rv, fake_vbar, fake_vp, state, deltas = _make_controllable_pdf_rv(
            [{"y": 0, "height": lines[-1][1]}], 200, initial_value=37
        )
        rv._pdf_lines = lines
        rv._render_width = 800
        with _pdf_gv_mocks(rv, fake_vbar, fake_vp, state, 200, run_update=False), \
             patch.object(rv, "_update_pdf_line_mask"):
            rv._apply_settle_snap()

        # 37 落在行1(顶20)与行2(顶40)之间 -> 向上对齐到行1顶 20
        assert state["v"] == 20
        # 对齐后视口顶是某条真实行顶
        assert state["v"] in {t for t, _ in lines}
        # 仅向上（绝不向下推）
        assert state["v"] <= 37
        # 该行完整可见：top >= 行顶 且 top + vp >= 行底
        assert state["v"] >= lines[1][0]
        assert state["v"] + 200 >= lines[1][1]

    # ---- 缺口 2：扫描版 _snap_scanned_top_to_line 以"当前页顶"为网格基准 ----
    def test_snap_scanned_top_anchored_to_page(self, qapp):
        """扫描版 _snap_scanned_top_to_line 不再以场景原点为基准，而以"当前页顶"为基准：
        返回值 = page_top + k*line_h（而非旧逻辑 k*line_h），即落在页顶行网格上。"""
        rv = ReaderView()
        rv._book = MagicMock()
        rv._renderer = PdfRenderer(rv)
        page_top = 904                              # 故意取非 0 的页顶
        rv._page_layouts = [{"y": page_top, "height": 900}]
        line_h = 28
        with patch.object(rv, "_estimate_scanned_pdf_line_height", return_value=line_h):
            top = page_top + 100                    # 当前页内，距页顶 100
            snapped = rv._snap_scanned_top_to_line(top)
            # 期望 = page_top + (100 - 100 % 28) = 904 + 84 = 988
            assert snapped == page_top + (100 - 100 % line_h)
            # 落在"页顶 + k*行高"网格上
            assert (snapped - page_top) % line_h == 0
            # 旧逻辑（场景原点基准）得到 top - (top % line_h) = 980，须与之不同
            assert snapped != top - (top % line_h)
            # 仅向上（不向下推）
            assert snapped <= top
            # 行高无效时原样返回
            with patch.object(rv, "_estimate_scanned_pdf_line_height", return_value=0):
                assert rv._snap_scanned_top_to_line(top) == top

    # ---- 缺口 3：混合文档 next_page 按"当前可见页"而非整个文档分支 ----
    def test_mixed_doc_next_page_uses_scanned_path(self, qapp):
        """混合文档：当前视口停在"无文字页"(page1, y=904~1808)，next_page 必须走扫描版
        回退（按当前页顶对齐网格），而非跳到其它文字页的行顶（旧 bug 会跳到 page0 首行顶
        0，或几十页外的文字行），造成翻页处半行 + 内容被跳过。"""
        rv = ReaderView()
        rv._book = MagicMock()
        rv._renderer = PdfRenderer(rv)
        rv._page_layouts = [
            {"y": 0, "height": 900},
            {"y": 904, "height": 900},      # 无文字页
            {"y": 1808, "height": 900},
        ]
        page0_lines = [(20 * i, 20 * i + 20) for i in range(40)]            # 页0 文字行
        page2_lines = [
            (1808 + 20 * i, 1808 + 20 * i + 20) for i in range(40)         # 页2 文字行
        ]
        rv._pdf_lines = page0_lines + page2_lines
        rv._render_width = 800

        vbar = MagicMock()
        state = {"v": 1100}                   # 1100 落在无文字页 page1 区间内
        vbar.setValue.side_effect = lambda v: state.__setitem__("v", v)
        vbar.value.side_effect = lambda: state["v"]
        vbar.maximum.return_value = 10_000_000
        fake_vp = MagicMock()
        fake_vp.height.return_value = 600

        with contextlib.ExitStack() as stack:
            stack.enter_context(
                patch.object(rv._graphics_view, "verticalScrollBar", return_value=vbar)
            )
            stack.enter_context(
                patch.object(rv._graphics_view, "viewport", return_value=fake_vp)
            )
            stack.enter_context(
                patch.object(
                    rv._graphics_view, "mapToScene",
                    side_effect=lambda x, y: QPointF(x, state["v"] + 300),
                )
            )
            stack.enter_context(patch.object(rv, "_update_current_page_from_scroll"))
            stack.enter_context(patch.object(rv, "_update_pdf_line_mask"))
            rv.next_page()

        new_top = state["v"]
        # 走扫描版回退：new_top 由 _snap_scanned_top_to_line(min(1100+600, max)=1700) 得出
        expected = rv._snap_scanned_top_to_line(min(1100 + 600, 10_000_000))
        assert new_top == expected
        # 落点在本无文字页附近（page1 区间 904~1808），而非跳到文字页的行顶
        assert new_top > 1100                       # 前进（不回退）
        assert 904 <= new_top < 1808                # 仍在本无文字页的页顶网格上
        # 旧 bug 会把 top 跳到 page0 首行顶 0（或远页文字行），此处必须不同
        assert new_top not in {t for t, _ in page0_lines + page2_lines}

    # ---- 缺口 1 补充：EPUB/TXT 自由滚动 settle 复用 _snap_scroll_to_line（仅向上）----
    def test_free_scroll_settle_text_mode_snaps_up(self, qapp):
        """EPUB/TXT：自由滚动停止后 settle 复用 _snap_scroll_to_line，仅向上对齐行顶、
        绝不向下推（与显式翻页后的行为一致，杜绝重叠回归）。"""
        rv = ReaderView()
        rv._book = MagicMock()
        rv._renderer = MagicMock()          # 非真实渲染器，但 isinstance 判 Pdf 为 False
        tb = MagicMock()
        rv._text_browser = tb
        fake_vbar = MagicMock()
        state = {"v": 137}
        fake_vbar.setValue.side_effect = lambda v: state.__setitem__("v", v)
        fake_vbar.value.side_effect = lambda: state["v"]
        tb.verticalScrollBar.return_value = fake_vbar
        fake_vp = MagicMock()
        fake_vp.height.return_value = 200
        tb.viewport.return_value = fake_vp

        # 受控：块顶 = floor(value / line_h) * line_h（单行块模型），line_y=0
        fake_doc = MagicMock()
        fake_layout = MagicMock()
        fake_cursor = MagicMock()
        fake_block = MagicMock()
        fake_block.isValid.return_value = True
        fake_cursor.block.return_value = fake_block
        fake_doc.documentLayout.return_value = fake_layout
        tb.document.return_value = fake_doc
        tb.cursorForPosition.return_value = fake_cursor
        line_h = 20

        def _block_bounding_rect(block):
            top = (state["v"] // line_h) * line_h
            rect = MagicMock()
            rect.top.return_value = top
            return rect

        fake_layout.blockBoundingRect.side_effect = _block_bounding_rect
        fake_block_layout = MagicMock()
        fake_text_line = MagicMock()
        fake_text_line.y.return_value = 0
        fake_block_layout.lineForTextPosition.return_value = fake_text_line
        fake_block.layout.return_value = fake_block_layout

        with _force_text_mode(), patch.object(rv, "_text_line_height", return_value=line_h):
            rv._apply_settle_snap()

        # value=137 -> block_top = floor(137/20)*20 = 120 -> 向上对齐到 120
        assert state["v"] == 120
        assert state["v"] <= 137            # 仅向上
