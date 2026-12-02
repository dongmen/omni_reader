"""OmniReader Lite - INC-24 混合文档（文字页 / 扫描页交替）键盘翻页不跳过扫描页。

背景
----
``_pdf_lines`` 是**跨页合并**的行表（元素 ``(line_top, line_bottom)``，场景坐标），
扫描页/无文字页在其中不产生任何条目。于是 ``next_page`` 取"当前页之后的下一条文字行"
作落点时会整段跳过中间的扫描页；``prev_page`` 取 ``k - n_visible`` 行的行顶时同理。
缺陷表现：混合 PDF 里键盘翻页永远到不了扫描页（只能用滚轮自由滚过去看到）。

本文件把"翻页必须能遍历到每一页（含扫描页）"变成可执行不变量：

* A. 文字页 -> 扫描页 -> 文字页：next_page 先落到扫描页页顶，第二下才继续；
* B. 反向 prev_page 同样不跳过扫描页；
* C. 连续 next_page / prev_page 覆盖所有页（含扫描页），单调不回退；
* D. 纯文字 / 纯扫描文档落点与修复前完全一致（回归护栏）。

全部用受控替身构造 ``_page_layouts`` / ``_pdf_lines``（手法同
``test_page_turn_consistency.py`` 的 ``TestHalfLineFreeScrollFixes``），不依赖真实 PDF
文件，也不使用文本模式的 ``_force_text_mode`` hack。
"""

import contextlib
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

# 必须在 import PyQt6 之前设置离屏平台
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPointF  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

import pytest  # noqa: E402

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.renderers.pdf_renderer import PdfRenderer  # noqa: E402
from src.ui.reader_view import ReaderView  # noqa: E402


# ============================================================
# 几何常量与受控替身
# ============================================================
PAGE_H = 400          # 每页高
SEP = 4               # 页间隔（CONTINUOUS_SEPARATOR_HEIGHT 量级）
LINE_H = 20           # 页内文字行高（一页 20 行正好铺满）
LINES_PER_PAGE = PAGE_H // LINE_H
VP = 200              # 视口高


@pytest.fixture(scope="session")
def qapp():
    """整个测试会话只创建一个 QApplication（Qt 要求进程内唯一）。"""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _layout(i: int) -> dict:
    """第 i 页的布局（y = i*(页高+间隔)，连续滚动模式）。"""
    return {"y": i * (PAGE_H + SEP), "height": PAGE_H}


def _page_lines(i: int, count: int = LINES_PER_PAGE) -> list:
    """第 i 页的文字行（跨页合并行表的片段）。"""
    top0 = _layout(i)["y"]
    return [(top0 + LINE_H * k, top0 + LINE_H * (k + 1)) for k in range(count)]


def _scene_bottom(layouts: list) -> int:
    """内容底部（场景 y）。"""
    return layouts[-1]["y"] + layouts[-1]["height"]


def _maximum(layouts: list, vp: int = VP) -> int:
    """模拟 QScrollBar.maximum() = 内容高 - 视口高。"""
    return max(0, _scene_bottom(layouts) - vp)


