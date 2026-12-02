"""OmniReader Lite - 阅读进度读写

进度数据存储在 userdata/books/{book_id}.json 的 progress 字段中。
写入采用原子写入（临时文件 + rename）保证数据完整性。
"""

import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from src.core.book_manager import ReadingProgress
from src.utils.path_utils import get_books_dir


def _get_book_file(book_id: str) -> Path:
    """获取书籍数据文件路径。

    Args:
        book_id: 书籍 ID（哈希前 16 位）

    Returns:
        JSON 文件路径
    """
    return get_books_dir() / f"{book_id}.json"


def _read_book_data(book_id: str) -> dict:
    """读取书籍 JSON 数据。

    如果文件不存在，返回默认空数据结构。

    Args:
        book_id: 书籍 ID

    Returns:
        书籍数据字典
    """
    file_path = _get_book_file(book_id)
    if not file_path.exists():
        return {
            "book": {},
            "progress": None,
            "bookmarks": [],
            "annotations": [],
        }
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {
            "book": {},
            "progress": None,
            "bookmarks": [],
            "annotations": [],
        }


def _write_book_data(book_id: str, data: dict) -> None:
    """原子写入书籍 JSON 数据。

    使用临时文件 + rename 确保写入完整性。

    Args:
        book_id: 书籍 ID
        data: 完整的书籍数据字典
    """
    file_path = _get_book_file(book_id)
    dir_path = file_path.parent
    dir_path.mkdir(parents=True, exist_ok=True)

    # 原子写入：先写临时文件，再 rename
    fd = None
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(
            dir=str(dir_path), suffix=".tmp", prefix="omni_"
        )
        with open(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        # Windows 下 rename 需要先关闭 fd
        # tempfile.mkstemp 返回的 fd 已在 with 中关闭
        Path(tmp_path).replace(file_path)
    except Exception:
        if tmp_path and Path(tmp_path).exists():
            Path(tmp_path).unlink(missing_ok=True)
        raise


def load_progress(book_id: str) -> Optional[ReadingProgress]:
    """加载阅读进度。

    Args:
        book_id: 书籍 ID

    Returns:
        ReadingProgress 对象，如果无进度记录则返回 None
    """
    data = _read_book_data(book_id)
    progress_data = data.get("progress")
    if progress_data is None:
        return None
    return ReadingProgress(
        book_id=book_id,
        current_page=progress_data.get("current_page", 0),
        scroll_position=progress_data.get("scroll_position", 0.0),
        current_chapter=progress_data.get("current_chapter", ""),
        updated_at=progress_data.get("updated_at", ""),
    )


def save_progress(progress: ReadingProgress) -> None:
    """保存阅读进度。

    自动更新 updated_at 时间戳。

    Args:
        progress: ReadingProgress 对象
    """
    progress.updated_at = datetime.now(timezone.utc).isoformat()
    data = _read_book_data(progress.book_id)
    data["progress"] = {
        "current_page": progress.current_page,
        "scroll_position": progress.scroll_position,
        "current_chapter": progress.current_chapter,
        "updated_at": progress.updated_at,
    }
    _write_book_data(progress.book_id, data)


def delete_progress(book_id: str) -> None:
    """删除阅读进度。

    Args:
        book_id: 书籍 ID
    """
    data = _read_book_data(book_id)
    data["progress"] = None
    _write_book_data(book_id, data)
