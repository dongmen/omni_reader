"""OmniReader Lite - EPUB 渲染器

功能：
- 使用 ebooklib 解析 EPUB
- 提取目录（TOC）
- 使用 QTextBrowser 渲染 HTML 内容
- 支持自定义字体和字号
- 流式排版，自适应宽度

EPUB 渲染策略：
1. 保留原始 HTML 结构，避免 BeautifulSoup 重写导致结构损坏
2. 剥离 XML 声明和 DOCTYPE（QTextBrowser 不需要）
3. 保留 EPUB 原有 CSS，仅注入字体覆盖样式
4. 自动跳过纯 SVG 封面页（QTextBrowser 不支持 SVG）
5. 安全过滤：仅移除 <script> 标签

图片资源处理（2026-09-01 修复 MOBI/AZW3 图片不显示）
------------------------------------------------
QTextBrowser 用 ``setHtml()`` 渲染内存中的字符串，**没有 base URL**，
因此所有 ``<img src>`` 必须重写为本地绝对 ``file:///`` 地址，否则一律裂图。

实测两个真实缓存 EPUB + 一个普通 EPUB 暴露的六个缺陷
（实证数据与回归测试见 tests/test_epub_image_resource.py）：

- **D-A 跨书串图**：旧实现把图片写进全局共享目录
  ``<temp>/omni_reader_epub_images``，且只在 ``close()`` 才清理。
  Kindle 产物的图片名高度同质（``Images/image00213.jpeg`` 等），实测两本
  真实书有 4 个拍平后完全同名的图片 → 后打开的书会命中前一本的残留文件。
  现改为按源文件路径哈希分子目录，并在 ``load()`` 时清空重建。
- **D-B 字符串拍平导致全军覆没**：旧实现把 ``src`` 里的 ``/`` 直接换成 ``_``。
  KF8/AZW3 产物里 src 形如 ``../Images/image00213.jpeg``，拍平成
  ``.._Images_image00213.jpeg``，与 manifest 名拍平结果 ``Images_image00213.jpeg``
  **永远不相等** → 实测 4/4 全部改写失败。现改为以**当前文档自身的 href
  为基准**做相对路径解析（posixpath.normpath + urllib.parse.unquote）。
- **D-C 静默吞异常**：提取失败 ``except Exception: pass``。现记 WARNING 日志。
- **D-D ITEM_IMAGE 漏封面**：ebooklib 把 ``properties="cover-image"`` 的项
  实例化为 ``EpubCover``（type=10）而非 ``EpubImage``（type=1），
  ``get_items_of_type(ITEM_IMAGE)`` 取不到它。实测 KF8 书 5 张图只取到 4 张。
  现改为枚举 manifest 中所有 ``image/*`` 媒体类型。
- **D-E 替换串重复拼接 `="`**：旧实现把引号并进正则分组 1，又在替换串里
  再拼一次 `="`，产出 ``src="="file:///...""``——QTextBrowser 解析出的 src
  是字面量 ``"="``。这意味着**即便拍平命中了也照样裂图**（MOBI7 书 105/105
  全中招）。现把起始/结束引号单独分组，原样回填。
- **D-F 样式从未注入**：三本书的全部章节都写成自闭合 ``<head/>``，
  旧注入逻辑只认 ``</head>`` 与 ``<head ...>``，对 ``<head/>`` 都不匹配，
  导致 ``img { max-width: 100%; height: auto; }`` **从未生效**，图片按
  ``width="1260"`` 等固有尺寸渲染并溢出视口。现展开 ``<head/>`` 后注入。
"""

import hashlib
import logging
import posixpath
import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Optional
from urllib.parse import unquote

from PyQt6.QtCore import QObject
from PyQt6.QtGui import QPixmap

from src.constants import DEFAULT_FONT_FAMILY, DEFAULT_FONT_SIZE
from src.core.book_manager import TocItem
from src.renderers.base_renderer import BaseRenderer

logger = logging.getLogger(__name__)

# 临时图片根目录（其下再按书哈希分子目录，杜绝跨书串图）
_IMAGE_TEMP_ROOT = "omni_reader_epub_images"