@contextlib.contextmanager
def _mixed_rv(layouts, lines, initial=0, vp=VP, maximum=None, line_h=LINE_H,
              lines_range="full"):
    """构造受控 PDF 阅读器：真实 PdfRenderer（保证走 PDF 分支）+ 受控滚动条/视口。

    - 滚动条有状态（``setValue`` 写入 ``state['v']``），并像 Qt 一样钳制到
      ``[0, maximum]``（真实 QScrollBar 也这么钳制，避免 mock 里出现越界值）；
    - ``_estimate_scanned_pdf_line_height`` 固定为 ``line_h``，使扫描版 snap 确定化；
    - ``_update_current_page_from_scroll`` / ``_update_pdf_line_mask`` 置空，隔离
      滚动值计算（本文件只断言翻页落点）；
    - ``lines_range`` 显式给出"行表已覆盖的页区间"``(first, last)``（生产环境由
      ``_ensure_pdf_lines_for_range`` 记录）；默认 ``"full"`` = 全书已提取。
    """
    rv = ReaderView()
    rv._book = MagicMock()
    rv._renderer = PdfRenderer(rv)
    rv._page_layouts = list(layouts)
    rv._pdf_lines = list(lines)
    rv._render_width = 800
    if lines_range == "full":
        rv._pdf_lines_page_range = (0, max(0, len(layouts) - 1))
    else:
        rv._pdf_lines_page_range = lines_range

    max_val = _maximum(layouts, vp) if maximum is None else maximum
    state = {"v": initial}

    vbar = MagicMock()
    vbar.maximum.return_value = max_val

    def _setValue(val):
        # 复刻 QScrollBar.setValue 的钳制语义
        state["v"] = max(0, min(int(val), max_val))

    vbar.setValue.side_effect = _setValue
    vbar.value.side_effect = lambda: state["v"]

    fake_vp = MagicMock()
    fake_vp.height.return_value = vp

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
                side_effect=lambda x, y: QPointF(x, state["v"] + vp / 2),
            )
        )
        stack.enter_context(patch.object(rv, "_update_current_page_from_scroll"))
        stack.enter_context(patch.object(rv, "_update_pdf_line_mask"))
        stack.enter_context(
            patch.object(rv, "_estimate_scanned_pdf_line_height", return_value=line_h)
        )
        yield rv, state, max_val


def _legacy_next_top(rv, top: int, vp: int, maximum: int) -> int:
    """复刻**修复前** next_page 文字版分支落点（无扫描页拦截），供回归护栏断言。"""
    last_full = rv._pdf_last_fully_visible_index(top, vp)
    if last_full + 1 < len(rv._pdf_lines):
        new_top = rv._pdf_lines[last_full + 1][0]
    else:
        new_top = maximum
    if new_top <= top:
        k = rv._pdf_first_visible_line_index(top + 1)
        new_top = rv._pdf_lines[k][0] if k < len(rv._pdf_lines) else maximum
    return max(0, min(int(new_top), maximum))


def _legacy_prev_top(rv, top: int, vp: int) -> int:
    """复刻**修复前** prev_page 文字版分支落点（无扫描页拦截），供回归护栏断言。"""
    k = rv._pdf_first_visible_line_index(top)
    if k <= 0:
        return 0
    last_full = rv._pdf_last_fully_visible_index(top, vp)
    n_visible = max(1, last_full - k + 1) if last_full >= k else 1
    j = max(0, k - n_visible)
    return int(rv._pdf_lines[j][0])


def _expected_scanned_next_top(rv, top: int, vp: int, maximum: int) -> int:
    """复刻 next_page 扫描版回退落点（修复前后一致，护栏用）。"""
    new_top = min(top + vp, maximum)
    if new_top <= top:
        new_top = maximum
    snapped = rv._snap_scanned_top_to_line(new_top)
    new_top = snapped if snapped > top else new_top
    return max(0, min(int(new_top), maximum))


def _expected_scanned_prev_top(rv, top: int, vp: int) -> int:
    """复刻 prev_page 扫描版回退落点（修复前后一致，护栏用）。"""
    return max(0, int(rv._snap_scanned_top_to_line(max(top - vp, 0))))


