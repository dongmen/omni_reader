"""T04 标注功能单测 — 坐标换算 / 叠加层 / 面板同步 / 回归

覆盖点（来自任务要求第 2、3、5、6 项）：
- 坐标数学：``_normalized_for`` 夹紧越界；``_scene_coords_for`` 可逆；
  ``_page_at_scene_y`` 按 ``_page_layouts`` 返回正确页码；
- 叠加层 ``AnnotationOverlay``：underline->QGraphicsLineItem、highlight->QGraphicsRectItem、
  正确 z 值；remove/clear/rebuild；末端按钮单例（show/hide）；
- 面板同步 ``AnnotationPanel`` + 伪 reader_view（真实存储）：emit
  annotation_added/annotation_removed 触发 refresh，列表随存储更新；
- 回归：overlay.rebuild([]) 为空时是 no-op 且不抛异常（不破坏既有场景/遮罩）。

沿用既有测试风格：每个模块一个 session 级 qapp，offscreen 下构造 ReaderView，
手动设置 ``_render_width`` / ``_page_layouts`` 直接验证坐标数学，无需真实渲染 PDF。
"""

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

# 必须在 import PyQt6 之前设置离屏平台
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402
from PyQt6.QtCore import QObject, QPointF, pyqtSignal  # noqa: E402
from PyQt6.QtWidgets import (  # noqa: E402
    QApplication,
    QGraphicsLineItem,
    QGraphicsProxyWidget,
    QGraphicsRectItem,
)

from src.core.book_manager import Annotation, Book  # noqa: E402
from src.ui.reader_view import ReaderView  # noqa: E402
from src.ui.annotation_overlay import AnnotationOverlay  # noqa: E402
from src.ui.annotation_panel import AnnotationPanel  # noqa: E402
from src.core.annotation_store import (  # noqa: E402
    save_annotation,
    delete_annotation,
    load_annotations,
)


@pytest.fixture(scope="session")
def qapp():
    """整个测试会话只创建一个 QApplication（Qt 要求进程内唯一）。"""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


# 伪 reader_view：暴露真实 pyqtSignal 与 _book/_annotation_overlay，
# 用于验证 AnnotationPanel 的信号连接与整表刷新（真实存储支撑）。
class _FakeReaderView(QObject):
    annotation_added = pyqtSignal(object)
    annotation_removed = pyqtSignal(str)

    def __init__(self, book):
        super().__init__()
        self._book = book
        self._annotation_overlay = MagicMock()


def _book(book_id="panelbook", title="P"):
    return Book(
        book_id=book_id,
        file_path="dummy.pdf",
        file_hash="h",
        format="pdf",
        title=title,
        author="",
        page_count=10,
        metadata={},
    )


def _ann(**kw):
    base = dict(
        annotation_id="a1",
        book_id="b",
        annotation_type="underline",
        page=0,
        rect=(0.25, 0.4, 0.75, 0.9),
    )
    base.update(kw)
    return Annotation(**base)


def _make_rv(page_layouts, render_width):
    """构造 offscreen ReaderView 并直接注入坐标换算所需的布局/渲染宽。"""
    rv = ReaderView()
    rv._page_layouts = list(page_layouts)
    rv._render_width = render_width
    return rv


def test_annotation_tool_default_color_decoupled(qapp):
    """划线默认黑色、高亮默认黄色，且切换工具时颜色复位（方向 A）。"""
    rv = ReaderView()
    # 初始默认应为划线 + 黑色
    assert rv._annotation_tool == "underline"
    assert rv._annotation_color == "black"
    # 切到高亮 -> 颜色复位为黄
    rv.set_annotation_tool("highlight")
    assert rv._annotation_tool == "highlight"
    assert rv._annotation_color == "yellow"
    # 手动改色后再切回划线 -> 复位为黑（不残留黄）
    rv.set_annotation_color("red")
    assert rv._annotation_color == "red"
    rv.set_annotation_tool("underline")
    assert rv._annotation_color == "black"


