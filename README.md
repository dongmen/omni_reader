# OmniReader Lite

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![PyQt6](https://img.shields.io/badge/PyQt6-6.7.1-41CD52?logo=qt&logoColor=white)](https://pypi.org/project/PyQt6/)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D4?logo=windows&logoColor=white)](#环境要求)
[![Tests](https://img.shields.io/badge/tests-515%20passed-brightgreen)](#测试)

> 版本 v1.3-dev | 更新 2026-12-02 | 状态 开发中

全能极简阅读器——一款基于 PyQt6 的 Windows 桌面电子书阅读器，支持 EPUB / PDF / MOBI / AZW3 / TXT / Markdown 六种格式，便携绿色、免安装、不写注册表。

---

## 目录

1. [项目简介](#项目简介)
2. [核心特性](#核心特性)
3. [技术栈](#技术栈)
4. [目录结构](#目录结构)
5. [环境要求](#环境要求)
6. [安装与运行](#安装与运行)
7. [打包便携 exe](#打包便携-exe)
8. [测试](#测试)
9. [数据与配置位置](#数据与配置位置)
10. [主题](#主题)
11. [已知限制](#已知限制)
12. [文档索引](#文档索引)
13. [许可证](#许可证)

---

## 项目简介

OmniReader Lite 是一款面向重度阅读者的桌面电子书阅读器。核心设计目标：

- **零干扰阅读**：PDF 自动裁边排版 + 连续翻页，无需手动缩放。
- **随取随用**：绿色便携 exe，全部数据存于程序目录，U 盘即插即读。
- **轻量而完整**：书签、批注、高亮划线、搜索定位一体化。
- **全格式一致体验**：所有格式共享同一套整行翻页交互逻辑，底部半行以遮罩隐藏，无重叠、不丢内容。

---

## 核心特性

| 特性 | 说明 |
|------|------|
| 多格式支持 | EPUB / PDF / MOBI / AZW3 / TXT / Markdown 六种格式；MOBI/AZW3 由内嵌 `mobi` 库直接转 EPUB（无需外部工具），失败时回退系统 Calibre |
| PDF 智能裁边 | 自动检测页面白边并裁剪，内容区域填满阅读窗口；支持逐页独立裁边（默认）与全书统一裁边两种模式；边缘孤立噪点自动过滤 |
| PDF 连续翻页 | 裁边后上下页垂直连续排列、顶格对齐，页间 4px 灰色分隔线，支持连续滚动浏览 |
| 整行翻页 | 所有格式按“完整行”翻页：底部未完整显示的半行以遮罩隐藏，翻页从被遮行行顶接续；无重叠、不丢内容 |
| 扫描版 PDF 兼容 | 无可提取文字行的扫描版 PDF 采用连续跨页滚动 + 估算行高底部遮罩，不截断于页底 |
| 扫描件文字加深 | 针对“纸发灰、墨发浅”的扫描/复印 PDF，逐页自适应 2%/98% 分位色阶拉伸；强度 0–100% 可调，正常文字页与彩色页自动跳过，默认关闭 |
| 阅读进度记忆 | 每本书记录最后阅读位置，下次打开自动跳转 |
| 书签 / 批注 / 高亮 | 选中文字后可添加高亮（黄/蓝/绿/红四色）、划线、批注文字，持久化存储并支持导出 |
| 导航栏 | 侧边栏含书籍目录树与书签列表两个 Tab |
| 侧栏全文搜索 | 后台线程搜索，列出所有匹配位置 + 上下文，点击跳转 |
| 自定义字体与字号 | 支持系统字体或导入 .ttf/.otf 字体文件；字号滑块 10–36pt，点击即跳 |
| 三种主题 | 浅色（light）/ 深色（dark）/ 护眼（sepia），画布与遮罩均跟随主题 |
| 阅读历史 | 最近打开的书籍列表，最多 10 条，一键重新打开 |
| 便携绿色运行 | 不写注册表，所有数据存于程序目录，复制到新路径即可运行 |
| HiDPI 清晰渲染 | 支持 devicePixelRatio 感知渲染 + 1.5x 超采样，高分辨率下文字锐利 |
| 单实例运行 | 命名互斥锁确保只有一个应用实例运行 |

---

## 技术栈

| 组件 | 版本 | 用途 |
|------|------|------|
| Python | 3.13 | 运行时 |
| PyQt6 | 6.7.1 | UI 框架 |
| PyQt6-Qt6 | 6.7.1 | Qt6 运行时 |
| PyQt6-sip | 13.8.0 | PyQt6 SIP 绑定 |
| pymupdf | >=1.25.0 | PDF 解析与渲染（fitz） |
| ebooklib | 0.18 | EPUB 解析 |
| beautifulsoup4 | 4.12.3 | EPUB HTML 解析 |
| lxml | 5.2.2 | XML/HTML 处理 |
| numpy | 1.26.4 | 裁边算法位图分析、色阶统计 |
| Pillow | 10.4.0 | 图像处理辅助 |
| chardet | 5.2.0 | TXT 编码自动检测 |
| mobi | 0.4.1 | MOBI/AZW3 解包为 EPUB（GPL-3.0-only） |
| mistune / Pygments | >=3.0 / >=2.0 | Markdown 渲染与代码高亮 |
| PyInstaller | 6.9.0 | 打包为便携 exe |

完整依赖见 [`omni_reader/requirements.txt`](omni_reader/requirements.txt)。

---

## 目录结构

```
仓库根
├── docs/                            # 设计/测试文档（PRD、TDD、架构、QA、标注设计）
├── run_limited.py                   # 受限运行器（降优先级 + 分批，防 OOM/假死）
├── CHANGELOG.md
├── LICENSE                          # GPL-3.0
└── omni_reader/
    ├── main.py                      # 应用入口（单实例互斥锁、HiDPI、全局异常捕获）
    ├── requirements.txt
    ├── build.spec                   # PyInstaller 打包配置
    ├── build.bat / start.bat        # 打包 / 启动脚本
    ├── assets/icon.ico
    ├── tools/gen_icon.py
    ├── src/
    │   ├── constants.py             # 全局常量（路径、默认值、阈值）
    │   ├── core/                    # 控制器层
    │   │   ├── book_manager.py      # 打开/格式识别/元数据
    │   │   ├── converter.py         # MOBI/AZW3 → EPUB（内嵌优先，calibre 回退）
    │   │   ├── mobi_converter.py    # 内嵌 mobi 解包与 EPUB 收敛
    │   │   ├── progress_store.py    # 阅读进度
    │   │   ├── annotation_store.py  # 书签/高亮/划线/批注存储
    │   │   ├── annotation_exporter.py
    │   │   ├── history_store.py     # 阅读历史
    │   │   ├── search_engine.py     # 全文搜索
    │   │   ├── pdf_text_extractor.py # PDF 文字流式抽取（P0）+ 扫描页 OCR 分流（P2）
    │   │   └── pdf_ocr.py           # 内置 Tesseract 引擎挂载点（P2，懒加载）
    │   ├── renderers/               # 渲染层
    │   │   ├── base_renderer.py
    │   │   ├── pdf_renderer.py      # PDF 渲染 + 逐页裁边 + 行表
    │   │   ├── pdf_enhance.py       # 扫描件自适应色阶加深
    │   │   ├── pdf_reflow_renderer.py # PDF 文字流式重排（P0/P1/P2，全文管线）
    │   │   ├── epub_renderer.py
    │   │   ├── markdown_renderer.py
    │   │   └── txt_renderer.py
    │   ├── ui/                      # 视图层
    │   │   ├── main_window.py
    │   │   ├── reader_view.py       # 连续滚动 + 整行翻页 + 底部半行遮罩
    │   │   ├── annotation_toolbar.py
    │   │   ├── annotation_overlay.py
    │   │   ├── annotation_panel.py
    │   │   ├── text_annotation_layer.py
    │   │   ├── nav_panel.py / search_panel.py
    │   │   ├── settings_dialog.py
    │   │   └── styles.py
    │   └── utils/
    │       ├── path_utils.py / crypto_utils.py / image_cache.py
    ├── vendor/
    │   └── tesseract/               # 内置 OCR 运行时（4.1.1，38MB：exe + 19 DLL + 4 语言包）
    ├── tests/                       # 28 个测试文件 / 515 项用例
    └── userdata/                    # 运行时数据（.gitignore 排除，不入库）
```

---

## 环境要求

| 项 | 要求 |
|----|------|
| 操作系统 | Windows 10（1903+）/ Windows 11，64 位 |
| Python | 3.13（开发环境）；打包后无需 Python 运行时 |
| 内存 | 建议 ≥ 4 GB（图片缓存上限 100 MB） |
| 磁盘 | 安装目录 ~60 MB + userdata（随书籍增长） |
| 外部工具 | [Calibre](https://calibre-ebook.com/)（可选；仅内嵌转换失败时回退） |

---

## 安装与运行

### 从源码运行

```bash
cd omni_reader

# 创建虚拟环境
python -m venv venv

# 安装依赖
venv\Scripts\pip install -r requirements.txt

# 启动应用
venv\Scripts\python main.py
```

也可直接双击 `start.bat` 启动（需先完成依赖安装）。

### 从打包版本运行

下载打包好的 `OmniReader` 目录，双击 `OmniReader.exe` 即可运行，无需安装 Python 或任何依赖。

---

## 打包便携 exe

使用 PyInstaller（onedir 目录模式）打包：

```bash
cd omni_reader
venv\Scripts\pyinstaller build.spec --noconfirm
```

也可直接运行打包脚本：

```bash
build.bat
```

**打包产物**：

```
omni_reader/dist/OmniReader/
├── OmniReader.exe          # 主程序
├── python313.dll           # Python 运行时
├── PyQt6/                  # Qt6 库
└── ...                     # 其他依赖文件
```

> **注意**：产物目录名为 `OmniReader`（非 `OmniReaderLite`）。整个目录可拷贝到任意路径运行，免安装。

打包配置要点：
- EXE 名称：`OmniReader`
- 输出模式：`COLLECT`（目录模式，便携版）
- UPX 压缩：启用
- 控制台窗口：关闭（生产模式，错误通过 MessageBox 捕获）
- 图标：`assets/icon.ico`

---

## 测试

```bash
cd omni_reader

# 设置离屏渲染（无 GUI 环境下运行测试）
set QT_QPA_PLATFORM=offscreen

# 运行全部测试
venv\Scripts\python -m pytest tests/
```

**当前测试状态**（2026-12-18 实测）：**28 个测试文件、515 项用例全部通过**。

覆盖重点：翻页一致性（整行翻页 / 半行遮罩 / 混合 PDF）、逐页裁边与噪点过滤、EPUB 图片管线、MOBI/AZW3 转换、Markdown 渲染、标注存储与导出、扫描件文字加深、PDF 文字流式重排（P0 文字层 / P1 插图混排 / P2 扫描页内置 Tesseract OCR）。

> 全量回归建议用 `run_limited.py` 分批执行，降低低内存机器上的峰值占用：
>
> ```bash
> # 在仓库根目录执行；--batch 8 表示每 8 个用例起一个子进程，批间由系统回收内存
> python run_limited.py --batch 8 omni_reader/venv/Scripts/python.exe -m pytest omni_reader/tests -q
> ```

---

## 数据与配置位置

OmniReader Lite 采用便携优先策略，所有数据存于 `userdata/` 目录：

```
userdata/
├── books/{book_id}.json             # 单本书进度/书签/批注（book_id = SHA-256 前 16 位）
├── cache/pdf/{file_hash}_crop.json  # PDF 裁边缓存（独立落盘）
├── cache/{name}_converted.epub      # MOBI/AZW3 转换缓存（按文件哈希命名）
└── history.json                     # 阅读历史
```

**路径选择优先级**（自动降级）：

| 优先级 | 路径 | 条件 |
|--------|------|------|
| 1（首选） | `{exe所在目录}/userdata/` | 应用目录可写（便携模式） |
| 2 | `%LOCALAPPDATA%\OmniReader Lite\userdata\` | 应用目录不可写时回退 |
| 3 | `{HOME}/.omni_reader/userdata/` | 无 LOCALAPPDATA 环境变量时回退 |
| 4 | `%TEMP%\OmniReader Lite\userdata\` | 最终兜底 |

> 不写注册表，不使用 `APPDATA`。所有路径基于 `get_app_dir()` 计算，确保整个目录可拷贝迁移。

---

## 主题

支持三种配色主题，在设置对话框中切换后立即生效：

| 主题 | 标识 | 说明 |
|------|------|------|
| 浅色 | `light` | 默认主题，白色背景 |
| 深色 | `dark` | 夜间阅读，深色背景 |
| 护眼 | `sepia` | 暖黄色调，长时间阅读护眼 |

主题一致性保证：
- **PDF 画布**（QGraphicsView）背景跟随主题。
- **文本区**（QTextBrowser）背景跟随主题。
- **底部半行遮罩**颜色取当前主题背景色：
  - PDF 模式遮罩使用画布背景色（`get_reader_background_color(theme, for_text=False)`）。
  - EPUB/TXT 模式遮罩使用文本区背景色（`get_reader_background_color(theme, for_text=True)`）。
- 深色/护眼模式下无色差 bar，遮罩与背景无缝融合。

---

## 已知限制

- **PDF 文字不可选择/复制**：PDF 模式使用画布（QGraphicsView）位图渲染，当前不支持选择/复制文字。
- **扫描版 PDF 无法按文字行精确翻页**：无可提取文字行的扫描版 PDF 采用连续跨页滚动 + 估算行高底部遮罩，不截断于页底，但无法像文字版 PDF 那样精确对齐到文字行行顶。
- **多栏 PDF 行序可能不完美**：文字行按 PyMuPDF 提取顺序构建行表，多栏排版下阅读顺序可能与视觉阅读顺序存在偏差。
- **MOBI/AZW3 不支持 DRM**：内嵌 `mobi` 库无法解密带 DRM 的 Kindle 书（检测到即明确报错）；极少数转换失败的情况回退系统 [Calibre](https://calibre-ebook.com/)，未安装时提示用户。
- **仅面向 Windows**：便携打包与路径策略以 Windows 为主，其他平台未做验证。

---

## 文档索引

| 文档 | 说明 |
|------|------|
| [docs/PRD.md](docs/PRD.md) | 产品需求文档（功能需求池、非功能需求、UI 交互设计、需求追溯矩阵） |
| [docs/TDD.md](docs/TDD.md) | 技术设计文档（模块设计、类图、时序图、关键算法、一致性分析、缺陷台账） |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 系统架构总览（分层结构、数据流、部署与运行环境） |
| [docs/QA_REPORT.md](docs/QA_REPORT.md) | QA 测试报告 |
| [docs/annotation_design.md](docs/annotation_design.md) | 标注（划线/高亮/批注/笔记）增量设计 |
| [docs/MOBI_AZW3_SUPPORT_PLAN.md](docs/MOBI_AZW3_SUPPORT_PLAN.md) | MOBI/AZW3 内嵌转换方案 |
| [CHANGELOG.md](CHANGELOG.md) | 版本变更记录 |

---

## 许可证

本项目采用 **GPL-3.0**，详见 [LICENSE](LICENSE)。

```
OmniReader Lite
Copyright (C) 2026 dongmen
```

采用 GPL 的原因是 MOBI/AZW3 转换依赖 [`mobi`](https://pypi.org/project/mobi/)（GPL-3.0-only），
整体因此需以同一许可证分发。

---

*OmniReader Lite — 全能极简阅读器。*