# ============================================================
# A. 前进方向：文字页 -> 扫描页 -> 文字页
# ============================================================
class TestNextPageDoesNotSkipScannedPage:
    """INC-24 前进方向：落点跨越扫描页时，先停在扫描页页顶。"""

    def _mixed(self, initial):
        """3 页：文字 / 扫描 / 文字。"""
        layouts = [_layout(0), _layout(1), _layout(2)]
        lines = _page_lines(0) + _page_lines(2)     # 页1 无文字行
        return layouts, lines, initial

    def test_next_page_lands_on_scanned_page_top(self, qapp):
        """第一下 next_page 必须落到扫描页（页1）页顶，而非跳到页2 首行。

        修复前：top=200 的落点是 _pdf_lines[20][0] = 808（页2 首行），页1 被整段跳过。
        """
        layouts, lines, initial = self._mixed(200)
        scanned_top = _layout(1)["y"]                # 404
        text2_first_line = _page_lines(2)[0][0]      # 808
        with _mixed_rv(layouts, lines, initial=initial) as (rv, state, _):
            # 前置条件：起点在文字页，且行表落点确实在扫描页之后
            assert rv._current_page_has_text_lines(initial) is True
            assert _legacy_next_top(rv, initial, VP, _maximum(layouts)) == text2_first_line
            rv.next_page()

        assert state["v"] == scanned_top
        # 不得落在任何文字行顶上（扫描页页顶不是行表条目）
        assert state["v"] not in {t for t, _ in lines}

    def test_next_page_second_step_stays_in_scanned_page(self, qapp):
        """第二下仍在扫描页内推进（走扫描版连续滚动），不越过该页。"""
        layouts, lines, initial = self._mixed(200)
        with _mixed_rv(layouts, lines, initial=initial) as (rv, state, _):
            rv.next_page()
            first = state["v"]
            rv.next_page()
            second = state["v"]

        assert first == _layout(1)["y"]                 # 404
        assert first < second                           # 继续前进
        assert second < _layout(2)["y"]                 # 仍在同一扫描页内

    def test_next_page_eventually_reaches_next_text_page(self, qapp):
        """连续翻页能真正到达页2（扫描页被"经过"而不是被"跳过"）。"""
        layouts, lines, initial = self._mixed(200)
        seen = []
        with _mixed_rv(layouts, lines, initial=initial) as (rv, state, _):
            for _ in range(10):
                rv.next_page()
                seen.append(state["v"])
                if rv._pdf_anchor_page_index(state["v"]) == 2:
                    break

        # 到过扫描页页顶，且最终进入页2
        assert _layout(1)["y"] in seen
        assert rv._pdf_anchor_page_index(seen[-1]) == 2

    def test_next_page_from_scanned_page_uses_scanned_path(self, qapp):
        """已停在扫描页上时的既有行为不变：按整屏连续滚动（不回归 INC-23 修复）。"""
        layouts, lines, _ = self._mixed(404)
        with _mixed_rv(layouts, lines, initial=404) as (rv, state, max_val):
            assert rv._current_page_has_text_lines(404) is False
            expected = _expected_scanned_next_top(rv, 404, VP, max_val)
            rv.next_page()

        assert state["v"] == expected


# ============================================================
# B. 后退方向：文字页 -> 扫描页 -> 文字页
# ============================================================
class TestPrevPageDoesNotSkipScannedPage:
    """INC-24 后退方向：落点跨越扫描页时，先停在最靠近当前位置的扫描页页顶。"""

    def _mixed(self, initial):
        layouts = [_layout(0), _layout(1), _layout(2)]
        lines = _page_lines(0) + _page_lines(2)     # 页1 无文字行
        return layouts, lines, initial

    def test_prev_page_lands_on_scanned_page_top(self, qapp):
        """从页2（988）后退：修复前落到 _pdf_lines[19][0] = 380（页0 末行），
        页1 被整段跳过；修复后应落到页1 页顶 404。"""
        layouts, lines, initial = self._mixed(988)
        scanned_top = _layout(1)["y"]                # 404
        with _mixed_rv(layouts, lines, initial=initial) as (rv, state, _):
            assert rv._current_page_has_text_lines(initial) is True
            assert _legacy_prev_top(rv, initial, VP) == 380
            rv.prev_page()

        assert state["v"] == scanned_top

    def test_prev_page_second_step_continues_into_previous_page(self, qapp):
        """落到扫描页顶后，再后退一次进入页0（不跳、不原地不动）。"""
        layouts, lines, initial = self._mixed(988)
        with _mixed_rv(layouts, lines, initial=initial) as (rv, state, _):
            rv.prev_page()
            first = state["v"]
            rv.prev_page()
            second = state["v"]

        assert first == _layout(1)["y"]
        assert second < first
        assert _layout(0)["y"] <= second < _layout(1)["y"]

    def test_prev_page_at_document_head_returns_zero(self, qapp):
        """已在文档开头附近、上方无已加载扫描页时，既有 setValue(0) 分支保持。"""
        layouts, lines, initial = self._mixed(0)
        with _mixed_rv(layouts, lines, initial=0) as (rv, state, _):
            rv.prev_page()
        assert state["v"] == 0


