"""Markdown (.md) 渲染与文本模式管线测试

覆盖点：
- 单测：MarkdownRenderer 转换（标题/列表/粗体）、代码块 Pygments 高亮、
  主题 CSS（light/dark）、字体影响、页码、原始文本、TOC。
- 集成：offscreen 构造 ReaderView，打开临时 .md，验证全文渲染与文本模式管线
  未被破坏（渲染器类型、QTextBrowser 内容）。
- 回归：EpubRenderer / TxtRenderer / MarkdownRenderer 在重构后的
  TEXT_MODE_RENDERERS / FULL_HTML_RENDERERS 元组中，确认 isinstance 重构
  没有把既有文本模式渲染器遗漏。

沿用既有风格：session 级 qapp + offscreen 平台。
"""

import os
import sys
from pathlib import Path

# 必须在 import PyQt6 之前设置离屏平台
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src.renderers.markdown_renderer import MarkdownRenderer  # noqa: E402
from src.renderers.pdf_reflow_renderer import PdfReflowRenderer  # noqa: E402
from src.renderers.epub_renderer import EpubRenderer  # noqa: E402
from src.renderers.txt_renderer import TxtRenderer  # noqa: E402
from src.core.book_manager import Book, TocItem  # noqa: E402
from src.ui.reader_view import (  # noqa: E402
    ReaderView,
    TEXT_MODE_RENDERERS,
    FULL_HTML_RENDERERS,
)

SAMPLE_MD = """# Title

Some **bold** text and *italic*.

- item one
- item two

## Subheading

```python
print("hello")
```

> a quote

| a | b |
|---|---|
| 1 | 2 |
"""


@pytest.fixture(scope="session")
def qapp():
    """整个测试会话只创建一个 QApplication（Qt 要求进程内唯一）。"""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _write_md(tmp_path: Path, content: str = SAMPLE_MD) -> str:
    """写一份临时 .md 文件并返回路径。"""
    md_path = tmp_path / "sample.md"
    md_path.write_text(content, encoding="utf-8")
    return str(md_path)


# ============================================================
# 1. 单测：MarkdownRenderer 转换与高亮
# ============================================================
class TestMarkdownRendererUnit:
    def test_load_builds_full_html(self, tmp_path):
        r = MarkdownRenderer()
        r.load(_write_md(tmp_path))
        html = r.get_full_book_html()
        assert html
        # 结构：标题 / 列表 / 粗体 / 代码高亮块
        assert "<h1" in html
        assert "<ul" in html
        assert "<strong" in html
        assert "codehilite" in html
        # Pygments 行内高亮应产生带颜色的 span
        assert "style=" in html or "<span" in html

    def test_page_count_is_one(self, tmp_path):
        r = MarkdownRenderer()
        r.load(_write_md(tmp_path))
        assert r.get_page_count() == 1

    def test_get_page_text_returns_source(self, tmp_path):
        r = MarkdownRenderer()
        r.load(_write_md(tmp_path))
        # 原始 markdown 源文本（用于搜索/导航）。
        # 注意：Windows 下 Path.write_text 会把 \n 写成 \r\n，读取后保留，
        # 与 TxtRenderer 行为一致；比较时归一化换行符。
        source = r.get_page_text(0).replace("\r\n", "\n").replace("\r", "\n")
        assert SAMPLE_MD.strip() == source.strip()

    def test_render_page_returns_empty_pixmap(self, tmp_path, qapp):
        from PyQt6.QtGui import QPixmap

        r = MarkdownRenderer()
        r.load(_write_md(tmp_path))
        # 全文模式不使用 QPixmap 分页，返回空 QPixmap
        assert isinstance(r.render_page(0, 800), QPixmap)

    def test_theme_css_light_and_dark(self, tmp_path):
        r = MarkdownRenderer()
        r.load(_write_md(tmp_path))

        light = r.get_full_book_html()
        assert "md-body" in light
        assert "#ffffff" in light  # light 主题背景
        assert "#1f2328" in light  # light 主题文字

        r.set_theme("dark")
        dark = r.get_full_book_html()
        assert "#1e1e1e" in dark  # dark 主题背景
        assert "#d4d4d4" in dark  # dark 主题文字

    def test_font_size_affects_html(self, tmp_path):
        r = MarkdownRenderer()
        r.load(_write_md(tmp_path))
        r.set_font(r._font_family, 20)
        html = r.get_full_book_html()
        # h1 字号 = 20 * 1.9 = 38px
        assert "38px" in html

    def test_get_toc_parses_headings(self, tmp_path):
        r = MarkdownRenderer()
        r.load(_write_md(tmp_path))
        toc = r.get_toc()
        assert len(toc) >= 2
        assert isinstance(toc[0], TocItem)
        assert toc[0].title == "Title"
        assert toc[0].level == 1
        assert any(item.level == 2 for item in toc)
        # 全文单页，页码均为 0
        assert all(item.page == 0 for item in toc)

    def test_close_clears_state(self, tmp_path):
        r = MarkdownRenderer()
        r.load(_write_md(tmp_path))
        assert r.get_full_book_html()
        r.close()
        assert r.get_full_book_html() == ""
        assert r.get_page_text(0) == ""


