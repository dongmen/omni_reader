"""INC-29 回归测试：裁边合理性护栏 + 渲染像素硬上限 + 空图兜底 + 单页异常隔离。

崩溃链（真实文件 ``地缘看世界.pdf`` p96）：
    CropWorker._compute_page_crop → (left=1804, top=0, right=0, bottom=0)
    → clip 只剩 8pt 宽 → zoom = 1800/8 = 225
    → get_pixmap 返回 1800×606825（1.09GB）→ scaled 分配失败返回 null QImage
    → qimage_to_gray_array 里 constBits() 为 None → .asstring() → AttributeError

覆盖点：
1. 空白页 + 右缘竖线：护栏必须把退化**横向**裁边清零（不再产生 8pt 残条）；
2. 正常文字页：裁边结果与护栏前完全一致（不误伤）；
2b. "正文只占中上部、下方大片空白"的页面：**纵向**裁边必须保留（keep_h < 0.3
    也不得清零）—— 纵向裁边不会放大渲染缩放，与崩溃无因果关系；
3. ``qimage_to_gray_array(QImage())`` 返回空数组且不抛异常；
4. 退化裁边（monkeypatch get_crop_rect）下 render_page 仍返回非空 pixmap，
   且像素数不超过 MAX_RENDER_PIXELS；
5. ``_render_visible_pages`` 中单页 render_page 抛异常时被跳过、不向外抛。

全部使用合成 PDF，3 秒内可跑完。
"""

import os
import sys
from pathlib import Path

# 离屏渲染环境变量必须在 import PyQt6 之前设置
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import fitz  # noqa: E402
import numpy as np  # noqa: E402
import pytest  # noqa: E402
from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtGui import QImage, QPixmap  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.constants import (  # noqa: E402
    CROP_MIN_KEEP_WIDTH_RATIO,
    MAX_RENDER_PIXELS,
    MAX_RENDER_HEIGHT_PX,
)
from src.renderers import pdf_renderer as pdf_renderer_module  # noqa: E402
from src.renderers.pdf_enhance import qimage_to_gray_array  # noqa: E402
from src.renderers.pdf_renderer import CropWorker, PdfRenderer  # noqa: E402
from src.ui.reader_view import ReaderView  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    """整个测试会话只创建一个 QApplication（Qt 要求进程内唯一）。"""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


# ============================================================
# 合成 PDF 工具
# ============================================================
_PAGE_W, _PAGE_H = 300, 200


def _make_sliver_pdf(path: Path) -> str:
    """几乎空白的页面，右缘一条纵向直线（复刻 p96 的退化触发形态）。

    整页无正文，仅右缘 1px 竖线被内容密度扫描认定为"内容"，
    护栏前会算出 left≈288 / right≈8（保持率约 0.013）。
    """
    doc = fitz.open()
    page = doc.new_page(width=_PAGE_W, height=_PAGE_H)
    page.draw_line(
        fitz.Point(290, 5),
        fitz.Point(290, _PAGE_H - 5),
        color=(0, 0, 0),
        width=1,
    )
    out = str(path / "sliver.pdf")
    doc.save(out)
    doc.close()
    return out


def _make_text_pdf(path: Path) -> str:
    """左右各留白、中间成块正文的正常文字页。"""
    doc = fitz.open()
    page = doc.new_page(width=_PAGE_W, height=_PAGE_H)
    for i in range(6):
        page.insert_text(
            (40, 40 + i * 22),
            "normal content line 0123456789",
            fontsize=12,
            color=(0, 0, 0),
        )
    out = str(path / "text.pdf")
    doc.save(out)
    doc.close()
    return out


def _make_top_heavy_pdf(path: Path) -> str:
    """正文只占中上部、下方大段空白的页面（复刻 p4/p106/p157/p187 的形态）。

    内容块 rows 20~49（页面高 200），keep_h ≈ 0.26 < 0.3，但 keep_w ≈ 0.75。
    纵向裁边（裁掉下方 148pt 空白）必须保留：它不参与 zoom 放大，
    裁掉后正文可视放大约 1.27 倍、滚动量显著减少。
    """
    doc = fitz.open()
    page = doc.new_page(width=_PAGE_W, height=_PAGE_H)
    page.draw_rect(
        fitz.Rect(40, 20, 260, 50),
        color=None,
        fill=(0, 0, 0),
    )
    out = str(path / "top_heavy.pdf")
    doc.save(out)
    doc.close()
    return out


