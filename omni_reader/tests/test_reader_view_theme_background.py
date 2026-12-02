"""INC-12 回归测试：PDF 画布（QGraphicsView）背景应跟随主题，并与 PDF 底部半行
遮罩取同一套颜色（get_reader_background_color(theme, for_text=False)），不得硬编码灰色。

覆盖点：
1. 切换 light / dark / sepia 主题后，画布背景色即时更新为对应主题色；
2. 画布背景色与 PDF 底部半行遮罩取同一套颜色（for_text=False），无色差 bar；
3. 构造时画布背景初始化为默认主题（light）色，而非残留硬编码灰色 #808080。
"""

import os
import re
import sys
from pathlib import Path

# 离屏渲染环境变量必须在 import PyQt6 之前设置
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.constants import THEME_LIGHT, THEME_DARK, THEME_SEPIA  # noqa: E402
from src.ui.styles import get_reader_background_color  # noqa: E402
from src.ui.reader_view import ReaderView  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    """整个测试会话只创建一个 QApplication（Qt 要求进程内唯一）。"""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


# 三套主题顺序用于遍历断言
_THEMES = (THEME_LIGHT, THEME_DARK, THEME_SEPIA)


def _extract_background_color(style_sheet: str) -> str:
    """从 QGraphicsView 的 per-widget stylesheet 中提取 background-color 值。

    Args:
        style_sheet: QGraphicsView.styleSheet() 返回的字符串，
                     形如 "QGraphicsView { background-color: #E8E8E8; }"

    Returns:
        小写的十六进制颜色字符串（如 "#e8e8e8"）
    """
    match = re.search(r"background-color:\s*([#\w]+)", style_sheet)
    assert match is not None, (
        f"stylesheet 中未找到 background-color：{style_sheet!r}"
    )
    return match.group(1).lower()


class TestReaderViewThemeBackground:
    """验证 ReaderView.set_theme 使 PDF 画布背景跟随主题且与遮罩同色。"""

    def test_canvas_background_follows_theme_on_set_theme(self, qapp):
        """切换主题后，画布背景应等于对应主题色，且不再残留硬编码灰色 #808080。"""
        reader_view = ReaderView()

        for theme in _THEMES:
            reader_view.set_theme(theme)
            sheet = reader_view._graphics_view.styleSheet()
            color = _extract_background_color(sheet)
            expected = get_reader_background_color(theme, for_text=False).name().lower()
            assert color == expected, (
                f"主题 {theme}: 画布背景应为 {expected}，实际为 {color}"
            )
            # 不得残留旧实现的硬编码灰色
            assert "#808080" not in sheet.lower(), "画布仍残留硬编码灰色 #808080"

    def test_canvas_background_matches_pdf_mask_color(self, qapp):
        """画布背景色必须与 PDF 底部半行遮罩取同一套颜色（for_text=False）。"""
        reader_view = ReaderView()

        for theme in _THEMES:
            reader_view.set_theme(theme)
            canvas_color = _extract_background_color(
                reader_view._graphics_view.styleSheet()
            )
            mask_color = get_reader_background_color(
                theme, for_text=False
            ).name().lower()
            assert canvas_color == mask_color, (
                f"主题 {theme}: 画布背景({canvas_color})应与 PDF 底部遮罩"
                f"({mask_color})取同一套颜色"
            )

    def test_canvas_background_initialized_to_default_theme(self, qapp):
        """构造时画布背景应初始化为默认主题（light）色，而非灰色。"""
        reader_view = ReaderView()
        sheet = reader_view._graphics_view.styleSheet()
        color = _extract_background_color(sheet)
        expected = get_reader_background_color(THEME_LIGHT, for_text=False).name().lower()
        assert color == expected, (
            f"构造时画布背景应为 {expected}，实际为 {color}"
        )
        assert "#808080" not in sheet.lower(), "构造时画布仍残留硬编码灰色 #808080"
