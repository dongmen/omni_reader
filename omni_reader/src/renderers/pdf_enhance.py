"""PDF 扫描件文字加深（自适应对比度增强）。

背景
----
扫描版 PDF 常见"纸发灰、墨发浅"（复印多次、扫描曝光不足、原件年代久远），
渲染成位图后直接显示会明显偏淡。本模块对**渲染后的灰度位图**做逐页自适应的
色阶拉伸（直方图分位点映射），把该页实际的"墨色"拉到接近纯黑、"纸色"拉到
接近纯白，从而显著提高可读性。

设计要点
--------
* **逐页自适应**：每页独立统计 2%/98% 分位点，不依赖全局参数，不同页的褪色
  程度不同也能分别处理。
* **只增强真正偏淡的页**：正常文字页（对比度已足够）与纯色/照片页自动跳过，
  避免"本来正常的内容被拉爆"。
* **彩色页跳过**：灰度化会丢色，故先用极小预览图判断页面是否为彩色（平均色度
  超阈值），彩色页（封面、图表、彩色扫描）保持原样不处理。
* **强度可调**：LUT 与恒等映射按比例混合，0=关闭、100=完全拉伸，避免"一开就
  过头"；用户可按原件的褪色程度自行调节。
* **性能**：分位统计在 1/16 下采样图上做（bincount，无排序）；LUT 通过 Qt
  的 ``Indexed8 + setColorTable`` 在 C++ 层应用，2M 像素约 10ms/页，与既有
  1.5x 超采样渲染同一量级。

坐标系无关：输入/输出均为渲染后的页面位图，不涉及场景坐标或页面布局。
"""

from typing import Optional, Tuple

import numpy as np
from PyQt6.QtGui import QImage, qRgb

# 分位点：2% / 98% 比 min/max 稳健，可忽略少量噪点与脏边
LOW_PERCENTILE = 0.02
HIGH_PERCENTILE = 0.98

# 统计采样步长：每 4 像素取 1（1/16 采样），精度足够且几乎不耗时
SAMPLE_STEP = 4

# 视为"该页不需要加深"的对比度下限（p98-p2，0-255 灰度）。
# 正常数字文字页通常 >= 220；干净扫描件约 180-200；明显褪色页多在 60-140。
AUTO_SKIP_CONTRAST = 200

# 分位差小于该值视为空白页/纯色页/大面积照片，拉伸只会放大噪点
MIN_CONTRAST_RANGE = 24

# 彩色页判定：小预览平均色度（每像素 max(R,G,B)-min(R,G,B)）超过该值即视为彩色页
COLOR_PAGE_CHROMA = 26


def _sample_gray(gray: np.ndarray) -> np.ndarray:
    """按 ``SAMPLE_STEP`` 下采样灰度图（返回一维数组）。"""
    return gray[::SAMPLE_STEP, ::SAMPLE_STEP].ravel()


def gray_contrast(gray: np.ndarray) -> Tuple[int, int, int]:
    """返回 (lo, hi, contrast)，均基于 2%/98% 分位点。"""
    sample = _sample_gray(gray)
    if sample.size == 0:
        return 0, 0, 0
    hist = np.bincount(sample, minlength=256).astype(np.float64)
    total = hist.sum()
    if total <= 0:
        return 0, 0, 0
    cdf = np.cumsum(hist) / total
    lo = int(np.searchsorted(cdf, LOW_PERCENTILE))
    hi = int(np.searchsorted(cdf, HIGH_PERCENTILE))
    lo = max(0, min(255, lo))
    hi = max(0, min(255, hi))
    return lo, hi, hi - lo


def build_levels_lut(lo: int, hi: int, strength: float) -> np.ndarray:
    """构造 256 项色阶 LUT，并与恒等映射按 ``strength``(0~1) 混合。

    ``lo`` 映射到 0、``hi`` 映射到 255；strength=0 等价于不改变原图。
    """
    strength = float(max(0.0, min(1.0, strength)))
    span = max(1, int(hi) - int(lo))
    idx = np.arange(256, dtype=np.float32)
    full = np.clip((idx - float(lo)) * 255.0 / span, 0.0, 255.0)
    blended = (1.0 - strength) * idx + strength * full
    return np.clip(np.rint(blended), 0, 255).astype(np.uint8)


