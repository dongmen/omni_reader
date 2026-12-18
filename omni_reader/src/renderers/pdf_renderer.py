"""OmniReader Lite - PDF 渲染器

核心功能：
- 使用 pymupdf (fitz) 加载和渲染 PDF
- PDF 裁边算法（全书统一 / 逐页独立）
- 连续翻页渲染（垂直拼接多页）
- 裁边后台线程（QThread + Signal）
- 页面位图缓存（ImageCache）
- 支持搜索文本
- 窗口 resize 时自动重排
"""

import json
from pathlib import Path
from typing import Optional
import logging

import fitz
import numpy as np
from PyQt6.QtCore import QObject, QThread, pyqtSignal, QSize, Qt
from PyQt6.QtGui import QImage, QPixmap, QPainter, QColor

from src.constants import (
    CROP_WHITE_THRESHOLD,
    CROP_SAFETY_MARGIN,
    CROP_MIN_CONTENT_RATIO,
    CROP_MIN_CONTENT_PIXELS,
    CROP_EDGE_INK_ANCHOR,
    CROP_EDGE_INK_RATIO,
    CROP_MIN_KEEP_WIDTH_RATIO,
    CROP_CACHE_VERSION,
    MAX_RENDER_HEIGHT_PX,
    MAX_RENDER_PIXELS,
    CONTINUOUS_SEPARATOR_HEIGHT,
    CACHE_PRELOAD_PAGES,
    CROP_MODE_GLOBAL,
    CROP_MODE_PER_PAGE,
    DEFAULT_CROP_MODE,
)
from src.core.book_manager import TocItem
from src.renderers.base_renderer import BaseRenderer
from src.renderers.pdf_enhance import (
    AUTO_SKIP_CONTRAST,
    MIN_CONTRAST_RANGE,
    apply_lut_to_qimage,
    compute_enhance_lut,
    gray_contrast,
    is_color_page,
    qimage_to_gray_array,
)
from src.utils.image_cache import ImageCache
from src.utils.path_utils import get_cache_dir

logger = logging.getLogger(__name__)


