"""OmniReader Lite - PDF 文字流式重排渲染器（P0/P1/P2）。

复用 EPUB/Markdown 的全文 HTML 管线：``load()`` 时把 PDF 文字层抽取并重组为
带主题 CSS 的 HTML，由 ``ReaderView._display_epub_full()`` 一次性交给
``QTextBrowser.setHtml()`` 显示，从而在 PC 宽窗口下连续阅读。

P1 增加正文插图随文混排：抽取模块产出带占位符的 HTML 与图片清单，本渲染器
把图片写到按书哈希隔离的临时目录，再把占位符替换为 ``file:///`` 绝对地址。

P2 增加扫描页 OCR：页级分流由抽取模块完成；本渲染器负责注入 OCR 函数、磁盘
页级缓存、后台 QThread 分批识别与进度信号、低置信度原页缩略图兜底。字体/主题
切换只重包缓存块，绝不重复 OCR。

接口严格对齐 :class:`MarkdownRenderer`，并实现 :class:`BaseRenderer` 的全部
抽象方法。真实 Tesseract 二进制由 :func:`src.core.pdf_ocr.create_tesseract_ocr`
挂载；本模块不依赖具体 OCR 实现。
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable, Optional

import fitz
from PIL import Image
from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtGui import QPixmap

from src import constants as app_constants
from src.constants import (
    DEFAULT_FONT_FAMILY,
    DEFAULT_FONT_SIZE,
    THEME_DARK,
    THEME_LIGHT,
    THEME_SEPIA,
)
from src.core.book_manager import TocItem
from src.core.pdf_text_extractor import (
    build_error_html,
    build_reflow_elements,
    build_reflow_elements_from_blocks,
    extract_pdf_blocks,
    ocr_page_to_blocks,
    page_has_text_layer,
    wrap_reflow_html,
)
from src.renderers.base_renderer import BaseRenderer

logger = logging.getLogger(__name__)

# 临时图片根目录（其下再按书哈希分子目录，杜绝跨书串图）。
# 刻意不同于 EPUB 的 omni_reader_epub_images，避免两类书互相污染。
_IMAGE_TEMP_ROOT = "omni_reader_reflow_images"

# Qt6 的 QImage/QTextBrowser 不支持 JPEG2000 系列：直接写 .jpx 只会显示破图。
# 这些格式统一转成 PNG；其余常见格式原生可显示，保持原样写盘。
_JPEG2000_EXTS = {"jpx", "jp2", "j2k", "jpc", "jpf", "j2c"}
_QT_NATIVE_IMAGE_EXTS = {
    "png", "jpg", "jpeg", "bmp", "gif", "webp",
    "tif", "tiff", "pbm", "pgm", "ppm", "xbm", "xpm",
}


def _safe_lang(lang: str) -> str:
    """把 OCR 语言串变成安全的文件名片段。"""
    return re.sub(r"[^A-Za-z0-9_.-]", "_", str(lang)) or "default"


def _file_sha256_16(file_path: str) -> str:
    """按文件内容算 sha256 前 16 位；内容变则缓存键变。"""
    digest = hashlib.sha256()
    with open(file_path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()[:16]


def _ocr_cache_root() -> Path:
    """OCR 页级缓存目录（跟随 constants.CACHE_DIR，便于测试 monkeypatch）。"""
    return Path(app_constants.CACHE_DIR) / "ocr"


def _ocr_cache_key(
    file_path: str,
    page: int,
    dpi: int,
    lang: str,
    digest: Optional[str] = None,
) -> str:
    """缓存键：内容 sha256[:16] + 页号 + dpi + lang + OCR_CACHE_VERSION。"""
    content_key = digest or _file_sha256_16(file_path)
    return (
        f"{content_key}_p{int(page)}_d{int(dpi)}"
        f"_{_safe_lang(lang)}_v{int(app_constants.OCR_CACHE_VERSION)}"
    )


def _ocr_cache_path(
    file_path: str,
    page: int,
    dpi: int,
    lang: str,
    digest: Optional[str] = None,
) -> Path:
    return _ocr_cache_root() / f"{_ocr_cache_key(file_path, page, dpi, lang, digest)}.json"


def _serialize_blocks(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把块里的 bytes（原页缩略图）编码成 base64 后写入 JSON 缓存。"""
    result: list[dict[str, Any]] = []
    for block in blocks:
        item = dict(block)
        image = item.get("image")
        if isinstance(image, (bytes, bytearray)):
            item["image"] = base64.b64encode(bytes(image)).decode("ascii")
            item["image_encoding"] = "base64"
        result.append(item)
    return result


