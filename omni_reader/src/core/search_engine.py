"""OmniReader Lite - 全文搜索

支持 PDF（pymupdf 搜索）和 EPUB/TXT（全文匹配）。
"""

from typing import Optional

from src.core.book_manager import Book, SearchResult


def search(
    book: Book,
    renderer,
    keyword: str,
) -> list[SearchResult]:
    """在书籍中全文搜索关键词。

    根据书籍格式选择不同的搜索策略：
    - PDF：使用 pymupdf 的 page.search_for() 逐页搜索
    - EPUB/TXT：全文匹配 + 提取上下文

    Args:
        book: Book 数据对象
        renderer: 对应的渲染器实例
        keyword: 搜索关键词

    Returns:
        SearchResult 列表
    """
    if not keyword or not keyword.strip():
        return []

    keyword = keyword.strip()

    if book.format == "pdf":
        return _search_pdf(book, renderer, keyword)
    elif book.format in ("epub", "txt"):
        return _search_text(book, renderer, keyword)
    else:
        return []


def _search_pdf(
    book: Book,
    renderer,
    keyword: str,
) -> list[SearchResult]:
    """PDF 全文搜索，使用 pymupdf 内置搜索。"""
    results: list[SearchResult] = []

    try:
        import fitz
        doc = fitz.open(book.file_path)
        page_count = doc.page_count

        for page_num in range(page_count):
            page = doc[page_num]
            text_instances = page.search_for(keyword)

            if text_instances:
                # 获取页面完整文本
                page_text = page.get_text("text")
                keyword_lower = keyword.lower()
                text_lower = page_text.lower()

                # 在页面文本中查找所有匹配位置
                start = 0
                while True:
                    idx = text_lower.find(keyword_lower, start)
                    if idx == -1:
                        break

                    # 提取前后 40 字上下文
                    ctx_before = page_text[max(0, idx - 40):idx]
                    ctx_after = page_text[idx + len(keyword):idx + len(keyword) + 40]
                    matched = page_text[idx:idx + len(keyword)]

                    # 计算相对位置（0.0-1.0）
                    position = idx / max(len(page_text), 1)

                    results.append(SearchResult(
                        page=page_num,
                        position=position,
                        context_before=ctx_before,
                        context_after=ctx_after,
                        matched_text=matched,
                    ))

                    start = idx + 1

        doc.close()
    except Exception:
        pass

    return results


def _search_text(
    book: Book,
    renderer,
    keyword: str,
) -> list[SearchResult]:
    """EPUB/TXT 全文搜索，逐章节/页匹配。"""
    results: list[SearchResult] = []

    try:
        page_count = renderer.get_page_count()

        for page_num in range(page_count):
            page_text = renderer.get_page_text(page_num)
            if not page_text:
                continue

            keyword_lower = keyword.lower()
            text_lower = page_text.lower()

            start = 0
            while True:
                idx = text_lower.find(keyword_lower, start)
                if idx == -1:
                    break

                # 提取前后 40 字上下文
                ctx_before = page_text[max(0, idx - 40):idx]
                ctx_after = page_text[idx + len(keyword):idx + len(keyword) + 40]
                matched = page_text[idx:idx + len(keyword)]

                # 计算相对位置
                position = idx / max(len(page_text), 1)

                results.append(SearchResult(
                    page=page_num,
                    position=position,
                    context_before=ctx_before,
                    context_after=ctx_after,
                    matched_text=matched,
                ))

                start = idx + 1

    except Exception:
        pass

    return results
