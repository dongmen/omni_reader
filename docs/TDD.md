# OmniReader Lite 技术设计文档（TDD）

> 版本 v1.9 | 更新 2026-09-07 | 状态 发布 | 负责 架构师

**作者**：架构师 高见远  
**技术栈**：Python 3.13 + PyQt6 + PyInstaller（便携绿色版）  
**目标平台**：Windows 10（1903+）/ Windows 11（64位）  

## 本文档定位与与其他文档关系

本文档是 OmniReader Lite 的**完整技术设计文档**，覆盖模块划分、数据结构、接口与类图、关键时序图、关键算法与**一致性分析（INC）**。**高层系统总览**（分层、组件、数据流、部署与运行环境）见 [./ARCHITECTURE.md](./ARCHITECTURE.md)；产品需求见 [./PRD.md](./PRD.md)。本文档与 ARCHITECTURE 互为补充、不重复：ARCHITECTURE 回答"系统由什么组成、如何部署"，TDD 回答"各模块如何设计与实现"。本文档所有设计描述均以实际源码为准（源码位于 `omni_reader/src/`）。

> **v1.2 修订说明**：基于 v1.1（2026-07-29）修订，与 PRD v1.2 对齐。主要变更：① 反映近期实现修复——INC-01/02/03/10/11 标记为**已修复**并补实现细节，新增 **INC-12**（画布背景跟随主题）；② 补齐**扫描版 PDF 连续滚动翻页回退**与**扫描版 PDF 底部遮罩**设计；③ 嵌入完整类图与时序图（原独立 `.mermaid` 文件已删除，单一来源）；④ 补版本头/术语表/文档定位段，清除 `PAGE_TURN_OVERLAP` 残留。

> **v1.3 修订说明（2026-08-24）**：对齐 2026-08-21 两批代码修复，修正文档与代码的不一致（详见 `./PRD_INCONSISTENCIES.md`）。主要变更：① **裁边算法**（§4.2.2 步骤 3、§8.1 伪代码）由"首个非白像素（`np.any`）"更正为"**内容密度阈值**（`np.count_nonzero >= min_content_row/col`）"，补常量 `CROP_MIN_CONTENT_RATIO=0.01`/`CROP_MIN_CONTENT_PIXELS=8`（INC-13，A+B 修复）；② **行表末行底**（§8.7.2）由"页底"更正为"真实文字行底"，删 over-hide bug（INC-14，半行修复）；③ **扫描版翻页**（§4.2.4 D、§8.4.2）补 `_snap_scanned_top_to_line` 首行对齐；④ 补 `get_page_line_spans`（§8.7.1）、`get_crop_rect` 安全网（§8.1，no-op 诚实标注）；⑤ Constants 类图（§3.1）补裁边相关常量与默认模式；⑥ §10.4 新增 INC-13/INC-14。

> **v1.4 修订说明（2026-08-27）**：标注功能与竖屏适配文档化，修正文档与代码的不一致。主要变更：① 删除已移除的「1:1」缩放按钮相关描述；② §8.7.1 行提取过滤由"完全落在裁边内"放宽为"与裁边区域有交集即收录"（**方案 A**，含被裁半行），更新伪代码与 `get_page_line_spans` 语义（§4.2.4、§8.1、§8.7、§10.4 INC-06 同步）；③ §3.1 类图与 §6.2 字段表将 `Annotation` 更正为统一模型（`annotation_type ∈ {underline, highlight}`、`rect` 归一化四元组、`comment` 可选，移除陈旧的 `start_pos`/`end_pos` 与 "comment" 类型）；④ 新增标注子系统（双渲染路径、标注模式工具条、标注列表面板/导出）与工具条「⋯」溢出折叠说明（与 ARCHITECTURE §2.3/§2.4 对齐）；⑤ 颜色键扩展为黑/黄/蓝/绿/红（与 `HIGHLIGHT_COLORS` 一致）。

> **v1.9 修订说明（2026-09-07）**：**INC-24（P0）修复闭环**（commit 47c5b44 + aca621c，BugFix 团队流程：工程师实现 → QA 独立复验（5 处变异验证，2 处存活驳回）→ 第二轮补齐）。新增 `_pdf_lines_page_range` 行表窗口区间记录、`next_page`/`prev_page` 无文字页拦截（严格不等式保证单调）、`k<=0` 分支拦截、前进方向对称上界守卫；新增 `test_mixed_pdf_paging.py` 32 项，全量回归 425/425。登记 INC-27（行表按需窗口极端布局软误判，P3 观察项）。
> **v1.9 追记（2026-09-07 晚，commit 06a2370）**：**INC-25（P1）/ INC-26（P2）修复闭环**。INC-25：`CropWorker.run` 静默吞错改为记 WARNING（含文件/已完成页数/异常）+ 发射已成功页部分结果（部分裁边优于无裁边），`finally` 兜底关闭文档（修复异常路径句柄泄漏），取消路径保持静默；INC-26：新增 `_cancel_pending_settle_snap()` 并在 `open_book`/`close_book` 入口调用，消除跨书误吸附。新增 `test_crop_worker_error_handling.py`（5 项）/ `test_settle_snap_cancel.py`（4 项），变异验证两处均被杀，全量回归 **434/434**。§10.4 当前未闭环项仅剩 INC-18（P1）与 INC-27（P3 观察项）。
> **v1.9 追记二（2026-09-08，commit a0440a8）**：**INC-18（P1）修复闭环——§10.4 仅剩 INC-27（P3 观察项）**。`_update_pdf_line_mask` 分流由全局 `not self._pdf_lines` 改为按页 `_current_page_has_text_lines(top)`（与翻页/落位一致）；遮罩重构为**至多两段**（主段 `_pdf_mask_item` + 次段 `_pdf_mask_item2`，`_compute_pdf_mask_segments` 统一计算、`_apply_pdf_mask_segments` 渲染），**段永不跨越页边界**：文字段用行表精确钳制，扫描段按页顶锚定估算网格、下页为文字页时由行表精确补段；纯文字/纯扫描文档行为与修复前逐像素一致（护栏），无 `_page_layouts` 时退化旧路径。新增 `test_mixed_pdf_mask.py` 7 项；变异验证 4 处全部被杀；全量回归 **441/441**（56 批，`run_limited --batch 8`）。独立 QA 复验（严过关）：代码/测试审查、定向复跑、4 处**自设**变异全杀、回归抽查 15 项，路由判定 NoOne；复验提出的"扫描页→连续扫描页跨页遮罩可能越界"登记为 **INC-28**（P3 观察项）。§10.4 未闭环仅剩 INC-27/28（P3 观察项）。
> **v1.10 追记（2026-12-17，commit ea52613 + dbb69fd）**：**INC-29（P1）修复闭环——PDF 退化裁边致渲染崩溃**。用户实测《地缘看世界》第 95~96 页崩溃于 `pdf_enhance.qimage_to_gray_array`（`'NoneType' object has no attribute 'asstring'`）。根因：第 96 页几乎空白但右缘有纵向线段，`CropWorker._compute_page_crop` 返回 `(1804,0,0,0)`，1812pt 页宽仅剩 8pt 内容区 → `zoom = render_width/clip.width = 225` → `get_pixmap` 申请 1800×606,825（1.09GB）→ `scaled` 分配失败返回 null QImage → `constBits()` 为 None。修复：① `CropWorker._compute_page_crop` 增**宽度轴**护栏 `CROP_MIN_KEEP_WIDTH_RATIO=0.3`（保留率过低则 left=right=0；**高度轴刻意不加护栏**——纵向裁边不放大 zoom，加了会误伤第 4/106/157/187 页的空白底边裁剪）；② `_render_single_page` 渲染前像素估算上限 `MAX_RENDER_HEIGHT_PX=12000` / `MAX_RENDER_PIXELS=32M`，超限退回整页；③ `qimage_to_gray_array` 对 null 图返回 `(0,0)` 空数组、增强分支空图回退 RGB；④ `_render_visible_pages` 单页 try/except + warning + continue；⑤ `CROP_CACHE_VERSION` 2→3。新增 `test_crop_sanity_and_render_guard.py` 9 项（`test_omni_reader.py` 两个密度阈值用例改为临时关闭护栏运行，断言未削弱）。独立 QA 两轮复验（严过关）：Round1 判出高度轴误伤 4 页 → 工程师收窄；Round2 PASS（NoOne）——全书 359 页仅 p96/p278 两页裁边变化、纵向裁边零丢失、33 次真实渲染零异常、变异 M1~M9 全杀、全量回归 **468/468**（59 批，22 个测试文件）。
> **v1.8 修订说明（2026-09-04）**：代码逻辑审查（三轮独立审计 + 主理人逐行复核）发现 3 项新缺陷登记为 INC-24~26（混合文档键盘翻页跳过扫描页 P0、CropWorker 静默吞错 P1、settle-snap 定时器跨书不取消 P2），均为代码待修复项；另更正 Book 数据模型 `file_hash` 字段描述（"完整 SHA-256" → 前 16 位截断，与 `compute_file_hash` 实现一致）。
> **v1.7 修订说明（2026-09-04）**：文档一致性第二轮审计（对齐 08-31~09-03 代码变更，详见 `./PRD_INCONSISTENCIES.md` #12~#17）。主要变更：① **新增 §4.5 Markdown 渲染管线**（433706b：mistune 3.x + Pygments + QTextBrowser，`TEXT_MODE_RENDERERS`/`FULL_HTML_RENDERERS` 常量重构）并同步 §1 选型表、§2.2 模块表（补 `markdown_renderer.py`）；② **§8.1 与 INC-13 更正 `get_crop_rect` 语义**——87c726e 已移除逐页模式的 `max(逐页, 全局下界)` 兜底，改为直接返回该页结果；③ **§1/§2.2/§9 MOBI 转换方案更正**为"内嵌 `mobi` 库优先、calibre 可选回退"（4f12436 引入 `mobi_converter.py`，此前仅时序图/错误处理表更新，选型表与模块表漏改）；④ §4.3.1 步骤 5 图片路径重写更新（46e2e4c：临时目录按书哈希隔离、以文档 href 为基准解析、manifest 全 image/* 扫描、`<head/>` 展开）；⑤ §10.4 新增 INC-20~INC-23。

## 术语表

| 术语 | 含义 |
|------|------|
| 主题（theme） | 阅读器外观主题，取值 `light` / `dark` / `sepia` |
| 画布 | PDF 模式下承载页面位图的 `QGraphicsView`（配合 `QGraphicsScene`） |
| 文本区 | EPUB/TXT 模式下承载流式文本的 `QTextBrowser` |
| 底部半行遮罩 | 翻页后视口底部未完整显示的半行，以与背景同色的遮罩盖住，保证视口只显示完整行 |
| 扫描版 PDF | 无可提取文字行（`get_text("dict")` 不产生 line）的 PDF；其整行翻页回退为整屏（视口步长）翻页并钳制到滚动条上下限 |
| 裁边（crop） | 裁掉 PDF 页面白边；模式 `per-page`（逐页独立）/ `global`（全书统一，取内容区域**并集**） |

---

## 目录

