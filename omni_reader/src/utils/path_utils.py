"""OmniReader Lite - 便携路径计算工具

所有路径计算都基于应用所在目录，绝不使用系统目录。
"""

import sys
from pathlib import Path

from src.constants import APP_DIR, USERDATA_DIR, BOOKS_DIR, CACHE_DIR


def get_app_dir() -> Path:
    """获取应用根目录（便携模式）。

    打包后取可执行文件所在目录，开发时取项目根目录。
    绝对不使用 os.path.expanduser("~")、APPDATA、LOCALAPPDATA。
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    else:
        return Path(__file__).parent.parent.parent


def get_userdata_dir() -> Path:
    """获取用户数据目录，并确保目录存在。"""
    USERDATA_DIR.mkdir(parents=True, exist_ok=True)
    return USERDATA_DIR


def get_books_dir() -> Path:
    """获取书籍元数据目录，并确保目录存在。"""
    BOOKS_DIR.mkdir(parents=True, exist_ok=True)
    return BOOKS_DIR


def get_cache_dir() -> Path:
    """获取缓存目录，并确保目录存在。"""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CACHE_DIR
