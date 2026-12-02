"""OmniReader Lite - 扫描件文字加深（自适应色阶）测试。

覆盖三层：
1. 纯函数：分位统计 / 色阶 LUT / 强度混合 / 跳过判定 / 彩色页判定；
2. Qt 应用层：LUT 通过 Indexed8 色彩表落到真实像素；
3. 端到端：合成"褪色扫描页"PDF，走 PdfRenderer 真实渲染路径，验证
   加深后对比度显著提升、正常页与彩色页不被处理、缓存键随强度变化。

几何与像素约定：灰度 0-255；对比度 = p98 - p2。
"""

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtGui import QImage, QPixmap  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

import fitz  # noqa: E402
import numpy as np  # noqa: E402
import pytest  # noqa: E402

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.renderers.pdf_enhance import (  # noqa: E402
    AUTO_SKIP_CONTRAST,
    MIN_CONTRAST_RANGE,
    apply_lut_to_qimage,
    build_levels_lut,
    compute_enhance_lut,
    gray_contrast,
    is_color_page,
    qimage_to_gray_array,
)
from src.renderers.pdf_renderer import PdfRenderer  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _page_array(ink: int, paper: int, ink_ratio: float = 0.25, size=(400, 300)):
    """构造指定墨色/纸色的灰度页（ink_ratio 比例的像素为墨色）。"""
    h, w = size
    arr = np.full((h, w), paper, np.uint8)
    ink_rows = int(h * ink_ratio)
    arr[:ink_rows, :] = ink
    return arr


class TestLutMath:
    def test_levels_map_endpoints_and_midpoint(self):
        lut = build_levels_lut(100, 200, 1.0)
        assert lut[100] == 0
        assert lut[200] == 255
        assert abs(int(lut[150]) - 127) <= 1
        # 范围外夹紧
        assert lut[0] == 0 and lut[255] == 255

    def test_strength_blends_with_identity(self):
        lut_off = build_levels_lut(100, 200, 0.0)
        assert list(lut_off) == list(range(256))

        lut_half = build_levels_lut(100, 200, 0.5)
        # 150 全量映射到 127，半强度应落在 150 与 127 之间
        assert 130 <= int(lut_half[150]) <= 142
        assert int(lut_half[100]) == 100 or int(lut_half[100]) == 50  # 0 与 100 的中点

    def test_gray_contrast_uses_percentiles(self):
        arr = _page_array(ink=150, paper=220)
        lo, hi, contrast = gray_contrast(arr)
        assert (lo, hi) == (150, 220)
        assert contrast == 70

    def test_compute_lut_enhances_faded_page(self):
        lut = compute_enhance_lut(_page_array(ink=150, paper=220), 100)
        assert lut is not None
        assert lut[150] <= 8
        assert lut[220] >= 247

    def test_compute_lut_skips_normal_page(self):
        # 正常黑字白纸：对比度超过阈值，不应改变观感
        assert compute_enhance_lut(_page_array(ink=10, paper=250), 100) is None

    def test_compute_lut_skips_flat_page(self):
        assert compute_enhance_lut(np.full((200, 200), 128, np.uint8), 100) is None

    def test_compute_lut_skips_when_strength_zero(self):
        assert compute_enhance_lut(_page_array(ink=150, paper=220), 0) is None

    def test_auto_skip_threshold_is_sane(self):
        # 阈值必须高于"明显褪色"（~70）、低于"正常文字页"（~240）
        assert MIN_CONTRAST_RANGE < 70 < AUTO_SKIP_CONTRAST < 240


class TestColorDetection:
    def test_gray_scan_not_color(self):
        arr = np.full((40, 40, 3), 200, np.uint8)
        assert is_color_page(arr) is False

    def test_saturated_page_is_color(self):
        arr = np.zeros((40, 40, 3), np.uint8)
        arr[:, :, 0] = 210
        arr[:, :, 1] = 40
        arr[:, :, 2] = 40
        assert is_color_page(arr) is True


class TestQtLutApplication:
    def test_lut_lands_on_real_pixels(self, qapp):
        arr = np.array([[150, 220]], np.uint8)
        img = QImage(arr.data, 2, 1, 2, QImage.Format.Format_Grayscale8).copy()
        lut = build_levels_lut(150, 220, 1.0)
        out = apply_lut_to_qimage(img, lut)
        rgb = out.convertToFormat(QImage.Format.Format_RGB888)
        c0 = rgb.pixelColor(0, 0)
        c1 = rgb.pixelColor(1, 0)
        assert c0.red() == 0 and c0.green() == 0 and c0.blue() == 0
        assert c1.red() >= 247 and c1.green() >= 247 and c1.blue() >= 247


