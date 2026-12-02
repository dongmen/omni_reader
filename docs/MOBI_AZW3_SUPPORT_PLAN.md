# OmniReader Lite — MOBI / AZW3 支持实现方案

> 版本 v1.0 | 日期 2026-09-01 | 状态 **已实施（feature-annotation 分支）** | 负责 架构师

---

## 实施记录（2026-09-01）

**用户决策（§7）**：① 接受许可证 MIT → **GPL-3.0**；② 书源**无 DRM**；③ 以 PDF/EPUB 为主，MOBI/AZW3 偶尔使用。

**落地内容**：
- 新增 `src/core/mobi_converter.py`：PDB/MOBI 头探测（类型/DRM/编码/EXTH 元数据）、`mobi` 库解包、MOBI7 → EPUB 打包（media-type 改写）、文件哈希缓存。
- 重构 `src/core/converter.py`：分层 `convert_mobi_to_readable()`（内嵌 mobi 库优先，回退 calibre）。
- 改造 `src/core/book_manager.py`：`open_book` 接入新转换器并传播真实错误（修 **D-4**）；`_extract_mobi_metadata` 读 EXTH（修 **D-1**）；缓存在 `mobi_converter` 内按文件哈希（修 **D-2**）。
- 改造 `src/ui/main_window.py`：`BookLoaderWorker`（QThread）后台执行 `open_book`，转换不阻塞 UI（修 **D-3**）。
- 新增 `tests/test_mobi_support.py`（13 项，全部通过，含真实样本端到端）。
- `LICENSE` 改 GPL-3.0；`requirements.txt` 加 `mobi==0.4.1` + `standard-imghdr`；`build.spec` 用 `collect_all('mobi')` 收集。

**验证**：真实样本（肖星.mobi / 147.azw3）均成功转为 EPUB，书名/作者/出版商正确；缓存命中后亚秒级。DRM 文件显式报错。

---

## 0. 结论先行

**推荐方案 B：内嵌 `mobi` 库（PyPI）替换 calibre 外部依赖**，保持现有「转换 → EPUB → `EpubRenderer`」架构。

- ✅ 用户**零安装**、开箱即用，彻底去掉「请安装 calibre」提示
- ✅ 代码量小（约 300–500 行胶水 + 测试）
- ✅ 产出 EPUB 后**自动复用全部既有阅读能力**（精确前进、底部半行遮罩、批注、搜索、主题）
- ⚠️ **唯一代价：项目许可证须由 MIT 改为 GPL-3.0**（详见 §3，需你决策）

若不接受 GPL 传染 → 退选**方案 A（保留 calibre + 体验优化）**。

---

## 1. 现状澄清（重要：并非完全不支持）

调研前先纠正一个认知偏差——当前代码**已经具备 MOBI/AZW3 的通路**：

| 环节 | 现状 |
|------|------|
| 格式识别 | `.mobi` / `.azw3` / `.azw` **已在** `constants.SUPPORTED_FORMATS` |
| 打开流程 | `book_manager.open_book()` 检测到 mobi/azw3 → 若 calibre 可用则 `convert_to_epub()` → 转 EPUB |
| 渲染 | 转换成功后走 `EpubRenderer`（与 EPUB 完全一致，含精确前进、遮罩、批注） |
| 未装 calibre | 保留原格式 → `reader_view._show_unsupported_format()` 提示安装 calibre |

**所以「添加支持」的实质是：去掉对外部 calibre 的依赖**，而非从零实现阅读能力。

同时实测发现 4 个既存缺陷（无论选哪个方案都建议一并修）：

| # | 缺陷 | 位置 | 影响 |
|---|------|------|------|
| D-1 | 元数据占位：`_extract_mobi_metadata()` 仅返回文件名，作者为空 | `book_manager.py:183` | 即使转换成功，书库仍显示文件名、作者空白 |
| D-2 | 缓存键冲突：用 `{stem}_converted.epub` | `converter.py:81` | **同名不同书会读到错误的缓存内容** |
| D-3 | 转换阻塞 UI：`subprocess.run(timeout=120)` 同步调用 | `converter.py:89` | 大书转换时界面假死最长 120 秒 |
| D-4 | 转换失败静默：`except Exception: pass` | `book_manager.py:226` | 失败后仅显示「不支持」，无原因提示 |

---

## 2. 开源方案调研结果

| 方案 | 项目 | 许可证 | 产出 | Python 3.13 | 维护状态 |
|------|------|--------|------|-------------|----------|
| **B** | **`mobi`（iscc/mobi，PyPI）** | **GPL-3.0-only** | **epub / html / pdf** | ⚠️ CI 仅测到 3.11，**待实测** | ✅ 0.4.1 / 2025-09 |
| B' | KindleUnpack（kevinhendricks） | GPL-3.0 | 同上（B 的上游） | ⚠️ | ✅ 活跃 |
| C | libmobi（C 库） | LGPL-3.0-or-later | RAWML(html/css/资源) | 需 ctypes + 编译 dll | ✅ 0.12 |
| D | mobi-python（PyPI） | **MIT** | 仅记录/元数据 | 未声明 | ❌ 2019 停更、alpha、**不支持 KF8** |
| A | calibre `ebook-convert` | GPLv3（外部进程） | EPUB | ✅ | ✅ 活跃 |
| — | 自研解析器 | MIT | 自定 | ✅ | 需自维护 |