def _renderer(path: str, strength: int = 0) -> PdfRenderer:
    """构造一个直接挂上已打开文档的 PdfRenderer（绕过 UI 装配）。"""
    r = PdfRenderer()
    r._doc = fitz.open(path)
    r._file_path = path
    r._per_page_crop = {}
    r._global_crop = [0, 0, 0, 0]
    r._enhance_strength = strength
    return r


# ============================================================
# 1/2. 裁边合理性护栏
# ============================================================
class TestCropSanityGuard:
    def test_sliver_page_crop_zeroed(self, tmp_path):
        """空白页 + 右缘竖线：护栏必须放弃横向裁边（left/right 归零）。"""
        path = _make_sliver_pdf(tmp_path)
        doc = fitz.open(path)
        worker = CropWorker(path, doc.page_count)

        crop_left, _crop_top, crop_right, _crop_bottom = worker._compute_page_crop(
            doc[0]
        )
        doc.close()

        assert crop_left == 0, f"退化横向裁边未被清零：left={crop_left}"
        assert crop_right == 0, f"退化横向裁边未被清零：right={crop_right}"

    def test_sliver_page_keep_ratio_would_be_degenerate(self, tmp_path):
        """护栏关闭时确实会算出退化裁边 —— 证明测试用例真的覆盖了根因。"""
        path = _make_sliver_pdf(tmp_path)
        doc = fitz.open(path)
        worker = CropWorker(path, doc.page_count)

        original = pdf_renderer_module.CROP_MIN_KEEP_WIDTH_RATIO
        pdf_renderer_module.CROP_MIN_KEEP_WIDTH_RATIO = -1.0  # 关闭护栏
        try:
            left, _top, right, _bottom = worker._compute_page_crop(doc[0])
        finally:
            pdf_renderer_module.CROP_MIN_KEEP_WIDTH_RATIO = original
        doc.close()

        keep_ratio = (_PAGE_W - left - right) / _PAGE_W
        assert keep_ratio < CROP_MIN_KEEP_WIDTH_RATIO, (
            f"合成页未覆盖退化场景：keep_ratio={keep_ratio:.3f}"
        )
        assert left > 0, f"预期左缘被误判为大裁边，实际 left={left}"

    def test_normal_text_page_crop_unchanged(self, tmp_path, monkeypatch):
        """正常文字页：护栏前后裁边结果完全一致（不误伤）。"""
        path = _make_text_pdf(tmp_path)
        doc = fitz.open(path)
        worker = CropWorker(path, doc.page_count)

        guarded = worker._compute_page_crop(doc[0])

        monkeypatch.setattr(
            pdf_renderer_module, "CROP_MIN_KEEP_WIDTH_RATIO", -1.0
        )
        unguarded = worker._compute_page_crop(doc[0])
        doc.close()

        assert guarded == unguarded, (
            f"正常页被护栏误改：guarded={guarded} unguarded={unguarded}"
        )
        # 正常页应真的裁掉两侧白边（否则本用例无意义）
        assert guarded[0] > 0 and guarded[2] > 0
        keep_ratio = (_PAGE_W - guarded[0] - guarded[2]) / _PAGE_W
        assert keep_ratio >= CROP_MIN_KEEP_WIDTH_RATIO

    def test_vertical_crop_kept_when_bottom_mostly_blank(self, tmp_path):
        """纵向裁边不得被护栏清零（护栏只作用于宽度轴）。

        "正文只占中上部、下方大片空白"的页面 keep_h 本就小于 0.3，
        但纵向裁边不会放大渲染缩放（zoom 只由宽度决定），必须保留，
        否则正文退回整页显示、屏幕 78%~89% 是空白（p4/p106/p157/p187 回归点）。
        """
        path = _make_top_heavy_pdf(tmp_path)
        doc = fitz.open(path)
        worker = CropWorker(path, doc.page_count)
        crop_left, crop_top, crop_right, crop_bottom = worker._compute_page_crop(
            doc[0]
        )
        doc.close()

        keep_h = (_PAGE_H - crop_top - crop_bottom) / _PAGE_H
        keep_w = (_PAGE_W - crop_left - crop_right) / _PAGE_W

        assert keep_h < CROP_MIN_KEEP_WIDTH_RATIO, (
            f"合成页未覆盖纵向退化场景：keep_h={keep_h:.3f}"
        )
        assert crop_bottom > 0, (
            f"纵向裁边被护栏误清零：crop_bottom={crop_bottom}"
        )
        # 横向保持率正常，本页横向裁边照常生效（对照组）
        assert keep_w >= CROP_MIN_KEEP_WIDTH_RATIO
        assert crop_left > 0 and crop_right > 0


