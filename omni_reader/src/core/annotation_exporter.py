"""OmniReader Lite - 标注导出（Markdown / JSON）

设计依据：`docs/annotation_design.md` §6.3 / §10.3。

职责：
- 把某本书的标注列表渲染为 Markdown 文本或 JSON 结构；
- 落盘到系统文档库（``QStandardPaths.DocumentsLocation``），
  文件名 ``{书名}_标注.md`` / ``{书名}_标注.json``（书名做非法字符 sanitize）；
- 写入采用「临时文件 + 原子 rename」，与 ``progress_store._write_book_data`` 一致。

Qt 依赖仅限 ``QStandardPaths``（用于解析默认导出目录），因此本模块可直接单测：
传入显式 ``dest_dir`` 时完全不触碰 Qt。
"""

import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Sequence

from PyQt6.QtCore import QStandardPaths

from src.core.book_manager import Annotation, Book


# 标注类型 -> 中文标签（设计 §3.1：仅 underline / highlight）
TYPE_LABELS: dict[str, str] = {
    "underline": "划线",
    "highlight": "高亮",
}

# Windows/POSIX 文件名非法字符（设计 §11 风险 6：书名 sanitize）
_ILLEGAL_FILENAME_CHARS: str = '\\/:*?"<>|'

# sanitize 后文件名主体的最大长度（避免超长路径）
_MAX_TITLE_LEN: int = 80

# 书名为空或全为非法字符时的兜底名
_FALLBACK_TITLE: str = "未命名书籍"

# 导出文件名后缀（不含扩展名）
_FILENAME_SUFFIX: str = "_标注"


# ============================================================
# 内部工具
# ============================================================

def sanitize_filename(title: str) -> str:
    """把书名清洗为可用于文件名的安全字符串。

    处理：非法字符 ``\\ / : * ? " < > |`` 与控制字符替换为 ``_``；
    折叠首尾空白；去掉 Windows 不允许的结尾点/空格；截断到 80 字符；
    结果为空时返回 ``"未命名书籍"``。

    Args:
        title: 原始书名。

    Returns:
        可安全用于文件名的字符串（非空）。
    """
    raw = (title or "").strip()
    cleaned_chars: list[str] = []
    for ch in raw:
        if ch in _ILLEGAL_FILENAME_CHARS or ord(ch) < 32:
            cleaned_chars.append("_")
        else:
            cleaned_chars.append(ch)
    cleaned = "".join(cleaned_chars).strip()
    # Windows 下文件名不能以点或空格结尾
    cleaned = cleaned.rstrip(" .")
    if len(cleaned) > _MAX_TITLE_LEN:
        cleaned = cleaned[:_MAX_TITLE_LEN].rstrip(" .")
    # 仅剩下划线/空白视为无效
    if not cleaned or not cleaned.strip("_ "):
        return _FALLBACK_TITLE
    return cleaned


def _book_title(book: Optional[Book]) -> str:
    """安全取书名（book 为 None 或标题为空时兜底）。"""
    title = (getattr(book, "title", "") or "").strip()
    return title or _FALLBACK_TITLE


def _page_of(annotation: Annotation) -> int:
    """安全取 0-indexed 页码（异常数据兜底为 0）。"""
    try:
        return int(getattr(annotation, "page", 0) or 0)
    except (TypeError, ValueError):
        return 0


def _type_label(annotation_type: str) -> str:
    """标注类型 -> 中文标签（未知类型回退为「标注」）。"""
    return TYPE_LABELS.get(annotation_type or "", "标注")


def _rect_list(annotation: Annotation) -> list[float]:
    """把 rect 四元组规整为 JSON 可序列化的 float 列表。"""
    rect = getattr(annotation, "rect", None) or (0.0, 0.0, 0.0, 0.0)
    values: list[float] = []
    for i in range(4):
        try:
            values.append(float(rect[i]))
        except (TypeError, ValueError, IndexError):
            values.append(0.0)
    return values


def _sorted_annotations(
    annotations: Sequence[Annotation],
) -> list[Annotation]:
    """按「页码 → 创建时间」稳定排序，保证导出内容可复现。"""
    return sorted(
        list(annotations or []),
        key=lambda a: (_page_of(a), str(getattr(a, "created_at", "") or "")),
    )


def _default_dest_dir() -> Path:
    """默认导出目录：系统文档库（设计 §6.3）。

    ``QStandardPaths`` 返回空串时（极少数无桌面环境）回退到当前工作目录。
    """
    location = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.DocumentsLocation
    )
    if not location:
        return Path.cwd()
    return Path(location)