# ============================================================
# C. 全量遍历：不重复不遗漏（含扫描页）
# ============================================================
class TestTraversalCoversEveryPage:
    """连续键盘翻页必须能"经过"每一页，且单调不回退。"""

    @staticmethod
    def _five_pages():
        """5 页：文字 / 扫描 / 文字 / 扫描 / 文字。"""
        layouts = [_layout(i) for i in range(5)]
        lines = _page_lines(0) + _page_lines(2) + _page_lines(4)
        return layouts, lines

    def test_next_page_visits_all_pages_in_order(self, qapp):
        layouts, lines = self._five_pages()
        with _mixed_rv(layouts, lines, initial=0) as (rv, state, max_val):
            anchors = [rv._pdf_anchor_page_index(state["v"])]
            for _ in range(60):
                before = state["v"]
                rv.next_page()
                after = state["v"]
                assert after >= before, "next_page 不得回退"
                if after == before:
                    break
                anchors.append(rv._pdf_anchor_page_index(after))
                if after >= max_val:
                    break

        # 覆盖所有页（含两个扫描页），且顺序单调不减（不来回抖动）
        assert set(anchors) == {0, 1, 2, 3, 4}
        assert anchors == sorted(anchors)
        # 起点/终点合理
        assert anchors[0] == 0
        assert anchors[-1] == 4

    def test_prev_page_visits_all_pages_in_reverse_order(self, qapp):
        layouts, lines = self._five_pages()
        start = _maximum(layouts)
        with _mixed_rv(layouts, lines, initial=start) as (rv, state, _):
            anchors = [rv._pdf_anchor_page_index(state["v"])]
            for _ in range(60):
                before = state["v"]
                rv.prev_page()
                after = state["v"]
                assert after <= before, "prev_page 不得前进"
                if after == before:
                    break
                anchors.append(rv._pdf_anchor_page_index(after))
                if after == 0:
                    break

        assert set(anchors) == {0, 1, 2, 3, 4}
        assert anchors == sorted(anchors, reverse=True)
        assert anchors[-1] == 0

    def test_next_page_never_goes_backwards_for_any_top(self, qapp):
        """不变量：任意起点（含扫描页内）按 next_page 都严格前进，或已到底。"""
        layouts, lines = self._five_pages()
        with _mixed_rv(layouts, lines, initial=0) as (rv, state, max_val):
            for top in range(0, max_val + 1, 20):
                state["v"] = top
                rv.next_page()
                after = state["v"]
                if top >= max_val:
                    assert after == max_val
                else:
                    assert after > top, f"top={top} 未前进（after={after}）"

    def test_prev_page_never_goes_forward_for_any_top(self, qapp):
        """不变量：任意起点按 prev_page 都严格后退，或已到顶。"""
        layouts, lines = self._five_pages()
        with _mixed_rv(layouts, lines, initial=0) as (rv, state, max_val):
            for top in range(0, max_val + 1, 20):
                state["v"] = top
                rv.prev_page()
                after = state["v"]
                if top <= 0:
                    assert after == 0
                else:
                    assert after < top, f"top={top} 未后退（after={after}）"