1. [架构概览](#1-架构概览)
2. [模块设计](#2-模块设计)
3. [数据模型与类图](#3-数据模型与类图)
4. [渲染引擎设计](#4-渲染引擎设计)
5. [UI 架构](#5-ui-架构)
6. [存储方案](#6-存储方案)
7. [打包与部署（交叉引用）](#7-打包与部署交叉引用)
8. [关键算法详解](#8-关键算法详解)
9. [错误处理与健壮性](#9-错误处理与健壮性)
10. [待改进事项与一致性分析](#10-待改进事项与一致性分析)

---

## 1. 架构概览

### 1.1 整体架构图

OmniReader Lite 采用 **MVC 变体架构**，结合 Qt 的 Signal/Slot 事件驱动机制实现各层解耦。核心设计思想是"渲染器抽象 + 双模式视图 + 便携存储"。

```mermaid
graph TB
    subgraph "视图层 (View)"
        MW[MainWindow<br/>主窗口 + 工具栏 + 状态栏]
        RV[ReaderView<br/>双模式阅读区]
        NP[NavPanel<br/>导航侧栏]
        SP[SearchPanel<br/>搜索侧栏]
        AT[AnnotationToolbar<br/>批注浮动工具条]
        SD[SettingsDialog<br/>设置对话框]
    end

    subgraph "控制器层 (Controller)"
        BM[BookManager<br/>书籍打开/格式识别/元数据提取]
        SE[SearchEngine<br/>全文搜索引擎]
        CV[Converter<br/>MOBI/AZW3→EPUB 转换]
    end

    subgraph "渲染层 (Renderer)"
        BR[BaseRenderer<br/>抽象基类]
        PR[PdfRenderer<br/>PDF 渲染 + 裁边 + 行提取]
        ER[EpubRenderer<br/>EPUB 渲染]
        TR[TxtRenderer<br/>TXT 渲染]
    end

    subgraph "存储层 (Storage)"
        PS[ProgressStore<br/>阅读进度]
        AS[AnnotationStore<br/>书签/批注/高亮]
        HS[HistoryStore<br/>阅读历史]
        IC[ImageCache<br/>LRU 图片缓存]
    end

    subgraph "基础设施 (Infrastructure)"
        CT[Constants<br/>全局常量/路径计算]
        PU[PathUtils<br/>目录管理]
        CU[CryptoUtils<br/>SHA-256 哈希]
        ST[Styles<br/>QSS 主题]
    end

    MW --> RV
    MW --> NP
    MW --> SP
    MW --> SD
    MW --> BM
    RV --> PR
    RV --> ER
    RV --> TR
    PR --> BR
    ER --> BR
    TR --> BR
    NP --> AS
    SP --> SE
    MW --> PS
    MW --> HS
    PR --> IC
    BM --> CV
    BM --> CU
    BM --> PU
    RV --> AT
    CT --> PU
    CT --> ST
```

### 1.2 分层结构

| 层次 | 职责 | 关键类/模块 | 通信方式 |
|------|------|------------|---------|
| **视图层** | 用户界面呈现与交互 | MainWindow, ReaderView, NavPanel, SearchPanel, SettingsDialog, AnnotationToolbar | Signal/Slot 事件 |
| **控制器层** | 业务逻辑调度 | BookManager, SearchEngine, Converter | 函数调用 + Signal 回传 |
| **渲染层** | 格式解析与内容渲染 | PdfRenderer, EpubRenderer, TxtRenderer（均继承 BaseRenderer） | Signal（page_rendered, crop_completed） |
| **存储层** | 数据持久化 | ProgressStore, AnnotationStore, HistoryStore, ImageCache | 同步 JSON 读写 |
| **基础设施** | 全局常量、路径计算、哈希、主题 | Constants, PathUtils, CryptoUtils, Styles | 模块级常量/函数 |

### 1.3 关键设计决策

| 决策 | 选择 | 理由 |
|------|------|------|
| 架构模式 | MVC 变体 + Qt Signal/Slot | Qt 框架天然适合事件驱动，Signal/Slot 实现视图与逻辑解耦 |
| 渲染器抽象 | BaseRenderer 抽象基类 + 多格式子类（PDF/EPUB/TXT/Markdown） | 策略模式，ReaderView 无需关心格式细节，统一接口调用 |
| PDF 视图 | QGraphicsView + QGraphicsScene | 支持 ItemIsSelectable、精确像素布局、HiDPI devicePixelRatio |
| EPUB/TXT 视图 | QTextBrowser | 内置 HTML/CSS 渲染、文字选择、光标操作，原生支持流式排版 |
| Markdown 解析 | mistune 3.x（GFM 插件）+ Pygments 行内高亮 | 轻量纯 Python、无 JS 依赖（QTextBrowser 不执行 JS，不用 highlight.js），产出 HTML 复用 EPUB 文本模式管线 |
| 文本模式判定 | `TEXT_MODE_RENDERERS` / `FULL_HTML_RENDERERS` 模块级常量 | 集中管理"文本模式"与"全文一次性渲染"的 isinstance 判定，避免散落各处的元组逐一维护（433706b 重构） |
| 图片缓存 | OrderedDict LRU | Python 内置数据结构，无需外部依赖，100MB 上限自动淘汰 |
| 裁边计算 | NumPy 矩阵运算 | 灰度图四边扫描向量化，比逐像素 Python 循环快 10x+ |
| PDF 整行翻页 | 场景坐标行表 `_pdf_lines` + 底部遮罩 | 行级翻页保证无重叠、不丢内容；扫描版回退页边界 |
| 数据存储 | 单文件 JSON（每书一个文件） | 轻量、可读、原子写入保证完整性；无需数据库 |
| 裁边缓存 | **独立 JSON 文件**（不进进度文件） | 以文件 SHA-256 为键，跨书籍/会话复用，落点 `userdata/cache/pdf/{hash}_crop.json` |
| MOBI/AZW3 | 内嵌 `mobi` 库（GPL-3.0-only）优先转换；calibre `ebook-convert` 仅作可选回退 | 无需用户安装 calibre；DRM 显式抛 `MobiDrmError`。内嵌库体积远小于 calibre，见 `src/core/mobi_converter.py`（4f12436） |
| 打包 | PyInstaller COLLECT 目录模式 | 便携版免安装，支持单目录分发 |

---

## 2. 模块设计

### 2.1 模块组件图

```mermaid
graph LR
    subgraph "入口"
        main["main.py<br/>应用入口 + 全局异常处理"]
    end

    subgraph "src/ui/"
        mw["main_window.py<br/>MainWindow"]
        rv["reader_view.py<br/>ReaderView + PdfScrollProxy"]
        np["nav_panel.py<br/>NavPanel"]
        sp["search_panel.py<br/>SearchPanel + SearchWorker"]
        at["annotation_toolbar.py<br/>AnnotationToolbar + CommentDialog"]
        sd["settings_dialog.py<br/>SettingsDialog + JumpSlider"]
        sty["styles.py<br/>QSS 主题"]
    end

    subgraph "src/renderers/"
        br["base_renderer.py<br/>BaseRenderer"]
        pr["pdf_renderer.py<br/>PdfRenderer + CropWorker"]
        er["epub_renderer.py<br/>EpubRenderer"]
        tr["txt_renderer.py<br/>TxtRenderer"]
    end

    subgraph "src/core/"
        bm["book_manager.py<br/>BookManager + 数据类"]
        ps["progress_store.py<br/>ProgressStore"]
        as2["annotation_store.py<br/>AnnotationStore"]
        hs["history_store.py<br/>HistoryStore"]
        se["search_engine.py<br/>SearchEngine"]
        cv["converter.py<br/>Converter"]
    end

    subgraph "src/utils/"
        ct["constants.py<br/>全局常量"]
        pu["path_utils.py<br/>PathUtils"]
        cu["crypto_utils.py<br/>CryptoUtils"]
        ic["image_cache.py<br/>ImageCache"]
    end

    main --> mw
    mw --> rv
    mw --> np
    mw --> sp
    mw --> sd
    mw --> bm
    rv --> pr
    rv --> er
    rv --> tr
    rv --> ic
    pr --> br
    er --> br
    tr --> br
    np --> as2
    sp --> se
    mw --> ps
    mw --> hs
    bm --> cv
    bm --> cu
    bm --> pu
    mw --> sty
    ct --> pu
    pr --> ct
```

### 2.2 模块职责表

| 模块路径 | 职责 | 依赖关系 |
|---------|------|---------|
| `main.py` | 应用入口、全局异常捕获、HiDPI 设置 | src/ui/main_window |
| `src/constants.py` | 路径计算、全局常量定义 | 无 |
| `src/ui/main_window.py` | 主窗口（工具栏+阅读区+状态栏）、业务编排 | book_manager, renderers/*, stores, ui/* |
| `src/ui/reader_view.py` | 双模式阅读区（PDF:QGraphicsView / EPUB+TXT:QTextBrowser）；**负责 PDF 整行翻页行表构建与底部半行遮罩** | renderers/*, image_cache |
| `src/ui/nav_panel.py` | 导航侧栏（目录树+书签列表） | book_manager, annotation_store |
| `src/ui/search_panel.py` | 搜索面板（后台搜索+结果列表） | book_manager, search_engine |
| `src/ui/annotation_toolbar.py` | 选中文字后的浮动批注工具条 | constants |
| `src/ui/settings_dialog.py` | 设置对话框（主题/字体/裁边模式） | constants |
| `src/ui/styles.py` | 三主题 QSS 样式表 | constants |
| `src/renderers/base_renderer.py` | 渲染器抽象基类 | 无 |
| `src/renderers/pdf_renderer.py` | PDF 渲染、裁边计算、裁边缓存、**文字行顶提取** | base_renderer, constants, image_cache, crypto_utils |
| `src/renderers/epub_renderer.py` | EPUB 解析、全书 HTML 拼接、图片提取 | base_renderer, constants |
| `src/renderers/txt_renderer.py` | TXT 编码检测、虚拟分页、目录提取 | base_renderer, constants |
| `src/renderers/markdown_renderer.py` | Markdown → HTML（mistune GFM + Pygments 代码高亮）、目录提取（标题层级） | base_renderer, constants |
| `src/core/book_manager.py` | 书籍打开、格式识别、元数据提取 | constants, crypto_utils, converter |
| `src/core/progress_store.py` | 阅读进度 JSON 读写（原子写入） | book_manager, path_utils |
| `src/core/annotation_store.py` | 书签/批注 CRUD（原子写入） | book_manager, progress_store |
| `src/core/history_store.py` | 阅读历史管理（最多10条） | path_utils |
| `src/core/search_engine.py` | 全文搜索（PDF: pymupdf / EPUB+TXT: 文本匹配） | book_manager |
| `src/core/converter.py` | MOBI/AZW3 → EPUB 转换编排：优先委托 `mobi_converter`（内嵌 mobi 库），失败/未安装回退 calibre `ebook-convert` | path_utils, mobi_converter |
| `src/core/mobi_converter.py` | 内嵌 `mobi` 库实现：MOBI7 产出 EPUB（media-type 改写为 xhtml+xml）、KF8/AZW3 直接产出自包含 EPUB、Print Replica 产 PDF；DRM 抛 `MobiDrmError`；缓存键 = 文件 SHA-256 前 16 位 | mobi（第三方，GPL-3.0-only） |
| `src/utils/path_utils.py` | 目录路径获取与自动创建 | constants |
| `src/utils/crypto_utils.py` | SHA-256 文件哈希（分块计算） | 无 |
| `src/utils/image_cache.py` | LRU 图片缓存（OrderedDict） | 无 |

### 2.3 关键调用流程（打开书籍）

下图展示从用户打开书籍到首屏渲染完成的完整调用链，覆盖 MOBI/AZW3 转换、四格式分支（PDF/EPUB/TXT/Markdown）、裁边缓存命中/未命中、主题应用与进度恢复。

```mermaid
sequenceDiagram
    participant User
    participant MainWindow
    participant BookManager
    participant Converter
    participant Renderer
    participant CropWorker
    participant ProgressStore
    participant ReaderView
    participant ImageCache

    User->>MainWindow: 点击"打开书籍" / 拖放文件
    MainWindow->>BookManager: open_book(file_path)
    BookManager->>BookManager: identify_format(file_path)
    
    alt 格式为 MOBI/AZW3
        BookManager->>Converter: convert_mobi_to_readable(src_path, file_hash)
        Converter->>Converter: 优先内嵌 mobi 库转换（DRM 则抛 MobiDrmError）
        Converter->>Converter: 失败/未安装则回退 calibre ebook-convert
        Converter-->>BookManager: (path, "epub"|"pdf")
        BookManager->>BookManager: format = "epub" 或 "pdf"
    end
    
    BookManager->>BookManager: compute_file_hash(SHA-256前16位)
    BookManager->>BookManager: extract_metadata()
    BookManager-->>MainWindow: Book 对象
    
    MainWindow->>ProgressStore: load_progress(book_id)
    ProgressStore-->>MainWindow: ReadingProgress (or None)
    
    MainWindow->>MainWindow: 根据 Book.format 创建对应 Renderer
    MainWindow->>Renderer: load()
    
    alt format == "pdf"
        Renderer->>Renderer: _load_crop_cache() 检查JSON缓存
        alt 缓存命中
            Renderer-->>Renderer: 使用缓存裁边数据
            Renderer-->>ReaderView: crop_completed 信号
        else 缓存未命中
            Renderer->>CropWorker: 启动后台裁边线程
            CropWorker->>CropWorker: _compute_page_crop() 逐页计算
            CropWorker-->>Renderer: crop_done(dict)
            Renderer->>Renderer: _save_crop_cache() 原子写入JSON
            Renderer-->>ReaderView: crop_completed 信号
        end
    else format == "epub"
        Renderer->>Renderer: spine顺序提取章节
        Renderer->>Renderer: HTML拼接 + CSS注入
        Renderer->>Renderer: 图片提取 + 路径重写
    else format == "txt"
        Renderer->>Renderer: chardet编码检测 + 回退链
        Renderer->>Renderer: QTextDocument虚拟分页
    end
    
    MainWindow->>ReaderView: display_book(book, renderer)
    MainWindow->>ReaderView: set_theme(current_theme)  主题接线
    
    alt format == "pdf"
        ReaderView->>ReaderView: _on_crop_completed() → _layout_pdf_pages()
        ReaderView->>ReaderView: _apply_graphics_view_theme_background()
        ReaderView->>Renderer: render_page(page, width, dpr)
        Renderer->>ImageCache: get(cache_key)
        alt 缓存命中
            ImageCache-->>Renderer: QPixmap
        else 缓存未命中
            Renderer->>Renderer: _render_single_page() 1.5x超采样
            Renderer->>ImageCache: put(cache_key, pixmap)
            ImageCache-->>Renderer: QPixmap
        end
        Renderer-->>ReaderView: QPixmap
        ReaderView->>ReaderView: 添加到QGraphicsScene + _rebuild_pdf_lines()
        ReaderView->>ReaderView: _update_pdf_line_mask()  底部半行遮罩(跟随主题)
    else format == "epub"/"txt"
        ReaderView->>ReaderView: QTextBrowser.setHtml(full_html)
        ReaderView->>ReaderView: _update_text_line_mask()  文本模式底部遮罩
    end
    
    alt progress 存在
        MainWindow->>ReaderView: jump_to(progress.current_page, progress.scroll_position)
    else 无进度
        MainWindow->>ReaderView: jump_to(0, 0.0)
    end
    
    MainWindow->>ProgressStore: save_progress() 自动保存
    
    Note over ReaderView: 滚动/翻页时
    ReaderView->>ReaderView: PdfScrollProxy.scrollContentsBy()
    ReaderView->>ReaderView: _render_visible_pages() 懒渲染
    ReaderView->>ReaderView: _update_current_page_from_scroll()
    ReaderView->>ReaderView: _update_pdf_line_mask() / _update_text_line_mask()
```

> 主题应用链路（INC-02/INC-12）：`MainWindow._apply_theme(theme)` → `ReaderView.set_theme(theme)` → 同时更新画布背景（`_apply_graphics_view_theme_background`，取 `get_reader_background_color(theme, for_text=False)`）与底部遮罩颜色（`_update_pdf_line_mask` / `_update_text_line_mask`，取 `get_reader_background_color(theme, for_text=True)`）。详见 §5.7。

---

## 3. 数据模型与类图

### 3.1 类图

下图为本项目完整类图，涵盖数据模型、渲染层、UI 层与基础设施类（含近期实现修复后的方法签名）。

```mermaid
classDiagram
    class Book {
        +str book_id
        +str file_path
        +str file_hash
        +str format
        +str title
        +str author
        +int page_count
        +dict metadata
    }

    class ReadingProgress {
        +str book_id
        +int current_page
        +float scroll_position
        +str current_chapter
        +str updated_at
    }

    class Bookmark {
        +str bookmark_id
        +str book_id
        +str name
        +int page
        +float position
        +str created_at
    }

    class Annotation {
        +str annotation_id
        +str book_id
        +str annotation_type
        +int page
        +tuple rect
        +str selected_text
        +str highlight_color
        +str comment
        +str created_at
    }

    class SearchResult {
        +int page
        +float position
        +str context_before
        +str context_after
        +str matched_text
    }

    class TocItem {
        +str title
        +int page
        +int level
        +list children
    }

    class HistoryEntry {
        +str file_path
        +str title
        +str author
        +str format
        +str book_id
        +int last_page
        +str last_opened
    }

    class Constants {
        <<module: constants>>
        +CROP_WHITE_THRESHOLD: int = 240
        +CROP_SAFETY_MARGIN: int = 2
        +CROP_MIN_CONTENT_RATIO: float = 0.01
        +CROP_MIN_CONTENT_PIXELS: int = 8
        +CROP_MODE_PER_PAGE: str = "per_page"
        +CROP_MODE_GLOBAL: str = "global"
        +DEFAULT_CROP_MODE: str = "per_page"
        +SUPERSAMPLE_FACTOR: float = 1.5
        +DEFAULT_SCANNED_PDF_LINE_HEIGHT: int = 28
        +CACHE_MAX_SIZE_MB: int = 100
        +THEMES: list~str~
    }

    class Styles {
        <<module: styles>>
        +get_reader_background_color(theme: str, for_text: bool) QColor
        +get_theme_qss(theme: str) str
    }

    class BaseRenderer {
        <<abstract>>
        +page_rendered: pyqtSignal~int~
        +crop_completed: pyqtSignal
        +load(file_path: str) None*
        +get_page_count() int*
        +render_page(page: int, width: int, dpr: float) QPixmap*
        +get_toc() list~TocItem~*
        +get_page_text(page: int) str*
        +jump_to_position(page: int, position: float) None*
        +close() None*
    }

    class PdfRenderer {
        -fitz.Document _doc
        -dict _crop_data
        -str _crop_mode
        -ImageCache _cache
        -dict _line_tops_cache
        +SUPERSAMPLE_FACTOR: float = 1.5
        +load(file_path: str) None
        +render_page(page: int, width: int, dpr: float) QPixmap
        +set_crop_mode(mode: str) None
        +get_page_line_tops(page: int) list~float~
        +get_page_line_spans(page: int) list~tuple~float,float~~
        +get_crop_rect(page: int) tuple
        +get_toc() list~TocItem~
        +_compute_page_crop(page: int) tuple
        +_compute_global_crop() tuple
        +_render_single_page(page: int, width: int, dpr: float) QPixmap
        +_load_crop_cache() dict
        +_save_crop_cache(data: dict) None
    }

    class CropWorker {
        +crop_progress: pyqtSignal~int,int~
        +crop_done: pyqtSignal~dict~
        -fitz.Document _doc
        -str _crop_mode
        +run() None
    }

    class EpubRenderer {
        -ebooklib.EpubBook _book
        -str _full_html
        -list _chapters
        +load(file_path: str) None
        +get_full_book_html() str
        +get_toc() list~TocItem~
        +_process_chapter_html(html: str) str
        +_build_font_style() str
        +_extract_images() None
    }

    class TxtRenderer {
        -QTextDocument _document
        -str _text
        -int _page_count
        +load(file_path: str) None
        +_read_file(file_path: str) str
        +_rebuild_document() None
        +get_toc() list~TocItem~
    }

    class ImageCache {
        -OrderedDict _cache
        -int _max_size_bytes
        -int _current_size_bytes
        +get(key: str) QPixmap
        +put(key: str, pixmap: QPixmap) None
        +clear() None
        -_estimate_size(pixmap: QPixmap) int
        -_evict() None
    }

    class MainWindow {
        -ReaderView _reader_view
        -NavPanel _nav_panel
        -SearchPanel _search_panel
        -Book _current_book
        -BaseRenderer _current_renderer
        -str _current_theme
        +_load_book(file_path: str) None
        +_save_current_progress() None
        +_on_settings() None
        +_on_zoom_changed() None
        +_apply_theme(theme: str) None
        +_update_status_bar() None
    }

    class ReaderView {
        -QGraphicsView _graphics_view
        -QTextBrowser _text_browser
        -QLabel _text_mask_widget
        -BaseRenderer _renderer
        -PdfScrollProxy _scroll_proxy
        -list _pdf_lines
        +display_book(book: Book, renderer: BaseRenderer) None
        +set_theme(theme: str) None
        +_layout_pdf_pages() None
        +_render_visible_pages() None
        +_update_current_page_from_scroll() None
        +_rebuild_pdf_lines() None
        +_update_pdf_line_mask() None
        +_update_text_line_mask() None
        +_apply_graphics_view_theme_background(theme: str) None
        +_estimate_scanned_pdf_line_height(top: int) int
        +_detect_scanned_line_height(page_idx: int) Optional~int~
        +_snap_scroll_to_line() None
        +set_zoom_mode(mode: str) None
        +apply_settings(settings: dict) None
        +next_page() None
        +prev_page() None
    }

    class PdfScrollProxy {
        -ReaderView _view
        +scrollContentsBy(dx: int, dy: int) None
    }

    class NavPanel {
        +navigate_to: pyqtSignal~int~
        +bookmark_jump: pyqtSignal~int,float~
        -Book _book
        -BaseRenderer _renderer
        +load_book(book: Book, renderer: BaseRenderer) None
        +add_bookmark_at(page: int, position: float) None
    }

    class SearchPanel {
        +result_clicked: pyqtSignal~int,float~
        -SearchWorker _search_worker
        +set_book(book: Book, renderer: BaseRenderer) None
        +focus_search() None
    }

    class SearchWorker {
        +search_completed: pyqtSignal~list~
        -Book _book
        -BaseRenderer _renderer
        -str _keyword
        +run() None
    }

    class AnnotationToolbar {
        +highlight_requested: pyqtSignal~str~
        +underline_requested: pyqtSignal
        +comment_requested: pyqtSignal~str~
        +cancel_requested: pyqtSignal
        +show_at_selection(pos: QPoint) None
    }

    class SettingsDialog {
        -JumpSlider _font_slider
        +get_selected_theme() str
        +get_font_size() int
        +get_font_family() str
        +get_crop_mode() str
    }

    class JumpSlider {
        +mousePressEvent(event) None
        +mouseMoveEvent(event) None
    }

    Book "1" --> "0..1" ReadingProgress : 拥有
    Book "1" --> "*" Bookmark : 拥有
    Book "1" --> "*" Annotation : 拥有
    BaseRenderer <|-- PdfRenderer
    BaseRenderer <|-- EpubRenderer
    BaseRenderer <|-- TxtRenderer
    PdfRenderer --> CropWorker : 启动
    PdfRenderer --> ImageCache : 使用
    MainWindow --> ReaderView : 包含
    MainWindow --> NavPanel : 包含
    MainWindow --> SearchPanel : 包含
    ReaderView --> BaseRenderer : 使用
    ReaderView --> PdfScrollProxy : 使用
    SearchPanel --> SearchWorker : 启动
    SettingsDialog --> JumpSlider : 包含
```

> **说明**：PDF 裁边数据**不**以对象形式进入上述数据模型，而是以独立 JSON 文件持久化（见 §6.5）。`_pdf_lines`（PDF 整行翻页行表）为 `ReaderView` 的运行期内存结构，不持久化。`Constants`/`Styles` 为模块级常量与函数集合（非实例化类），图中以 `<<module>>` 标注。`set_crop_mode` 已不再直接调用 `_layout_pdf_pages()`，统一由 `crop_completed → _on_crop_completed` 触发布局（见 INC-10）。

### 3.2 数据类字段说明

#### Book

| 字段 | 类型 | 说明 |
|------|------|------|
| `book_id` | `str` | SHA-256 文件哈希前 16 位，作为书籍唯一标识 |
| `file_path` | `str` | 文件绝对路径（MOBI/AZW3 转换后为 EPUB 缓存路径） |
| `file_hash` | `str` | SHA-256 文件哈希前 16 位（与 `book_id` 同源，经 `compute_file_hash` 截断） |
| `format` | `str` | 格式标识：`"pdf"` / `"epub"` / `"mobi"` / `"azw3"` / `"txt"` |
| `title` | `str` | 书名（从元数据提取，回退到文件名） |
| `author` | `str` | 作者 |
| `page_count` | `int` | 页数（PDF: 实际页数；EPUB/TXT: 虚拟分页数） |
| `metadata` | `dict` | 格式特定的元数据（subject, creator, publisher 等） |

#### ReadingProgress

| 字段 | 类型 | 说明 |
|------|------|------|
| `book_id` | `str` | 关联书籍 ID |
| `current_page` | `int` | 当前页码（0-indexed） |
| `scroll_position` | `float` | 滚动位置（0.0-1.0，归一化比例） |
| `current_chapter` | `str` | 当前章节名称 |
| `updated_at` | `str` | 最后更新时间（ISO 8601 UTC） |

#### Annotation

| 字段 | 类型 | 说明 |
|------|------|------|
| `annotation_type` | `str` | 类型：`"underline"`（划线）/ `"highlight"`（高亮）；`comment` 为可选附属字段，非独立类型 |
| `rect` | `tuple[float,float,float,float]` | 归一化四元组 `(x0,y0,x1,y1)`，相对裁边内容区 `[0,1]` |
| `highlight_color` | `str` | 高亮/划线颜色键名（`"black"`/`"yellow"`/`"blue"`/`"green"`/`"red"`，见 `HIGHLIGHT_COLORS`） |
| `selected_text` | `str` | 选中的文字内容 |
| `comment` | `str` | 批注文本（可选，所有 `annotation_type` 均可携带） |
| `page` | `int` | 标注所在页（0-indexed） |
| `created_at` | `str` | 创建时间（ISO 8601） |

---

## 4. 渲染引擎设计

### 4.1 渲染器抽象基类

```python
class BaseRenderer(QObject):
    """所有渲染器的抽象基类。"""

    # 信号
    page_rendered = pyqtSignal(int)      # 页面渲染完成
    crop_completed = pyqtSignal()         # 裁边计算完成

    # 抽象方法
    def load(self, file_path: str) -> None: ...
    def get_page_count(self) -> int: ...
    def render_page(self, page: int, width: int, dpr: float = 1.0) -> QPixmap: ...
    def get_toc(self) -> list[TocItem]: ...
    def get_page_text(self, page: int) -> str: ...
    def jump_to_position(self, page: int, position: float) -> None: ...
    def close(self) -> None: ...
```

### 4.2 PDF 渲染管线

PDF 渲染是本项目最复杂的渲染管线，涉及裁边计算、超采样、懒渲染、文字行提取与整行翻页等多个环节。

#### 4.2.1 完整渲染流程

```mermaid
sequenceDiagram
    participant RV as ReaderView
    participant PR as PdfRenderer
    participant CW as CropWorker(QThread)
    participant IC as ImageCache

    Note over RV: 用户打开 PDF 文件
    RV->>PR: load(file_path)
    PR->>PR: fitz.open(file_path)
    PR->>PR: _load_crop_cache() → 检查 JSON 缓存
    alt 缓存命中
        PR-->>PR: 使用缓存裁边数据
    else 缓存未命中
        PR->>CW: 启动 CropWorker
        CW->>CW: _compute_page_crop() 逐页计算
        CW-->>PR: crop_done(crop_data)
        PR->>PR: _save_crop_cache() → 写入 JSON
        PR-->>RV: crop_completed 信号
    end
    RV->>RV: _layout_pdf_pages() 计算布局
    RV->>PR: render_page(page, width, dpr)
    PR->>IC: 检查缓存 key="{page}_{width}_{dpr}_{crop}"
    alt 缓存命中
        IC-->>PR: 返回 QPixmap
    else 缓存未命中
        PR->>PR: _render_single_page()
        Note over PR: physical_width × SUPERSAMPLE_FACTOR(1.5)
        Note over PR: fitz page.get_pixmap(matrix=zoom_matrix)
        Note over PR: QPixmap → scaled(width, height, SmoothTransformation)
        PR->>IC: put(key, pixmap)
        IC-->>PR: 返回 QPixmap
    end
    PR-->>RV: 返回渲染结果
    RV->>RV: 添加到 QGraphicsScene
    Note over RV: 首次布局完成后 _rebuild_pdf_lines() 构建场景坐标行表
    RV->>RV: _update_pdf_line_mask() 初始化底部半行遮罩

    Note over RV,PR: 裁边完成（后台线程）→ 触发重新布局（INC-08 补线）
    PR-->>RV: crop_completed 信号
    RV->>RV: _on_crop_completed() → _layout_pdf_pages()
    RV->>RV: _render_visible_pages() + _rebuild_pdf_lines() + _update_pdf_line_mask()
```

#### 4.2.2 裁边算法详细流程

1. **低分辨率预渲染**：以 72 DPI 渲染页面，得到预览位图
2. **灰度转换**：通过 NumPy 将 RGBA 转换为灰度矩阵
3. **四边扫描（内容密度阈值）**：
   - 非白像素判定：`CROP_WHITE_THRESHOLD=240`（灰度 < 240 视为非白）。
   - 内容判定采用**密度阈值**而非"首个非白像素"：左/右边用列阈值 `min_content_col = max(CROP_MIN_CONTENT_PIXELS=8, int(页高 × CROP_MIN_CONTENT_RATIO=0.01))`；上/下边用行阈值 `min_content_row = max(CROP_MIN_CONTENT_PIXELS=8, int(页宽 × CROP_MIN_CONTENT_RATIO=0.01))`。
   - 上边：从第 0 行开始，`np.count_nonzero(gray[row, :] < 240) >= min_content_row` 才判定该行有内容；
   - 下边：从最后一行向上，同判据；
   - 左边/右边：第 0 列起 / 最后一列起，`np.count_nonzero(gray[:, col] < 240) >= min_content_col`。
   - 设计目的：过滤页缘**孤立灰噪点**（如某页左缘 5px 伪影，非白像素数 < 阈值），避免白边漏裁（详见 §8.1 与 INC-13）。
4. **安全边距**：裁边矩形每边内缩 `CROP_SAFETY_MARGIN`(2) 像素
5. **坐标转换**：将像素坐标转换为 PDF 点坐标（72 DPI 下 1px = 1pt）
6. **全局裁边（全书统一模式）**：取所有页面裁边矩形的**并集（union）/ 最大内容区域**——即各页四边裁边**边距**均取最小值（最保守策略），保证任意页面的内容均不被裁掉。  
   > ⚠️ 术语修正（见 §10.4 INC-09）：旧版本文档误称此处为"交集"。裁边数据以**边距四元组** `(left, top, right, bottom)`（各边需裁掉的像素量）存储，`_compute_global_crop` 对四边边距**均取 min**，等价于内容区域并集，代码行为安全正确。

#### 4.2.3 超采样与下采样

```
逻辑宽度: width (Qt 布局坐标)
物理宽度: width × devicePixelRatio (屏幕物理像素)
渲染宽度: 物理宽度 × SUPERSAMPLE_FACTOR (1.5x 超采样)

渲染步骤:
1. physical_width = width × dpr
2. render_width = physical_width × 1.5
3. fitz 渲染 → Pixmap (render_width 尺寸)
4. QPixmap.scaled(physical_width, physical_height, SmoothTransformation)
5. QPixmap.setDevicePixelRatio(dpr) → 逻辑坐标 = physical / dpr
```

#### 4.2.4 PDF 整行翻页算法

PDF 连续滚动模式下的"整行翻页"由 `ReaderView` 与 `PdfRenderer` 协同完成，目标为：视口仅显示完整文字行、底部未完整显示的半行以遮罩盖住、翻页从被遮行行顶无缝接续（P0-03a、NF-09）。

**A. 行表构建 `_rebuild_pdf_lines()`**

- 遍历 `_page_layouts`，对每页调用 `PdfRenderer.get_page_line_tops(page)` 取得**该页裁边区域（方案 A：与裁边有交集即收录，含被裁半行）**文字行的顶 y（PDF 点单位，升序去重）；
- 将"点单位"按 `scale = render_width / cropped_w` 换算为"逻辑像素"，叠加页面顶部 `layout["y"]`，得到场景坐标行表项 `(top_scene, bottom_scene)`；
- 行底 `bottom_scene` = 下一行顶（末行取页底）；整体按页序、页内行序自然升序；
- 某页无文字行（扫描版）时不产生条目，该页翻页时回退为整屏翻页（见 D、§4.2.5）；
- 行表仅在 `_layout_pdf_pages()` 时全量重建（性能权衡见 TD-08）。

**B. 底部半行遮罩 `_update_pdf_line_mask()`**

- 求当前视口内**最后一条完整可见行**索引 `last_full = _pdf_last_fully_visible_index(top, vp)`；
- 遮罩矩形覆盖场景区间 `[last_full_line_bottom, top + vp)`，即盖住视口底部未完整显示的那半行；
- 以 `QGraphicsRectItem`（`zValue=1000`）绘制，`setBrush` 填充；
- 整行恰好填满视口（`clip_bottom >= view_bottom`）时隐藏遮罩；
- 行表为空（扫描版）时不隐藏，改用估算行高计算遮罩（见 §4.2.5）；
- **遮罩颜色跟随主题**（INC-02 已修复）：笔刷取 `styles.get_reader_background_color(theme, for_text=True)`，由 `ReaderView.set_theme(theme)` 在切换主题/打开书籍时统一刷新；不再硬编码白色。
- **扫描版 PDF 空行分支**（见 §4.2.5）：当 `_pdf_lines` 为空（无可提取文字行）时，遮罩改用估算行高 `DEFAULT_SCANNED_PDF_LINE_HEIGHT=28` 推算底部半行区间，使扫描版 PDF 视口底部同样不出现残缺半行。

**C. 接续点查询**

- `_pdf_first_visible_line_index(top)`：二分查找第一条 `line_top >= 视口顶` 的行索引（翻页前进基准）；
- `_pdf_last_fully_visible_index(top, vp)`：线性扫描最后一条满足 `line_top >= top 且 line_bottom <= top+vp` 的行索引（遮罩与后退基准）。

**D. 前进 / 后退（文字版 PDF）与扫描版回退**（伪代码，详见 §8.4.2）

```
next_page():                       # 前进
  if _pdf_lines:
    last_full = _pdf_last_fully_visible_index(top, vp)
    new_top = _pdf_lines[last_full + 1][0]   # 下一条未完整显示行的行顶
    if new_top <= top:                        # 行比视口高时保前进
        new_top = _pdf_lines[_pdf_first_visible_line_index(top+1)][0]
    vbar.setValue(new_top); _update_pdf_line_mask()
  else:                                 # 扫描版 / 无文字行回退
    vbar.setValue(min(top + vp, maximum))   # 前进一个视口高，钳制到滚动上限

prev_page():                       # 后退
  if _pdf_lines:
    k = _pdf_first_visible_line_index(top)
    n_visible = 视口内完整行数
    j = max(0, k - n_visible)
    vbar.setValue(_pdf_lines[j][0]); _update_pdf_line_mask()
  else:                                 # 扫描版 / 无文字行回退
    vbar.setValue(max(top - vp, 0))         # 后退一个视口高，钳制到滚动下限
```

> 扫描版 PDF 回退策略（见 §4.2.5）：无可提取文字行时，`_pdf_lines` 为空，翻页退化为"按视口高度整屏前进/后退"并钳制到滚动条上下限（`min(top+vp, maximum)` / `max(top-vp, 0)`）；落点再经 `_snap_scanned_top_to_line` 对齐到估算行网格（倒退约 0~1 行，保证**下一页首行完整**，不出现半行首行）；同时底部遮罩改用估算行高（`DEFAULT_SCANNED_PDF_LINE_HEIGHT=28`）推算半行区间，使扫描版仍能遮住底部残缺行。

### 4.2.5（新增）扫描版 PDF 处理

扫描版 PDF 指无可提取文字行（`get_text("dict")` 不产生 `line` 条目）的 PDF，其页面本质为整页图片。对此类 PDF，整行翻页的"行表"机制失效（`_pdf_lines` 为空），需独立处理：

| 环节 | 文字版 PDF | 扫描版 PDF（`_pdf_lines` 为空） |
|------|-----------|--------------------------------|
| 行表 | `_rebuild_pdf_lines` 构建场景坐标行表 | 不产生条目 |
| 翻页前进 | 跳到下一条未完整显示行行顶 | `vbar.setValue(min(top + vp, maximum))` 整屏前进 |
| 翻页后退 | 后退 `n_visible` 行 | `vbar.setValue(max(top - vp, 0))` 整屏后退 |
| 底部遮罩 | 按 `_pdf_lines` 末完整行底计算 | 按 `_estimate_scanned_pdf_line_height()` 估算行高计算 |

**扫描版行高估算 `_estimate_scanned_pdf_line_height(top)`**：无法从文字行取得行高时，优先用**已渲染页面图像反推真实行距**——`_detect_scanned_line_height(page_idx)` 取该页 `QPixmap` 的逐行暗度信号，用**自相关**（`np.correlate(sig, sig, mode="full")`）在搜索区间 `[lo, hi]`（`lo = max(4, int(h*0.004))`，`hi = min(h//2, 200)`，h 为图像行数）内取**首个超过振幅阈值 `0.25·acf[0]` 的局部极大**作为基频（最小周期）行距（对相邻文字带重叠稳健；取"首个"而非全局最大，可避开细黑条/稀疏行的各次谐波幅值相近导致的 2×/3× 误判）；检测到的图像行数再**换算到场景坐标**（`场景行高 = 检测行数 × page_layouts[idx]["height"] / img.height()`，与 `devicePixelRatio` 无关：物理像素下 `img.height()` 含 dpr 倍数，比值自动抵消），仅当检测结果来自**锚定页自身**时按页缓存于 `_scanned_line_h_cache`。反推失败（页面未渲染 / 无明显周期 / 依赖缺失 / 任何异常）时，回退到任意已渲染页的检测结果**仅作本次返回（不写入锚定页缓存，避免混合行高文档被他页污染）**；仍失败再回退经验值 `max(16, min(40, page_h/40))`（旧 `DEFAULT_SCANNED_PDF_LINE_HEIGHT=28` 仅作兜底下限参考）。整个探测包裹 `try/except`，失败绝不中断阅读流程。`close_book` 与重载两处清空缓存（缩放/裁边/resize 均经 `_layout_pdf_pages` 重建布局并清空缓存，故缓存不会出现过期值）。该真实行距同时用于 `_snap_scanned_top_to_line` 与 `_update_pdf_line_mask`，保证翻页首行对齐与底部遮罩使用同一套行距。

**底部遮罩空行分支 `_update_pdf_line_mask()`**：当 `_pdf_lines` 为空时，以 `vp / line_h` 估算视口可容纳行数，遮罩区间为 `[floor(lines) × line_h, top + vp)`，颜色同样跟随主题（`get_reader_background_color(theme, for_text=True)`）。

> 设计权衡：扫描版 PDF 无文字行信息，无法做到真正的"行级对齐"，退化为整屏翻页 + 估算行高遮罩，属固有限制；但通过遮罩仍能避免视口底部出现残缺"半行"视觉。

### 4.2.6 扫描件文字加深（自适应色阶）

**问题**：扫描/复印多次的 PDF 常呈"纸发灰、墨发浅"，渲染成位图后整体对比度不足（实测合成样张 p98−p2 仅约 40，正常文字页 > 220），长时间阅读易疲劳。

**算法**（`src/renderers/pdf_enhance.py`，纯函数 + Qt 色彩表应用）：

1. **逐页统计**：对**最终显示尺寸**的灰度页按 1/16 下采样（`[::4, ::4]`），用 `np.bincount` 求累积分布，取 **2%/98% 分位点** `lo/hi` 与对比度 `hi−lo`。
2. **判定**：`contrast < 24`（空白/纯色/照片）或 `contrast >= 200`（正常文字页）→ 不处理；存在 `_pdf_lines` 的数字化文字页通常直接落入后者。
3. **色阶 LUT**：`lo→0、hi→255` 线性拉伸；与恒等映射按用户强度 `s∈[0,1]` 混合（`lut = (1−s)·i + s·full(i)`），避免一开就过头。
4. **应用**：`QImage.Format_Grayscale8 → Indexed8 + setColorTable → RGB888`，LUT 在 Qt C++ 层生效（2M 像素约 10ms；numpy 三通道 LUT 需 30–90ms，故不采用）。
5. **彩色页保护**：以 0.18x 极小预览图（约 1ms）计算平均色度，`> 26` 判为彩色页（封面/图表/彩色扫描）→ 走原 RGB 路径，避免灰度化失真。**对比度判定不做在预览图上**：低分辨率会把黑字插值成灰（实测黑字页 p0.5≈143），不可靠，故放在全分辨率渲染后。

**渲染路径**（`PdfRenderer._render_single_page`）：强度 > 0 且非彩色页 → 直接以 `colorspace=fitz.csGRAY` 渲染（比 RGB 快约 60%）→ 1.5x 超采样下采样 → 统计并应用 LUT。缓存键追加 `:e{strength}`，切档时 `_cache.clear()` 并重渲可见页（不触发重布局）。

**性能**：1200px 物理宽、1.5x 超采样下，完整链路约 75ms/页（基线 42ms，附加 +33ms/页）；页面位图入 `ImageCache` 后零成本，仅新进视口的页付费。

**UI**：设置对话框「扫描件文字加深（PDF）」滑块 0–100%（0=关闭，默认关闭），跨书保持；`ReaderView.set_pdf_enhance_strength()` 即时重渲。

**测试**：`tests/test_pdf_enhance.py` 18 项——LUT 端点/中点/强度混合、跳过正常页与空白页、彩色页判定、Qt 像素落点、合成褪色 PDF 端到端对比度提升、输出尺寸不变、缓存键随强度变化、强度夹紧与清缓存。


### 4.3 EPUB 渲染管线

#### 4.3.1 全书连续阅读策略

EPUB 渲染的核心策略是 **全书 HTML 拼接 + 单次加载**，而非按章节分页加载：

1. **spine 顺序遍历**：按 OPF spine 的顺序遍历所有 ITEM_DOCUMENT 条目
2. **章节内容提取**：提取每个章节的 `<body>` 内容，跳过纯 SVG 章节
3. **HTML 拼接**：所有章节 body 内容用 `<hr>` 分隔符连接
4. **字体 CSS 注入**：在 `</head>` 前注入一段 CSS，使用 `!important` 覆盖 EPUB 自带样式
5. **图片路径重写**：提取 EPUB 内嵌图片到临时目录，将相对路径替换为 `file:///` 绝对路径。资源管线健壮性约束（46e2e4c 修复）：① 临时目录**按书哈希隔离**（`userdata/tmp/{sha256前缀}/`），加载时清空，杜绝跨书串图；② 相对路径**以文档自身 href 为基准**逐级解析（字符串整体拍平/replace 的旧实现遇嵌套路径全部失败）；③ 扫描 manifest 的**全部 `image/*` 条目**（含 `EpubCover` 封面类型，不限于 `ITEM_IMAGE` 枚举），避免封面/坐标图丢失；④ 展开自闭合 `<head/>` 后注入 `img{max-width:100%}` 等约束样式，防止大图按固有尺寸溢出视口；⑤ 资源缺失/解析异常不再静默吞掉，缺失图显示占位并记日志
6. **单次加载**：拼接后的完整 HTML 通过 `QTextBrowser.setHtml()` 一次性加载

#### 4.3.2 字体 CSS 注入

```css
body, p, div, span, li, td, th, blockquote, pre, h1, h2, h3, h4 {
    font-family: "{用户选择的字体}" !important;
    font-size: {用户选择的字号}pt !important;
    line-height: 1.8 !important;
}
```

### 4.4 TXT 渲染管线

1. **编码检测**：`chardet.detect()` 获取置信度最高的编码
2. **多编码回退链**：`utf-8` → `gbk` → `gb2312` → `gb18030` → `big5` → `latin-1`
3. **QTextDocument 构建**：创建 QTextDocument，设置字体和页面大小
4. **段落转换**：文本按行分割，每段转换为 HTML `<p>` 标签
5. **虚拟分页**：根据 QTextDocument 的页面尺寸计算总页数
6. **目录提取**：使用正则匹配章节标题模式（第X章/Chapter X/卷/篇/节/部）

### 4.5 Markdown 渲染管线（v1.7 新增，commit 433706b）

Markdown（.md）复用 EPUB/TXT 的**文本模式**管线（QTextBrowser 连续滚动 + 整行翻页 + 标注/搜索/主题/字体全部继承），自身只负责 Markdown → HTML 转换：

1. **解析**：mistune 3.x 全局实例，启用 **GFM 插件**（表格、任务列表、删除线、URL 自动链接）。
2. **代码高亮**：自定义 `_MarkdownHtmlRenderer` 拦截 `block_code`，用 **Pygments 行内高亮**（`HtmlFormatter(nowrap=True)`，样式类 `codehilite`）——QTextBrowser 不执行 JS，故**不用 highlight.js**；未知语言回退 `mistune.escape` 纯转义 `<pre><code>`。
3. **全文渲染路径**：MarkdownRenderer ∈ `FULL_HTML_RENDERERS`，与 EPUB 完全同路径——`get_full_book_html()` 产出完整 HTML 文档（含 `<head>` 样式注入）+ `setHtml` 一次性加载，全书连续滚动。
4. **目录提取**：`get_toc()` 按 ATX 标题（`#`~`######`）层级生成 `TocItem` 列表。
5. **渲染器判定常量**（433706b 重构，~20 处散落 isinstance 收敛）：
   - `TEXT_MODE_RENDERERS = (EpubRenderer, TxtRenderer, MarkdownRenderer)`——凡与"文本模式"语义一致的判定一律用此元组；
   - `FULL_HTML_RENDERERS = (EpubRenderer, MarkdownRenderer)`——全文一次性渲染集合（TXT 走虚拟分页/逐段 HTML，不在此列）。
6. **测试**：`tests/test_markdown_renderer.py`（14 项）覆盖标题/列表/表格/代码高亮/未知语言回退/目录提取；EPUB/TXT 回归（`test_page_turn_consistency.py` 文本模式簇）不受影响。

---

## 5. UI 架构

### 5.1 窗口层次结构

```
QMainWindow (MainWindow)
├── QToolBar (顶部工具栏)
│   ├── QPushButton "打开"
│   ├── QToolButton "最近" + QMenu
│   ├── QToolButton "导航" (checkable)
│   ├── QToolButton "搜索" (checkable)
│   ├── QAction "标注模式" (checkable)
│   ├── QAction "标注列表" (checkable)
│   ├── QComboBox (缩放模式选择)
│   ├── QLineEdit (缩放百分比编辑)
│   ├── QPushButton "-" / "+" (缩放步进)
│   ├── QPushButton "设置"
│   └── QToolButton "⋯" (溢出菜单，收纳过窄时放不下的项)
│
├── QWidget (中央阅读区 = ReaderView)
│   ├── QGraphicsView + QGraphicsScene (PDF 模式：含页分隔线 + 底部半行遮罩)
│   └── QTextBrowser (EPUB/TXT 模式)
│
├── QDockWidget "导航" (NavPanel, 左侧可浮动)
│   └── QTabWidget
│       ├── QTreeWidget "目录"
│       └── QWidget "书签"
│
├── QDockWidget "搜索" (SearchPanel, 右侧可浮动)
├── QStatusBar (底部状态栏)
└── AnnotationToolbar (浮动 QFrame, Popup 模式)
```

### 5.2 信号/槽连接图

```mermaid
graph TD
    subgraph "MainWindow 信号连接"
        MW_LOAD["_load_book()"] --> RV_DISPLAY["ReaderView.display_book()"]
        MW_LOAD --> NP_LOAD["NavPanel.load_book()"]
        MW_LOAD --> SP_SET["SearchPanel.set_book()"]
        MW_LOAD --> PS_RESTORE["ProgressStore.load_progress()"]
        MW_LOAD --> HS_ADD["HistoryStore.add_to_history()"]
        MW_SAVE["_save_current_progress()"] --> PS_SAVE["ProgressStore.save_progress()"]
        MW_SETTINGS["_on_settings()"] --> RV_APPLY["ReaderView.apply_settings()"]
        MW_ZOOM["_on_zoom_changed()"] --> RV_ZOOM["ReaderView.set_zoom_mode()"]
    end

    subgraph "ReaderView 信号连接"
        RV_CROP["crop_completed → _on_crop_completed()"] --> RV_LAYOUT["_layout_pdf_pages()"]
        RV_SCROLL["PdfScrollProxy.scrollContentsBy()"] --> RV_RENDER["_render_visible_pages()"]
        RV_SCROLL --> RV_MASK["_update_pdf_line_mask()"]
        RV_SCROLL --> RV_TRACK["_update_current_page_from_scroll()"]
        RV_PAGE["_update_current_page()"] --> MW_STATUS["MainWindow._update_status_bar()"]
    end

    subgraph "NavPanel 信号连接"
        NP_NAV["navigate_to(int)"] --> MW_JUMP["MainWindow._jump_to_page()"]
        NP_BM["bookmark_jump(int,float)"] --> MW_JUMP2["MainWindow._jump_to_position()"]
    end

    subgraph "SearchPanel 信号连接"
        SP_RESULT["result_clicked(int,float)"] --> MW_JUMP3["MainWindow._jump_to_position()"]
    end

    subgraph "AnnotationToolbar 信号连接"
        AT_HL["highlight_requested(str)"] --> RV_ANN["ReaderView._apply_highlight()"]
        AT_UL["underline_requested()"] --> RV_ANN2["ReaderView._apply_underline()"]
        AT_CM["comment_requested(str)"] --> RV_ANN3["ReaderView._apply_comment()"]
    end
```

### 5.3 ReaderView 双模式机制

| 模式 | 适用格式 | 容器 | 滚动方式 | 选择支持 | 整行翻页 |
|------|---------|------|---------|---------|---------|
| **PDF 模式** | PDF | QGraphicsView + QGraphicsScene | QGraphicsView 垂直滚动 | 不可选择文字 | 行级翻页（行表 + 底部遮罩） |
| **文本模式** | EPUB, TXT | QTextBrowser | QTextBrowser 内置滚动 | 可选择文字 → 弹出批注工具条 | 步长滚动 + 顶部行对齐 + 底部半行遮罩（`_text_mask_widget`，INC-11 已修复） |

切换逻辑：
```python
def display_book(self, book: Book, renderer: BaseRenderer):
    if book.format == "pdf":
        self._graphics_view.show()
        self._text_browser.hide()
        self._setup_pdf_mode(renderer)
    else:
        self._graphics_view.hide()
        self._text_browser.show()
        self._setup_text_mode(renderer)
```

### 5.4 四种缩放模式

| 模式 | 常量 | 计算逻辑 |
|------|------|---------|
| 适合页面 | `ZOOM_FIT_PAGE` | `width = viewport_width / dpr; height = viewport_height / dpr`，取宽高比约束中较小的缩放因子 |
| 适合宽度 | `ZOOM_FIT_WIDTH` | `width = viewport_width / dpr`，按原始宽高比计算 height |
| 适合内容 | `ZOOM_FIT_CONTENT` | 使用裁边后的内容区域宽度：`width = viewport_width / dpr`，但以 `crop_rect.width()` 为基准计算缩放 |
| 自定义 | `ZOOM_CUSTOM` | `width = original_width × custom_scale` |

### 5.5 JumpSlider 自定义控件

```python
class JumpSlider(QSlider):
    """点击即跳滑块：重写 mousePressEvent 和 mouseMoveEvent。"""

    def mousePressEvent(self, event):
        ratio = event.position().x() / self.width()
        value = int(self.minimum() + ratio * (self.maximum() - self.minimum()))
        self.setValue(value)

    def mouseMoveEvent(self, event):
        # 拖动时实时跟随鼠标位置，逻辑同上
        ...
```

### 5.6 导航键统一路由

为避免 QTextBrowser/QGraphicsView 原生消费 `Space`/`PageDown`/`PageUp`/`↑`/`↓` 导致翻页路径不一致，`ReaderView` 通过事件过滤器（`eventFilter` + `NAV_KEYS`）在更底层拦截这些键，强制统一路由到 `handle_key_navigation(key)`，从而保证 PDF 与 EPUB/TXT 两种模式下的整行翻页行为一致（含行对齐 / 遮罩更新）。

### 5.7 主题应用与背景跟随（INC-02 / INC-12）

主题（`light` / `dark` / `sepia`）切换时，阅读区的背景需在"画布"与"文本区"两侧保持一致，且底部半行遮罩颜色须与所在区域背景同色，否则会出现刺眼的色条。当前实现通过统一入口 `MainWindow._apply_theme(theme)` → `ReaderView.set_theme(theme)` 完成全链路刷新：

```mermaid
sequenceDiagram
    participant MW as MainWindow
    participant RV as ReaderView
    participant ST as styles
    participant GV as QGraphicsView(画布)
    participant TB as QTextBrowser(文本区)
    participant Mask as 底部遮罩

    MW->>RV: set_theme(theme)
    RV->>ST: get_reader_background_color(theme, for_text=False)
    ST-->>RV: 画布背景色
    RV->>GV: _apply_graphics_view_theme_background(theme)
    Note over GV: 画布(QGraphicsView)背景跟随主题<br/>(INC-12)
    RV->>ST: get_reader_background_color(theme, for_text=True)
    ST-->>RV: 文本区/遮罩背景色
    RV->>TB: setStyleSheet(文本区背景)
    RV->>Mask: _update_pdf_line_mask() / _update_text_line_mask()
    Note over Mask: 遮罩笔刷取文本区背景色<br/>不再硬编码白色(INC-02)
```

**关键点**：
- `styles.get_reader_background_color(theme, for_text)` 区分两类背景：`for_text=False` 用于画布（QGraphicsView，承载 PDF 位图）；`for_text=True` 用于文本区（QTextBrowser）与所有底部遮罩（PDF 遮罩 / 文本遮罩 / 扫描版遮罩）。
- `_apply_graphics_view_theme_background(theme)`（INC-12）专门负责画布背景跟随主题，避免 PDF 模式下画布与文本区主题脱节。
- 主题切换、打开书籍、`apply_settings` 均会触发 `set_theme`，确保遮罩颜色始终与当前主题一致。

---

## 6. 存储方案

### 6.1 存储架构

```
userdata/
├── books/
│   ├── a1b2c3d4e5f6g7h8.json    # 单本书的进度/书签/批注数据
│   └── ...
├── cache/
│   ├── pdf/
│   │   └── a1b2c3d4e5f6g7h8_crop.json  # PDF 裁边缓存（独立落点，不经 progress_store）
│   └── {name}_converted.epub    # MOBI/AZW3 转换缓存
└── history.json                 # 阅读历史
```

> ⚠️ **落点修正（见 §10.4 INC-03）**：旧版本文档在单书 JSON 中保留了 `crop_cache` 字段，但实际裁边缓存**已由 `PdfRenderer` 单独落盘**到 `userdata/cache/pdf/{hash}_crop.json`，不经 `ProgressStore`。v1.1 起单书 JSON **不再包含** `crop_cache`（见 §6.2）。

### 6.2 单书数据文件结构

每本书的进度/书签/批注数据存储在 `userdata/books/{book_id}.json` 中：

```json
{
  "book": {
    "title": "...",
    "author": "...",
    "format": "pdf",
    "page_count": 200
  },
  "progress": {
    "current_page": 42,
    "scroll_position": 0.35,
    "current_chapter": "Chapter 3",
    "updated_at": "2026-07-29T10:30:00+00:00"
  },
  "bookmarks": [
    {
      "bookmark_id": "uuid-v4",
      "name": "重要公式",
      "page": 42,
      "position": 0.5,
      "created_at": "2026-07-29T08:00:00+00:00"
    }
  ],
  "annotations": [
    {
      "annotation_id": "uuid-v4",
      "annotation_type": "highlight",
      "page": 15,
      "rect": [0.12, 0.20, 0.88, 0.25],
      "selected_text": "关键段落...",
      "highlight_color": "yellow",
      "comment": "",
      "created_at": "2026-07-29T09:15:00+00:00"
    }
  ]
}
```

> 注：`crop_cache` 字段已从本结构移除（见 §10.4 INC-03）。PDF 裁边数据独立存储于 `userdata/cache/pdf/{file_hash}_crop.json`（见 §6.5）。

### 6.3 原子写入机制

所有 JSON 写入操作采用 **临时文件 + rename** 模式，确保数据完整性：

```python
def _write_book_data(book_id: str, data: dict) -> None:
    fd, tmp_path = tempfile.mkstemp(dir=dir_path, suffix=".tmp", prefix="omni_")
    with open(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    Path(tmp_path).replace(file_path)  # 原子 rename
```

**保证**：即使写入过程中断电/崩溃，原文件仍然完整，不会出现半写状态。

### 6.4 图片缓存机制

`ImageCache` 使用 `OrderedDict` 实现 LRU 淘汰策略：

| 参数 | 值 | 说明 |
|------|------|------|
| 最大容量 | 100 MB | `CACHE_MAX_SIZE_MB = 100` |
| 大小估算 | `width × height × 4 bytes` | RGBA 4 字节/像素 |
| 缓存键 | `"{file_path}:{page}:{width}:{dpr}:{crop}"` | 含页面、尺寸、DPR、裁边信息 |
| 淘汰策略 | LRU（最近最少使用） | `OrderedDict.move_to_end()` + `popitem(last=False)` |

### 6.5 PDF 裁边缓存（独立落点）

- **存储路径**：`userdata/cache/pdf/{file_hash}_crop.json`
- **缓存键**：文件完整 SHA-256 哈希（`crypto_utils.compute_file_hash`）
- **落盘/读取**：由 `PdfRenderer._load_crop_cache()` / `_save_crop_cache()` 直接读写，**不经过 `ProgressStore`**
- **JSON 结构**：

```json
{
  "global_crop": [left, top, right, bottom],
  "per_page_crop": {
    "0": [left, top, right, bottom],
    "1": [left, top, right, bottom]
  }
}
```

> 其中每个四元组为**裁边边距**（PDF 点单位，72 DPI）：`left/top/right/bottom` 分别表示从页面左/上/右/下边裁掉的像素量（见 §4.2.2 步骤 6、§8.1）。`global_crop` 为全书统一模式下的并集裁边边距，`per_page_crop` 为逐页独立模式的逐页边距。
- **命中条件**：同一文件（哈希相同）再次打开时跳过 `CropWorker` 计算（`_start_crop_worker` 检测到 `_per_page_crop` 已非空即跳过）。
- **切换裁边模式**：`set_crop_mode` 清空渲染与行顶缓存并发出 `crop_completed` 信号；**布局由 `crop_completed → _on_crop_completed` 单一路径触发**，`set_crop_mode` 不再直接调用 `_layout_pdf_pages()`（INC-10 已修复，避免双重 O(N) 布局，见 §10.4 INC-10）。

### 6.6 便携路径降级策略

```
优先级1: {AppDir}/userdata/
    ↓ 写入测试失败
优先级2: %LOCALAPPDATA%/OmniReader Lite/userdata/
    ↓ 环境变量不存在或写入失败
优先级3: {HOME}/.omni_reader/userdata/
    ↓ 写入失败
优先级4: %TEMP%/OmniReader Lite/userdata/
```

**实现**：`_compute_userdata_dir()` 依次尝试创建目录并写入测试文件，首个成功的路径作为 USERDATA_DIR。

---

## 7. 打包与部署（交叉引用）

打包配置（PyInstaller `build.spec`、PyQt6 `collect_all`、隐式导入清单、排除模块、产物验证清单）、便携路径降级策略与运行环境属**部署与运行环境**范畴，统一收录于 [./ARCHITECTURE.md](./ARCHITECTURE.md) 的"部署与运行环境"章节，此处不再重复，以保持单一来源。

> 与渲染/算法相关的打包技术要点：① PDF 渲染依赖 `pymupdf(fitz)`，须作为隐式导入收集；② 裁边依赖 `numpy`；③ EPUB 依赖 `ebooklib`/`lxml`/`bs4`；④ TXT 依赖 `chardet`。详见 ARCHITECTURE 依赖清单。

---

## 8. 关键算法详解

### 8.1 PDF 裁边算法（含行提取边界与并集术语）

```
输入: PDF 页面 (fitz.Page)
参数: CROP_WHITE_THRESHOLD=240, CROP_SAFETY_MARGIN=2,
      CROP_MIN_CONTENT_RATIO=0.01, CROP_MIN_CONTENT_PIXELS=8

步骤:
1. 低分辨率渲染: page.get_pixmap(dpi=72) → Pixmap
2. 转 NumPy 灰度矩阵:
   img = np.frombuffer(pixmap.samples, dtype=np.uint8)
   img = img.reshape(height, width, n_channels)
   gray = 0.299*R + 0.587*G + 0.114*B          # RGB → 灰度

3. 内容密度阈值（过滤孤立噪点）:
   min_content_row = max(CROP_MIN_CONTENT_PIXELS, int(width  * CROP_MIN_CONTENT_RATIO))  # 上/下边
   min_content_col = max(CROP_MIN_CONTENT_PIXELS, int(height * CROP_MIN_CONTENT_RATIO))  # 左/右边

   # 上边
   for row in range(height):
       if np.count_nonzero(gray[row, :] < threshold) >= min_content_row: break
   top = max(row - CROP_SAFETY_MARGIN, 0)

   # 下边
   for row in range(height-1, -1, -1):
       if np.count_nonzero(gray[row, :] < threshold) >= min_content_row: break
   bottom = min(row + 1 + CROP_SAFETY_MARGIN, height)

   # 左边 / 右边：对称逻辑（以 min_content_col 为判据），得 left / right 边距

4. 像素坐标 → PDF 点坐标 (72 DPI: 1px = 1pt)，四者均为"边距"
5. 返回边距四元组 (left, top, right, bottom)
```

**全局裁边（全书统一模式）——并集 / 最大内容区域**：

```python
# 所有页面裁边边距均取 min ⇒ 内容区域并集（最保守）
min_left   = min(crop[0] for crop in per_page_crops.values())
min_top    = min(crop[1] for crop in per_page_crops.values())
min_right  = min(crop[2] for crop in per_page_crops.values())
min_bottom = min(crop[3] for crop in per_page_crops.values())
global_crop = [min_left, min_top, min_right, min_bottom]
```

> ⚠️ **术语修正（INC-09）**：旧版本文档称其为"交集（`min left, min top, max right, max bottom`）"。实际上裁边数据以**边距四元组**存储，对四边边距**均取 min** 即得到内容区域并集（最大内容区域），保证任意页内容都不被裁掉。代码注释（`pdf_renderer.py:91`、`pdf_renderer.py:180-183`）已正确写为"并集"，行为安全正确，仅文档术语错标。

**`get_crop_rect(page)` 逐页/全局语义（per_page 模式，v1.7 更正）**：逐页模式**直接返回该页自己的裁边结果 `tuple(per)`，不再参考全局裁边**。历史实现曾返回 `crop = [max(per[i], glob[i]) for i in range(4)]`（全局下界兜底"安全网"），但实测该兜底有害：`glob` 是全书最保守并集（各页 min），只要存在个别无白边页（封面/跨页图）就会把 `glob` 拉到 0，进而把其他页本可裁掉的白边一并抹掉，导致扫描书大量残留白边——逐页模式的目的就是每页独立裁干净，故兜底已在 **87c726e 移除**（v1.3 时期"no-op 安全网"的诚实标注随之失效）。现仅保留防御性兼容：页 key 缺缓存按 `[0,0,0,0]` 兜底、缓存 JSON 字段缺失/不足 4 元素先补齐再取，避免 IndexError。全局模式仍按 §8.1 全书并集取值。

**文字行提取边界（方案 A 放宽，见 §8.7 与 INC-06）**：PDF 整行翻页所用的文字行**收录与裁边区域有交集的行**——行 `bbox` 满足 `y0 < crop_bottom 且 y1 > crop_top` 即被收集（含顶部/底部被裁切的半行）；完全在裁边外的行（`y1 <= crop_top` 或 `y0 >= crop_bottom`，如页眉/页脚/水印）仍排除，避免翻页接续点错乱。放宽后 `rel_top` 可能为负、`rel_bottom` 可能超出裁边高，但底部半行遮罩按视口相对可见性判定完整行，不影响 8c820a9 半行修复。

### 8.2 超采样渲染算法

```
输入: page=0, width=800, dpr=1.5

步骤:
1. physical_width = width × dpr = 1200 px
2. render_width = physical_width × SUPERSAMPLE_FACTOR = 1800 px
3. zoom_matrix = fitz.Matrix(render_width / clip_rect.width)
4. raw_pixmap = page.get_pixmap(matrix=zoom_matrix, clip=裁边区)  # 1800px 宽
5. qt_pixmap = QPixmap.fromImage(QImage(raw_pixmap))
6. final_pixmap = qt_pixmap.scaled(physical_width, physical_height, SmoothTransformation)
7. final_pixmap.setDevicePixelRatio(dpr)  # 逻辑宽度 = 1200/1.5 = 800
8. 返回 final_pixmap
```

**设计原理**：1.5x 超采样后 SmoothTransformation 下采样，等效于 2×2 超级采样抗锯齿，消除文字边缘锯齿，在高 DPI 下输出更清晰。

### 8.3 懒渲染 + 视口缓冲

```
输入: viewport_rect, buffer_zone = CACHE_PRELOAD_PAGES 页

步骤:
1. 计算当前视口在 scene 坐标中的矩形
2. 扩展视口矩形上下各 buffer_height（基于视口高度的缓冲）
3. 遍历所有页面:
   if page_rect.intersects(expanded_viewport):
       if not cached:
           renderer.render_page(page, width, dpr)  # 按需渲染
4. 滚动时 PdfScrollProxy 触发:
   scrollContentsBy() → _render_visible_pages() + _update_current_page() + _update_pdf_line_mask()
```

**性能保证**：200+ 页 PDF 只渲染可见区域 ± 缓冲区，避免全量渲染卡顿。

### 8.4 整行翻页与行对齐（防半行）【重写】

本节覆盖两种模式的"整行翻页"逻辑。设计目标一致：视口内不出现残缺半行、翻页无重叠、不丢内容（NF-09）。

#### 8.4.1 EPUB / TXT 文本模式

以"整行"为单位连续滚动翻页（P0-05、PRD §5.8.2）。v1.6 起，←/→ 整页翻动由「整屏滚动 + snap 倒退」改为**精确前进**（与文字版 PDF 同一套思路），消除用户实测的"倒退一行"重叠加；Space/PageDown/PageUp 仍沿用整行步长 + snap 对齐。

**A. ←/→ 整页翻动（`_text_page_nav` → `_scroll_text_by_viewport`，精确前进，v1.6 新增）**

```
输入: 当前滚动位置 v、视口高度 vp
前进: target = _text_precise_forward_top(v, vp)
      = 第一条未完整显示的真实视觉行的行顶（被切断行成为新屏首行）
后退: target = _text_precise_backward_top(v, vp)
      = 上退"当前视口完整可见行数"后的行顶（到文首落 0）
vbar.setValue(target)        # 仅一次，不冲过头再倒退 → 与上一屏零重叠
_update_text_line_mask()     # 更新底部半行遮罩
```

视觉行表 `_text_visual_lines()` 基于 `QTextDocument` 只读布局查询（**绝不调用 `cursorForPosition()`**——后者在滚动回调 `valueChanged` 中触发 Qt 重入会直接令进程崩溃），带缓存（文档 revision + 文本宽度变化自动重建）。取不到真实行信息时回退到旧的「整屏滚动 + snap 对齐」路径，保证不劣化。

**B. Space/PageDown/PageUp 整行步长翻页（既有）**

```
1. line_h = _text_line_height()                 # 实测视觉行像素高
2. lines_per_page = max(1, floor(vp_h / line_h)) # 视口内可完整显示的行数
3. step = lines_per_page × line_h               # 翻页步长（整数行高）
4. if 前进: vbar.setValue(vbar.value() + step)
   elif 后退: vbar.setValue(vbar.value() - step)
5. _snap_scroll_to_line()                       # 顶部对齐到视觉行行顶
```

`_snap_scroll_to_line()` 关键约束：**仅向上（向文档起始方向）对齐**到当前视口顶所在视觉行的行顶，**绝不向下推**——因此不会产生"上一页末行残留到下一页"的重叠：

```
_snap_scroll_to_line():
  block = 视口顶(0,0)处光标所在文本块
  line_top = block 顶部 + 光标所在视觉行 y
  if line_top < vbar.value():
      vbar.setValue(int(line_top))   # 仅当视口顶落在行中间时才上移
```

> **底部半行遮罩（INC-11 已修复，v1.6 精度增强 INC-19）**：文本模式由 `_update_text_line_mask()` 在翻页/滚动/主题切换时定位视口底部未完整显示的半行区间并填充与文本区背景同色（`get_reader_background_color(theme, for_text=True)`）。v1.6 起，底部半行高度由旧的 `(v+vp) % line_h` 均匀行高取模改为按**真实视觉行**计算（`_text_bottom_partial`，遍历真实视觉行表取视口底所在行底与视口底之差）——遇标题/图片等行高不均时不再产生 10px 级偏差（INC-19）。由此文本模式与 PDF 模式对底部半行的处理一致：视口只显示完整行，残缺半行被遮住。

#### 8.4.2 PDF 连续模式（行级翻页）

基于场景坐标行表 `_pdf_lines`（见 §4.2.4、§8.7），伪代码：

```
# 前进（Space / PageDown / ↓）
next_page():
  if _current_page_has_text_lines(top):            # 文字版 PDF（按当前可见页判定）
    last_full = _pdf_last_fully_visible_index(top, vp)
    new_top = _pdf_lines[last_full + 1][0]         # 下一条未完整显示行的行顶
    if new_top <= top:                             # 行比视口高时保证前进
        k = _pdf_first_visible_line_index(top + 1)
        new_top = _pdf_lines[k][0]
    vbar.setValue(int(new_top))
    _update_pdf_line_mask()                        # 更新底部半行遮罩
  else:                                            # 扫描版 / 纯图片 PDF 回退
    new_top = min(top + vp, maximum)               # 整屏前进，钳制到滚动上限
    snapped = _snap_scanned_top_to_line(new_top)   # 按当前页顶对齐估算行网格
    if snapped > top:
        new_top = snapped                          # 倒退约 0~1 行，保证下一页首行完整
    vbar.setValue(int(new_top))

# 后退（PageUp / ↑）
prev_page():
  if _current_page_has_text_lines(top):            # 文字版 PDF（按当前可见页判定）
    k = _pdf_first_visible_line_index(top)         # 视口顶所在行
    n_visible = 视口内完整行数
    j = max(0, k - n_visible)
    vbar.setValue(int(_pdf_lines[j][0]))
    _update_pdf_line_mask()
  else:                                            # 扫描版 / 纯图片 PDF 回退
    new_top = max(top - vp, 0)                     # 整屏后退，钳制到滚动下限
    new_top = _snap_scanned_top_to_line(new_top)   # 对齐估算行网格，首行完整
    vbar.setValue(int(new_top))
```

`_snap_scanned_top_to_line(top) = page_top + (offset - offset % line_h)`，其中 `page_top = _page_layouts[_pdf_anchor_page_index(top)]["y"]`（`top` 所在页的场景起点）、`offset = top - page_top`、`line_h = _estimate_scanned_pdf_line_height(top)`（**优先用已渲染图像自相关反推真实行距**：取 `[lo,hi]` 内首个超阈局部极大=基频，仅锚定页自身检测写入 `_scanned_line_h_cache`，借用他页仅作本次返回不污染缓存；失败回退 `page_h/40` 经验值，夹在 [16,40]）。该对齐**按当前页顶锚定**行网格（非场景原点），且因 `line_h` 现为真实行距，snap 后视口顶即落在**真实文字行的行顶**上，确保翻页后**下一页首行完整**（不出现半行首行）——即使底部仍可能残留半行，也不让下一页首行仍是半行（用户明确约束，见 PRD P0-03a / NF-09）。

**自由滚动 settle-snap（`1aa4bf5` 新增）**：上述 `next_page`/`prev_page` 仅在**翻页键**触发时对齐。真实使用中滚轮/拖滚动条是**连续滚动**，此前从不 snap → 顶部半行、下一屏首行仍半行。现于 `PdfScrollProxy`（PDF）与 `_on_text_scroll_changed`（EPUB/TXT）的滚动回调中挂接 `_schedule_settle_snap()`：`QTimer.singleShot(SETTLE_SNAP_DELAY_MS=200)` 做 debounce，连续滚动停止 200ms 后才由 `_apply_settle_snap()` 一次性对齐视口顶到行网格（仅向上、不向下推，`_settling_snap` 标志防递归与抖动）；滚动进行中仍实时更新遮罩。文字 PDF 走 `_nearest_pdf_line_top_up`（向上对齐最近文字行顶，回退多显示半行），扫描版走 `_snap_scanned_top_to_line`，EPUB/TXT 走既有 `_snap_scroll_to_line`。

**效果**：相邻两次翻页无内容重叠、无内容丢失，逐行推进；扫描版回退为整屏翻页（按视口高度前进/后退并钳制到滚动条上下限）+ **按当前页顶**的行网格 snap 对齐，配合估算行高遮罩仍可遮住底部残缺半行，且下一页首行完整。因 `_estimate_scanned_pdf_line_height` 现已能**从已渲染图像反推真实行距**（自相关检测、场景坐标换算、与 dpr 无关），snap 与遮罩对齐的是真实文字行而非猜测网格——固有限制下的最优体验已显著改善（仅当页面未渲染/无明显周期时回退页高/40 经验值，见下"已知限制"）。

### 8.5 TXT 编码检测与回退

```
输入: file_path

步骤:
1. with open(file_path, "rb") as f: raw = f.read()
2. detected = chardet.detect(raw)
3. encoding = detected.get("encoding", "utf-8")

4. 尝试用检测到的编码解码:
   try: text = raw.decode(encoding)
   except UnicodeDecodeError:
       for fallback in ["utf-8", "gbk", "gb2312", "gb18030", "big5", "latin-1"]:
           try: text = raw.decode(fallback); break
           except UnicodeDecodeError: continue
       else: text = raw.decode("latin-1")

5. 返回解码后的文本
```

### 8.6 EPUB 全书 HTML 拼接

```
输入: epub 文件路径

步骤:
1. book = epub.read_epub(path)
2. spine_items = [item for item in book.spine]  # 按 spine 顺序
3. chapters = []
4. for item in spine_items:
       html_content = item.get_content().decode("utf-8")
       if _is_svg_only_content(html_content): continue
       processed = _process_chapter_html(html_content)  # 移除 script/DOCTYP，重写图片路径
       body_content = 提取 <body> 内部内容
       chapters.append(body_content)

5. full_html = "<hr>".join(chapters)
6. 在 </head> 前注入字体 CSS（!important）
7. QTextBrowser.setHtml(full_html)
```

---

### 8.7 PDF 文字行提取与整行翻页实现要点

#### 8.7.1 `PdfRenderer.get_page_line_tops(page)`

- 调用 `pdf_page.get_text("dict")`，遍历 `blocks → lines`，取每行 `bbox = [x0, y0, x1, y1]`（fitz 坐标系）；
- **方案 A 放宽：行与裁边区域有交集即收集**：`y0 < crop_bottom 且 y1 > crop_top`（`crop_top = page_rect.y0 + crop[1]`，`crop_bottom = page_rect.y1 - crop[3]`）；放宽后 `rel_top = y0 - crop_top` 可能为负（行顶被裁到裁边外）、`rel_bottom = y1 - crop_top` 可能超出裁边高（行底被裁到裁边外）。完全在裁边外的行（`y1 <= crop_top` 或 `y0 >= crop_bottom`）仍排除。
- 相对行顶 `rel_top = y0 - crop_top`，收集后 `sort()` 升序；
- **去重**：相邻行顶差 `< 1.0` 点（PDF 点单位）的近似重复合并；
- 返回相对裁边顶的点单位行顶列表（升序去重）；
- **缓存**：结果按 `page` 存入 `_line_tops_cache`，点为**与缩放无关**的绝对坐标，故缩放/resize 不清缓存（仅裁边/重载时清）。

```python
def get_page_line_tops(self, page: int) -> list[float]:
    if page in self._line_tops_cache:
        return self._line_tops_cache[page]
    pdf_page = self._doc[page]
    crop_top, crop_bottom = 裁边区上下边（页坐标）
    tops = []
    for block in pdf_page.get_text("dict")["blocks"]:
        for line in block["lines"]:
            y0, y1 = line["bbox"][1], line["bbox"][3]
            if y0 < crop_bottom and y1 > crop_top:      # 方案 A：与裁边有交集即收集（含半行）
                tops.append(y0 - crop_top)
    tops.sort()
    dedup = [t for i, t in enumerate(tops)
             if i == 0 or t - tops[i-1] >= 1.0]
    self._line_tops_cache[page] = dedup
    return dedup
```

> **`get_page_line_spans(page)`（v1.3 起，行表构建的实际数据源）**：与 `get_page_line_tops` 同源，但返回每行的**真实 `(rel_top, rel_bottom)` 元组列表**（取 line bbox 真实 `y0`/`y1`，均减 `crop_top`）。`_rebuild_pdf_lines` 现在调用它以获得每行的真实行底（而非"下一行顶"或"页底"）。`get_page_line_tops` 保留为 `get_page_line_spans` 的薄封装（`return [t for t, _ in self.get_page_line_spans(page)]`），维持 `list[float]` 契约，旧测试不变。结果按 `page` 缓存于 `_line_spans_cache`（与 `_line_tops_cache` 同源同失效策略）。
>
> **方案 A（v1.4）**：`get_page_line_spans` 的过滤已放宽为「与裁边区域有交集即收集」（`y0 < crop_bottom 且 y1 > crop_top`，见 §8.7.1 首条），故 `rel_top` 可能为负、`rel_bottom` 可能超出裁边高；消费侧 `_update_pdf_line_mask` 按视口相对可见性判定完整行，放宽不破坏 8c820a9 半行修复。

#### 8.7.2 行表构建与场景映射（`ReaderView._rebuild_pdf_lines`）

- `scale = render_width / cropped_w`（点 → 逻辑像素）；
- 对每页 `get_page_line_spans` 的每个 `(rel_top, rel_bottom)`，`top_scene = int(page_top + rel_top * scale)`，`bottom_scene = int(page_top + rel_bottom * scale)`；
- **末行底取"真实文字行底"（来自 line bbox 真实 `y1`），不再回退到 `page_bottom`**——该回退特例曾让末行底被写成含裁边白边的页底（> 真实文字底），导致底部遮罩误遮已完整的末行（over-hide bug，已于半行修复中移除，见 INC-14）；方案 A 放宽后 `rel_top` 可能为负，映射出的 `top_scene` 略高于页顶，由裁剪区裁剪，不影响首行定位。
- 追加到 `_pdf_lines`，整体升序；
- 每行表重建即一次**全量行提取 O(N)**（N = 页数），与"打开 200 页 PDF ≤ 3s"的性能要求存在张力（见 TD-08）。

#### 8.7.3 底部半行遮罩（`ReaderView._update_pdf_line_mask`）

- 求 `last_full = _pdf_last_fully_visible_index(top, vp)`；
- 遮罩 `QGraphicsRectItem` 矩形：`(0, clip_bottom, width, view_bottom - clip_bottom)`，`zValue=1000` 盖于页面 pixmap 之上；
- **遮罩颜色跟随主题（INC-02 已修复）**：笔刷取 `styles.get_reader_background_color(theme, for_text=True)`，由 `set_theme` 统一刷新，不再硬编码 `QColor(255,255,255)`；
- **扫描版空行分支**：`_pdf_lines` 为空时，改用 `_estimate_scanned_pdf_line_height()`（**优先已渲染图像自相关反推真实行距**，按页缓存；失败回退 `page_h/40` 经验值，夹 [16,40]）推算视口可容纳行数与底部残缺半行区间，颜色同样跟随主题（详见 §4.2.5）。

---

## 9. 错误处理与健壮性

### 9.1 全局异常捕获

**两层异常防护**：

```python
# 第 1 层：sys.excepthook（Qt 事件循环内的异常）
def _exception_hook(exc_type, exc_value, exc_tb):
    tb_text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    QMessageBox.critical(None, "OmniReader Lite 出错了", f"...\n{tb_text}")
    sys.__excepthook__(exc_type, exc_value, exc_tb)

sys.excepthook = _exception_hook

# 第 2 层：启动阶段异常（QApplication 未创建时的 fallback）
try:
    app = QApplication(sys.argv)
    ...
except Exception:
    ctypes.windll.user32.MessageBoxW(0, traceback_str, "OmniReader Lite 启动错误", 0x10)
```

### 9.2 存储层错误处理

| 场景 | 处理方式 |
|------|---------|
| JSON 文件损坏 | `_read_book_data()` 捕获 `JSONDecodeError` / `OSError`，返回默认空数据结构 |
| 原子写入失败 | `tempfile.mkstemp()` 失败时清理临时文件；`rename` 失败时保留原文件 |
| 目录不存在 | 所有 `Path.mkdir(parents=True, exist_ok=True)` 自动创建 |
| 权限不足 | `_compute_userdata_dir()` 自动降级到可写目录 |

### 9.3 渲染层错误处理

| 场景 | 处理方式 |
|------|---------|
| PDF 打开失败 | `fitz.open()` 异常向上传播，MainWindow 捕获并显示 QMessageBox |
| 裁边计算失败 | `CropWorker.run()` 异常被捕获，返回空裁边数据 |
| 缓存写入失败 | `_save_crop_cache()` 异常静默处理，不影响正常阅读 |
| EPUB 解析失败 | 各步骤独立 try-except，跳过失败章节继续处理 |
| 编码检测失败 | chardet 置信度低时走多编码回退链，latin-1 兜底 |
| MOBI 转换失败 | 内嵌 `mobi` 库与 calibre 回退均失败时抛 `RuntimeError`（真实原因透出）；calibre 未安装仅影响回退路径，不影响主路径 |

### 9.4 搜索层错误处理

| 场景 | 处理方式 |
|------|---------|
| 搜索线程异常 | `SearchWorker.run()` 捕获异常，`search_completed` 信号返回空列表 |
| 重复搜索 | 新搜索启动前 `terminate()` + `wait(2000)` 取消旧搜索线程 |
| 空关键词 | 直接返回空列表，不启动搜索 |

### 9.5 UI 层错误处理

| 场景 | 处理方式 |
|------|---------|
| 文件不存在 | `open_book()` 抛出 `FileNotFoundError`，MainWindow 捕获并提示 |
| 不支持的格式 | `identify_format()` 抛出 `ValueError`，MainWindow 捕获并提示 |
| MOBI/AZW3 带 DRM | `convert_mobi_to_readable()` 抛出 `MobiDrmError`，MainWindow 捕获并提示"无法读取 DRM 文件"（缺陷 D-4 修复，不再静默降级） |
| MOBI/AZW3 转换失败 | 抛 `RuntimeError`，MainWindow 捕获并展示真实原因 |
| HiDPI 异常 | `PassThrough` 缩放策略 + `round()` 像素对齐 |

---

## 10. 待改进事项与一致性分析

### 10.1 已知技术债务

| 编号 | 债务 | 严重程度 | 说明 |
|------|------|---------|------|
| TD-01 | PdfScrollProxy 猴子补丁 | 中 | 通过替换 `scrollContentsBy` 方法实现懒渲染触发，耦合度高，应改为事件过滤器或子类化 |
| TD-02 | 存储层读-改-写竞态 | 低 | `_read_book_data()` → 修改 → `_write_book_data()` 非原子操作，高频保存可能丢失更新 |
| TD-03 | EPUB 图片临时文件泄露 | 低 | 提取到 `%TEMP%/omni_reader_epub_images/` 的图片未在关闭时清理 |
| TD-04 | CropWorker 不可取消 | 中 | 裁边计算启动后无法中途取消，大 PDF 裁边时用户无法中断（注：`CropWorker.cancel()` 已实现置标志，但主线程未暴露取消入口） |
| TD-05 | PDF 文字不可选择 | 中 | PDF 模式使用 QGraphicsView 位图渲染，无法选择/复制文字 |
| TD-06 | 全局搜索阻塞 | 低 | 搜索虽在后台线程，但 `_search_pdf()` 每次重新 `fitz.open()` 打开文件，未复用已有文档实例 |
| TD-07 | 缩放模式非按书记忆 | 低 | 当前缩放模式为全局默认，用户切换书籍后缩放重置 |
| TD-08 | 整行翻页全量行提取 O(N) | 中 | `_rebuild_pdf_lines()` 在每次 `_layout_pdf_pages()`（打开、resize、缩放、切裁边模式）时对所有页调用 `get_page_line_tops()` 全量提取文字行，时间复杂度 O(N)。大 PDF（数百页）下与"首屏 ≤ 3s、翻页 ≤ 200ms"性能要求存在张力。修复方向：① 仅在裁边模式/文件变化时重建行表，缩放/resize 复用（因行顶为点坐标、与缩放无关，技术上可行）；② 行提取结果已缓存于 `_line_tops_cache`，可避免重复 PyMuPDF 解析，但仍是一次性 O(N) 构建；③ 必要时改为分块/懒构建行表。 |

### 10.2 未来优化方向

| 编号 | 优化项 | 优先级 | 说明 |
|------|--------|--------|------|
| OP-01 | PDF 文字层选择 | 高 | 在 QGraphicsView 上叠加透明文字层，支持选择/复制/搜索高亮 |
| OP-02 | 双页并排模式 | 中 | 宽屏下 PDF 并排显示两页，利用 QGridLayout 布局 |
| OP-03 | 批注导出 | 中 | 导出高亮/批注为 Markdown/TXT 文件 |
| OP-04 | 按书记忆缩放 | 低 | 在 `ReadingProgress` 中增加 `zoom_mode` 和 `zoom_scale` 字段 |
| OP-05 | EPUB 分章浏览模式 | 低 | 除全书连续模式外，增加按章节分页浏览模式 |
| OP-06 | 滚轮速度设置 | 低 | 设置中提供滚轮灵敏度滑块 |
| OP-07 | 触屏手势支持 | 低 | Win11 平板模式下的触控翻页手势 |
| OP-08 | 打印支持 | 低 | 集成 Qt PrintSupport 模块 |
| OP-09 | 内存映射缓存 | 低 | 大型 PDF 使用 mmap 而非一次性加载到内存 |
| OP-10 | 异步渲染队列 | 中 | 将渲染请求放入优先级队列，由渲染线程池处理，避免 UI 卡顿 |

### 10.3 P2 功能实现路线

| 功能 | 实现思路 | 依赖 |
|------|---------|------|
| 批注导出 | 遍历 annotations 列表，按页码排序，生成 Markdown 标题+引用格式 | annotation_store |
| 双页并排 | ReaderView 中 PDF 布局改为水平排列两列 QGraphicsPixmapItem | reader_view, pdf_renderer |
| 滚轮速度 | 拦截 wheelEvent，按速度系数调整 delta 值 | reader_view, settings_dialog |
| 触屏手势 | 重写 touchEvent，识别 swipe 方向触发翻页 | reader_view |
| TXT 章节识别 | 已实现（`TxtRenderer.get_toc()` 使用正则匹配），需增强更多模式 | txt_renderer |

### 10.4 一致性分析（INC-01 ~ INC-12）

下表逐条核对"代码实现"与"对话确认需求 / 旧文档"的不一致项，给出代码位置、需求依据、影响、修复方案与**当前状态**。**所有条目均已对照实际源码核实**（非凭空推断）。v1.2 起，代码类不一致项（INC-01/02/03/10/11）均已修复，文档类不一致项（INC-04~09）均已文档化，新增 INC-12（画布背景跟随主题）。

#### 10.4.0 汇总表

| 编号 | 主题 | 优先级 | 类型 | 当前状态 |
|------|------|--------|------|---------|
| INC-01 | `PAGE_TURN_OVERLAP` 死代码 | P2 | 代码清理 | ✅ 已修复（已删除） |
| INC-02 | PDF 底部遮罩硬编码白色 | **P0** | 用户可见 | ✅ 已修复（跟随主题） |
| INC-03 | `progress_store` 残留 `crop_cache` 模板字段 | P2 | 代码清理 | ✅ 已修复（已删除字段） |
| INC-04 | TDD §8.4 过时未涵盖整行翻页 | 文档 | 文档项 | ✅ 已文档化 |
| INC-05 | TDD 未记录 PDF 整行翻页功能 | 文档 | 文档项 | ✅ 已文档化 |
| INC-06 | 行提取以裁边区为界未文档化 | 文档 | 文档项 | ✅ 已文档化 |
| INC-07 | 全量行提取 O(N) 未登记为技术债务 | 文档 | 文档项 | ✅ 已文档化（TD-08） |
| INC-08 | 序列图缺 `crop_completed → 重布局` | 文档 | 文档项 | ✅ 已文档化 |
| INC-09 | 全局裁边"交集"误称，实为"并集" | 文档 | 文档项 | ✅ 已文档化（PRD 待同步） |
| INC-10 | `set_crop_mode` 双重布局 | P1 | 性能/逻辑 | ✅ 已修复（单一布局路径） |
| INC-11 | EPUB/TXT 翻页底部半行未遮罩 | **P0** | 体验一致性 | ✅ 已修复（文本遮罩） |
| INC-12 | 画布(QGraphicsView)背景未跟随主题 | P1 | 用户可见 | ✅ 已修复（画布背景跟随主题） |
| INC-13 | 裁边边缘判定用"首个非白像素"，页缘孤立噪点致白边漏裁 | P1 | 功能缺陷 | ✅ 已修复（内容密度阈值） |
| INC-14 | 文字版 PDF 行表末行底误用页底，遮罩误遮已完整末行（over-hide） | P1 | 功能缺陷 | ✅ 已修复（真实行底 + 扫描版首行对齐） |
| INC-15 | 扫描版 PDF 行高固定 `page_h/40` 估算与真实扫描行距脱节 | P1 | 功能缺陷 | ✅ 已修复（自相关反推真实行距） |
| INC-16 | 扫描版行高缓存被"借用他页"污染，混合行高文档首行对齐永久错 | P1 | 逻辑缺陷 | ✅ 已修复（仅锚定页自身结果入缓存） |
| INC-17 | 扫描版行高自相关取全局最大峰 + 下界过高，紧排/谐波行高成倍误判 | P2 | 功能缺陷 | ✅ 已修复（首峰选择 + 下界放宽） |
| INC-18 | 混合 PDF（含无文字页）底部遮罩走全局 `_pdf_lines` 判定，吞下页内容 / 裸露半行 | P1 | 功能缺陷 | ✅ 已修复 |
| INC-19 | EPUB 翻页"整屏+snap 倒退"致上一屏重叠（用户实测倒退一行）；文本遮罩用均匀行高取模遇标题/图片偏 10px 级 | P1 | 体验/功能缺陷 | ✅ 已修复（←/→ 精确前进 + 遮罩按真实视觉行） |
| INC-29 | PDF 退化裁边（内容区仅剩 8pt 宽）致 zoom=225 申请 1.09GB 位图，`scaled` 分配失败返回 null QImage → `qimage_to_gray_array` 抛 AttributeError（第 96 页崩溃） | P1 | 崩溃 | ✅ 已修复（宽度轴裁边护栏 + 渲染像素上限 + 空图兜底 + 单页异常隔离） |
| INC-30 | 裁边白阈值固定 240：发黄/灰底扫描页纸底被误判为内容，白边裁不掉；自适应白阈值（直方图峰值/分位数）经离线验证对该类页有效，但对纯数字 PDF 无收益 | P3 | 裁边质量 | 待优化（方向存档，未落地；见明细） |
| INC-31 | 《地缘看世界》p145/p146/p147 左侧浅灰纸底/装订阴影(灰度230~245)被阈值240误判为内容，左白边裁不掉 | P3 | 裁边质量 | ✅ 已修复（边缘暗度占比判据；见明细） |

#### 10.4.1 逐条明细

---

**INC-01 ｜ `PAGE_TURN_OVERLAP` 死代码 + 误导性注释** — ✅ 已修复
- **原描述**：`constants.py` 曾定义 `PAGE_TURN_OVERLAP = 0.9`（注释"翻页时保留10%重叠"），`reader_view.py` 仅 import 无引用，与 PRD NF-09 / §5.8"无重叠、不丢内容"矛盾。
- **代码位置**：原 `src/constants.py`、`src/ui/reader_view.py`。
- **修复确认**：`constants.PAGE_TURN_OVERLAP` 定义及其 import **已删除**，全代码不再残留该符号。整行翻页以行表 `_pdf_lines` 与 `step=floor(vp/line_h)×line_h` 实现，不依赖重叠比例。
- **状态**：✅ 已修复（v1.2）。本文档已清除对该常量的残留引用。

---

**INC-02 ｜ PDF 底部半行遮罩硬编码白色（主题不一致）** — ✅ 已修复
- **原描述**：`_update_pdf_line_mask()` 遮罩笔刷硬编码 `QColor(255,255,255)`，深色/护眼主题下视口底部出现白条。
- **代码位置**：`src/ui/reader_view.py`（`_update_pdf_line_mask`）、`src/ui/styles.py`。
- **修复确认**：新增 `styles.get_reader_background_color(theme, for_text)` 暴露主题背景色；`ReaderView.set_theme(theme)` 与 `_update_pdf_line_mask` 改为取 `get_reader_background_color(theme, for_text=True)` 作为遮罩笔刷；`MainWindow._apply_theme` 完成主题接线。遮罩颜色现已跟随主题，不再硬编码白色。
- **状态**：✅ 已修复（v1.2）。详见 §4.2.4 B、§5.7、§8.7.3。

---

**INC-03 ｜ `progress_store` 默认模板残留 `crop_cache` 字段** — ✅ 已修复
- **原描述**：`progress_store.py` 默认空数据结构曾含 `"crop_cache": {...}`，但裁边缓存实际由 `PdfRenderer` 独立落盘到 `userdata/cache/pdf/{hash}_crop.json`，不经 `ProgressStore`。
- **代码位置**：`src/core/progress_store.py`、`src/renderers/pdf_renderer.py`。
- **修复确认**：`progress_store` 默认模板中的 `crop_cache` 字段**已删除**；裁边缓存由 `pdf_renderer` 独立 JSON 维护（见 §6.5）。
- **状态**：✅ 已修复（v1.2）。本文档 §6.2 单书 JSON 结构已不含 `crop_cache`。

---

**INC-04 ｜ TDD §8.4 过时，未涵盖整行翻页** — ✅ 已文档化
- **原描述**：v1.0 §8.4 仅描述 EPUB/TXT 行对齐，未涵盖 PDF 整行翻页与遮罩。
- **修复确认**：§8.4 已重写为"整行翻页与行对齐（防半行）"，分 §8.4.1（EPUB/TXT）与 §8.4.2（PDF 行级）。
- **状态**：✅ 已文档化。

---

**INC-05 ｜ TDD 未记录 PDF 整行翻页功能** — ✅ 已文档化
- **原描述**：v1.0 缺失 PDF 整行翻页（行表、遮罩、接续点、扫描版回退）设计。
- **修复确认**：新增 §4.2.4（PDF 整行翻页算法）、§4.2.5（扫描版 PDF 处理）、§8.7（文字行提取与翻页实现要点）。
- **状态**：✅ 已文档化。

---

**INC-06 ｜ 行提取以裁边区域为界未文档化** — ✅ 已文档化
- **原描述（方案 A 前）**：PDF 文字行曾仅收录完全落在裁边区域内的行，此约束未在旧文档说明；方案 A（v1.4）已放宽为"与裁边区域有交集即收集"（见 §8.7.1）。
- **修复确认**：§8.1（行提取边界）与 §8.7.1 已明确行提取以裁边区域为界（**方案 A 放宽**：与裁边区域有交集即收集，`y0 < crop_bottom 且 y1 > crop_top`，完全在裁边外的行排除）。
- **状态**：✅ 已文档化。

---

**INC-07 ｜ 全量行提取 O(N) 未登记为技术债务** — ✅ 已文档化
- **原描述**：`_rebuild_pdf_lines()` 每次布局全量提取文字行（O(N)），与性能要求存在张力，旧 TDD 未登记。
- **修复确认**：登记为技术债务 **TD-08**（见 §10.1），并给出优化方向（行顶为点坐标、与缩放无关，可在 resize/缩放时复用行表）。
- **状态**：✅ 已文档化（TD-08 仍为待优化项）。

---

**INC-08 ｜ 序列图缺少 `crop_completed → 重布局` 连线** — ✅ 已文档化
- **原描述**：v1.0 §4.2.1 序列图未体现 `crop_completed` 触发 `_on_crop_completed → _layout_pdf_pages`。
- **修复确认**：§4.2.1 序列图与 §2.3 打开书籍时序图均已补 `crop_completed → _on_crop_completed → _layout_pdf_pages` 连线与注释。
- **状态**：✅ 已文档化。

---

**INC-09 ｜ 全局裁边"交集"误称，实为"并集 / 最大内容区域"** — ✅ 已文档化（PRD 待同步）
- **原描述**：旧 TDD 称全局裁边取"交集（`min left, min top, max right, max bottom`）"，实为以**边距四元组**存储、四边均取 min，等价于**内容区域并集**（最保守）。
- **代码位置**：`src/renderers/pdf_renderer.py`（`_compute_global_crop`）。
- **修复确认**：TDD §4.2.2 步骤 6、§8.1 已统一为"并集 / 最大内容区域"。
- **状态**：✅ 已文档化。⚠️ **提醒主理人：PRD §5.6 / P1-09 / NF-14 同存在"交集"术语错标，需同步修订 PRD 为"并集/最大内容区域"。**

---

**INC-10 ｜ `set_crop_mode` 触发双重布局（重复 O(N) 行提取）** — ✅ 已修复
- **原描述**：`ReaderView.set_crop_mode` 既由 `crop_completed → _on_crop_completed` 触发一次 `_layout_pdf_pages()`，又直接调用一次，导致双重 O(N) 布局。
- **代码位置**：`src/ui/reader_view.py`（`set_crop_mode`、`_on_crop_completed`）、`src/renderers/pdf_renderer.py`（`set_crop_mode`）。
- **修复确认**：`set_crop_mode` **不再直接调用 `_layout_pdf_pages()`**，统一由 `crop_completed → _on_crop_completed` 单一路径触发重布局（`_on_crop_completed` 已含位置恢复，行为更完整）。
- **状态**：✅ 已修复（v1.2）。详见 §6.5。

---

**INC-11 ｜ EPUB/TXT 翻页仅对齐顶部、底部半行未遮罩** — ✅ 已修复
- **原描述**：文本模式翻页仅向上对齐顶部，底部半行未遮罩，与 PRD §5.8.2"底部半行隐藏"存在偏差。
- **代码位置**：`src/ui/reader_view.py`（`handle_key_navigation`、`_text_line_height`、`_snap_scroll_to_line`）。
- **修复确认**：`ReaderView` 新增 `QLabel` 成员 `_text_mask_widget` 与方法 `_update_text_line_mask()`，在翻页/滚动/主题切换时定位视口底部残缺半行区间并填充与文本区背景同色（`get_reader_background_color(theme, for_text=True)`）。文本模式与 PDF 模式对底部半行处理现已一致。
- **状态**：✅ 已修复（v1.2）。详见 §5.3、§8.4.1。

---

**INC-12（新增）｜ 画布(QGraphicsView)背景未跟随主题** — ✅ 已修复
- **描述**：PDF 模式下画布（`QGraphicsView`）背景若不随主题切换，深色/护眼主题下画布边缘与文本区/窗口主题脱节，出现 inconsistent 背景。
- **代码位置**：`src/ui/reader_view.py`（`_apply_graphics_view_theme_background`）、`src/ui/styles.py`（`get_reader_background_color`）、`src/ui/main_window.py`（`_apply_theme`）。
- **需求依据**：PRD 主题一致性、零干扰阅读目标。
- **修复确认**：新增 `ReaderView._apply_graphics_view_theme_background(theme)`，画布背景取 `get_reader_background_color(theme, for_text=False)`（与文本区 `for_text=True` 区分）；由 `set_theme` 统一调用，`MainWindow._apply_theme` 完成接线。
- **状态**：✅ 已修复（v1.2）。详见 §5.7。

---

> **附：扫描版 PDF 实现校准（非 INC 项，属近期实现补充）**：扫描版 PDF（无可提取文字行）的连续滚动翻页已实现回退分支——`next_page`/`prev_page` 在 `_pdf_lines` 为空时分别取 `min(top+vp, maximum)` / `max(top-vp, 0)`（整屏前进/后退并钳制到滚动条上下限）；底部遮罩新增空行分支，以 `constants.DEFAULT_SCANNED_PDF_LINE_HEIGHT=28` 与 `_estimate_scanned_pdf_line_height()` 估算行高推算残缺半行区间。详见 §4.2.5、§8.4.2、§8.7.3。

---

**INC-13（v1.3 新增）｜ 裁边边缘判定用"首个非白像素"，页缘孤立噪点致白边漏裁** — ✅ 已修复
- **原描述（旧文档/旧代码）**：`_compute_page_crop` 四边判定为 `np.any(gray[行/列] < 阈值)`，即"该边出现 1 个非白像素即判定有内容"。某书 p141 左缘 col1 有 5 个孤立灰像素（< 240），被误判为"该列有内容" → `crop_left = 0`，左侧白边未被裁掉。
- **修复确认（A+B，`66adb26`/`8d53bb0`）**：判定改为"该边非白像素数达到最小内容阈值"——`min_content_row = max(CROP_MIN_CONTENT_PIXELS=8, int(页宽 × CROP_MIN_CONTENT_RATIO=0.01))`（上/下）、`min_content_col = max(CROP_MIN_CONTENT_PIXELS=8, int(页高 × CROP_MIN_CONTENT_RATIO=0.01))`（左/右），使用 `np.count_nonzero(gray[...] < 阈值) >= 阈值`。5px 噪点（< 8）被过滤；正常文字列纵向非白像素数以百计远高于 8，不受影响。新增常量 `CROP_MIN_CONTENT_RATIO=0.01`、`CROP_MIN_CONTENT_PIXELS=8`（见 §3.1、§4.2.2、§8.1）。
- **配套安全网（B，`get_crop_rect`）**：逐页模式返回 `max(逐页裁边, 全局下界)`。经独立回归验证，当前管线中 `_compute_global_crop` 取各页 min（最保守），对任意已缓存页恒有 `glob[i] <= per[i]`，故 `max` 为 no-op；仅对"页 key 缺缓存"兜底。p141 真实修复 100% 来自 A（密度阈值），B 未参与具体页面裁边（见 §8.1 安全网说明）。**⚠ v1.7 追记（INC-21）**：后续 `87c726e` 实测发现该 `max` 兜底在"存在无白边页（封面/跨页图）→ glob 被拉到 0"时会把其他页本可裁掉的白边一并抹掉（扫描书大量残留白边），**B 兜底已整体移除**——逐页模式直接返回该页结果，仅保留缺缓存 `[0,0,0,0]` 防御。本条保留作历史记录，现行语义以 §8.1 v1.7 更正版为准。
- **真实证据（QA）**：书籍第 141 页走生产码 `crop_left` 旧算法 `0` → 新算法 `53`（pt），上/右/下三边不变、无副作用；84 页抽样无过度裁切（多裁非白像素 >200 的页 = 0）。
- **状态**：✅ 已修复（v1.3）。详见 §4.2.2、§8.1、§5.6（PRD）。

---

**INC-14（v1.3 新增）｜ 文字版 PDF 行表末行底误用页底，遮罩误遮已完整末行（over-hide）** — ✅ 已修复
- **原描述（旧文档/旧代码）**：`_rebuild_pdf_lines` 中 `bottom_scene = 下一行 top_scene（末行取 page_bottom）`，即末行底被写成含裁边白边的页底（> 真实文字底）。导致底部半行遮罩的 `clip_bottom` 被推到页底，已完整显示的末行被遮罩误遮（over-hide）。
- **修复确认（半行修复，`8c820a9`）**：
  - 新增 `PdfRenderer.get_page_line_spans(page) -> list[tuple[float,float]]`，返回每行真实 `(rel_top, rel_bottom)`（取 line bbox 真实 `y1`）；`_rebuild_pdf_lines` 改用它，`bottom_scene = int(page_top + rel_bottom * scale)`，并**删除"末行取 page_bottom"特例**；
  - 扫描版 PDF 翻页新增 `_snap_scanned_top_to_line(top) = page_top + (offset - offset % line_h)`（`page_top` 为 `top` 所在页场景起点、`offset = top - page_top`、`line_h` 来自 `_estimate_scanned_pdf_line_height`，夹 [16,40]）：`next_page`/`prev_page` 回退分支翻页后视口顶**按当前页顶**对齐估算行网格，倒退约 0~1 行确保**下一页首行完整**（用户明确约束：可容忍底部露半行，但下一页首行绝不能仍是半行）；
  - 文字版 PDF 行表改用真实行底，末行不再被 over-hide。
- **测试证据**：新增 `TestLastLineNotOverHidden`（末行 (580,595)、view_bottom=635 断言遮罩 `rect().top() >= 595`）、`TestScannedNextPageSnap`（next 落点 588、prev 392 均 %28==0，首行对齐）；相关回归 177→181 全绿。
- **`1aa4bf5` 进一步扩展（真实使用场景）**：经用户实测反馈，上述 snap 仅在翻页键触发，**自由滚动（滚轮/拖滚动条）仍不出半行**（当时回归总数 185；v1.4 起全套 263）——① 自由滚动从不 snap；② 扫描版 snap 锚定场景原点（0）而非页顶，翻页后首行仍半行；③ 混合文档按文档级 `_pdf_lines` 是否非空分支，停在扫描页误走文字翻页路径。本轮新增：自由滚动 `QTimer(SETTLE_SNAP_DELAY_MS=200)` 停止后一次性 snap（`_schedule_settle_snap`/`_apply_settle_snap`，`_settling_snap` 防递归）；扫描版 snap 改为按当前页顶锚定；`next_page`/`prev_page` 改按 `_current_page_has_text_lines(top)` 当前可见页分支；文字 PDF 自由滚动向上对齐最近行顶（`_nearest_pdf_line_top_up`，回退多显示半行）；遮罩扫描版 `partial = (top+vp-page_top) % line_h`。新增 `TestHalfLineFreeScrollFixes` 4 用例（自由滚动 settle 对齐、扫描版按页顶锚定、混合文档走扫描路径、文字模式向上 snap），`next_page` 落点 1504→1496；独立 QA 变异验证 4 用例均拦回归；**185 passed**。
- **状态**：✅ 已修复（v1.3，含 `1aa4bf5` 扩展）。详见 §4.2.4 D、§8.4.2、§8.7.1、§8.7.2。

---

**INC-15（v1.4 新增）｜ 扫描版 PDF 行高用固定 `page_h/40` 估算，与真实扫描页行距脱节 → 末行未遮蔽、下一页首行仍半行** — ✅ 已修复
- **用户反馈（2026-08-27/28）**：扫描版 PDF 的"底部半行遮罩 + 下一页首行完整"功能依旧不正常，现象与之前一致——末行未遮蔽、下一页第一行显示不完整首行。用户曾质疑是否漏算工具条/状态栏高度；经几何实测排除（QMainWindow 的 central widget 已正确排除 menuBar/toolBar/statusBar，`viewport().height()` 为真实可见高度，central widget 底 777 < statusBar 顶 778，无重叠）。
- **根因**：扫描版分支的 `_estimate_scanned_pdf_line_height(top)` 始终用**固定经验值** `max(16, min(40, page_h/40))`（合成扫描页实测 `page_h(1081)/40 ≈ 27`，而真实行距约 25.7px）。该猜测值与现代真实扫描页行距脱节：`next_page` 落点 `min(top+vp, max)` 经 `_snap_scanned_top_to_line` 对齐到**错误网格**（按假行高 `mod 27 == 0` 实际按真实行距 `mod 25.7 == 13`），导致翻页后首行被削成半行；底部遮罩按假网格盖 24px，真实末行底半行 3px 漏盖 → "末行未遮蔽"。
- **修复确认（扫描版行高图像反推）**：
  - 新增 `ReaderView._detect_scanned_line_height(page_idx) -> Optional[int]`：从已渲染页 `QPixmap` 取逐行暗度信号，用**自相关**（`np.correlate(sig, sig, mode="full")`，取 `acf[lag]` 首个显著峰 `lag≥0.25·acf[0]`，夹 [8,200]）反推真实行距（图像行数）；再**换算到场景坐标**（`场景行高 = 检测行数 × page_layouts[idx]["height"] / img.height()`，`devicePixelRatio` 无关——物理像素下 `img.height()` 含 dpr 倍数自动抵消），使检测值与 `_snap_scanned_top_to_line`/`_update_pdf_line_mask` 所用视口顶（场景 y）同坐标系；整套探测包裹 `try/except`，失败返回 `None` 不影响阅读流程；
  - 重写 `_estimate_scanned_pdf_line_height(top)`：优先用锚定页（由 `_pdf_anchor_page_index(top)` 确定）检测并**按页缓存** `_scanned_line_h_cache`；翻页瞬间锚定页尚未渲染（`PdfScrollProxy` 的 `scrollContentsBy` 渲染晚于 snap 调用）时，**回退到任意已渲染页**的检测结果；仍失败才回退 `page_h/40` 经验值；`close_book` 与重载两处清空缓存；（**v1.5 修订**：借用他页结果改为"仅本次返回、不写入锚定页缓存"，并改用"首个超阈局部极大=基频"替代全局最大峰，见 INC-16/INC-17）
  - 遮罩与 snap 因此对齐**真实文字行**而非猜测网格。
- **测试证据**：新增 `tests/test_scanned_line_detection.py`（9 用例全绿，含 dpr=1/2 双场景验证：合成扫描页自相关反推 `DETECTED=20/28/16/24`（真实场景行距），换算与网格对齐正确）；独立端到端验证脚本（P1–P4 共 14 项断言全过：检测精度、dpr=2 单位换算、snap 页顶网格对齐、遮罩覆盖底部半行、`next_page` 用真实行距对齐）。`tests/test_page_turn_consistency.py` 94 用例全绿。验证同时确认 `test_annotation_text.py::test_edit_updates_store` 的 hang 为**既有问题**（换回 HEAD 原版同样 hang），与本次修复无关。`feature-annotation` 分支全量运行（除该既有 hang 外）通过；重打包 `dist/OmniReader/OmniReader.exe`（BUILD_EXIT=0，7.1MB，2026-08-28）。
- **状态**：✅ 已修复（v1.4）。详见 §4.2.5、§8.4.2、§8.7.3。

---

**INC-16（v1.5 新增）｜ 扫描版行高缓存被"借用他页"污染，混合行高文档首行对齐永久错** — ✅ 已修复

- **发现（2026-08-28，代码审查 + 实证）**：`_estimate_scanned_pdf_line_height(top)` 在锚定页尚未渲染时，会借用"任意已渲染页"的检测行高并**写入 `anchor_idx` 的缓存**（`_scanned_line_h_cache[anchor_idx] = detected`）。由于缓存优先命中，锚定页后来即使渲染了也**永不重算**。对**混合行高文档**（如标题页 vs 正文、不同字号扫描页、表格页）会被永久用错行高 snap，导致首行半行 / 末行漏盖。
- **实证**：合成两页扫描 PDF（页0 行距 20、页1 行距 40），仅渲染页0 时估算页1 返回 20（借用页0）；渲染页1 后再次估算**仍返回 20**（缓存污染，应=40）。
- **修复**：仅当检测结果来自**锚定页自身**时才写入缓存；借用他页的结果**仅作本次返回、不写入锚定页缓存**，待锚定页渲染后下次调用自动重推其真实行高。
- **测试证据**：新增 `tests/test_scanned_line_detection.py::test_estimate_cache_not_poisoned_by_other_page`（混合 20/40 双页，验证页1 渲染后重算为 40）。
- **状态**：✅ 已修复（v1.5）。详见 §4.2.5、§8.4.2。

---

**INC-17（v1.5 新增）｜ 扫描版行高自相关取全局最大峰 + 搜索下界过高，紧排/谐波场景行高成倍误判** — ✅ 已修复

- **发现（2026-08-28，代码审查 + 实证）**：`_detect_scanned_line_height` 取 `[lo, hi]`（`lo = max(6, int(h*0.015))`）内 **`np.argmax(acf)` 全局最大峰**作为行距。问题有二：① 周期信号的 ACF 在基频及其整数倍处均有峰，且**细黑条/稀疏行（占空比小）的各次谐波幅值相近**，全局 `argmax` 会误取 2×/3× 甚至更高次谐波，导致行高成倍高估；② `lo` 下界过高，紧排（真实行距 < lo，如场景 10px、dpr=2 仅 20 设备行而 `lo≈25`）直接被跳过，首个显著峰落到谐波。
- **实证**：紧排合成扫描页（真实行距 ≈10px、dpr=2）旧实现检测返回 **60**（6× 误判），修复后返回 **10**。
- **修复**：① 降低搜索下界 `lo = max(4, int(h*0.004))` 以容纳更紧的行距；② 峰选择由"全局最大"改为"从 `lo` 起向上扫描的**首个**超过振幅阈值 `0.25·acf[0]` 的**局部极大**"，即基频（最小周期），正确避开谐波。坐标换算、dpr 无关性、回退逻辑均不变。
- **测试证据**：新增 `tests/test_scanned_line_detection.py::test_detect_tight_lines_not_harmonic`（紧排 10px/dpr=2 → ≈10，非 60）；既有 16/20/24/28（dpr=1/2）用例仍全绿，证明正常场景未受影响。
- **状态**：✅ 已修复（v1.5）。详见 §4.2.5、§8.4.2。

---

**INC-18（v1.6 识别）｜ 混合 PDF（含无文字页）底部遮罩走全局 `_pdf_lines` 判定，吞下页内容 / 裸露半行** — ✅ 已修复

- **发现（2026-08-28，代码审查 + 实证）**：翻页 `next_page`/`prev_page` 与落位 `_apply_settle_snap` 均按**页**判定 `_current_page_has_text_lines(top)`，唯独遮罩 `_update_pdf_line_mask` 用**全局** `not self._pdf_lines` 判定。混合文档（部分页有文字、部分页是扫描/图片）下出现两种失效：① 视口完全落在无文字页内时 `last_full=-1` → 遮罩隐藏，**底部半行完全裸露**；② 视口跨页、下页无文字时遮罩从"最后完整文字行底"直画到视口底，**盖掉下页开头整块内容**。实证：合成混合 PDF（页0 有文字、页1 无文字），top=404 落在无文字页1 时遮罩隐藏；top=100/vp=300 时遮罩 `[285,400]`，无文字页1（顶=304）开头 **96px 被吞**。
- **修复（a0440a8，2026-09-08）**：
  - 分流判定改为按页 `_current_page_has_text_lines(top)`（与翻页/落位一致）；
  - 遮罩重构为**至多两段**：`_compute_pdf_mask_segments(top, vp)` 统一计算升序段列表，`_apply_pdf_mask_segments` 渲染到主段 `_pdf_mask_item` / 次段 `_pdf_mask_item2`（`_lazy_mask_item` 惰性创建），`_hide_pdf_mask_items` 统一隐藏；
  - **段永不跨越页边界**：文字段用行表把底边钳到 `min(view_bottom, next_page_top)`；扫描段按页顶锚定估算网格（`_scanned_tail_segment`），下页为文字页时其区域改由行表精确补段；
  - 纯文字/纯扫描文档行为与修复前**逐像素一致**（护栏）；无 `_page_layouts` 时退化旧文字路径（`test_last_line_not_over_hidden` 护栏实测抓住过该回归并已修复）。
- **测试证据**：新增 `tests/test_mixed_pdf_mask.py`（7 项）——页感知分流（扫描页内遮罩可见 `[604,610]`）、跨页双段不越界（文字顶/扫描底：主段 `[400,404]` + 次段 `[404,420]`；扫描顶/文字底：主段 `[804,808]` + 次段 `[828,834]`）、纯文档护栏 4 项。变异验证 4 处全部被杀（全局分流退化 → 3 FAIL；文字段钳制移除 → 2 FAIL；扫描段下页处理移除 → 1 FAIL；扫描尾段短路 → 2 FAIL）。全量回归 **441/441**（56 批）。
- **状态**：✅ 已修复（v1.9 追记二）。§10.4 未闭环项仅剩 INC-27/28（P3 观察项）。

---

**INC-19（v1.6 新增）｜ EPUB 翻页"整屏+snap 倒退"致上一屏重叠；文本遮罩用均匀行高取模遇行高不均偏 10px 级** — ✅ 已修复

- **用户反馈（2026-08-31）**：实测 EPUB 翻页会"倒退一行"。根因为旧 `_scroll_text_by_viewport` 采用"整屏滚动 `step=lines_per_page×line_h` + `_snap_scroll_to_line()` 倒退对齐"——`line_h` 取视口顶部行高并外推全文，遇标题/图片等行高分布不同即偏，最后靠 snap 向上倒退补回（与上一屏重叠，倒退量可达 18px）。
- **修复（精确前进，与文字版 PDF 同一套思路）**：
  - ←/→ 整页翻动改走 `_text_page_nav` → `_scroll_text_by_viewport(direction)`，内部调用 `_text_precise_forward_top` / `_text_precise_backward_top`：前进对齐到**第一条未完整显示的真实视觉行**行顶（被切断行成为新屏首行），后退对齐到"上退当前视口完整可见行数"后的行顶（到文首落 0）。**只 `setValue` 一次、不冲过头再倒退 → 与上一屏零重叠**。
  - 视觉行表 `_text_visual_lines()` 基于 `QTextDocument` **只读布局查询**（遍历 block/line 的 `y` 与 `height`，仅做加法换算），**绝不调用 `cursorForPosition()`**——后者在滚动回调 `valueChanged` 中调用会触发 Qt 重入、进程直接崩溃（无 traceback）。带缓存（文档 revision + 文本宽度为键，变化自动重建）。取不到行信息时回退旧"整屏滚动 + snap"路径，不劣化。
  - 文本底部遮罩 `_text_bottom_partial` 由旧的 `(v+vp) % line_h` 均匀行高取模改为遍历真实视觉行表取视口底所在行底与视口底之差，遇标题/图片不再偏（实测行高 [16,28] 混合时旧逻辑最大偏差 12.4px，新逻辑对齐到真实行顶）。
- **测试证据**：新增 `tests/test_epub_precise_page_turn.py`（27 项），覆盖精确落点 / 单次 setValue 不倒退 / 零重叠 / 无遗漏 / 前进后退可逆 / 遮罩按真实视觉行 / 取不到行信息回退；既有 `test_page_turn_consistency.py`（EPUB/TXT 路由与整行网格不变量）仍全绿。
- **状态**：✅ 已修复（v1.6）。详见 §8.4.1。

---

**INC-20（v1.7 登记）｜ Markdown (.md) 支持（433706b）完全未文档化** — ✅ 已文档化（本轮）

- **发现（2026-09-04 第二轮文档审计）**：09-03 合入的 Markdown 支持（mistune 3.x + Pygments + QTextBrowser，`TEXT_MODE_RENDERERS`/`FULL_HTML_RENDERERS` 常量重构）在 PRD（支持格式/需求池/追溯矩阵）、TDD（§1 选型表/§2.2 模块表/§4 渲染引擎）、ARCHITECTURE（目录树/分层图）中均无记载。
- **处置**：TDD 新增 §4.5 Markdown 渲染管线并同步 §1/§2.2；PRD v1.5 补支持格式与 P1-12 需求项；ARCHITECTURE v1.7 补目录树与分层图。
- **状态**：✅ 已文档化（v1.7）。

**INC-21（v1.7 登记）｜ `get_crop_rect` 逐页兜底移除（87c726e）未同步文档** — ✅ 已文档化（本轮）

- **发现**：`87c726e`（08-24 11:35）移除了 per_page 模式的 `max(逐页, 全局下界)` 兜底（存在无白边页时 glob 被拉到 0，抹掉其他页白边），但当天 10:03 的文档校准（90d4541）先于该提交落笔，PRD §5.6 与 TDD §8.1/INC-13 此后一直描述已删除的"安全网"。
- **处置**：PRD §5.6 改为"逐页独立取值"；TDD §8.1 更正语义并保留防御性兼容说明；INC-13 补 v1.7 追记。
- **状态**：✅ 已文档化（v1.7）。

**INC-22（v1.7 登记）｜ MOBI/AZW3 转换方案文档部分滞后（4f12436）** — ✅ 已文档化（本轮）

- **发现**：`4f12436`（09-01，内嵌 mobi 库）只更新了 TDD §2.3 时序图与 §9 错误处理表两处，§1 技术选型表（仍写"外部依赖 calibre、不内嵌"）、§2.2 模块表（converter.py 仍写"调用 calibre"，缺 `mobi_converter.py` 行）、PRD Q2（仍写"作为外部依赖调用"）均滞后，且选型表与新增的时序图**自相矛盾**。
- **处置**：TDD §1/§2.2/§9 三处更正并补 `mobi_converter.py` 模块行；PRD Q2 更新。
- **状态**：✅ 已文档化（v1.7）。

**INC-23（v1.7 登记）｜ 三批修复未回写文档（46e2e4c / 1c1510e / 749fd6e）** — ✅ 已文档化（本轮）

- **发现**：① EPUB 图片管线五缺陷修复（46e2e4c：跨书串图、相对路径解析失败、静默吞异常、封面漏扫、`<head/>` 自闭合致样式不生效）§4.3.1 未反映；② EPUB 大图（高于视窗）按 Space/PageDown 无法翻页的修复（1c1510e）§8.4.1 未反映；③ 文本模式标注刷新 IndexError 崩溃修复（749fd6e：按渲染器类型分流到 `TextAnnotationLayer.refresh_item`，同时覆盖编辑笔记与改高亮色两条路径）标注子系统未记录。
- **处置**：① 已改写 §4.3.1 步骤 5；②③ 属实现级细节，行为契约未变（翻页/标注对外语义与 v1.4/v1.6 文档一致），在 INC-23 项内留痕，不单独展开章节。
- **状态**：✅ 已文档化（v1.7）。

**INC-24（v1.8 登记）｜ 混合文档键盘翻页跳过扫描页（文字页→扫描页方向未防护）** — ✅ 已修复（v1.9，commit 47c5b44 + aca621c）

- **发现**：`next_page`（reader_view.py:623-641）与 `prev_page`（:677-688）在"当前页含文字行"时，直接取全局行表 `_pdf_lines[last_full+1]` / `_pdf_lines[k-n_visible]` 作为翻页落点。`_pdf_lines` 仅收录文字页行条目（扫描页无条目），故当**下一页/上一页为扫描页**时，落点直接跳到**更远处某个文字页**的首行，扫描页内容被整段跳过（键盘翻页路径下用户永远无法到达该页，只能自由滚动看到）。`_current_page_has_text_lines`（:1713）的 docstring 只防护了"当前停在扫描页"方向，对称的"当前文字页、相邻扫描页"方向未防护。2026-09-04 三轮独立代码审计发现并经主理人逐行复核确认。
- **影响**：含扫描插页的混合 PDF（扫描扉页/插图页/附录常见）键盘翻页丢内容。严重度高。
- **修复（2026-09-07，BugFix 团队流程：工程师 47c5b44 → QA 独立复验 PASS 但 2 处变异存活 → 第二轮 aca621c 补齐）**：新增 4+1 个纯逻辑辅助方法（`_pdf_page_has_text_lines` / `_pdf_known_lines_first_page` / `_pdf_known_lines_last_page` / `_pdf_first_textless_page_top` / `_pdf_last_textless_page_top`）+ `_pdf_lines_page_range` 记录行表已覆盖页区间（闭区间，`_ensure_pdf_lines_for_range` 维护）。`next_page`/`prev_page` 用**严格不等式**插入拦截：落点跨越无文字页时先落到最近遇到的扫描页页顶；`k<=0` 分支同样拦截（窗口内）；前进方向以上界守卫防"未提取文字页"误判（与后退下界对称）。`_current_page_has_text_lines` 重构为委托按页判定（线性扫→二分，规则不变——QA 差分实测 14748 比对点 0 差异）。
- **测试**：新增 `tests/test_mixed_pdf_paging.py` 32 项（前进/后退不跳页、连续扫描页逐页遍历、纯文字/纯扫描与修复前逐点一致的护栏、窗口区间语义）。**非空洞性经变异验证**：拦截短路（前进 4 FAIL / 后退 3 FAIL / k<=0 分支 2 FAIL）、判定函数恒真（12 FAIL）、"最近→最先"语义反转（2 FAIL）、移除上界守卫（1 FAIL）——五处变异全部被杀。全量回归 **425/425**（54 批，2026-09-07 实测）。
- **遗留**：见 INC-27（行表按需窗口的极端布局软误判，P3 观察项）。
- **状态**：✅ 已修复（v1.9）。

**INC-25（v1.8 登记）｜ CropWorker 顶层 `except Exception: pass` 静默吞错** — ✅ 已修复（v1.9 追记，commit 06a2370）

- **发现**：`pdf_renderer.py:101-102`，`CropWorker.run` 顶层裸吞所有异常：任一页裁边计算抛错 → `crop_done` 永不发射 → `_on_crop_done`（:682）不执行 → `crop_completed`（:694）不发射 → `_on_crop_completed`（reader_view.py:2129）不重布局。后果是**全书裁边静默失效且无日志**，页面按未裁边渲染（可读但白边回归），与 §4.3.1 已整改的"禁止静默吞异常"原则相悖。
- **处置（已实施）**：改为捕获后记 WARNING 日志（含文件、已完成页数与异常），并发射**已成功页的部分结果**（部分裁边优于无裁边，缺页走"无裁边"默认）；文档打开即失败只告警不发射；`finally` 兜底关闭文档（顺带修复异常路径 fitz 句柄泄漏）；`cancel()` 取消路径保持静默（非错误）。测试 `test_crop_worker_error_handling.py` 5 项（打开失败 / 部分发射+进度告警 / 成功路径不变 / 取消静默 / 异常路径句柄关闭），变异验证：部分发射短路 → FAIL。
- **状态**：✅ 已修复（v1.9 追记）。

**INC-26（v1.8 登记）｜ settle-snap 防抖定时器跨书/关书不取消** — ✅ 已修复（v1.9 追记，commit 06a2370）

- **发现**：`_settle_timer`（reader_view.py:1781-1785）只创建/start，全类无 `stop()`。自由滚动停止前 200ms 窗口内若发生 `open_book`/`close_book`/切书，旧定时器仍触发 `_apply_settle_snap`，对**新书**的行表做一次向上吸附，可能把刚恢复的进度位置上推最多一行。`_apply_settle_snap` 有 `renderer is None` 与 isinstance 守卫，不会崩溃，故表现为偶发的"打开书后位置轻微跳动"。
- **处置（已实施）**：新增 `_cancel_pending_settle_snap()`（定时器存在即 `stop()`，None 安全），`open_book` 与 `close_book` 入口第一行调用。测试 `test_settle_snap_cancel.py` 4 项（helper 直测 / None 安全 / 关书接线 / 开书接线），变异验证：取消逻辑短路 → 3 FAIL。
- **状态**：✅ 已修复（v1.9 追记）。

**INC-27（v1.9 登记）｜ 行表按需窗口的极端布局软误判（提前一屏停下，不丢内容）** — ⏳ 观察项（P3）

- **发现**：`_pdf_lines` 是"可见页 ± `_LINE_BUFFER_PAGES`"的按需窗口而非全书行表（INC-14 设计）。INC-24 修复的拦截判定依赖该窗口区分"扫描页"与"未提取文字页"，极端布局（如极小缩放下一屏跨 5+ 页、超出缓冲半径）下，理论上可能把"尚未提取文字行的页"误判为扫描页，使翻页**提前一屏停下**——不丢内容、不跳页、不崩溃，下一屏继续提取后自愈。
- **缓解**：`PdfScrollProxy.scrollContentsBy` 每次滚动都刷新窗口（±3 页缓冲 ≫ 单次翻页步进），生产可达性很低；且 `_pdf_lines_page_range` 记录已提取页区间后，窗口外一律不拦截，误判面进一步收窄。
- **处置**：暂不修复。若未来出现实测案例，根治方向是让 `_ensure_pdf_lines_for_range` 维护"已提取页"的持久记录并在拦截前按需增量提取（改动面涉及行表合并语义，需架构评审）。
- **状态**：⏳ 观察项（P3）。

**INC-28（v1.9 追记三登记）｜ 混合 PDF 连续扫描页跨页时遮罩段可能越界（旧行为延续，影响极小）** — ⏳ 观察项（P3）

- **发现（2026-09-08，INC-18 独立 QA 复验提出）**：`_compute_pdf_mask_segments` 扫描页分支只处理"下页是文字页"的跨页钳制；若视口从扫描页跨入下一个**连续扫描页**，`seg_bottom` 保持 `view_bottom`，partial 按当前页顶网格计算，遮罩段可能越过页边界、且下页顶部半行未按其自身页顶锚定。
- **影响**：混合文档"连续扫描页"场景下背景色矩形多盖/漏盖不足一行，不丢内容、不崩溃；纯扫描文档为修复前即有的护栏语义（整档单页网格），非 INC-18 引入的回归。
- **处置**：暂不修复。若实测复现，根治方向是扫描页跨页时按下一页自身页顶锚定分段（与文字页分支对称），改动局限于 `_compute_pdf_mask_segments` 扫描分支。
- **状态**：⏳ 观察项（P3）。

**INC-29（v1.10 登记）｜ PDF 退化裁边致 GB 级位图分配失败，渲染崩溃（`qimage_to_gray_array` AttributeError）** — ✅ 已修复（v1.10，commit ea52613 + dbb69fd）

- **现象（用户报告）**：打开《地缘看世界》（359 页）滚动到第 95 页前后崩溃：`pdf_enhance.py:147 qimage_to_gray_array → 'NoneType' object has no attribute 'asstring'`，调用链 `reader_view._render_visible_pages (1448) → pdf_renderer.render_page → _render_single_page (731)`。
- **根因**：第 96 页几乎空白、右缘有一条纵向线段，非白像素数达到内容密度阈值 → `_compute_page_crop` 返回 `(left=1804, top=0, right=0, bottom=0)`，1812pt 页宽只剩 8pt；`clip_rect` 非空不走兜底 → `zoom = 1800/8 = 225` → `get_pixmap` 生成 1800×606,825（1.09GB）→ `gray.scaled()` 分配失败返回 null QImage → `constBits()` 为 None → AttributeError 中断整轮滚动渲染。全书另有 p278（keep_w=0.040）为同类潜伏崩溃页。
- **修复**：① 裁边护栏（仅宽度轴）`CROP_MIN_KEEP_WIDTH_RATIO=0.3`；② 渲染像素上限 `MAX_RENDER_HEIGHT_PX=12000` / `MAX_RENDER_PIXELS=32_000_000`；③ `qimage_to_gray_array` 空图兜底 + 增强分支回退 RGB；④ `_render_visible_pages` 单页异常隔离；⑤ `CROP_CACHE_VERSION` 2→3（旧坏裁边缓存作废）。
- **设计取舍**：高度轴**不加**护栏——`zoom = render_width / clip.width` 只由宽度决定，纵向裁得再窄渲染高度反而更小，与本次崩溃无因果；首版误加后 QA 查出误伤 p4/p106/p157/p187（这些页正文在上、下方大片空白，原纵向裁边可放大约 1.27 倍、少 3.5 倍滚动），收窄后恢复。
- **测试**：`tests/test_crop_sanity_and_render_guard.py` 9 项（宽度轴护栏、纵向裁边保留、空图返回空数组、退化裁边仍整页渲染、渲染像素上限、单页异常不中断循环等）+ 既有四套回归；全量 468/468。
- **状态**：✅ 已修复（v1.10）。

**INC-30（v1.10 追记登记）｜ 自适应白阈值裁边（改进方向存档，未落地）** — 待优化（P3）

- **发现**：裁边用固定 `CROP_WHITE_THRESHOLD=240`，假设所有纸都是同一白。发黄/灰底扫描页（纸底灰度 200~235）会把纸底误判为内容，白边裁不掉。
- **验证（2026-12-18 离线，未改产品代码）**：KOReader 风格裁边（dlevel+gaplen，分支 `crop-k2pdfopt-inspired` commit cd321ca）经用户实测效果差，已弃；宽度护栏 0.3→0.1 经统计对样书零收益（p96/p278 仍低于 0.1、0.1~0.3 区间 0 页），已弃；自适应白阈值经离线验证——合成发黄页（纸底 232/218/200）固定 240 完全裁不掉、自适应(t=220/206/188)全部裁对；但《地缘看世界》是纯数字 PDF（85~99% 像素为纯白 255），自适应算出 243≈240 无收益且跳变 44→53 略变差。
- **处置**：作为改进方向存档，**暂不落地**。触发条件：出现真实发黄/灰底扫描书且用户确认裁边不佳。试点时先离线证收益（合成页 + 真实页双验证）再动产品代码；注意极端灰底(185)时峰值估计会失准（t 估成 233），阈值下限与兜底逻辑需再调。
- **状态**：待优化（P3，方向存档）。

**INC-31（v1.10 已修复 2026-12-18，commit aa20f05）｜ p145/p146/p147 左侧浅灰纸底被误判为内容（白边裁不掉）** — ✅ 已修复（P3）

- **现象（用户 2026-12-18 报告）**：《地缘看世界》p145/p146/p147 左侧白边没裁干净，并附阅读器截图确认。
- **根因（截图 + 生产口径逐列剖面双重定位）**：三页正文相对页面左缘缩进 184~248px，左边是一条**泛黄/浅灰纸底 + 装订阴影带**（灰度 230~245）。该带每列有 146~508 个 `<240` 像素，远超密度阈值 `min_content_col=max(8,h*0.01)=26`，被裁边扫描认定为内容列、起点锁死在页边；而带内 `<128` 深色像素恒为 0（无真墨迹）。即"非白 ≠ 内容"——固定阈值 240 把纸底当成了正文。
- **试错记录（离线 A/B，359 页缓存 + 合成反例）**：① 可信墨迹（`<160` 且 ≥3 像素）只能修 p146、修不了 p147，且把灰度 175/200 淡墨正文整页判为不裁（确定性误伤）；② 调锚点到 `<200`/`<128` 仍无法同时覆盖 p147；③ 全局降阈值影响 338~344 页、不可用；④ 自适应白阈值（INC-30）对纯数字 PDF 无收益。**最终采用"暗度占比"判据**：候选列除密度达标外，还要求 `cnt(<200)/cnt(<240) >= 0.08` 才认定为内容，占比不足的判为纸底带跳过。
- **修复**：`constants.py` 新增 `CROP_EDGE_INK_ANCHOR=200` / `CROP_EDGE_INK_RATIO=0.08`，缓存版本 3→4；`pdf_renderer._compute_page_crop` 的**左右缘**加该判定（上/下缘与 INC-29 宽度护栏不变）。真实 PDF 实测 `crop_left`：p145 1→180、p146 0→240、p147 0→178（正文真实起点 187/244/181 前）；p96 护栏仍归零，p4/p148/p283 与基线一致。全量 359 页逐页核对零误伤。
- **测试**：新增 `tests/test_crop_edge_ink.py` 8 项（纸底带跳过、关判据退化旧行为、淡墨 90/150/175/190 保留、锚点变异检出、护栏不误清零）；专项 8/8、全量 **476/476**。用户实测测试版 exe 确认通过。
- **已知边界**：灰度 200~210 的极淡墨正文会被误判为纸底（测试以 ≤190 为护栏）；当前样书无该形态，未来遇到极淡墨扫描件需重调锚点。
- **状态**：✅ 已修复（v1.10）。

**FEAT-REFLOW（v1.11 设计决策，2026-12-18，commit 96620c9）｜ PDF 横向文字流式重排 P0 MVP（手动开关，只读）**

- **需求边界（用户逐问确认）**：形态=文字流式重排（非拉伸/旋转）；设备=PC 宽窗口为主；扫描页=要支持但需 OCR；标注=路线 A 重排只读；触发=手动开关。研究分支 `research-pdf-reflow-landscape`。
- **关键研究结论**：KOReader 的 PDF reflow 实为 k2pdfopt **位图**重排（产出新位图、不可选中），并非文字流式；OCR 用 Tesseract 仅服务于选词/词典，不产生文本流；真正文字流式的 Crengine 依赖 C++ 引擎无法移植。故**不照搬 KOReader**，改走"PyMuPDF 抽文字 → HTML → 复用项目已有 EPUB/TXT/Markdown 的 `QTextBrowser` 全文管线"路线。
- **实现**：新增 `src/core/pdf_text_extractor.py`（不依赖 Qt：`has_text_layer` 探测、`extract_pdf_blocks` 行级抽取、`build_reflow_html` 按字号中位数分级 h2/h3 + 按行距/句末标点合并段落 + 跨页 `<hr>` + 三套主题 CSS + `html.escape`）、`src/renderers/pdf_reflow_renderer.py`（对齐 MarkdownRenderer，补全 BaseRenderer 抽象方法、TOC 建树、set_font/set_theme 重建）。`reader_view.py` 把新渲染器加入 `TEXT_MODE_RENDERERS`/`FULL_HTML_RENDERERS`（复用 `_display_epub_full()`，零新增显示路径），新增 `set_pdf_reflow` 并按比例映射虚拟页码↔真实页保留阅读位置；`main_window.py` 加 checkable「重排」action，进入重排自动取消并禁用标注入口（路线 A）。
- **验证**：专项 `test_pdf_reflow.py` 9 项；独立 QA 增量 116、全量 **485/485**、4/4 变异拦截、真实场景 44/44；打包后解 PYZ 核验新模块与符号入包。扫描版当前显示"OCR 将在后续版本支持"提示。
- **后续分期**：P1 图片/目录跳转/搜索体验补齐；P2 扫描页 Tesseract OCR（按页自动分流：有文字层直接抽、无则 OCR，共用同一套排版管线；OCR 置信低时保留原页位图兜底）；P3 重排态标注（需 rectmap 屏幕↔原文坐标映射，本期明确不做）。已知边界：字号分级依赖字体一致性、多栏/表格版式顺序可能错乱（MVP 不做版式还原）。
- **状态**：✅ P0 已实现、用户实测通过、已合并 master 并 push（138e04a）。

**FEAT-REFLOW-P1（2026-12-18，分支 feat-reflow-images，commit f237607）｜ 插图随文混排**

- **需求**：用户实测 P0 后反馈"文件中的图片不能在重排时正常显示"，确认走方案 1——插图按原位置混排进文字流（非每段附原页缩略图）。根因：P0 的 `extract_pdf_blocks` 只收 type==0 文本块，`type==1` 图片块被跳过，HTML 里根本没有 `<img>`。
- **实现**：`extract_pdf_blocks` 收集图片块（image/ext/width/height/bbox，宽或高 <8px 装饰图过滤）；新增 `build_reflow_elements` 把文本行与图片按 (page, bbox.y, bbox.x) 统一排序，图片输出占位符 `%%OMNI_IMG_n%%`（在 html.escape 之后插入，不被转义破坏）+ `<div class="pdf-reflow-figure">`，`build_reflow_html` 保留 P0 纯文字包装。渲染器照搬 EPUB 的按书哈希隔离临时目录（独立根 `omni_reader_reflow_images`，防与 EPUB 串图）、每次 load 清空重建、close rmtree；占位符替换为 `file:///` 绝对路径；CSS `img{max-width:100%;height:auto}` 随窗口自适应。写图失败降级 alt 文字不崩，主题/字号切换复用已写盘图片。
- **验证**：新增 `test_pdf_reflow_images.py` 6 项；独立 QA 增量 122、全量 **491/491**、4/4 变异拦截（过滤阈值/图文排序/路径替换/close 清理）、真实边界 8/8（含按书 sha256 隔离、写盘异常降级、主题重建图片不失效）。注：PyMuPDF 会重编码源 PNG（字节 hash 变），属 fitz 行为非缺陷。打包后解 PYZ 核验 `build_reflow_elements`/`_write_image` 等 6 个新符号入包。
- **状态**：✅ P1 图片已实现并合并 master（初测发现 jpx 裂图，见下方 FEAT-REFLOW-P1-FIX）。P2 扫描页 OCR 见下方 FEAT-REFLOW-P2；P3 重排态标注仍未排期。

**FEAT-REFLOW-P1-FIX（2026-12-18，commit 30a4b01）｜ JPEG2000 插图裂图修复**

- **缺陷**：P1 图片版用户实测插图显示破图图标。根因：真实书插图为 JPEG2000（`ext='jpx'`），Qt6 的 QImage/QTextBrowser 不支持该格式（实测 `QImage(.jpx).isNull()==True`），而当时实现把 bytes 原样写 `.jpx`。此前 QA 用 PNG 合成图，**未覆盖真实图片编码——测试盲区**。
- **修复**：`pdf_reflow_renderer.py` 新增 `_to_png_bytes()`（PIL 转 PNG 主路径，保留 Alpha；`fitz.Pixmap.tobytes("png")` 兜底），`_write_image()` 对 jpx/jp2/j2k/jpc/jpf/j2c 及未知格式归一化为 PNG，Qt 原生格式原样写盘。
- **验证**：新增 `test_pdf_reflow_image_formats.py` 7 项，用真实 JPEG2000 字节做端到端断言（写盘 .png + QImage 可加载 + QTextBrowser 像素级对照破图 + 灰度/Alpha + 原生格式不误转）。独立 QA：全量 **498/498**、变异关闭转换后 5 FAIL、**真实书 431 页 330 张图全部可加载/0 失败/无 jpx 残留**。
- **教训（流程改进）**：图片/字体等"格式兼容性"功能，测试不能只用合成的标准格式，必须纳入用户真实文件的编码类型（本例 jpx）；且断言要验证**最终渲染结果**（像素级/QImage 可加载），不能只验 HTML 字符串与文件存在。
- **状态**：✅ 已修复并合并 master（cbb654b）。

**FEAT-REFLOW-P2（v1.12 设计决策，2026-12-18，分支 ocr-scan-reflow，HEAD 4499ffe）｜ 扫描页 OCR 重排 + 内置 Tesseract**

- **需求边界（用户拍板）**：OCR 引擎 = **Tesseract 内置**（随包分发、免安装、免管理员权限）；触发时机 = **开重排即后台全书识别**。扫描页（无文字层）也要能流式重排，与 P0/P1 共用同一套 `QTextBrowser` 全文管线。
- **设计**：页级分流——有文字层页走 P0/P1 原抽取路径（不调 OCR），无文字层页调注入的 `ocr_fn` 把识别结果伪造成同 schema 文本块，按 (page, bbox.y, bbox.x) 与文字统一排序；>85% 页面面积的整页嵌入图跳过，避免 OCR 文字上叠整页图。识别块带 conf，低置信度页兜底显示原页缩略图。`OcrWorker(QThread)` 分批识别（OCR_BATCH_SIZE=5）发 `ocr_progress`/`ocr_finished` 信号，不阻塞 UI；页级缓存键 = 文件 hash + page + dpi + lang + `OCR_CACHE_VERSION`，改字体/主题重包不重复 OCR。常量集中在 `constants.py`（`OCR_DEFAULT_LANG="chi_sim+eng"`、`OCR_DEFAULT_DPI=300`、`OCR_LOW_CONF_THRESHOLD=60` 等）。
- **内置引擎**：新增 `src/core/pdf_ocr.py` 的 `create_tesseract_ocr(lang, dpi, tesseract_cmd)`——lazy import pytesseract、异常降级返回 []（无引擎时走缩略图兜底、绝不把异常抛进 Qt 线程）、行级分组带 bbox/conf/size；`default_tesseract_cmd()` 定位随包分发的引擎（源码态回溯 `vendor/tesseract`，打包态试 `sys.executable` 同级 / `_internal` / `sys._MEIPASS`），优先级 显式 cmd > `OMNI_TESSERACT_CMD` > 内置 > PATH。tessdata 用临时 `TESSDATA_PREFIX` 子进程环境变量注入（pytesseract 0.3.13 在 Windows 以 `shlex.split(posix=False)` 解析 config，`--tessdata-dir` 带引号路径会失灵），调用后恢复。
- **内置运行时获取（攻关记录）**：官方 UB Mannheim NSIS 安装包静默安装需 UAC 提升（当前账号非管理员、无 PATH 引擎），7-Zip 9.20/23.01 x86/x64 均无法解包其 NSIS 封装，choco/winget 也失败；conda 16MB 瘦包缺运行时 DLL、老 build 手动拼 DLL 遇 VC9/VC14 混搭死路。**可行路径**：micromamba 2.10.0 从清华镜像拉 conda-forge 自包含构建 `tesseract 4.1.1 h17c68af_6`（30 包 199MB、约 27 分钟，repodata 500MB+），Transaction 后 exe 仍报 0xC0000135——pefile 递归解析传递闭包才找到漏装的 `libdeflate.dll`（libtiff 4.4 依赖、conda 元数据漏装），补装后中文 OCR 通过；`chi_sim.traineddata` 从 tessdata_fast 的 jsdelivr CDN 取得（GitHub raw 超时）。按 PE 传递闭包精简为 **19 个 DLL + 4 语言包（chi_sim/chi_sim_vert/eng/osd）、38.3MB** 的 `vendor/tesseract/`，独立验证中文 OCR 通过。`build.spec` 以 datas 收进 `_internal/tesseract`，pytesseract 入 hiddenimports。
- **验证**：新增 `test_pdf_ocr_reflow.py` 7 项（框架，独立 QA 5/5 PASS、变异 A/B 分别 4/1 FAIL）+ `test_pdf_ocr_builtin.py` 10 项（定位/优先级/TESSDATA 注入恢复/真实中文 OCR/降级）；全量 **515/515**。端到端独立 QA（HEAD 4499ffe）：源码态 2 页无文字层扫描 PDF 识别 8 块、平均 conf 86.44、耗时 4.21s、HTML 命中 6 关键词、0 个 `<img>`（整页图未叠加）11/11 PASS；打包态包内引擎 CLI 识别中文 rc=0、frozen 定位均正确 9/9 PASS；降级路径（引擎/语言包失效）返回 [] 不崩且环境严格恢复；变异（vendor 路径改错）3 FAIL、恢复后 sha256 逐字节一致。**结论：测试版 exe 可交付实测，无阻断问题。**
- **已知边界**：Tesseract 4.x 中文偶有形近/同音错字（识别精度正常水平）；扫描书约 2s/页、大部头后台分批显示进度属预期；未做 GUI 层自动化点击实测（exe 无 CLI 文件入参），需用户手动开「重排」开关验证。
- **状态**：✅ P2 已实现、端到端 QA 通过、测试版待用户实测；HEAD 4499ffe，合并/发布按 P0/P1 流程在实测确认后执行。

---

*文档结束。如有调整请联系架构师高见远。*
