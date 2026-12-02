"""EPUB 大图（高于视口）翻页回归测试。

背景：修复图片显示后，用户反馈"遇到较大的图片，按空格/PageDown 无法正常翻页"。
根因：EPUB 的 Space/PageDown 原走"按文本行高滚动 + _snap_scroll_to_line 向上吸回
行顶"的简单路径；大图是一整块高于视口的"视觉行"，向下滚一屏后视口顶落进图内，
snap 又把位移吸回图顶，导致翻不动。本文件验证修复后：

  1. 大图可逐屏"翻看"（每次前进一个视口高度，不跳到图底、不卡在图顶）；
  2. 大图可逐屏后退（从图内退到图顶、再退入上方内容）；
  3. 通过 handle_key_navigation(Space/PageDown/PageUp) 真实入口验证；
  4. 普通文本（无大图）仍精确对齐行顶（不回归）。
"""
import base64
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402
from PyQt6.QtCore import Qt, QBuffer, QByteArray  # noqa: E402
from PyQt6.QtGui import QImage, QColor  # noqa: E402

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.renderers.epub_renderer import EpubRenderer  # noqa: E402
from src.ui.reader_view import ReaderView  # noqa: E402

VP_W, VP_H = 600, 500
TOL = 1.5  # 行顶对齐容差（px）

# 测试用：生成一张真实 2x1200 的 PNG（data URI），强制撑出高于视口的大图块。
# 用 QImage 现场生成，避免手敲 base64 损坏导致图片加载失败、块塌缩。
_TALL_PNG_CACHE = None


def _tall_image_data_uri() -> str:
    global _TALL_PNG_CACHE
    if _TALL_PNG_CACHE is None:
        img = QImage(2, 1200, QImage.Format.Format_RGB32)
        img.fill(QColor(210, 210, 210))
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QBuffer.OpenModeFlag.WriteOnly)
        img.save(buf, b"PNG")
        _TALL_PNG_CACHE = "data:image/png;base64," + base64.b64encode(ba.data()).decode("ascii")
    return _TALL_PNG_CACHE


# 高于视口（1200px > VP_H 500）的大图，前后各有少量正文
TALL_IMG_HTML = (
    "<style>body{margin:0} p{font-size:14px; line-height:140%; margin:0}</style>"
    "<p>图上方的正文第一行</p>"
    "<p>图上方的正文第二行</p>"
    f"<img src='{_tall_image_data_uri()}' style='display:block; width:100%; height:1200px'/>"
    "<p>图下方的正文第一行</p>"
    "<p>图下方的正文第二行</p>"
)

UNIFORM_HTML = (
    "<style>body{margin:0} p{font-size:14px; line-height:140%; margin:0}</style>"
    + "".join(f"<p>正文第{i}行文本内容</p>" for i in range(200))
)


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _make_rv(html):
    rv = ReaderView()
    rv._renderer = EpubRenderer(rv)
    rv._book = object()  # handle_key_navigation 入口会校验 _book 非 None
    rv._current_theme = "light"
    rv._text_browser.setFixedSize(VP_W, VP_H)
    rv._text_browser.setHtml(html)
    rv._text_browser.document().setTextWidth(VP_W)
    QApplication.processEvents()
    return rv


def _collect_visual_lines(doc):
    layout = doc.documentLayout()
    rows = []
    block = doc.begin()
    while block.isValid():
        bl = block.layout()
        r = layout.blockBoundingRect(block)
        if bl is not None:
            for i in range(bl.lineCount()):
                ln = bl.lineAt(i)
                y = r.top() + ln.y()
                rows.append((y, y + ln.height()))
        block = block.next()
    rows.sort()
    return rows


def _image_row(rows):
    """返回高于视口的那条"大图"行 (top, bottom)。"""
    tall = [(t, b) for (t, b) in rows if b - t > VP_H]
    assert tall, "测试 HTML 应含一条高于视口的图片行"
    return tall[0]


