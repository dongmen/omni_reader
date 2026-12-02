# OmniReader Lite — 系统架构设计文档

> 版本 v1.7 | 更新 2026-09-04 | 状态 发布 | 负责 架构师

**架构师**：高见远  
**技术栈**：Python 3.13 + PyQt6 + PyInstaller（便携绿色版）  
**目标平台**：Windows 10（1903+）/ Windows 11（64位）

## 本文档定位与与其他文档关系

本文档是 OmniReader Lite 的**高层系统总览**，聚焦系统的**分层结构、组件划分、数据流、部署与运行环境**，回答"系统由什么组成、如何部署运行"。各模块的**完整技术设计**（模块细节、数据结构、接口与类图、时序图、关键算法、一致性分析 INC）见 [./TDD.md](./TDD.md)；产品需求见 [./PRD.md](./PRD.md)。本文档与 TDD 互为补充、不重复：凡涉及具体类/接口/算法的实现细节，均交叉引用 TDD 对应章节，不在本文档复制。

> **关键术语**（主题 light/dark/sepia、画布=QGraphicsView、文本区=QTextBrowser、底部半行遮罩、扫描版 PDF、裁边 crop per-page/global）的权威定义见 [./TDD.md](./TDD.md) 术语表，本文档沿用相同术语。

## 目录

