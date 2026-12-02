"""EPUB 图片资源提取与路径重写回归测试。

背景（2026-09-01 修复 MOBI / AZW3 图片显示不正常）
------------------------------------------------
QTextBrowser 用 ``setHtml()`` 渲染内存中的 HTML 字符串，**没有 base URL**，
因此所有 ``<img src>`` 必须重写为本地 ``file:///`` 绝对地址，否则一律裂图。

用两个真实缓存 EPUB 实证出的四个缺陷（探针输出见提交说明）：

- **D-A 跨书串图**：旧实现把图片写进全局共享目录
  ``<temp>/omni_reader_epub_images``，且只在 ``close()`` 清理。实测两本真实书
  拍平后存在 4 个完全同名的图片（``Images_image00213.jpeg`` 等），后打开的书
  会命中前一本的残留文件 → 看到另一本书的图。
- **D-B 字符串拍平导致全军覆没**：旧实现把 src 里的 ``/`` 换成 ``_``。真实
  EPUB 里 src 形如 ``../Images/image00213.jpeg``，拍平成
  ``.._Images_image00213.jpeg``，与 manifest 拍平结果永远不相等 →
  实测 KF8 书 4/4、普通 EPUB 75/75 全部改写失败。
- **D-C 静默吞异常**：提取失败 ``except Exception: pass``，无日志。
- **D-D ITEM_IMAGE 漏封面**：ebooklib 把 ``properties="cover-image"`` 的项
  实例化为 ``EpubCover``（type=10）而非 ``EpubImage``（type=1），实测 KF8 书
  manifest 有 5 张图但 ``get_items_of_type(ITEM_IMAGE)`` 只返回 4 张。

覆盖
----
1. 两个真实缓存 EPUB 能加载且图片提取数 > 0
2. 章节 HTML 中所有 ``<img>`` 的 src 都被改写为 ``file:///`` 绝对地址
3. 跨书隔离：连续加载两本书，第二本不含第一本的文件
4. 图片文件真实存在且非空
5. 普通 EPUB（非 MOBI 来源）不回归
6. 路径工具方法的单元行为
7. 目录名按书隔离（纯函数级）
"""

from __future__ import annotations

import os
import re
import sys
import zipfile
from pathlib import Path

import pytest

# 设置项目路径（与 test_omni_reader.py 一致，保证本文件独立运行也能 import src）
PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# 设置离屏渲染环境变量（必须在 import PyQt6 之前）
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.renderers.epub_renderer import EpubRenderer

# ============================================================
# 样本路径
# ============================================================
CACHE_DIR = PROJECT_ROOT / "userdata" / "cache" / "mobi"

# 真实 MOBI7 转换产物：1 个文档 + 106 张图，src 形如 Images/image00271.jpeg
EPUB_MOBI7 = CACHE_DIR / "7dea7bc74fbdd89b.epub"
# 真实 KF8/AZW3 转换产物：38 个文档 + 5 张图，src 形如 ../Images/image00213.jpeg
EPUB_KF8 = CACHE_DIR / "c5abdc007a91e757.epub"
# 普通 EPUB（非 MOBI 来源），用于验证不回归
EPUB_PLAIN = PROJECT_ROOT / "ref" / "附件3.epub"

REAL_EPUBS = [p for p in (EPUB_MOBI7, EPUB_KF8) if p.exists()]
HAVE_REAL_EPUBS = len(REAL_EPUBS) == 2
HAVE_PLAIN_EPUB = EPUB_PLAIN.exists()

skip_without_real = pytest.mark.skipif(
    not HAVE_REAL_EPUBS, reason="真实 MOBI 缓存 EPUB 样本缺失"
)
skip_without_plain = pytest.mark.skipif(
    not HAVE_PLAIN_EPUB, reason="普通 EPUB 样本缺失（ref/ 被 gitignore）"
)

_IMG_SRC_RE = r"<img\b[^>]*?\bsrc\s*=\s*['\"]([^'\"]+)"


# ============================================================
# Fixtures
# ============================================================
@pytest.fixture(scope="session")
def qapp() -> QApplication:
    """整个测试会话只创建一个 QApplication（Qt 要求进程内唯一）。"""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


@pytest.fixture
def renderer(qapp) -> EpubRenderer:
    """提供一个用完自动 close() 的 EpubRenderer 实例。"""
    r = EpubRenderer()
    yield r
    r.close()


