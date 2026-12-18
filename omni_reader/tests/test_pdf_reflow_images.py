"""PDF 文字重排 P1：正文插图随文混排测试。

用 fitz 生成含文本与嵌入 PNG 的两页合成 PDF，验证：
- 图片块抽取（bytes / ext / bbox）与装饰性小图过滤；
- 图片占位符按页面坐标落在正确文字之间；
- 渲染器写盘为 file:/// 地址、主题重建后不失效、close 清理目录；
- P0 纯文字包装 build_reflow_html 行为不变。

沿用 test_pdf_reflow.py 的 session 级 qapp + offscreen 写法。
"""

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
from PIL import Image  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src.constants import THEME_DARK, THEME_LIGHT  # noqa: E402
from src.core.pdf_text_extractor import (  # noqa: E402
    build_reflow_elements,
    build_reflow_html,
    extract_pdf_blocks,
)
from src.renderers.pdf_reflow_renderer import PdfReflowRenderer  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    """整个测试会话只创建一个 QApplication（Qt 要求进程内唯一）。"""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _make_png(path: Path, size: int = 20, color=(200, 30, 30)) -> str:
    """生成一张纯色 PNG 并返回路径。"""
    Image.new("RGB", (size, size), color).save(path)
    return str(path)


def _make_pdf_with_images(tmp_path: Path) -> str:
    """生成两页图文交错 PDF：每页大图 20x20，第二页额外 4x4 装饰图。"""
    big_png = _make_png(tmp_path / "figure.png", 20)
    tiny_png = _make_png(tmp_path / "bullet.png", 4, (0, 200, 0))

    doc = fitz.open()
    page1 = doc.new_page(width=600, height=800)
    page1.insert_text((50, 60), "Heading One & Start", fontsize=20)
    page1.insert_image(fitz.Rect(50, 100, 150, 200), filename=big_png)
    page1.insert_text((50, 240), "Text after image <x>", fontsize=12)

    page2 = doc.new_page(width=600, height=800)
    page2.insert_text((50, 60), "Second page", fontsize=12)
    page2.insert_image(fitz.Rect(50, 100, 150, 200), filename=big_png)
    page2.insert_image(fitz.Rect(200, 100, 204, 104), filename=tiny_png)
    page2.insert_text((50, 240), "Text after second image", fontsize=12)

    path = tmp_path / "with_images.pdf"
    doc.save(path)
    doc.close()
    return str(path)


# ============================================================
# 1~3. 抽取、图文顺序、装饰图过滤
# ============================================================
class TestImageExtractionAndOrder:
    def test_extract_pdf_blocks_collects_image_blocks(self, tmp_path):
        path = _make_pdf_with_images(tmp_path)
        with fitz.open(path) as doc:
            blocks = extract_pdf_blocks(doc)

        images = [b for b in blocks if b.get("kind") == "image"]
        assert len(images) == 2
        for image in images:
            assert image["image"]
            assert image["ext"] == "png"
            assert len(image["bbox"]) == 4
            assert image["width"] >= 8 and image["height"] >= 8
        assert any(b.get("kind") == "text" for b in blocks)

    def test_placeholder_position_follows_text_y_order(self, tmp_path):
        path = _make_pdf_with_images(tmp_path)
        with fitz.open(path) as doc:
            html, images = build_reflow_elements(
                doc, path, "Microsoft YaHei", 14, THEME_LIGHT
            )

        assert len(images) == 2
        token1, _, _ = images[0]
        token2, _, _ = images[1]
        assert token1 in html and token2 in html
        # 图片必须落在它前后的文字之间（按 bbox[1] 排序）
        assert html.index("Heading One") < html.index(token1) < html.index("Text after image")
        assert html.index("Second page") < html.index(token2) < html.index("Text after second image")
        assert "<hr>" in html  # 跨页分隔保留
        assert 'class="pdf-reflow-figure"' in html

    def test_tiny_decorative_image_is_filtered(self, tmp_path):
        path = _make_pdf_with_images(tmp_path)
        with fitz.open(path) as doc:
            blocks = extract_pdf_blocks(doc)
            _, images = build_reflow_elements(doc, path, "Microsoft YaHei", 14, THEME_LIGHT)

        sizes = [(b["width"], b["height"]) for b in blocks if b.get("kind") == "image"]
        assert (4, 4) not in sizes
        assert all(w >= 8 and h >= 8 for w, h in sizes)
        assert len(images) == 2

    def test_build_reflow_html_keeps_p0_text_only_behavior(self, tmp_path):
        """P0 包装不产出 img，也不残留占位符。"""
        path = _make_pdf_with_images(tmp_path)
        with fitz.open(path) as doc:
            html = build_reflow_html(doc, "Microsoft YaHei", 14, THEME_LIGHT)

        assert "<img" not in html
        assert "OMNI_IMG" not in html
        assert "Heading One" in html


# ============================================================
# 4~5. 渲染器写盘 / 主题重建 / 清理
# ============================================================
class TestReflowRendererImages:
    def test_load_writes_images_and_close_cleans_dir(self, tmp_path, qapp):
        path = _make_pdf_with_images(tmp_path)
        renderer = PdfReflowRenderer()
        renderer.load(path)

        html = renderer.get_full_book_html()
        assert '<img src="file:/' in html
        srcs = re.findall(r'<img src="([^"]+)"', html)
        assert len(srcs) == 2
        assert all(src.startswith("file:///") for src in srcs)

        temp_dir = renderer._image_temp_dir
        assert temp_dir is not None and temp_dir.exists()
        written = list(temp_dir.glob("img_*"))
        assert len(written) == 2
        assert all(f.stat().st_size > 0 for f in written)
        assert all(Path(src.replace("file:///", "")).exists() for src in srcs)

        renderer.close()
        assert not temp_dir.exists()
        assert renderer.get_full_book_html() == ""

    def test_set_theme_keeps_valid_image_paths(self, tmp_path, qapp):
        path = _make_pdf_with_images(tmp_path)
        renderer = PdfReflowRenderer()
        renderer.load(path)

        light_html = renderer.get_full_book_html()
        light_srcs = re.findall(r'<img src="([^"]+)"', light_html)
        assert light_srcs

        renderer.set_theme(THEME_DARK)
        dark_html = renderer.get_full_book_html()
        dark_srcs = re.findall(r'<img src="([^"]+)"', dark_html)

        assert dark_srcs == light_srcs
        assert "#1e1e1e" in dark_html
        assert dark_html != light_html
        for src in dark_srcs:
            assert Path(src.replace("file:///", "")).exists()
        renderer.close()
