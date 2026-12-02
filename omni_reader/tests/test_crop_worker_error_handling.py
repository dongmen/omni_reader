"""OmniReader Lite - INC-25：CropWorker 裁边失败不得静默吞错。

背景
----
`CropWorker.run` 原顶层 `except Exception: pass`：任一页裁边抛错 → `crop_done`
永不发射 → 全书裁边**静默失效且零日志**（页面按未裁边渲染，白边回归），且与
§4.3.1 已整改的"禁止静默吞异常"原则相悖。

修复后的契约：
* 完整成功 → `crop_done` 发射一次（行为与修复前一致）；
* 中途失败 → 记 WARNING（含文件、已完成页数、异常），并把**已成功页的部分
  结果**照常发射（部分裁边优于无裁边）；
* 文档打开即失败 → 只记 WARNING，不发射（UI 走"无裁边"路径）；
* 用户取消（`cancel()`）→ 静默返回（既有行为，不算错误）。

全程 mock `fitz` 与 `_compute_page_crop`，不依赖真实 PDF 文件。
"""

import logging
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication  # noqa: E402

import pytest  # noqa: E402

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.renderers.pdf_renderer import CropWorker  # noqa: E402

MODULE_LOGGER = "src.renderers.pdf_renderer"


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _worker(pages: int = 3) -> CropWorker:
    return CropWorker("/fake/book.pdf", pages)


class TestCropWorkerErrorHandling:
    def test_open_failure_no_emit_and_warning_logged(self, qapp, caplog):
        """文档打开即失败：不发射、不抛异常、记 WARNING。"""
        worker = _worker(3)
        emitted = []
        worker.crop_done.connect(lambda d: emitted.append(d))

        with caplog.at_level(logging.WARNING, logger=MODULE_LOGGER):
            with patch("src.renderers.pdf_renderer.fitz") as mock_fitz:
                mock_fitz.open.side_effect = RuntimeError("无法打开文档")
                worker.run()  # 修复前这里会静默 pass；关键是不向上抛异常

        assert emitted == [], "打开即失败时不得发射裁边结果"
        assert any("裁边计算失败" in r.message for r in caplog.records)
        assert any(r.levelno == logging.WARNING for r in caplog.records)

    def test_partial_results_emitted_when_page_fails(self, qapp, caplog):
        """中途失败：已成功页的部分结果照常发射 + WARNING 含完成进度。"""
        worker = _worker(3)
        emitted = []
        worker.crop_done.connect(lambda d: emitted.append(d))

        with caplog.at_level(logging.WARNING, logger=MODULE_LOGGER):
            with patch("src.renderers.pdf_renderer.fitz") as mock_fitz:
                mock_fitz.open.return_value = MagicMock()
                worker._compute_page_crop = MagicMock(
                    side_effect=[(10, 10, 100, 100), RuntimeError("页1 渲染爆炸")]
                )
                worker.run()

        assert len(emitted) == 1, "部分结果应发射一次"
        assert emitted[0]["per_page_crop"] == {"0": [10, 10, 100, 100]}
        assert emitted[0]["global_crop"] == [10, 10, 100, 100]
        # WARNING 必须包含进度信息（已完成 1/3 页），便于定位
        progress_warnings = [
            r for r in caplog.records
            if r.levelno == logging.WARNING and "1/3" in r.getMessage()
        ]
        assert progress_warnings, "WARNING 应包含已完成页数（1/3）"

    def test_full_success_path_unchanged(self, qapp):
        """完整成功：发射一次、含全部页（重构不改变成功路径行为）。"""
        worker = _worker(3)
        emitted = []
        worker.crop_done.connect(lambda d: emitted.append(d))

        with patch("src.renderers.pdf_renderer.fitz") as mock_fitz:
            mock_fitz.open.return_value = MagicMock()
            worker._compute_page_crop = MagicMock(
                side_effect=[(1, 2, 3, 4), (5, 6, 7, 8), (9, 10, 11, 12)]
            )
            worker.run()

        assert len(emitted) == 1
        assert emitted[0]["per_page_crop"] == {
            "0": [1, 2, 3, 4],
            "1": [5, 6, 7, 8],
            "2": [9, 10, 11, 12],
        }

    def test_cancel_still_silent(self, qapp, caplog):
        """用户取消：静默返回，不发射、不告警（既有行为保持）。"""
        worker = _worker(3)
        emitted = []
        worker.crop_done.connect(lambda d: emitted.append(d))
        worker.cancel()

        with caplog.at_level(logging.WARNING, logger=MODULE_LOGGER):
            with patch("src.renderers.pdf_renderer.fitz") as mock_fitz:
                mock_fitz.open.return_value = MagicMock()
                worker.run()

        assert emitted == []
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

    def test_doc_closed_even_when_page_fails(self, qapp):
        """异常路径下文档也必须被关闭（finally 兜底，不泄漏句柄）。"""
        worker = _worker(2)
        with patch("src.renderers.pdf_renderer.fitz") as mock_fitz:
            mock_doc = MagicMock()
            mock_fitz.open.return_value = mock_doc
            worker._compute_page_crop = MagicMock(side_effect=RuntimeError("boom"))
            worker.run()

        mock_doc.close.assert_called()  # 修复前：异常路径不 close（泄漏）
