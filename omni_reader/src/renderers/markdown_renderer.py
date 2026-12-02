"""OmniReader Lite - Markdown 渲染器

功能：
- 使用 mistune 3.x 将 Markdown 转换为 HTML（启用 GFM 插件：
  ``table`` / ``task_lists`` / ``strikethrough``）
- 使用 Pygments 对围栏代码块做语法高亮（生成 inline-styled HTML；
  QTextBrowser 无法运行 JS，故不使用 highlight.js）
- 复用 EPUB/TXT 既有 ``QTextBrowser`` 文本模式管线：``get_full_book_html()``
  返回完整 HTML 字符串，由 ``ReaderView._display_epub_full()`` 调用
  ``self._text_browser.setHtml()`` 显示，从而复用同一套标注叠加层
- 支持主题（light / dark）与字体设置，二者均触发 HTML 重新生成

设计上刻意对齐 EpubRenderer 的对外接口（``get_full_book_html`` /
``get_page_count`` / ``render_page`` 返回空 QPixmap / ``get_page_text`` 等），
以便直接接入文本模式分支，无需新增显示路径。
"""

import logging
from pathlib import Path
from typing import Optional

import mistune
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import get_lexer_by_name
from pygments.util import ClassNotFound
from PyQt6.QtGui import QPixmap

from src.constants import (
    DEFAULT_FONT_FAMILY,
    DEFAULT_FONT_SIZE,
    THEME_DARK,
    THEME_LIGHT,
)
from src.core.book_manager import TocItem
from src.renderers.base_renderer import BaseRenderer

logger = logging.getLogger(__name__)


class _MarkdownHtmlRenderer(mistune.HTMLRenderer):
    """mistune 渲染器：拦截 ``block_code`` 注入 Pygments 行内高亮。

    其余块/行级渲染沿用 mistune 默认实现；表格、任务列表、删除线由 GFM
    插件在 AST 阶段处理，本渲染器无需额外改造。
    """

    def block_code(self, code: str, info: Optional[str] = None) -> str:
        """渲染围栏代码块，带语言时走 Pygments 高亮。"""
        raw = (info or "").strip()
        lang = raw.split()[0] if raw else ""

        if lang:
            try:
                lexer = get_lexer_by_name(lang, stripall=False)
                highlighted = highlight(code, lexer, HtmlFormatter(nowrap=True))
                return (
                    '<pre class="codehilite"><code>'
                    + highlighted
                    + "</code></pre>"
                )
            except ClassNotFound:
                logger.debug("Pygments 未找到语言 %r 的词法分析器，降级为纯文本", lang)

        # 无语言或语言未知：转义后原样输出，保证不会吞掉代码内容
        return '<pre class="codehilite"><code>' + mistune.escape(code) + "</code></pre>"


# 全局复用的 mistune 实例（带 GFM 插件）。
_MD = mistune.create_markdown(
    renderer=_MarkdownHtmlRenderer(),
    plugins=["table", "task_lists", "strikethrough"],
)


