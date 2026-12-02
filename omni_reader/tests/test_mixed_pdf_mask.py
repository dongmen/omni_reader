"""OmniReader Lite - INC-18：混合 PDF 底部遮罩按页判定，不吞下页内容、不裸露半行。

背景
----
`_update_pdf_line_mask` 原用**全局** `not self._pdf_lines` 分流（翻页/落位均按页），
混合文档（文字页与扫描页交替）两种失效：

* 模式①：视口完全落在扫描页内 → 行表 last_full=-1 → 遮罩隐藏，**底部半行裸露**；
* 模式②：视口跨页（文字页顶 + 扫描页底）→ 文字段遮罩越过页边界，
  **盖掉扫描页开头整块内容**（实证：遮罩 [285,400] 吞掉页1 顶 304 起的 96px）。

修复后契约：
* 分流按 `_current_page_has_text_lines(top)`（与翻页/落位一致）；
* 遮罩段**永不跨越页边界**：跨页时两页各自的底部不足一行分别成段（至多两段）；
* 纯文字/纯扫描文档行为与修复前完全一致（护栏）。

几何约定与 test_mixed_pdf_paging.py 相同：PAGE_H=400、SEP=4、LINE_H=20、VP 可变，
行表/布局全部受控 mock，不依赖真实 PDF。
"""

import contextlib
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication  # noqa: E402

import pytest  # noqa: E402

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.renderers.pdf_renderer import PdfRenderer  # noqa: E402
from src.ui.reader_view import ReaderView  # noqa: E402

PAGE_H = 400
SEP = 4
LINE_H = 20


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _layout(i: int) -> dict:
    return {"y": i * (PAGE_H + SEP), "height": PAGE_H}


