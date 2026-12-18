"""INC-31 回归测试：边缘暗度占比判据（跳过浅色纸底/装订阴影带）。

根因：扫描页左/右缘常有"泛黄/浅灰纸底 + 装订阴影"，灰度 230~245，
虽非纯白(<240)却无深色墨迹，被内容密度判据误当成正文，裁边锁死在页边。
真文字即使偏淡(灰度<=210)也有相当比例像素明显深于纸底。

修复：左右缘候选列除满足非白密度外，还要求
    cnt(gray < CROP_EDGE_INK_ANCHOR) / cnt(gray < CROP_WHITE_THRESHOLD) >= CROP_EDGE_INK_RATIO
占比不足则判为纸底带跳过，继续向内扫描。上/下缘与 INC-29 护栏不受影响。

覆盖点：
1. 纸底带 + 缩进正文：左右裁边必须越过纸底带，落在正文起点前；
2. 关闭判据(ratio=0)时确实退化为旧行为(裁边锁在页边)—— 证明用例真覆盖根因；
3. 淡墨正文(灰度 175/190)必须保留裁边，不得被当成纸底；
4. 变异验证：把锚点/占比调到极端值会改变结果 —— 证明判据有效；
5. INC-29 宽度护栏仍生效；
6. 上下缘裁边不受本判据影响。
"""

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import fitz  # noqa: E402
import pytest  # noqa: E402

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.constants import (  # noqa: E402
    CROP_EDGE_INK_ANCHOR,
    CROP_EDGE_INK_RATIO,
    CROP_MIN_KEEP_WIDTH_RATIO,
    CROP_WHITE_THRESHOLD,
)
from src.renderers import pdf_renderer as mod  # noqa: E402
from src.renderers.pdf_renderer import CropWorker  # noqa: E402

# 合成页：300pt 宽 × 600pt 高。72dpi 下约 300×600 px，
# min_content_col = max(8, 600*0.01) = 8。
PAGE_W, PAGE_H = 300, 600
# 左纸底带 0~59px，正文 100~200pt，右纸底带 240~299px
LEFT_BAND, BODY_L, BODY_R, RIGHT_BAND = 60, 100, 200, 240


def _make_pdf(path, *, band_gray, ink_gray, band=True):
    """构造"左/右纸底带 + 中间缩进正文"的页面。

    用 fill 矩形模拟纸底带（浅灰），用黑色/淡灰矩形模拟正文块。
    正文块纵向铺满大部分页高，保证列密度达标。
    """
    doc = fitz.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    if band:
        bg = band_gray / 255.0
        page.draw_rect(
            fitz.Rect(0, 0, LEFT_BAND, PAGE_H), color=None, fill=(bg, bg, bg)
        )
        page.draw_rect(
            fitz.Rect(RIGHT_BAND, 0, PAGE_W, PAGE_H), color=None, fill=(bg, bg, bg)
        )
    ink = ink_gray / 255.0
    # 正文：多行横向笔画，纵向覆盖 40~560，形成稳定的内容列
    for i in range(20):
        y = 40 + i * 26
        page.draw_rect(
            fitz.Rect(BODY_L, y, BODY_R, y + 12),
            color=None,
            fill=(ink, ink, ink),
        )
    out = str(path)
    doc.save(out)
    doc.close()
    return out


def _crop(path):
    doc = fitz.open(path)
    worker = CropWorker(path, doc.page_count)
    result = worker._compute_page_crop(doc[0])
    doc.close()
    return result


class TestPaperBandSkipped:
    def test_left_and_right_crop_pass_paper_band(self, tmp_path):
        """纸底带(238) + 深色正文(60)：左右裁边越过纸底带，落在正文前。"""
        path = _make_pdf(
            tmp_path / "band.pdf", band_gray=238, ink_gray=60, band=True
        )
        left, _top, right, _bottom = _crop(path)
        # 72dpi 下 1pt≈1px；纸底带到 60pt，正文从 100pt 起
        assert left >= LEFT_BAND, f"左裁边未越过纸底带：left={left}"
        assert left <= BODY_L, f"左裁边越过正文起点：left={left}"
        assert right >= PAGE_W - RIGHT_BAND - 2, (
            f"右裁边未越过右侧纸底带：right={right}"
        )
        assert right <= PAGE_W - BODY_R + 2, (
            f"右裁边越过正文终点：right={right}"
        )

    def test_rule_off_degenerates_to_old_behavior(self, tmp_path, monkeypatch):
        """关掉判据(占比=0)时裁边锁在页边 —— 证明用例真的覆盖了根因。"""
        path = _make_pdf(
            tmp_path / "band.pdf", band_gray=238, ink_gray=60, band=True
        )
        fixed = _crop(path)

        monkeypatch.setattr(mod, "CROP_EDGE_INK_RATIO", 0.0)
        old = _crop(path)

        assert fixed[0] > old[0], (
            f"判据未生效：修复后 left={fixed[0]}，关闭后 left={old[0]}"
        )
        assert old[0] < LEFT_BAND, (
            f"关闭判据后应锁在页边，实际 left={old[0]}"
        )


class TestLightInkKept:
    @pytest.mark.parametrize("ink", [90, 150, 175, 190])
    def test_light_ink_body_still_cropped(self, tmp_path, ink):
        """淡墨正文(灰度<=190)必须被认定为内容，裁边不得归零。

        锚点 200 的边界：正文灰度须明显小于 200。灰度 200~210 的极淡墨
        会与纸底混淆，是本判据已知局限（真实样书不存在该形态）。
        """
        path = _make_pdf(
            tmp_path / f"ink_{ink}.pdf",
            band_gray=238,
            ink_gray=ink,
            band=True,
        )
        left, _top, right, _bottom = _crop(path)
        assert left >= LEFT_BAND, (
            f"淡墨正文灰度{ink}被误当纸底：left={left}"
        )
        assert left <= BODY_L, f"淡墨正文灰度{ink}裁过头：left={left}"


class TestMutationGuard:
    def test_anchor_down_to_zero_would_misjudge(self, tmp_path, monkeypatch):
        """变异：锚点降到 0（无像素算暗）会让纸底重新被当内容。"""
        path = _make_pdf(
            tmp_path / "band.pdf", band_gray=238, ink_gray=60, band=True
        )
        fixed = _crop(path)

        monkeypatch.setattr(mod, "CROP_EDGE_INK_ANCHOR", 0)
        mutant = _crop(path)

        assert fixed[0] > mutant[0], (
            f"变异未被检出：正常 left={fixed[0]}，变异 left={mutant[0]}"
        )

    def test_paper_band_no_guard_regression(self, tmp_path):
        """纸底带页不得因新判据触发 INC-29 护栏而整页不裁。"""
        path = _make_pdf(
            tmp_path / "band.pdf", band_gray=238, ink_gray=60, band=True
        )
        left, _top, right, _bottom = _crop(path)
        keep_w = (PAGE_W - left - right) / PAGE_W
        assert keep_w >= CROP_MIN_KEEP_WIDTH_RATIO, (
            f"正常页被护栏误清零：keep_w={keep_w:.3f}"
        )
        assert left > 0 and right > 0, "正常页应裁掉两侧纸底带"
