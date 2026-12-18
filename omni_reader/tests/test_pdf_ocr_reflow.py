"""P2 扫描页 OCR 重排增量测试（fake OCR，不依赖真实 Tesseract 二进制）。

覆盖：页级分流、OCR 伪块 schema 与统一队列排序、整页大图跳过、磁盘缓存键与
版本失效、QThread 分批进度、低置信度原页缩略图兜底、set_font/set_theme 不重复
OCR、create_tesseract_ocr 无二进制时 import/调用不崩。

沿用既有测试的 offscreen + session qapp 写法；P1 教训是必须校验最终 HTML 结构，
所以多数断言都落在 ``get_full_book_html()`` / 统一队列渲染结果上。
"""

import os
import re
import sys
import time
from pathlib import Path

# 必须在 import PyQt6 之前设置离屏平台
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import fitz  # noqa: E402
import pytest  # noqa: E402
from PIL import Image  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src import constants as app_constants  # noqa: E402
from src.core.pdf_ocr import create_tesseract_ocr  # noqa: E402
from src.core.pdf_text_extractor import (  # noqa: E402
    build_reflow_elements_from_blocks,
    extract_pdf_blocks,
    ocr_page_to_blocks,
    page_has_text_layer,
)
from src.renderers.pdf_reflow_renderer import (  # noqa: E402
    OcrWorker,
    PdfReflowRenderer,
    _file_sha256_16,
)


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


@pytest.fixture
def ocrcache(tmp_path, monkeypatch):
    """把 OCR 缓存隔离到测试临时目录。"""
    cache = tmp_path / "cache"
    monkeypatch.setattr(app_constants, "CACHE_DIR", cache)
    return cache


_LONG_LINE_TOP = "扫描页顶部 OCR 文本内容足以超过二十个字符阈值"
_LONG_LINE_BOTTOM = "扫描页底部 OCR 文本内容足以超过二十个字符阈值"


def _make_pdf(tmp_path: Path, name: str, *, text: str = "", scan_pages: int = 0) -> str:
    """生成合成 PDF：可选一页文字层 + 若干纯图无文字层页。"""
    doc = fitz.open()
    if text:
        page = doc.new_page(width=600, height=800)
        page.insert_text((40, 80), text, fontsize=14)

    for index in range(scan_pages):
        page = doc.new_page(width=600, height=800)
        image_path = tmp_path / f"{name}_{index}.png"
        Image.new("RGB", (600, 800), "white").save(image_path)
        # 覆盖 >85% 页面积，模拟真实扫描书的整页底图。
        page.insert_image(fitz.Rect(1, 1, 599, 799), filename=str(image_path))

    path = tmp_path / name
    doc.save(path)
    doc.close()
    return str(path)


def _fake_ocr(*, conf: float = 95.0, lines: tuple[str, ...] | None = None):
    """固定返回两个文本框的 fake OCR；calls 记录收到图像的像素尺寸。"""
    calls: list[tuple[int, int]] = []

    def ocr(image):
        calls.append((image.width, image.height))
        texts = lines or (_LONG_LINE_TOP, _LONG_LINE_BOTTOM)
        boxes = [(20, 40, 580, 90), (20, 140, 580, 190)]
        return [
            {"text": text, "bbox": box, "conf": conf}
            for text, box in zip(texts, boxes)
        ]

    ocr.calls = calls  # type: ignore[attr-defined]
    return ocr


def _alternating_fake():
    """第一页低置信度短文本，第二页正常长文本。"""
    calls: list[tuple[int, int]] = []

    def ocr(image):
        index = len(calls)
        calls.append((image.width, image.height))
        if index == 0:
            return [
                {"text": "低置信度短文本", "bbox": (20, 40, 580, 90), "conf": 40.0}
            ]
        return [
            {"text": _LONG_LINE_TOP, "bbox": (20, 40, 580, 90), "conf": 95.0},
            {"text": _LONG_LINE_BOTTOM, "bbox": (20, 140, 580, 190), "conf": 95.0},
        ]

    ocr.calls = calls  # type: ignore[attr-defined]
    return ocr


def _wait_ocr(renderer: PdfReflowRenderer, timeout: float = 8.0) -> None:
    """主线程泵事件直到后台 worker 结束（带超时，避免测试挂死）。"""
    deadline = time.monotonic() + timeout
    while renderer._ocr_worker is not None and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    QApplication.processEvents()
    assert renderer._ocr_worker is None, "OCR worker 未在超时内结束"