### 2.1 `mobi` 库关键特性（方案 B 依据）

```python
import mobi
tempdir, filepath = mobi.extract("book.mobi")
# filepath 依 mobi 类型返回 epub / html / pdf
```

| 源文件类型 | 产出 | 处置方式 |
|-----------|------|---------|
| **AZW3 / KF8**、含 KF8 的组合 MOBI | **epub** | 直接交给 `EpubRenderer` ✅ |
| **MOBI7**（老格式） | **html** | 需轻量 HTML→EPUB 打包，或直接渲染 HTML |
| **Print Replica**（azw4） | **pdf** | 交给既有 `PdfRenderer` ✅ |

### 2.2 已排除的方案及依据

- **PyMuPDF 原生读 MOBI — ❌ 已实测否决**
  项目已装 PyMuPDF 1.27.2.3，其 `config.h` 中 `FZ_ENABLE_MOBI 1` 已编译启用，实测 `fitz.open()` **能识别 MOBI**（`format='MOBI'`、`is_reflowable=True`、page_count 正常）。
  但**对照测试发现致命问题**：用真实参考 EPUB（289 页）以同样方式调用 `page.get_text()` **同样返回空字符串**——这是 PyMuPDF 对 reflowable 文档的通用行为，并非 MOBI 不支持。
  加之该路径会走 **PDF 渲染模型**（分页、固定版式），与现有 EPUB 流式阅读（QTextBrowser、可变字体、连续滚动、精确前进、底部遮罩）**体验割裂**。
  → 需额外大量工作且体验倒退，**不推荐**。
- **libmobi（LGPL）**：许可证更友好，但是 C 库，需编译 Windows dll；本环境**无 C/C++ 编译工具链**（既有约束），且 PyInstaller 打包复杂度显著上升。→ 成本高。
- **mobi-python（MIT）**：许可证最理想，但 2019 年后停更、alpha 质量、**明确不支持 KF8/AZW3**，无法覆盖主力格式。→ 不可用。
- **自研**：需实现 PDB/MOBI/EXTH 头解析、**HUFF-CDIC 哈夫曼解压**、KF8(RESC/FDST) 重建、图片与 TOC 提取，估计 1500–3000 行 + 大量兼容性测试。→ 投入产出比远低于方案 B。

---

## 3. ⚠️ 许可证影响（需你决策，最关键）

项目原为 **MIT**（`LICENSE`，Copyright 2026 dongmen），引入 `mobi` 后已改为 **GPL-3.0**。

| 方案 | 对本项目许可证的影响 |
|------|---------------------|
| **B / B'（内嵌 GPL-3.0）** | **整个项目须改为 GPL-3.0**。你是唯一版权人，有权自行重新许可。内部自用无影响；**对外分发则须开源全部源码** |
| C（libmobi LGPL 动态链接） | 主程序可保持 MIT（需：允许用户替换该库、提供库源码、不限制逆向调试） |
| A（外部 calibre，现状） | 主程序保持 MIT。属 GPL 允许的 "arms length / mere aggregation"（不链接、不内嵌，仅调用用户自行安装的独立程序） |
| E（自打包 GPL 转换器子进程） | 主程序可主张保持 MIT，但**你主动分发了 GPL 程序**，法律上比 A 更接近灰色地带；仍须提供该 GPL 程序源码 |

> 补充：calibre 作者 Kovid Goyal 在 MobileRead 明确表述——即便仅通过命令行调用，若两者被呈现为"一个程序"，GPL 仍适用；"arms length" 才安全。

---

## 4. 硬限制（所有方案共有，先确认你的需求边界）

1. **DRM 完全不支持**。Amazon 购买的大多数 Kindle 电子书带 DRM；`mobi`、KindleUnpack、calibre 均**只能处理无 DRM 文件**，且不存在合法通用去 DRM 方案。
   → **若你的书源主要是 Amazon 购买的带 DRM 书籍，本需求无法实现**，需先确认。
2. **MOBI7 只解出 HTML**，不是结构化 EPUB，目录/章节切分质量弱于 AZW3。
3. **Print Replica（azw4）** 解出 PDF，按扫描版/图片型 PDF 处理（不享受 EPUB 的重排能力）。

---

## 5. 推荐方案 B 的实现设计

### 5.1 分层策略（关键：保持「转 EPUB + EpubRenderer」架构）