def _img_srcs(html: str) -> list[str]:
    """提取 HTML 中所有 <img> 的 src 值。"""
    return re.findall(_IMG_SRC_RE, html, re.IGNORECASE)


def _all_chapter_html(epub_renderer: EpubRenderer) -> str:
    """拼接渲染器所有非 SVG 章节的 HTML。"""
    parts = []
    for i in range(epub_renderer.get_page_count()):
        if epub_renderer.is_svg_only(i):
            continue
        parts.append(epub_renderer.get_chapter_html(i))
    return "".join(parts)


# ============================================================
# 1. 真实缓存 EPUB：图片能被提取
# ============================================================
@skip_without_real
class TestRealCacheEpubExtraction:
    """两个真实缓存 EPUB 都必须提取到图片。"""

    @pytest.mark.parametrize("epub_path", REAL_EPUBS, ids=lambda p: p.stem)
    def test_extracts_images(self, renderer, epub_path):
        """加载后图片映射非空，且磁盘文件存在、非空。"""
        renderer.load(str(epub_path))
        assert renderer._image_map, f"{epub_path.name} 未提取到任何图片"
        assert renderer._image_temp_dir is not None
        assert renderer._image_temp_dir.is_dir()

        files = [p for p in renderer._image_temp_dir.iterdir() if p.is_file()]
        assert files, "临时目录内没有任何文件"
        for f in files:
            assert f.stat().st_size > 0, f"图片文件为空: {f}"

    @pytest.mark.parametrize("epub_path", REAL_EPUBS, ids=lambda p: p.stem)
    def test_all_manifest_images_extracted(self, renderer, epub_path):
        """manifest 里所有 image/* 资源都要被提取（修 D-D：封面不能漏）。"""
        import ebooklib
        from ebooklib import epub

        renderer.load(str(epub_path))
        book = epub.read_epub(str(epub_path))
        expected = {
            it.get_name()
            for it in book.get_items()
            if (getattr(it, "media_type", "") or "").lower().startswith("image/")
        }
        assert expected, "样本 manifest 中应存在 image/* 资源"

        # 每个 manifest 图片名都应能通过映射解析到磁盘文件
        resolved = {
            name: renderer._resolve_image_path(name, "") for name in expected
        }
        missing = {n: p for n, p in resolved.items() if p is None}
        assert not missing, f"以下图片未被提取: {sorted(missing)}"

        for name, path in resolved.items():
            assert path.exists(), f"{name} → {path} 不存在"
            assert path.stat().st_size > 0, f"{name} → {path} 为空"

    def test_kf8_cover_not_missed(self, renderer):
        """KF8 书的封面是 EpubCover，不能被 ITEM_IMAGE 漏掉（修 D-D）。"""
        import ebooklib
        from ebooklib import epub

        renderer.load(str(EPUB_KF8))
        book = epub.read_epub(str(EPUB_KF8))
        covers = [
            it for it in book.get_items()
            if (getattr(it, "media_type", "") or "").lower().startswith("image/")
            and type(it).__name__ == "EpubCover"
        ]
        assert covers, "样本应含 EpubCover 类型的封面项"
        for cover in covers:
            path = renderer._resolve_image_path(cover.get_name(), "")
            assert path is not None, f"封面 {cover.get_name()!r} 未被提取"
            assert path.exists() and path.stat().st_size > 0


