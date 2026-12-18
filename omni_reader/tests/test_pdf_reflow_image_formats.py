"""PDF 重排插图格式修复测试：JPEG2000(jpx/jp2) 必须转 PNG 才能被 Qt 显示。

用 PIL 生成 JPEG2000 字节插入合成 PDF，验证：
- 抽取到的图片块 ext 为 jpx 类；
- 渲染器写盘为 .png 且 QImage 能加载；
- HTML 中 file:/// 路径可被 QImage 加载；
- QTextBrowser 实际渲染出彩色图像（不是破图图标）；
- 灰度/Alpha jpx 也能转换，原生 png/jpeg 不被误转。

沿用既有测试的 offscreen + session qapp 写法。
"""

import io
import os
import re
import sys
from pathlib import Path

# 必须在 import PyQt6 之前设置离屏平台
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import fitz  # noqa: E402
import pytest  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402
from PyQt6.QtGui import QImage  # noqa: E402
from PyQt6.QtWidgets import QApplication, QTextBrowser  # noqa: E402

from src.core.pdf_text_extractor import extract_pdf_blocks  # noqa: E402
from src.renderers.pdf_reflow_renderer import PdfReflowRenderer  # noqa: E402

_JPX_EXTS = {"jpx", "jp2", "j2k", "jpc", "jpf", "j2c"}


@pytest.fixture(scope="session")
def qapp():
    """整个测试会话只创建一个 QApplication（Qt 要求进程内唯一）。"""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _make_jpx(mode: str = "RGB", color=(255, 255, 255), *, draw_red: bool = True) -> bytes:
    """用 PIL 生成 JPEG2000 图片字节。"""
    image = Image.new(mode, (24, 24), color)
    if draw_red and mode == "RGB":
        drawer = ImageDraw.Draw(image)
        drawer.rectangle((2, 2, 21, 21), fill=(210, 20, 20))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG2000")
    return buffer.getvalue()


def _make_pdf(tmp_path: Path, streams: list[tuple[bytes, tuple[float, ...]]], name: str) -> str:
    """生成含文字层与若干嵌入图片的合成 PDF。"""
    doc = fitz.open()
    page = doc.new_page(width=500, height=500)
    page.insert_text((20, 30), "Figure caption", fontsize=12)
    for stream, rect in streams:
        page.insert_image(fitz.Rect(*rect), stream=stream)
    page.insert_text(
        (20, 420),
        "Additional text for text layer detection in this synthetic PDF",
        fontsize=12,
    )
    path = tmp_path / name
    doc.save(path)
    doc.close()
    return str(path)


def _red_pixel_count(html: str, qapp) -> int:
    """用 QTextBrowser 渲染 HTML，统计红色像素数。

    彩色 jpx 转 PNG 后应出现大片红色；破图图标只有灰黑色，红色像素为 0。
    """
    browser = QTextBrowser()
    browser.resize(640, 520)
    browser.setHtml(html)
    browser.show()
    for _ in range(10):
        QApplication.processEvents()
    image = browser.grab().toImage()
    count = 0
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            if color.red() > 150 and color.green() < 100 and color.blue() < 100:
                count += 1
    browser.close()
    return count