# ============================================================
# 3. 空图兜底
# ============================================================
class TestEmptyImageFallback:
    def test_null_qimage_returns_empty_array(self, qapp):
        arr = qimage_to_gray_array(QImage())
        assert arr.shape == (0, 0)
        assert arr.size == 0
        assert arr.dtype == np.uint8

    def test_normal_qimage_still_converted(self, qapp):
        """回归保护：正常图仍按原语义返回 h×w 灰度数组。"""
        img = QImage(4, 3, QImage.Format.Format_Grayscale8)
        img.fill(128)
        arr = qimage_to_gray_array(img)
        assert arr.shape == (3, 4)
        assert int(arr[0, 0]) == 128


# ============================================================
# 4. 渲染像素硬上限
# ============================================================
class TestRenderPixelGuard:
    def test_degenerate_crop_still_renders_full_page(self, tmp_path, qapp, monkeypatch):
        """强制退化裁边（只剩 1pt 宽）时仍返回非空 pixmap 且不超像素上限。"""
        path = _make_text_pdf(tmp_path)
        r = _renderer(path)

        # 模拟 get_crop_rect 返回巨大横向裁边：300pt 宽页面裁掉 299pt
        monkeypatch.setattr(
            PdfRenderer, "get_crop_rect", lambda self, page: (0, 0, 299, 0)
        )

        pixmap = r.render_page(0, 400, 1.0)
        r._doc.close()

        assert not pixmap.isNull(), "退化裁边下渲染返回空 pixmap"
        assert pixmap.width() == 400, (
            f"应整页渲染（宽=400），实际 {pixmap.width()}"
        )
        assert pixmap.width() * pixmap.height() <= MAX_RENDER_PIXELS

    def test_estimated_height_limit_constant(self, tmp_path, qapp, monkeypatch):
        """退化裁边下的预估高度必须被护栏拦下（远小于硬上限）。"""
        path = _make_text_pdf(tmp_path)
        r = _renderer(path)
        monkeypatch.setattr(
            PdfRenderer, "get_crop_rect", lambda self, page: (0, 0, _PAGE_W - 1, 0)
        )
        pixmap = r.render_page(0, 400, 1.0)
        r._doc.close()

        assert pixmap.height() <= MAX_RENDER_HEIGHT_PX


# ============================================================
# 5. 单页异常隔离
# ============================================================
class _StubRenderer(PdfRenderer):
    """按页号抛异常的桩渲染器（必须继承 PdfRenderer，_render_visible_pages 有

    isinstance 前置判断）。
    """

    def __init__(self, failing_pages: set[int]) -> None:
        super().__init__()
        self.failing_pages = set(failing_pages)
        self.calls: list[int] = []

    def render_page(self, page: int, width: int, dpr: float = 1.0) -> QPixmap:
        self.calls.append(page)
        if page in self.failing_pages:
            # 复刻真实崩溃异常类型
            raise AttributeError(
                "'NoneType' object has no attribute 'asstring'"
            )
        pm = QPixmap(20, 20)
        pm.fill(Qt.GlobalColor.white)
        return pm


class TestRenderLoopIsolation:
    def test_single_page_failure_does_not_break_loop(self, qapp):
        stub = _StubRenderer({2})
        view = ReaderView()
        view._renderer = stub
        view._render_width = 800
        view._rendered_pages = {}
        # 6 个极扁页面，全部落在可见缓冲区（y=0..5，高 1pt）
        view._page_layouts = [{"y": i, "height": 1} for i in range(6)]

        view._render_visible_pages()  # 不得向外抛异常

        assert 2 in stub.calls, "失败页未被尝试渲染，用例无效"
        assert sorted(view._rendered_pages.keys()) == [0, 1, 3, 4, 5], (
            f"失败页应被跳过、其余页照常渲染，实际 {sorted(view._rendered_pages)}"
        )
