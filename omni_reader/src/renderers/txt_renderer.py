"""OmniReader Lite - TXT 渲染器

功能：
- 使用 chardet 自动检测编码
- QTextDocument 流式排版
- 虚拟分页（按窗口大小计算页数）
- 支持自定义字体和字号
"""

import math
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QObject, QSizeF, QRectF
from PyQt6.QtGui import (
    QPixmap, QImage, QTextDocument, QFont, QPageSize,
    QPainter, QColor,
)
from PyQt6.QtWidgets import QApplication

from src.constants import DEFAULT_FONT_FAMILY, DEFAULT_FONT_SIZE
from src.core.book_manager import TocItem
from src.renderers.base_renderer import BaseRenderer


class TxtRenderer(BaseRenderer):
    """TXT 渲染器。

    使用 QTextDocument 进行流式排版，支持虚拟分页。
    """

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._text: str = ""
        self._doc: Optional[QTextDocument] = None
        self._font_family: str = DEFAULT_FONT_FAMILY
        self._font_size: int = DEFAULT_FONT_SIZE
        self._page_count: int = 0
        self._view_width: int = 800
        self._view_height: int = 600
        self._file_path: str = ""
        self._paragraphs: list[str] = []

    def load(self, file_path: str) -> None:
        """加载 TXT 文件，自动检测编码。"""
        self._file_path = file_path
        self._text = self._read_file(file_path)
        self._paragraphs = self._text.split("\n")
        self._rebuild_document()

    def get_page_count(self) -> int:
        """返回虚拟页数。"""
        return self._page_count

    def render_page(self, page: int, width: int) -> QPixmap:
        """渲染指定页面为 QPixmap。"""
        if self._doc is None or page < 0 or page >= self._page_count:
            return QPixmap()

        self._view_width = width
        # 重新计算分页
        self._rebuild_document()

        if page >= self._page_count:
            page = self._page_count - 1

        # 获取页面尺寸
        page_size = self._doc.pageSize()
        pixmap = QPixmap(int(page_size.width()), int(page_size.height()))
        pixmap.fill(QColor(255, 255, 255))

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # 渲染指定页面
        self._doc.drawContents(painter, self._get_page_rect(page))
        painter.end()

        return pixmap

    def get_toc(self) -> list[TocItem]:
        """TXT 文件通常没有目录，尝试从章节标题提取。"""
        items: list[TocItem] = []
        chapter_patterns = [
            "第", "章", "节", "Chapter", "CHAPTER",
            "卷", "篇", "部",
        ]

        for i, para in enumerate(self._paragraphs):
            para = para.strip()
            if not para:
                continue

            # 检查是否是章节标题
            is_chapter = False
            for pattern in chapter_patterns:
                if pattern in para and len(para) < 50:
                    is_chapter = True
                    break

            if is_chapter:
                # 估算页码
                char_count = sum(len(p) for p in self._paragraphs[:i])
                chars_per_page = self._view_width * self._view_height / (self._font_size * self._font_size) * 2
                estimated_page = int(char_count / max(chars_per_page, 1))

                items.append(TocItem(
                    title=para,
                    page=max(0, estimated_page),
                    level=1,
                    children=[],
                ))

        return items

    def get_page_text(self, page: int) -> str:
        """获取页面纯文本。"""
        if self._doc is None or page < 0 or page >= self._page_count:
            return ""

        # 根据分页计算文本范围
        chars_per_page = self._estimate_chars_per_page()
        start = page * chars_per_page
        end = min(start + chars_per_page, len(self._text))
        return self._text[start:end]

    def jump_to_position(self, position: float) -> int:
        """根据相对位置跳转到页面。"""
        page = int(position * self._page_count)
        return max(0, min(page, self._page_count - 1))

    def close(self) -> None:
        """释放资源。"""
        self._doc = None
        self._text = ""
        self._paragraphs = []

    def set_font(self, family: str, size: int) -> None:
        """设置字体和字号。"""
        self._font_family = family
        self._font_size = size
        self._rebuild_document()

    def set_view_size(self, width: int, height: int) -> None:
        """设置视图大小，触发重排。"""
        self._view_width = width
        self._view_height = height
        self._rebuild_document()

    def _rebuild_document(self) -> None:
        """重建 QTextDocument 并计算分页。"""
        if not self._text:
            self._page_count = 1
            return

        self._doc = QTextDocument()
        self._doc.setDefaultFont(QFont(self._font_family, self._font_size))
        self._doc.setPageSize(QSizeF(self._view_width, self._view_height))
        self._doc.setDocumentMargin(20)

        # 将纯文本转为 HTML（保留段落）
        html_parts = []
        for para in self._paragraphs:
            para_escaped = para.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            if para.strip():
                html_parts.append(f"<p>{para_escaped}</p>")
            else:
                html_parts.append("<p><br/></p>")

        self._doc.setHtml("\n".join(html_parts))

        # 计算页数
        doc_height = self._doc.size().height()
        page_height = self._view_height
        self._page_count = max(1, math.ceil(doc_height / page_height))

    def _get_page_rect(self, page: int):
        """获取指定页面的渲染矩形区域。"""
        page_height = self._view_height
        y_offset = page * page_height
        return QRectF(0, y_offset, self._view_width, page_height)

    def _estimate_chars_per_page(self) -> int:
        """估算每页字符数。"""
        # 粗略估算：页面像素面积 / 单字符面积
        area = self._view_width * self._view_height
        char_area = self._font_size * self._font_size * 2  # 考虑行间距
        return max(1, int(area / max(char_area, 1)))

    @staticmethod
    def _read_file(file_path: str) -> str:
        """读取 TXT 文件，自动检测编码。"""
        path = Path(file_path)

        # 尝试常见编码
        encodings = ["utf-8", "gbk", "gb2312", "gb18030", "big5", "latin-1"]

        # 先用 chardet 检测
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

        for encoding in encodings:
            try:
                if raw is not None:
                    return raw.decode(encoding)
                else:
                    with open(path, "r", encoding=encoding) as f:
                        return f.read()
            except (UnicodeDecodeError, LookupError):
                continue

        # 最后用 latin-1 兜底
        if raw is not None:
            return raw.decode("latin-1", errors="replace")
        with open(path, "r", encoding="latin-1", errors="replace") as f:
            return f.read()