# ============================================================
# 1~4. JPEG2000 主路径
# ============================================================
class TestJpeg2000Conversion:
    def test_extract_blocks_reports_jpx(self, tmp_path):
        jpx = _make_jpx()
        path = _make_pdf(tmp_path, [(jpx, (40, 60, 180, 200))], "jpx.pdf")
        with fitz.open(path) as doc:
            blocks = extract_pdf_blocks(doc)
        images = [block for block in blocks if block.get("kind") == "image"]

        assert len(images) == 1
        assert images[0]["ext"].lower() in _JPX_EXTS
        assert images[0]["image"]
        assert images[0]["image"][:12].hex().startswith("0000000c6a502020")

    def test_written_file_is_png_and_qimage_can_load(self, tmp_path, qapp):
        jpx = _make_jpx()
        path = _make_pdf(tmp_path, [(jpx, (40, 60, 180, 200))], "jpx_render.pdf")
        renderer = PdfReflowRenderer()
        renderer.load(path)

        temp_dir = renderer._image_temp_dir
        assert temp_dir is not None
        files = list(temp_dir.glob("img_*"))
        assert len(files) == 1
        assert files[0].suffix.lower() == ".png"
        assert not QImage(str(files[0])).isNull()
        renderer.close()

    def test_html_file_url_points_to_loadable_image(self, tmp_path, qapp):
        path = _make_pdf(tmp_path, [(_make_jpx(), (40, 60, 180, 200))], "jpx_html.pdf")
        renderer = PdfReflowRenderer()
        renderer.load(path)

        html = renderer.get_full_book_html()
        srcs = re.findall(r'<img src="([^"]+)"', html)
        assert len(srcs) == 1
        assert srcs[0].startswith("file:///")
        local = Path(srcs[0].replace("file:///", ""))
        assert local.exists()
        assert not QImage(str(local)).isNull()
        renderer.close()

    def test_qtextbrowser_shows_image_not_broken_icon(self, tmp_path, qapp):
        jpx = _make_jpx()
        path = _make_pdf(tmp_path, [(jpx, (40, 60, 180, 200))], "jpx_display.pdf")
        renderer = PdfReflowRenderer()
        renderer.load(path)
        html = renderer.get_full_book_html()

        converted_red = _red_pixel_count(html, qapp)
        # 变异对照：直接把 jpx 写到磁盘，Qt 只显示破图图标（无红色像素）。
        broken_dir = tmp_path / "broken"
        broken_dir.mkdir()
        broken = broken_dir / "img_0.jpx"
        broken.write_bytes(jpx)
        broken_url = "file:///" + str(broken).replace("\\", "/")
        broken_html = f'<html><body><img src="{broken_url}"></body></html>'
        broken_red = _red_pixel_count(broken_html, qapp)

        assert broken_red == 0
        assert converted_red > 100
        renderer.close()


# ============================================================
# 5~6. 灰度/Alpha 与原生格式不被误转
# ============================================================
class TestFormatEdgeCases:
    @pytest.mark.parametrize(
        "mode,color",
        [("L", 128), ("RGBA", (255, 0, 0, 128))],
    )
    def test_grayscale_and_alpha_jpx_convert_and_load(self, tmp_path, qapp, mode, color):
        jpx = _make_jpx(mode, color, draw_red=False)
        path = _make_pdf(tmp_path, [(jpx, (40, 60, 180, 200))], f"jpx_{mode}.pdf")
        renderer = PdfReflowRenderer()
        renderer.load(path)

        files = list(renderer._image_temp_dir.glob("img_*"))
        assert len(files) == 1
        assert files[0].suffix.lower() == ".png"
        assert not QImage(str(files[0])).isNull()
        renderer.close()

    def test_native_png_and_jpeg_are_not_converted(self, tmp_path, qapp):
        png_buffer = io.BytesIO()
        Image.new("RGB", (20, 20), (20, 120, 200)).save(png_buffer, format="PNG")
        jpeg_buffer = io.BytesIO()
        Image.new("RGB", (20, 20), (200, 160, 20)).save(jpeg_buffer, format="JPEG")
        path = _make_pdf(
            tmp_path,
            [
                (png_buffer.getvalue(), (40, 60, 120, 140)),
                (jpeg_buffer.getvalue(), (160, 60, 240, 140)),
            ],
            "native.pdf",
        )
        renderer = PdfReflowRenderer()
        renderer.load(path)

        suffixes = {f.suffix.lower() for f in renderer._image_temp_dir.glob("img_*")}
        assert ".png" in suffixes
        assert any(suffix in {".jpg", ".jpeg"} for suffix in suffixes)
        for image_file in renderer._image_temp_dir.glob("img_*"):
            assert not QImage(str(image_file)).isNull()
        renderer.close()
