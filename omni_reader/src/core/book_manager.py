"""OmniReader Lite - 书籍打开/格式识别

负责识别文件格式、计算哈希、提取元数据，以及 MOBI/AZW3 到 EPUB 的转换调度。
"""

import os
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Optional

from src.constants import SUPPORTED_FORMATS
from src.utils.crypto_utils import compute_file_hash
from src.utils.path_utils import get_books_dir


@dataclass
class Book:
    """书籍数据结构。"""
    book_id: str           # file_hash[:16]
    file_path: str
    file_hash: str
    format: str            # "pdf"|"epub"|"mobi"|"azw3"|"txt"
    title: str
    author: str
    page_count: int
    metadata: dict


@dataclass
class ReadingProgress:
    """阅读进度数据结构。"""
    book_id: str
    current_page: int
    scroll_position: float  # 0.0-1.0
    current_chapter: str
    updated_at: str         # ISO 8601 UTC


@dataclass
class Bookmark:
    """书签数据结构。"""
    bookmark_id: str   # UUID4
    book_id: str
    name: str
    page: int
    position: float
    created_at: str


@dataclass
class Annotation:
    """批注数据结构。

    几何以归一化四元组 ``rect``（相对裁边内容区 ``[0,1]``）表示；
    ``annotation_type`` 仅取 ``"underline"``（划线）或 ``"highlight"``（高亮），
    ``comment`` 已降级为可选附属字段（非独立类型）。
    """
    annotation_id: str     # UUID4
    book_id: str
    annotation_type: str   # "underline"|"highlight"
    page: int
    rect: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    selected_text: str = ""
    highlight_color: str = "yellow"
    comment: str = ""
    created_at: str = ""


@dataclass
class SearchResult:
    """搜索结果数据结构。"""
    page: int
    position: float
    context_before: str   # ~40字
    context_after: str    # ~40字
    matched_text: str


@dataclass
class TocItem:
    """目录项数据结构。"""
    title: str
    page: int          # 页码（PDF）或章节索引（EPUB/TXT）
    level: int         # 层级深度
    children: list      # list[TocItem]


def identify_format(file_path: str | Path) -> str:
    """根据文件扩展名识别书籍格式。

    Args:
        file_path: 文件路径

    Returns:
        格式标识字符串（如 "pdf", "epub" 等）

    Raises:
        ValueError: 不支持的文件格式
    """
    ext = Path(file_path).suffix.lower()
    fmt = SUPPORTED_FORMATS.get(ext)
    if fmt is None:
        raise ValueError(
            f"不支持的文件格式: {ext}。"
            f"支持的格式: {', '.join(SUPPORTED_FORMATS.keys())}"
        )
    return fmt


def extract_metadata(book: Book) -> dict:
    """提取书籍元数据。

    根据 book.format 调用相应的提取逻辑。

    Args:
        book: Book 数据对象

    Returns:
        元数据字典
    """
    metadata: dict = {}
    fmt = book.format
    file_path = book.file_path

    if fmt == "pdf":
        metadata = _extract_pdf_metadata(file_path)
    elif fmt == "epub":
        metadata = _extract_epub_metadata(file_path)
    elif fmt in ("mobi", "azw3"):
        metadata = _extract_mobi_metadata(file_path)
    elif fmt == "txt":
        metadata = _extract_txt_metadata(file_path)
    elif fmt == "md":
        metadata = _extract_md_metadata(file_path)

    return metadata


def _extract_pdf_metadata(file_path: str) -> dict:
    """提取 PDF 元数据。"""
    try:
        import fitz
        doc = fitz.open(file_path)
        meta = doc.metadata or {}
        metadata = {
            "title": meta.get("title", "") or Path(file_path).stem,
            "author": meta.get("author", ""),
            "subject": meta.get("subject", ""),
            "creator": meta.get("creator", ""),
            "producer": meta.get("producer", ""),
            "page_count": doc.page_count,
        }
        doc.close()
        return metadata
    except Exception:
        return {"title": Path(file_path).stem, "author": "", "page_count": 0}


def _extract_epub_metadata(file_path: str) -> dict:
    """提取 EPUB 元数据。"""
    try:
        import ebooklib
        from ebooklib import epub
        book = epub.read_epub(file_path)
        metadata = {
            "title": book.get_metadata("DC", "title"),
            "author": book.get_metadata("DC", "creator"),
            "language": book.get_metadata("DC", "language"),
            "publisher": book.get_metadata("DC", "publisher"),
        }
        # 提取实际值
        result: dict = {}
        for key, val in metadata.items():
            if val and len(val) > 0:
                result[key] = val[0][0] if val[0] else ""
            else:
                result[key] = ""
        if not result.get("title"):
            result["title"] = Path(file_path).stem
        return result
    except Exception:
        return {"title": Path(file_path).stem, "author": ""}


def _extract_mobi_metadata(file_path: str) -> dict:
    """提取 MOBI/AZW3 元数据（读 EXTH，修缺陷 D-1）。

    转换失败时（保留原格式）仍可为书库提供正确书名/作者，
    不再退化为"仅文件名 + 空作者"。

    Args:
        file_path: 源文件路径

    Returns:
        含 title / author 的字典；解析失败时 title 回退为文件名
    """
    from src.core.mobi_converter import extract_metadata as mobi_extract_metadata

    try:
        meta = mobi_extract_metadata(file_path)
    except Exception:
        meta = {}
    return {
        "title": meta.get("title", "") or Path(file_path).stem,
        "author": meta.get("author", ""),
    }


def _extract_txt_metadata(file_path: str) -> dict:
    """提取 TXT 元数据（仅文件名）。"""
    return {"title": Path(file_path).stem, "author": ""}


def _extract_md_metadata(file_path: str) -> dict:
    """提取 Markdown 元数据（仅文件名，语言留空）。"""
    return {"title": Path(file_path).stem, "author": "", "language": ""}


def open_book(file_path: str | Path) -> Book:
    """打开一本书：识别格式、计算哈希、提取元数据。

    对于 MOBI/AZW3 格式，先尝试转换为 EPUB。

    Args:
        file_path: 文件路径

    Returns:
        Book 数据对象

    Raises:
        FileNotFoundError: 文件不存在
        ValueError: 不支持的格式
    """
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"文件不存在: {file_path}")

    fmt = identify_format(path)
    file_hash = compute_file_hash(path)
    book_id = file_hash[:16]

    # MOBI/AZW3 → 可渲染格式转换（分层：内嵌 mobi 库优先，回退 calibre）
    # 转换若失败（如 DRM、文件损坏）会抛出异常，交由上层 UI 提示真实原因
    # （缺陷 D-4：原先静默 except 导致只显示"不支持"而无原因）。
    actual_path = str(path)
    actual_fmt = fmt
    if fmt in ("mobi", "azw3"):
        from src.core.converter import convert_mobi_to_readable

        converted_path, converted_fmt = convert_mobi_to_readable(
            str(path), file_hash=file_hash
        )
        actual_path = converted_path
        actual_fmt = converted_fmt

    # 创建 Book 对象
    book = Book(
        book_id=book_id,
        file_path=actual_path,
        file_hash=file_hash,
        format=actual_fmt,
        title="",
        author="",
        page_count=0,
        metadata={},
    )

    # 提取元数据
    meta = extract_metadata(book)
    book.title = meta.get("title", "") or path.stem
    book.author = meta.get("author", "")
    book.page_count = meta.get("page_count", 0)
    book.metadata = meta

    return book
