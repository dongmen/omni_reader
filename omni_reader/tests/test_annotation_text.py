"""T05 文本模式（EPUB/TXT）标注叠加层单测

覆盖点（来自任务要求）：
- 坐标数学：``_text_normalized_for`` 夹紧越界；归一化<->内容<->视口 round-trip；
  由内容 y 计算虚拟页码；
- 叠加层 add/remove/clear/rebuild（含临时存储目录）；
- 末端按钮单例（两次 show 只剩一个按钮控件）；
- 滚动同步：竖直滚动条值变化后，同一归一化 rect 投影到不同视口 y；
- 右键菜单动作：删除 -> 存储移除 + annotation_removed 发出；编辑/改色 -> 存储更新；
- 回归：offscreen 构造 ReaderView 不抛异常；文本模式 set_annotation_mode(True)
  激活叠加层无错误。

沿用既有风格：session 级 qapp + offscreen 平台；用真实 QTextBrowser / 真实
EpubRenderer（无需真实文件）构造文本模式上下文。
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
from PyQt6.QtCore import QPoint  # noqa: E402
from PyQt6.QtWidgets import (  # noqa: E402
    QApplication, QTextBrowser, QPushButton, QDialog,
)

from src.core.book_manager import Annotation, Book  # noqa: E402
from src.renderers.epub_renderer import EpubRenderer  # noqa: E402
from src.ui.text_annotation_layer import TextAnnotationLayer  # noqa: E402
from src.core.annotation_store import (  # noqa: E402
    save_annotation, load_annotations,
)
from src.ui.reader_view import ReaderView  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    """整个测试会话只创建一个 QApplication（Qt 要求进程内唯一）。"""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


@pytest.fixture
def tmp_books(tmp_path, monkeypatch):
    """把存储目录重定向到临时目录（与 store / panel 测试一致）。"""
    monkeypatch.setattr("src.utils.path_utils.BOOKS_DIR", tmp_path)
    monkeypatch.setattr("src.constants.BOOKS_DIR", tmp_path)
    return tmp_path


# ============================================================
# 测试辅助
# ============================================================
def _book(book_id="b", format="epub", title="T"):
    return Book(
        book_id=book_id, file_path=f"dummy.{format}",
        file_hash="h", format=format, title=title,
        author="", page_count=10, metadata={},
    )


def _ann(book_id="b", annotation_id="a", annotation_type="underline",
         rect=(0.2, 0.2, 0.8, 0.8), highlight_color="yellow", comment=""):
    return Annotation(
        annotation_id=annotation_id, book_id=book_id,
        annotation_type=annotation_type, page=0, rect=rect,
        selected_text="", highlight_color=highlight_color,
        comment=comment, created_at="",
    )


def _make_text_browser() -> QTextBrowser:
    """构造一个带长内容的真实 QTextBrowser（offscreen 下强制布局）。"""
    tb = QTextBrowser()
    # 足够长的内容，确保文档内容高度 > 视口高度（滚动条有范围）
    tb.setHtml(
        "".join(f"<p>{'行内容 ' * 20}</p>" for _ in range(120))
    )
    tb.resize(400, 300)
    vp = tb.viewport()
    if vp is not None:
        tb.document().setTextWidth(max(vp.width(), 1))
    tb.show()
    QApplication.processEvents()
    return tb


class _FakeReaderView:
    """坐标数学测试用的轻量伪 reader_view（不依赖真实 ReaderView）。"""

    def __init__(self, book, renderer):
        self._book = book
        self._renderer = renderer
        self._annotation_mode = True
        self._annotation_tool = "underline"
        self._annotation_color = "yellow"

    def _delete_annotation(self, aid):
        pass

    def _edit_annotation_comment(self, aid):
        pass

    def _change_annotation_color(self, aid, c):
        pass

    def _open_comment_dialog(self, ann):
        pass


def _make_text_rv(tmp_books) -> ReaderView:
    """构造真实 ReaderView 并置于文本模式（EpubRenderer，无需真实文件）。"""
    rv = ReaderView()
    book = _book(book_id="regbook", format="epub")
    rv._book = book
    rv._renderer = EpubRenderer()  # 无需加载文件即可用于叠加层判定
    rv._text_browser.setHtml(
        "".join(f"<p>{'行内容 ' * 20}</p>" for _ in range(120))
    )
    vp = rv._text_browser.viewport()
    if vp is not None:
        rv._text_browser.document().setTextWidth(max(vp.width(), 1))
    rv._text_browser.resize(400, 300)
    rv._text_browser.show()
    QApplication.processEvents()
    return rv


# ============================================================
# 1. 坐标数学
# ============================================================
class TestTextAnnotationCoordinateMath:
    def test_normalized_for_clamps_out_of_range(self, qapp):
        tb = _make_text_browser()
        rv = _FakeReaderView(_book(), EpubRenderer())
        layer = TextAnnotationLayer(rv, tb)
        nx, ny = layer._text_normalized_for(-1000, -1000)
        assert nx == 0.0 and ny == 0.0
        nx2, ny2 = layer._text_normalized_for(100000, 100000)
        assert nx2 == 1.0 and ny2 == 1.0

    def test_normalized_for_in_range(self, qapp):
        tb = _make_text_browser()
        rv = _FakeReaderView(_book(), EpubRenderer())
        layer = TextAnnotationLayer(rv, tb)
        # (200,200) 应在 [0,1] 内且不越界
        nx, ny = layer._text_normalized_for(200, 200)
        assert 0.0 <= nx <= 1.0 and 0.0 <= ny <= 1.0

    def test_roundtrip_normalized_content_viewport(self, qapp):
        tb = _make_text_browser()
        rv = _FakeReaderView(_book(), EpubRenderer())
        layer = TextAnnotationLayer(rv, tb)
        cw, ch = layer._get_content_size()
        assert cw > 0 and ch > 0
        nx0, ny0 = 0.3, 0.7
        # 归一化 -> 内容 -> 视口 -> 归一化 应回到原点（容差内）
        cx, cy = layer._content_for_normalized(nx0, ny0)
        vx, vy = layer._content_to_viewport(cx, cy)
        nx, ny = layer._text_normalized_for(vx, vy)
        assert abs(nx - nx0) < 1e-6
        assert abs(ny - ny0) < 1e-6

    def test_virtual_page_from_content_y(self, qapp):
        tb = _make_text_browser()
        rv = _FakeReaderView(_book(), EpubRenderer())
        layer = TextAnnotationLayer(rv, tb)
        _, ch = layer._get_content_size()
        # 顶部 -> 0
        assert layer.virtual_page_at(0) == 0
        # 50% 内容高度 -> 第 50 页
        assert layer.virtual_page_at(0.5 * ch) == 50
        # 超出底部 -> 99（clamp）
        assert layer.virtual_page_at(2.0 * ch) == 99


# ============================================================
# 1b. 文本感知高亮（方向 B）
# ============================================================
def _long_browser() -> QTextBrowser:
    """构造一个会把单行文字折成很多行的真实 QTextBrowser（offscreen 强制布局）。"""
    tb = QTextBrowser()
    tb.setPlainText("行内容 " * 200)
    tb.resize(200, 400)
    vp = tb.viewport()
    if vp is not None:
        tb.document().setTextWidth(max(vp.width(), 1))
    tb.show()
    QApplication.processEvents()
    return tb


class TestTextAnnotationHighlightAwareness:
    """EPUB/TXT 高亮应贴合文字行几何（逐行矩形），而非整块蒙版。"""

    def _first_block_lines(self, tb, n):
        doc = tb.document()
        block = doc.firstBlock()
        layout = None
        while block.isValid():
            if block.layout() is not None and block.layout().lineCount() >= n:
                layout = block.layout()
                break
            block = block.next()
        assert layout is not None, "未找到含 >=%d 行的文字块" % n
        top = layout.position().y()
        ys = [(top + layout.lineAt(i).rect().top(),
               top + layout.lineAt(i).rect().bottom()) for i in range(n)]
        return ys

    def test_highlight_produces_per_line_segments(self, qapp):
        tb = _long_browser()
        rv = _FakeReaderView(_book(), EpubRenderer())
        layer = TextAnnotationLayer(rv, tb)
        content_w, _ = layer._get_content_size()
        ys = self._first_block_lines(tb, 5)
        # 严格落在前 5 行内（避免末行底边与下一行顶边相等被多纳入）
        cy0, cy1 = ys[0][0] + 1.0, ys[-1][1] - 1.0
        segs = layer._text_highlight_segments(0.0, cy0, content_w, cy1)
        # 文本感知：每行一个矩形（而非整块 1 个）
        assert len(segs) == 5
        prev_bottom = -1e9
        for (vx0, vy0, vx1, vy1) in segs:
            assert vy1 > vy0
            assert vy0 >= prev_bottom - 1.0  # 自上而下、基本相接
            prev_bottom = vy1
        # 整宽选择：每段宽度应接近整行宽度
        assert all((vx1 - vx0) > content_w * 0.5 for (_x0, _y0, vx1, _y1) in segs)

    def test_highlight_narrow_x_clips_line_width(self, qapp):
        tb = _long_browser()
        rv = _FakeReaderView(_book(), EpubRenderer())
        layer = TextAnnotationLayer(rv, tb)
        content_w, _ = layer._get_content_size()
        ys = self._first_block_lines(tb, 1)
        # 严格落在第 1 行内（避免与下一行顶边相等而被纳入）
        cy0, cy1 = ys[0][0] + 1.0, ys[0][1] - 1.0
        segs = layer._text_highlight_segments(0.0, cy0, content_w * 0.5, cy1)
        assert len(segs) == 1
        vx0, _, vx1, _ = segs[0]
        assert (vx1 - vx0) < content_w * 0.51  # 裁剪后明显窄于整行

    def test_highlight_no_text_overlap_returns_empty(self, qapp):
        tb = _long_browser()
        rv = _FakeReaderView(_book(), EpubRenderer())
        layer = TextAnnotationLayer(rv, tb)
        # 选区在文档顶部之上（无文字），应回退（空 -> 调用方画整块）
        segs = layer._text_highlight_segments(0.0, -100.0, 100.0, -50.0)
        assert segs == []


# ============================================================
# 2. 叠加层 add/remove/clear/rebuild
# ============================================================
class TestTextAnnotationLayerStore:
    def test_add_remove_clear(self, qapp):
        tb = _make_text_browser()
        rv = _FakeReaderView(_book(), EpubRenderer())
        layer = TextAnnotationLayer(rv, tb)
        layer.add(_ann(annotation_id="a1"))
        assert "a1" in layer._annotations
        layer.remove("a1")
        assert "a1" not in layer._annotations
        layer.clear()
        assert len(layer._annotations) == 0

    def test_rebuild_reloads_from_store(self, qapp, tmp_books):
        tb = _make_text_browser()
        rv = _FakeReaderView(_book(book_id="txtlayer"), EpubRenderer())
        layer = TextAnnotationLayer(rv, tb)
        save_annotation(_ann(book_id="txtlayer", annotation_id="a2"))
        layer.rebuild()
        assert "a2" in layer._annotations
        # rebuild 前应清空旧条目
        layer.add(_ann(annotation_id="tmp"))
        save_annotation(_ann(book_id="txtlayer", annotation_id="a3"))
        layer.rebuild()
        assert "tmp" not in layer._annotations
        assert "a3" in layer._annotations


# ============================================================
# 3. 末端按钮单例
# ============================================================
class TestTextAnnotationEndButton:
    def test_show_end_button_single_instance(self, qapp):
        tb = _make_text_browser()
        rv = _FakeReaderView(_book(), EpubRenderer())
        layer = TextAnnotationLayer(rv, tb)
        layer.set_active(True)  # 激活：按钮定父到本层
        layer.show_end_button(_ann(annotation_id="u1"))
        layer.show_end_button(_ann(annotation_id="u2"))
        # 整个文本浏览器子树中只有一个 QPushButton
        buttons = tb.findChildren(QPushButton)
        assert len(buttons) == 1
        assert layer._end_button_ann_id == "u2"
        assert layer._end_button is not None

    def test_hide_end_button_removes_widget(self, qapp):
        tb = _make_text_browser()
        rv = _FakeReaderView(_book(), EpubRenderer())
        layer = TextAnnotationLayer(rv, tb)
        layer.set_active(True)
        layer.show_end_button(_ann(annotation_id="u1"))
        assert len(tb.findChildren(QPushButton)) == 1
        layer.hide_end_button()
        assert layer._end_button is None
        assert len(tb.findChildren(QPushButton)) == 0


# ============================================================
# 4. 滚动同步
# ============================================================
class TestTextAnnotationScrollSync:
    def test_scroll_changes_projected_viewport_y(self, qapp):
        tb = _make_text_browser()
        rv = _FakeReaderView(_book(), EpubRenderer())
        layer = TextAnnotationLayer(rv, tb)
        layer.add(_ann(annotation_id="s1", rect=(0.2, 0.2, 0.8, 0.8)))
        vbar = tb.verticalScrollBar()
        # 确保滚动条有范围（offscreen 下内容应超过视口）
        assert vbar.maximum() > 0, "内容高度应超过视口，滚动条才有范围"
        v0y = layer.viewport_for_normalized(0.5, 0.5)[1]
        vbar.setValue(40)
        v1y = layer.viewport_for_normalized(0.5, 0.5)[1]
        # 滚动后同一归一化点投影到不同视口 y（证明 sync 重定位）
        assert v0y != v1y


# ============================================================
# 5. 右键菜单动作
# ============================================================
class TestTextAnnotationContextMenu:
    def test_delete_removes_from_store_and_emits(self, qapp, tmp_books):
        rv = _make_text_rv(tmp_books)
        layer = rv._text_annotation_layer
        layer.set_active(True)
        ann = _ann(book_id="regbook", annotation_id="c1")
        save_annotation(ann)
        layer.add(ann)

        removed = []
        rv.annotation_removed.connect(lambda aid: removed.append(aid))

        menu = layer._build_context_menu("c1")
        # 第一个动作是「删除」
        menu.actions()[0].trigger()

        stored = [a.annotation_id for a in load_annotations("regbook")]
        assert "c1" not in stored
        assert removed == ["c1"]
        # 文本叠加层本地也应移除
        assert "c1" not in layer._annotations

    def test_edit_updates_store(self, qapp, tmp_books, monkeypatch):
        # 用伪 CommentDialog 替换，自动返回新笔记
        class _FakeCommentDialog:
            def __init__(self, parent=None):
                self._comment = ""

            def set_comment(self, text):
                self._comment = text

            def get_comment(self):
                return "edited note"

            def exec(self):
                return QDialog.DialogCode.Accepted

        monkeypatch.setattr(
            "src.ui.reader_view.CommentDialog", _FakeCommentDialog
        )

        rv = _make_text_rv(tmp_books)
        layer = rv._text_annotation_layer
        layer.set_active(True)
        ann = _ann(book_id="regbook", annotation_id="e1", comment="old")
        save_annotation(ann)
        layer.add(ann)

        menu = layer._build_context_menu("e1")
        # 第二个动作是「编辑笔记」
        menu.actions()[1].trigger()

        updated = [a for a in load_annotations("regbook")
                   if a.annotation_id == "e1"][0]
        assert updated.comment == "edited note"

    def test_change_color_updates_store(self, qapp, tmp_books):
        rv = _make_text_rv(tmp_books)
        layer = rv._text_annotation_layer
        layer.set_active(True)
        ann = _ann(book_id="regbook", annotation_id="k1",
                   highlight_color="yellow")
        save_annotation(ann)
        layer.add(ann)

        menu = layer._build_context_menu("k1")
        # 第三个动作是「改高亮色」子菜单
        color_submenu = menu.actions()[2]
        assert color_submenu.menu() is not None
        blue_action = next(
            a for a in color_submenu.menu().actions() if a.text() == "blue"
        )
        blue_action.trigger()

        updated = [a for a in load_annotations("regbook")
                   if a.annotation_id == "k1"][0]
        assert updated.highlight_color == "blue"


# ============================================================
# 6. 回归：构造 / 激活不抛异常
# ============================================================
class TestTextAnnotationRegression:
    def test_reader_view_constructs_offscreen(self, qapp):
        rv = ReaderView()
        assert rv._text_annotation_layer is not None
        assert isinstance(rv._text_annotation_layer, TextAnnotationLayer)

    def test_toggle_annotation_mode_text_activates_layer(self, qapp, tmp_books):
        rv = _make_text_rv(tmp_books)
        assert rv._text_annotation_layer._active is False
        rv.set_annotation_mode(True)
        assert rv._text_annotation_layer._active is True
        rv.set_annotation_mode(False)
        assert rv._text_annotation_layer._active is False

    def test_set_active_noop_in_pdf_mode(self, qapp, tmp_books):
        rv = _make_text_rv(tmp_books)
        # 伪装成 PDF 渲染器 -> set_active 应安全 no-op（保持隐藏）
        rv._renderer = MagicMock()
        rv._text_annotation_layer.set_active(True)
        assert rv._text_annotation_layer._active is False
        assert not rv._text_annotation_layer.isVisible()