def _page_lines(i: int) -> list:
    top0 = _layout(i)["y"]
    return [(top0 + LINE_H * k, top0 + LINE_H * (k + 1)) for k in range(PAGE_H // LINE_H)]


@contextlib.contextmanager
def _mask_rv(layouts, lines, top, vp):
    """构造受控 PDF 阅读器，只驱动 `_update_pdf_line_mask`。

    返回 (rv, segments_getter)。segment_getter() 返回当前主段矩形 (y, h) 或 None，
    以及次段（可能为 None），便于断言双段。
    """
    rv = ReaderView()
    rv._book = MagicMock()
    rv._renderer = PdfRenderer(rv)
    rv._page_layouts = list(layouts)
    rv._pdf_lines = list(lines)
    rv._pdf_lines_page_range = (0, max(0, len(layouts) - 1))
    rv._render_width = 800

    vbar = MagicMock()
    vbar.value.return_value = top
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
            patch.object(rv, "_estimate_scanned_pdf_line_height", return_value=LINE_H)
        )
        rv._update_pdf_line_mask()

        def _primary():
            if rv._pdf_mask_item is None or not rv._pdf_mask_item.isVisible():
                return None
            r = rv._pdf_mask_item.rect()
            return (r.y(), r.height())

        def _secondary():
            if rv._pdf_mask_item2 is None or not rv._pdf_mask_item2.isVisible():
                return None
            r = rv._pdf_mask_item2.rect()
            return (r.y(), r.height())

        yield rv, _primary, _secondary


class TestMaskPageAwareBranching:
    """模式①：视口完全落在扫描页内，遮罩不再隐藏（改用估算行高网格）。"""

    def test_mask_visible_in_scanned_page(self, qapp):
        """top=410 在扫描页1 内：修复前 last_full=-1 → 隐藏；修复后遮 [604,610]。"""
        layouts = [_layout(0), _layout(1), _layout(2)]
        lines = _page_lines(0) + _page_lines(2)          # 页1 无文字行
        with _mask_rv(layouts, lines, top=410, vp=200) as (rv, primary, _):
            # 修复前行为锚点：全局分流走文字分支 → last_full=-1 → 无遮罩
            assert rv._pdf_last_fully_visible_index(410, 200) == -1
            seg = primary()

        assert seg == (604, 6), f"期望遮罩 [604,610]，实际 {seg}"


class TestMaskNeverCrossesPageBoundary:
    """模式②：视口跨页时遮罩段不越界，扫描页底部另立一段。"""

    def test_text_top_scanned_bottom_two_segments(self, qapp):
        """top=100（文字页0）、vp=320 → 视口底 420 进入扫描页1（顶 404）。

        修复前：单段 [400,420] 越过页边界，吞掉页1 开头 16px。
        修复后：主段 [400,404]（文字页内），次段 [404,420]（扫描页底部半行）。
        """
        layouts = [_layout(0), _layout(1), _layout(2)]
        lines = _page_lines(0) + _page_lines(2)
        with _mask_rv(layouts, lines, top=100, vp=320) as (rv, primary, secondary):
            # 修复前行为锚点：last_full 的行底 400，旧遮罩直画到视口底 420
            last_full = rv._pdf_last_fully_visible_index(100, 320)
            assert rv._pdf_lines[last_full][1] == 400
            p, s = primary(), secondary()

        assert p == (400, 4), f"主段应钳制到页边界 [400,404]，实际 {p}"
        assert s == (404, 16), f"次段应盖住扫描页底部半行 [404,420]，实际 {s}"

    def test_scanned_top_text_bottom_uses_line_table(self, qapp):
        """对称方向：top=404（扫描页1）、vp=430 → 视口底 834 进入文字页2（顶 808）。

        修复前：全局分流走文字分支 → 行表窗口含页2 首行 → 只画 [828,834]，
        漏掉扫描页1 底部 [804,808] 半行（裸露）。
        修复后：双段——扫描页1 底部剩 partial=(808-404)%20=4px 半行 [804,808]，
        文字页2 底部不足一行由行表精确遮盖 [828,834]。
        """
        layouts = [_layout(0), _layout(1), _layout(2)]
        lines = _page_lines(0) + _page_lines(2)
        with _mask_rv(layouts, lines, top=404, vp=430) as (rv, primary, secondary):
            # 行表窗口 [404,834] 完整包含文字页2 首行（索引 20）；
            # 修复前旧代码据此只画 [828,834]，漏掉扫描页1 底部 [804,808] 半行
            assert rv._pdf_last_fully_visible_index(404, 430) == 20
            p, s = primary(), secondary()

        assert p == (804, 4), f"扫描页1 底部 4px 半行应遮 [804,808]，实际 {p}"
        assert s == (828, 6), f"文字页2 底部半行应由行表遮盖 [828,834]，实际 {s}"


class TestMaskPureDocumentGuard:
    """纯文字/纯扫描文档行为与修复前完全一致（护栏）。"""

    def test_pure_text_single_page_unchanged(self, qapp):
        """单页纯文字：top=0、vp=210 → 遮罩 [200,210]（与修复前逐像素一致）。"""
        layouts = [_layout(0)]
        lines = _page_lines(0)
        with _mask_rv(layouts, lines, top=0, vp=210) as (rv, primary, secondary):
            p, s = primary(), secondary()

        assert p == (200, 10)
        assert s is None

    def test_pure_text_spanning_two_text_pages_unchanged(self, qapp):
        """跨两个文字页：下页有文字行 → 不钳制，主段仍 [400,420]（旧行为）。"""
        layouts = [_layout(0), _layout(1)]
        lines = _page_lines(0) + _page_lines(1)
        with _mask_rv(layouts, lines, top=100, vp=320) as (rv, primary, secondary):
            p, s = primary(), secondary()

        assert p == (400, 20)
        assert s is None

    def test_pure_scanned_unchanged(self, qapp):
        """纯扫描单页：top=410、vp=200 → 遮罩 [600,610]（页顶网格，旧行为）。"""
        layouts = [_layout(0)]
        with _mask_rv(layouts, [], top=410, vp=200) as (rv, primary, secondary):
            p, s = primary(), secondary()

        assert p == (600, 10)
        assert s is None

    def test_secondary_hidden_when_single_segment(self, qapp):
        """只有一段时次段图元必须隐藏（不得残留上一次的双段状态）。"""
        layouts = [_layout(0), _layout(1), _layout(2)]
        lines = _page_lines(0) + _page_lines(2)
        with _mask_rv(layouts, lines, top=100, vp=320) as (rv, primary, secondary):
            assert secondary() is not None      # 双段状态
        # 同一 rv 实例再算单段场景
        with contextlib.ExitStack() as stack:
            vbar = MagicMock()
            vbar.value.return_value = 0
            fake_vp = MagicMock()
            fake_vp.height.return_value = 210
            stack.enter_context(patch.object(
                rv._graphics_view, "verticalScrollBar", return_value=vbar))
            stack.enter_context(patch.object(
                rv._graphics_view, "viewport", return_value=fake_vp))
            rv._update_pdf_line_mask()
            p = None if rv._pdf_mask_item is None or not rv._pdf_mask_item.isVisible() \
                else (rv._pdf_mask_item.rect().y(), rv._pdf_mask_item.rect().height())

        assert p == (200, 10)
        assert rv._pdf_mask_item2 is None or not rv._pdf_mask_item2.isVisible()