def _atomic_write_text(file_path: Path, text: str) -> None:
    """原子写入文本文件（临时文件 + rename）。

    与 ``progress_store._write_book_data`` 同一模式：先写同目录临时文件，
    再 ``Path.replace`` 覆盖目标，避免写入中断留下半截文件。

    Args:
        file_path: 目标文件路径。
        text: 要写入的完整文本。
    """
    dir_path = file_path.parent
    dir_path.mkdir(parents=True, exist_ok=True)

    fd = None
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(
            dir=str(dir_path), suffix=".tmp", prefix="omni_export_"
        )
        with open(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        # Windows 下 rename 需要先关闭 fd（with 退出时已关闭）
        Path(tmp_path).replace(file_path)
    except Exception:
        if tmp_path and Path(tmp_path).exists():
            Path(tmp_path).unlink(missing_ok=True)
        raise


def _resolve_dest_path(
    book: Optional[Book],
    dest_dir: Optional[Path],
    extension: str,
) -> Path:
    """拼出导出目标完整路径 ``{dir}/{sanitize(书名)}_标注.{ext}``。"""
    directory = Path(dest_dir) if dest_dir is not None else _default_dest_dir()
    safe_title = sanitize_filename(_book_title(book))
    return directory / f"{safe_title}{_FILENAME_SUFFIX}.{extension}"


# ============================================================
# 内容构建
# ============================================================

def build_markdown(
    book: Optional[Book],
    annotations: Sequence[Annotation],
) -> str:
    """构建标注的 Markdown 文本。

    结构：书名标题行 + 概要，随后每条标注一个区块，含页码（1-indexed）、
    类型标签（划线/高亮）与非空 ``comment``。``selected_text`` 可空，
    非空时作为引用块附带输出（设计 §1.7：不强制）。

    Args:
        book: Book 对象（可为 None，标题走兜底）。
        annotations: Annotation 列表。

    Returns:
        Markdown 文本（以换行结尾）。
    """
    title = _book_title(book)
    author = (getattr(book, "author", "") or "").strip()
    items = _sorted_annotations(annotations)

    lines: list[str] = [f"# {title} — 标注", ""]
    if author:
        lines.append(f"- 作者：{author}")
    lines.append(f"- 标注数：{len(items)}")
    lines.append("")

    if not items:
        lines.append("_（本书暂无标注）_")
        return "\n".join(lines) + "\n"

    for index, ann in enumerate(items, start=1):
        page_no = _page_of(ann) + 1
        label = _type_label(getattr(ann, "annotation_type", ""))
        lines.append("---")
        lines.append("")
        lines.append(f"## {index}. 第 {page_no} 页 · {label}")
        lines.append("")

        selected_text = (getattr(ann, "selected_text", "") or "").strip()
        if selected_text:
            for text_line in selected_text.splitlines():
                lines.append(f"> {text_line}")
            lines.append("")

        comment = (getattr(ann, "comment", "") or "").strip()
        if comment:
            comment_lines = comment.splitlines()
            lines.append(f"**笔记：** {comment_lines[0]}")
            for extra in comment_lines[1:]:
                lines.append(extra)
            lines.append("")

    # 去掉结尾多余空行，统一以单个换行收尾
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines) + "\n"


def build_json(
    book: Optional[Book],
    annotations: Sequence[Annotation],
) -> dict:
    """构建标注的 JSON 结构（完整字段，非仅笔记）。

    Args:
        book: Book 对象（可为 None）。
        annotations: Annotation 列表。

    Returns:
        形如 ``{"book": {...}, "exported_at": iso, "annotation_count": n,
        "annotations": [ {...}, ... ]}`` 的字典；每条标注含
        ``annotation_id / book_id / annotation_type / page / rect /
        selected_text / highlight_color / comment / created_at``。
    """
    items = _sorted_annotations(annotations)
    ann_dicts: list[dict] = []
    for ann in items:
        ann_dicts.append({
            "annotation_id": getattr(ann, "annotation_id", "") or "",
            "book_id": getattr(ann, "book_id", "") or "",
            "annotation_type": getattr(ann, "annotation_type", "") or "",
            "page": _page_of(ann),
            "rect": _rect_list(ann),
            "selected_text": getattr(ann, "selected_text", "") or "",
            "highlight_color": getattr(ann, "highlight_color", "") or "",
            "comment": getattr(ann, "comment", "") or "",
            "created_at": getattr(ann, "created_at", "") or "",
        })

    return {
        "book": {
            "book_id": getattr(book, "book_id", "") or "",
            "title": _book_title(book),
            "author": (getattr(book, "author", "") or ""),
            "format": (getattr(book, "format", "") or ""),
        },
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "annotation_count": len(ann_dicts),
        "annotations": ann_dicts,
    }


# ============================================================
# 落盘导出
# ============================================================

def export_markdown(
    book: Optional[Book],
    annotations: Sequence[Annotation],
    dest_dir: Optional[Path] = None,
) -> Path:
    """导出标注为 Markdown 文件。

    Args:
        book: Book 对象。
        annotations: Annotation 列表。
        dest_dir: 目标目录；``None`` 时使用系统文档库。

    Returns:
        写入成功的文件路径。

    Raises:
        OSError: 目录不可创建或无写权限时抛出。
    """
    file_path = _resolve_dest_path(book, dest_dir, "md")
    _atomic_write_text(file_path, build_markdown(book, annotations))
    return file_path


def export_json(
    book: Optional[Book],
    annotations: Sequence[Annotation],
    dest_dir: Optional[Path] = None,
) -> Path:
    """导出标注为 JSON 文件。

    Args:
        book: Book 对象。
        annotations: Annotation 列表。
        dest_dir: 目标目录；``None`` 时使用系统文档库。

    Returns:
        写入成功的文件路径。

    Raises:
        OSError: 目录不可创建或无写权限时抛出。
    """
    file_path = _resolve_dest_path(book, dest_dir, "json")
    payload = build_json(book, annotations)
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    _atomic_write_text(file_path, text)
    return file_path