# ============================================================
# 2. 集成：ReaderView 打开 .md（offscreen）
# ============================================================
class TestMarkdownReaderViewIntegration:
    def test_open_md_builds_reader_view(self, qapp, tmp_path, monkeypatch):
        # 将存储目录重定向到临时目录，避免污染真实用户数据
        import src.utils.path_utils as pu  # noqa: E402
        import src.constants as const  # noqa: E402

        monkeypatch.setattr(pu, "BOOKS_DIR", tmp_path)
        monkeypatch.setattr(const, "BOOKS_DIR", tmp_path)

        md_path = _write_md(tmp_path)
        book = Book(
            book_id="mdtest",
            file_path=md_path,
            file_hash="h",
            format="md",
            title="sample",
            author="",
            page_count=1,
            metadata={},
        )

        rv = ReaderView()
        # 不应抛出异常
        rv.open_book(book)

        assert isinstance(rv._renderer, MarkdownRenderer)

        rendered = rv._text_browser.toHtml()
        # 标题与代码内容应进入 QTextBrowser
        assert "Title" in rendered
        assert "hello" in rendered
        # 全文渲染路径已生效（renderer 持有完整 HTML）
        assert "codehilite" in rv._renderer.get_full_book_html()

    def test_open_md_via_identify_format(self, qapp, tmp_path, monkeypatch):
        from src.core.book_manager import identify_format  # noqa: E402

        md_path = _write_md(tmp_path)
        assert identify_format(md_path) == "md"


# ============================================================
# 3. 回归：isinstance 重构未遗漏既有文本模式渲染器
# ============================================================
class TestRendererTupleRegression:
    def test_epub_in_text_mode_and_full_html(self):
        assert EpubRenderer in TEXT_MODE_RENDERERS
        assert EpubRenderer in FULL_HTML_RENDERERS

    def test_txt_in_text_mode_not_full_html(self):
        assert TxtRenderer in TEXT_MODE_RENDERERS
        # TXT 是单页渲染（_display_current_page），不属于全文 HTML 路径
        assert TxtRenderer not in FULL_HTML_RENDERERS

    def test_markdown_in_both_tuples(self):
        assert MarkdownRenderer in TEXT_MODE_RENDERERS
        assert MarkdownRenderer in FULL_HTML_RENDERERS

    def test_tuples_contain_exactly_expected(self):
        assert set(TEXT_MODE_RENDERERS) == {
            EpubRenderer, TxtRenderer, MarkdownRenderer, PdfReflowRenderer,
        }
        assert set(FULL_HTML_RENDERERS) == {EpubRenderer, MarkdownRenderer, PdfReflowRenderer}
