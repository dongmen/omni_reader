"""扫描版/无文字 PDF 行距反推 + 翻页对齐回归测试。

验证 OmniReader Lite 对“无文字层（纯图像）PDF”的修复：
  1. _detect_scanned_line_height 能从渲染 pixmap 的自相关周期反推出**场景坐标**
     下的真实行距（不受 devicePixelRatio 影响，dpr=1 / dpr=2 均正确）。
  2. _estimate_scanned_pdf_line_height 优先用反推真实行距，失败才回退 page_h/40。
  3. _snap_scanned_top_to_line / _update_pdf_line_mask 用该真实行距，
     保证“底部半行遮罩 + 下一页首行完整”。

合成“扫描件”：用 PIL 生成带周期性黑条暗带的 RGB 图像（无文字层），
  嵌入 PDF 全页。黑条周期 = L_pt*px_per_pt；渲染后场景行距 = L_pt*zoom。
"""
import os
import io
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402  (测试辅助，_detect 内部亦用 numpy)
from PyQt6.QtCore import Qt, QRect  # noqa: E402
from PyQt6.QtWidgets import QApplication, QGraphicsPixmapItem  # noqa: E402
from unittest.mock import MagicMock  # noqa: E402

import fitz  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

import pytest  # noqa: E402

PROJECT_ROOT = Path(__file__).parent.parent
import sys  # noqa: E402

sys.path.insert(0, str(PROJECT_ROOT))

from src.constants import CONTINUOUS_SEPARATOR_HEIGHT  # noqa: E402
from src.core.book_manager import open_book  # noqa: E402
from src.renderers.pdf_renderer import PdfRenderer  # noqa: E402
from src.ui.reader_view import ReaderView  # noqa: E402