class TestLargeImageForward:
    """前进：大图可逐屏翻看，不跳底、不卡顶。"""

    def test_space_scrolls_through_large_image(self, qapp):
        """Space 从图顶出发，应逐屏推进并真正'翻过'大图（途中存在图内视图）。"""
        rv = _make_rv(TALL_IMG_HTML)
        rows = _collect_visual_lines(rv._text_browser.document())
        img_top, img_bottom = _image_row(rows)
        vbar = rv._text_browser.verticalScrollBar()
        # 定位到图顶
        vbar.setValue(int(img_top))
        QApplication.processEvents()

        values = [vbar.value()]
        for _ in range(12):
            rv.handle_key_navigation(Qt.Key.Key_Space)
            QApplication.processEvents()
            v = vbar.value()
            if v == values[-1]:
                break  # 已到文档底，无法再翻
            values.append(v)

        # 严格单调递增（无 snap 回弹、无卡死）
        for a, b in zip(values, values[1:]):
            assert b > a, f"Space 后翻页未前进：{a} -> {b}"

        # 确实穿过了大图中部（存在图内视图，而非直接跳过）
        assert any(img_top < v < img_bottom for v in values), \
            "Space 未逐屏翻看大图中部，疑似跳过图片"

        # 最终翻过大图，进入下方正文
        assert values[-1] >= img_bottom - TOL, \
            f"未能翻过大图：末值 {values[-1]} < 图底 {img_bottom}"

    def test_pagedown_same_as_space(self, qapp):
        """PageDown 与 Space 行为一致，均逐屏翻看大图。"""
        rv = _make_rv(TALL_IMG_HTML)
        rows = _collect_visual_lines(rv._text_browser.document())
        img_top, img_bottom = _image_row(rows)
        vbar = rv._text_browser.verticalScrollBar()
        vbar.setValue(int(img_top))
        QApplication.processEvents()

        seen_mid = False
        prev = vbar.value()
        for _ in range(12):
            rv.handle_key_navigation(Qt.Key.Key_PageDown)
            QApplication.processEvents()
            v = vbar.value()
            if v == prev:
                break  # 已到文档底
            assert v > prev, f"PageDown 后未前进：{prev} -> {v}"
            prev = v
            if img_top < v < img_bottom:
                seen_mid = True
        assert seen_mid, "PageDown 未逐屏翻看大图中部"
        assert prev >= img_bottom - TOL


class TestLargeImageBackward:
    """后退：大图可逐屏退，从图内退到图顶、再退入上方内容。"""

    def test_pageup_steps_up_through_large_image(self, qapp):
        rv = _make_rv(TALL_IMG_HTML)
        rows = _collect_visual_lines(rv._text_browser.document())
        img_top, img_bottom = _image_row(rows)
        vbar = rv._text_browser.verticalScrollBar()
        # 定位到图内偏下
        start = min(img_bottom - 200, img_top + 300)
        vbar.setValue(int(start))
        QApplication.processEvents()

        values = [vbar.value()]
        for _ in range(8):
            rv.handle_key_navigation(Qt.Key.Key_PageUp)
            QApplication.processEvents()
            v = vbar.value()
            if v == values[-1]:
                break  # 已退到文档顶，无法再退
            values.append(v)

        # 严格单调递减（无卡死，直到文档顶）
        for a, b in zip(values, values[1:]):
            assert b < a, f"PageUp 后未后退：{a} -> {b}"

        # 应退到图顶（或文档顶），不会卡在图内不动
        assert values[-1] <= img_top + TOL, \
            f"PageUp 未能退到大图顶/文档顶：末值 {values[-1]} > 图顶 {img_top}"


class TestNoRegressionNormalText:
    """普通文本（无大图）仍精确对齐行顶，不回归。"""

    def test_space_lands_on_line_top_uniform(self, qapp):
        rv = _make_rv(UNIFORM_HTML)
        rows = _collect_visual_lines(rv._text_browser.document())
        vbar = rv._text_browser.verticalScrollBar()
        for _ in range(5):
            rv.handle_key_navigation(Qt.Key.Key_Space)
            QApplication.processEvents()
            v = vbar.value()
            assert min(abs(v - t) for t, _ in rows) <= TOL, \
                f"Space 落点 {v} 未对齐任何行顶"