def _deserialize_blocks(payload: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """读取 JSON 缓存，把 base64 图片还原成 bytes。"""
    result: list[dict[str, Any]] = []
    for block in payload or []:
        item = dict(block)
        if item.get("image_encoding") == "base64":
            try:
                item["image"] = base64.b64decode(str(item.get("image") or ""))
            except Exception:  # noqa: BLE001 - 坏缓存条目丢弃图片字段
                item["image"] = b""
        item.pop("image_encoding", None)
        result.append(item)
    return result


def _load_page_cache(path: Path, page: int) -> Optional[list[dict[str, Any]]]:
    """读取单页缓存；版本不符/损坏返回 None 触发重算。"""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    if int(payload.get("version", -1)) != int(app_constants.OCR_CACHE_VERSION):
        return None
    if int(payload.get("page", -1)) != int(page):
        return None
    blocks = payload.get("blocks")
    if not isinstance(blocks, list):
        return None
    return _deserialize_blocks(blocks)


def _write_page_cache(path: Path, page: int, blocks: list[dict[str, Any]]) -> None:
    """写入单页缓存；失败只告警，不影响阅读。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": int(app_constants.OCR_CACHE_VERSION),
            "page": int(page),
            "blocks": _serialize_blocks(blocks),
        }
        path.write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
    except Exception as exc:  # noqa: BLE001 - 缓存失败不应中断 OCR
        logger.warning("写入 OCR 页缓存失败 %s：%s", path, exc)


def _low_quality_blocks(page: Any, page_index: int) -> list[dict[str, Any]]:
    """识别质量低时的兜底：提示 + 原页缩略图，避免出现空白页。"""
    rect = page.rect
    pixmap = page.get_pixmap(dpi=int(app_constants.OCR_THUMB_DPI), alpha=False)
    # ext 用 ocr-png 触发 _write_image 里的 _to_png_bytes 复用路径。
    return [
        {
            "page": page_index,
            "kind": "notice",
            "text": "该页识别质量低，已显示原页缩略图。",
            "bbox": (0.0, 0.0, float(rect.width), 20.0),
        },
        {
            "page": page_index,
            "kind": "image",
            "image": pixmap.tobytes("png"),
            "ext": "ocr-png",
            "width": int(pixmap.width),
            "height": int(pixmap.height),
            "bbox": (0.0, 20.0, float(rect.width), float(rect.height)),
        },
    ]


class OcrWorker(QThread):
    """扫描页后台识别线程。

    自带独立 ``fitz.open`` 实例（Document 非线程安全），每 ``batch_size`` 页回传
    一次结果；主线程收到后增量重建 HTML。支持 ``requestInterruption()`` 取消。
    """

    progress = pyqtSignal(int, int)          # done, total
    batch_ready = pyqtSignal(int, int, list)  # done, total, [(page, blocks), ...]
    failed = pyqtSignal(str)

    def __init__(
        self,
        file_path: str,
        pages: list[int],
        ocr_fn: Callable[[Any], list[dict[str, Any]]],
        *,
        dpi: int,
        lang: str,
        digest: str,
        batch_size: Optional[int] = None,
        parent: Optional[QThread] = None,
    ) -> None:
        super().__init__(parent)
        self._file_path = str(file_path)
        self._pages = [int(page) for page in pages]
        self._ocr_fn = ocr_fn
        self._dpi = int(dpi)
        self._lang = str(lang)
        self._digest = str(digest)
        self._batch_size = max(
            1, int(batch_size or app_constants.OCR_BATCH_SIZE)
        )

    def _page_cache_path(self, page: int) -> Path:
        return _ocr_cache_path(
            self._file_path, page, self._dpi, self._lang, self._digest
        )

    def _ocr_one_page(self, doc: fitz.Document, page_index: int) -> list[dict[str, Any]]:
        """命中缓存直接返回；否则 OCR + 质量判定 + 写缓存。"""
        cached = _load_page_cache(self._page_cache_path(page_index), page_index)
        if cached is not None:
            return cached

        page = doc[page_index]
        blocks = ocr_page_to_blocks(
            page, self._ocr_fn, page=page_index, dpi=self._dpi
        )
        chars = sum(
            len("".join(str(block.get("text") or "").split())) for block in blocks
        )
        confs = [
            float(block["conf"])
            for block in blocks
            if isinstance(block.get("conf"), (int, float))
        ]
        avg_conf = (sum(confs) / len(confs)) if confs else 0.0
        if (
            not blocks
            or avg_conf < float(app_constants.OCR_LOW_CONF_THRESHOLD)
            or chars < int(app_constants.OCR_MIN_CHARS)
        ):
            blocks = _low_quality_blocks(page, page_index)

        _write_page_cache(self._page_cache_path(page_index), page_index, blocks)
        return blocks

    def run(self) -> None:
        """分批识别；每批 emit 一次进度与页结果。"""
        try:
            doc = fitz.open(self._file_path)
        except Exception as exc:  # noqa: BLE001 - 跨线程异常转信号
            self.failed.emit(str(exc))
            return

        try:
            total = len(self._pages)
            done = 0
            for start in range(0, total, self._batch_size):
                batch = self._pages[start:start + self._batch_size]
                results: list[tuple[int, list[dict[str, Any]]]] = []
                for page_index in batch:
                    if self.isInterruptionRequested():
                        break
                    try:
                        if page_has_text_layer(doc[page_index]):
                            continue
                        blocks = self._ocr_one_page(doc, page_index)
                    except Exception as exc:  # noqa: BLE001 - 单页失败不拖垮全书
                        logger.warning("第 %s 页 OCR 跳过：%s", page_index + 1, exc)
                        blocks = _low_quality_blocks(doc[page_index], page_index)
                    results.append((page_index, blocks))
                    done += 1
                if results:
                    self.batch_ready.emit(done, total, results)
                self.progress.emit(done, total)
                if self.isInterruptionRequested():
                    break
        finally:
            try:
                doc.close()
            except Exception:  # noqa: BLE001
                pass


class PdfReflowRenderer(BaseRenderer):
    """PDF 文字重排渲染器：全文单页 + HTML，标注模式只读。"""

    ocr_progress = pyqtSignal(int, int)
    ocr_finished = pyqtSignal()

    def __init__(
        self,
        parent: Optional[object] = None,
        ocr_fn: Optional[Callable[[Any], list[dict[str, Any]]]] = None,
        *,
        ocr_dpi: Optional[int] = None,
        ocr_lang: Optional[str] = None,
    ) -> None:
        super().__init__(parent)
        self._doc: Optional[fitz.Document] = None
        self._file_path: str = ""
        self._full_html: str = ""
        self._font_family: str = DEFAULT_FONT_FAMILY
        self._font_size: int = DEFAULT_FONT_SIZE
        self._theme: str = THEME_LIGHT
        self._image_temp_dir: Optional[Path] = None
        # 占位符 token -> 已写入磁盘的图片路径；set_font/set_theme 时复用。
        self._image_paths: dict[str, Path] = {}
        # P2 OCR 状态
        self._ocr_fn = ocr_fn
        self._ocr_dpi = int(ocr_dpi or app_constants.OCR_DEFAULT_DPI)
        self._ocr_lang = str(ocr_lang or app_constants.OCR_DEFAULT_LANG)
        self._ocr_digest = ""
        self._ocr_blocks_by_page: dict[int, list[dict[str, Any]]] = {}
        self._ocr_worker: Optional[OcrWorker] = None
        self._ocr_started = False

    # ============================================================
    # BaseRenderer 接口实现
    # ============================================================

    def load(self, file_path: str) -> None:
        """打开 PDF，抽取文字/图片并构建重排 HTML；扫描页启动后台 OCR。

        任何异常都只在页面内写入错误提示，不向外抛出，避免阅读区崩溃。
        """
        self._stop_ocr_worker()
        self._file_path = file_path
        self._ocr_started = False
        self._prepare_image_dir()
        try:
            if self._doc is not None:
                self._doc.close()
            self._doc = fitz.open(file_path)
            self._ocr_digest = _file_sha256_16(file_path)
            self._ocr_blocks_by_page = self._load_cached_pages()
            self._build_html()
            if self.is_scanned and self._ocr_fn is not None:
                self._start_ocr_worker()
        except Exception as exc:  # noqa: BLE001 - 对外容错，页面内提示即可
            logger.warning("PDF 文字重排加载失败 %s: %s", file_path, exc)
            self._full_html = build_error_html(
                exc, self._font_family, self._font_size, self._theme
            )

    def get_page_count(self) -> int:
        """重排为全文单页；但保留真实页数供页码/目录显示。"""
        return self._doc.page_count if self._doc is not None else 1

    def render_page(self, page: int, width: int) -> QPixmap:
        """全文 HTML 模式不使用 QPixmap 分页渲染。"""
        return QPixmap()

    def get_toc(self) -> list[TocItem]:
        """复用 PDF 目录：PyMuPDF 的 1-indexed 页码转为 0-indexed 并建树。"""
        if self._doc is None:
            return []

        items = [
            TocItem(title=title, page=page - 1, level=level, children=[])
            for level, title, page in self._doc.get_toc()
        ]
        return self._build_toc_tree(items)

    def get_page_text(self, page: int) -> str:
        """返回原始页面文字，供搜索 / 导航面板使用。"""
        if self._doc is None or page < 0 or page >= self._doc.page_count:
            return ""
        return self._doc[page].get_text("text")

    def jump_to_position(self, position: float) -> int:
        """全文单页：位置无实际意义，始终返回 0。"""
        return 0

    def close(self) -> None:
        """释放 fitz 文档、OCR 线程、缓存状态与临时图片目录。"""
        self._stop_ocr_worker()
        if self._doc is not None:
            try:
                self._doc.close()
            except Exception:  # noqa: BLE001 - 关闭失败不应影响切换阅读器
                pass
            self._doc = None
        self._cleanup_image_dir()
        self._full_html = ""
        self._file_path = ""
        self._ocr_digest = ""
        self._ocr_blocks_by_page = {}
        self._ocr_started = False

    # ============================================================
    # 文本模式管线接口（对齐 MarkdownRenderer）
    # ============================================================

    def get_full_book_html(self) -> str:
        """返回已构建的完整 HTML 字符串。"""
        return self._full_html

    def set_font(self, family: str, size: int) -> None:
        """设置字体与字号；扫描页复用 OCR 缓存，不重复识别。"""
        self._font_family = family
        self._font_size = size
        self._build_html()

    def set_theme(self, theme: str) -> None:
        """设置主题（light / dark / sepia）；扫描页复用 OCR 缓存。"""
        self._theme = theme if theme in (THEME_LIGHT, THEME_DARK, THEME_SEPIA) else THEME_LIGHT
        self._build_html()

    # ============================================================
    # P2：OCR 注入 / 缓存 / 后台线程
    # ============================================================

    def set_ocr_engine(
        self,
        ocr_fn: Optional[Callable[[Any], list[dict[str, Any]]]],
        *,
        lang: Optional[str] = None,
        dpi: Optional[int] = None,
    ) -> None:
        """注入 OCR 函数（真实引擎的单一挂载点）。"""
        self._ocr_fn = ocr_fn
        if lang is not None:
            self._ocr_lang = str(lang)
        if dpi is not None:
            self._ocr_dpi = int(dpi)

    @staticmethod
    def ocr_cache_key(file_path: str, page: int, dpi: int, lang: str) -> str:
        """暴露缓存键供测试校验稳定性/失效。"""
        return _ocr_cache_key(file_path, page, dpi, lang)

    @property
    def is_scanned(self) -> bool:
        """页级抽样判定是否扫描书（首/中/尾页多数无文字层）。"""
        if self._doc is None:
            return False
        count = int(self._doc.page_count)
        if count <= 0:
            return False
        samples = sorted({0, count // 2, count - 1})
        no_text = 0
        for page_index in samples:
            try:
                if not page_has_text_layer(self._doc[page_index]):
                    no_text += 1
            except Exception:  # noqa: BLE001
                no_text += 1
        return no_text >= max(1, (len(samples) + 1) // 2)

    @property
    def ocr_started(self) -> bool:
        """本次加载是否启动了全书 OCR（供 UI 一次性提示）。"""
        return self._ocr_started

    def _load_cached_pages(self) -> dict[int, list[dict[str, Any]]]:
        """加载当前书/语言/DPI/版本下所有已缓存的无文字层页。"""
        if self._doc is None or not self._ocr_digest:
            return {}
        cached: dict[int, list[dict[str, Any]]] = {}
        for page_index in range(int(self._doc.page_count)):
            try:
                if page_has_text_layer(self._doc[page_index]):
                    continue
            except Exception:  # noqa: BLE001
                pass
            path = _ocr_cache_path(
                self._file_path,
                page_index,
                self._ocr_dpi,
                self._ocr_lang,
                self._ocr_digest,
            )
            blocks = _load_page_cache(path, page_index)
            if blocks is not None:
                cached[page_index] = blocks
        return cached

    def _start_ocr_worker(self) -> None:
        if self._doc is None or self._ocr_fn is None:
            return
        pages = [
            index
            for index in range(int(self._doc.page_count))
            if index not in self._ocr_blocks_by_page
            and not page_has_text_layer(self._doc[index])
        ]
        if not pages:
            return

        worker = OcrWorker(
            self._file_path,
            pages,
            self._ocr_fn,
            dpi=self._ocr_dpi,
            lang=self._ocr_lang,
            digest=self._ocr_digest,
            parent=self,
        )
        worker.batch_ready.connect(self._on_ocr_batch)
        worker.failed.connect(self._on_ocr_failed)
        worker.finished.connect(self._on_ocr_worker_finished)
        self._ocr_worker = worker
        self._ocr_started = True
        worker.start()

    def _stop_ocr_worker(self) -> None:
        worker = self._ocr_worker
        if worker is None:
            return
        try:
            worker.requestInterruption()
        except Exception:  # noqa: BLE001
            pass
        try:
            if worker.isRunning():
                worker.wait(3000)
        except Exception:  # noqa: BLE001
            pass
        try:
            worker.batch_ready.disconnect()
            worker.failed.disconnect()
            worker.finished.disconnect()
        except Exception:  # noqa: BLE001
            pass
        self._ocr_worker = None

    def _on_ocr_batch(
        self, done: int, total: int, results: list[tuple[int, list[dict[str, Any]]]]
    ) -> None:
        """主线程增量合并页结果，重包 HTML 后转发进度信号。"""
        if self._doc is None:
            return
        for page_index, blocks in results:
            self._ocr_blocks_by_page[int(page_index)] = blocks
        self._build_html()
        self.ocr_progress.emit(int(done), int(total))

    def _on_ocr_failed(self, message: str) -> None:
        logger.warning("扫描页 OCR 线程失败：%s", message)

    def _on_ocr_worker_finished(self) -> None:
        if self._doc is None:
            return
        self._ocr_worker = None
        self.ocr_finished.emit()

    # ============================================================
    # 内部方法：图片资源管理
    # ============================================================

    @staticmethod
    def _image_dir_key(file_path: str) -> str:
        """按源文件路径生成稳定的临时目录名（路径哈希前 16 位）。"""
        try:
            raw = str(Path(file_path).resolve())
        except Exception:
            raw = str(file_path)
        return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:16]

    def _cleanup_image_dir(self) -> None:
        """删除本书专属的临时图片目录并清空路径映射。"""
        if self._image_temp_dir is not None:
            try:
                if self._image_temp_dir.exists():
                    shutil.rmtree(self._image_temp_dir)
            except Exception as exc:  # noqa: BLE001 - 清理失败不应阻断关书
                logger.warning(
                    "清理 PDF 重排临时图片目录失败：%s（%s）",
                    self._image_temp_dir, exc,
                )
            self._image_temp_dir = None
        self._image_paths = {}

    def _prepare_image_dir(self) -> None:
        """每次加载清空并重建按书隔离的临时图片目录。"""
        self._cleanup_image_dir()
        target = Path(tempfile.gettempdir())
        try:
            target = (
                target
                / _IMAGE_TEMP_ROOT
                / self._image_dir_key(self._file_path)
            )
            target.mkdir(parents=True, exist_ok=True)
            self._image_temp_dir = target
        except Exception as exc:  # noqa: BLE001 - 目录失败时降级为无图
            logger.warning("创建 PDF 重排临时图片目录失败：%s（%s）", target, exc)
            self._image_temp_dir = None

    @staticmethod
    def _to_png_bytes(data: bytes) -> Optional[bytes]:
        """把 Qt 无法解码的图片字节转成 PNG。

        主路径用 PIL（项目已依赖 pillow），失败时用 PyMuPDF 的 Pixmap 兜底；
        二者都失败时返回 None，由调用方保留原始 bytes/扩展名尽力而为。
        """
        try:
            with Image.open(io.BytesIO(data)) as image:
                # 保留 Alpha；灰度/CMYK 统一转 RGB，PNG 均可无损承载。
                converted = (
                    image.convert("RGBA")
                    if "A" in image.getbands()
                    else image.convert("RGB")
                )
                buffer = io.BytesIO()
                converted.save(buffer, format="PNG")
                return buffer.getvalue()
        except Exception as exc:  # noqa: BLE001 - 转由 PyMuPDF 兜底
            logger.warning("PIL 转换图片为 PNG 失败，尝试 PyMuPDF：%s", exc)

        try:
            pixmap = fitz.Pixmap(data)
            if pixmap.colorspace and pixmap.colorspace.n > 3:
                pixmap = fitz.Pixmap(fitz.csRGB, pixmap)
            return pixmap.tobytes("png")
        except Exception as exc:  # noqa: BLE001 - 最终降级为原始 bytes
            logger.warning("PyMuPDF 转换图片为 PNG 也失败：%s", exc)
            return None

    def _write_image(self, token: str, data: bytes, ext: str) -> Optional[Path]:
        """把一张图片写入临时目录，返回绝对路径；失败返回 None。

        JPEG2000 系列（真实书中常见 ext='jpx'）必须先转 PNG，否则 Qt6 加载
        出来只是破图图标。P2 低置信度缩略图用 ext='ocr-png' 走同一转换路径，
        确保复用 :meth:`_to_png_bytes`。
        """
        if self._image_temp_dir is None:
            return None

        raw_ext = str(ext).lower().lstrip(".")
        safe_ext = "".join(ch for ch in raw_ext if ch.isalnum())
        if raw_ext in _JPEG2000_EXTS or raw_ext not in _QT_NATIVE_IMAGE_EXTS:
            png_data = self._to_png_bytes(data)
            if png_data is not None:
                data, safe_ext = png_data, "png"
            else:
                # 两条转换路径都失败：保留原始 bytes 与扩展名，尽力而为。
                if not safe_ext:
                    safe_ext = "png"
        if not safe_ext:
            safe_ext = "png"

        index = token.strip("%").split("_")[-1] or "0"
        try:
            self._image_temp_dir.mkdir(parents=True, exist_ok=True)
            path = (self._image_temp_dir / f"img_{index}.{safe_ext}").resolve()
            path.write_bytes(data)
        except Exception as exc:  # noqa: BLE001 - 单图失败降级为 alt 文字
            logger.warning("写入 PDF 重排临时图片失败：%s（%s）", token, exc)
            return None
        self._image_paths[token] = path
        return path

    # ============================================================
    # 内部方法：HTML 构建
    # ============================================================

    def _build_html(self) -> None:
        """依据当前文档、OCR 缓存与字体/主题设置重建全文 HTML 与图片地址。"""
        if self._doc is None:
            self._full_html = wrap_reflow_html(
                '<div class="pdf-reflow-notice">PDF 尚未加载，无法重排。</div>',
                self._font_family,
                self._font_size,
                self._theme,
            )
            return
        try:
            if self._ocr_blocks_by_page:
                # 混合 PDF：原生文字页仍走 get_text("dict")，OCR 页只取缓存块。
                blocks: list[dict[str, Any]] = [
                    block
                    for block in extract_pdf_blocks(self._doc)
                    if block.get("page") not in self._ocr_blocks_by_page
                ]
                for page_index in sorted(self._ocr_blocks_by_page):
                    blocks.extend(self._ocr_blocks_by_page[page_index])
                html_with_tokens, images = build_reflow_elements_from_blocks(
                    blocks, self._font_family, self._font_size, self._theme
                )
            else:
                html_with_tokens, images = build_reflow_elements(
                    self._doc,
                    self._file_path,
                    self._font_family,
                    self._font_size,
                    self._theme,
                )
            for token, data, ext in images:
                path = self._image_paths.get(token)
                if path is None or not path.exists():
                    path = self._write_image(token, data, ext)
                if path is None:
                    logger.warning("PDF 重排图片写入失败，降级为 alt 文字：%s", token)
                    html_with_tokens = html_with_tokens.replace(
                        token, "插图（图片写入失败）"
                    )
                    continue
                url = "file:///" + str(path).replace("\\", "/")
                html_with_tokens = html_with_tokens.replace(token, url)
            self._full_html = html_with_tokens
        except Exception as exc:  # noqa: BLE001 - 兜底，保证阅读区不崩溃
            logger.warning("PDF 文字重排 HTML 构建失败: %s", exc)
            self._full_html = build_error_html(
                exc, self._font_family, self._font_size, self._theme
            )

    @staticmethod
    def _build_toc_tree(items: list[TocItem]) -> list[TocItem]:
        """按 level 把扁平目录列表组织成树（与 PdfRenderer 等价）。"""
        roots: list[TocItem] = []
        stack: list[TocItem] = []
        for item in items:
            while stack and stack[-1].level >= item.level:
                stack.pop()
            if stack:
                stack[-1].children.append(item)
            else:
                roots.append(item)
            stack.append(item)
        return roots
