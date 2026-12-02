"""MOBI / AZW3 支持测试（内嵌 mobi 库转换链路）。

覆盖：
- 头部探测（类型 / DRM / 编码）
- MOBI7 → EPUB 打包时 media-type 改写（ebooklib 仅识别 xhtml+xml）
- 文件哈希缓存键（修缺陷 D-2：避免同名不同书串缓存）
- 元数据提取（修缺陷 D-1）
- calibre 回退路径
- 真实样本端到端（若样本存在，否则跳过）

这些测试需要项目依赖 ``mobi`` 库（已在 venv 安装）。
"""

from __future__ import annotations

import os
import struct
import subprocess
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

from src.core import mobi_converter
from src.core.book_manager import (
    Book,
    _extract_mobi_metadata,
    open_book,
)
from src.core.converter import (
    convert_mobi_to_readable,
    is_calibre_available,
)
from src.core.mobi_converter import (
    MobiDrmError,
    MobiKind,
    _pack_mobi7_as_epub,
    probe_header,
)
from src.utils.crypto_utils import compute_file_hash
from src.utils.path_utils import get_cache_dir


# ============================================================
# 真实样本路径（缺失则跳过，便于 CI 运行）
# ============================================================
SAMPLE_MOBI = Path(
    r"D:/book/财务/肖星的财务思维课 (肖星) (z-library.sk, 1lib.sk, z-lib.sk).mobi"
)
SAMPLE_AZW3 = Path(
    r"D:/book/甲骨文/甲骨文丛书【单册】/147 道德政治：自由派和保守派如何思考.azw3"
)
HAVE_SAMPLES = SAMPLE_MOBI.exists() and SAMPLE_AZW3.exists()

skip_without_samples = pytest.mark.skipif(
    not HAVE_SAMPLES, reason="真实 MOBI/AZW3 样本缺失"
)


# ============================================================
# 合成 MOBI 头（无需真实文件即可测试探测逻辑）
# ============================================================

def _build_mobi_bytes(*, drm: bool) -> bytes:
    """构造一个最小可解析的 PDB/MOBI 头字节串。

    Args:
        drm: 是否标记为带 DRM（加密字段置 1）

    Returns:
        可经 ``probe_header`` 解析的字节串
    """
    data = bytearray(600)
    data[60:64] = b"BOOK"      # PDB type
    data[64:68] = b"MOBI"      # PDB creator
    struct.pack_into(">H", data, 76, 1)   # num_records
    rec0 = 200
    struct.pack_into(">I", data, 78, rec0)  # record0 offset

    # PalmDOC 头（record0 起始 16 字节）
    struct.pack_into(">H", data, rec0 + 0, 1)        # compression
    struct.pack_into(">I", data, rec0 + 4, 100)      # text_length
    struct.pack_into(">H", data, rec0 + 8, 1)        # record_count
    struct.pack_into(">H", data, rec0 + 12, 1 if drm else 0)  # encryption

    # MOBI 头（record0 + 16）
    m = rec0 + 16
    data[m:m + 4] = b"MOBI"
    struct.pack_into(">I", data, m + 4, 232)     # header length
    struct.pack_into(">I", data, m + 8, 2)       # mobi_type
    struct.pack_into(">I", data, m + 12, 65001)  # encoding (utf-8)
    struct.pack_into(">I", data, m + 20, 8)      # file_version >= 8 → KF8
    struct.pack_into(">I", data, m + 112, 0)     # exth_flags
    # DRM 字段（m + 152）：drm_offset 非 DRm 置 0xFFFFFFFF，其余置 0。
    # 注意：drm_count / drm_size 必须为 0，否则会误判 has_drm（>0）。
    struct.pack_into(">I", data, m + 152, 0xFFFFFFFF if not drm else 0)
    struct.pack_into(">I", data, m + 156, 0)     # drm_count
    struct.pack_into(">I", data, m + 160, 0)     # drm_size
    struct.pack_into(">I", data, m + 164, 0)     # drm_flags
    struct.pack_into(">I", data, m + 68, 0)      # full_name_off
    struct.pack_into(">I", data, m + 72, 0)      # full_name_len
    return bytes(data)


# ============================================================
# 1. 头部探测
# ============================================================

class TestProbeHeader:
    """测试 PDB/MOBI 头探测。"""

    def test_probe_non_mobi_returns_unknown(self, tmp_path):
        """非 MOBI 字节串应标记 raw_error 且类型 UNKNOWN。"""
        p = tmp_path / "not_a_mobi.bin"
        p.write_bytes(b"this is definitely not a mobi file at all")
        header = probe_header(p)
        assert header.kind == MobiKind.UNKNOWN
        assert header.raw_error

    def test_probe_drm_detected(self, tmp_path):
        """带加密字段的文件应被识别为 DRM。"""
        f = tmp_path / "drm.mobi"
        f.write_bytes(_build_mobi_bytes(drm=True))
        header = probe_header(f)
        assert header.has_drm is True
        assert header.kind == MobiKind.UNKNOWN

    def test_probe_non_drm_no_error(self, tmp_path):
        """无 DRM 文件应正常解析（无 raw_error）。"""
        f = tmp_path / "clean.mobi"
        f.write_bytes(_build_mobi_bytes(drm=False))
        header = probe_header(f)
        assert header.has_drm is False
        assert header.raw_error == ""
        assert header.encoding == "utf-8"


# ============================================================
# 2. MOBI7 → EPUB 打包（media-type 改写）
# ============================================================

