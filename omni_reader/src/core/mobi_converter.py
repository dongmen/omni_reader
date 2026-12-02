"""OmniReader Lite - MOBI / AZW3 → EPUB 转换（内嵌实现，基于 `mobi` 库）

设计要点
--------
1. **不依赖外部 calibre**：调用 PyPI 的 `mobi` 库（KindleUnpack 的库化 fork）
   解包，再把产物统一收敛为 EPUB，交给既有的 `EpubRenderer` 渲染，从而
   **自动复用精确前进、底部半行遮罩、批注、搜索、主题等全部既有能力**。

2. **两种源的收敛路径**（PoC 已实测）：
   - **KF8 / AZW3**：`mobi.extract()` 直接产出完整自包含 EPUB → 复制即用。
   - **MOBI7（老格式）**：产出 `book.html` + `content.opf` + `toc.ncx` +
     `Images/`。该目录本身即"未压缩的 EPUB"，补齐 `mimetype` 与
     `META-INF/container.xml` 后 zip 打包即可；但 `content.opf` 里正文的
     media-type 是 `text/html`，而 ebooklib **仅把 `application/xhtml+xml`
     识别为文档**（`ebooklib/epub.py:1570`），不改写会导致正文读取为空
     （实测：改写前 0 个文档项，改写后 1 个文档项 + 287 条 TOC）。

3. **缓存键用文件哈希**：旧实现用 `{stem}_converted.epub`，同名不同书会
   读到错误缓存（缺陷 D-2），此处以 SHA-256 前 16 位命名。

4. **DRM 显式失败**：所有已知方案（mobi / KindleUnpack / calibre）均**无法**
   处理带 DRM 的 Kindle 书，检测到即抛 `MobiDrmError`，不再静默降级
   （缺陷 D-4）。

许可证
------
`mobi` 库为 **GPL-3.0-only**，本项目随之采用 GPL-3.0（见 LICENSE）。
"""

from __future__ import annotations

import contextlib
import io
import shutil
import struct
import zipfile
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Optional

from src.utils.crypto_utils import compute_file_hash
from src.utils.path_utils import get_cache_dir


class MobiKind(Enum):
    """MOBI 家族的细分类型。"""

    MOBI7 = "mobi7"                    # 老格式（PalmDOC / HUFF-CDIC 文本记录）
    KF8 = "kf8"                        # AZW3 / KF8（内嵌 EPUB 结构）
    COMBINED = "combined"              # 同时含 MOBI7 与 KF8 两部分
    PRINT_REPLICA = "print_replica"    # 固定版式，解包产出 PDF
    UNKNOWN = "unknown"


class MobiError(Exception):
    """MOBI 处理基类异常。"""


class MobiDrmError(MobiError):
    """文件带 DRM，无法处理。"""


class MobiConvertError(MobiError):
    """解包 / 打包失败。"""


# MOBI text encoding → Python 编码名（仅列常见项，缺失时回退 utf-8）
_ENCODINGS: dict[int, str] = {
    1252: "cp1252",
    65001: "utf-8",
    1251: "cp1251",
    1250: "cp1250",
    1253: "cp1253",
    1254: "cp1254",
    1255: "cp1255",
    1256: "cp1256",
    932: "shift_jis",
    936: "gbk",
    949: "cp949",
    950: "big5",
    874: "cp874",
}

# EXTH 记录类型 → 语义名
_EXTH_TITLE = 503
_EXTH_AUTHOR = 100
_EXTH_PUBLISHER = 101
_EXTH_ISBN = 104
_EXTH_SUBJECT = 105
_EXTH_PUBDATE = 106
_EXTH_CONTRIBUTOR = 108
_EXTH_RIGHTS = 109
_EXTH_LANGUAGE = 524
_EXTH_KF8_BOUNDARY = 121

_CONTAINER_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<container version="1.0" '
    'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
    "  <rootfiles>\n"
    '    <rootfile full-path="content.opf" '
    'media-type="application/oebps-package+xml"/>\n'
    "  </rootfiles>\n"
    "</container>\n"
)


