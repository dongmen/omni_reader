"""PDF 文字流式重排（P0 MVP）增量测试。

用 fitz 在 tmp_path 生成合成 PDF，覆盖：
- 文字层探测（有字/无字）
- 段落合并 / 特殊字符转义 / 标题分级 / 扫描版提示
- PdfReflowRenderer 接口、主题 CSS、目录与页面文本

沿用 test_markdown_renderer.py 的 session 级 qapp + offscreen 写法。
"""

import os
import sys
from pathlib import Path

# 必须在 import PyQt6 之前设置离屏平台
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import fitz  # noqa: E402
import pytest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src.constants import THEME_DARK, THEME_LIGHT  # noqa: E402
from src.core.book_manager import TocItem  # noqa: E402
from src.core.pdf_text_extractor import (  # noqa: E402
    build_reflow_html,
    has_text_layer,
)
from src.renderers.pdf_reflow_renderer import PdfReflowRenderer  # noqa: E402
from src.ui.reader_view import (  # noqa: E402
    FULL_HTML_RENDERERS,
    TEXT_MODE_RENDERERS,
)


@pytest.fixture(scope="session")
def qapp():
    """整个测试会话只创建一个 QApplication（Qt 要求进程内唯一）。"""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _make_pdf(tmp_path: Path, *, with_text: bool = True, with_toc: bool = False) -> str:
    """生成两页合成 PDF：大字号标题 + 正文，含 & < > 特殊字符。"""
    doc = fitz.open()
    if with_text:
        page1 = doc.new_page(width=1000, height=600)
        page1.insert_text((50, 80), "Big Heading & <Title>", fontsize=30)
        page1.insert_text((50, 140), "Body line one > text", fontsize=12)
        page1.insert_text((50, 160), "continues here", fontsize=12)

        page2 = doc.new_page(width=1000, height=600)
        page2.insert_text((50, 80), "Second Heading", fontsize=20)
        page2.insert_text((50, 110), "Mid Heading & more", fontsize=16)
        page2.insert_text((50, 160), "Second page body <x> & y", fontsize=12)
    else:
        doc.new_page(width=1000, height=600)
        doc.new_page(width=1000, height=600)

    if with_toc:
        doc.set_toc([[1, "Chapter 1", 1], [2, "Section 1.1", 2]])

    path = tmp_path / ("sample.pdf" if with_text else "scanned.pdf")
    doc.save(path)
    doc.close()
    return str(path)


# ============================================================
# 1. 文字层探测
# ============================================================
class TestTextLayerDetection:
    def test_has_text_layer_true_for_text_pdf(self, tmp_path):
        with fitz.open(_make_pdf(tmp_path)) as doc:
            assert has_text_layer(doc) is True

    def test_has_text_layer_false_for_scanned_pdf(self, tmp_path):
        with fitz.open(_make_pdf(tmp_path, with_text=False)) as doc:
            assert has_text_layer(doc) is False


# ============================================================
# 2~4. HTML 构建：段落 / 转义 / 标题 / 无文字层提示
# ============================================================
class TestBuildReflowHtml:
    def test_paragraph_and_html_escaping(self, tmp_path):
        with fitz.open(_make_pdf(tmp_path)) as doc:
            html = build_reflow_html(doc, "Microsoft YaHei", 14, THEME_LIGHT)

        assert "<p>" in html
        assert "Body line one" in html
        # PyMuPDF 读取到的 & < > 必须在输出阶段被转义
        assert "&amp;" in html
        assert "&lt;" in html
        assert "&gt;" in html

    def test_large_font_becomes_heading(self, tmp_path):
        with fitz.open(_make_pdf(tmp_path)) as doc:
            html = build_reflow_html(doc, "Microsoft YaHei", 14, THEME_LIGHT)

        assert "<h2>" in html  # 30pt / 20pt 相对中位数 12pt
        assert "<h3>" in html  # 16pt 相对中位数 12pt

    def test_cross_page_separator(self, tmp_path):
        with fitz.open(_make_pdf(tmp_path)) as doc:
            html = build_reflow_html(doc, "Microsoft YaHei", 14, THEME_LIGHT)

        assert "<hr>" in html

    def test_no_text_layer_returns_friendly_notice(self, tmp_path):
        with fitz.open(_make_pdf(tmp_path, with_text=False)) as doc:
            html = build_reflow_html(doc, "Microsoft YaHei", 14, THEME_LIGHT)

        assert ("扫描" in html) or ("没有可提取" in html)
        assert "OCR" in html
        # 提示页同样套用主题配色
        assert "#ffffff" in html


# ============================================================
# 5~7. 渲染器接口 / 主题 / 目录与页面文本
# ============================================================
class TestPdfReflowRenderer:
    def test_implements_full_html_pipeline(self, tmp_path, qapp):
        renderer = PdfReflowRenderer()
        renderer.load(_make_pdf(tmp_path))

        assert hasattr(renderer, "get_full_book_html")
        assert renderer.get_full_book_html()
        assert isinstance(renderer, TEXT_MODE_RENDERERS)
        assert isinstance(renderer, FULL_HTML_RENDERERS)
        assert renderer.get_page_count() == 2
        renderer.close()

    def test_theme_dark_changes_css(self, tmp_path, qapp):
        renderer = PdfReflowRenderer()
        renderer.load(_make_pdf(tmp_path))

        light = renderer.get_full_book_html()
        assert "#ffffff" in light

        renderer.set_theme(THEME_DARK)
        dark = renderer.get_full_book_html()
        assert "#1e1e1e" in dark
        assert "#d4d4d4" in dark
        assert dark != light
        renderer.close()

    def test_toc_and_page_text(self, tmp_path, qapp):
        renderer = PdfReflowRenderer()
        renderer.load(_make_pdf(tmp_path, with_toc=True))

        toc = renderer.get_toc()
        assert toc
        assert isinstance(toc[0], TocItem)
        assert toc[0].title == "Chapter 1"
        assert toc[0].page == 0  # 1-indexed -> 0-indexed
        assert toc[0].children and toc[0].children[0].title == "Section 1.1"

        assert "Big Heading" in renderer.get_page_text(0)
        assert renderer.get_page_text(99) == ""
        renderer.close()
