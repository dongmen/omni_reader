"""OmniReader Lite - 标注叠加层

在 QGraphicsScene 中管理划线（QGraphicsLineItem）/ 高亮
（QGraphicsRectItem）图元，以及锚定在标注末端的单例浮动按钮
（QGraphicsProxyWidget 内嵌 QPushButton）。
"""

from typing import Optional, Union

from PyQt6.QtGui import QColor, QPen
from PyQt6.QtWidgets import (
    QGraphicsLineItem,
    QGraphicsRectItem,
    QGraphicsProxyWidget,
    QPushButton,
)

from src.constants import HIGHLIGHT_COLORS


class AnnotationOverlay:
    """标注图元叠加层管理器。

    持有 ``annotation_id -> 场景图元`` 的映射，以及唯一一个末端浮动按钮
    （单例）。所有图元均加入 ``reader_view`` 的 QGraphicsScene。
    """

    # 标注图元 z 值（低于底部半行遮罩 1000，高于页面 pixmap）
    ITEM_Z = 500
    # 末端浮动按钮 z 值（低于遮罩 1000，高于标注图元 500）
    BUTTON_Z = 900

    def __init__(self, reader_view) -> None:
        self._reader_view = reader_view
        self._items: dict[str, Union[QGraphicsLineItem, QGraphicsRectItem]] = {}
        self._active_button: Optional[QGraphicsProxyWidget] = None
        self._active_button_ann_id: Optional[str] = None

    # ----------------------------------------------------------
    # 图元管理
    # ----------------------------------------------------------
    def add(self, ann) -> None:
        """将一条标注渲染为场景图元（划线=线段，高亮=矩形底色）。"""
        x0, y0, x1, y1 = self._reader_view._scene_coords_for(ann.rect, ann.page)
        color_hex = HIGHLIGHT_COLORS.get(
            ann.highlight_color, HIGHLIGHT_COLORS["yellow"]
        )
        qcolor = QColor(color_hex)

        if ann.annotation_type == "underline":
            item = QGraphicsLineItem(x0, y0, x1, y1)
            item.setPen(QPen(qcolor, 3))
        else:  # highlight
            bx = min(x0, x1)
            by = min(y0, y1)
            bw = abs(x1 - x0)
            bh = abs(y1 - y0)
            item = QGraphicsRectItem(bx, by, bw, bh)
            fill = QColor(qcolor)
            fill.setAlpha(120)
            item.setBrush(fill)
            item.setPen(QPen(qcolor, 1.5))

        item.setZValue(self.ITEM_Z)
        item.setData(0, ann.annotation_id)
        self._reader_view._graphics_scene.addItem(item)
        self._items[ann.annotation_id] = item

    def remove(self, annotation_id: str) -> None:
        """移除某条标注图元。

        若其正是当前末端按钮所绑定的标注，则一并移除按钮。
        """
        item = self._items.pop(annotation_id, None)
        if item is not None:
            try:
                self._reader_view._graphics_scene.removeItem(item)
            except Exception:
                pass
        if self._active_button_ann_id == annotation_id:
            self.hide_end_button()

    def clear(self) -> None:
        """清空所有标注图元与末端按钮。"""
        for item in list(self._items.values()):
            try:
                self._reader_view._graphics_scene.removeItem(item)
            except Exception:
                pass
        self._items.clear()
        self.hide_end_button()

    def rebuild(self, annotations) -> None:
        """清空并依据标注列表重建全部图元（缩放/裁边/resize 后调用）。"""
        self.clear()
        for ann in annotations:
            self.add(ann)

    # ----------------------------------------------------------
    # 末端浮动按钮（单例）
    # ----------------------------------------------------------
    def show_end_button(self, ann) -> None:
        """在标注末端（scene 坐标 (x1,y1)）放置唯一一个浮动按钮。

        若已存在旧按钮，先移除，保证单例。
        """
        if self._active_button is not None:
            self.hide_end_button()

        x0, y0, x1, y1 = self._reader_view._scene_coords_for(ann.rect, ann.page)

        button = QPushButton("✎")
        button.setFixedSize(22, 22)
        button.setToolTip("添加/编辑笔记")
        button.clicked.connect(
            lambda checked=False, a=ann: self._reader_view._open_comment_dialog(a)
        )

        proxy = QGraphicsProxyWidget()
        proxy.setWidget(button)
        proxy.setZValue(self.BUTTON_Z)
        # 按钮中心锚定在标注末端点 (x1, y1)
        proxy.setPos(x1 - 11, y1 - 11)
        self._reader_view._graphics_scene.addItem(proxy)

        self._active_button = proxy
        self._active_button_ann_id = ann.annotation_id

    def hide_end_button(self) -> None:
        """移除末端浮动按钮（若存在）。"""
        if self._active_button is not None:
            try:
                self._reader_view._graphics_scene.removeItem(self._active_button)
            except Exception:
                pass
            self._active_button = None
        self._active_button_ann_id = None