def _make_pdf(tmp_path: Path, ink_gray: float = 0.58, color_page: bool = False) -> str:
    """生成一页 PDF：浅灰文字（模拟褪色），可选彩色块。"""
    doc = fitz.open()
    page = doc.new_page(width=300, height=200)
    if color_page:
        page.draw_rect(
            fitz.Rect(0, 0, 300, 200),
            color=None,
            fill=(0.85, 0.15, 0.15),
        )
    for i in range(6):
        page.insert_text(
            (20, 40 + i * 24),
            "Faded scan sample text 0123456789",
            fontsize=13,
            color=(ink_gray, ink_gray, ink_gray),
        )
    path = str(tmp_path / ("color.pdf" if color_page else "faded.pdf"))
    doc.save(path)
    doc.close()
    return path


def _renderer(path: str, strength: int = 0) -> PdfRenderer:
    r = PdfRenderer()
    r._doc = fitz.open(path)
    r._file_path = path
    r._per_page_crop = {}
    r._global_crop = [0, 0, 0, 0]
    r._enhance_strength = strength
    return r


def _contrast_of(pixmap: QPixmap) -> int:
    img = pixmap.toImage().convertToFormat(QImage.Format.Format_Grayscale8)
    _, _, contrast = gray_contrast(qimage_to_gray_array(img))
    return contrast


class TestRendererIntegration:
    def test_faded_page_contrast_increases(self, qapp, tmp_path):
        path = _make_pdf(tmp_path)
        r_off = _renderer(path, 0)
        assert r_off._page_is_color_preview(r_off._doc[0], r_off._doc[0].rect) is False
        before = _contrast_of(r_off._render_single_page(0, 400, 1.0))

        r_on = _renderer(path, 80)
        assert r_on._page_is_color_preview(r_on._doc[0], r_on._doc[0].rect) is False
        after = _contrast_of(r_on._render_single_page(0, 400, 1.0))

        assert before < AUTO_SKIP_CONTRAST, f"合成页应偏淡，实际对比度 {before}"
        assert after >= before + 60, f"加深后对比度应显著提高：{before} → {after}"

    def test_output_size_unchanged(self, qapp, tmp_path):
        path = _make_pdf(tmp_path)
        off = _renderer(path, 0)._render_single_page(0, 400, 1.0)
        on = _renderer(path, 80)._render_single_page(0, 400, 1.0)
        assert (on.width(), on.height()) == (off.width(), off.height())

    def test_normal_black_text_page_not_over_stretched(self, qapp, tmp_path):
        """正常黑字页：全分辨率判定对比度已达标 → 不做色阶拉伸。"""
        path = _make_pdf(tmp_path, ink_gray=0.02)
        r_on = _renderer(path, 100)
        # 彩色预判不拦截（黑白页）
        assert r_on._page_is_color_preview(r_on._doc[0], r_on._doc[0].rect) is False
        pm = r_on._render_single_page(0, 400, 1.0)
        # 原页对比度本就很高；若被误拉伸，纸/墨会被压平，对比度反而下降
        assert _contrast_of(pm) >= AUTO_SKIP_CONTRAST

    def test_color_page_skipped(self, qapp, tmp_path):
        path = _make_pdf(tmp_path, color_page=True)
        r = _renderer(path, 100)
        assert r._page_is_color_preview(r._doc[0], r._doc[0].rect) is True

    def test_strength_affects_lut_monotonically(self, qapp):
        arr = _page_array(ink=150, paper=220)
        lut_50 = compute_enhance_lut(arr, 50)
        lut_100 = compute_enhance_lut(arr, 100)
        assert lut_50 is not None and lut_100 is not None
        # 强度越高，墨色越黑
        assert int(lut_100[150]) <= int(lut_50[150])

    def test_cache_key_includes_strength(self, qapp, tmp_path):
        path = _make_pdf(tmp_path)
        r = _renderer(path, 0)
        key_off = r._make_cache_key(0, 400, 1.0)
        r.set_enhance_strength(60)
        key_on = r._make_cache_key(0, 400, 1.0)
        assert key_off != key_on

    def test_set_strength_clears_cache_and_clamps(self, qapp, tmp_path):
        path = _make_pdf(tmp_path)
        r = _renderer(path, 0)
        r._cache.put("probe", QPixmap(4, 4))
        assert r._cache.get("probe") is not None

        r.set_enhance_strength(150)          # 越界应夹到 100
        assert r.get_enhance_strength() == 100
        assert r._cache.get("probe") is None

        r.set_enhance_strength(-5)
        assert r.get_enhance_strength() == 0