# 未解析成功的 src 最多打印多少条 WARNING，避免大书刷屏
_MAX_UNRESOLVED_LOGS = 10

# <img src="..."> 的属性结构：
#   分组 1 = `src` 与等号；分组 2 = 起始引号；分组 3 = 原值；分组 4 = 结束引号（可能缺失）。
# 必须把引号单独分组：旧实现把引号并进分组 1，又在替换串里再拼一次 `="`，
# 产出 src="="file:///..."" 这种畸形属性（QTextBrowser 解析出的 src 是 "="），
# 即"拍平命中了也照样裂图"（修 D-E）。
# 结束引号也要纳入匹配，否则替换后原引号残留，变成 src="file:///...""。
_IMG_SRC_ATTR_RE = re.compile(r"""(src\s*=\s*)(['"])([^'"]*)(\2)?""")


class EpubRenderer(BaseRenderer):
    """EPUB 渲染器。

    使用 ebooklib 解析 EPUB 文件，提取章节内容和目录。
    通过 QTextBrowser 进行 HTML 渲染。
    """

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._book = None
        self._chapters: list[dict] = []
        self._toc: list[TocItem] = []
        self._font_family: str = DEFAULT_FONT_FAMILY
        self._font_size: int = DEFAULT_FONT_SIZE
        self._file_path: str = ""
        self._image_temp_dir: Optional[Path] = None
        # EPUB 内部资源名（规范小写）→ 提取到磁盘后的真实文件路径
        self._image_map: dict[str, Path] = {}
        # 已占用的磁盘文件名，保证同一本书内拍平后不撞名
        self._image_used_names: set[str] = set()
        # 已告警过的未解析 src，避免同一 src 反复刷日志
        self._unresolved_srcs: set[str] = set()

    def load(self, file_path: str) -> None:
        """加载 EPUB 文件。"""
        self._file_path = file_path
        try:
            import ebooklib
            from ebooklib import epub
            from bs4 import BeautifulSoup

            self._book = epub.read_epub(file_path)
            self._chapters = []
            self._toc = []
            # 重新加载前必须清空上一本书的图片映射，避免跨书误命中
            self._image_map = {}
            self._image_used_names = set()
            self._unresolved_srcs = set()

            # 按 spine 顺序提取章节（确保阅读顺序正确）
            # spine 定义了 EPUB 的线性阅读顺序
            spine_ids = [item_id for item_id, _ in self._book.spine]
            doc_items = {item.get_id(): item for item in self._book.get_items_of_type(ebooklib.ITEM_DOCUMENT)}

            for item_id in spine_ids:
                if item_id not in doc_items:
                    continue
                item = doc_items[item_id]
                content_bytes = item.get_content()
                content = content_bytes.decode("utf-8", errors="replace")

                # 使用 BeautifulSoup 仅提取标题（不修改整体 HTML）
                soup = BeautifulSoup(content_bytes, "html.parser")
                title = self._extract_chapter_title(soup)

                # 检测是否为纯 SVG 页面（QTextBrowser 不支持）
                is_svg_only = self._is_svg_only_content(content)

                self._chapters.append({
                    "id": item.get_id(),
                    "href": item.get_name(),
                    "title": title,
                    "content": content,
                    "is_svg_only": is_svg_only,
                })

            # 如果 spine 为空或未找到章节，回退到 ITEM_DOCUMENT 遍历
            if not self._chapters:
                for item in self._book.get_items_of_type(ebooklib.ITEM_DOCUMENT):
                    content_bytes = item.get_content()
                    content = content_bytes.decode("utf-8", errors="replace")
                    soup = BeautifulSoup(content_bytes, "html.parser")
                    title = self._extract_chapter_title(soup)
                    is_svg_only = self._is_svg_only_content(content)
                    self._chapters.append({
                        "id": item.get_id(),
                        "href": item.get_name(),
                        "title": title,
                        "content": content,
                        "is_svg_only": is_svg_only,
                    })

            # 提取目录
            self._toc = self._extract_toc()

            # 提取图片到临时目录，供 QTextBrowser 加载
            self._extract_images()

        except Exception as e:
            raise RuntimeError(f"EPUB 加载失败: {e}")

    def get_page_count(self) -> int:
        """返回章节数。"""
        return len(self._chapters)

    def render_page(self, page: int, width: int) -> QPixmap:
        """EPUB 不使用 QPixmap 渲染，返回空。"""
        return QPixmap()

    def get_toc(self) -> list[TocItem]:
        """获取 EPUB 目录。"""
        return self._toc

    def get_page_text(self, page: int) -> str:
        """获取章节纯文本。"""
        if 0 <= page < len(self._chapters):
            from bs4 import BeautifulSoup
            content = self._chapters[page]["content"]
            soup = BeautifulSoup(content, "html.parser")
            return soup.get_text(separator="\n", strip=True)
        return ""

    def jump_to_position(self, position: float) -> int:
        """根据相对位置跳转到章节。"""
        chapter = int(position * len(self._chapters))
        return max(0, min(chapter, len(self._chapters) - 1))

    def close(self) -> None:
        """释放资源。"""
        self._book = None
        self._chapters = []
        self._toc = []
        self._image_map = {}
        self._image_used_names = set()
        self._unresolved_srcs = set()
        # 清理本书专属的临时图片目录（只删自己那一个子目录）
        if self._image_temp_dir and self._image_temp_dir.exists():
            try:
                shutil.rmtree(self._image_temp_dir)
            except Exception as exc:
                logger.warning(
                    "清理 EPUB 临时图片目录失败：%s（%s）",
                    self._image_temp_dir, exc,
                )
            self._image_temp_dir = None

    def get_chapter_html(self, chapter: int) -> str:
        """获取指定章节的 HTML 内容（适配 QTextBrowser）。

        处理流程：
        1. 去除 XML 声明和 DOCTYPE
        2. 去除 <script> 标签（安全）
        3. 保留 <style> 标签，注入字体覆盖样式
        4. 修正图片路径指向临时目录
        5. 确保输出为标准 HTML

        Args:
            chapter: 章节索引

        Returns:
            带样式的 HTML 字符串
        """
        if not (0 <= chapter < len(self._chapters)):
            return ""
        return self._process_chapter_html(chapter, self._chapters[chapter].get("href", ""))

    def get_full_book_html(self) -> str:
        """获取全书的 HTML 内容（所有章节拼接，适配连续阅读）。

        将所有非 SVG 章节拼接为一个完整 HTML 文档，
        章节之间用分隔线连接，QTextBrowser 一次加载即可连续滚动阅读。

        Returns:
            包含全部章节的 HTML 字符串
        """
        parts = []
        for i, ch in enumerate(self._chapters):
            if ch.get("is_svg_only", False):
                continue
            chapter_html = self._process_chapter_html(i, ch.get("href", ""))
            if chapter_html:
                # 提取 <body> 内的内容，避免多个 <html><head><body> 嵌套
                body_content = self._extract_body_content(chapter_html)
                if body_content:
                    # 章节间加分隔线和间距
                    if parts:
                        parts.append(
                            "<hr style='border: none; border-top: 1px solid #ddd; "
                            "margin: 2em 1em;'/>"
                        )
                    parts.append(body_content)

        if not parts:
            return ""

        # 组装完整 HTML，字体样式只注入一次
        font_style = self._build_font_style()
        full_html = (
            f"<html><head>{font_style}</head><body>"
            + "".join(parts)
            + "</body></html>"
        )
        return full_html

    def get_chapter_title(self, chapter: int) -> str:
        """获取章节标题。"""
        if 0 <= chapter < len(self._chapters):
            return self._chapters[chapter]["title"]
        return ""

    def is_svg_only(self, chapter: int) -> bool:
        """检查指定章节是否为纯 SVG 内容（QTextBrowser 无法显示）。"""
        if 0 <= chapter < len(self._chapters):
            return self._chapters[chapter].get("is_svg_only", False)
        return False

    def get_first_text_chapter(self) -> int:
        """返回第一个非 SVG 的章节索引（用于跳过封面）。"""
        for i, ch in enumerate(self._chapters):
            if not ch.get("is_svg_only", False):
                return i
        return 0

    def set_font(self, family: str, size: int) -> None:
        """设置字体和字号。"""
        self._font_family = family
        self._font_size = size

    # ============================================================
    # 内部方法
    # ============================================================

    def _process_chapter_html(self, chapter: int, base_href: str = "") -> str:
        """处理单个章节的 HTML 内容（供 get_chapter_html 和 get_full_book_html 复用）。

        Args:
            chapter: 章节索引
            base_href: 该章节文档在 EPUB 中的内部路径（如 ``Text/part0000.xhtml``），
                作为解析相对图片路径的基准。留空时退化为「相对 EPUB 根」解析。

        Returns:
            适配 QTextBrowser 的 HTML 字符串
        """
        raw_html = self._chapters[chapter]["content"]
        if not base_href:
            base_href = self._chapters[chapter].get("href", "")

        # 1. 去除 XML 声明和 DOCTYPE
        html = re.sub(r"<\?xml[^?]*\?>\s*", "", raw_html, flags=re.IGNORECASE)
        html = re.sub(r"<!DOCTYPE[^>]*>\s*", "", html, flags=re.IGNORECASE)

        # 2. 去除 <script> 标签及其内容（安全）
        html = re.sub(
            r"<script\b[^<]*(?:(?!<\/script>)<[^<]*)*<\/script>",
            "",
            html,
            flags=re.IGNORECASE | re.DOTALL,
        )

        # 3. 修正图片路径：以本文档 href 为基准解析，替换为 file:/// 绝对地址
        if self._image_map:
            html = self._rewrite_image_paths(html, base_href)

        # 4. 注入字体样式（内含 img 自适应规则，见 _inject_head_style）
        html = self._inject_head_style(html, self._build_font_style())

        return html

    @staticmethod
    def _inject_head_style(html: str, style: str) -> str:
        """把样式串注入 HTML 的 ``<head>`` 中。

        QTextBrowser 依赖这段注入样式实现字体覆盖与**图片自适应**
        （``img { max-width: 100%; height: auto; }``）。实测三本真实书
        （两本 MOBI 转换产物 + 一本普通 EPUB）的全部章节都写成自闭合的
        ``<head/>``，旧实现只在 ``</head>`` 或常规 ``<head ...>`` 处插入，
        对 ``<head/>`` 两种情况都不匹配，导致样式**整体从未生效**：
        字体设置无效，且图片按 ``width="1260"`` 等固有尺寸渲染而溢出视口
        ——这正是"图片显示不正常"的组成部分。此处把 ``<head/>`` 展开后注入。

        Args:
            html: 已清洗 script 的章节 HTML
            style: 待注入的 ``<style>...</style>`` 串

        Returns:
            注入样式后的 HTML
        """
        if not style:
            return html

        # 1) 常规闭合：插到 </head> 之前
        head_close = re.search(r"</head\s*>", html, re.IGNORECASE)
        if head_close:
            return html[:head_close.start()] + style + html[head_close.start():]

        # 2) 自闭合 <head/> / <head />：展开为 <head>...</head>
        self_closing = re.search(r"<head\s*/>", html, re.IGNORECASE)
        if self_closing:
            return (
                html[:self_closing.start()]
                + f"<head>{style}</head>"
                + html[self_closing.end():]
            )

        # 3) 常规开标签：插到开标签之后
        head_open = re.search(r"<head(?:\s[^>]*)?>", html, re.IGNORECASE)
        if head_open:
            return html[:head_open.end()] + style + html[head_open.end():]

        # 4) 没有 head：整体包裹
        return f"<html><head>{style}</head><body>{html}</body></html>"

    def _build_font_style(self) -> str:
        """构建字体覆盖 CSS 样式字符串。"""
        return (
            f"<style>"
            f"body {{ font-family: '{self._font_family}', serif !important; "
            f"font-size: {self._font_size}px !important; line-height: 1.8 !important; margin: 1em !important; }}"
            f"p, div, span, li, td, th, blockquote, pre {{ "
            f"font-family: '{self._font_family}', serif !important; "
            f"font-size: {self._font_size}px !important; }}"
            f"h1 {{ font-size: {self._font_size * 1.8:.0f}px !important; }}"
            f"h2 {{ font-size: {self._font_size * 1.5:.0f}px !important; }}"
            f"h3 {{ font-size: {self._font_size * 1.3:.0f}px !important; }}"
            f"h4 {{ font-size: {self._font_size * 1.1:.0f}px !important; }}"
            f"img {{ max-width: 100%; height: auto; }}"
            f"</style>"
        )

    @staticmethod
    def _extract_body_content(html: str) -> str:
        """从 HTML 中提取 <body> 标签内的内容。"""
        # 尝试匹配 <body>...</body>
        body_match = re.search(
            r"<body\b[^>]*>(.*)</body\s*>",
            html,
            re.IGNORECASE | re.DOTALL,
        )
        if body_match:
            return body_match.group(1).strip()
        # 没有 <body>，直接返回全部（去掉外层 <html><head>...）
        # 去除 <head>...</head> 部分
        no_head = re.sub(r"<head\b[^>]*>.*?</head\s*>", "", html, flags=re.IGNORECASE | re.DOTALL)
        # 去除 <html> 和 </html> 标签
        no_html = re.sub(r"</?html[^>]*>", "", no_head, flags=re.IGNORECASE)
        return no_html.strip()

    @staticmethod
    def _extract_chapter_title(soup) -> str:
        """从 HTML 中提取章节标题。"""
        for tag_name in ["h1", "h2", "h3", "h4", "h5", "h6"]:
            tag = soup.find(tag_name)
            if tag:
                return tag.get_text(strip=True)
        return ""

    @staticmethod
    def _is_svg_only_content(html: str) -> bool:
        """检测 HTML 内容是否仅包含 SVG 图形（无可见文本）。"""
        # 去除标签后检查是否有可见文本
        text = re.sub(r"<[^>]+>", "", html)
        text = re.sub(r"\s+", "", text)
        if text:
            return False
        # 没有文本，检查是否有 SVG
        return bool(re.search(r"<svg\b", html, re.IGNORECASE))

    # ------------------------------------------------------------
    # 图片资源：提取与路径重写
    # ------------------------------------------------------------

    @staticmethod
    def _image_dir_key(file_path: str) -> str:
        """按源文件路径生成稳定的临时目录名（路径哈希前 16 位）。

        用路径而非内容哈希，避免为大书重算 SHA-256；同一本书每次打开
        命中同一子目录，不同书天然隔离（修 D-A）。

        Args:
            file_path: EPUB 源文件路径

        Returns:
            16 位十六进制目录名
        """
        try:
            raw = str(Path(file_path).resolve())
        except Exception:
            raw = str(file_path)
        return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:16]

    @staticmethod
    def _normalize_resource_name(name: str) -> str:
        """把 EPUB 内部资源名规范成统一查找键。

        处理：URL 解码、去查询串与片段、反斜杠转正斜杠、去前导 ``/`` 与
        ``./``、``posixpath.normpath`` 折叠（含 ``../``）。

        Args:
            name: 原始资源名或 src

        Returns:
            规范化后的相对路径（无前导斜杠）
        """
        cleaned = unquote(name.split("#")[0].split("?")[0])
        cleaned = cleaned.replace("\\", "/").strip()
        if not cleaned:
            return ""
        # 去掉 file:// 之类的本地协议头（保留路径部分）
        lowered = cleaned.lower()
        if lowered.startswith("file://"):
            cleaned = cleaned[len("file://"):]
            cleaned = cleaned.lstrip("/")
        cleaned = cleaned.lstrip("/")
        try:
            cleaned = posixpath.normpath(cleaned)
        except Exception:
            return cleaned
        if cleaned in (".", ""):
            return ""
        return cleaned

    @staticmethod
    def _flatten_name(name: str) -> str:
        """把带目录的资源名拍平成安全的单个磁盘文件名。

        Args:
            name: EPUB 内部资源名，如 ``Images/cover.jpeg``

        Returns:
            磁盘安全文件名，如 ``Images_cover.jpeg``
        """
        flat = name.replace("/", "_").replace("\\", "_").strip()
        # 去掉 Windows 非法字符，避免写入失败
        flat = re.sub(r'[<>:"|?*\x00-\x1f]', "_", flat)
        return flat.lstrip("._") or "image"

    def _collect_image_items(self) -> list:
        """枚举 EPUB 中所有图片资源项。

        不只用 ``get_items_of_type(ITEM_IMAGE)``：ebooklib 会把
        ``properties="cover-image"`` 的项实例化为 ``EpubCover``（type=10），
        独立于 ``EpubImage``（type=1），仅靠 ITEM_IMAGE 会漏掉封面
        （实测 KF8 书 5 张图只取到 4 张，修 D-D）。

        Returns:
            图片资源项列表
        """
        import ebooklib

        if self._book is None:
            return []

        collected: list = []
        seen_ids: set = set()

        by_type = []
        try:
            by_type = list(self._book.get_items_of_type(ebooklib.ITEM_IMAGE))
        except Exception as exc:
            logger.warning("枚举 ITEM_IMAGE 失败：%s", exc)

        # 兜底：manifest 里所有 image/* 媒体类型
        by_media: list = []
        try:
            by_media = [
                item for item in self._book.get_items()
                if (getattr(item, "media_type", "") or "").lower().startswith("image/")
            ]
        except Exception as exc:
            logger.warning("遍历 manifest 失败：%s", exc)

        for item in list(by_type) + list(by_media):
            key = id(item)
            if key in seen_ids:
                continue
            seen_ids.add(key)
            collected.append(item)

        return collected

    def _extract_images(self) -> None:
        """将 EPUB 中的图片提取到**按书隔离**的临时目录，供 QTextBrowser 加载。

        目录为 ``<temp>/omni_reader_epub_images/<路径哈希>/``，且每次提取前
        清空重建，彻底杜绝跨书残留导致的串图（修 D-A）。
        同时建立「EPUB 内部资源名 → 磁盘真实路径」映射 ``self._image_map``。
        """
        if self._book is None:
            return

        image_items = self._collect_image_items()
        if not image_items:
            logger.info("EPUB 中未发现图片资源：%s", self._file_path)
            self._image_map = {}
            return

        self._image_temp_dir = (
            Path(tempfile.gettempdir())
            / _IMAGE_TEMP_ROOT
            / self._image_dir_key(self._file_path)
        )
        # 清空重建：同一本书重新加载时也不会残留旧图
        if self._image_temp_dir.exists():
            try:
                shutil.rmtree(self._image_temp_dir)
            except Exception as exc:
                logger.warning(
                    "清空 EPUB 临时图片目录失败：%s（%s）", self._image_temp_dir, exc
                )
        try:
            self._image_temp_dir.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            logger.error("创建 EPUB 临时图片目录失败：%s（%s）", self._image_temp_dir, exc)
            self._image_map = {}
            self._image_temp_dir = None
            return

        self._image_map = {}
        self._image_used_names = set()
        extracted = 0
        failed = 0

        for item in image_items:
            item_name = ""
            try:
                item_name = item.get_name() or ""
                data = item.get_content()
            except Exception as exc:
                failed += 1
                logger.warning("读取图片资源失败：%r（%s）", item_name, exc)
                continue

            if not data:
                failed += 1
                logger.warning("图片资源内容为空：%r", item_name)
                continue

            flat = self._flatten_name(self._normalize_resource_name(item_name) or item_name)
            flat = self._dedupe_name(flat)
            img_path = self._image_temp_dir / flat
            try:
                with open(img_path, "wb") as f:
                    f.write(data)
            except Exception as exc:
                failed += 1
                logger.warning("写入临时图片失败：%s（%s）", img_path, exc)
                continue

            extracted += 1
            self._register_image_keys(item_name, img_path)

        logger.info(
            "EPUB 图片提取完成：%s → 成功 %d 张，失败 %d 张（目录 %s）",
            self._file_path, extracted, failed, self._image_temp_dir,
        )
        if extracted == 0:
            self._image_map = {}

    def _dedupe_name(self, flat: str) -> str:
        """保证同一本书内拍平后的磁盘文件名唯一。

        Args:
            flat: 拍平后的候选文件名

        Returns:
            未被占用的文件名（必要时追加 ``__n`` 后缀）
        """
        if flat not in self._image_used_names:
            self._image_used_names.add(flat)
            return flat
        stem, dot, suffix = flat.rpartition(".")
        if not dot:
            stem, suffix = flat, ""
        index = 1
        while True:
            candidate = f"{stem}__{index}.{suffix}" if dot else f"{stem}__{index}"
            if candidate not in self._image_used_names:
                self._image_used_names.add(candidate)
                return candidate
            index += 1

    def _register_image_keys(self, item_name: str, img_path: Path) -> None:
        """为单个已提取的图片注册可用于查找的键。

        同时注册完整规范名、去 OEBPS 前缀名、拍平名与纯文件名，
        以兼容 src 写成 ``OEBPS/Images/x.jpg`` / ``/Images/x.jpg`` /
        ``Images_x.jpg`` 等各种形态。

        Args:
            item_name: EPUB 内部资源名
            img_path: 提取到磁盘后的路径
        """
        if not img_path.exists() or img_path.stat().st_size == 0:
            return

        norm = self._normalize_resource_name(item_name)
        if not norm:
            return

        keys = {norm}
        if norm.lower().startswith("oebps/"):
            keys.add(norm[len("oebps/"):])
        keys.add(posixpath.basename(norm))
        keys.add(norm.replace("/", "_"))

        for key in keys:
            lowered = key.lower()
            # 先到先得：撞名的通用键（如纯文件名）不覆盖已注册的精确键
            self._image_map.setdefault(lowered, img_path)

    def _lookup_image(self, key: str) -> Optional[Path]:
        """按规范化键查找已提取的图片路径。

        Args:
            key: 已规范化的资源名

        Returns:
            磁盘路径；未找到返回 None
        """
        if not key:
            return None
        lowered = key.lower()
        hit = self._image_map.get(lowered)
        if hit is not None:
            return hit
        if lowered.startswith("oebps/"):
            hit = self._image_map.get(lowered[len("oebps/"):])
            if hit is not None:
                return hit
        return self._image_map.get(lowered.replace("/", "_"))

    def _resolve_image_path(self, src: str, base_href: str = "") -> Optional[Path]:
        """解析 ``<img src>`` 指向的图片在磁盘上的真实路径。

        以**当前文档自身的 href 为基准**做相对路径解析，替代旧的字符串拍平
        （修 D-B）。依次尝试：

        1. 相对当前文档目录解析（``../Images/x.jpg`` ← ``Text/part0000.xhtml``）
        2. src 原样（相对 EPUB 根，如 ``Images/x.jpg``）
        3. 绝对路径形态（``/Images/x.jpg``，去掉前导斜杠）
        4. 纯文件名回退

        Args:
            src: ``<img src>`` 原始值
            base_href: 当前文档在 EPUB 中的内部路径

        Returns:
            磁盘路径；解析不到返回 None
        """
        cleaned = src.strip()
        if not cleaned:
            return None
        # 远程资源与内联 data URI 不处理
        lowered = cleaned.lower()
        if lowered.startswith(("http://", "https://", "data:", "//")):
            return None

        normalized = self._normalize_resource_name(cleaned)
        if not normalized:
            return None
        # 协议头（如 mailto: / ftp:）不处理
        if "://" in lowered and not lowered.startswith("file://"):
            return None

        base_dir = posixpath.dirname(self._normalize_resource_name(base_href))

        candidates: list[str] = []
        # 1) 相对当前文档解析
        if base_dir:
            candidates.append(posixpath.normpath(posixpath.join(base_dir, normalized)))
        else:
            candidates.append(normalized)
        # 2) src 原样（相对 OPF 根）
        candidates.append(normalized)
        # 3) 纯文件名回退
        basename = posixpath.basename(normalized)
        if basename and basename != normalized:
            candidates.append(basename)

        for candidate in candidates:
            hit = self._lookup_image(candidate)
            if hit is not None and hit.exists():
                return hit
        return None

    def _rewrite_image_paths(self, html: str, base_href: str = "") -> str:
        """将 HTML 中的相对图片路径重写为本地 file:/// 绝对地址。

        Args:
            html: 章节原始 HTML
            base_href: 当前文档在 EPUB 中的内部路径（相对解析基准）

        Returns:
            图片 src 已重写为绝对地址的 HTML
        """
        if not self._image_map:
            return html

        def replace_src(match: re.Match) -> str:
            prefix = match.group(1)   # 形如 `src = `
            quote = match.group(2)    # 起始引号，保持原单/双引号风格
            src = match.group(3)
            closing = match.group(4) or quote   # 原文缺结束引号时补一个

            resolved = self._resolve_image_path(src, base_href)
            if resolved is None:
                # 修 D-C：解析失败要可见，而不是静默返回原样
                if src not in self._unresolved_srcs:
                    self._unresolved_srcs.add(src)
                    if len(self._unresolved_srcs) <= _MAX_UNRESOLVED_LOGS:
                        logger.warning(
                            "未能解析图片资源：src=%r base=%r（书：%s）",
                            src, base_href, self._file_path,
                        )
                return match.group(0)

            abs_path = str(resolved).replace("\\", "/")
            return f"{prefix}{quote}file:///{abs_path}{closing}"

        return _IMG_SRC_ATTR_RE.sub(replace_src, html)

    def _extract_toc(self) -> list[TocItem]:
        """从 EPUB 中提取目录。"""
        if self._book is None:
            return []

        toc_items: list[TocItem] = []

        try:
            epub_toc = self._book.toc
            for item in epub_toc:
                if isinstance(item, tuple):
                    section = item[0]
                    children = item[1] if len(item) > 1 else []
                    toc_items.append(self._parse_toc_section(section, children))
                else:
                    toc_items.append(self._parse_toc_item(item))
        except Exception:
            for i, chapter in enumerate(self._chapters):
                title = chapter.get("title", f"章节 {i + 1}") or f"章节 {i + 1}"
                toc_items.append(TocItem(
                    title=title,
                    page=i,
                    level=1,
                    children=[],
                ))

        return toc_items if toc_items else [
            TocItem(title=f"章节 {i + 1}", page=i, level=1, children=[])
            for i in range(len(self._chapters))
        ]

    def _parse_toc_section(self, section, children: list) -> TocItem:
        """解析目录 Section。"""
        title = ""
        page = 0

        try:
            title = section.title if hasattr(section, "title") else str(section)
            href = section.href if hasattr(section, "href") else ""
            page = self._find_chapter_by_href(href)
        except Exception:
            pass

        child_items = []
        for child in children:
            if isinstance(child, tuple):
                child_items.append(self._parse_toc_section(child[0], child[1] if len(child) > 1 else []))
            else:
                child_items.append(self._parse_toc_item(child))

        return TocItem(
            title=title or f"章节 {page + 1}",
            page=page,
            level=1,
            children=child_items,
        )

    def _parse_toc_item(self, item) -> TocItem:
        """解析单个目录项。"""
        title = ""
        page = 0

        try:
            title = item.title if hasattr(item, "title") else str(item)
            href = item.href if hasattr(item, "href") else ""
            page = self._find_chapter_by_href(href)
        except Exception:
            pass

        return TocItem(
            title=title or f"章节 {page + 1}",
            page=page,
            level=1,
            children=[],
        )

    def _find_chapter_by_href(self, href: str) -> int:
        """根据 href 查找对应的章节索引。"""
        if not href:
            return 0

        clean_href = href.split("#")[0]

        for i, chapter in enumerate(self._chapters):
            if clean_href in chapter.get("href", ""):
                return i

        return 0