class TestMobi7Pack:
    """测试 MOBI7 解包目录打包为 EPUB 时改写 media-type。"""

    def test_pack_rewrites_html_media_type(self, tmp_path):
        """content.opf 中 text/html 应被改写为 application/xhtml+xml。"""
        root = tmp_path / "unpacked"
        root.mkdir()
        (root / "book.html").write_text("<html><body>hi</body></html>")
        (root / "content.opf").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<package xmlns="http://www.idpf.org/2007/opf" version="2.0" '
            'unique-identifier="id">\n'
            '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
            '    <dc:identifier id="id">urn:test</dc:identifier>\n'
            '    <dc:title>Test</dc:title>\n'
            "  </metadata>\n"
            "  <manifest>\n"
            '    <item id="p1" href="book.html" media-type="text/html"/>\n'
            "  </manifest>\n"
            "  <spine>\n"
            '    <itemref idref="p1"/>\n'
            "  </spine>\n"
            "</package>\n"
        )
        out = tmp_path / "out.epub"
        _pack_mobi7_as_epub(root, out)
        assert out.exists()

        import ebooklib
        from ebooklib import epub

        book = epub.read_epub(str(out))
        # 改写后 ebooklib 应能识别到文档项（类型 9）
        docs = book.get_items_of_type(9)
        assert len(list(docs)) >= 1

    def test_pack_missing_opf_raises(self, tmp_path):
        """缺少 content.opf 应抛出 MobiConvertError。"""
        root = tmp_path / "empty"
        root.mkdir()
        out = tmp_path / "out.epub"
        with pytest.raises(mobi_converter.MobiConvertError):
            _pack_mobi7_as_epub(root, out)


# ============================================================
# 3. 缓存键（文件哈希，修缺陷 D-2）
# ============================================================

class TestCacheKey:
    """测试转换产物按文件哈希缓存，不按文件名。"""

    @skip_without_samples
    def test_cache_by_hash_miss_then_hit(self):
        """首次转换未命中缓存，再次调用命中缓存。"""
        cache = get_cache_dir() / "mobi"
        key = compute_file_hash(SAMPLE_AZW3)
        for suffix in (".epub", ".pdf"):
            c = cache / f"{key}{suffix}"
            if c.exists():
                c.unlink()

        first = mobi_converter.convert_mobi(SAMPLE_AZW3)
        assert first.cached is False
        second = mobi_converter.convert_mobi(SAMPLE_AZW3)
        assert second.cached is True
        assert first.path == second.path


# ============================================================
# 4. 元数据提取（修缺陷 D-1）
# ============================================================

class TestMetadata:
    """测试 MOBI/AZW3 元数据提取。"""

    @skip_without_samples
    def test_extract_mobi_metadata_real(self):
        """真实样本应提取到书名与作者，而非仅文件名。"""
        meta = _extract_mobi_metadata(str(SAMPLE_MOBI))
        assert meta["title"]
        assert meta["author"]
        assert "肖星" in meta["author"]

    @skip_without_samples
    def test_extract_azw3_metadata_real(self):
        meta = _extract_mobi_metadata(str(SAMPLE_AZW3))
        assert meta["title"]
        assert meta["author"]


# ============================================================
# 5. calibre 回退路径
# ============================================================

class TestCalibreFallback:
    """测试 mobi 库不可用时回退 calibre。"""

    def test_fallback_to_calibre(self, monkeypatch, tmp_path):
        """mobi 不可用但 calibre 可用时，应调用 calibre 并产出 epub。"""
        import src.core.converter as conv

        # converter 在调用时才 `from src.core import mobi_converter`，
        # 因此直接对模块打补丁即可生效。
        monkeypatch.setattr(
            mobi_converter, "is_available", lambda: False
        )
        monkeypatch.setattr(
            conv, "_find_ebook_convert", lambda: "fake-ebook-convert"
        )

        def fake_run(cmd, **kwargs):
            # 写出伪 EPUB 产物
            Path(cmd[2]).write_text("<epub/>")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        monkeypatch.setattr(subprocess, "run", fake_run)

        path, fmt = convert_mobi_to_readable("x.mobi")
        assert fmt == "epub"
        assert Path(path).exists()

    def test_both_unavailable_raises(self, monkeypatch):
        """mobi 与 calibre 均不可用时抛出 RuntimeError。"""
        import src.core.converter as conv

        monkeypatch.setattr(
            mobi_converter, "is_available", lambda: False
        )
        monkeypatch.setattr(conv, "_find_ebook_convert", lambda: None)

        with pytest.raises(RuntimeError, match="calibre"):
            convert_mobi_to_readable("x.mobi")


# ============================================================
# 6. DRM 显式失败（修缺陷 D-4 的一部分）
# ============================================================

class TestDrmFailure:
    """测试带 DRM 文件显式抛错而非静默降级。"""

    def test_convert_drm_raises(self, tmp_path):
        f = tmp_path / "drm.mobi"
        f.write_bytes(_build_mobi_bytes(drm=True))
        with pytest.raises(MobiDrmError):
            mobi_converter.convert_mobi(f)


# ============================================================
# 7. 真实样本端到端
# ============================================================

class TestRealSamples:
    """真实样本端到端打开（缺失则跳过）。"""

    @skip_without_samples
    def test_open_mobi_sample(self):
        book = open_book(str(SAMPLE_MOBI))
        assert isinstance(book, Book)
        assert book.format == "epub"
        assert book.title
        assert book.author
        assert Path(book.file_path).exists()

    @skip_without_samples
    def test_open_azw3_sample(self):
        book = open_book(str(SAMPLE_AZW3))
        assert book.format == "epub"
        assert book.title
        assert book.author
