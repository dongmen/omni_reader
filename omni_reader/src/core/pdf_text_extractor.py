"""PDF 文字层抽取与流式重排 HTML 构建（P0/P1）。

本模块刻意不依赖 Qt，可在无 GUI 环境下单测。核心流程：

1. :func:`has_text_layer` 判断全书是否存在可提取的文字层（扫描版返回 False）；
2. :func:`extract_pdf_blocks` 逐页读取 ``page.get_text("dict")``，保留每个文本行的
   字号与 bbox，同时收集正文插图（type==1 图片块）及其 bbox；
3. :func:`build_reflow_elements` 把文本行与图片块放进同一队列按页面坐标排序，
   识别 h2/h3、合并段落、跨页插入 ``<hr>``，输出带图片占位符的完整 HTML，
   由渲染器把占位符替换为本地 file:/// 图片地址。
4. :func:`build_reflow_html` 是 P0 纯文字包装（不产出 img），保持既有行为不变。

HTML 直接交给 ``QTextBrowser.setHtml()``，因此所有文本在输出前均经 ``html.escape``；
图片占位符在 escape 之后插入，不会被转义破坏。
"""

from __future__ import annotations

import html
import statistics
from typing import Any, Optional

from src.constants import THEME_DARK, THEME_LIGHT, THEME_SEPIA

# 句末标点：出现这些字符时下一行强制另起段落。
_SENTENCE_END = "。！？?!:：;；"

# 极小的装饰性图片（分隔线、项目符号等）不进入正文流，避免满屏碎片图。
_MIN_IMAGE_DIMENSION = 8

_NO_TEXT_NOTICE = (
    '<div class="pdf-reflow-notice">'
    "该 PDF 没有可提取的文字层（扫描版），暂时无法进行文字流式重排。"
    "OCR 识别将在后续版本支持，当前请切回原版分页阅读。"
    "</div>"
)

# 图片占位符：%%OMNI_IMG_0%%；只含 % 与字母数字，html.escape 不会改动它。
_IMAGE_TOKEN_PREFIX = "%%OMNI_IMG_"
_IMAGE_TOKEN_SUFFIX = "%%"


def _median(values: list[float]) -> float:
    """返回中位数；空列表返回 0。"""
    return float(statistics.median(values)) if values else 0.0


def _line_bbox(raw: dict[str, Any], fallback: tuple[float, ...]) -> tuple[float, ...]:
    """安全读取 line/span 的 bbox，异常时退回上层 bbox。"""
    value = raw.get("bbox")
    if isinstance(value, (list, tuple)) and len(value) >= 4:
        try:
            return tuple(float(v) for v in value[:4])
        except (TypeError, ValueError):
            pass
    return fallback


def has_text_layer(doc: Any) -> bool:
    """判断 PDF 全书是否有可提取的文字层。

    判据：全书 ``get_text("text")`` 去除所有空白字符后，总字符数不少于
    ``max(20, page_count * 10)``。纯扫描版（每页无文字）会被判为 False。
    """
    try:
        page_count = int(doc.page_count)
    except Exception:
        return False

    total = 0
    threshold = max(20, page_count * 10)
    for page_index in range(page_count):
        text = doc[page_index].get_text("text") or ""
        total += len("".join(text.split()))
        if total >= threshold:
            return True
    return False


def extract_pdf_blocks(doc: Any) -> list[dict[str, Any]]:
    """抽取 PDF 文本行与正文插图，保留页面坐标供图文混排。

    只处理 ``type == 0`` 的文本块与 ``type == 1`` 的图片块。文本块内每行把
    全部 span 的文本拼接起来，跳过空白行；每条记录（含块内 ``lines``）都带
    ``kind="text"``。图片块产出独立条目，字段为 ``page/kind/image/ext/
    width/height/bbox``。宽或高小于 :data:`_MIN_IMAGE_DIMENSION` 的图片视为
    装饰性元素跳过。

    Returns:
        文本块 ``[{"page": int, "kind": "text", "text": str, "size": float,
        "bbox": tuple, "lines": [...]}, ...]`` 与图片条目混合列表；
        ``page`` 为 0-indexed。
    """
    blocks: list[dict[str, Any]] = []
    try:
        page_count = int(doc.page_count)
    except Exception:
        return blocks

    for page_index in range(page_count):
        page = doc[page_index]
        raw_blocks = (page.get_text("dict") or {}).get("blocks", [])
        for raw_block in raw_blocks:
            block_type = raw_block.get("type")
            block_bbox = _line_bbox(raw_block, (0.0, 0.0, 0.0, 0.0))

            # P1：正文插图（扫描页整页图由 has_text_layer 判定后不走此路径）。
            if block_type == 1:
                try:
                    width = int(raw_block.get("width", 0))
                    height = int(raw_block.get("height", 0))
                except (TypeError, ValueError):
                    continue
                if width < _MIN_IMAGE_DIMENSION or height < _MIN_IMAGE_DIMENSION:
                    continue
                image = raw_block.get("image")
                if not image:
                    continue
                ext = str(raw_block.get("ext") or "png")
                blocks.append(
                    {
                        "page": page_index,
                        "kind": "image",
                        "image": image,
                        "ext": ext,
                        "width": width,
                        "height": height,
                        "bbox": block_bbox,
                    }
                )
                continue

            if block_type != 0:
                continue

            lines: list[dict[str, Any]] = []
            for raw_line in raw_block.get("lines", []):
                text = "".join(
                    span.get("text", "") for span in raw_line.get("spans", [])
                )
                if not text.strip():
                    continue
                sizes = [
                    float(span.get("size", 0.0))
                    for span in raw_line.get("spans", [])
                    if span.get("size")
                ]
                lines.append(
                    {
                        "kind": "text",
                        "text": text,
                        "size": _median(sizes),
                        "bbox": _line_bbox(raw_line, block_bbox),
                    }
                )
            if not lines:
                continue

            blocks.append(
                {
                    "page": page_index,
                    "kind": "text",
                    "text": "\n".join(line["text"] for line in lines),
                    "size": _median([line["size"] for line in lines]),
                    "bbox": block_bbox,
                    "lines": lines,
                }
            )
    return blocks