class MarkdownRenderer(BaseRenderer):
    """Markdown 渲染器。

    将 ``.md`` 文件渲染为完整 HTML，交由 ``QTextBrowser`` 显示，
    与 EPUB 共用同一套文本模式管线（含标注叠加层）。
    """

    def __init__(self, parent: Optional[object] = None) -> None:
        super().__init__(parent)
        self._full_html: str = ""
        self._page_count: int = 1
        self._font_family: str = DEFAULT_FONT_FAMILY
        self._font_size: int = DEFAULT_FONT_SIZE
        self._theme: str = THEME_LIGHT
        self._source: str = ""
        self._file_path: str = ""

    # ============================================================
    # BaseRenderer 接口实现
    # ============================================================

    def load(self, file_path: str) -> None:
        """加载 Markdown 文件，自动检测编码并构建 HTML。"""
        self._file_path = file_path
        self._source = self._read_file(file_path)
        self._build_html()

    def get_page_count(self) -> int:
        """Markdown 为单页全文渲染，始终返回 1（与 EPUB 行为一致）。"""
        return self._page_count

    def render_page(self, page: int, width: int) -> QPixmap:
        """全文模式不使用 QPixmap 分页渲染，返回空（与 EpubRenderer 一致）。"""
        return QPixmap()

    def get_toc(self) -> list[TocItem]:
        """解析 ``#`` ~ ``######`` 标题为目录树（单页全文，页码均为 0）。

        返回 ``TocItem`` 列表以兼容 ``nav_panel`` 的属性访问约定
        （``.title`` / ``.page`` / ``.children``）。
        """
        items: list[TocItem] = []
        if not self._source:
            return items

        for line in self._source.splitlines():
            stripped = line.strip()
            if not stripped.startswith("#"):
                continue
            # 统计连续井号数作为标题级别
            level = 0
            while level < len(stripped) and stripped[level] == "#":
                level += 1
            if level == 0 or level > 6:
                continue
            title = stripped[level:].strip()
            if not title:
                continue
            items.append(
                TocItem(title=title, page=0, level=level, children=[])
            )
        return items

    def get_page_text(self, page: int) -> str:
        """返回原始 Markdown 源文本，供搜索 / 导航面板使用。"""
        return self._source

    def jump_to_position(self, position: float) -> int:
        """全文单页：位置无实际意义，始终返回 0（与 EPUB 类似）。"""
        return 0

    def close(self) -> None:
        """释放资源。"""
        self._full_html = ""
        self._source = ""
        self._file_path = ""

    # ============================================================
    # 文本模式管线接口（对齐 EpubRenderer）
    # ============================================================

    def get_full_book_html(self) -> str:
        """返回已构建的完整 HTML 字符串（全文一次渲染）。"""
        return self._full_html

    def set_font(self, family: str, size: int) -> None:
        """设置字体与字号，并重建 HTML（CSS 中字体随之更新）。"""
        self._font_family = family
        self._font_size = size
        self._build_html()

    def set_theme(self, theme: str) -> None:
        """设置主题（light / dark），并重建 HTML（CSS 配色随之更新）。"""
        self._theme = theme if theme in (THEME_LIGHT, THEME_DARK) else THEME_LIGHT
        self._build_html()

    # ============================================================
    # 内部方法
    # ============================================================

    def _build_html(self) -> None:
        """将 ``self._source`` 转换为带主题样式的完整 HTML，存入 ``self._full_html``。"""
        if self._source:
            try:
                body_html = _MD(self._source)
            except Exception as exc:  # 容错：mistune 异常时降级为转义纯文本
                logger.warning("Markdown 转换失败，降级为纯文本：%s", exc)
                body_html = "<pre>" + mistune.escape(self._source) + "</pre>"
        else:
            body_html = ""

        # Pygments 高亮样式（默认 light 调色板），追加进 <style>。
        # 代码块背景/前景由本渲染器主题 CSS 控制，行内 span 颜色由 Pygments 决定。
        pygments_style = HtmlFormatter().get_style_defs(".codehilite")

        css = self._build_css(self._theme, pygments_style)

        self._full_html = (
            "<html><head><style>" + css + "</style></head>"
            "<body class=\"md-body\">" + body_html + "</body></html>"
        )

    def _build_css(self, theme: str, pygments_style: str) -> str:
        """根据主题构建 Markdown 渲染样式。"""
        if theme == THEME_DARK:
            bg = "#1e1e1e"
            fg = "#d4d4d4"
            code_bg = "#2d2d2d"
            code_fg = "#d4d4d4"
            link = "#4fc3f7"
            border = "#3a3a3a"
            quote_fg = "#9aa0a6"
            quote_border = "#4a4a4a"
            table_border = "#444444"
            table_zebra = "#262626"
            heading_color = "#f0f0f0"
        else:
            bg = "#ffffff"
            fg = "#1f2328"
            code_bg = "#f6f8fa"
            code_fg = "#1f2328"
            link = "#0969da"
            border = "#d0d7de"
            quote_fg = "#656d76"
            quote_border = "#d0d7de"
            table_border = "#d0d7de"
            table_zebra = "#f6f8fa"
            heading_color = "#1f2328"

        font_family_css = f"'{self._font_family}', sans-serif"
        base_font = f"{self._font_size}px"

        return f"""
        body.md-body {{
            background-color: {bg};
            color: {fg};
            font-family: {font_family_css};
            font-size: {base_font};
            line-height: 1.7;
            margin: 1em auto;
            max-width: 48em;
            padding: 0 1em;
        }}
        .md-body h1, .md-body h2, .md-body h3,
        .md-body h4, .md-body h5, .md-body h6 {{
            color: {heading_color};
            line-height: 1.3;
            margin: 1.2em 0 0.6em;
            font-weight: 600;
        }}
        .md-body h1 {{ font-size: {self._font_size * 1.9:.0f}px; }}
        .md-body h2 {{ font-size: {self._font_size * 1.55:.0f}px; }}
        .md-body h3 {{ font-size: {self._font_size * 1.3:.0f}px; }}
        .md-body h4 {{ font-size: {self._font_size * 1.15:.0f}px; }}
        .md-body h5 {{ font-size: {base_font}; }}
        .md-body h6 {{ font-size: {base_font}; color: {quote_fg}; }}
        .md-body p {{ margin: 0.8em 0; }}
        .md-body a {{ color: {link}; text-decoration: none; }}
        .md-body a:hover {{ text-decoration: underline; }}
        .md-body blockquote {{
            margin: 1em 0;
            padding: 0.5em 1em;
            border-left: 4px solid {quote_border};
            color: {quote_fg};
            background: rgba(128,128,128,0.06);
        }}
        .md-body pre.codehilite {{
            background-color: {code_bg};
            color: {code_fg};
            padding: 0.8em 1em;
            border-radius: 6px;
            overflow-x: auto;
            border: 1px solid {border};
        }}
        .md-body pre.codehilite code {{
            font-family: 'Consolas', 'Monaco', 'Courier New', monospace;
            font-size: {self._font_size}px;
            white-space: pre;
        }}
        .md-body :not(pre) > code {{
            background-color: {code_bg};
            color: {code_fg};
            padding: 0.15em 0.35em;
            border-radius: 4px;
            font-family: 'Consolas', 'Monaco', 'Courier New', monospace;
            font-size: 0.92em;
        }}
        .md-body img {{ max-width: 100%; height: auto; }}
        .md-body table {{
            border-collapse: collapse;
            width: 100%;
            margin: 1em 0;
        }}
        .md-body th, .md-body td {{
            border: 1px solid {table_border};
            padding: 0.5em 0.8em;
            text-align: left;
        }}
        .md-body tbody tr:nth-child(even) {{ background-color: {table_zebra}; }}
        .md-body ul, .md-body ol {{ padding-left: 1.6em; margin: 0.8em 0; }}
        .md-body hr {{ border: none; border-top: 1px solid {border}; margin: 2em 0; }}
        .md-body input[type="checkbox"] {{ margin-right: 0.4em; }}
        /* Pygments 行内高亮样式（随主题自适应代码块背景） */
        {pygments_style}
        """

    @staticmethod
    def _read_file(file_path: str) -> str:
        """读取 Markdown 文件，自动检测编码（与 TxtRenderer 一致）。

        优先用 chardet 探测，失败时按常见中文/英文编码逐一尝试，最后用
        latin-1 兜底（errors="replace"），保证任何文件都能读出文本而不崩溃。
        """
        path = Path(file_path)
        encodings = ["utf-8", "gbk", "gb2312", "gb18030", "big5", "latin-1"]

        raw: Optional[bytes] = None
        try:
            import chardet

            with open(path, "rb") as f:
                raw = f.read()
            result = chardet.detect(raw)
            if result and result.get("encoding"):
                detected = result["encoding"]
                if detected not in encodings:
                    encodings.insert(0, detected)
                else:
                    encodings.remove(detected)
                    encodings.insert(0, detected)
        except Exception:
            raw = None

        if raw is not None:
            for encoding in encodings:
                try:
                    return raw.decode(encoding)
                except (UnicodeDecodeError, LookupError):
                    continue
            return raw.decode("latin-1", errors="replace")

        for encoding in encodings:
            try:
                with open(path, "r", encoding=encoding) as f:
                    return f.read()
            except (UnicodeDecodeError, LookupError):
                continue

        with open(path, "r", encoding="latin-1", errors="replace") as f:
            return f.read()
