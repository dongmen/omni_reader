"""OmniReader Lite - 文件哈希计算工具

使用 SHA-256 计算文件哈希，大文件分块读取避免内存溢出。
"""

import hashlib
from pathlib import Path


def compute_file_hash(file_path: str | Path) -> str:
    """计算文件的 SHA-256 哈希值，返回前 16 位。

    采用分块读取（8KB），避免大文件导致内存溢出。

    Args:
        file_path: 文件路径

    Returns:
        SHA-256 哈希值的前 16 个字符
    """
    sha256 = hashlib.sha256()
    block_size = 8192  # 8KB 分块
    path = Path(file_path)

    with open(path, "rb") as f:
        while True:
            block = f.read(block_size)
            if not block:
                break
            sha256.update(block)

    return sha256.hexdigest()[:16]