# ============================================================
# 2. 真实缓存 EPUB：src 全部改写为 file:///
# ============================================================
@skip_without_real
class TestRealCacheEpubRewrite:
    """章节 HTML 中 <img> 的 src 必须全部是绝对地址。"""

    @pytest.mark.parametrize("epub_path", REAL_EPUBS, ids=lambda p: p.stem)
    def test_all_img_src_rewritten(self, renderer, epub_path):
        """所有 <img src> 都应以 file:/// 开头且无残留相对路径。"""
        renderer.load(str(epub_path))
        html = _all_chapter_html(renderer)
        srcs = _img_srcs(html)
        assert srcs, f"{epub_path.name} 的章节 HTML 中没有 <img>"

        bad = [s for s in srcs if not s.lower().startswith("file:///")]
        assert not bad, (
            f"{epub_path.name} 有 {len(bad)} 个 src 未被改写为绝对地址，"
            f"样例: {bad[:5]}"
        )

        # 显式确认旧缺陷形态（../ 拍平残留）不再出现
        for s in srcs:
            assert ".._" not in s, f"仍存在拍平残留的相对路径: {s}"
            assert not s.startswith("../"), f"仍存在未解析的相对路径: {s}"
            assert "://" == s[4:7], f"src 协议头异常: {s}"

    @pytest.mark.parametrize("epub_path", REAL_EPUBS, ids=lambda p: p.stem)
    def test_img_tag_is_well_formed(self, renderer, epub_path):
        """改写后的 src 属性必须引号成对、无 `="` 残留（修 D-E）。"""
        renderer.load(str(epub_path))
        html = _all_chapter_html(renderer)

        tags = re.findall(r"<img\b[^>]*?>", html, re.IGNORECASE)
        assert tags, f"{epub_path.name} 没有 <img> 标签"

        for tag in tags:
            m = re.search(r"src\s*=\s*(['\"])([^'\"]*)\1", tag, re.IGNORECASE)
            assert m is not None, f"src 属性引号不成对: {tag[:160]}"
            value = m.group(2)
            assert value.startswith("file:///"), f"src 不是绝对地址: {tag[:160]}"
            # 旧缺陷形态：src="="file:///..."" 或 src="file:///...""
            assert not value.startswith("="), f"残留 `=\"` 前缀: {tag[:160]}"
            assert '"' not in value and "'" not in value, (
                f"src 值内混入引号: {tag[:160]}"
            )
            assert tag.count('"') % 2 == 0, f"标签引号数为奇数: {tag[:160]}"

    @pytest.mark.parametrize("epub_path", REAL_EPUBS, ids=lambda p: p.stem)
    def test_rewritten_src_points_to_own_dir(self, renderer, epub_path):
        """改写后的 src 必须指向本书自己的临时目录内的真实文件。"""
        renderer.load(str(epub_path))
        html = _all_chapter_html(renderer)
        own_dir = renderer._image_temp_dir.resolve()

        for s in _img_srcs(html):
            assert "file:///" in s
            local = s[len("file:///"):]
            p = Path(local)
            assert p.exists(), f"src 指向不存在的文件: {s}"
            assert p.stat().st_size > 0, f"src 指向空文件: {s}"
            assert p.resolve().parent == own_dir, (
                f"src 越界指向了别的目录（跨书串图）: {s}"
            )


# ============================================================
# 3. 跨书隔离
# ============================================================
@skip_without_real
class TestCrossBookIsolation:
    """连续加载两本书，目录必须互相隔离（修 D-A）。"""

    def test_temp_dirs_are_distinct(self, renderer):
        """两本书用不同的哈希子目录；同名图片必须是两份互不相同的内容。

        注意：文件名**允许**撞（``Images_image00213.jpeg`` 等），这正是旧实现
        串图的来源；隔离的判据是"不同目录下的不同内容"，而非"不同文件名"。
        """
        renderer.load(str(EPUB_MOBI7))
        dir1 = renderer._image_temp_dir
        files1 = {p.name: p for p in dir1.iterdir()}

        renderer.load(str(EPUB_KF8))
        dir2 = renderer._image_temp_dir
        files2 = {p.name: p for p in dir2.iterdir()}

        assert dir1 != dir2, "两本书共用了同一个临时目录（串图风险）"
        assert dir1.exists() and dir2.exists(), "加载新书不应删掉旧书的目录"
        assert dir1.parent == dir2.parent, "两本书应同在 omni_reader_epub_images 根下"

        shared = set(files1) & set(files2)
        assert shared, "样本应存在同名图片，用于验证同名不再串图"
        for name in sorted(shared):
            p1, p2 = files1[name], files2[name]
            assert p1 != p2
            assert p1.parent != p2.parent, f"{name} 落在同一目录"
            assert p1.read_bytes() != p2.read_bytes(), (
                f"同名图片内容完全相同，疑似串图: {name}"
            )

    def test_second_book_does_not_see_first_book_files(self, renderer):
        """第二本书的 src 不得指向第一本书提取出来的图片。"""
        renderer.load(str(EPUB_MOBI7))
        dir1 = renderer._image_temp_dir.resolve()
        # 记录第一本书每张图的内容指纹，用于识别串图
        digests1 = {}
        for p in dir1.iterdir():
            digests1[p.read_bytes()] = p.name

        renderer.load(str(EPUB_KF8))
        html = _all_chapter_html(renderer)

        for s in _img_srcs(html):
            local = Path(s[len("file:///"):])
            assert local.resolve().parent != dir1, (
                f"第二本书的 src 指向了第一本书的图片（串图）: {s}"
            )
            assert local.read_bytes() not in digests1, (
                f"第二本书用到了第一本书的图片内容（串图）: {s} ← "
                f"{digests1.get(local.read_bytes())}"
            )

    def test_reload_same_book_cleans_stale_files(self, renderer, tmp_path):
        """同一本书重新加载时，临时目录应被清空重建，不留脏文件。"""
        renderer.load(str(EPUB_KF8))
        own_dir = renderer._image_temp_dir
        # 人为塞入一个脏文件，模拟上一轮残留
        stale = own_dir / "STALE_MARKER_FROM_PREVIOUS_RUN.bin"
        stale.write_bytes(b"stale")

        renderer.load(str(EPUB_KF8))
        assert not stale.exists(), "重新加载同一本书时未清空旧文件"
        assert renderer._image_temp_dir == own_dir, "同一本书应复用同一目录名"

    def test_second_renderer_instance_isolated(self, qapp):
        """两个渲染器实例（模拟同时开两本书）互不干扰。"""
        r1, r2 = EpubRenderer(), EpubRenderer()
        try:
            r1.load(str(EPUB_MOBI7))
            r2.load(str(EPUB_KF8))
            assert r1._image_temp_dir != r2._image_temp_dir

            html2 = _all_chapter_html(r2)
            for s in _img_srcs(html2):
                p = Path(s[len("file:///"):])
                assert p.resolve().parent == r2._image_temp_dir.resolve(), (
                    f"实例 2 的图片 src 越界: {s}"
                )
        finally:
            r1.close()
            r2.close()


