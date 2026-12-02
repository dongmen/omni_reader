"""OmniReader Lite - 页面位图 LRU 缓存

基于 OrderedDict 实现 LRU 淘汰策略，最大容量 100MB。
"""

from collections import OrderedDict
from typing import Optional

from PyQt6.QtGui import QPixmap

from src.constants import CACHE_MAX_SIZE_MB


class ImageCache:
    """基于 LRU 策略的 QPixmap 缓存。

    使用 OrderedDict 实现 O(1) 的访问和淘汰。
    当缓存总大小超过阈值时，自动淘汰最久未使用的条目。
    """

    def __init__(self, max_size_mb: int = CACHE_MAX_SIZE_MB) -> None:
        """初始化缓存。

        Args:
            max_size_mb: 缓存最大容量（MB）
        """
        self._max_size_bytes: int = max_size_mb * 1024 * 1024
        self._current_size_bytes: int = 0
        self._cache: OrderedDict[str, QPixmap] = OrderedDict()

    def get(self, key: str) -> Optional[QPixmap]:
        """获取缓存中的 QPixmap。

        命中时将条目移到末尾（最近使用）。

        Args:
            key: 缓存键

        Returns:
            QPixmap 如果命中，否则 None
        """
        if key not in self._cache:
            return None
        # 移到末尾标记为最近使用
        self._cache.move_to_end(key)
        return self._cache[key]

    def put(self, key: str, pixmap: QPixmap) -> None:
        """将 QPixmap 放入缓存。

        如果键已存在，先移除旧条目再插入新条目。
        插入后检查容量并执行淘汰。

        Args:
            key: 缓存键
            pixmap: 要缓存的 QPixmap
        """
        if key in self._cache:
            old_pixmap = self._cache[key]
            self._current_size_bytes -= self._estimate_size(old_pixmap)
            del self._cache[key]

        pixmap_size = self._estimate_size(pixmap)
        self._cache[key] = pixmap
        self._current_size_bytes += pixmap_size

        # 淘汰超出容量的旧条目
        self._evict()

    def clear(self) -> None:
        """清空所有缓存。"""
        self._cache.clear()
        self._current_size_bytes = 0

    def evict(self) -> None:
        """手动触发淘汰。"""
        self._evict()

    def _evict(self) -> None:
        """淘汰最久未使用的条目，直到总大小在限制内。"""
        while self._current_size_bytes > self._max_size_bytes and self._cache:
            oldest_key, oldest_pixmap = self._cache.popitem(last=False)
            self._current_size_bytes -= self._estimate_size(oldest_pixmap)
            # 确保 size 不为负
            if self._current_size_bytes < 0:
                self._current_size_bytes = 0

    @staticmethod
    def _estimate_size(pixmap: QPixmap) -> int:
        """估算 QPixmap 占用的内存大小（字节）。

        按像素数 × 4 字节（RGBA）估算。

        Args:
            pixmap: QPixmap 对象

        Returns:
            估算的字节数
        """
        if pixmap.isNull():
            return 0
        return pixmap.width() * pixmap.height() * 4

    @property
    def size_mb(self) -> float:
        """当前缓存占用大小（MB）。"""
        return self._current_size_bytes / (1024 * 1024)

    @property
    def count(self) -> int:
        """当前缓存条目数。"""
        return len(self._cache)
