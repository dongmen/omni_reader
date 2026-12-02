"""OmniReader Lite - INC-26：settle-snap 防抖定时器在开书/关书时必须取消。

背景
----
`_settle_timer` 只创建/start，全类无 `stop()`。自由滚动停止前 200ms 窗口内
若发生 `open_book`/`close_book`，旧定时器仍触发 `_apply_settle_snap`，对
**新书**的行表做一次向上吸附，可能把刚恢复的进度位置上推最多一行（表现为
"打开书后位置轻微跳动"）。

修复后的契约：
* 新增 `_cancel_pending_settle_snap()`：定时器存在即 `stop()`；
* `open_book` / `close_book` 入口第一行调用它。

全程用 mock 定时器验证，不真正等待 200ms。
"""

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication  # noqa: E402

import pytest  # noqa: E402

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.ui.reader_view import ReaderView  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _rv_with_pending_timer() -> ReaderView:
    """构造带"未触发定时器"的 ReaderView（timer 用 mock 隔离真实 QTimer）。"""
    rv = ReaderView()
    rv._settle_timer = MagicMock()
    return rv


class TestCancelPendingSettleSnap:
    def test_helper_stops_existing_timer(self, qapp):
        """直接契约：定时器存在 → stop() 被调用。"""
        rv = _rv_with_pending_timer()
        rv._cancel_pending_settle_snap()
        rv._settle_timer.stop.assert_called_once()

    def test_helper_safe_when_timer_is_none(self, qapp):
        """定时器尚不存在（从未滚动过）→ 不抛异常。"""
        rv = ReaderView()
        assert rv._settle_timer is None
        rv._cancel_pending_settle_snap()  # 不应抛异常

    def test_close_book_cancels_pending_settle(self, qapp):
        """关书入口：close_book 必须取消挂起的 settle-snap。"""
        rv = _rv_with_pending_timer()
        rv.close_book()
        rv._settle_timer.stop.assert_called_once()

    def test_open_book_cancels_pending_settle(self, qapp):
        """开书入口：open_book 必须在切换渲染器前取消挂起的 settle-snap。

        用 stub 渲染器类隔离 load/布局等重活（保持 isinstance 判定可用），
        只验证"取消"这一步真实发生。
        """
        class _StubPdf:
            crop_completed = MagicMock()

            def __init__(self, *args, **kwargs):
                pass

            def load(self, *args, **kwargs):
                pass

            def set_enhance_strength(self, value):
                pass

        rv = _rv_with_pending_timer()
        book = MagicMock()
        book.format = "pdf"
        with patch("src.ui.reader_view.PdfRenderer", _StubPdf), \
             patch.object(rv, "_show_pdf_mode"), \
             patch.object(rv, "_layout_pdf_pages"), \
             patch.object(rv, "_scroll_to_page"):
            rv.open_book(book)

        rv._settle_timer.stop.assert_called_once()