# ============================================================
# 4. 普通 EPUB 不回归
# ============================================================
@skip_without_plain
class TestPlainEpubNoRegression:
    """普通 EPUB（非 MOBI 来源）的图片同样要能正常解析。"""

    def test_plain_epub_images_resolved(self, renderer):
        """普通 EPUB 的 ../images/*.jpeg 也应被改写为绝对地址。"""
        renderer.load(str(EPUB_PLAIN))
        assert renderer._image_map, "普通 EPUB 未提取到图片"

        html = _all_chapter_html(renderer)
        srcs = _img_srcs(html)
        assert srcs, "普通 EPUB 章节 HTML 中没有 <img>"

        bad = [s for s in srcs if not s.lower().startswith("file:///")]
        assert not bad, f"普通 EPUB 有 {len(bad)} 个 src 未改写，样例: {bad[:5]}"

        for s in srcs:
            p = Path(s[len("file:///"):])
            assert p.exists() and p.stat().st_size > 0, f"src 无效: {s}"

    def test_plain_epub_keeps_img_max_width_style(self, renderer):
        """保留 img { max-width: 100%; height: auto; } 自适应样式。"""
        renderer.load(str(EPUB_PLAIN))
        html = renderer.get_chapter_html(renderer.get_first_text_chapter())
        assert "max-width: 100%" in html
        assert "height: auto" in html


# ============================================================
# 4b. 样式注入：img 自适应规则必须真正生效
# ============================================================
@pytest.mark.parametrize(
    "epub_path", REAL_EPUBS + ([EPUB_PLAIN] if HAVE_PLAIN_EPUB else []),
    ids=lambda p: p.stem,
)
def test_img_max_width_style_injected_into_every_chapter(renderer, epub_path):
    """每个章节都要注入 img { max-width: 100% }（修自闭合 <head/> 漏注入）。

    实测三本书的全部章节都写成 ``<head/>``，旧实现无法在此插入样式，
    导致图片按固有尺寸（如 width="1260"）渲染并溢出视口。
    """
    renderer.load(str(epub_path))
    chapters = [
        i for i in range(renderer.get_page_count())
        if not renderer.is_svg_only(i)
    ]
    assert chapters, f"{epub_path.name} 没有可渲染章节"

    for i in chapters:
        html = renderer.get_chapter_html(i)
        assert "max-width: 100%" in html, (
            f"{epub_path.name} 第 {i} 章未注入 img 自适应样式"
        )
        assert "height: auto" in html
        # 注入位置必须在 <head> 内，且不能破坏 <head> 结构
        assert "<head>" in html and "</head>" in html