class CropWorker(QThread):
    """后台裁边计算线程。

    在后台计算所有页面的裁边矩形，通过信号通知主线程。

    Signals:
        crop_progress(int, int): 裁边进度（当前页，总页数）
        crop_done(dict): 裁边完成，返回所有页面裁边矩形数据
    """

    crop_progress = pyqtSignal(int, int)
    crop_done = pyqtSignal(dict)

    def __init__(
        self,
        file_path: str,
        page_count: int,
        white_threshold: int = CROP_WHITE_THRESHOLD,
        safety_margin: int = CROP_SAFETY_MARGIN,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._file_path = file_path
        self._page_count = page_count
        self._white_threshold = white_threshold
        self._safety_margin = safety_margin
        self._cancelled = False

    def run(self) -> None:
        """执行裁边计算。

        INC-25：异常不再静默吞掉——记录 WARNING（含书名、已完成页数与异常），
        并把**已成功页的部分结果**照常发射（部分裁边优于无裁边）；连部分结果
        都算不出（如文档打开即失败）则不发射，由 UI 走"无裁边"路径。
        """
        doc = None
        per_page_crops: dict[str, list[int]] = {}
        try:
            doc = fitz.open(self._file_path)

            for page_num in range(self._page_count):
                if self._cancelled:
                    return

                page = doc[page_num]
                crop_rect = self._compute_page_crop(page)

                # 转换为整数列表
                per_page_crops[str(page_num)] = [
                    int(crop_rect[0]),
                    int(crop_rect[1]),
                    int(crop_rect[2]),
                    int(crop_rect[3]),
                ]

                self.crop_progress.emit(page_num + 1, self._page_count)

            doc.close()
            doc = None

            # 计算全局裁边矩形（所有页面的并集，最保守裁边）
            global_crop = self._compute_global_crop(per_page_crops)

            self.crop_done.emit({
                "global_crop": global_crop,
                "per_page_crop": per_page_crops,
            })
        except Exception as exc:
            # INC-25：禁止静默吞错（与 §4.3.1 图片管线整改同一原则）
            logger.warning(
                "裁边计算失败（file=%s，已完成 %d/%d 页）：%s",
                self._file_path,
                len(per_page_crops),
                self._page_count,
                exc,
            )
            if per_page_crops:
                try:
                    global_crop = self._compute_global_crop(per_page_crops)
                except Exception as part_exc:
                    logger.warning(
                        "裁边部分结果的全局聚合失败，放弃部分裁边（file=%s）：%s",
                        self._file_path,
                        part_exc,
                    )
                    return
                self.crop_done.emit({
                    "global_crop": global_crop,
                    "per_page_crop": per_page_crops,
                })
        finally:
            if doc is not None:
                try:
                    doc.close()
                except Exception:
                    logger.warning("裁边计算中断后关闭文档失败（file=%s）", self._file_path)

    def cancel(self) -> None:
        """取消裁边计算。"""
        self._cancelled = True

    def _compute_page_crop(self, page: fitz.Page) -> tuple[int, int, int, int]:
        """计算单个页面的裁边矩形。

        算法：
        1. 渲染页面为灰度位图（72 DPI）
        2. 使用 NumPy 分析四边非白像素的"内容密度"，过滤孤立噪点
        3. 确定裁边矩形（left, top, right, bottom 相对于页面原点）

        与早期版本的区别：四边判定不再用 ``np.any(行/列 < 阈值)``（会误判左/右缘
        少量孤立灰噪点为"内容"，导致白边裁不掉），而改用"该边非白像素数量达到最小
        内容像素数（``min_content_row`` / ``min_content_col``）才认定为内容"。正常
        文字列的非白像素数以百计，远高于阈值；孤立噪点（如扫描页 p141 的 5px）被过滤。

        Args:
            page: pymupdf Page 对象

        Returns:
            裁边矩形 (left, top, right, bottom)
        """
        # 低分辨率渲染用于裁边计算
        pix = page.get_pixmap(dpi=72)
        img_data = np.frombuffer(pix.samples, dtype=np.uint8)
        width = pix.width
        height = pix.height

        # 转换为灰度二维数组
        if pix.n >= 3:
            # RGB/RGBA → 灰度
            img_2d = img_data.reshape(height, pix.n * width)
            # 取前 3 通道做灰度转换
            r = img_2d[:, 0::pix.n].astype(np.float32)
            g = img_2d[:, 1::pix.n].astype(np.float32)
            b = img_2d[:, 2::pix.n].astype(np.float32)
            gray = ((r * 0.299 + g * 0.587 + b * 0.114)).astype(np.uint8)
        else:
            gray = img_data.reshape(height, width)

        threshold = self._white_threshold
        margin = self._safety_margin

        # 内容密度阈值：某边"非白像素数量"达到此下限才认定为内容，用于过滤孤立噪点。
        # 上/下边沿横向（width 方向）铺开，故每行非白像素数参照 width；
        # 左/右边沿纵向（height 方向）铺开，故每列非白像素数参照 height。
        min_content_row = max(CROP_MIN_CONTENT_PIXELS, int(width * CROP_MIN_CONTENT_RATIO))
        min_content_col = max(CROP_MIN_CONTENT_PIXELS, int(height * CROP_MIN_CONTENT_RATIO))

        # 从上边扫描：该行非白像素数达到阈值才认定为内容
        top = 0
        for row in range(height):
            if np.count_nonzero(gray[row, :] < threshold) >= min_content_row:
                top = max(0, row - margin)
                break

        # 从下边扫描
        bottom = height
        for row in range(height - 1, -1, -1):
            if np.count_nonzero(gray[row, :] < threshold) >= min_content_row:
                bottom = min(height, row + 1 + margin)
                break

        # 左/右缘"内容列"判定（INC-31）：
        # 仅满足非白密度还不够——扫描页左/右缘的浅色纸底/装订阴影（灰度 230~245）
        # 也全是"非白"像素，会把裁边起点锁死在页边。真文字即使偏淡（灰度 <=210）
        # 也必有相当比例的像素明显深于纸底，故再加一道"暗度占比"判定：
        #   cnt(gray < CROP_EDGE_INK_ANCHOR) / cnt(gray < threshold) >= CROP_EDGE_INK_RATIO
        # 占比不足的列判为纸底带，跳过继续向内扫描。此判据只作用于左右边缘。
        def _is_content_column(col: int) -> bool:
            col_pixels = gray[:, col]
            nonwhite = int(np.count_nonzero(col_pixels < threshold))
            if nonwhite < min_content_col:
                return False
            dark = int(np.count_nonzero(col_pixels < CROP_EDGE_INK_ANCHOR))
            return dark >= CROP_EDGE_INK_RATIO * nonwhite

        # 从左边扫描
        left = 0
        for col in range(width):
            if _is_content_column(col):
                left = max(0, col - margin)
                break

        # 从右边扫描
        right = width
        for col in range(width - 1, -1, -1):
            if _is_content_column(col):
                right = min(width, col + 1 + margin)
                break

        # 转换为相对于页面的比例坐标 (0.0-1.0)
        page_rect = page.rect
        crop_left = int(left * page_rect.width / width) if width > 0 else 0
        crop_top = int(top * page_rect.height / height) if height > 0 else 0
        crop_right = int((width - right) * page_rect.width / width) if width > 0 else 0
        crop_bottom = int((height - bottom) * page_rect.height / height) if height > 0 else 0

        # 裁边合理性护栏（INC-29，**仅宽度轴**）：真实内容区不可能窄于页面 30%。
        # 反例："地缘看世界.pdf" p96（1812×2697pt）几乎空白，但右缘有一条纵向线段，
        # 其非白像素数达到 min_content_col 被认定为"内容"，算出的 crop 使内容区只剩
        # 8pt 宽（保持率 0.004）；随后 _render_single_page 的 zoom = 1800/8 = 225，
        # get_pixmap 申请 1.09GB 位图 → 分配失败返回 null QImage → 渲染崩溃。
        # 宽度保持率低于阈值说明扫描被噪点/边缘伪影骗过（或页面本就基本空白），此时
        # 整页显示才是正确行为，故放弃横向裁边。
        #
        # 高度轴刻意不加护栏：渲染缩放 zoom = render_width / clip.width 只由宽度决定，
        # 纵向裁得再窄也不会放大位图（clip.height × zoom 反而更小），与本次崩溃无因果；
        # 加护栏只会误伤"正文只占中上部、下方大片空白"的正常页（p4/p106/p157/p187，
        # 原 keep_h 0.115~0.221），把本可放大约 1.27 倍的正文退回整页显示。
        if page_rect.width > 0:
            keep_w = (page_rect.width - crop_left - crop_right) / page_rect.width
            if keep_w < CROP_MIN_KEEP_WIDTH_RATIO:
                crop_left = 0
                crop_right = 0

        return (crop_left, crop_top, crop_right, crop_bottom)

    def _compute_global_crop(
        self, per_page_crops: dict[str, list[int]]
    ) -> list[int]:
        """计算全局裁边矩形（并集，最保守裁边）。

        取所有页面裁边矩形的最小左、最小上、最小右、最小下。
        这样保证不会裁掉任何页面的内容。

        Args:
            per_page_crops: 每页裁边数据

        Returns:
            全局裁边矩形 [left, top, right, bottom]
        """
        if not per_page_crops:
            return [0, 0, 0, 0]

        min_left = float("inf")
        min_top = float("inf")
        min_right = float("inf")
        min_bottom = float("inf")

        for crop in per_page_crops.values():
            min_left = min(min_left, crop[0])
            min_top = min(min_top, crop[1])
            min_right = min(min_right, crop[2])
            min_bottom = min(min_bottom, crop[3])

        return [
            int(min_left) if min_left != float("inf") else 0,
            int(min_top) if min_top != float("inf") else 0,
            int(min_right) if min_right != float("inf") else 0,
            int(min_bottom) if min_bottom != float("inf") else 0,
        ]


class PdfRenderer(BaseRenderer):
    """PDF 渲染器。

    功能：
    - 使用 pymupdf 加载和渲染 PDF
    - 支持裁边（全书统一 / 逐页独立）
    - 支持连续翻页（垂直拼接多页）
    - 后台裁边计算
    - 页面位图缓存
    - HiDPI 支持（devicePixelRatio）
    - 1.5x 超采样渲染提升文字锐度
    """

    # 超采样因子：渲染 1.5x 后让 Qt 缩放显示，文字更锐利
    SUPERSAMPLE_FACTOR = 1.5

    # 额外信号
    crop_progress = pyqtSignal(int, int)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._doc: Optional[fitz.Document] = None
        self._file_path: str = ""
        self._cache = ImageCache()
        self._crop_mode: str = DEFAULT_CROP_MODE
        self._global_crop: list[int] = [0, 0, 0, 0]
        self._per_page_crop: dict[str, list[int]] = {}
        self._crop_worker: Optional[CropWorker] = None
        self._current_width: int = 0
        self._continuous_mode: bool = False
        self._pages_per_view: int = 1
        # 文字行顶缓存（键=page，值=相对于裁边顶的点坐标列表）
        # 仅在裁边/重载时清空，缩放/resize 不清（点坐标与缩放无关）
        self._line_tops_cache: dict[int, list[float]] = {}
        # 文字行 (顶, 底) 跨度缓存（键=page，值=相对于裁边顶的 (rel_top, rel_bottom) 元组列表）
        # 携带真实文字底，供行表精确遮蔽末行；与行顶缓存同步清空。
        self._line_spans_cache: dict[int, list[tuple[float, float]]] = {}
        # 扫描件文字加深强度（0=关闭，100=完全拉伸），见 pdf_enhance.py
        self._enhance_strength: int = 0

    def load(self, file_path: str) -> None:
        """加载 PDF 文件。"""
        self._file_path = file_path
        self._doc = fitz.open(file_path)
        self._cache.clear()
        self._line_tops_cache.clear()
        self._line_spans_cache.clear()

        # 尝试加载裁边缓存
        self._load_crop_cache()

        # 启动后台裁边计算
        self._start_crop_worker()

    def get_page_size(self, page: int) -> tuple[float, float]:
        """获取指定页面的原始尺寸（未裁边）。

        Args:
            page: 页码（0-indexed）

        Returns:
            (width, height) 页面尺寸（PDF point 单位）
        """
        if self._doc is None or page < 0 or page >= self._doc.page_count:
            return (0.0, 0.0)
        rect = self._doc[page].rect
        return (rect.width, rect.height)

    def get_cropped_page_size(self, page: int) -> tuple[float, float]:
        """获取指定页面裁边后的尺寸。

        根据当前裁边模式返回裁边后的区域尺寸。

        Args:
            page: 页码（0-indexed）

        Returns:
            (width, height) 裁边后尺寸（PDF point 单位）
        """
        if self._doc is None or page < 0 or page >= self._doc.page_count:
            return (0.0, 0.0)
        page_rect = self._doc[page].rect
        crop = self.get_crop_rect(page)
        width = page_rect.width - crop[0] - crop[2]
        height = page_rect.height - crop[1] - crop[3]
        return (max(width, 1.0), max(height, 1.0))

    def get_page_count(self) -> int:
        """获取 PDF 页数。"""
        if self._doc is None:
            return 0
        return self._doc.page_count

    def render_page(self, page: int, width: int, dpr: float = 1.0) -> QPixmap:
        """渲染指定页面。

        先显示未裁边版本，裁边计算完成后自动刷新。
        支持 devicePixelRatio，在 HiDPI 屏幕上保持文字清晰。

        Args:
            page: 页码（0-indexed）
            width: 渲染目标宽度（逻辑像素）
            dpr: 设备像素比（默认 1.0）

        Returns:
            渲染后的 QPixmap（已设置 devicePixelRatio）
        """
        if self._doc is None or page < 0 or page >= self._doc.page_count:
            return QPixmap()

        self._current_width = width

        # 缓存键使用物理像素宽度
        physical_width = int(width * dpr)
        cache_key = self._make_cache_key(page, physical_width, dpr)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        # 渲染页面（使用物理像素分辨率）
        pixmap = self._render_single_page(page, width, dpr)
        if pixmap and not pixmap.isNull():
            pixmap.setDevicePixelRatio(dpr)
            self._cache.put(cache_key, pixmap)

        return pixmap

    def render_continuous(
        self,
        start_page: int,
        end_page: int,
        width: int,
        dpr: float = 1.0,
    ) -> QPixmap:
        """连续翻页渲染：垂直拼接多页，页间 4px 灰色分隔线。

        Args:
            start_page: 起始页码
            end_page: 结束页码（含）
            width: 渲染目标宽度（逻辑像素）
            dpr: 设备像素比

        Returns:
            拼接后的 QPixmap
        """
        if self._doc is None:
            return QPixmap()

        start_page = max(0, start_page)
        end_page = min(end_page, self._doc.page_count - 1)

        if start_page > end_page:
            return QPixmap()

        # 渲染每一页（使用物理像素）
        pages: list[QPixmap] = []
        for p in range(start_page, end_page + 1):
            pm = self.render_page(p, width, dpr)
            if not pm.isNull():
                pages.append(pm)

        if not pages:
            return QPixmap()

        # 计算总高度（使用物理像素高度）
        total_height = sum(pm.height() for pm in pages)
        total_height += CONTINUOUS_SEPARATOR_HEIGHT * (len(pages) - 1)

        # 创建拼接后的 QPixmap（物理像素尺寸）
        physical_width = int(width * dpr)
        result = QPixmap(physical_width, total_height)
        result.setDevicePixelRatio(dpr)
        result.fill(QColor(255, 255, 255))

        painter = QPainter(result)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        y_offset = 0

        for i, pm in enumerate(pages):
            painter.drawPixmap(0, y_offset, pm)
            y_offset += pm.height()

            # 页间灰色分隔线
            if i < len(pages) - 1:
                painter.fillRect(
                    0, y_offset, physical_width, int(CONTINUOUS_SEPARATOR_HEIGHT * dpr),
                    QColor(200, 200, 200),
                )
                y_offset += int(CONTINUOUS_SEPARATOR_HEIGHT * dpr)

        painter.end()
        return result

    def get_toc(self) -> list[TocItem]:
        """获取 PDF 目录。"""
        if self._doc is None:
            return []

        toc = self._doc.get_toc()
        items: list[TocItem] = []

        for level, title, page in toc:
            items.append(TocItem(
                title=title,
                page=page - 1,  # pymupdf 使用 1-indexed，转为 0-indexed
                level=level,
                children=[],
            ))

        # 构建树形结构
        return self._build_toc_tree(items)

    def get_page_text(self, page: int) -> str:
        """获取页面纯文本。"""
        if self._doc is None or page < 0 or page >= self._doc.page_count:
            return ""
        return self._doc[page].get_text("text")

    def jump_to_position(self, position: float) -> int:
        """根据相对位置跳转到对应页面。"""
        if self._doc is None:
            return 0
        page = int(position * self._doc.page_count)
        return max(0, min(page, self._doc.page_count - 1))

    def close(self) -> None:
        """释放资源。"""
        if self._crop_worker is not None:
            self._crop_worker.cancel()
            self._crop_worker.wait(3000)
            self._crop_worker = None

        if self._doc is not None:
            self._doc.close()
            self._doc = None

        self._cache.clear()

    # ============================================================
    # 裁边相关
    # ============================================================

    def set_crop_mode(self, mode: str) -> None:
        """设置裁边模式。

        Args:
            mode: CROP_MODE_GLOBAL 或 CROP_MODE_PER_PAGE
        """
        self._crop_mode = mode
        self._cache.clear()
        self._line_tops_cache.clear()
        self._line_spans_cache.clear()
        self.crop_completed.emit()

    def set_enhance_strength(self, strength: int) -> None:
        """设置扫描件文字加深强度（0=关闭，100=完全拉伸）。

        强度变化会影响渲染结果，故清空位图缓存；调用方负责重渲可见页。
        """
        value = max(0, min(100, int(strength)))
        if value == self._enhance_strength:
            return
        self._enhance_strength = value
        self._cache.clear()

    def get_enhance_strength(self) -> int:
        """当前扫描件文字加深强度（0~100）。"""
        return self._enhance_strength

    def get_crop_rect(self, page: int) -> tuple[int, int, int, int]:
        """获取指定页面的裁边矩形。

        根据裁边模式返回全局或逐页裁边矩形。

        Args:
            page: 页码

        Returns:
            (left, top, right, bottom) 裁边偏移量
        """
        if self._crop_mode == CROP_MODE_PER_PAGE:
            # 逐页独立裁边：直接返回该页自己的裁边结果，**不受全局裁边影响**。
            # 历史实现曾用 max(per, glob) 取全局并集下界做"安全网"，但 glob 是全书
            # 最保守并集（各页 min），只要存在个别无白边页（封面/跨页图）就会把 glob
            # 拉到 0，进而把其他页本可裁掉的白边一并抹掉，导致扫描书大量残留白边。
            # 逐页模式的目的就是每页独立裁干净，故此处不再参考 glob。
            # 兼容缓存 JSON（_load_crop_cache）可能缺字段/不足 4 元素，先补齐再取，
            # 避免 IndexError 崩溃。
            per = list(self._per_page_crop.get(str(page), [0, 0, 0, 0]))
            if len(per) < 4:
                per = (per + [0, 0, 0, 0])[:4]
            return tuple(per)  # type: ignore
        else:
            return tuple(self._global_crop)  # type: ignore

    def get_page_line_spans(self, page: int) -> list[tuple[float, float]]:
        """返回该页文字行的 (顶, 底) 跨度（相对于裁边区域顶部，单位 PDF 点），升序、去重。

        与 :meth:`get_page_line_tops` 同源：遍历 block→line，收集**与裁边区域有交集**
        的行（方案 A：放宽原"完全落在裁边内"的硬过滤，使顶部/底部被裁切的半行也纳入），
        返回每行的 (rel_top, rel_bottom)，其中
        ``rel_top = line.y0 - crop_top``、``rel_bottom = line.y1 - crop_top``。

        .. note::
            放宽后 rel_top 可能为负（行顶被裁到裁边外）、rel_bottom 可能超出裁边高
            （行底被裁到裁边外）。消费侧（底部半行遮罩 ``_update_pdf_line_mask``）按
            **视口相对可见性**判定完整行，不会把被裁的半行误当完整行，故不影响
            8c820a9 的半行修复。

        携带**真实文字底**（区别于行顶表把末行底写成裁边底），供 PDF 行表精确遮蔽
        末行 —— 避免底部半行遮罩误遮已完整的末行。无文字（扫描版）返回空列表。

        Args:
            page: 页码（0-indexed）

        Returns:
            (rel_top, rel_bottom) 元组列表（均相对于裁边顶，点单位），升序去重
        """
        if self._doc is None or page < 0 or page >= self._doc.page_count:
            return []

        # 缓存命中
        if page in self._line_spans_cache:
            return self._line_spans_cache[page]

        pdf_page = self._doc[page]
        page_rect = pdf_page.rect
        crop = self.get_crop_rect(page)
        crop_top = page_rect.y0 + crop[1]      # 裁边顶（页坐标）
        crop_bottom = page_rect.y1 - crop[3]   # 裁边底（页坐标）

        spans: list[tuple[float, float]] = []
        try:
            d = pdf_page.get_text("dict")
            for block in d.get("blocks", []):
                for line in block.get("lines", []):
                    bbox = line.get("bbox")  # [x0, y0, x1, y1] (fitz 坐标)
                    if bbox is None:
                        continue
                    y0 = bbox[1]
                    y1 = bbox[3]
                    # 方案 A：放宽过滤——只要行与裁边区域有交集（含顶部/底部被裁切的
                    # 半行）即收集，保留真实底 y1。完全在裁边外的行（y1<=crop_top 或
                    # y0>=crop_bottom）仍排除。
                    if y0 < crop_bottom and y1 > crop_top:
                        rel_top = y0 - crop_top
                        rel_bottom = y1 - crop_top
                        spans.append((rel_top, rel_bottom))
        except Exception:
            spans = []

        spans.sort()

        # 去重：对顶差距 < 1.0 点的近似重复合并（保留后一条的真实底）
        deduped: list[tuple[float, float]] = []
        for span in spans:
            if not deduped or (span[0] - deduped[-1][0]) >= 1.0:
                deduped.append(span)

        self._line_spans_cache[page] = deduped
        return deduped

    def get_page_line_tops(self, page: int) -> list[float]:
        """返回该页文字行的顶 y（相对于裁边区域顶部，单位 PDF 点），升序、去重。

        薄封装：从 :meth:`get_page_line_spans` 取出每行顶坐标。返回的列表类型与既有
        契约（单元测试）保持一致，仍为 ``list[float]``。

        用于"按整行翻页"。放宽后返回与裁边区域有交集的行的顶（含被裁切半行的负顶坐标）。
        无文字（扫描版）返回空列表。

        Args:
            page: 页码（0-indexed）

        Returns:
            行顶 y 坐标列表（相对于裁边顶，点单位），升序去重
        """
        return [top for top, _ in self.get_page_line_spans(page)]

    def _render_single_page(self, page: int, width: int, dpr: float = 1.0) -> QPixmap:
        """渲染单个 PDF 页面（含裁边）。

        使用超采样渲染：按 physical_width * SUPERSAMPLE_FACTOR 渲染，
        然后缩放到 physical_width 并设置 setDevicePixelRatio(dpr)，
        使得 Qt 在显示时进行高质量下采样，文字边缘更锐利。

        Args:
            page: 页码
            width: 目标宽度（逻辑像素）
            dpr: 设备像素比

        Returns:
            渲染后的 QPixmap
        """
        if self._doc is None:
            return QPixmap()

        pdf_page = self._doc[page]
        page_rect = pdf_page.rect

        # 计算裁边后的页面区域
        crop = self.get_crop_rect(page)
        clip_rect = fitz.Rect(
            page_rect.x0 + crop[0],
            page_rect.y0 + crop[1],
            page_rect.x1 - crop[2],
            page_rect.y1 - crop[3],
        )

        # 确保 clip_rect 有效
        if clip_rect.is_empty or clip_rect.width <= 0 or clip_rect.height <= 0:
            clip_rect = page_rect

        # 目标物理像素宽度
        physical_width = int(width * dpr)

        # 超采样：渲染更高分辨率，下采样后更清晰
        render_width = int(physical_width * self.SUPERSAMPLE_FACTOR)
        zoom = render_width / clip_rect.width if clip_rect.width > 0 else 1.0
        mat = fitz.Matrix(zoom, zoom)

        # 渲染像素硬上限（防御退化裁边，INC-29）：
        # clip_rect 过窄（如只剩 8pt 宽的残条）时 zoom 会被放大数百倍，
        # get_pixmap 会申请 GB 级位图 → 分配失败返回 null QImage →
        # qimage_to_gray_array 取像素缓冲时抛 AttributeError。
        # 超限即放弃该页裁边、按整页尺寸重算 zoom，确保不会申请超大位图。
        est_height_px = clip_rect.height * zoom
        est_pixels = clip_rect.width * zoom * est_height_px
        if est_height_px > MAX_RENDER_HEIGHT_PX or est_pixels > MAX_RENDER_PIXELS:
            logger.warning(
                "裁边区域渲染尺寸超上限，放弃该页裁边（page=%d，clip=%s，"
                "预计 %.0f×%.0f px = %.2f MPx）",
                page,
                clip_rect,
                clip_rect.width * zoom,
                est_height_px,
                est_pixels / 1_000_000,
            )
            clip_rect = page_rect
            zoom = render_width / clip_rect.width if clip_rect.width > 0 else 1.0
            mat = fitz.Matrix(zoom, zoom)

        # 渲染（使用抗锯齿获得清晰文字）
        # 开启"扫描件文字加深"时：彩色页走普通 RGB 路径；其余页渲染灰度，
        # 在全分辨率上统计对比度后再决定是否做自适应色阶（灰度渲染比 RGB 快约
        # 60%，且统计只花几毫秒）。
        enhance = self._enhance_strength > 0 and not self._page_is_color_preview(
            pdf_page, clip_rect
        )
        if enhance:
            pix = pdf_page.get_pixmap(
                matrix=mat,
                clip=clip_rect,
                alpha=False,
                colorspace=fitz.csGRAY,
            )
            gray = QImage(
                pix.samples,
                pix.width,
                pix.height,
                pix.stride,
                QImage.Format.Format_Grayscale8,
            ).copy()  # copy：脱离 fitz 的样本缓冲

            target_height = (
                int(gray.height() * physical_width / gray.width())
                if gray.width() > 0
                else 0
            )
            if target_height > 0 and (
                gray.width() != physical_width or gray.height() != target_height
            ):
                gray = gray.scaled(
                    physical_width, target_height,
                    Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                gray = gray.convertToFormat(QImage.Format.Format_Grayscale8)

            # 空图兜底（INC-29）：超大位图分配失败时 Qt 返回 null QImage，此时
            # 取像素缓冲会崩（constBits() 为 None → asstring 抛 AttributeError）。
            # 直接放弃本次增强，落到下方普通 RGB 渲染路径，绝不抛异常。
            gray_array = (
                qimage_to_gray_array(gray)
                if (not gray.isNull() and gray.width() > 0 and gray.height() > 0)
                else np.zeros((0, 0), dtype=np.uint8)
            )
            if gray_array.size > 0:
                lut = compute_enhance_lut(gray_array, self._enhance_strength)
                if lut is not None:
                    return QPixmap.fromImage(apply_lut_to_qimage(gray, lut))
                # 预览判定为需要增强、但整页统计后不再满足（罕见）：退回灰度原图
                return QPixmap.fromImage(
                    gray.convertToFormat(QImage.Format.Format_RGB888)
                )
            logger.warning(
                "页面灰度位图为空（渲染位图分配失败），退回普通 RGB 渲染"
                "（page=%d，clip=%s）",
                page,
                clip_rect,
            )

        pix = pdf_page.get_pixmap(
            matrix=mat,
            clip=clip_rect,
            alpha=False,
        )

        # 转换为 QPixmap
        qimage = QImage(
            pix.samples,
            pix.width,
            pix.height,
            pix.stride,
            QImage.Format.Format_RGB888,
        )
        pixmap = QPixmap.fromImage(qimage)

        # 缩放到目标物理像素尺寸（高质量下采样）
        target_height = int(pixmap.height() * physical_width / pixmap.width()) if pixmap.width() > 0 else 0
        if target_height > 0 and (pixmap.width() != physical_width or pixmap.height() != target_height):
            scaled = pixmap.scaled(
                physical_width, target_height,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            return scaled

        return pixmap

    def _page_is_color_preview(self, pdf_page, clip_rect) -> bool:
        """用极小预览图判断该页是否为彩色页（彩色页跳过灰度化，避免失真）。

        只判断颜色，不判断对比度：低分辨率预览会把文字插值成灰色，无法可靠
        区分"墨色本就黑"与"墨色发浅"，对比度判定放在全分辨率灰度渲染后做。
        任何异常都返回 False——增强是可选功能，绝不能影响正常渲染。
        """
        if self._enhance_strength <= 0:
            return False
        try:
            preview = pdf_page.get_pixmap(
                matrix=fitz.Matrix(0.18, 0.18), clip=clip_rect, alpha=False
            )
            if preview.width < 8 or preview.height < 8:
                return False
            arr = np.frombuffer(preview.samples, dtype=np.uint8)
            arr = arr.reshape(preview.height, preview.stride)[
                :, : preview.width * 3
            ].reshape(preview.height, preview.width, 3)
            return is_color_page(arr)
        except Exception as exc:  # 增强失败必须静默降级为原样渲染
            logger.debug("跳过扫描件文字加深（彩色判定失败）：%s", exc)
            return False

    def _start_crop_worker(self) -> None:
        """启动后台裁边计算线程。"""
        if self._doc is None:
            return

        # 如果已有裁边缓存，跳过
        if self._per_page_crop:
            return

        if self._crop_worker is not None:
            self._crop_worker.cancel()
            self._crop_worker.wait(3000)

        self._crop_worker = CropWorker(
            self._file_path,
            self._doc.page_count,
            parent=self,
        )
        self._crop_worker.crop_progress.connect(self.crop_progress.emit)
        self._crop_worker.crop_done.connect(self._on_crop_done)
        self._crop_worker.start()

    def _on_crop_done(self, data: dict) -> None:
        """裁边计算完成的回调。"""
        self._global_crop = data.get("global_crop", [0, 0, 0, 0])
        self._per_page_crop = data.get("per_page_crop", {})

        # 保存裁边缓存
        self._save_crop_cache()

        # 清除渲染缓存，重新渲染
        self._cache.clear()
        self._line_tops_cache.clear()
        self._line_spans_cache.clear()
        self.crop_completed.emit()

    def _make_cache_key(self, page: int, width: int, dpr: float = 1.0) -> str:
        """生成缓存键（含加深强度，避免切档后读到旧图）。"""
        crop = self.get_crop_rect(page)
        return (
            f"{self._file_path}:{page}:{width}:{dpr:.2f}:{crop}"
            f":e{self._enhance_strength}"
        )

    def _load_crop_cache(self) -> None:
        """从磁盘加载裁边缓存。

        缓存 JSON 顶层带 ``cache_version`` 字段（当前为 ``CROP_CACHE_VERSION``）。
        不匹配则丢弃整个缓存（``_global_crop`` / ``_per_page_crop`` 留空，
        后续 :meth:`_start_crop_worker` 会在后台重新计算）—— 这能避免"旧算法
        算过的 per_page_crop 把新算法修复掉的 left=0 问题又喂回去"，是 cache
        兼容性保证的关键。
        """
        from src.utils.crypto_utils import compute_file_hash
        try:
            file_hash = compute_file_hash(self._file_path)
            cache_dir = get_cache_dir() / "pdf"
            cache_file = cache_dir / f"{file_hash}_crop.json"
            if cache_file.exists():
                with open(cache_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                # 版本校验：缺失或低于当前版本则视为不兼容，丢弃
                cached_version = data.get("cache_version", 1)
                if cached_version < CROP_CACHE_VERSION:
                    self._global_crop = [0, 0, 0, 0]
                    self._per_page_crop = {}
                    return
                self._global_crop = data.get("global_crop", [0, 0, 0, 0])
                self._per_page_crop = data.get("per_page_crop", {})
        except Exception:
            self._global_crop = [0, 0, 0, 0]
            self._per_page_crop = {}

    def _save_crop_cache(self) -> None:
        """保存裁边缓存到磁盘。

        缓存 JSON 顶层带 ``cache_version`` 字段，供下次启动时校验。算法有
        不兼容变更时需自增 :data:`CROP_CACHE_VERSION`。
        """
        from src.utils.crypto_utils import compute_file_hash
        try:
            file_hash = compute_file_hash(self._file_path)
            cache_dir = get_cache_dir() / "pdf"
            cache_dir.mkdir(parents=True, exist_ok=True)
            cache_file = cache_dir / f"{file_hash}_crop.json"
            with open(cache_file, "w", encoding="utf-8") as f:
                json.dump({
                    "cache_version": CROP_CACHE_VERSION,
                    "global_crop": self._global_crop,
                    "per_page_crop": self._per_page_crop,
                }, f)
        except Exception:
            pass

    @staticmethod
    def _build_toc_tree(items: list[TocItem]) -> list[TocItem]:
        """将扁平的目录列表构建为树形结构。

        Args:
            items: 扁平的 TocItem 列表

        Returns:
            树形结构的 TocItem 列表
        """
        if not items:
            return []

        root_items: list[TocItem] = []
        stack: list[TocItem] = []

        for item in items:
            # 弹出栈中级别 >= 当前项的项
            while stack and stack[-1].level >= item.level:
                stack.pop()

            if stack:
                stack[-1].children.append(item)
            else:
                root_items.append(item)

            stack.append(item)

        return root_items