# ============================================================
# 2. 坐标数学
# ============================================================
class TestAnnotationCoordinateMath:
    def test_normalized_for_clamps_out_of_range(self, qapp):
        rv = _make_rv([{"y": 100, "height": 200}], 1000)
        # 正越界
        nx, ny = rv._normalized_for(QPointF(1500, 500), 0)
        assert nx == 1.0 and ny == 1.0
        # 负越界
        nx2, ny2 = rv._normalized_for(QPointF(-500, -50), 0)
        assert nx2 == 0.0 and ny2 == 0.0

    def test_normalized_for_in_range(self, qapp):
        rv = _make_rv([{"y": 100, "height": 200}], 1000)
        # x=250/1000=0.25；y=(200-100)/200=0.5
        nx, ny = rv._normalized_for(QPointF(250, 200), 0)
        assert abs(nx - 0.25) < 1e-9
        assert abs(ny - 0.5) < 1e-9

    def test_scene_coords_for_inverts_normalized(self, qapp):
        rv = _make_rv([{"y": 0, "height": 1000}], 800)
        rect = (0.25, 0.4, 0.75, 0.9)
        x0, y0, x1, y1 = rv._scene_coords_for(rect, 0)
        assert abs(x0 - 200.0) < 1e-6
        assert abs(y0 - 400.0) < 1e-6
        assert abs(x1 - 600.0) < 1e-6
        assert abs(y1 - 900.0) < 1e-6
        # 逆变换应回到原归一化坐标（容差内）
        n0 = rv._normalized_for(QPointF(x0, y0), 0)
        n1 = rv._normalized_for(QPointF(x1, y1), 0)
        assert abs(n0[0] - 0.25) < 1e-6 and abs(n0[1] - 0.4) < 1e-6
        assert abs(n1[0] - 0.75) < 1e-6 and abs(n1[1] - 0.9) < 1e-6

    def test_scene_coords_for_respects_page_offset(self, qapp):
        rv = _make_rv(
            [{"y": 0, "height": 500}, {"y": 504, "height": 500}], 800
        )
        x0, y0, x1, y1 = rv._scene_coords_for((0.0, 0.0, 1.0, 1.0), 1)
        # 第 1 页顶 = 504
        assert abs(x0 - 0.0) < 1e-6
        assert abs(y0 - 504.0) < 1e-6
        assert abs(x1 - 800.0) < 1e-6
        assert abs(y1 - 1004.0) < 1e-6

    def test_page_at_scene_y(self, qapp):
        layouts = [
            {"y": 0, "height": 500},
            {"y": 504, "height": 500},
            {"y": 1008, "height": 500},
        ]
        rv = _make_rv(layouts, 800)
        assert rv._page_at_scene_y(0) == 0
        assert rv._page_at_scene_y(10) == 0
        assert rv._page_at_scene_y(600) == 1
        assert rv._page_at_scene_y(1200) == 2

    def test_page_at_scene_y_empty_layouts_returns_zero(self, qapp):
        rv = _make_rv([], 800)
        assert rv._page_at_scene_y(123) == 0


# ============================================================
# 3. 叠加层 AnnotationOverlay
# ============================================================
class TestAnnotationOverlay:
    def test_add_underline_creates_line_item_at_right_z(self, qapp):
        rv = _make_rv([{"y": 0, "height": 1000}], 800)
        ov = AnnotationOverlay(rv)
        ov.add(_ann(annotation_id="u1", annotation_type="underline"))
        lines = [
            it for it in rv._graphics_scene.items()
            if isinstance(it, QGraphicsLineItem)
        ]
        assert len(lines) == 1
        assert lines[0].zValue() == AnnotationOverlay.ITEM_Z
        # 坐标应与 _scene_coords_for 一致
        ln = lines[0].line()
        assert (ln.x1(), ln.y1(), ln.x2(), ln.y2()) == (200.0, 400.0, 600.0, 900.0)

    def test_add_highlight_creates_rect_item_at_right_z(self, qapp):
        rv = _make_rv([{"y": 0, "height": 1000}], 800)
        ov = AnnotationOverlay(rv)
        ov.add(_ann(annotation_id="h1", annotation_type="highlight"))
        rects = [
            it for it in rv._graphics_scene.items()
            if isinstance(it, QGraphicsRectItem)
        ]
        assert len(rects) == 1
        assert rects[0].zValue() == AnnotationOverlay.ITEM_Z
        r = rects[0].rect()
        assert (r.x(), r.y(), r.width(), r.height()) == (200.0, 400.0, 400.0, 500.0)

    def test_remove_clears_item(self, qapp):
        rv = _make_rv([{"y": 0, "height": 1000}], 800)
        ov = AnnotationOverlay(rv)
        ov.add(_ann(annotation_id="u1"))
        assert len(ov._items) == 1
        ov.remove("u1")
        assert len(ov._items) == 0
        assert not any(
            isinstance(it, (QGraphicsLineItem, QGraphicsRectItem))
            for it in rv._graphics_scene.items()
        )

    def test_clear_removes_all(self, qapp):
        rv = _make_rv([{"y": 0, "height": 1000}], 800)
        ov = AnnotationOverlay(rv)
        ov.add(_ann(annotation_id="u1", annotation_type="underline"))
        ov.add(_ann(annotation_id="h1", annotation_type="highlight"))
        assert len(ov._items) == 2
        ov.clear()
        assert len(ov._items) == 0
        assert not any(
            isinstance(it, (QGraphicsLineItem, QGraphicsRectItem))
            for it in rv._graphics_scene.items()
        )

    def test_rebuild_clears_then_readds(self, qapp):
        rv = _make_rv([{"y": 0, "height": 1000}], 800)
        ov = AnnotationOverlay(rv)
        ov.add(_ann(annotation_id="old"))
        new = [
            _ann(annotation_id="h2", annotation_type="highlight"),
            _ann(annotation_id="u2", annotation_type="underline"),
        ]
        ov.rebuild(new)
        assert set(ov._items.keys()) == {"h2", "u2"}
        lines = [
            it for it in rv._graphics_scene.items()
            if isinstance(it, QGraphicsLineItem)
        ]
        rects = [
            it for it in rv._graphics_scene.items()
            if isinstance(it, QGraphicsRectItem)
        ]
        assert len(lines) == 1 and len(rects) == 1

    def test_show_end_button_single_instance(self, qapp):
        rv = _make_rv([{"y": 0, "height": 1000}], 800)
        ov = AnnotationOverlay(rv)
        ov.show_end_button(_ann(annotation_id="u1"))
        proxies = [
            it for it in rv._graphics_scene.items()
            if isinstance(it, QGraphicsProxyWidget)
        ]
        assert len(proxies) == 1
        assert ov._active_button is not None
        # 第二次调用应替换旧按钮，仍保持唯一实例
        ov.show_end_button(_ann(annotation_id="u2"))
        proxies2 = [
            it for it in rv._graphics_scene.items()
            if isinstance(it, QGraphicsProxyWidget)
        ]
        assert len(proxies2) == 1
        assert ov._active_button_ann_id == "u2"

    def test_hide_end_button_removes_proxy(self, qapp):
        rv = _make_rv([{"y": 0, "height": 1000}], 800)
        ov = AnnotationOverlay(rv)
        ov.show_end_button(_ann(annotation_id="u1"))
        assert ov._active_button is not None
        ov.hide_end_button()
        assert ov._active_button is None
        proxies = [
            it for it in rv._graphics_scene.items()
            if isinstance(it, QGraphicsProxyWidget)
        ]
        assert len(proxies) == 0