# ============================================================
# D. 回归护栏：纯文字 / 纯扫描文档行为与修复前完全一致
# ============================================================
class TestPureDocumentRegressionGuard:
    """纯文字 / 纯扫描文档：拦截逻辑必须为 no-op，落点与修复前逐点相同。"""

    @staticmethod
    def _pure_text():
        layouts = [_layout(i) for i in range(4)]
        lines = _page_lines(0) + _page_lines(1) + _page_lines(2) + _page_lines(3)
        return layouts, lines

    @staticmethod
    def _pure_scanned():
        layouts = [_layout(i) for i in range(4)]
        return layouts, []

    def test_pure_text_next_page_matches_legacy(self, qapp):
        layouts, lines = self._pure_text()
        with _mixed_rv(layouts, lines, initial=0) as (rv, state, max_val):
            for top in (0, 40, 200, 404, 500, 808, 1000, 1200):
                state["v"] = top
                legacy = _legacy_next_top(rv, top, VP, max_val)
                # 拦截函数必须为 no-op
                assert rv._pdf_first_textless_page_top(top, legacy) is None
                rv.next_page()
                assert state["v"] == legacy, f"top={top}"

    def test_pure_text_prev_page_matches_legacy(self, qapp):
        layouts, lines = self._pure_text()
        with _mixed_rv(layouts, lines, initial=0) as (rv, state, _):
            for top in (0, 40, 200, 404, 500, 808, 1000, 1200):
                state["v"] = top
                legacy = _legacy_prev_top(rv, top, VP)
                assert rv._pdf_last_textless_page_top(legacy, top) is None
                rv.prev_page()
                assert state["v"] == legacy, f"top={top}"

    def test_pure_scanned_next_page_matches_legacy(self, qapp):
        layouts, lines = self._pure_scanned()
        with _mixed_rv(layouts, lines, initial=0) as (rv, state, max_val):
            for top in (0, 200, 404, 900, 1200):
                state["v"] = top
                assert rv._current_page_has_text_lines(top) is False
                expected = _expected_scanned_next_top(rv, top, VP, max_val)
                rv.next_page()
                assert state["v"] == expected, f"top={top}"

    def test_pure_scanned_prev_page_matches_legacy(self, qapp):
        layouts, lines = self._pure_scanned()
        with _mixed_rv(layouts, lines, initial=0) as (rv, state, _):
            for top in (0, 200, 404, 900, 1200):
                state["v"] = top
                expected = _expected_scanned_prev_top(rv, top, VP)
                rv.prev_page()
                assert state["v"] == expected, f"top={top}"

    def test_single_page_and_empty_lines_are_safe(self, qapp):
        """单页 + 空行表边界：不抛异常，走扫描版回退，不越界。"""
        layouts = [_layout(0)]
        with _mixed_rv(layouts, [], initial=0) as (rv, state, max_val):
            rv.next_page()
            after_next = state["v"]
            rv.prev_page()
            after_prev = state["v"]
        assert 0 <= after_next <= max_val
        assert after_prev <= after_next
        assert after_prev >= 0


