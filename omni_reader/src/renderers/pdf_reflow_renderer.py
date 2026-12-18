"""OmniReader Lite - PDF 文字流式重排渲染器（P0 MVP，只读）。

复用 EPUB/Markdown 的全文 HTML 管线：``load()`` 时把 PDF 文字层抽取并重组为
带主题 CSS 的 HTML，由 ``ReaderView._display_epub_full()`` 一次性交给
``QTextBrowser.setHtml()`` 显示，从而在 PC 宽窗口下连续阅读。

接口严格对齐 :class:`MarkdownRenderer`，并实现 :class:`BaseRenderer` 的全部
抽象方法。扫描版（无文字层）由底层抽取模块给出友好提示，不做 OCR（P2）。
"""

from __future__ import annotations

import logging
from typing import Optional

import fitz
from PyQt6.QtGui import QPixmap

from src.constants import (
    DEFAULT_FONT_FAMILY,
    DEFAULT_FONT_SIZE,
    THEME_DARK,
    THEME_LIGHT,
    THEME_SEPIA,
)
from src.core.book_manager import TocItem
from src.core.pdf_text_extractor import (
    build_error_html,
    build_reflow_html,
    wrap_reflow_html,
)
from src.renderers.base_renderer import BaseRenderer

logger = logging.getLogger(__name__)


class PdfReflowRenderer(BaseRenderer):
    """PDF 文字重排渲染器：全文单页 + HTML，标注模式只读。"""

    def __init__(self, parent: Optional[object] = None) -> None:
        super().__init__(parent)
        self._doc: Optional[fitz.Document] = None
        self._file_path: str = ""
        self._full_html: str = ""
        self._font_family: str = DEFAULT_FONT_FAMILY
        self._font_size: int = DEFAULT_FONT_SIZE
        self._theme: str = THEME_LIGHT

    # ============================================================
    # BaseRenderer 接口实现
    # ============================================================

    def load(self, file_path: str) -> None:
        """打开 PDF，抽取文字层并构建重排 HTML。

        任何异常都只在页面内写入错误提示，不向外抛出，避免阅读区崩溃。
        """
        self._file_path = file_path
        try:
            if self._doc is not None:
                self._doc.close()
            self._doc = fitz.open(file_path)
            self._build_html()
        except Exception as exc:  # noqa: BLE001 - 对外容错，页面内提示即可
            logger.warning("PDF 文字重排加载失败 %s: %s", file_path, exc)
            self._full_html = build_error_html(
                exc, self._font_family, self._font_size, self._theme
            )

    def get_page_count(self) -> int:
        """重排为全文单页；但保留真实页数供页码/目录显示。"""
        return self._doc.page_count if self._doc is not None else 1

    def render_page(self, page: int, width: int) -> QPixmap:
        """全文 HTML 模式不使用 QPixmap 分页渲染。"""
        return QPixmap()

    def get_toc(self) -> list[TocItem]:
        """复用 PDF 目录：PyMuPDF 的 1-indexed 页码转为 0-indexed 并建树。"""
        if self._doc is None:
            return []

        items = [
            TocItem(title=title, page=page - 1, level=level, children=[])
            for level, title, page in self._doc.get_toc()
        ]
        return self._build_toc_tree(items)

    def get_page_text(self, page: int) -> str:
        """返回原始页面文字，供搜索 / 导航面板使用。"""
        if self._doc is None or page < 0 or page >= self._doc.page_count:
            return ""
        return self._doc[page].get_text("text")

    def jump_to_position(self, position: float) -> int:
        """全文单页：位置无实际意义，始终返回 0。"""
        return 0

    def close(self) -> None:
        """释放 fitz 文档与缓存状态。"""
        if self._doc is not None:
            try:
                self._doc.close()
            except Exception:  # noqa: BLE001 - 关闭失败不应影响切换阅读器
                pass
            self._doc = None
        self._full_html = ""
        self._file_path = ""

    # ============================================================
    # 文本模式管线接口（对齐 MarkdownRenderer）
    # ============================================================

    def get_full_book_html(self) -> str:
        """返回已构建的完整 HTML 字符串。"""
        return self._full_html

    def set_font(self, family: str, size: int) -> None:
        """设置字体与字号，并重建 HTML。"""
        self._font_family = family
        self._font_size = size
        self._build_html()

    def set_theme(self, theme: str) -> None:
        """设置主题（light / dark / sepia），并重建 HTML。"""
        self._theme = theme if theme in (THEME_LIGHT, THEME_DARK, THEME_SEPIA) else THEME_LIGHT
        self._build_html()

    # ============================================================
    # 内部方法
    # ============================================================

    def _build_html(self) -> None:
        """依据当前文档与字体/主题设置重建全文 HTML。"""
        if self._doc is None:
            self._full_html = wrap_reflow_html(
                '<div class="pdf-reflow-notice">PDF 尚未加载，无法重排。</div>',
                self._font_family,
                self._font_size,
                self._theme,
            )
            return
        try:
            self._full_html = build_reflow_html(
                self._doc, self._font_family, self._font_size, self._theme
            )
        except Exception as exc:  # noqa: BLE001 - 兜底，保证阅读区不崩溃
            logger.warning("PDF 文字重排 HTML 构建失败: %s", exc)
            self._full_html = build_error_html(
                exc, self._font_family, self._font_size, self._theme
            )

    @staticmethod
    def _build_toc_tree(items: list[TocItem]) -> list[TocItem]:
        """按 level 把扁平目录列表组织成树（与 PdfRenderer 等价）。"""
        roots: list[TocItem] = []
        stack: list[TocItem] = []
        for item in items:
            while stack and stack[-1].level >= item.level:
                stack.pop()
            if stack:
                stack[-1].children.append(item)
            else:
                roots.append(item)
            stack.append(item)
        return roots