1. [技术选型与实现方案](#1-技术选型与实现方案)
2. [系统结构与分层](#2-系统结构与分层)
3. [数据流概览](#3-数据流概览)
4. [部署与运行环境](#4-部署与运行环境)
5. [全局约定](#5-全局约定)
6. [历史决策记录](#6-历史决策记录)

---

## 1. 技术选型与实现方案

### 1.1 确认技术栈：Python + PyQt6 + PyInstaller

经全面评估，确认采用 **Python 3.13 + PyQt6 + PyInstaller** 方案，理由如下：

| 维度 | Python + PyQt6 | Electron + React | Tauri + Rust |
|------|---------------|------------------|--------------|
| **包体大小** | ~40–60MB（PyInstaller 目录模式） | ~150MB+（内嵌 Chromium） | ~8–15MB（最小） |
| **PDF 解析** | ✅ pymupdf（fitz）业界最强 | pdf.js 可用但性能一般 | ❌ 生态薄弱，无成熟 PDF 库 |
| **EPUB 解析** | ✅ ebooklib 成熟 | epub.js 可用 | ❌ 无成熟库 |
| **MOBI/AZW3** | ✅ 调用 calibre ebook-convert | 需子进程调 calibre | 同左 |
| **原生体验** | ✅ Qt 原生控件 | ⚠️ Chromium 渲染，略重 | ✅ WebView2 原生 |
| **打包便携** | ✅ PyInstaller 成熟 | electron-builder 可用 | tauri-cli 原生支持 |
| **开发效率** | ✅ Python 高效 | ✅ Web 技术栈 | ⚠️ Rust 学习曲线 |
| **性能** | ✅ pymupdf C 扩展，渲染极快 | 中等 | 理论最快但库缺失 |

**核心决策**：Python 生态在电子书解析领域无可替代（pymupdf、ebooklib、calibre），PyQt6 提供原生级别的 UI 体验和丰富的文本渲染能力（QTextDocument、QPainter），PyInstaller 打包成熟。

### 1.2 核心技术挑战与解决方案

| 挑战 | 方案 |
|------|------|
| PDF 裁边算法性能 | pymupdf（C 扩展）渲染为位图 + NumPy 批量分析白边像素，全书裁边在后台线程计算（算法详见 TDD §8.1） |
| 200页 PDF 首屏 ≤ 3s | 延迟渲染：首屏仅渲染可视区域，后续按需渲染并缓存；裁边结果缓存到 userdata |
| 翻页响应 ≤ 200ms | 页面位图 LRU 缓存（100MB），QPixmap 直接绘制，避免实时渲染 |
| 整行翻页防半行 | PDF 行表 + 底部半行遮罩；EPUB/TXT 步长滚动 + 顶部行对齐 + 底部遮罩；自由滚动停止 200ms 后 settle-snap 对齐（详见 TDD §4.2.4、§8.4）；EPUB ←/→ 整页翻动 v1.6 起改为精确前进（对齐真实视觉行、不倒退、零重叠，INC-19） |
| MOBI/AZW3 解析 | 作为**可选外部工具**调用 calibre `ebook-convert`（不内嵌，避免体积过大），转换超时 120s |
| 便携绿色运行 | 运行时检测 `sys.executable` 路径，数据写入 `<AppDir>/userdata/`，不可写时自动降级（见 §4.2） |
| 主题一致性 | 画布(QGraphicsView)与文本区(QTextBrowser)背景、底部遮罩均跟随主题（详见 TDD §5.7） |

### 1.3 架构模式

采用 **MVC 变体**（Model-View-Controller），结合 Qt 的 Signal/Slot 事件机制：

- **Model**：数据层（书籍元数据、进度、批注、书签），单文件 JSON 存储
- **View**：UI 层（PyQt6 Widgets / QGraphicsView 画布 / QTextBrowser 文本区），纯展示，不含业务逻辑
- **Controller**：业务逻辑层（渲染引擎、裁边算法、格式适配器、搜索引擎），通过 Qt Signal/Slot 连接 Model 和 View

> 渲染器抽象（BaseRenderer + PDF/EPUB/TXT/Markdown 四子类）采用策略模式，使 ReaderView 无需关心格式细节。完整类图与接口见 TDD §3.1、§4.1；文本模式判定常量（`TEXT_MODE_RENDERERS`/`FULL_HTML_RENDERERS`）见 TDD §4.5。

---

## 2. 系统结构与分层

### 2.1 文件结构

```
omni_reader/
├── main.py                          # 应用入口（全局异常捕获、HiDPI）
├── requirements.txt                 # Python 依赖声明
├── build.spec                       # PyInstaller 打包配置
├── src/
│   ├── constants.py                 # 全局常量（路径、默认值、阈值）
│   ├── core/                        # 控制器层
│   │   ├── book_manager.py          # 书籍打开/格式识别/元数据提取
│   │   ├── progress_store.py        # 阅读进度读写（JSON）
│   │   ├── annotation_store.py      # 标注/书签/高亮存储（JSON）
│   │   ├── annotation_exporter.py   # 标注导出 Markdown / TXT
│   │   ├── history_store.py         # 阅读历史
│   │   ├── search_engine.py         # 全文搜索引擎
│   │   ├── mobi_converter.py        # 内嵌 mobi 库转换（MOBI7/KF8/AZW3→EPUB，DRM 检测）
│   │   └── converter.py             # MOBI/AZW3 转换编排（mobi 库优先，calibre 回退）
│   ├── renderers/                   # 渲染层
│   │   ├── base_renderer.py         # 渲染器抽象基类
│   │   ├── pdf_renderer.py          # PDF 渲染 + 裁边 + 行提取（方案 A 放宽过滤）
│   │   ├── epub_renderer.py         # EPUB 渲染（全书 HTML 拼接）
│   │   ├── txt_renderer.py          # TXT 渲染（编码检测 + 虚拟分页）
│   │   └── markdown_renderer.py     # Markdown 渲染（mistune + Pygments，复用文本模式管线）
│   ├── ui/                          # 视图层
│   │   ├── main_window.py           # 主窗口（工具栏+阅读区+状态栏；工具条「⋯」溢出折叠）
│   │   ├── reader_view.py           # 双模式阅读区（画布/文本区 + 整行翻页 + 遮罩）
│   │   ├── nav_panel.py             # 导航侧栏（目录 + 书签）
│   │   ├── search_panel.py          # 搜索侧栏
│   │   ├── annotation_toolbar.py    # 标注模式工具条（划线/高亮/取色/退出，内部横向滚动）
│   │   ├── annotation_panel.py       # 标注列表面板（跳转/删除/导出入口）
│   │   ├── annotation_overlay.py     # PDF 标注图元叠加层（划线/高亮/末端按钮）
│   │   ├── text_annotation_layer.py  # 文本模式标注层（EPUB/TXT/MD 透明叠加，refresh_item 原位刷新）
│   │   ├── settings_dialog.py       # 设置对话框（主题/字体/裁边模式）
│   │   └── styles.py                # QSS 主题 + 主题背景色查询
│   └── utils/                       # 基础设施
│       ├── path_utils.py            # 便携路径计算
│       ├── crypto_utils.py          # 文件哈希（书籍索引键）
│       └── image_cache.py           # 页面位图 LRU 缓存
└── userdata/                        # 运行时数据目录（不打包进 exe）
    ├── books/                       # 每书一个 JSON（进度+书签+批注）
    ├── cache/pdf/                   # PDF 裁边缓存（独立 JSON）
    └── history.json                 # 阅读历史
```

### 2.2 分层结构

```mermaid
graph TB
    subgraph "视图层 (View)"
        MW[MainWindow<br/>主窗口 + 工具栏 + 状态栏]
        RV[ReaderView<br/>双模式阅读区 + 整行翻页 + 遮罩]
        NP[NavPanel<br/>导航侧栏]
        SP[SearchPanel<br/>搜索侧栏]
        AT[AnnotationToolbar<br/>标注模式工具条]
        AP[AnnotationPanel<br/>标注列表面板]
        AO[AnnotationOverlay<br/>PDF 标注叠加层]
        SD[SettingsDialog<br/>设置对话框]
    end

    subgraph "控制器层 (Controller)"
        BM[BookManager<br/>书籍打开/格式识别/元数据]
        SE[SearchEngine<br/>全文搜索]
        CV[Converter<br/>MOBI/AZW3 转换编排]
    end

    subgraph "渲染层 (Renderer)"
        BR[BaseRenderer<br/>抽象基类]
        PR[PdfRenderer<br/>PDF 渲染 + 裁边 + 行提取]
        ER[EpubRenderer<br/>EPUB 渲染]
        TR[TxtRenderer<br/>TXT 渲染]
        MR[MarkdownRenderer<br/>Markdown 渲染]
    end

    subgraph "存储层 (Storage)"
        PS[ProgressStore<br/>阅读进度]
        AS[AnnotationStore<br/>书签/批注/高亮]
        HS[HistoryStore<br/>阅读历史]
        IC[ImageCache<br/>LRU 图片缓存]
    end

    subgraph "基础设施 (Infrastructure)"
        CT[Constants<br/>全局常量]
        PU[PathUtils<br/>目录管理]
        CU[CryptoUtils<br/>SHA-256 哈希]
        ST[Styles<br/>QSS 主题 + 背景色]
    end

    MW --> RV
    MW --> NP
    MW --> SP
    MW --> SD
    MW --> AP
    MW --> BM
    RV --> PR
    RV --> ER
    RV --> TR
    RV --> MR
    PR --> BR
    ER --> BR
    TR --> BR
    MR --> BR
    NP --> AS
    SP --> SE
    MW --> PS
    MW --> HS
    PR --> IC
    BM --> CV
    BM --> CU
    BM --> PU
    RV --> AT
    RV --> AO
    CT --> PU
    CT --> ST
```

| 层次 | 职责 | 关键类/模块 | 通信方式 |
|------|------|------------|---------|
| **视图层** | 用户界面呈现与交互 | MainWindow, ReaderView, NavPanel, SearchPanel, SettingsDialog, AnnotationToolbar, AnnotationPanel, AnnotationOverlay | Signal/Slot 事件 |
| **控制器层** | 业务逻辑调度 | BookManager, SearchEngine, Converter | 函数调用 + Signal 回传 |
| **渲染层** | 格式解析与内容渲染 | PdfRenderer, EpubRenderer, TxtRenderer, MarkdownRenderer（均继承 BaseRenderer） | Signal（page_rendered, crop_completed） |
| **存储层** | 数据持久化 | ProgressStore, AnnotationStore, HistoryStore, ImageCache | 同步 JSON 读写 |
| **基础设施** | 全局常量、路径计算、哈希、主题 | Constants, PathUtils, CryptoUtils, Styles | 模块级常量/函数 |

> 各层类的方法签名、属性与关系详见 TDD §3.1 类图；模块职责表详见 TDD §2.2。

### 2.3 标注子系统

标注功能以「标注模式」为统一入口，覆盖 PDF / EPUB / TXT 三种格式，采用统一数据模型（`Annotation`：`annotation_type ∈ {underline, highlight}`、`rect` 归一化四元组、`comment` 可选附属字段）与按 Book ID 索引的 JSON 持久化（`AnnotationStore`）。

- **双渲染路径**：
  - **PDF**：`ReaderView` 在 `QGraphicsScene` 中用 `AnnotationOverlay` 管理划线（`QGraphicsLineItem`）/ 高亮（`QGraphicsRectItem`）图元，并在标注末端挂单例浮动按钮；几何经 `_scene_coords_for(rect, page)` 映射。
  - **EPUB / TXT**：`ReaderView` 在 `QTextBrowser` 之上叠加 `TextAnnotationLayer`（透明覆盖层）绘制逐行高亮/划线；取色与渲染均经 `HIGHLIGHT_COLORS.get(highlight_color, yellow)`，自定义色（黑/黄/蓝/绿/红）正常生效。
- **标注模式工具条**（`AnnotationToolbar`）：进入标注模式时由 `MainWindow` 显示，提供划线/高亮切换、`HIGHLIGHT_COLORS` 取色、退出；内部以 `QScrollArea`（横向 `ScrollBarAsNeeded`、纵向 `ScrollBarAlwaysOff`）包裹按钮，极窄窗口下仍可横向滚动访问全部按钮。信号 `tool_changed` / `color_changed` / `exit_mode_requested` 连接到 `ReaderView.set_annotation_tool` 等。
- **标注列表面板**（`AnnotationPanel`）：由工具栏「标注列表」开关，支持跳转、删除，并作为导出入口（`AnnotationExporter` 输出 Markdown / TXT）。

### 2.4 顶部工具条溢出折叠（竖屏/窄窗口适配）

`MainWindow` 主工具栏右侧常驻「⋯」溢出按钮（`QToolButton` + `QMenu`）。窗口宽度不足时，放不下的工具项自动收进「⋯」弹出菜单；固定锚点（打开、最近阅读、标注模式、⋯）始终可见。`resizeEvent` 触发 `_update_toolbar_overflow()` 实时重算收纳。该机制与标注工具条内部横向滚动互补，保证竖屏/窄宽度下所有功能可达。

---

## 3. 数据流概览

### 3.1 打开书籍数据流

用户打开书籍后，系统沿"识别 → 转换 → 渲染 → 恢复进度"链路完成首屏呈现。下图为核心数据流（详细调用时序见 TDD §2.3）：

```mermaid
graph LR
    A[用户打开/拖放文件] --> B[BookManager.open_book]
    B --> C{格式?}
    C -->|MOBI/AZW3| D[Converter 调 calibre<br/>转 EPUB]
    C -->|PDF/EPUB/TXT| E[compute_file_hash<br/>extract_metadata]
    D --> E
    E --> F[ProgressStore.load_progress]
    F --> G[创建对应 Renderer.load]
    G --> H{PDF?}
    H -->|是| I[裁边缓存命中?<br/>命中用缓存/未命中后台计算]
    H -->|否| J[EPUB:HTML拼接 / TXT:编码检测]
    I --> K[ReaderView.display_book + set_theme]
    J --> K
    K --> L[恢复进度 jump_to]
    L --> M[首屏渲染 + 行表 + 遮罩]
```

### 3.2 关键数据流路径

| 数据流 | 路径 | 说明 |
|--------|------|------|
| 打开书籍 | MainWindow → BookManager → Renderer → ReaderView → ProgressStore | 详见 TDD §2.3 时序图 |
| PDF 渲染 | ReaderView → PdfRenderer → ImageCache → QGraphicsScene | 含裁边、超采样、懒渲染，详见 TDD §4.2 |
| 裁边计算 | PdfRenderer → CropWorker(QThread) → 裁边缓存 JSON | 后台线程，结果独立落盘，详见 TDD §4.2.2、§6.5 |
| 整行翻页 | ReaderView（行表/遮罩/接续点） → vbar.setValue | PDF 行级 + 扫描版回退 + 文本模式遮罩；EPUB ←/→ 精确前进（真实视觉行，`_text_precise_forward_top`），详见 TDD §4.2.4、§8.4、INC-19 |
| 扫描版行高反推 | 已渲染 QPixmap → 逐行暗度信号 → 自相关基频 → 场景坐标换算 | 无文字层 PDF 用图像自相关反推真实行距（首峰=基频，dpr 无关），驱动 snap 与底部遮罩；详见 TDD §4.2.5、§8.4.2、INC-15/16/17 |
| 主题应用 | MainWindow._apply_theme → ReaderView.set_theme → 画布背景 + 遮罩 | 详见 TDD §5.7 |
| 搜索 | SearchPanel → SearchWorker → SearchEngine → Renderer | 后台线程，详见 TDD §9.4 |
| 批注 | ReaderView → AnnotationToolbar → AnnotationStore → JSON | 详见 TDD §5.2 信号连接 |
| 进度保存 | MainWindow._save_current_progress → ProgressStore → 原子写 JSON | 详见 TDD §6.3 |

---

## 4. 部署与运行环境

### 4.1 便携绿色部署策略

OmniReader Lite 以**便携绿色版**分发：PyInstaller `COLLECT`（目录模式）打包，免安装，整个输出目录可拷贝迁移。运行时所有数据写入应用目录下的 `userdata/`，不向注册表、用户主目录或系统目录写入。

### 4.2 便携路径降级策略

`userdata/` 目录按以下优先级自动选择首个可写位置：

```
优先级1: {AppDir}/userdata/                      ← 首选（便携，随程序走）
    ↓ 写入测试失败
优先级2: %LOCALAPPDATA%/OmniReader Lite/userdata/
    ↓ 环境变量不存在或写入失败
优先级3: {HOME}/.omni_reader/userdata/
    ↓ 写入失败
优先级4: %TEMP%/OmniReader Lite/userdata/        ← 兜底
```

**实现**：`_compute_userdata_dir()` 依次尝试创建目录并写入测试文件，首个成功的路径作为 USERDATA_DIR。关键原则：绝不使用 `os.path.expanduser("~")`、`APPDATA` 注册表 API；所有路径基于 `get_app_dir()` 计算。

### 4.3 运行时数据布局

```
userdata/
├── books/{book_id}.json          # 单本书进度/书签/批注（不含裁边缓存）
├── cache/pdf/{file_hash}_crop.json  # PDF 裁边缓存（独立落点）
├── cache/{name}_converted.epub   # MOBI/AZW3 转换缓存
└── history.json                  # 阅读历史
```

> 裁边缓存由 `PdfRenderer` 独立落盘，不经 `ProgressStore`（详见 TDD §6.5）。单书 JSON 结构详见 TDD §6.2。

### 4.4 PyInstaller 打包配置

打包使用 `build.spec` 文件，核心配置：

| 配置项 | 值 | 说明 |
|--------|------|------|
| 入口脚本 | `main.py` | 应用入口 |
| 输出模式 | `COLLECT`（目录模式） | 便携版免安装 |
| UPX 压缩 | `True` | 减小二进制体积 |
| console | `True`（调试）/ `False`（发布） | 控制台窗口显示 |
| 应用名 | `OmniReader` | 输出 exe 名称 |

**PyQt6 完整收集**：

```python
from PyInstaller.utils.hooks import collect_all

pyqt6_datas, pyqt6_binaries, pyqt6_hiddenimports = collect_all('PyQt6')
pyqt6_qt6_datas, pyqt6_qt6_binaries, pyqt6_qt6_hiddenimports = collect_all('PyQt6.Qt6')
pyqt6_sip_datas, pyqt6_sip_binaries, pyqt6_sip_hiddenimports = collect_all('PyQt6.sip')
```

**隐式导入清单**：

| 包 | 说明 |
|-----|------|
| `PyQt6.QtWidgets` / `QtCore` / `QtGui` | 核心 Qt 模块 |
| `PyQt6.QtNetwork` / `QtPrintSupport` / `QtOpenGL` / `QtOpenGLWidgets` | Qt 扩展模块 |
| `fitz` / `pymupdf` | PDF 渲染引擎 |
| `ebooklib` | EPUB 解析 |
| `lxml` / `lxml._elementpath` / `lxml.etree` | XML 解析（ebooklib 依赖） |
| `bs4` | HTML 解析（EPUB 章节处理） |
| `numpy` | 灰度矩阵运算（PDF 裁边） |
| `PIL` | 图片处理 |
| `chardet` | 编码检测 |

**排除模块**：

```python
excludes = ['tkinter', 'matplotlib', 'scipy', 'pandas', 'IPython', 'notebook', 'jupyterlab']
```

### 4.5 依赖包列表

```
# requirements.txt
PyQt6==6.7.1              # UI 框架
PyQt6-Qt6==6.7.1          # Qt6 运行时
PyQt6-sip==13.8.0         # PyQt6 SIP 绑定
pymupdf==1.24.10          # PDF 解析与渲染（fitz）
ebooklib==0.18            # EPUB 解析
beautifulsoup4==4.12.3    # EPUB HTML 解析
lxml==5.2.2               # XML/HTML 处理（ebooklib 依赖）
numpy==1.26.4             # 裁边算法位图分析
Pillow==10.4.0            # 图像处理辅助
mobi==0.4.1               # MOBI/AZW3 内嵌转换（GPL-3.0-only，导致项目整体 GPL-3.0）
standard-imghdr           # Python 3.13 已移除标准库 imghdr，mobi 依赖其 backport
pyinstaller==6.9.0        # 打包为便携 exe
```

> **MOBI/AZW3 转换说明（分层策略）**：
> - **内嵌转换（优先）**：基于 PyPI `mobi` 库（KindleUnpack 的库化 fork），
>   由 `src/core/mobi_converter.py` 实现，**无需用户安装 calibre**，产出 EPUB
>   （MOBI7/KF8/AZW3）或 PDF（Print Replica），再交给既有 `EpubRenderer` /
>   `PdfRenderer`。DRM 文件显式抛出 `MobiDrmError`（见 `docs/MOBI_AZW3_SUPPORT_PLAN.md`）。
> - **外部回退**：仅当 `mobi` 库不可用或内嵌转换失败时，回退到系统已安装的
>   calibre `ebook-convert` 命令行（仍仅产出 EPUB）。
>   `Converter.is_calibre_available()` 检测可用性。
> - **许可证影响**：因 `mobi` 为 GPL-3.0-only，本项目整体采用 **GPL-3.0**（见 LICENSE）。
> - **异步化**：`MainWindow._load_book` 通过 `BookLoaderWorker`（QThread）在后台执行
>   `open_book()`（含可能的 MOBI 转换），避免大书转换阻塞 UI（缺陷 D-3）。

### 4.6 打包产物验证清单

- [ ] `OmniReader.exe` 存在于输出目录
- [ ] `python313.dll` 存在于输出目录
- [ ] `PyQt6/` 目录存在且包含 Qt 库
- [ ] 复制整个输出目录到新路径后可正常运行
- [ ] 在 Program Files 下运行时路径自动降级
- [ ] 150% DPI 缩放下渲染清晰

### 4.7 运行环境要求

| 项 | 要求 |
|----|------|
| 操作系统 | Windows 10（1903+）/ Windows 11，64 位 |
| Python | 3.13（开发）；打包后无需 Python 运行时 |
| 内存 | 建议 ≥ 4GB（图片缓存上限 100MB） |
| 磁盘 | 安装目录 ~60MB + userdata（随书籍增长） |
| 外部工具 | calibre（可选，仅 MOBI/AZW3 转换需要） |

---

## 5. 全局约定

以下为跨模块/跨层的架构级约定，详细常量与接口定义见 TDD。

### 5.1 存储约定

- 每本书一个 JSON 文件：`userdata/books/{file_hash[:16]}.json`（`book_id` = SHA-256 前 16 位）
- 裁边缓存独立落盘：`userdata/cache/pdf/{file_hash}_crop.json`，不经 ProgressStore
- JSON 写入采用**原子写入**（临时文件 + rename），防崩溃丢数据（详见 TDD §6.3）
- 所有时间戳使用 **ISO 8601 UTC** 格式

### 5.2 信号/事件命名规范

| 规范 | 示例 |
|------|------|
| 业务信号：动词过去时 | `book_opened`, `crop_completed`, `search_completed` |
| UI 信号：动词原形 | `navigate_to`, `jump_to_page`, `toggle_panel` |
| 数据变更信号：名词 + 变更 | `annotation_added`, `bookmark_removed`, `progress_saved` |

### 5.3 便携路径原则

- 所有路径基于 `get_app_dir()` 计算，确保整个目录可拷贝迁移
- 绝不使用 `os.path.expanduser("~")`、`APPDATA`、注册表 API
- 不可写时按 §4.2 优先级自动降级

### 5.4 渲染器接口约定

所有渲染器实现 `BaseRenderer` 统一接口（`load` / `get_page_count` / `render_page` / `get_toc` / `get_page_text` / `jump_to_position` / `close`），ReaderView 据此多态调用。完整接口定义与类图见 TDD §3.1、§4.1。

---

## 6. 历史决策记录

以下为设计阶段曾待明确的事项及其最终决策（均已确认）：

| # | 事项 | 最终决策 |
|---|------|---------|
| 1 | PDF 裁边策略：全书统一 vs 逐页独立？ | 两种模式均支持，**默认逐页独立裁边**（`CROP_MODE_PER_PAGE`，最大化利用每页空间）；提供全书统一切换（取内容区域**并集**，最保守）。算法见 TDD §8.1、§4.2.2 |
| 2 | Calibre 分发方式：内嵌 vs 外部？ | **外部依赖**，不内嵌（体积过大）；系统已装 calibre 时转换可用，否则保留原格式并提示 |
| 3 | EPUB 是否支持 CSS？ | 支持基础 CSS（字体、颜色、边距），忽略复杂布局样式；通过 `!important` 注入字体 CSS |
| 4 | 移动书籍文件后批注是否保留？ | 以文件 SHA-256 哈希为主键（`book_id`），文件内容不变则批注保留 |
| 5 | 大文件裁边是否需进度条？ | 后台线程计算裁边，先显示未裁边版本；裁边完成后 `crop_completed` 触发重布局 |
| 6 | TXT 编码检测是否支持 GBK 等？ | 是，chardet 自动检测 + 多编码回退链（utf-8/gbk/gb2312/gb18030/big5/latin-1） |
| 7 | 是否支持拖放打开？ | 是，支持拖放文件到窗口直接打开 |
| 8 | PyQt6 vs PySide6？ | 选 PyQt6（社区更活跃，文档更丰富） |

> 已知技术债务与未来优化方向（TD/OP 编号）详见 TDD §10.1、§10.2；代码与需求一致性分析（INC-01 ~ INC-14）详见 TDD §10.4。

---

*文档结束。架构师高见远。*
