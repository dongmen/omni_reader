"""OmniReader Lite - 首屏文字行表懒提取回归测试（INC-14）

背景：开书时 ``_rebuild_pdf_lines`` 曾在 UI 线程对全书每一页同步调用
``get_text("dict")`` —— 杨奎松书 663 页实测 66s，导致打开大 PDF 时程序
"无响应十几秒"。修复后改为只提取当前可见页 + 前后缓冲页（默认窗口几十页），
其余页在滚动/翻页时由 ``_ensure_visible_pdf_lines`` 增量补齐。

本测试锁定两条不变量：
1. ``_rebuild_pdf_lines`` 只调用可见窗口内的页（被 mock 的 renderer）。
2. 滚动到新页后 ``_ensure_visible_pdf_lines`` 会补齐之前未提取的页。
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QApplication  # noqa: E402

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

# 必须在 import PyQt6 之前设置离屏平台
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from src.ui.reader_view import ReaderView  # noqa: E402
from src.renderers.pdf_renderer import PdfRenderer  # noqa: E402
from src.constants import CROP_MODE_PER_PAGE  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    """整个测试会话只创建一个 QApplication（Qt 要求进程内唯一）。

    ReaderView 继承自 QWidget，实例化前必须有 QApplication 存在，否则
    构造即抛 "Must construct a QApplication before a QWidget"。
    """
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


class _FakePdfRenderer(PdfRenderer):
    """仅用于测试的 PdfRenderer 子类。

    PdfRenderer.__init__ 不打开文件（仅初始化内存字段），可安全实例化。
    这里覆盖为可观测的 mock 方法，且 isinstance(x, PdfRenderer) 仍为 True，
    与生产线上的类型守卫一致。
    """

    def __init__(self):
        # 跳过 fitz/QObject 重量初始化无关逻辑；直接走轻量父类 __init__
        super().__init__()
        self.get_page_line_spans = MagicMock()
        self.get_page_line_spans.side_effect = lambda p: [(10.0, 20.0), (30.0, 40.0)]
        self.get_cropped_page_size = MagicMock()
        self.get_cropped_page_size.return_value = (400, 600)


@pytest.fixture
def mock_reader(qapp):
    """构造一个带可控 _page_layouts + 可观测 get_page_line_spans 的 ReaderView。"""
    rv = ReaderView()

    # 假装是 PDF 模式（isinstance 检查）
    renderer = _FakePdfRenderer()
    rv._renderer = renderer

    # 构造 100 页的精简布局（每页高 600）
    rv._page_layouts = [{"y": i * 604, "height": 600} for i in range(100)]
    rv._render_width = 400
    rv._rendered_pages = {}  # 由测试手动填充
    rv._current_page = 0
    rv._LINE_BUFFER_PAGES = 3
    return rv


def test_rebuild_only_extracts_visible_window(mock_reader):
    """首屏 _rebuild_pdf_lines 只提取 [current-buffer, current+buffer] 窗口内的页。"""
    rv = mock_reader
    rv._current_page = 10
    # 可见页（渲染了的）空集合，仅靠 current +-buffer 决定窗口
    rv._rendered_pages = {}

    rv._rebuild_pdf_lines()

    # 提取页范围应为 [7, 13]
    called = {c.args[0] for c in rv._renderer.get_page_line_spans.call_args_list}
    assert called == set(range(7, 14)), f"窗口错误：{sorted(called)}"
    # 行表条目数 = 7 页 × 2 行 = 14
    assert len(rv._pdf_lines) == 14


def test_ensure_visible_rebuilds_current_window(mock_reader):
    """滚动后 _ensure_visible_pdf_lines 按当前可见窗口**重建**（清空旧条目再并入
    新窗口），不残留旧窗口的行，也不重复累计。

    锁定两条不变量：
    1. 调用后 get_page_line_spans 只被当前窗口的页调用；
    2. 调用后 _pdf_lines 仅含当前窗口条目（旧窗口已被清空，无重复膨胀）。
    """
    rv = mock_reader
    rv._rendered_pages = {50: MagicMock(), 51: MagicMock(), 52: MagicMock()}

    # 第一次：可见页 50-52 -> 窗口 [47, 55]，9 页 × 2 行 = 18 条
    rv._ensure_visible_pdf_lines()
    first_calls = {c.args[0] for c in rv._renderer.get_page_line_spans.call_args_list}
    assert first_calls == set(range(47, 56)), f"首次窗口错误：{sorted(first_calls)}"
    assert len(rv._pdf_lines) == 18, f"首次行数错误：{len(rv._pdf_lines)}"

    # 模拟滚动到更后面：可见页变成 90-92 -> 窗口 [87, 95]
    rv._rendered_pages = {90: MagicMock(), 91: MagicMock(), 92: MagicMock()}
    rv._renderer.get_page_line_spans.reset_mock()

    rv._ensure_visible_pdf_lines()
    second_calls = {c.args[0] for c in rv._renderer.get_page_line_spans.call_args_list}
    assert second_calls == set(range(87, 96)), f"二次窗口错误：{sorted(second_calls)}"

    # 重建语义：旧窗口 [47,55] 的条目必须已被清空，当前只含 [87,95] 的 18 条
    assert len(rv._pdf_lines) == 18, f"重建后行数错误：{len(rv._pdf_lines)}（应有 18）"
    # 且当前窗口的页顶来自 page 87（y=87*604），不应出现 page 47 的顶（y=47*604）
    assert all(top >= 87 * 604 for top, _ in rv._pdf_lines), "残留旧窗口行未清空"
