"""OmniReader Lite - 全局常量定义

路径策略（便携优先）：
1. 优先在应用目录下创建 userdata/（便携模式，U盘可带走）
2. 如果应用目录不可写（如 Program Files），自动回退到
   %LOCALAPPDATA%/OmniReader Lite/userdata/
"""

import os
import sys
import tempfile
from pathlib import Path


def _compute_app_dir() -> Path:
    """计算应用根目录（便携模式）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    else:
        return Path(__file__).parent.parent


def _compute_userdata_dir() -> Path:
    """计算用户数据目录。

    优先在应用目录下创建 userdata/（便携模式）。
    如果应用目录不可写（如 D:\\Program Files），自动回退到
    %LOCALAPPDATA%/OmniReader Lite/userdata/。
    """
    preferred = _compute_app_dir() / "userdata"

    # 仅用 mkdir + 写入探针检测"应用目录是否可写"，以决定便携/回退。
    # 注意：清理探针文件的 unlink 失败（如被安全删除 shim 拦截）不应被
    # 误判为"目录不可写"，因此放到探测 try 之外单独吞掉（见 else 分支）。
    try:
        preferred.mkdir(parents=True, exist_ok=True)
        test_file = preferred / ".write_test"
        test_file.write_text("ok", encoding="utf-8")
    except (PermissionError, OSError):
        pass
    else:
        # 应用目录可写：使用便携模式。清理探针文件；
        # 清理失败（如被安全删除 shim 拦截）不影响便携判定。
        try:
            test_file.unlink(missing_ok=True)
        except OSError:
            pass
        return preferred

    # 应用目录不可写，回退到 %LOCALAPPDATA%
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        fallback = Path(local_app) / "OmniReader Lite" / "userdata"
    else:
        # 极端情况：没有 LOCALAPPDATA 环境变量
        fallback = Path.home() / ".omni_reader" / "userdata"

    try:
        fallback.mkdir(parents=True, exist_ok=True)
    except (PermissionError, OSError):
        # 最后的兜底：临时目录（比完全崩溃好）
        fallback = Path(tempfile.gettempdir()) / "OmniReader Lite" / "userdata"
        fallback.mkdir(parents=True, exist_ok=True)

    return fallback


# ============================================================
# 路径常量（延迟计算，避免模块加载时立即创建目录）
# ============================================================
APP_DIR: Path = _compute_app_dir()
USERDATA_DIR: Path = _compute_userdata_dir()
BOOKS_DIR: Path = USERDATA_DIR / "books"
CACHE_DIR: Path = USERDATA_DIR / "cache"

# ============================================================
# 字体常量
# ============================================================
DEFAULT_FONT_FAMILY: str = "Microsoft YaHei"
DEFAULT_FONT_SIZE: int = 14
FONT_SIZE_MIN: int = 10
FONT_SIZE_MAX: int = 36

# ============================================================
# PDF 裁边缓存版本号
# ============================================================
# 每次裁边算法发生可能影响缓存值正确性的不兼容变更时，必须自增此值。
# 旧版本 cache（无 version 字段或 version < 当前）将被 PdfRenderer 主动丢弃并重算，
# 避免加载历史遗留的"旧算法结果"导致白边残留（如 66adb26 之前的 np.any 噪声陷阱）。
#
# 版本历史：
# - v1: 早期 np.any(灰度<阈值) 算法，左/右缘孤立噪点会算成内容 → 大量 left=0
# - v2: 66adb26 引入"内容密度阈值"，按非白像素数判定；本版本起要求缓存带版本字段
# - v3: INC-29 引入"裁边合理性护栏"（CROP_MIN_KEEP_WIDTH_RATIO，仅宽度轴），把
#       "内容区窄于页面 30%"的退化横向裁边整体丢弃。旧缓存里这类 8pt 残条裁边必须
#       作废，否则仍会喂回渲染。
# - v4: INC-31 引入"边缘暗度占比"判据，跳过左/右缘的浅色纸底/装订阴影带。旧缓存
#       里的裁边结果不带该判据，必须作废重算。
CROP_CACHE_VERSION: int = 4

# ============================================================
# PDF 扫描页 OCR 缓存版本号
# ============================================================
# 每次 OCR 结果结构/聚合算法发生不兼容变更时必须自增；旧缓存文件名带版本号，
# 版本变更后自然不再命中，避免把旧版错别字/错位结果喂回重排 HTML。
# - v1: P2 初版（Tesseract image_to_data 行聚合 + 页级缓存）。
OCR_CACHE_VERSION: int = 1

# OCR 默认参数（可被 create_tesseract_ocr / PdfReflowRenderer 覆盖）
OCR_DEFAULT_LANG: str = "chi_sim+eng"
OCR_DEFAULT_DPI: int = 300
OCR_BATCH_SIZE: int = 5
OCR_LOW_CONF_THRESHOLD: float = 60.0
OCR_MIN_CHARS: int = 20
OCR_THUMB_DPI: int = 90

# ============================================================
# PDF 裁边常量
# ============================================================
CROP_WHITE_THRESHOLD: int = 240
CROP_SAFETY_MARGIN: int = 2
# 内容密度阈值：某边"非白像素数量"达到此比例（占该边长度的比例）才认定为内容。
# 用于过滤左/右缘的孤立灰噪点（如书籍扫描页 p141 的 5 个孤立像素）。
CROP_MIN_CONTENT_RATIO: float = 0.01
# 内容像素绝对下限：防止在窄维度上阈值过小（如 height 很小导致 1% 不足 1 像素）。
# 与 CROP_MIN_CONTENT_RATIO 取较大值作为最终判定阈值。
CROP_MIN_CONTENT_PIXELS: int = 8

# 边缘暗度占比判据（INC-31）：扫描页左/右缘常有"泛黄/浅灰纸底 + 装订阴影"，
# 其灰度集中在 230~245，虽非纯白（<240）却没有任何深色墨迹，会被上一条密度
# 判据误当成正文，导致整条白边裁不掉。真文字即使偏淡（灰度 <=210）也有相当
# 比例的像素明显深于纸底。故候选列除满足非白密度外，还要求"明显暗像素占非白
# 像素的比例"达到下限，才认定为正文；否则判为纸底带继续向内扫描。
# 只作用于左/右边缘，上/下边缘与 INC-29 宽度护栏均不受影响。
CROP_EDGE_INK_ANCHOR: int = 200      # 暗像素锚点灰度（严格小于）
CROP_EDGE_INK_RATIO: float = 0.08    # cnt(<anchor) / cnt(<white) 的下限

# 裁边合理性下限（**仅用于宽度轴**）：裁边后内容区宽度至少占页面的比例。
# 真实内容区不可能窄于页面 30%；低于此说明是噪点/边缘伪影骗过了内容密度扫描
# （如"地缘看世界.pdf" p96 的右缘纵向线段，裁完只剩 8pt 宽），或页面本就基本空白
# （如整页空白页/分隔页），此时"整页显示"才是正确行为，横向裁边应整体放弃。
#
# 为什么只护宽度轴、不护高度轴：
# _render_single_page 的 zoom = render_width / clip.width，只由**宽度**决定。
# 横向裁得过窄（8pt）会把 zoom 放大数百倍（1800/8 = 225），get_pixmap 申请
# 1.09GB 位图 → 分配失败 → 渲染崩溃；而纵向裁得再窄，渲染高度 = clip.height × zoom
# 反而更小，不可能放大位图，与本次崩溃无因果关系。给高度轴加护栏只会误伤
# "正文只占中上部、下方大片空白"的正常页（如该书 p4/p106/p157/p187，
# 原 keep_h 仅 0.115~0.221，裁掉底边后正文可放大约 1.27 倍、滚动量少 3.5 倍），
# 使其退化为整页显示、白占 78%~89% 的屏幕，故高度轴一律保持原算法结果。
CROP_MIN_KEEP_WIDTH_RATIO: float = 0.3
CONTINUOUS_SEPARATOR_HEIGHT: int = 4

# ============================================================
# 渲染像素硬上限（防御退化裁边）
# ============================================================
# 正常页（A4/16 开扫描页、1200px 宽 @1.5x 超采样）渲染高度约 2~4 千像素；
# 退化裁边（如只剩 8pt 宽的残条）会把 zoom 放大数百倍，get_pixmap 申请 GB 级
# 位图 → 分配失败返回 null QImage → 后续取像素缓冲时崩溃。以下上限确保任何
# 情况下都不会申请超大位图；超限即放弃该页裁边、整页渲染。
MAX_RENDER_HEIGHT_PX: int = 12000
MAX_RENDER_PIXELS: int = 32_000_000

# ============================================================
# 扫描版/图片版 PDF 遮罩估算行高
# ============================================================
# 扫描版/图片版 PDF 无法提取文字行时，底部半行遮罩使用的默认估算行高（像素）
# 普通 PDF 正文 12pt @ 96dpi 约 16px，考虑行距与常见排版，28px 是较稳健的默认
# 估算；能盖住底部截断行即可，不要求精确。优先由 _estimate_scanned_pdf_line_height
# 按可见页高度动态估算，此常量仅作为兜底默认值。
DEFAULT_SCANNED_PDF_LINE_HEIGHT: int = 28

# ============================================================
# 缓存常量
# ============================================================
CACHE_MAX_SIZE_MB: int = 100
CACHE_PRELOAD_PAGES: int = 3

# ============================================================
# 高亮颜色
# ============================================================
HIGHLIGHT_COLORS: dict[str, str] = {
    "black": "#000000",
    "yellow": "#FFF176",
    "blue": "#64B5F6",
    "green": "#81C784",
    "red": "#E57373",
}

# 各标注工具的默认颜色（HIGHLIGHT_COLORS 键名）。
# 划线默认黑色（钢笔感），高亮默认黄色（浅底不挡字）。
ANNOTATION_DEFAULT_COLOR: dict[str, str] = {
    "underline": "black",
    "highlight": "yellow",
}

# ============================================================
# 支持的文件格式
# ============================================================
SUPPORTED_FORMATS: dict[str, str] = {
    ".pdf": "pdf",
    ".epub": "epub",
    ".md": "md",
    ".mobi": "mobi",
    ".azw3": "azw3",
    ".azw": "azw3",
    ".txt": "txt",
}

# ============================================================
# 应用信息
# ============================================================
APP_NAME: str = "OmniReader Lite"
APP_VERSION: str = "1.0.0"

# ============================================================
# 主题常量
# ============================================================
THEME_LIGHT: str = "light"
THEME_DARK: str = "dark"
THEME_SEPIA: str = "sepia"

# ============================================================
# 裁边模式（默认逐页裁边，每页独立去除白边）
# ============================================================
CROP_MODE_GLOBAL: str = "global"
CROP_MODE_PER_PAGE: str = "per_page"
DEFAULT_CROP_MODE: str = CROP_MODE_PER_PAGE

# ============================================================
# 阅读模式
# ============================================================
READ_MODE_SINGLE: str = "single"
READ_MODE_CONTINUOUS: str = "continuous"

# ============================================================
# 缩放模式
# ============================================================
ZOOM_FIT_PAGE: str = "fit_page"       # 适合页面：整页缩放至视口内（宽高都适配）
ZOOM_FIT_WIDTH: str = "fit_width"     # 适合宽度：页面宽度填满视口
ZOOM_FIT_CONTENT: str = "fit_content" # 适合内容：裁边后内容宽度填满视口（比适合宽度更紧凑）
ZOOM_CUSTOM: str = "custom"           # 自定义缩放比例

# 预设缩放比例（自定义模式下的可选值）
ZOOM_PRESETS: list[float] = [
    0.50, 0.75, 1.00, 1.25, 1.50, 1.75, 2.00, 2.50, 3.00, 4.00,
]

# 默认缩放模式
DEFAULT_ZOOM_MODE: str = ZOOM_FIT_CONTENT
DEFAULT_ZOOM_SCALE: float = 1.0

# ============================================================
# 阅读历史
# ============================================================
MAX_HISTORY_ITEMS: int = 10