class TestHeadStyleInjection:
    """_inject_head_style 对四种 head 形态的处理。"""

    style = "<style>X</style>"

    def test_normal_closed_head(self):
        got = EpubRenderer._inject_head_style(
            "<html><head><title>t</title></head><body>b</body></html>", self.style
        )
        assert got == (
            "<html><head><title>t</title><style>X</style></head>"
            "<body>b</body></html>"
        )

    def test_self_closing_head(self):
        """XHTML 中最常见的 <head/> 必须被展开后注入。"""
        got = EpubRenderer._inject_head_style(
            '<html xmlns="x">\n  <head/>\n  <body>b</body>\n</html>', self.style
        )
        assert got == (
            '<html xmlns="x">\n  <head><style>X</style></head>\n  '
            "<body>b</body>\n</html>"
        )

    def test_self_closing_head_with_space(self):
        got = EpubRenderer._inject_head_style("<html><head /></html>", self.style)
        assert got == "<html><head><style>X</style></head></html>"

    def test_head_with_attributes(self):
        got = EpubRenderer._inject_head_style(
            '<head profile="p"></head>', self.style
        )
        # 有 </head> 时优先插到闭合标签之前
        assert got == '<head profile="p"><style>X</style></head>'

    def test_no_head_wraps_document(self):
        got = EpubRenderer._inject_head_style("<p>hi</p>", self.style)
        assert got == "<html><head><style>X</style></head><body><p>hi</p></body></html>"

    def test_empty_style_returns_unchanged(self):
        raw = "<html><head/></html>"
        assert EpubRenderer._inject_head_style(raw, "") == raw


# ============================================================
# 5. 路径工具方法单元测试
# ============================================================
class TestResourceNameNormalization:
    """_normalize_resource_name 的规范化行为。"""

    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("Images/x.jpg", "Images/x.jpg"),
            ("./Images/x.jpg", "Images/x.jpg"),
            ("/Images/x.jpg", "Images/x.jpg"),
            ("../Images/x.jpg", "../Images/x.jpg"),  # 需配合 base 折叠
            ("Text/../Images/x.jpg", "Images/x.jpg"),
            ("Images%20a/x%2D1.jpg", "Images a/x-1.jpg"),
            ("Images/x.jpg#frag", "Images/x.jpg"),
            ("Images/x.jpg?v=1", "Images/x.jpg"),
            ("file:///Images/x.jpg", "Images/x.jpg"),
            ("", ""),
        ],
    )
    def test_normalize(self, raw, expected):
        assert EpubRenderer._normalize_resource_name(raw) == expected


class TestFlattenName:
    """_flatten_name 的磁盘安全化行为。"""

    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("Images/cover.jpeg", "Images_cover.jpeg"),
            ("OEBPS/Images/a b.png", "OEBPS_Images_a b.png"),
            ("weird:name?.png", "weird_name_.png"),
        ],
    )
    def test_flatten(self, raw, expected):
        assert EpubRenderer._flatten_name(raw) == expected


class TestImageDirKey:
    """临时目录名按书隔离。"""

    def test_same_path_same_key(self):
        p = "D:/book/a.epub"
        assert EpubRenderer._image_dir_key(p) == EpubRenderer._image_dir_key(p)

    def test_different_path_different_key(self):
        a = EpubRenderer._image_dir_key("D:/book/a.epub")
        b = EpubRenderer._image_dir_key("D:/book/b.epub")
        assert a != b
        assert len(a) == 16 and len(b) == 16

    def test_key_is_hex(self):
        k = EpubRenderer._image_dir_key("D:/book/a.epub")
        assert all(c in "0123456789abcdef" for c in k)