# ============================================================
# 1. 页级分流 + OCR 伪块 + 整页大图跳过 + 最终 HTML 结构
# ============================================================
class TestPageLevelSplit:
    def test_mixed_pdf_only_scan_page_is_ocr_and_full_page_image_skipped(self, tmp_path):
        path = _make_pdf(
            tmp_path, "mixed.pdf", text="Native text page should stay native", scan_pages=1
        )
        fake = _fake_ocr()
        with fitz.open(path) as doc:
            assert page_has_text_layer(doc[0]) is True
            assert page_has_text_layer(doc[1]) is False

            blocks = extract_pdf_blocks(doc, ocr_fn=fake, ocr_dpi=300)
            html, images = build_reflow_elements_from_blocks(
                blocks, "Microsoft YaHei", 14, "light"
            )

        # 只有无文字层页调用 OCR；整页底图不进正文流。
        assert len(fake.calls) == 1
        assert not [block for block in blocks if block.get("kind") == "image"]
        native_text = [b for b in blocks if "Native text page" in str(b.get("text", ""))]
        ocr_text = [b for b in blocks if _LONG_LINE_TOP in str(b.get("text", ""))]
        assert native_text and native_text[0]["page"] == 0
        assert ocr_text and ocr_text[0]["page"] == 1

        # P1 教训：校验最终 HTML，而不是只看函数返回值。
        assert "Native text page" in html
        assert _LONG_LINE_TOP in html and _LONG_LINE_BOTTOM in html
        assert html.index(_LONG_LINE_TOP) < html.index(_LONG_LINE_BOTTOM)
        assert "<hr>" in html  # 跨页分隔仍在
        assert "<img" not in html  # 扫描页整页图没有叠到文字上
        assert "%%OMNI_IMG_" not in html
        assert images == []

    def test_ocr_page_to_blocks_schema_uses_bbox_height(self, tmp_path):
        path = _make_pdf(tmp_path, "schema.pdf", scan_pages=1)
        fake = _fake_ocr()
        with fitz.open(path) as doc:
            blocks = ocr_page_to_blocks(doc[0], fake, page=0, dpi=300)

        assert len(blocks) == 2
        for block in blocks:
            assert block["page"] == 0
            assert block["kind"] == "text"
            assert block["text"]
            assert block["size"] > 0
            assert len(block["bbox"]) == 4
            assert block["lines"][0]["bbox"] == block["bbox"]
            assert block["conf"] == pytest.approx(95.0)


# ============================================================
# 2. 缓存键：稳定 / 内容失效 / OCR_VERSION 失效
# ============================================================
def test_cache_key_stability_content_and_version_invalidation(tmp_path, monkeypatch):
    first = _make_pdf(tmp_path, "key_a.pdf", text="unique content alpha", scan_pages=1)
    same = PdfReflowRenderer.ocr_cache_key(first, 0, 300, "chi_sim+eng")
    assert PdfReflowRenderer.ocr_cache_key(first, 0, 300, "chi_sim+eng") == same

    second = _make_pdf(tmp_path, "key_b.pdf", text="unique content beta", scan_pages=1)
    assert PdfReflowRenderer.ocr_cache_key(second, 0, 300, "chi_sim+eng") != same
    assert PdfReflowRenderer.ocr_cache_key(first, 1, 300, "chi_sim+eng") != same
    assert PdfReflowRenderer.ocr_cache_key(first, 0, 200, "chi_sim+eng") != same
    assert PdfReflowRenderer.ocr_cache_key(first, 0, 300, "eng") != same

    old_version = app_constants.OCR_CACHE_VERSION
    monkeypatch.setattr(app_constants, "OCR_CACHE_VERSION", old_version + 1)
    assert PdfReflowRenderer.ocr_cache_key(first, 0, 300, "chi_sim+eng") != same


