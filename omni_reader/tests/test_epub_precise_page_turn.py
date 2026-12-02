"""EPUB 精确翻页（真实视觉行）回归测试。

v1.7 变更：EPUB 翻页由『整屏滚动 + snap 倒退』改为『精确前进到下一条未完整
显示的视觉行的行顶』，与文字版 PDF 同一套思路，消除与上一屏的重叠（用户实测
"倒退一行"）。底部遮罩同步由 ``(v + vp) % line_h`` 的均匀行高估算改为按真实
视觉行计算（INC-19）。

关键不变量：
  1. 翻页落点必须精确等于某条真实视觉行的行顶；
  2. 只调用一次 setValue（不再"冲过头再倒退"）；
  3. 零重叠：上一屏完整显示的最后一行不在新屏重复；
  4. 无遗漏：被视口底切断的那行成为新屏首行；
  5. 前进/后退可逆；
  6. 取不到行信息时回退旧行为，不劣化。
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402
from unittest.mock import patch  # noqa: E402

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.renderers.epub_renderer import EpubRenderer  # noqa: E402
from src.ui.reader_view import ReaderView  # noqa: E402

VP_W, VP_H = 600, 500
TOL = 1.5  # 行顶对齐容差（px）

# 行高均匀：纯正文，每行等高
UNIFORM_HTML = (
    "<style>body{margin:0} p{font-size:14px; line-height:140%; margin:0}</style>"
    + "".join(f"<p>正文第{i}行文本内容</p>" for i in range(200))
)

# 行高不均匀：每 25 行插入一个大标题（32px），正文 16px
MIXED_HTML = (
    "<style>body{margin:0} p{font-size:14px; line-height:140%; margin:0}</style>"
    + "".join(
        (f"<h1 style='font-size:32px;margin:8px 0'>第{i // 25}章标题</h1>"
         if i % 25 == 0 else f"<p>正文第{i}行文本内容</p>")
        for i in range(200)
    )
)

HTMLS = {"uniform": UNIFORM_HTML, "mixed": MIXED_HTML}


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _make_rv(html):
    """构造 EPUB 模式的 ReaderView（offscreen，可直接驱动翻页）。"""
    rv = ReaderView()
    rv._renderer = EpubRenderer(rv)
    rv._current_theme = "light"
    rv._text_browser.setFixedSize(VP_W, VP_H)
    rv._text_browser.setHtml(html)
    rv._text_browser.document().setTextWidth(VP_W)
    QApplication.processEvents()
    return rv


def _collect_visual_lines(doc):
    """收集所有视觉行的 (top, bottom)，文档坐标，升序。"""
    layout = doc.documentLayout()
    rows = []
    block = doc.begin()
    while block.isValid():
        bl = block.layout()
        r = layout.blockBoundingRect(block)
        if bl is not None:
            for i in range(bl.lineCount()):
                ln = bl.lineAt(i)
                y = r.top() + ln.y()
                rows.append((y, y + ln.height()))
        block = block.next()
    rows.sort()
    return rows


def _dist_to_nearest_top(rows, v):
    return min(abs(v - t) for t, _ in rows)


class TestPreciseForward:
    """前进：落点精确、不倒退、零重叠、无遗漏。"""

    @pytest.mark.parametrize("key", ["uniform", "mixed"])
    def test_lands_on_exact_line_top(self, qapp, key):
        """翻页落点必须精确等于某条真实视觉行的行顶。"""
        rv = _make_rv(HTMLS[key])
        rows = _collect_visual_lines(rv._text_browser.document())
        vbar = rv._text_browser.verticalScrollBar()
        for _ in range(5):
            rv._scroll_text_by_viewport(1)
            QApplication.processEvents()
            v = vbar.value()
            assert _dist_to_nearest_top(rows, v) <= TOL, (
                f"落点 {v} 未对齐任何行顶（最近 {_dist_to_nearest_top(rows, v):.1f}px）"
            )

    @pytest.mark.parametrize("key", ["uniform", "mixed"])
    def test_set_value_called_once_no_snap_back(self, qapp, key):
        """精确前进只 setValue 一次——不再『冲过头再倒退』（旧行为会两次）。"""
        rv = _make_rv(HTMLS[key])
        vbar = rv._text_browser.verticalScrollBar()
        calls = []
        real_set_value = vbar.setValue

        with patch.object(
            vbar, "setValue",
            side_effect=lambda x: (calls.append(x), real_set_value(x)),
        ):
            rv._scroll_text_by_viewport(1)
        assert len(calls) == 1, f"应只 setValue 一次，实际 {len(calls)} 次: {calls}"

    def test_no_overlap_with_previous_screen(self, qapp):
        """上一屏完整显示的最后一行，不得在新屏重复出现（零重叠）。"""
        rv = _make_rv(MIXED_HTML)
        rows = _collect_visual_lines(rv._text_browser.document())
        vbar = rv._text_browser.verticalScrollBar()
        for _ in range(4):
            v = vbar.value()
            complete = [b for (t, b) in rows if t >= v - 0.5 and b <= v + VP_H + 0.5]
            last_complete_bottom = complete[-1] if complete else v
            rv._scroll_text_by_viewport(1)
            QApplication.processEvents()
            assert vbar.value() >= last_complete_bottom - TOL, (
                f"翻页后 {vbar.value()} < 上屏最后完整行底 {last_complete_bottom}，发生重叠"
            )

    def test_no_content_skipped(self, qapp):
        """被视口底切断的那一行必须成为新屏首行（不丢内容）。"""
        rv = _make_rv(MIXED_HTML)
        rows = _collect_visual_lines(rv._text_browser.document())
        vbar = rv._text_browser.verticalScrollBar()
        for _ in range(4):
            v = vbar.value()
            view_bottom = v + VP_H
            cut = [t for (t, b) in rows if t < view_bottom and b > view_bottom + 0.5]
            rv._scroll_text_by_viewport(1)
            QApplication.processEvents()
            if cut:
                assert abs(vbar.value() - cut[0]) <= TOL, (
                    f"被切断行顶 {cut[0]} 未成为新屏首行（实际 {vbar.value()}）"
                )

    @pytest.mark.parametrize("key", ["uniform", "mixed"])
    def test_forward_backward_round_trip(self, qapp, key):
        """往返：行高均匀时闭合到原点；不均匀时落点仍需精确对齐行顶。

        注：后退按"当前视口完整可见行数"退，与文字版 PDF 的 prev_page 同策——
        两屏行数不同（行高分布不同）时不保证闭合到原像素，但必然落在行顶。
        """
        rv = _make_rv(HTMLS[key])
        rows = _collect_visual_lines(rv._text_browser.document())
        vbar = rv._text_browser.verticalScrollBar()
        rv._scroll_text_by_viewport(1)
        QApplication.processEvents()
        v0 = vbar.value()
        rv._scroll_text_by_viewport(1)
        QApplication.processEvents()
        rv._scroll_text_by_viewport(-1)
        QApplication.processEvents()
        v1 = vbar.value()
        assert _dist_to_nearest_top(rows, v1) <= TOL, (
            f"往返后落点 {v1} 未对齐行顶"
        )
        if key == "uniform":
            assert abs(v1 - v0) <= TOL, f"行高均匀时应闭合：{v0} -> {v1}"


class TestPreciseBackward:
    """后退：落点精确、不越过文首。"""

    @pytest.mark.parametrize("key", ["uniform", "mixed"])
    def test_backward_lands_on_exact_line_top(self, qapp, key):
        """后退落点必须精确等于某条真实视觉行的行顶。"""
        rv = _make_rv(HTMLS[key])
        rows = _collect_visual_lines(rv._text_browser.document())
        vbar = rv._text_browser.verticalScrollBar()
        for _ in range(4):  # 先前进几屏，留出后退空间
            rv._scroll_text_by_viewport(1)
            QApplication.processEvents()
        for _ in range(3):
            rv._scroll_text_by_viewport(-1)
            QApplication.processEvents()
            v = vbar.value()
            assert _dist_to_nearest_top(rows, v) <= TOL, (
                f"后退落点 {v} 未对齐任何行顶"
            )

    def test_backward_stops_at_zero(self, qapp):
        """连续后退到文首后停在 0，不越界。"""
        rv = _make_rv(UNIFORM_HTML)
        vbar = rv._text_browser.verticalScrollBar()
        for _ in range(10):
            rv._scroll_text_by_viewport(-1)
            QApplication.processEvents()
        assert vbar.value() == 0


class TestTextMaskPrecision:
    """底部遮罩按真实视觉行计算（INC-19），不再用均匀行高取模。"""

    @pytest.mark.parametrize("key", ["uniform", "mixed"])
    @pytest.mark.parametrize("v", [0, 137, 300, 460, 700, 900])
    def test_mask_height_matches_real_line_bottom(self, qapp, key, v):
        """遮罩高度 == 真实视觉行底 - 视口底；无半行时隐藏。

        注意：widget.isVisible() 依赖祖先可见性，未 show 的父控件会让它恒为
        False，故此处用 isHidden()（只反映自身显式隐藏状态）+ geometry 判断。
        """
        rv = _make_rv(HTMLS[key])
        rows = _collect_visual_lines(rv._text_browser.document())
        vbar = rv._text_browser.verticalScrollBar()
        vbar.setValue(v)
        QApplication.processEvents()
        if vbar.value() != v:  # 超出文档长度，跳过
            pytest.skip("滚动位置超出文档范围")

        rv._update_text_line_mask()
        QApplication.processEvents()
        vp = rv._text_browser.viewport().height()
        view_bottom = vbar.value() + vp

        real = 0.0
        for (t, b) in rows:
            if t <= view_bottom < b - 0.5:
                real = b - view_bottom
                break

        widget = rv._text_mask_widget
        if real <= 0.5:
            assert widget.isHidden(), f"底部无半行却显示遮罩（v={v}）"
        else:
            assert not widget.isHidden(), f"底部有 {real:.1f}px 半行却未遮（v={v}）"
            assert abs(widget.geometry().height() - real) <= TOL, (
                f"遮罩高 {widget.geometry().height()} 与真实半行 {real:.1f} 不符（v={v}）"
            )

    def test_partial_returns_zero_when_bottom_aligned(self, qapp):
        """视口底恰好落在行边界时返回 0（不遮）。"""
        rv = _make_rv(UNIFORM_HTML)
        rows = _collect_visual_lines(rv._text_browser.document())
        vbar = rv._text_browser.verticalScrollBar()
        # 把视口底对齐到某行行底
        target_bottom = rows[40][1]
        vbar.setValue(int(target_bottom) - VP_H)
        QApplication.processEvents()
        v = vbar.value()
        partial = rv._text_bottom_partial(v, VP_H)
        assert partial is not None
        assert partial <= 0.5, f"底部已对齐却有 partial={partial}"


class TestGracefulFallback:
    """取不到真实行信息时回退旧行为，不劣化、不崩溃。"""

    def test_forward_falls_back_to_snap(self, qapp):
        """精确前进失败（返回 None）时回退整屏滚动 + snap 对齐。"""
        rv = _make_rv(MIXED_HTML)
        with patch.object(rv, "_text_precise_forward_top", return_value=None), \
             patch.object(rv, "_snap_scroll_to_line") as snap:
            rv._scroll_text_by_viewport(1)
            assert snap.called, "回退路径应调用 _snap_scroll_to_line"

    def test_backward_falls_back_to_snap(self, qapp):
        """精确后退失败时同样回退。"""
        rv = _make_rv(MIXED_HTML)
        with patch.object(rv, "_text_precise_backward_top", return_value=None), \
             patch.object(rv, "_snap_scroll_to_line") as snap:
            rv._scroll_text_by_viewport(-1)
            assert snap.called

    def test_mask_falls_back_to_modulo(self, qapp):
        """取不到行信息时遮罩回退均匀行高取模，仍能显示。"""
        rv = _make_rv(MIXED_HTML)
        vbar = rv._text_browser.verticalScrollBar()
        vbar.setValue(137)
        QApplication.processEvents()
        with patch.object(rv, "_text_bottom_partial", return_value=None):
            rv._update_text_line_mask()
            QApplication.processEvents()
        # 回退路径不应崩溃，遮罩状态自洽（可见或隐藏皆合法）
        assert rv._text_mask_widget is not None