# ============================================================
# E. 辅助判定函数（纯逻辑）
# ============================================================
class TestTextlessPageHelpers:
    """直接验证 INC-24 新增/重构的判定函数。"""

    @staticmethod
    def _rv():
        layouts = [_layout(0), _layout(1), _layout(2), _layout(3)]
        lines = _page_lines(0) + _page_lines(2)      # 页1、页3 无文字行
        rv = ReaderView()
        rv._book = MagicMock()
        rv._renderer = PdfRenderer(rv)
        rv._page_layouts = layouts
        rv._pdf_lines = lines
        rv._render_width = 800
        return rv

    def test_page_has_text_lines(self, qapp):
        rv = self._rv()
        assert rv._pdf_page_has_text_lines(0) is True
        assert rv._pdf_page_has_text_lines(1) is False
        assert rv._pdf_page_has_text_lines(2) is True
        assert rv._pdf_page_has_text_lines(3) is False
        # 越界 / 空行表：安全返回 False
        assert rv._pdf_page_has_text_lines(99) is False
        rv._pdf_lines = []
        assert rv._pdf_page_has_text_lines(0) is False

    def test_current_page_has_text_lines_delegates_to_page_rule(self, qapp):
        """重构后 _current_page_has_text_lines 与按页判定结果一致（行为不变）。"""
        rv = self._rv()
        for top in (0, 200, 399):
            assert rv._current_page_has_text_lines(top) is True
        for top in (404, 600, 803):
            assert rv._current_page_has_text_lines(top) is False
        for top in (808, 1000, 1207):
            assert rv._current_page_has_text_lines(top) is True
        assert rv._current_page_has_text_lines(1212) is False

    def test_first_textless_page_top(self, qapp):
        rv = self._rv()
        # (页0内 200, 页2首行 808] 之间最先遇到的扫描页是页1（404）
        assert rv._pdf_first_textless_page_top(200, 808) == _layout(1)["y"]
        # 区间内无扫描页 -> None（页2 内前进）
        assert rv._pdf_first_textless_page_top(808, 1188) is None
        # 反向/退化区间 -> None
        assert rv._pdf_first_textless_page_top(808, 808) is None
        assert rv._pdf_first_textless_page_top(808, 400) is None
        # 跨越两个扫描页时取"最先"的那个
        assert rv._pdf_first_textless_page_top(0, 1212 + 10) == _layout(1)["y"]

    def test_last_textless_page_top(self, qapp):
        rv = self._rv()
        # [页0 行顶 380, 页2内 988) 之间最靠近 988 的扫描页是页1（404）
        assert rv._pdf_last_textless_page_top(380, 988) == _layout(1)["y"]
        # 页2 -> 页3 之间：页3 页顶 1212
        assert rv._pdf_last_textless_page_top(_page_lines(2)[0][0], 1300) == _layout(3)["y"]
        # 同页内无扫描页 -> None
        assert rv._pdf_last_textless_page_top(808, 1000) is None
        # 退化区间 -> None
        assert rv._pdf_last_textless_page_top(500, 500) is None
        assert rv._pdf_last_textless_page_top(500, 300) is None

    def test_helpers_return_none_for_pure_text_doc(self, qapp):
        """纯文字文档：两个拦截函数恒为 None（保证 D 类护栏）。"""
        layouts = [_layout(i) for i in range(3)]
        lines = _page_lines(0) + _page_lines(1) + _page_lines(2)
        rv = ReaderView()
        rv._book = MagicMock()
        rv._renderer = PdfRenderer(rv)
        rv._page_layouts = layouts
        rv._pdf_lines = lines
        rv._render_width = 800
        assert rv._pdf_first_textless_page_top(0, _scene_bottom(layouts)) is None
        assert rv._pdf_last_textless_page_top(0, _scene_bottom(layouts)) is None


# ============================================================
# F. prev_page 的 k<=0 分支（文档开头连续扫描页）
#    —— QA 变异 B2 存活处：该分支此前零覆盖
# ============================================================
class TestPrevPageHeadBranchWithLeadingScannedPages:
    """当前页是首个文字页、上方有连续扫描页时，PageUp 必须先退到最近的扫描页页顶。

    修复前（legacy）：k<=0 分支直接 setValue(0)，一次 PageUp 整段跳过开头扫描页。
    """

    def _doc(self, n_leading_scanned: int):
        """n 个扫描页开头 + 2 个文字页；行表只含文字页。"""
        total = n_leading_scanned + 2
        layouts = [_layout(i) for i in range(total)]
        lines = _page_lines(n_leading_scanned) + _page_lines(n_leading_scanned + 1)
        return layouts, lines

    @pytest.mark.parametrize("n_leading", [1, 2, 3])
    def test_prev_page_from_first_text_page_lands_on_nearest_scanned_top(
        self, qapp, n_leading
    ):
        """从首个文字页页顶按一次 PageUp：落到最近的（上方）扫描页页顶。"""
        layouts, lines = self._doc(n_leading)
        first_text_top = _layout(n_leading)["y"]          # 首个文字页页顶 = 首行顶
        expected = _layout(n_leading - 1)["y"]            # 最近的上一个扫描页页顶
        with _mixed_rv(layouts, lines, initial=first_text_top) as (rv, state, _):
            # 前置：起点确实命中 k<=0 分支（行表首行即视口顶），legacy 落点是 0
            assert rv._pdf_first_visible_line_index(first_text_top) == 0
            assert _legacy_prev_top(rv, first_text_top, VP) == 0
            rv.prev_page()

        assert state["v"] == expected, (
            f"开头 {n_leading} 个扫描页：期望落 {expected}（最近扫描页页顶）"
        )

    def test_prev_page_head_branch_only_within_known_window(self, qapp):
        """行表窗口未覆盖开头扫描页时不得拦截（保守退化回 setValue(0)）。

        页0/页1 是扫描页但行表窗口只覆盖页2/页3（lines_range=(2,3)）——窗口外的页
        无从判断有无文字，一律不拦截，避免把未提取的文字页误判成扫描页。
        """
        layouts, lines = self._doc(2)                     # 页0/页1 扫描，页2/页3 文字
        with _mixed_rv(layouts, lines, initial=808,
                       lines_range=(2, 3)) as (rv, state, _):
            assert rv._pdf_first_visible_line_index(808) == 0
            rv.prev_page()

        assert state["v"] == 0

    def test_head_branch_interception_killed_when_short_circuited(self, qapp):
        """非空洞性锚点：拦截逻辑存在性检查（返回值语义自检）。

        说明：真正的变异验证由 QA/主理人在 review 时把 head_top 短路为 None 后
        确认上面两个用例 FAIL；此用例锁定拦截函数在"窗口内 + 有扫描页"时非 None。
        """
        layouts, lines = self._doc(2)
        with _mixed_rv(layouts, lines, initial=808) as (rv, _, _):
            assert rv._pdf_last_textless_page_top(0, 808) == _layout(1)["y"]


