"""OmniReader Lite - 程序图标生成脚本。

用 PIL 绘制一个多分辨率 .ico 并保存到 assets/icon.ico。

设计要求（简洁现代，体现“阅读器”）：
- 背景：圆角矩形，垂直渐变 #1E63C8（上）→ #0E3E8C（下），大圆角。
- 主体：白色“翻开的书本”——两片书页以底部中点为轴向外张开成 V 形，
  中间一条书脊线；粗线条/多边形绘制。
- 点缀：右下角一个稍浅蓝色小圆点。
- 输出尺寸：16, 24, 32, 48, 64, 128, 256（每张按目标尺寸独立绘制，非简单缩放），
  合并为单个 .ico（抗锯齿：在 4x 画布绘制后缩到目标尺寸）。

运行：
    venv/Scripts/python.exe tools/gen_icon.py
"""

from __future__ import annotations

import os
from pathlib import Path

from PIL import Image, ImageDraw

# ----------------------------------------------------------------------------
# 设计常量
# ----------------------------------------------------------------------------
GRADIENT_TOP = (0x1E, 0x63, 0xC8)  # #1E63C8
GRADIENT_BOTTOM = (0x0E, 0x3E, 0x8C)  # #0E3E8C
BOOK_WHITE = (0xFF, 0xFF, 0xFF)
ACCENT_BLUE = (0x5C, 0x9C, 0xF0)  # 稍浅的蓝色点缀

# 目标尺寸列表（每张按该尺寸独立绘制）
TARGET_SIZES = [16, 24, 32, 48, 64, 128, 256]

# 抗锯齿倍数：在高分辨率画布上绘制后缩小到目标尺寸
SUPER_SAMPLE = 4


def _lerp_color(
    c1: tuple[int, int, int],
    c2: tuple[int, int, int],
    t: float,
) -> tuple[int, int, int]:
    """线性插值两个 RGB 颜色，t ∈ [0, 1]。"""
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * t)),
        int(round(c1[1] + (c2[1] - c1[1]) * t)),
        int(round(c1[2] + (c2[2] - c1[2]) * t)),
    )


def _make_background(ss: int) -> Image.Image:
    """绘制圆角矩形 + 垂直渐变背景（基于超采样尺寸 ss）。

    逐行填充实现垂直渐变，再用圆角遮罩裁掉四角，返回 RGBA 图像。
    """
    gradient = Image.new("RGBA", (ss, ss), (0, 0, 0, 0))
    grad_px = gradient.load()
    for y in range(ss):
        t = y / max(ss - 1, 1)
        color = _lerp_color(GRADIENT_TOP, GRADIENT_BOTTOM, t)
        for x in range(ss):
            grad_px[x, y] = (color[0], color[1], color[2], 255)

    mask = Image.new("L", (ss, ss), 0)
    mask_draw = ImageDraw.Draw(mask)
    radius = int(round(ss * 0.22))  # 较大圆角
    mask_draw.rounded_rectangle([0, 0, ss - 1, ss - 1], radius=radius, fill=255)

    base = Image.new("RGBA", (ss, ss), (0, 0, 0, 0))
    base.paste(gradient, (0, 0), mask)
    return base


def _draw_book(ss: int, draw: ImageDraw.ImageDraw) -> None:
    """绘制白色“翻开的书本”（V 形两页 + 书脊线），坐标基于超采样画布 ss。"""
    cx = ss / 2.0                      # 水平中心
    base_y = ss * 0.72                 # 书脊底部（两页张开的轴点）
    top_y = ss * 0.30                  # 书页顶部高度
    half_w = ss * 0.30                 # 单页半宽

    line_w = max(int(round(ss * 0.06)), 1)        # 书页厚度
    spine_w = max(int(round(ss * 0.04)), 1)       # 书脊线宽
    inner_w = max(int(round(ss * 0.03)), 1)       # 内页线宽

    # V 形两片书页：底部中点 -> 左右上方
    draw.line([(cx, base_y), (cx - half_w, top_y)], fill=BOOK_WHITE, width=line_w)
    draw.line([(cx, base_y), (cx + half_w, top_y)], fill=BOOK_WHITE, width=line_w)

    # 书脊线：底部中点向上的短竖线（强调中间装订处）
    draw.line(
        [(cx, base_y), (cx, base_y - ss * 0.10)],
        fill=BOOK_WHITE,
        width=spine_w,
    )

    # 每片页内部平行内线，增加“翻开的书页”层次感
    inset = ss * 0.06
    draw.line(
        [(cx, base_y - ss * 0.02), (cx - half_w + inset, top_y + ss * 0.05)],
        fill=BOOK_WHITE,
        width=inner_w,
    )
    draw.line(
        [(cx, base_y - ss * 0.02), (cx + half_w - inset, top_y + ss * 0.05)],
        fill=BOOK_WHITE,
        width=inner_w,
    )


def _draw_accent_dot(ss: int, draw: ImageDraw.ImageDraw) -> None:
    """右下角稍浅蓝色小圆点作为点缀。"""
    r = ss * 0.05
    center = (ss * 0.78, ss * 0.80)
    draw.ellipse(
        [center[0] - r, center[1] - r, center[0] + r, center[1] + r],
        fill=ACCENT_BLUE,
    )


def render_icon(size: int) -> Image.Image:
    """按目标尺寸渲染一张高质量图标（内部用 SUPER_SAMPLE 倍画布抗锯齿）。"""
    ss = size * SUPER_SAMPLE

    # 背景（透明底 + 圆角渐变）
    img = _make_background(ss)

    # 书本 + 点缀绘制在背景之上
    draw = ImageDraw.Draw(img)
    _draw_book(ss, draw)
    _draw_accent_dot(ss, draw)

    # 缩回目标尺寸（LANCZOS 抗锯齿），保持 RGBA
    img = img.resize((size, size), Image.LANCZOS)
    return img


def main() -> None:
    # 项目根：tools/gen_icon.py -> parent(tools) -> omni_reader 根
    root = Path(__file__).resolve().parents[1]
    assets_dir = root / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    out_path = assets_dir / "icon.ico"

    frames = [render_icon(s) for s in TARGET_SIZES]

    # 注意：PIL 的 ICO _save 会以“首张图（im）的尺寸”作为允许的最大尺寸，
    # 任何大于首图的 size 都会被跳过。因此必须把最大分辨率（256）的帧作为
    # 首图传入，其余帧通过 append_images 附在后面，再显式给定 sizes 列表，
    # 这样每个目标尺寸都能命中精确匹配的帧（不做缩放，保证清晰度）。
    frames_sorted = sorted(frames, key=lambda f: f.size[0], reverse=True)
    base = frames_sorted[0]
    rest = frames_sorted[1:]

    base.save(
        str(out_path),
        format="ICO",
        sizes=[(s, s) for s in TARGET_SIZES],
        append_images=rest,
    )

    size_bytes = out_path.stat().st_size
    print(f"生成图标: {out_path}")
    print(f"分辨率: {TARGET_SIZES}")
    print(f"文件大小: {size_bytes} 字节")


if __name__ == "__main__":
    main()