# ============================================================
# 3. QThread 分批进度 + 低置信度兜底（直接调 worker.run）
# ============================================================
def test_worker_batches_progress_and_low_confidence_blocks(qapp, tmp_path, ocrcache):
    path = _make_pdf(tmp_path, "worker.pdf", scan_pages=2)
    fake = _alternating_fake()
    worker = OcrWorker(
        path,
        [0, 1],
        fake,
        dpi=300,
        lang="chi_sim+eng",
        digest=_file_sha256_16(path),
        batch_size=1,
    )
    progress: list[tuple[int, int]] = []
    batches: list[tuple[int, int, list]] = []
    worker.progress.connect(lambda done, total: progress.append((done, total)))
    worker.batch_ready.connect(
        lambda done, total, results: batches.append((done, total, results))
    )
    worker.run()

    assert progress == [(1, 2), (2, 2)]
    assert len(batches) == 2
    first_blocks = batches[0][2][0][1]
    second_blocks = batches[1][2][0][1]
    assert any(block.get("kind") == "notice" for block in first_blocks)
    assert any(block.get("kind") == "image" for block in first_blocks)
    assert any(_LONG_LINE_TOP in str(block.get("text", "")) for block in second_blocks)

    cache_files = list(ocrcache.joinpath("ocr").glob("*.json"))
    assert len(cache_files) == 2


# ============================================================
# 4. 后台全书识别 + 磁盘缓存复用 + 字体/主题不重复 OCR
# ============================================================
def test_renderer_background_ocr_cache_and_no_duplicate_work(qapp, tmp_path, ocrcache):
    path = _make_pdf(tmp_path, "renderer_cache.pdf", scan_pages=2)
    fake = _fake_ocr()
    progress: list[tuple[int, int]] = []
    finished: list[bool] = []

    renderer = PdfReflowRenderer(ocr_fn=fake, ocr_dpi=300, ocr_lang="chi_sim+eng")
    renderer.ocr_progress.connect(lambda done, total: progress.append((done, total)))
    renderer.ocr_finished.connect(lambda: finished.append(True))
    renderer.load(path)
    _wait_ocr(renderer)

    assert renderer.is_scanned is True
    assert finished == [True]
    assert progress and progress[-1] == (2, 2)
    assert len(fake.calls) == 2

    html = renderer.get_full_book_html()
    assert _LONG_LINE_TOP in html and _LONG_LINE_BOTTOM in html
    assert "<img" not in html
    assert "%%OMNI_IMG_" not in html

    # set_font/set_theme 只重包 HTML，不再触发 OCR。
    renderer.set_font("Microsoft YaHei", 18)
    renderer.set_theme("dark")
    assert len(fake.calls) == 2
    assert _LONG_LINE_TOP in renderer.get_full_book_html()
    assert "#1e1e1e" in renderer.get_full_book_html()
    renderer.close()

    # 二次打开：内容哈希命中缓存，fake 一次都不调用，HTML 立即有正文。
    fresh_fake = _fake_ocr()
    reopened = PdfReflowRenderer(ocr_fn=fresh_fake, ocr_dpi=300, ocr_lang="chi_sim+eng")
    reopened.load(path)
    assert fresh_fake.calls == []
    assert _LONG_LINE_TOP in reopened.get_full_book_html()
    assert "<img" not in reopened.get_full_book_html()
    reopened.close()


# ============================================================
# 5. 低置信度兜底落到最终 HTML（原页缩略图 + 提示）
# ============================================================
def test_low_confidence_fallback_html_has_thumbnail(qapp, tmp_path, ocrcache):
    path = _make_pdf(tmp_path, "low_conf.pdf", scan_pages=1)
    fake = _fake_ocr(conf=30.0, lines=("短文本",))
    renderer = PdfReflowRenderer(ocr_fn=fake)
    renderer.load(path)
    _wait_ocr(renderer)

    html = renderer.get_full_book_html()
    assert "该页识别质量低" in html
    assert "短文本" not in html
    assert html.count("<img") == 1
    srcs = re.findall(r'<img src="([^"]+)"', html)
    assert len(srcs) == 1 and srcs[0].startswith("file:///")
    assert Path(srcs[0].replace("file:///", "")).exists()
    renderer.close()


# ============================================================
# 6. 真实引擎挂载点：无二进制时 import / 调用都不崩
# ============================================================
def test_create_tesseract_ocr_without_binary(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("OMNI_TESSERACT_CMD", str(tmp_path / "missing_tesseract.exe"))
    ocr = create_tesseract_ocr(lang="chi_sim+eng", dpi=300)
    assert callable(ocr)

    image = Image.new("RGB", (40, 40), "white")
    assert ocr(image) == []  # 缺二进制时降级为空，由上层兜底
