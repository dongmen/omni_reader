"""OmniReader Lite - 渲染器抽象基类

所有渲染器必须实现此基类定义的统一接口。
"""

from abc import ABC, abstractmethod
from typing import Optional

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QPixmap

from src.core.book_manager import TocItem


class BaseRenderer(QObject):
    """渲染器抽象基类。

    定义了所有格式渲染器必须实现的统一接口。
    子类必须实现所有抽象方法。

    Signals:
        page_rendered(int): 页面渲染完成时发出，参数为页码
        crop_completed(): 裁边计算完成时发出（仅 PDF）
    """

    # 信号定义
    page_rendered = pyqtSignal(int)
    crop_completed = pyqtSignal()

    def __init__(self, parent: Optional[QObject] = None) -> None:
        """初始化渲染器。

        Args:
            parent: 父 QObject
        """
        super().__init__(parent)

    @abstractmethod
    def load(self, file_path: str) -> None:
        """加载文件。

        Args:
            file_path: 文件路径
        """
        ...

    @abstractmethod
    def get_page_count(self) -> int:
        """获取页/章节数。

        Returns:
            页数或章节数
        """
        ...

    @abstractmethod
    def render_page(self, page: int, width: int) -> QPixmap:
        """渲染指定页面为 QPixmap。

        Args:
            page: 页码（0-indexed）
            width: 渲染目标宽度（像素）

        Returns:
            渲染后的 QPixmap
        """
        ...

    @abstractmethod
    def get_toc(self) -> list[TocItem]:
        """获取目录树。

        Returns:
            TocItem 列表（树形结构）
        """
        ...

    @abstractmethod
    def get_page_text(self, page: int) -> str:
        """获取指定页面的纯文本。

        Args:
            page: 页码（0-indexed）

        Returns:
            页面纯文本内容
        """
        ...

    @abstractmethod
    def jump_to_position(self, position: float) -> int:
        """跳转到指定位置。

        Args:
            position: 位置（0.0-1.0，表示相对进度）

        Returns:
            目标页码
        """
        ...

    @abstractmethod
    def close(self) -> None:
        """释放资源。"""
        ...