PAGE_W_PT, PAGE_H_PT = 595.0, 842.0
PX_PER_PT = 3
RENDER_W = 600
ZOOM = RENDER_W / PAGE_W_PT  # ≈1.0084


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _make_scanned_pdf(path, L_pt, pages=3):
    """生成无文字层的“扫描版”PDF：周期性黑条暗带图像铺满全页。"""
    W = int(PAGE_W_PT * PX_PER_PT)
    H = int(PAGE_H_PT * PX_PER_PT)
    L_img = max(2, int(round(L_pt * PX_PER_PT)))
    bar = max(2, L_img // 8)
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    y = 0
    while y < H:
        d.rectangle([0, y, W - 1, y + bar - 1], fill=(0, 0, 0))
        y += L_img
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    png = path + ".png"
    with open(png, "wb") as f:
        f.write(buf.getvalue())
    pm = fitz.Pixmap(png)
    doc = fitz.open()
    for _ in range(pages):
        pg = doc.new_page(width=PAGE_W_PT, height=PAGE_H_PT)
        pg.insert_image(fitz.Rect(0, 0, PAGE_W_PT, PAGE_H_PT), pixmap=pm)
    doc.save(path, garbage=4, deflate=True)
    doc.close()


def _build_rv(path, dpr):
    """构造真实 ReaderView + PdfRenderer，渲染 page0/1 到 _rendered_pages。"""
    rv = ReaderView()
    rv._book = open_book(path)
    rv._renderer = PdfRenderer(rv)
    rv._renderer._file_path = path
    rv._renderer._doc = fitz.open(path)  # 绕过 load() 后台裁边线程
    rv._render_width = RENDER_W
    rv._current_theme = "light"
    doc = fitz.open(path)
    layouts = []
    y = 0
    for i in range(doc.page_count):
        ph = doc[i].rect.height * ZOOM
        layouts.append({"y": y, "height": round(ph)})
        y += round(ph) + CONTINUOUS_SEPARATOR_HEIGHT
    doc.close()
    rv._page_layouts = layouts
    rv._pdf_lines = []  # 扫描版：无文字行
    for pid in (0, 1):
        pix = rv._renderer.render_page(pid, RENDER_W, dpr)
        item = QGraphicsPixmapItem(pix)
        item.setPos(0, layouts[pid]["y"])
        rv._rendered_pages[pid] = item
    return rv


def _build_rv_pages(path, dpr, pages):
    """同 _build_rv，但仅渲染指定页集合到 _rendered_pages（用于模拟未渲染）。"""
    rv = ReaderView()
    rv._book = open_book(path)
    rv._renderer = PdfRenderer(rv)
    rv._renderer._file_path = path
    rv._renderer._doc = fitz.open(path)
    rv._render_width = RENDER_W
    doc = fitz.open(path)
    layouts = []
    y = 0
    for i in range(doc.page_count):
        ph = doc[i].rect.height * ZOOM
        layouts.append({"y": y, "height": round(ph)})
        y += round(ph) + CONTINUOUS_SEPARATOR_HEIGHT
    doc.close()
    rv._page_layouts = layouts
    rv._pdf_lines = []
    for pid in pages:
        pix = rv._renderer.render_page(pid, RENDER_W, dpr)
        item = QGraphicsPixmapItem(pix)
        item.setPos(0, layouts[pid]["y"])
        rv._rendered_pages[pid] = item
    return rv


@pytest.mark.parametrize("L_pt,dpr", [
    (20, 1.0), (28, 1.0), (16, 1.0), (24, 1.0),
    (20, 2.0), (28, 2.0),
])
def test_detect_scanned_line_height_scene_units(qapp, tmp_path, L_pt, dpr):
    """反推行距应等于场景行距 L_pt*ZOOM（与 DPR 无关）。"""
    path = str(tmp_path / f"scan_{L_pt}_{int(dpr*10)}.pdf")
    _make_scanned_pdf(path, L_pt, pages=3)
    rv = _build_rv(path, dpr)
    detected = rv._detect_scanned_line_height(0)
    expected = round(L_pt * ZOOM)
    assert detected is not None, f"dpr={dpr} 检测返回 None"
    assert abs(detected - expected) <= 2, f"dpr={dpr} detected={detected} expected≈{expected}"


def test_estimate_prefers_detected_over_page_h_div_40(qapp, tmp_path):
    """估算应优先用反推真实行距（≈20），而非经验值 page_h/40（≈21）。"""
    path = str(tmp_path / "scan_20_est.pdf")
    _make_scanned_pdf(path, 20, pages=3)
    rv = _build_rv(path, 1.0)
    est = rv._estimate_scanned_pdf_line_height(0)
    assert abs(est - 20) <= 2, f"估算应≈20，实际={est}"
    assert est != max(16, min(40, rv._page_layouts[0]["height"] // 40)), "不应回退到 page_h/40"


def test_estimate_falls_back_to_page_h_div_40_when_unrendered(qapp, tmp_path):
    """锚定页未渲染时回退 page_h/40（且不崩溃、返回夹紧值）。"""
    path = str(tmp_path / "scan_fb.pdf")
    _make_scanned_pdf(path, 20, pages=3)
    rv = _build_rv(path, 1.0)
    rv._rendered_pages.clear()  # 模拟未渲染
    est = rv._estimate_scanned_pdf_line_height(0)
    assert 16 <= est <= 40, f"回退值应在 [16,40]，实际={est}"


def test_scanned_next_page_first_line_complete(qapp, tmp_path):
    """next_page 用真实行距，翻页后首行完整（落在页顶行网格上）。"""
    path = str(tmp_path / "scan_20_next.pdf")
    _make_scanned_pdf(path, 20, pages=3)
    rv = _build_rv(path, 1.0)
    page1_top = rv._page_layouts[1]["y"]
    vp = 600
    start = page1_top - 200  # 跨入 page1
    state = {"v": start}

    def _set(v):
        state["v"] = v

    vb = MagicMock()
    vb.value.side_effect = lambda: state["v"]
    vb.maximum.return_value = 10_000_000
    vb.setValue.side_effect = _set
    vp_mock = MagicMock()
    vp_mock.height.return_value = vp
    vp_mock.rect.return_value = QRect(0, 0, RENDER_W, vp)
    rv._graphics_view.verticalScrollBar = lambda: vb
    rv._graphics_view.viewport = lambda: vp_mock
    rv._update_current_page_from_scroll = lambda: None

    detected = rv._estimate_scanned_pdf_line_height(start)
    rv.next_page()
    new_top = state["v"]
    anchor = rv._pdf_anchor_page_index(new_top)
    anchor_top = rv._page_layouts[anchor]["y"]
    assert (new_top - anchor_top) % detected == 0, f"新顶未对齐行网格 new_top={new_top}"
    assert new_top > start, "next_page 未前进"


def _make_mixed_pdf(path, L0_pt, L1_pt):
    """两页不同行距（页0=L0，页1=L1），用于验证缓存不会被他页污染。"""
    W = int(PAGE_W_PT * PX_PER_PT)
    H = int(PAGE_H_PT * PX_PER_PT)

    def _gen(L_pt):
        L_img = max(2, int(round(L_pt * PX_PER_PT)))
        bar = max(2, L_img // 8)
        img = Image.new("RGB", (W, H), (255, 255, 255))
        d = ImageDraw.Draw(img)
        y = 0
        while y < H:
            d.rectangle([0, y, W - 1, y + bar - 1], fill=(0, 0, 0))
            y += L_img
        p = path + f".p{L_pt}.png"
        img.save(p, format="PNG")
        return fitz.Pixmap(p)

    doc = fitz.open()
    for L_pt in (L0_pt, L1_pt):
        pg = doc.new_page(width=PAGE_W_PT, height=PAGE_H_PT)
        pg.insert_image(fitz.Rect(0, 0, PAGE_W_PT, PAGE_H_PT), pixmap=_gen(L_pt))
    doc.save(path, garbage=4, deflate=True)
    doc.close()


def test_detect_tight_lines_not_harmonic(qapp, tmp_path):
    """缺陷B：紧排(真实行距≈10px, dpr=2)应反推≈10，而非误取谐波≈60。

    细黑条/稀疏行的自相关各次谐波幅值相近，旧实现取[lo,hi]全局最大峰会
    误取高次谐波导致行高成倍高估；修复后取首个超阈局部极大(基频)。
    """
    path = str(tmp_path / "tight_10.pdf")
    _make_scanned_pdf(path, 10, pages=3)
    rv = _build_rv_pages(path, 2.0, (0,))
    det = rv._detect_scanned_line_height(0)
    expected = round(10 * ZOOM)
    assert det is not None, "紧排检测返回 None"
    assert abs(det - expected) <= 2, f"紧排应≈{expected}，实际={det}（谐波误判）"


def test_estimate_cache_not_poisoned_by_other_page(qapp, tmp_path):
    """缺陷A：锚定页未渲染时借用他页行高不得写入锚定页缓存。

    混合行高文档(页0=20,页1=40)：页1未渲染时借用页0(=20)仅作本次返回；
    页1渲染后估算应重算为自身真实值40，而非被永久污染为20。
    """
    path = str(tmp_path / "mixed_20_40.pdf")
    _make_mixed_pdf(path, 20, 40)
    rv = _build_rv_pages(path, 1.0, (0,))  # 仅渲染页0
    anchor_top = rv._page_layouts[1]["y"]
    est_before = rv._estimate_scanned_pdf_line_height(anchor_top + 10)
    assert abs(est_before - 20) <= 2, f"页1未渲染借用页0应≈20，实际={est_before}"
    # 渲染页1
    pix1 = rv._renderer.render_page(1, RENDER_W, 1.0)
    it1 = QGraphicsPixmapItem(pix1)
    it1.setPos(0, anchor_top)
    rv._rendered_pages[1] = it1
    est_after = rv._estimate_scanned_pdf_line_height(anchor_top + 10)
    assert abs(est_after - 40) <= 2, f"页1已渲染应重算≈40，实际={est_after}（缓存污染）"