# ============================================================
# G. 连续扫描页：逐页经过，取"最近"而非"最先"
#    —— QA 变异 D 存活处：该语义缺失会复现 INC-24 同类跳页
# ============================================================
class TestConsecutiveScannedPagesVisitedOneByOne:
    """文字(0)/扫描(1)/扫描(2)/扫描(3)/文字(4)：后退必须 3→2→1 逐页经过。"""

    @staticmethod
    def _doc():
        layouts = [_layout(i) for i in range(5)]
        lines = _page_lines(0) + _page_lines(4)
        return layouts, lines

    def test_last_textless_picks_nearest_not_first(self, qapp):
        """单元锁定"最近"语义：[380, 1696) 内有页1/2/3 三个扫描页，取页3（1212）。

        变异 D（改成"最先"）会返回 404，此断言即 FAIL。
        """
        layouts, lines = self._doc()
        with _mixed_rv(layouts, lines, initial=0) as (rv, _, _):
            assert rv._pdf_last_textless_page_top(380, 1696) == _layout(3)["y"]
            # 前进方向对称："最先"语义对 _pdf_first_textless_page_top 是正确的
            assert rv._pdf_first_textless_page_top(200, 1616) == _layout(1)["y"]

    def test_prev_page_traverses_consecutive_scanned_pages_one_by_one(self, qapp):
        """从页4 首行连续 PageUp：锚定页覆盖 {4,3,2,1,0} 且单调不增、不跳号。"""
        layouts, lines = self._doc()
        start = _page_lines(4)[0][0]                      # 1616，页4 首行
        with _mixed_rv(layouts, lines, initial=start) as (rv, state, _):
            first_expected = _layout(3)["y"]              # 1212，最近的扫描页页顶
            # 修复前 legacy 落点是页0 末行 200（整段跳过页1/2/3）
            assert _legacy_prev_top(rv, start, VP) == 200

            anchors = [rv._pdf_anchor_page_index(state["v"])]
            rv.prev_page()
            assert state["v"] == first_expected           # 第一下必须停在页3 页顶
            anchors.append(rv._pdf_anchor_page_index(state["v"]))
            for _ in range(30):
                before = state["v"]
                rv.prev_page()
                after = state["v"]
                assert after <= before, "prev_page 不得前进"
                if after == before:
                    break
                anchors.append(rv._pdf_anchor_page_index(after))
                if after == 0:
                    break

        assert set(anchors) == {0, 1, 2, 3, 4}, f"锚定页必须逐页覆盖：{anchors}"
        assert anchors == sorted(anchors, reverse=True), f"必须单调不增：{anchors}"
        assert anchors[-1] == 0

    def test_next_page_traverses_consecutive_scanned_pages_one_by_one(self, qapp):
        """前进方向对称：从页0 连续 Next，先停页1 页顶，最终逐页到达页4。"""
        layouts, lines = self._doc()
        with _mixed_rv(layouts, lines, initial=0) as (rv, state, max_val):
            rv.next_page()                                # 页0 内推进 → 200
            assert state["v"] == 200
            rv.next_page()                                # 拦截 → 页1 页顶 404
            assert state["v"] == _layout(1)["y"]

            anchors = [rv._pdf_anchor_page_index(state["v"])]
            for _ in range(30):
                before = state["v"]
                rv.next_page()
                after = state["v"]
                assert after >= before, "next_page 不得回退"
                if after == before:
                    break
                anchors.append(rv._pdf_anchor_page_index(after))
                if after >= max_val:
                    break

        assert set(anchors) == {1, 2, 3, 4}, f"扫描区必须逐页覆盖：{anchors}"
        assert anchors == sorted(anchors), f"必须单调不减：{anchors}"
        assert anchors[-1] == 4


