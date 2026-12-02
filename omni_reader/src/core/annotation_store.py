"""OmniReader Lite - 书签/批注/高亮存储

所有数据存储在 userdata/books/{book_id}.json 中。
写入采用原子写入（临时文件 + rename）保证数据完整性。
"""

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from src.core.book_manager import Bookmark, Annotation
from src.core.progress_store import _read_book_data, _write_book_data


# ============================================================
# 书签操作
# ============================================================

def load_bookmarks(book_id: str) -> list[Bookmark]:
    """加载书签列表。

    Args:
        book_id: 书籍 ID

    Returns:
        Bookmark 对象列表
    """
    data = _read_book_data(book_id)
    bookmarks = []
    for bm_data in data.get("bookmarks", []):
        bookmarks.append(Bookmark(
            bookmark_id=bm_data.get("bookmark_id", ""),
            book_id=book_id,
            name=bm_data.get("name", ""),
            page=bm_data.get("page", 0),
            position=bm_data.get("position", 0.0),
            created_at=bm_data.get("created_at", ""),
        ))
    return bookmarks


def save_bookmark(bookmark: Bookmark) -> None:
    """保存一个书签。

    如果 bookmark_id 已存在则更新，否则新增。

    Args:
        bookmark: Bookmark 对象
    """
    if not bookmark.bookmark_id:
        bookmark.bookmark_id = str(uuid.uuid4())
    if not bookmark.created_at:
        bookmark.created_at = datetime.now(timezone.utc).isoformat()

    data = _read_book_data(bookmark.book_id)
    bookmarks = data.get("bookmarks", [])

    # 查找是否已存在
    found = False
    for i, bm in enumerate(bookmarks):
        if bm.get("bookmark_id") == bookmark.bookmark_id:
            bookmarks[i] = {
                "bookmark_id": bookmark.bookmark_id,
                "name": bookmark.name,
                "page": bookmark.page,
                "position": bookmark.position,
                "created_at": bookmark.created_at,
            }
            found = True
            break

    if not found:
        bookmarks.append({
            "bookmark_id": bookmark.bookmark_id,
            "name": bookmark.name,
            "page": bookmark.page,
            "position": bookmark.position,
            "created_at": bookmark.created_at,
        })

    data["bookmarks"] = bookmarks
    _write_book_data(bookmark.book_id, data)


def delete_bookmark(bookmark_id: str, book_id: str) -> None:
    """删除一个书签。

    Args:
        bookmark_id: 书签 ID
        book_id: 书籍 ID
    """
    data = _read_book_data(book_id)
    bookmarks = data.get("bookmarks", [])
    data["bookmarks"] = [
        bm for bm in bookmarks if bm.get("bookmark_id") != bookmark_id
    ]
    _write_book_data(book_id, data)


# ============================================================
# 批注操作
# ============================================================

def load_annotations(book_id: str) -> list[Annotation]:
    """加载批注列表。

    Args:
        book_id: 书籍 ID

    Returns:
        Annotation 对象列表
    """
    data = _read_book_data(book_id)
    annotations = []
    for ann_data in data.get("annotations", []):
        annotations.append(Annotation(
            annotation_id=ann_data.get("annotation_id", ""),
            book_id=book_id,
            annotation_type=ann_data.get("annotation_type", "highlight"),
            page=ann_data.get("page", 0),
            rect=ann_data.get("rect", (0.0, 0.0, 0.0, 0.0)),
            selected_text=ann_data.get("selected_text", ""),
            highlight_color=ann_data.get("highlight_color", ""),
            comment=ann_data.get("comment", ""),
            created_at=ann_data.get("created_at", ""),
        ))
    return annotations


def save_annotation(annotation: Annotation) -> None:
    """保存一个批注。

    如果 annotation_id 已存在则更新，否则新增。

    Args:
        annotation: Annotation 对象
    """
    if not annotation.annotation_id:
        annotation.annotation_id = str(uuid.uuid4())
    if not annotation.created_at:
        annotation.created_at = datetime.now(timezone.utc).isoformat()

    data = _read_book_data(annotation.book_id)
    annotations = data.get("annotations", [])

    ann_dict = {
        "annotation_id": annotation.annotation_id,
        "annotation_type": annotation.annotation_type,
        "page": annotation.page,
        "rect": annotation.rect,
        "selected_text": annotation.selected_text,
        "highlight_color": annotation.highlight_color,
        "comment": annotation.comment,
        "created_at": annotation.created_at,
    }

    # 查找是否已存在
    found = False
    for i, ann in enumerate(annotations):
        if ann.get("annotation_id") == annotation.annotation_id:
            annotations[i] = ann_dict
            found = True
            break

    if not found:
        annotations.append(ann_dict)

    data["annotations"] = annotations
    _write_book_data(annotation.book_id, data)


def delete_annotation(annotation_id: str, book_id: str) -> None:
    """删除一个批注。

    Args:
        annotation_id: 批注 ID
        book_id: 书籍 ID
    """
    data = _read_book_data(book_id)
    annotations = data.get("annotations", [])
    data["annotations"] = [
        ann for ann in annotations if ann.get("annotation_id") != annotation_id
    ]
    _write_book_data(book_id, data)


def update_annotation(
    annotation_id: str,
    book_id: str,
    **kwargs,
) -> None:
    """更新批注的部分字段。

    Args:
        annotation_id: 批注 ID
        book_id: 书籍 ID
        **kwargs: 要更新的字段和值
    """
    data = _read_book_data(book_id)
    annotations = data.get("annotations", [])

    for i, ann in enumerate(annotations):
        if ann.get("annotation_id") == annotation_id:
            for key, value in kwargs.items():
                if key in (
                    "annotation_type", "page", "rect",
                    "selected_text", "highlight_color", "comment",
                ):
                    annotations[i][key] = value
            break

    data["annotations"] = annotations
    _write_book_data(book_id, data)