```
用户打开 .mobi/.azw3
        │
        ▼
MobiConverter（新增，替代 converter.py 的 calibre 路径）
   ├─ 1. 读 PDB/MOBI 头 → 判断类型（MOBI7 / KF8 / PrintReplica）+ 是否 DRM
   ├─ 2. mobi.extract() → 得到 epub / html / pdf
   ├─ 3. 若为 html → 轻量打包为标准 EPUB（复用 ebooklib）
   ├─ 4. 产出统一缓存为 EPUB（缓存键 = 文件 hash，修 D-2）
   └─ 5. 若检测到 DRM → 抛出明确错误（而非静默失败，修 D-4）
        │
        ▼
EpubRenderer（既有，零改动）
   └─ 自动获得：精确前进、底部半行遮罩、批注、搜索、主题、字体设置
```

### 5.2 改动清单

| 文件 | 改动 | 工作量 |
|------|------|--------|
| 新增 `src/core/mobi_converter.py` | `mobi` 封装：类型探测、DRM 检测、extract、html→epub 打包、hash 缓存 | 中 |
| 改 `src/core/converter.py` | 改为**分层**：优先内嵌 `mobi`；失败/未安装时回退 calibre（可选保留） | 小 |
| 改 `src/core/book_manager.py` | `_extract_mobi_metadata()` 读 EXTH（书名/作者/语言/出版商），修 D-1；调用新转换器 | 中 |
| 改 `src/ui/main_window.py` 或加载流程 | 转换异步化（QThread）+ 进度提示，修 D-3 | 中 |
| 新增 `tests/test_mobi_support.py` | 类型探测、DRM 检测、三种产出、缓存键、元数据、回归 | 中 |
| `requirements.txt` / `build.spec` | 新增 `mobi` 依赖；PyInstaller 收集隐式导入 | 小 |
| `LICENSE` + 文档 | 若采纳 GPL 则改许可证；同步 PRD/TDD/ARCHITECTURE/QA_REPORT | 小 |

### 5.3 目录（TOC）处理
- KF8/AZW3：`mobi` 产出的 EPUB 通常自带 NCX/OPF → `EpubRenderer.get_toc()` 直接可用
- MOBI7：需从 `indx` 记录或 HTML 标题（h1-h3）重建，作为降级路径

---

## 6. 建议的实施顺序（含 PoC 门禁）

| 步骤 | 内容 | 门禁 |
|------|------|------|
| **S1 PoC（必做，先于全部开发）** | 在 Python 3.13 venv 安装 `mobi`，用真实样本验证：① 能否安装 ② KF8/AZW3 是否产出可用 EPUB ③ MOBI7 产出 HTML 质量 ④ DRM 文件的报错行为 | **3.13 兼容性不过 → 回退方案 A** |
| S2 | 修 D-1~D-4（与许可证无关，纯收益） | 测试通过 |
| S3 | 实现 `mobi_converter.py` + 单元/集成测试 | 测试通过 |
| S4 | 异步化 + 进度 UI | 大书不卡顿 |
| S5 | 文档同步 + 重打包 exe | — |

> **S1 需要你提供 1–2 个真实样本**（建议一个 AZW3、一个老 MOBI，且为**无 DRM** 文件）；目前机器上未找到任何 `.mobi/.azw3` 样本。

---

## 7. 需你决策的 3 个问题

1. **许可证**：能否接受项目由 **MIT → GPL-3.0**，以换取用户零安装？（不接受则走方案 A）
2. **DRM**：待阅读的 MOBI/AZW3 是否为**无 DRM** 文件？（若多为 Amazon 购买的正版书，本需求无解）
3. **主力格式**：主要是 **AZW3/KF8**（产出 EPUB，体验最好）还是**老 MOBI**（产出 HTML，需额外打包、目录质量较弱）？

---

## 附录：本次调研的实测记录

| 验证项 | 结果 |
|--------|------|
| 项目 PyMuPDF 版本 | 1.27.2.3（非最新 1.28.0），`FZ_ENABLE_MOBI = 1` 已编译 |
| PyMuPDF 打开构造的 MOBI | ✅ 成功，`format='MOBI'`、`is_reflowable=True`、page_count=1 |
| PyMuPDF 提取 MOBI 文本 | ❌ 空（0 字符），TOC 0 条 |
| **对照：PyMuPDF 提取真实 EPUB 文本** | ❌ **同样为空**（289 页参考书）→ 属 PyMuPDF 对 reflowable 文档的通用行为 |
| `mobi` 库版本/许可证/维护 | 0.4.1（2025-09-14）/ **GPL-3.0-only** / `requires-python>=3.9`，CI 仅覆盖到 3.11 |
| libmobi 许可证 | LGPL-3.0-or-later（C 库，需编译；本环境无 C 工具链） |
| mobi-python 许可证/状态 | MIT，但 2019 停更、alpha、不支持 KF8 |