# ============================================================
# H. 行表窗口区间（_pdf_lines_page_range）语义
#    —— ④-5 根因修复 + 前进方向对称上界守卫的锁定
# ============================================================
class TestKnownLinesWindowRange:
    """行表已覆盖页区间的记录与使用：下界含开头扫描页，上界防误判未提取文字页。"""

    def test_known_first_page_uses_recorded_range_not_first_line_page(self, qapp):
        """④-5 根因：下界必须是"被提取过的页"，而非"首行所在页"。

        行表只有页2 的条目，但窗口覆盖 [0,3]：开头两个扫描页（页0/页1）虽无行条目，
        却在窗口内、确无文字，必须计入扫描下界。
        """
        layouts = [_layout(i) for i in range(4)]
        lines = _page_lines(2) + _page_lines(3)
        with _mixed_rv(layouts, lines, initial=0) as (rv, _, _):
            assert rv._pdf_known_lines_first_page() == 0
        # 窗口未知（None）时退化为"首行所在页"（历史行为）
        rv = ReaderView()
        rv._book = MagicMock()
        rv._renderer = PdfRenderer(rv)
        rv._page_layouts = layouts
        rv._pdf_lines = lines
        rv._render_width = 800
        rv._pdf_lines_page_range = None
        assert rv._pdf_known_lines_first_page() == 2

    def test_known_last_page_bounds_forward_interception(self, qapp):
        """前进方向对称上界：窗口只到页3 时，页4+ 不得被判为扫描页。

        QA 场景：纯文字 10 页、行表仅覆盖页0-3。从页3 内前进，legacy 落点在远处的
        文字页（页9 附近）；若无上界守卫，页4-9（无行条目）会被误判成扫描页而把
        落点提前截断。断言：拦截函数返回 None，落点与 legacy 逐点一致。
        """
        layouts = [_layout(i) for i in range(10)]
        lines = _page_lines(0) + _page_lines(1) + _page_lines(2) + _page_lines(3)
        with _mixed_rv(layouts, lines, initial=1590,
                       lines_range=(0, 3)) as (rv, state, max_val):
            legacy = _legacy_next_top(rv, 1590, VP, max_val)
            # 前置：legacy 落点必须真的越过窗口上界（页3 顶 1212 < legacy），
            # 否则拦截根本不会触发、本测试无意义。1590 在页3 末行附近，行表已尽，
            # legacy 落到 vbar.maximum() = 3836（页9）。
            assert legacy >= _layout(4)["y"]
            assert rv._pdf_first_textless_page_top(1590, legacy) is None
            rv.next_page()

        assert state["v"] == legacy

    def test_forward_interception_still_works_within_window(self, qapp):
        """上界守卫不得误伤：窗口内的真扫描页仍会被拦截（与 G 前进用例互补）。"""
        layouts, lines = TestConsecutiveScannedPagesVisitedOneByOne._doc()
        with _mixed_rv(layouts, lines, initial=200) as (rv, state, _):
            legacy = _legacy_next_top(rv, 200, VP, _maximum(layouts))
            assert legacy == _page_lines(4)[0][0]         # 修复前直接跳到页4 首行
            assert rv._pdf_first_textless_page_top(200, legacy) == _layout(1)["y"]
            rv.next_page()

        assert state["v"] == _layout(1)["y"]