def compute_enhance_lut(gray: np.ndarray, strength_percent: int) -> Optional[np.ndarray]:
    """计算该页的增强 LUT；返回 ``None`` 表示本页不需要/不适合增强。

    Args:
        gray: 渲染后的灰度页（H×W，uint8）
        strength_percent: 用户强度 0~100

    Returns:
        256 项 uint8 LUT，或 None（关闭/正常页/空白页）
    """
    if strength_percent <= 0:
        return None
    if gray.ndim != 2 or gray.size == 0:
        return None

    lo, hi, contrast = gray_contrast(gray)
    # 正常页：已经足够清晰，不改变观感
    if contrast >= AUTO_SKIP_CONTRAST:
        return None
    # 空白页 / 纯色页 / 大面积渐变：拉伸无意义且会放大噪点
    if contrast < MIN_CONTRAST_RANGE:
        return None

    return build_levels_lut(lo, hi, strength_percent / 100.0)


def is_color_page(rgb_preview: np.ndarray) -> bool:
    """判断小预览图是否为彩色页（用于跳过灰度化，避免封面/图表失真）。

    Args:
        rgb_preview: H×W×3 的 uint8 数组

    Returns:
        True 表示彩色内容占主导，应跳过增强
    """
    if rgb_preview.ndim != 3 or rgb_preview.shape[2] < 3 or rgb_preview.size == 0:
        return False
    sample = rgb_preview[::2, ::2, :3].astype(np.int16)
    chroma = sample.max(axis=2) - sample.min(axis=2)
    return float(chroma.mean()) > COLOR_PAGE_CHROMA


def apply_lut_to_qimage(gray_image: QImage, lut: np.ndarray) -> QImage:
    """用 Qt 色彩表在 C++ 层应用 LUT，返回 RGB888 图像。

    ``gray_image`` 必须为 ``Format_Grayscale8``；缺失时先转换。
    """
    img = gray_image
    if img.format() != QImage.Format.Format_Grayscale8:
        img = img.convertToFormat(QImage.Format.Format_Grayscale8)
    indexed = img.convertToFormat(QImage.Format.Format_Indexed8)
    indexed.setColorTable([qRgb(int(v), int(v), int(v)) for v in lut])
    return indexed.convertToFormat(QImage.Format.Format_RGB888)


def qimage_to_gray_array(image: QImage) -> np.ndarray:
    """把 ``Format_Grayscale8`` 的 QImage 转为连续 numpy 数组（拷贝）。

    空图 / null 图（例如超大位图分配失败后 Qt 返回的 ``QImage()``）没有像素缓冲，
    ``constBits()`` 为 ``None``、``sizeInBytes()`` 为 0，直接 ``asstring()`` 会抛
    ``AttributeError: 'NoneType' object has no attribute 'asstring'``（INC-29 崩溃点）。
    这类输入统一返回形状 ``(0, 0)`` 的空 uint8 数组，由调用方安全跳过增强
    （``compute_enhance_lut`` 已内置空数组判断，返回 ``None``）。
    """
    img = image
    if img.isNull() or img.width() <= 0 or img.height() <= 0:
        return np.zeros((0, 0), dtype=np.uint8)
    if img.format() != QImage.Format.Format_Grayscale8:
        img = img.convertToFormat(QImage.Format.Format_Grayscale8)
    h, w = img.height(), img.width()
    stride = img.bytesPerLine()
    size = img.sizeInBytes()
    bits = img.constBits()
    if h <= 0 or w <= 0 or bits is None or size <= 0 or stride <= 0:
        return np.zeros((0, 0), dtype=np.uint8)
    buf = bits.asstring(size)
    arr = np.frombuffer(buf, dtype=np.uint8).reshape(h, stride)[:, :w]
    return np.ascontiguousarray(arr)