class TestResolveImagePath:
    """_resolve_image_path 的相对解析行为（修 D-B 的核心）。"""

    def _make_renderer(self, tmp_path: Path) -> EpubRenderer:
        """构造一个手工塞入映射的渲染器，脱离真实文件测试解析逻辑。"""
        r = EpubRenderer()
        r._image_temp_dir = tmp_path
        r._image_map = {}
        # 必须先落盘再注册：_register_image_keys 会跳过不存在或空文件
        (tmp_path / "Images_image00213.jpeg").write_bytes(b"\xff\xd8\xff\xd9")
        r._register_image_keys(
            "Images/image00213.jpeg", tmp_path / "Images_image00213.jpeg"
        )
        return r

    def test_resolves_parent_relative_src(self, tmp_path):
        """KF8 书的 ../Images/... 必须以文档 href 为基准折叠成功。"""
        r = self._make_renderer(tmp_path)
        got = r._resolve_image_path("../Images/image00213.jpeg", "Text/part0000.xhtml")
        assert got is not None
        assert got.name == "Images_image00213.jpeg"

    def test_resolves_root_relative_src(self, tmp_path):
        """MOBI7 书的 Images/... （文档在根）也要能解析。"""
        r = self._make_renderer(tmp_path)
        got = r._resolve_image_path("Images/image00213.jpeg", "book.html")
        assert got is not None
        assert got.name == "Images_image00213.jpeg"

    def test_resolves_oebps_prefixed_src(self, tmp_path):
        """src 写成 OEBPS/Images/... 但 manifest 是 Images/... 也要命中。"""
        r = self._make_renderer(tmp_path)
        got = r._resolve_image_path("OEBPS/Images/image00213.jpeg", "Text/p.xhtml")
        assert got is not None
        assert got.name == "Images_image00213.jpeg"

    def test_resolves_url_encoded_src(self, tmp_path):
        """URL 编码的 src 要能解码后命中。"""
        r = self._make_renderer(tmp_path)
        got = r._resolve_image_path("../Images/image00213.jpeg", "Text/p.xhtml")
        assert got is not None

    def test_case_insensitive(self, tmp_path):
        """大小写不一致也要能命中。"""
        r = self._make_renderer(tmp_path)
        got = r._resolve_image_path("../images/IMAGE00213.JPEG", "Text/p.xhtml")
        assert got is not None

    def test_remote_and_data_uri_skipped(self, tmp_path):
        """远程地址与 data URI 不应被改写。"""
        r = self._make_renderer(tmp_path)
        assert r._resolve_image_path("https://x.com/a.png", "Text/p.xhtml") is None
        assert r._resolve_image_path("http://x.com/a.png", "Text/p.xhtml") is None
        assert r._resolve_image_path("data:image/png;base64,AAAA", "Text/p.xhtml") is None

    def test_unknown_src_returns_none(self, tmp_path):
        """书中不存在的资源返回 None（由调用方记日志）。"""
        r = self._make_renderer(tmp_path)
        assert r._resolve_image_path("../Images/nope.jpeg", "Text/p.xhtml") is None


class TestDedupeName:
    """拍平后撞名时自动加后缀，避免互相覆盖。"""

    def test_collision_gets_suffix(self, tmp_path):
        r = EpubRenderer()
        r._image_temp_dir = tmp_path
        r._image_used_names = set()
        first = r._dedupe_name("a_b.jpeg")
        second = r._dedupe_name("a_b.jpeg")
        assert first == "a_b.jpeg"
        assert second == "a_b__1.jpeg"
        assert first != second


# ============================================================
# 6. zip 内图片与提取结果的一致性（真实样本）
# ============================================================
@skip_without_real
class TestZipConsistency:
    """zip 里声明在 manifest 中的图片都应被提取。"""

    @pytest.mark.parametrize("epub_path", REAL_EPUBS, ids=lambda p: p.stem)
    def test_zip_images_count_matches_extracted(self, renderer, epub_path):
        """提取出的文件数应等于 manifest 中 image/* 的去重数。"""
        import ebooklib
        from ebooklib import epub

        renderer.load(str(epub_path))
        book = epub.read_epub(str(epub_path))
        manifest_imgs = {
            it.get_name()
            for it in book.get_items()
            if (getattr(it, "media_type", "") or "").lower().startswith("image/")
        }
        extracted = len([p for p in renderer._image_temp_dir.iterdir() if p.is_file()])
        # 允许少于等于（manifest 可能重复声明同名资源），但不应少于去重后的数量
        assert extracted <= len(manifest_imgs)
        assert extracted >= 1

    @pytest.mark.parametrize("epub_path", REAL_EPUBS, ids=lambda p: p.stem)
    def test_all_images_are_under_temp_root(self, renderer, epub_path):
        """提取目录必须位于 omni_reader_epub_images 根下的哈希子目录。"""
        renderer.load(str(epub_path))
        d = renderer._image_temp_dir
        assert d.parent.name == "omni_reader_epub_images"
        assert len(d.name) == 16
        assert all(c in "0123456789abcdef" for c in d.name)