def _heading_tag(size: float, median_size: float) -> str:
    """按字号与全书字号中位数的比例判定标题级别。"""
    if median_size <= 0:
        return "p"
    if size >= median_size * 1.5:
        return "h2"
    if size >= median_size * 1.25:
        return "h3"
    return "p"


def _ends_sentence(text: str) -> bool:
    """上一行是否以句末标点结束。"""
    stripped = text.rstrip()
    return bool(stripped) and stripped[-1] in _SENTENCE_END


def _join_lines(previous: str, current: str) -> str:
    """合并相邻行：中文直接拼接，英文片段之间补空格。"""
    left = previous.rstrip()
    right = current.lstrip()
    if not left:
        return right
    if not right:
        return left
    if (
        left[-1].isascii()
        and left[-1].isalnum()
        and right[0].isascii()
        and right[0].isalnum()
    ):
        return left + " " + right
    return left + right


def _theme_colors(theme: str) -> tuple[str, str, str]:
    """返回 (背景色, 前景色, 分隔线颜色)，风格对齐 MarkdownRenderer。"""
    if theme == THEME_DARK:
        return "#1e1e1e", "#d4d4d4", "#3a3a3a"
    if theme == THEME_SEPIA:
        return "#f5f0e1", "#5b4636", "#d8c8a8"
    return "#ffffff", "#1f2328", "#d0d7de"


def _build_css(theme: str, font_family: str, font_size: int) -> str:
    """构建重排正文 CSS（light / dark / sepia 三套主题）。"""
    bg, fg, border = _theme_colors(theme)
    base_font = f"{int(font_size)}px"
    return f"""
        body.pdf-reflow-body {{
            background-color: {bg};
            color: {fg};
            font-family: '{font_family}', sans-serif;
            font-size: {base_font};
            line-height: 1.8;
            margin: 1em auto;
            padding: 0 2em;
            max-width: 100%;
        }}
        .pdf-reflow-body h2, .pdf-reflow-body h3 {{
            color: {fg};
            font-weight: 600;
            line-height: 1.35;
            margin: 1.4em 0 0.6em;
        }}
        .pdf-reflow-body h2 {{ font-size: {int(font_size) * 1.55:.0f}px; }}
        .pdf-reflow-body h3 {{ font-size: {int(font_size) * 1.3:.0f}px; }}
        .pdf-reflow-body p {{ margin: 0.8em 0; }}
        .pdf-reflow-body hr {{
            border: none;
            border-top: 1px solid {border};
            margin: 2em 0;
        }}
        .pdf-reflow-body img {{
            max-width: 100%;
            height: auto;
            display: block;
            margin: 1em auto;
        }}
        .pdf-reflow-figure {{
            text-align: center;
            margin: 1.2em 0;
        }}
        .pdf-reflow-notice {{
            margin: 3em auto;
            padding: 1em 1.5em;
            max-width: 40em;
            border: 1px solid {border};
            border-radius: 6px;
            text-align: center;
            line-height: 1.8;
        }}
        """


def wrap_reflow_html(
    body_html: str, font_family: str, font_size: int, theme: str
) -> str:
    """把正文片段包成带主题 CSS 的完整 HTML 文档。"""
    return (
        "<html><head><meta charset=\"utf-8\" /><style>"
        + _build_css(theme, font_family, font_size)
        + "</style></head><body class=\"pdf-reflow-body\">"
        + body_html
        + "</body></html>"
    )


def build_error_html(
    message: str, font_family: str, font_size: int, theme: str
) -> str:
    """加载失败时的友好提示 HTML（仍然套用主题配色）。"""
    notice = (
        '<div class="pdf-reflow-notice">PDF 文字重排加载失败：'
        + html.escape(str(message))
        + "</div>"
    )
    return wrap_reflow_html(notice, font_family, font_size, theme)


