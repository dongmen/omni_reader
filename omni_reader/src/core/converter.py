"""OmniReader Lite - MOBI/AZW3 → 可渲染格式转换

转换采用**分层策略**（优先内嵌，失败回退外部）：

1. **内嵌转换（优先）**：基于 PyPI ``mobi`` 库（KindleUnpack 的库化 fork），
   由 :mod:`src.core.mobi_converter` 实现，无需用户安装 calibre，
   产出 EPUB（MOBI7 / KF8 / AZW3）或 PDF（Print Replica）。
2. **外部回退**：当 ``mobi`` 库不可用或内嵌转换失败时，回退到系统已安装的
   calibre ``ebook-convert`` 命令行工具（仅产出 EPUB）。

该分层替换了原先"仅依赖外部 calibre"的单一路径（见方案文档
docs/MOBI_AZW3_SUPPORT_PLAN.md §5.1）。DRM 文件由内嵌层抛出
``MobiDrmError``，不再静默降级（缺陷 D-4）。
"""

import os
import subprocess
import sys
from pathlib import Path
from typing import Optional, Tuple

from src.utils.path_utils import get_cache_dir


# calibre 常见安装路径
_CALIBRE_PATHS: list[str] = [
    r"C:\Program Files\Calibre2\ebook-convert.exe",
    r"C:\Program Files (x86)\Calibre2\ebook-convert.exe",
    r"C:\Program Files\calibre\ebook-convert.exe",
    r"C:\Program Files (x86)\calibre\ebook-convert.exe",
]


def _find_ebook_convert() -> Optional[str]:
    """在系统中查找 ebook-convert 可执行文件。

    Returns:
        可执行文件路径，未找到返回 None
    """
    # 先检查 PATH
    path_env = os.environ.get("PATH", "")
    ext = ".exe" if sys.platform == "win32" else ""
    for dir_path in path_env.split(os.pathsep):
        candidate = Path(dir_path) / f"ebook-convert{ext}"
        if candidate.exists() and candidate.is_file():
            return str(candidate)

    # 检查常见安装路径
    for calibre_path in _CALIBRE_PATHS:
        if Path(calibre_path).exists():
            return calibre_path

    return None


def is_calibre_available() -> bool:
    """检查系统是否安装了 calibre。

    Returns:
        True 如果找到 ebook-convert 工具
    """
    return _find_ebook_convert() is not None


def _convert_via_calibre(src_path: str, file_hash: Optional[str] = None) -> str:
    """经 calibre 将 MOBI/AZW3 转 EPUB，返回产物路径（仅 EPUB）。

    Args:
        src_path: 源文件路径
        file_hash: 文件哈希（未使用，仅与内嵌层签名对齐，便于缓存一致性）

    Returns:
        转换后的 EPUB 文件路径

    Raises:
        RuntimeError: calibre 未安装或转换失败
    """
    ebook_convert = _find_ebook_convert()
    if ebook_convert is None:
        raise RuntimeError(
            "未找到 calibre 的 ebook-convert 工具。\n"
            "请安装 calibre 以支持 MOBI/AZW3 格式：\n"
            "https://calibre-ebook.com/download"
        )

    # 生成缓存输出路径（沿用原文件名缓存键，仅作 calibre 回退路径）
    cache_dir = get_cache_dir()
    src_name = Path(src_path).stem
    output_path = str(cache_dir / f"{src_name}_converted.epub")

    # 如果已存在缓存，直接返回
    if Path(output_path).exists():
        return output_path

    # 调用 ebook-convert
    try:
        result = subprocess.run(
            [ebook_convert, src_path, output_path],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"ebook-convert 转换失败：{result.stderr}"
            )
    except subprocess.TimeoutExpired:
        raise RuntimeError("ebook-convert 转换超时（120秒）")
    except FileNotFoundError:
        raise RuntimeError(
            "未找到 ebook-convert 工具，请安装 calibre。"
        )

    return output_path


def convert_mobi_to_readable(
    src_path: str, file_hash: Optional[str] = None
) -> Tuple[str, str]:
    """将 MOBI/AZW3 转为可渲染格式，返回 ``(产物路径, format)``。

    优先内嵌转换（mobi 库），失败或不可用时回退 calibre。

    Args:
        src_path: 源文件路径（MOBI/AZW3）
        file_hash: 调用方已算好的文件哈希（可选），传给内嵌层以复用缓存

    Returns:
        ``(path, fmt)``，其中 ``fmt`` ∈ ``{"epub", "pdf"}``

    Raises:
        MobiDrmError: 文件带 DRM（所有已知方案均无法处理）
        RuntimeError: mobi 库与 calibre 均不可用或转换失败
    """
    from src.core import mobi_converter
    from src.core.mobi_converter import (
        MobiConvertError,
        MobiDrmError,
        MobiError,
    )

    # 1. 内嵌转换优先
    if mobi_converter.is_available():
        try:
            res = mobi_converter.convert_mobi(src_path, file_hash=file_hash)
            return res.path, res.format
        except MobiDrmError:
            # DRM 任何方案都无解，直接抛出明确错误（修 D-4）
            raise
        except MobiError:
            # 内嵌层明确失败（非 DRM），回退 calibre
            pass
        except Exception:
            # 兜底：任何意外异常都尝试回退 calibre
            pass

    # 2. calibre 回退
    if is_calibre_available():
        try:
            epub_path = _convert_via_calibre(src_path, file_hash=file_hash)
            return epub_path, "epub"
        except MobiDrmError:
            raise
        except Exception:
            pass

    # 3. 两者皆不可用或失败
    raise RuntimeError(
        "无法转换 MOBI/AZW3：mobi 库不可用且系统未安装 calibre。\n"
        "请安装 calibre：https://calibre-ebook.com/download"
    )


def convert_to_epub(src_path: str) -> str:
    """[向后兼容别名] 见 :func:`convert_mobi_to_readable`。

    保留以兼容旧调用与既有测试；新代码请改用
    :func:`convert_mobi_to_readable`（其额外返回产物格式）。

    Args:
        src_path: 源文件路径

    Returns:
        转换后的 EPUB 文件路径（Print Replica 则返回 PDF 路径）
    """
    path, _ = convert_mobi_to_readable(src_path)
    return path