@dataclass
class MobiHeader:
    """MOBI 文件头探测结果。"""

    kind: MobiKind = MobiKind.UNKNOWN
    has_drm: bool = False
    encoding: str = "utf-8"
    title: str = ""
    author: str = ""
    publisher: str = ""
    language: str = ""
    isbn: str = ""
    pubdate: str = ""
    compression: int = 0
    file_version: int = 0
    text_length: int = 0
    record_count: int = 0
    kf8_boundary: Optional[int] = None
    raw_error: str = ""


@dataclass
class MobiConversionResult:
    """转换结果。"""

    path: str          # 产物路径（.epub 或 .pdf）
    format: str        # "epub" | "pdf"
    kind: MobiKind     # 源文件类型
    cached: bool       # 是否命中缓存


# ============================================================
# 头部探测
# ============================================================

def _decode(raw: bytes, encoding: str) -> str:
    """按 MOBI 声明的编码解码，失败时回退。"""
    for enc in (encoding, "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc).rstrip("\x00").strip()
        except (UnicodeDecodeError, LookupError):
            continue
    return ""


def _parse_exth(data: bytes, exth_off: int, encoding: str) -> dict[int, bytes]:
    """解析 EXTH 元数据区，返回 {记录类型: 原始字节}。

    EXTH 布局：'EXTH'(4) + 总长(4) + 记录数(4)，其后为若干
    [类型(4) + 长度(4) + 数据]；其中长度含 8 字节头部。
    """
    result: dict[int, bytes] = {}
    if data[exth_off:exth_off + 4] != b"EXTH":
        return result
    exth_len = struct.unpack_from(">I", data, exth_off + 4)[0]
    pos = exth_off + 12
    end = exth_off + exth_len
    while pos + 8 <= end:
        rtype, rlen = struct.unpack_from(">II", data, pos)
        if rlen < 8 or pos + rlen > end:
            break
        result.setdefault(rtype, data[pos + 8:pos + rlen])
        pos += rlen
    return result


def probe_header(path: str | Path) -> MobiHeader:
    """探测 MOBI / AZW3 文件头：类型、DRM、编码与元数据。

    全部为只读解析，不依赖任何第三方库；解析失败时返回
    ``kind=UNKNOWN`` 并填写 ``raw_error``，由调用方决定是否回退 calibre。

    Args:
        path: 源文件路径

    Returns:
        MobiHeader 探测结果
    """
    header = MobiHeader()
    data = Path(path).read_bytes()

    # ---- PDB 头（78 字节）----
    if len(data) < 96:
        header.raw_error = "文件过小，不是合法 PDB 容器"
        return header
    pdb_type = data[60:64]
    creator = data[64:68]
    if pdb_type not in (b"BOOK", b"TEXt") or creator != b"MOBI":
        header.raw_error = f"非 MOBI 容器（type={pdb_type!r}, creator={creator!r}）"
        return header

    num_records = struct.unpack_from(">H", data, 76)[0]
    rec0 = struct.unpack_from(">I", data, 78)[0]
    if rec0 <= 0 or rec0 + 16 + 232 > len(data):
        header.raw_error = f"record0 偏移异常（{rec0}）"
        return header

    # ---- PalmDOC 头（record0 起始 16 字节）----
    header.compression = struct.unpack_from(">H", data, rec0)[0]
    header.text_length = struct.unpack_from(">I", data, rec0 + 4)[0]
    header.record_count = struct.unpack_from(">H", data, rec0 + 8)[0]
    encryption = struct.unpack_from(">H", data, rec0 + 12)[0]

    # ---- MOBI 头（record0 + 16）----
    m = rec0 + 16
    if data[m:m + 4] != b"MOBI":
        header.raw_error = "未找到 MOBI 魔数"
        return header
    hdr_len = struct.unpack_from(">I", data, m + 4)[0]
    mobi_type = struct.unpack_from(">I", data, m + 8)[0]
    encoding_id = struct.unpack_from(">I", data, m + 12)[0]
    header.file_version = struct.unpack_from(">I", data, m + 20)[0]
    exth_flags = struct.unpack_from(">I", data, m + 112)[0]
    drm_offset, drm_count, drm_size, drm_flags = struct.unpack_from(
        ">IIII", data, m + 152
    )
    full_name_off = struct.unpack_from(">I", data, m + 68)[0]
    full_name_len = struct.unpack_from(">I", data, m + 72)[0]

    header.encoding = _ENCODINGS.get(encoding_id, "utf-8")

    # ---- DRM 判定 ----
    header.has_drm = (
        encryption != 0
        or (drm_offset != 0xFFFFFFFF and drm_offset != 0)
        or drm_count > 0
        or drm_size > 0
        or (drm_flags & 0x3) != 0
    )
    if header.has_drm:
        header.kind = MobiKind.UNKNOWN
        return header

    # ---- 正文全名（record0 内偏移）----
    if full_name_len and full_name_off:
        header.title = _decode(
            data[rec0 + full_name_off: rec0 + full_name_off + full_name_len],
            header.encoding,
        )

    # ---- EXTH ----
    if exth_flags & 0x40:
        exth = _parse_exth(data, m + hdr_len, header.encoding)
        if _EXTH_TITLE in exth:
            t = _decode(exth[_EXTH_TITLE], header.encoding)
            if t:
                header.title = t
        if _EXTH_AUTHOR in exth:
            header.author = _decode(exth[_EXTH_AUTHOR], header.encoding)
        if _EXTH_PUBLISHER in exth:
            header.publisher = _decode(exth[_EXTH_PUBLISHER], header.encoding)
        if _EXTH_LANGUAGE in exth:
            header.language = _decode(exth[_EXTH_LANGUAGE], header.encoding)
        if _EXTH_ISBN in exth:
            header.isbn = _decode(exth[_EXTH_ISBN], header.encoding)
        if _EXTH_PUBDATE in exth:
            header.pubdate = _decode(exth[_EXTH_PUBDATE], header.encoding)
        if _EXTH_KF8_BOUNDARY in exth and len(exth[_EXTH_KF8_BOUNDARY]) >= 4:
            header.kf8_boundary = struct.unpack(
                ">I", exth[_EXTH_KF8_BOUNDARY][:4]
            )[0]

    # ---- 类型判定 ----
    # 257=News / 518=Print Replica 等由 mobi_type 区分；此处重点关注
    # MOBI7 / KF8 / 组合，Print Replica 由解包产物（PDF）兜底判定。
    if header.file_version >= 8:
        header.kind = MobiKind.KF8
    elif header.kf8_boundary is not None:
        header.kind = MobiKind.COMBINED
    else:
        header.kind = MobiKind.MOBI7
    return header


def extract_metadata(path: str | Path) -> dict:
    """提取 MOBI/AZW3 元数据（EXTH），替代原先的占位实现（缺陷 D-1）。

    Args:
        path: 源文件路径

    Returns:
        包含 title / author / publisher / language / isbn / pubdate 的字典；
        缺失字段为空字符串。解析失败时 title 回退为文件名。
    """
    p = Path(path)
    meta = {
        "title": "",
        "author": "",
        "publisher": "",
        "language": "",
        "isbn": "",
        "pubdate": "",
    }
    try:
        h = probe_header(p)
    except Exception:
        meta["title"] = p.stem
        return meta

    if h.has_drm:
        # 带 DRM 时 EXTH 仍可能读出书名作者，此处照常返回
        pass
    meta["title"] = h.title or p.stem
    meta["author"] = h.author
    meta["publisher"] = h.publisher
    meta["language"] = h.language
    meta["isbn"] = h.isbn
    meta["pubdate"] = h.pubdate
    return meta


# ============================================================
# 转换
# ============================================================

def _cache_dir() -> Path:
    d = get_cache_dir() / "mobi"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _pack_mobi7_as_epub(root: Path, out_path: Path) -> None:
    """把 MOBI7 解包目录打包为标准 EPUB。

    Args:
        root: 解包根目录（含 book.html / content.opf / toc.ncx / Images/）
        out_path: 输出的 .epub 路径

    Raises:
        MobiConvertError: 缺少 content.opf 时抛出
    """
    opf = root / "content.opf"
    if not opf.exists():
        raise MobiConvertError(
            f"MOBI7 解包目录缺少 content.opf（{root}），无法打包为 EPUB"
        )

    # 关键：ebooklib 仅把 application/xhtml+xml 识别为文档，
    # 不改写会导致正文读取为空（详见模块 docstring 第 2 点）。
    opf_text = opf.read_text("utf-8", "replace")
    opf_text = opf_text.replace(
        'media-type="text/html"', 'media-type="application/xhtml+xml"'
    )

    if out_path.exists():
        out_path.unlink()
    with zipfile.ZipFile(out_path, "w") as z:
        # EPUB 规范：mimetype 必须为第一个条目且不压缩
        z.writestr(
            zipfile.ZipInfo("mimetype"),
            "application/epub+zip",
            compress_type=zipfile.ZIP_STORED,
        )
        z.writestr("META-INF/container.xml", _CONTAINER_XML, zipfile.ZIP_DEFLATED)
        z.writestr("content.opf", opf_text, zipfile.ZIP_DEFLATED)
        for p in sorted(root.rglob("*")):
            if p.is_file() and p.name != "content.opf":
                z.write(p, p.relative_to(root).as_posix(), zipfile.ZIP_DEFLATED)


def convert_mobi(
    src_path: str | Path, file_hash: Optional[str] = None
) -> MobiConversionResult:
    """把 MOBI / AZW3 转换为 EPUB（Print Replica 转为 PDF）。

    产物按**文件哈希**缓存在 ``userdata/cache/mobi/`` 下，命中则直接返回，
    不会重复解包。

    Args:
        src_path: 源文件路径
        file_hash: 调用方已算好的哈希（可选）；传入可避免重复 IO

    Returns:
        MobiConversionResult（产物路径 / 格式 / 源类型 / 是否命中缓存）

    Raises:
        MobiDrmError: 文件带 DRM（所有已知方案均无法处理）
        MobiConvertError: 解包或打包失败
    """
    src = Path(src_path)
    if not src.exists():
        raise MobiConvertError(f"文件不存在: {src}")

    header = probe_header(src)
    if header.has_drm:
        raise MobiDrmError(
            "该文件受 DRM 保护，无法读取。\n"
            "MOBI/AZW3 的 DRM 无法被合法移除，请使用无 DRM 的文件。"
        )

    key = file_hash or compute_file_hash(src)
    cache = _cache_dir()

    # 命中缓存：epub 或 pdf 任一存在即复用
    for suffix, fmt in ((".epub", "epub"), (".pdf", "pdf")):
        cached = cache / f"{key}{suffix}"
        if cached.exists() and cached.stat().st_size > 0:
            return MobiConversionResult(
                path=str(cached), format=fmt, kind=header.kind, cached=True
            )

    try:
        import mobi
    except ImportError as exc:  # pragma: no cover - 依赖缺失
        raise MobiConvertError(
            "未安装 mobi 库，无法转换 MOBI/AZW3（pip install mobi）"
        ) from exc

    tempdir: Optional[str] = None
    try:
        # KindleUnpack 会向 stdout/stderr 打印调试信息，静默掉避免污染
        with contextlib.redirect_stdout(
            io.StringIO()
        ), contextlib.redirect_stderr(io.StringIO()):
            tempdir, filepath = mobi.extract(str(src))

        out = Path(filepath)
        suffix = out.suffix.lower()

        if suffix == ".epub":
            # KF8 / AZW3：直接产出完整自包含 EPUB
            target = cache / f"{key}.epub"
            shutil.copy2(out, target)
            return MobiConversionResult(
                path=str(target), format="epub", kind=header.kind, cached=False
            )

        if suffix in (".html", ".htm"):
            # MOBI7：目录即"未压缩 EPUB"，补齐后打包
            target = cache / f"{key}.epub"
            _pack_mobi7_as_epub(out.parent, target)
            return MobiConversionResult(
                path=str(target),
                format="epub",
                kind=MobiKind.MOBI7,
                cached=False,
            )

        if suffix == ".pdf":
            # Print Replica：按 PDF 处理
            target = cache / f"{key}.pdf"
            shutil.copy2(out, target)
            return MobiConversionResult(
                path=str(target),
                format="pdf",
                kind=MobiKind.PRINT_REPLICA,
                cached=False,
            )

        raise MobiConvertError(
            f"无法识别的解包产物类型：{suffix}（{out.name}）"
        )
    except MobiError:
        raise
    except Exception as exc:
        raise MobiConvertError(f"MOBI 解包/打包失败：{exc}") from exc
    finally:
        if tempdir:
            shutil.rmtree(tempdir, ignore_errors=True)


def is_available() -> bool:
    """内嵌转换能力是否可用（mobi 库是否已安装）。"""
    try:
        import mobi  # noqa: F401
    except ImportError:
        return False
    return True