def _render_elements(elements: list[tuple[str, str]]) -> list[str]:
    """把内部元素渲染为 HTML 片段；img 的占位符不经过 escape。"""
    parts: list[str] = []
    for tag, text in elements:
        if tag == "hr":
            parts.append("<hr>")
        elif tag == "img":
            parts.append(
                '<div class="pdf-reflow-figure"><img src="'
                + text
                + '" alt="插图"></div>'
            )
        else:
            parts.append(f"<{tag}>{html.escape(text)}</{tag}>")
    return parts


def _build_reflow_content(
    doc: Any,
    font_family: str,
    font_size: int,
    theme: str,
    *,
    include_images: bool,
) -> tuple[str, list[tuple[str, bytes, str]]]:
    """图文混排核心逻辑。

    Args:
        include_images: False 时完全忽略图片块（P0 纯文字行为）。

    Returns:
        ``(html_with_placeholders, images)``；``images`` 元素为
        ``(token, image_bytes, ext)``。
    """
    if not has_text_layer(doc):
        return wrap_reflow_html(_NO_TEXT_NOTICE, font_family, font_size, theme), []

    blocks = extract_pdf_blocks(doc)
    queue: list[dict[str, Any]] = []
    for block in blocks:
        if block.get("kind") == "image":
            if include_images:
                queue.append(
                    {
                        "kind": "image",
                        "page": block["page"],
                        "bbox": block["bbox"],
                        "image": block["image"],
                        "ext": block["ext"],
                    }
                )
            continue
        for line in block.get("lines", []):
            queue.append(
                {
                    "kind": "text",
                    "page": block["page"],
                    "text": line["text"],
                    "size": line["size"],
                    "bbox": line["bbox"],
                }
            )
    if not queue:
        return wrap_reflow_html(_NO_TEXT_NOTICE, font_family, font_size, theme), []

    # 文本行与图片按页面坐标统一排序，保证插图落在正确文字之间。
    queue.sort(key=lambda item: (item["page"], item["bbox"][1], item["bbox"][0]))
    median_size = _median(
        [item["size"] for item in queue if item["kind"] == "text"]
    )

    elements: list[tuple[str, str]] = []
    images: list[tuple[str, bytes, str]] = []
    buffer: list[dict[str, Any]] = []
    last_page: Optional[int] = None

    def flush() -> None:
        if not buffer:
            return
        text = ""
        for item in buffer:
            text = _join_lines(text, item["text"])
        elements.append(("p", text))
        buffer.clear()

    for item in queue:
        # 跨页：强制分段并插入横线（页间分隔）。
        if last_page is not None and item["page"] != last_page:
            flush()
            if not elements or elements[-1][0] != "hr":
                elements.append(("hr", ""))

        if item["kind"] == "image":
            # 图片独占段落：先结束当前段落，再插入插图。
            flush()
            token = f"{_IMAGE_TOKEN_PREFIX}{len(images)}{_IMAGE_TOKEN_SUFFIX}"
            elements.append(("img", token))
            images.append((token, item["image"], item["ext"]))
            last_page = item["page"]
            continue

        tag = _heading_tag(item["size"], median_size)
        if tag != "p":
            # 标题独占一行，不与前后正文合并。
            flush()
            elements.append((tag, item["text"].strip()))
            last_page = item["page"]
            continue

        if buffer:
            previous = buffer[-1]
            gap = item["bbox"][1] - previous["bbox"][3]
            prev_h = previous["bbox"][3] - previous["bbox"][1]
            cur_h = item["bbox"][3] - item["bbox"][1]
            line_height = max(prev_h, cur_h, median_size * 1.2)
            if gap >= line_height * 0.6 or _ends_sentence(previous["text"]):
                flush()

        buffer.append(item)
        last_page = item["page"]

    flush()
    return wrap_reflow_html("\n".join(_render_elements(elements)), font_family, font_size, theme), images


def build_reflow_elements(
    doc: Any,
    file_path: str,
    font_family: str,
    font_size: int,
    theme: str,
) -> tuple[str, list[tuple[str, bytes, str]]]:
    """构建带图片占位符的完整 HTML 与图片清单。

    ``file_path`` 由渲染器传入，保留在接口中以便未来做图片去重/缓存；当前
    占位符在单次文档内编号，不依赖文件路径。
    """
    _ = file_path  # 接口对称保留；当前实现不需要源文件路径。
    return _build_reflow_content(
        doc, font_family, font_size, theme, include_images=True
    )


def build_reflow_html(
    doc: Any, font_family: str, font_size: int, theme: str
) -> str:
    """P0 纯文字包装：行为与图片功能加入前完全一致，不产出 ``<img>``。"""
    html_with_tokens, _ = _build_reflow_content(
        doc, font_family, font_size, theme, include_images=False
    )
    return html_with_tokens
