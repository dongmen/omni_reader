"""OmniReader Lite - 阅读历史记录存储

存储最近阅读的书籍列表（最多10本）。
数据保存在 userdata/history.json 中。
"""

import json
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from src.utils.path_utils import get_userdata_dir

MAX_HISTORY_ITEMS: int = 10
HISTORY_FILE: str = "history.json"


@dataclass
class HistoryEntry:
    """阅读历史条目。"""
    file_path: str
    title: str
    author: str
    format: str
    book_id: str
    last_page: int
    last_opened: str  # ISO 8601 UTC


def _get_history_path() -> Path:
    """获取历史文件路径。"""
    return get_userdata_dir() / HISTORY_FILE


def load_history() -> list[HistoryEntry]:
    """加载阅读历史。

    Returns:
        历史条目列表，按最近打开时间降序排列
    """
    path = _get_history_path()
    if not path.exists():
        return []

    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        entries = []
        for item in data:
            entries.append(HistoryEntry(
                file_path=item.get("file_path", ""),
                title=item.get("title", ""),
                author=item.get("author", ""),
                format=item.get("format", ""),
                book_id=item.get("book_id", ""),
                last_page=item.get("last_page", 0),
                last_opened=item.get("last_opened", ""),
            ))
        return entries
    except Exception:
        return []


def save_history(entries: list[HistoryEntry]) -> None:
    """保存阅读历史。

    Args:
        entries: 历史条目列表
    """
    path = _get_history_path()
    path.parent.mkdir(parents=True, exist_ok=True)

    # 只保留最近 MAX_HISTORY_ITEMS 条
    entries = entries[:MAX_HISTORY_ITEMS]

    data = [asdict(e) for e in entries]

    # 原子写入
    tmp_path = path.with_suffix(".tmp")
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        tmp_path.replace(path)
    except Exception:
        pass


def add_to_history(
    file_path: str,
    title: str,
    author: str,
    fmt: str,
    book_id: str,
    last_page: int = 0,
) -> list[HistoryEntry]:
    """添加一条阅读历史（或更新已有条目）。

    如果同一文件已存在，更新其信息并移到最前面。
    列表保持最多 MAX_HISTORY_ITEMS 条。

    Args:
        file_path: 文件路径
        title: 书名
        author: 作者
        fmt: 格式
        book_id: 书籍ID
        last_page: 最后阅读页

    Returns:
        更新后的历史列表
    """
    entries = load_history()

    # 移除同一文件路径的旧条目
    entries = [e for e in entries if e.file_path != file_path]

    # 在最前面添加新条目
    new_entry = HistoryEntry(
        file_path=file_path,
        title=title,
        author=author,
        format=fmt,
        book_id=book_id,
        last_page=last_page,
        last_opened=datetime.now(timezone.utc).isoformat(),
    )
    entries.insert(0, new_entry)

    # 限制数量
    entries = entries[:MAX_HISTORY_ITEMS]

    save_history(entries)
    return entries


def update_history_page(file_path: str, last_page: int) -> None:
    """更新某本书的最后阅读页。

    Args:
        file_path: 文件路径
        last_page: 最后阅读页
    """
    entries = load_history()
    for entry in entries:
        if entry.file_path == file_path:
            entry.last_page = last_page
            entry.last_opened = datetime.now(timezone.utc).isoformat()
            break
    save_history(entries)


def remove_from_history(file_path: str) -> list[HistoryEntry]:
    """从历史中移除指定文件。

    Args:
        file_path: 文件路径

    Returns:
        更新后的历史列表
    """
    entries = load_history()
    entries = [e for e in entries if e.file_path != file_path]
    save_history(entries)
    return entries