# ============================================================
# 5. 面板同步（真实存储支撑）
# ============================================================
@pytest.fixture
def panel_books_tmp(tmp_path, monkeypatch):
    """把存储目录重定向到临时目录（与 store 测试一致）。"""
    monkeypatch.setattr("src.utils.path_utils.BOOKS_DIR", tmp_path)
    monkeypatch.setattr("src.constants.BOOKS_DIR", tmp_path)
    return tmp_path


class TestAnnotationPanelSync:
    def test_emit_added_and_removed_refreshes_list(self, qapp, panel_books_tmp):
        book = _book(book_id="panelbook", title="P")
        # 预置一条标注
        ann1 = Annotation(
            annotation_id="id1", book_id="panelbook",
            annotation_type="highlight", page=0,
            rect=(0.0, 0.0, 1.0, 1.0), comment="first",
        )
        save_annotation(ann1)

        fake = _FakeReaderView(book)
        panel = AnnotationPanel()
        panel.attach_reader_view(fake)

        # 初始刷新
        panel.refresh()
        assert panel._table.rowCount() == 1

        # 新增标注 -> emit annotation_added -> 列表增长
        ann2 = Annotation(
            annotation_id="id2", book_id="panelbook",
            annotation_type="underline", page=1,
            rect=(0.0, 0.0, 1.0, 1.0), comment="second",
        )
        save_annotation(ann2)
        fake.annotation_added.emit(ann2)
        assert panel._table.rowCount() == 2

        # 删除标注 -> emit annotation_removed -> 列表缩减
        delete_annotation("id1", "panelbook")
        fake.annotation_removed.emit("id1")
        assert panel._table.rowCount() == 1
        assert panel._annotations[0].annotation_id == "id2"

    def test_signal_not_connected_when_reader_view_none(self, qapp, panel_books_tmp):
        # 构造时不传 reader_view：annotation_added 不应被连接（避免误刷新）
        panel = AnnotationPanel()
        assert panel._reader_view is None
        # 无异常即可
        panel.refresh()


# ============================================================
# 6. 回归：rebuild([]) 为空时是 no-op，不破坏既有场景
# ============================================================
class TestAnnotationRegression:
    def test_overlay_rebuild_empty_is_noop_and_safe(self, qapp):
        rv = _make_rv([{"y": 0, "height": 1000}], 800)
        ov = AnnotationOverlay(rv)
        ov.add(_ann(annotation_id="u1"))
        assert len(ov._items) == 1
        # 空列表重建：清空且不抛异常
        ov.rebuild([])
        assert len(ov._items) == 0
        assert not any(
            isinstance(it, (QGraphicsLineItem, QGraphicsRectItem))
            for it in rv._graphics_scene.items()
        )
        # 再次空重建仍为 no-op
        ov.rebuild([])
        assert len(ov._items) == 0

    def test_overlay_rebuild_empty_after_many_items_safe(self, qapp):
        rv = _make_rv([{"y": 0, "height": 1000}], 800)
        ov = AnnotationOverlay(rv)
        for i in range(5):
            ov.add(_ann(
                annotation_id=f"x{i}",
                annotation_type="highlight" if i % 2 else "underline",
            ))
        assert len(ov._items) == 5
        ov.rebuild([])
        assert len(ov._items) == 0
