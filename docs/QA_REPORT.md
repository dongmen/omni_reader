# OmniReader Lite — QA 测试报告

> 版本 v1.6 | 更新 2026-08-31 | 状态 发布 | 负责 QA 工程师

## 目录
- [1. 测试总览](#1-测试总览)
- [2. 运行环境与命令](#2-运行环境与命令)
- [3. 测试文件与用例分布](#3-测试文件与用例分布)
- [4. 详细测试结果](#4-详细测试结果)
- [5. 已知问题](#5-已知问题)
- [6. 数据隔离验证](#6-数据隔离验证)
- [7. 代码质量检查](#7-代码质量检查)
- [8. 测试覆盖率估算](#8-测试覆盖率估算)
- [9. 交叉引用](#9-交叉引用)

---

## 1. 测试总览

| 测试类别 | 测试数 | 通过 | 失败 | 状态 |
|---------|-------|------|------|------|
| 基础单元测试（`test_omni_reader.py`） | 93 | 93 | 0 | PASS |
| 翻页一致性回归（`test_page_turn_consistency.py`） | 101 | 101 | 0 | PASS |
| 标注功能 UI（`test_annotation_ui.py`） | 18 | 18 | 0 | PASS |
| 标注文本/渲染（`test_annotation_text.py`） | 18 | 18 | 0 | PASS |
| 标注导出（`test_annotation_exporter.py`） | 18 | 18 | 0 | PASS |
| 标注存储（`test_annotation_store.py`） | 10 | 10 | 0 | PASS |
| 工具条溢出（`test_toolbar_overflow.py`） | 5 | 5 | 0 | PASS |
| 标注工具条滚动（`test_annotation_toolbar_scroll.py`） | 2 | 2 | 0 | PASS |
| 画布背景主题化（`test_reader_view_theme_background.py`） | 3 | 3 | 0 | PASS |
| PDF 行表懒加载（`test_pdf_lines_lazy.py`） | 2 | 2 | 0 | PASS |
| 扫描版行高检测（`test_scanned_line_detection.py`） | 11 | 11 | 0 | PASS |
| EPUB 精确翻页（`test_epub_precise_page_turn.py`） | 27 | 27 | 0 | PASS |
| 混合文档翻页（`test_mixed_pdf_paging.py`，INC-24） | 32 | 32 | 0 | PASS |
| 裁边异常处理（`test_crop_worker_error_handling.py`，INC-25） | 5 | 5 | 0 | PASS |
| settle-snap 取消（`test_settle_snap_cancel.py`，INC-26） | 4 | 4 | 0 | PASS |
| 混合 PDF 底部遮罩（`test_mixed_pdf_mask.py`，INC-18） | 7 | 7 | 0 | PASS |
| 裁边护栏与渲染防护（`test_crop_sanity_and_render_guard.py`，INC-29） | 9 | 9 | 0 | PASS |
| 边缘暗度占比裁边（`test_crop_edge_ink.py`，INC-31） | 8 | 8 | 0 | PASS |
| PDF 文字流式重排（`test_pdf_reflow.py`，P0 MVP） | 9 | 9 | 0 | PASS |
| PDF 重排插图随文混排（`test_pdf_reflow_images.py`，P1） | 6 | 6 | 0 | PASS |
| JPEG2000 图片格式修复（`test_pdf_reflow_image_formats.py`，P1） | 7 | 7 | 0 | PASS |
| 扫描页 OCR 重排框架（`test_pdf_ocr_reflow.py`，P2） | 7 | 7 | 0 | PASS |
| 内置 Tesseract 集成（`test_pdf_ocr_builtin.py`，P2） | 10 | 10 | 0 | PASS |
| **总计** | **515** | **515** | **0** | PASS |

全部 272 项测试通过。2026-08-26 起随标注功能（标注模式 + 双渲染路径 + 标注列表/导出）与竖屏适配（工具条「⋯」溢出折叠、标注工具条内部横向滚动）新增 `test_annotation_ui` / `test_annotation_text` / `test_annotation_exporter` / `test_annotation_store` / `test_toolbar_overflow` / `test_annotation_toolbar_scroll` / `test_pdf_lines_lazy` 共 73 项；另 `test_omni_reader` 与 `test_page_turn_consistency` 各增 4/1 项；全套 263/263 通过。2026-08-21 起新增/扩展用例：A+B 裁边修复新增 `test_compute_page_crop_filters_stray_left_noise` / `test_get_crop_rect_per_page_safety_net` / `test_crop_content_density_constants` 及 QA 补充的 `test_compute_page_crop_threshold_axis_orientation`（4 项，落 `test_omni_reader.py`）；半行修复 (`8c820a9`) 新增 `TestLastLineNotOverHidden` / `TestScannedNextPageSnap`（2 项，落 `test_page_turn_consistency.py`）。2026-08-24 进一步扩展（`1aa4bf5`，真实使用场景）：新增 `TestHalfLineFreeScrollFixes` 4 项——`test_free_scroll_settle_snaps_to_line`（自由滚动停止后 settle-snap 对齐）、`test_snap_scanned_top_anchored_to_page`（扫描版按当前页顶锚定）、`test_mixed_doc_next_page_uses_scanned_path`（混合文档停在扫描页走扫描路径）、`test_free_scroll_settle_text_mode_snaps_up`（文字模式向上 snap）；并调整 `test_next_on_last_page_goes_to_maximum` 落点 1504→1496（`next_page` 按当前页分支后扫描版走页顶网格）。**2026-08-28 扫描版行高修复迭代**：新增 `tests/test_scanned_line_detection.py`（11 项）——自相关基频检测在 dpr=1/2 下对 16/20/24/28pt 场景行距精确反推、估算优先真实行高、`next_page` 首行对齐；并实证发现并修复两个残留缺陷：**INC-16（缓存污染）**——锚定页未渲染时借用他页行高写入锚定页缓存，混合行高文档首行对齐永久错（实证：页0=20/页1=40，页1 渲染后仍返回 20）；**INC-17（谐波/紧排误判）**——自相关取全局最大峰 + 搜索下界过高，紧排场景行高成倍高估（实证：10px/dpr=2 旧实现检测 60，应为 10）。两缺陷均已修复并补回归测试（`test_estimate_cache_not_poisoned_by_other_page` / `test_detect_tight_lines_not_harmonic`）。**2026-08-31 EPUB 精确翻页（INC-19）**：EPUB 的 ←/→ 整页翻动由「整屏滚动 + snap 倒退」改为**精确前进**（`_text_precise_forward_top` / `_text_precise_backward_top`，对齐真实视觉行行顶、单次 `setValue` 不倒退、与上一屏零重叠），消除用户实测的「倒退一行」重叠加；文本底部遮罩同步由均匀行高取模改为按真实视觉行计算（`_text_bottom_partial`）。新增 `tests/test_epub_precise_page_turn.py`（27 项）覆盖精确落点 / 不倒退 / 零重叠 / 无遗漏 / 前进后退可逆 / 遮罩精度 / 取不到行信息回退路径；`test_page_turn_consistency.py` 同步校正为 103 项（含 ←/→ 翻页 + ↑/↓ 逐行路由）。全套现 441/441 通过（2026-09-08 实测，56 批 `run_limited --batch 8`，含 INC-24/25/26/18 修复新增的 48 项）。**2026-09-08 混合 PDF 底部遮罩（INC-18）**：`_update_pdf_line_mask` 分流改按页判定、遮罩至多两段且永不跨越页边界，新增 `tests/test_mixed_pdf_mask.py`（7 项）；变异验证 4 处全部被杀；开发期曾由护栏 `test_last_line_not_over_hidden` 抓住"无 `_page_layouts` 时遮罩误隐藏"回归并即时修复（退化旧文字路径）。独立 QA 复验（2026-09-08）：代码/测试审查、定向复跑、4 处自设变异全杀（partial 语义反转 / 单段次图元不隐藏 / clip 判断反转 / 下页判定取反）、回归抽查 15 项，路由判定 NoOne；复验提出"连续扫描页跨页遮罩可能越界"登记为 INC-28（P3 观察项）。含原历史失败项 `test_epub_renderer_html_safety`（已于 2026-07-31 修复，详见 [§5 已知问题](#5-已知问题)）。独立 QA 变异验证：`TestHalfLineFreeScrollFixes` 4 用例改回旧实现均 FAIL，确认有效拦回归。

**路由判定：NoOne**（翻页一致性与主题化回归全部通过；原 `test_epub_renderer_html_safety` 失败项已修复为测试代码断言与重构后实现一致，非源码 Bug）。

---

## 2. 运行环境与命令

| 项目 | 值 |
|------|-----|
| 操作系统 | Windows 10 |
| Python 版本 | 3.13.14 |
| pytest 版本 | 9.1.1 |
| Qt 渲染平台 | offscreen（`QT_QPA_PLATFORM=offscreen`） |
| 虚拟环境 | `omni_reader/venv`（`venv/Scripts/python.exe`） |

运行命令：
```bash
cd omni_reader && QT_QPA_PLATFORM=offscreen venv/Scripts/python.exe -m pytest tests/ -v
```

---

## 3. 测试文件与用例分布

| 测试文件 | 用例数 | 通过 | 失败 | 说明 |
|---------|-------|------|------|------|
| `tests/test_omni_reader.py` | 93 | 93 | 0 | 基础单元测试：加密、路径、进度、书签、格式识别、图片缓存、PDF 渲染器、搜索引擎、数据隔离、代码质量、Bug 审查、原子写入、样式、转换器、常量、裁边密度阈值/安全网/轴向 |
| `tests/test_page_turn_consistency.py` | 101 | 101 | 0 | 翻页一致性回归：事件过滤器、EPUB/TXT 整行翻页、snap 对齐、PDF 路由（←/→ 翻页 + ↑/↓ 逐行）、扫描版连续滚动、页边界翻页、整行不变量、PDF 行级翻页 + 遮罩、`get_page_line_spans`/方案 A 放宽、末行不 over-hide、扫描版首行对齐、**自由滚动 settle-snap（4 项）** |
| `tests/test_annotation_ui.py` | 18 | 18 | 0 | 标注模式 UI：进入/退出标注模式、工具条显隐、划线/高亮切换、取色、批注增删改、标注列表跳转/删除 |
| `tests/test_annotation_text.py` | 18 | 18 | 0 | EPUB/TXT 逐行高亮/划线渲染、自定义色（黑/黄/蓝/绿/红）生效、与 PDF 共用数据模型 |
| `tests/test_annotation_exporter.py` | 18 | 18 | 0 | 标注导出 Markdown/TXT：含批注文本 + 页码/位置信息、按 Book ID 聚合 |
| `tests/test_annotation_store.py` | 10 | 10 | 0 | 标注存储 CRUD、按 Book ID 索引、JSON 持久化与重载 |
| `tests/test_toolbar_overflow.py` | 5 | 5 | 0 | 顶部工具条「⋯」溢出折叠：窄窗收纳标注模式/列表等、宽窗恢复、固定锚点始终可见、状态保留 |
| `tests/test_annotation_toolbar_scroll.py` | 2 | 2 | 0 | 标注工具条内部横向滚动：极窄窗口下按钮可滚动访问 |
| `tests/test_reader_view_theme_background.py` | 3 | 3 | 0 | INC-12 回归：画布背景跟随主题、与 PDF 遮罩同色、初始默认主题 |
| `tests/test_pdf_lines_lazy.py` | 2 | 2 | 0 | PDF 行表懒加载：按需构建 `_pdf_lines`、缓存命中 |
| `tests/test_scanned_line_detection.py` | 11 | 11 | 0 | 扫描版行高图像反推：自相关基频检测（dpr=1/2、16/20/24/28/紧排10px）、估算优先真实行高、`next_page` 首行对齐、缓存不被他页污染（INC-16/17 回归） |
| `tests/test_epub_precise_page_turn.py` | 27 | 27 | 0 | EPUB 精确翻页（v1.6，INC-19）：←/→ 精确前进（`_text_precise_forward_top`/`_text_precise_backward_top`，对齐真实视觉行行顶、单次 setValue 不倒退、零重叠、无遗漏、前进后退可逆）、底部遮罩按真实视觉行（`_text_bottom_partial`）、取不到行信息回退旧路径 |
| `tests/test_epub_image_resource.py` | 54 | 54 | 0 | EPUB/MOBI 图片管线：按书哈希隔离临时目录、以文档 href 为基准解析相对路径、manifest 全量扫描 `image/*`（含 `EpubCover` 封面）、展开 `<head/>` 注入 `img{max-width:100%}`、真实缓存 EPUB 实证 |
| `tests/test_markdown_renderer.py` | 14 | 14 | 0 | Markdown(.md) 渲染：mistune + Pygments 转 HTML、代码块高亮、复用 EPUB 文本模式管线、TOC 抽取、边界用例 |
| `tests/test_mobi_support.py` | 13 | 13 | 0 | MOBI/AZW3 转换：内嵌 `mobi` 库抽取、calibre 回退、DRM 抛 `MobiDrmError`、SHA-256 前 16 位缓存键、异步加载 |
| `tests/test_epub_large_image_pageturn.py` | 4 | 4 | 0 | 大图（高于视口）翻页：Space/PageDown 逐屏翻看不卡在图顶、回退不贴图顶（INC-19 连带回归） |
| `tests/test_pdf_enhance.py` | 18 | 18 | 0 | 扫描件文字加深：分位色阶 LUT、强度混合、正常/空白/彩色页跳过、Qt 色彩表像素落点、合成褪色 PDF 端到端对比度提升、缓存键与强度夹紧 |
| `tests/test_crop_sanity_and_render_guard.py` | 9 | 9 | 0 | 裁边护栏与渲染防护（INC-29）：右缘竖线页宽度轴裁边归零、正常页裁边不变、纵向裁边不被误伤（下方大段空白页仍裁底）、空 QImage 返回空数组、退化裁边仍整页渲染不超像素上限、渲染像素上限常量、单页渲染异常不中断滚动循环 |
| `tests/test_crop_edge_ink.py` | 8 | 8 | 0 | 边缘暗度占比判据（INC-31）：纸底带左右裁边越过、关闭判据退化旧行为、淡墨 90/150/175/190 正文保留、锚点变异检出、护栏不误清零 |
| `tests/test_pdf_reflow.py` | 9 | 9 | 0 | PDF 文字流式重排（P0 MVP）：文字层探测（有/无）、行级抽取与 HTML 转义、字号标题分级、扫描版提示、全文管线归属、主题重建、目录树与页文本 |
| `tests/test_pdf_reflow_images.py` | 6 | 6 | 0 | PDF 重排插图随文混排（P1）：图片块抽取、图文 y 序、装饰图过滤、P0 无图包装、渲染器写盘/close 清理、主题重建图片路径仍有效 |
| `tests/test_pdf_reflow_image_formats.py` | 7 | 7 | 0 | JPEG2000 格式修复（P1）：jpx 魔数与抽取、写盘 .png 且 QImage 可加载、HTML file:/// 可加载、QTextBrowser 彩色像素对照破图、灰度/Alpha jpx、原生 png/jpeg 不误转 |
| `tests/test_pdf_ocr_reflow.py` | 7 | 7 | 0 | 扫描页 OCR 重排框架（P2）：页级文字层分流、OCR 伪块 schema 与 bbox 映射、整页大图跳过、QThread 分批进度、页级缓存键、低置信度缩略图兜底、fake OCR 端到端 HTML |
| `tests/test_pdf_ocr_builtin.py` | 10 | 10 | 0 | 内置 Tesseract 集成（P2）：default_tesseract_cmd 源码/打包定位、显式 cmd 优先级、TESSDATA_PREFIX 注入与恢复、真实中文 OCR、无引擎降级 |
| **合计** | **515** | **515** | **0** | 28 个测试文件，2026-12-18 实测全通过 |

---

## 4. 详细测试结果

### 4.1 基础单元测试（`test_omni_reader.py`，93 项）

**TestCryptoUtils（7/7 PASS）**
- `compute_file_hash` 返回 16 字符十六进制字符串
- 确定性：相同内容产生相同哈希
- 不同内容产生不同哈希
- 支持 `pathlib.Path` 输入
- 空文件可正确计算
- 大文件分块计算正确
- 不存在的文件抛出 `FileNotFoundError`

**TestPathUtils（7/7 PASS）**
- `get_app_dir()` 返回 `Path` 对象
- 不返回 APPDATA 路径
- 不直接返回用户主目录
- `get_userdata_dir()` 自动创建目录
- `get_books_dir()` 自动创建目录
- `get_cache_dir()` 自动创建目录
- userdata 在 app_dir 下

**TestProgressStore（4/4 PASS）**
- 保存/加载进度数据一致
- 不存在的进度返回 `None`
- 删除后加载返回 `None`
- 保存自动更新时间戳

**TestAnnotationStore（6/6 PASS）**
- 保存/加载书签数据一致
- 删除书签成功
- 保存/加载批注数据一致
- 删除批注成功
- 更新书签覆盖旧值
- 空书签列表返回空

**TestFormatIdentification（9/9 PASS）**
- PDF/EPUB/MOBI/AZW3/AZW/TXT 格式识别正确
- 不支持格式抛出 `ValueError`
- 大小写不敏感
- 无扩展名抛出 `ValueError`

**TestImageCache（7/7 PASS）**
- put + get 返回相同 `QPixmap`
- 不存在的键返回 `None`
- LRU 淘汰策略正确
- `clear` 清空所有缓存
- 重复 put 覆盖旧值
- 空 `QPixmap` 估算大小为 0
- `count` 属性返回正确条目数

**TestPdfRenderer（12/12 PASS）**
- `CropWorker` 类存在
- `PdfRenderer` 类存在
- 裁边方法签名正确
- `compute_global_crop` 空/单/多页正确
- `build_toc_tree` 空/扁平/嵌套正确
- 加载不存在文件不崩溃
- 未加载时 `get_page_count` 返回 0
- `close` 正常执行

**TestSearchEngine（3/3 PASS）**
- `search` 函数可导入
- 空关键词返回空列表
- 纯空格关键词返回空列表

**TestDataIsolation（4/4 PASS）**
- 常量路径在 `APP_DIR` 下
- 无 `APPDATA` 使用
- 无 `winreg` 使用
- 无 `os.path.expanduser` 调用

**TestCodeQuality（4/4 PASS）**
- 无硬编码绝对路径
- 无 `TODO`/`FIXME` 标记
- `progress_store` 有充分异常处理
- `annotation_store` 结构完整

**TestBugInvestigation（8/8 PASS）**
- `pdf_renderer` 缺少 `QObject` 导入 — PASS（已修复）
- `epub_renderer` HTML 安全 — PASS（断言已更新为校验 `re.sub` 正则方案，见 [§5](#5-已知问题)）
- `main_window` 键盘事件完整 — PASS
- `reader_view` 切换逻辑 — PASS
- `nav_panel` 目录树递归 — PASS
- `search_panel` 结果点击 — PASS
- `pdf_crop` 空页处理 — PASS
- `epub_renderer` 空书处理 — PASS

**TestAtomicWrite（2/2 PASS）**
- 原子写入后可正确读取
- 无临时文件残留

**TestStyles（5/5 PASS）**
- 浅色/深色/护眼主题均返回非空样式表
- 无效主题回退到浅色
- 深色主题包含深色背景

**TestConverter（2/2 PASS）**
- `is_calibre_available` 返回布尔值
- 无 calibre 时转换抛出 `RuntimeError`（注：现由 `convert_mobi_to_readable` 统一暴露，内嵌 mobi 库优先，回退 calibre）

**TestMobiSupport（13/13 PASS，新增）**
- 头部探测：非 MOBI、无 DRM、带 DRM（合成字节串）
- MOBI7 → EPUB 打包：media-type `text/html` 改写为 `application/xhtml+xml`，ebooklib 可识别文档项
- 缓存键：按文件哈希缓存，首次未命中、再次命中（缺陷 D-2 修复）
- 元数据提取：真实样本书名/作者正确（缺陷 D-1 修复）
- calibre 回退：mobi 不可用时回退 calibre；两者皆无则 `RuntimeError`
- DRM 显式失败：`convert_mobi` 对带 DRM 文件抛 `MobiDrmError`（缺陷 D-4 一部分）
- 真实样本端到端：`open_book` 对 .mobi / .azw3 均产出可渲染 EPUB 且元数据正确

**TestConstants（5/5 PASS）**
- 支持格式完整
- 字号范围合理
- 高亮颜色格式正确
- 版本号格式正确
- 裁边阈值在合理范围

### 4.2 翻页一致性回归（`test_page_turn_consistency.py`，101 项，全部通过）

详细报告见 [../omni_reader/tests/REPORT_page_turn_consistency.md](../omni_reader/tests/REPORT_page_turn_consistency.md)。

覆盖要点：
- 事件过滤器拦截（12 项）：NAV_KEYS 7 键拦截、非导航键放行、非 KeyPress 放行
- EPUB/TXT 整行翻页（7 项）：forward/backward 步长 = `lines_per_page * line_h`，Home/End 跳顶/底
- `_snap_scroll_to_line` 只向上（6 项）：对齐视觉行顶、不向下推、早退保护
- PDF 翻页路由（6 项）：forward → `next_page()`、backward → `prev_page()`、Home/End → `go_to_page()`
- PDF 扫描版连续滚动步长一致性（4 项）：Space/PageDown/Down 同落点、PageUp/Up 同落点
- PDF 连续翻页零重叠（1 项）：前进 N 步 + 后退 N 步无漂移
- PDF 页边界翻页专项（10 项）：高页连续滚动、跨页接续、首尾页不越界、往返无漂移
- 整行翻页不变量（17 项）：步长行高整数倍、底部无半行、snap 只向上、往返无漂移
- PDF 行级翻页 + 底部半行遮罩（16 项）：行表驱动翻页、遮罩覆盖区间、行表空回退、遮罩隐藏条件、`_rebuild_pdf_lines`、二分查找
- `get_page_line_tops` 单元测试（8 项）：行顶提取、裁边过滤、去重、缓存、空文字、越界
- **自由滚动 settle-snap 扩展（`1aa4bf5`，4 项）**：`test_free_scroll_settle_snaps_to_line`（自由滚动停止后一次性对齐到行网格）、`test_snap_scanned_top_anchored_to_page`（扫描版 snap 按当前页顶锚定，`page_top + (offset - offset%line_h)`）、`test_mixed_doc_next_page_uses_scanned_path`（混合文档停在扫描页时 `next_page` 走扫描版路径）、`test_free_scroll_settle_text_mode_snaps_up`（文字模式向上对齐最近行顶、回退多显示半行）；并将 `test_next_on_last_page_goes_to_maximum` 落点由 1504 调整为 1496（按当前页分支后扫描版走页顶网格）

### 4.3 画布背景主题化（`test_reader_view_theme_background.py`，3 项，全部通过）

- `test_canvas_background_follows_theme_on_set_theme`：切换 light/dark/sepia 主题后画布背景即时更新，不残留 `#808080`
- `test_canvas_background_matches_pdf_mask_color`：画布背景与 PDF 底部半行遮罩取同一套颜色（`for_text=False`）
- `test_canvas_background_initialized_to_default_theme`：构造时画布背景初始化为 light 主题色

### 4.4 标注功能 UI（`test_annotation_ui.py`，18 项，全部通过）

- 进入/退出标注模式：工具栏「标注模式」切换、`ReaderView.set_annotation_mode` 正确显隐标注工具条
- 工具切换：划线/高亮经 `tool_changed` 连接到 `set_annotation_tool`，默认色随工具复位（`ANNOTATION_DEFAULT_COLOR`）
- 取色：`color_changed` 经 `HIGHLIGHT_COLORS` 解析，自定义色（黑/黄/蓝/绿/红）生效
- 批注：增/删/改经 `AnnotationStore` 持久化，标注列表（`AnnotationPanel`）跳转与删除可用

### 4.5 标注文本/渲染（`test_annotation_text.py`，18 项，全部通过）

- EPUB/TXT 经 `TextAnnotationLayer` 逐行绘制高亮/划线，归一化 `rect` 跨重排稳定
- 自定义高亮色经 `HIGHLIGHT_COLORS.get(highlight_color, yellow)` 正确取色，非空色不被回退黄
- 与 PDF `AnnotationOverlay` 共用 `Annotation` 数据模型与存储链路

### 4.6 标注导出（`test_annotation_exporter.py`，18 项，全部通过）

- 导出 Markdown/TXT 含高亮/批注文本 + 页码/位置信息
- 按 Book ID 聚合标注，缺失/未知颜色键回退默认

### 4.7 标注存储（`test_annotation_store.py`，10 项，全部通过）

- 标注 CRUD、按 Book ID 索引、`AnnotationStore` JSON 持久化与重载一致

### 4.8 工具条溢出与标注工具条滚动（`test_toolbar_overflow.py` 5 项 + `test_annotation_toolbar_scroll.py` 2 项，全部通过）

- 顶部工具条「⋯」溢出：窄窗口收纳放不下的项（标注模式/标注列表/设置等）入弹出菜单，宽窗恢复，固定锚点（打开/最近/标注模式/⋯）始终可见，迁移过程状态保留
- 标注工具条内部 `QScrollArea` 横向滚动：极窄窗口下划线/高亮/取色/退出按钮仍可通过横向滚动访问

### 4.9 PDF 行表懒加载（`test_pdf_lines_lazy.py`，2 项，全部通过）

- `_pdf_lines` 按需构建并缓存，避免打开/缩放/resize 全量重算（与 TD-08 优化方向一致）

### 4.10 裁边护栏与渲染防护（`test_crop_sanity_and_render_guard.py`，9 项，全部通过）

- **宽度轴裁边护栏**：合成"空白页 + 右缘 1px 竖线" → `_compute_page_crop` 返回 `left=0, right=0`（不再出现 8pt 残条）
- **正常页不误伤**：内容占页面 ~79% 的合成文字页，护栏前后裁边完全一致且左右仍被裁
- **纵向裁边保留**：正文在中上部、下方大段空白（keep_h<0.3）的页面 → `crop_bottom > 0`，纵向裁边不被误伤
- **空图兜底**：`qimage_to_gray_array(QImage())` 返回 size==0 的 uint8 数组，不抛 AttributeError
- **退化裁边仍可渲染**：monkeypatch 灌入极端裁边 → `render_page` 返回非空 QPixmap 且像素数不超过 `MAX_RENDER_PIXELS`
- **渲染像素上限**：`MAX_RENDER_HEIGHT_PX` / `MAX_RENDER_PIXELS` 常量与估算逻辑生效
- **单页异常隔离**：stub renderer 让某页 `render_page` 抛异常 → `_render_visible_pages` 不向外抛，其余页照常渲染

**真实文件验证（QA 独立复算）**：《地缘看世界》359 页逐页对比护栏开/关，仅第 96 页（keep_w=0.004）与第 278 页（keep_w=0.040）两页横向裁边被清零；纵向裁边丢失 0 页；第 91~101 页 × 3 组参数共 33 次渲染零异常；第 96 页输出 1500×2232（整页比例），第 278 页 1500×1141。变异 M1~M9 全部被杀（详见 TDD §10.4 INC-29）。

### 4.11 边缘暗度占比裁边（`test_crop_edge_ink.py`，8 项，全部通过）

- **纸底带跳过**：合成"左右各 60px 浅灰纸底(238) + 中间缩进正文(60)" → 左右裁边越过纸底带、落在正文起点前
- **退化对照**：关闭判据（`CROP_EDGE_INK_RATIO=0`）后裁边锁死在页边 → 证明用例真的覆盖根因
- **淡墨护栏**：正文灰度 90/150/175/190 时裁边正常，不误当纸底（灰度 200~210 极淡墨为已知边界，见 TDD INC-31）
- **变异检出**：锚点降到 0（无像素算暗）时纸底重新被当内容，测试 FAIL 拦下
- **护栏不误清零**：纸底带页 keep_w 达标、左右裁边照常生效，不触发 INC-29 护栏

### 4.12 PDF 文字流式重排（`test_pdf_reflow.py`，9 项，全部通过）

- **文字层探测**：有文字层 PDF → `has_text_layer=True`；空白/扫描页 → False 并返回含「扫描/OCR」的友好提示 HTML
- **抽取与转义**：行级抽取保留字号与 bbox；`&<>` 正确转义为 `&amp;/&lt;/&gt;`，无裸标签注入
- **标题分级**：字号 ≥ 中位数 1.5/1.25 倍分别包进 `<h2>/<h3>`，正文为 `<p>`，跨页插 `<hr>`
- **管线归属**：`PdfReflowRenderer` 同时进入 `TEXT_MODE_RENDERERS` / `FULL_HTML_RENDERERS`，直接复用 `_display_epub_full()`
- **主题重建**：light/dark/sepia 三套 CSS，`set_theme('dark')` 后 HTML 变化
- **目录与页文本**：`get_toc()` 转 0-indexed 并建树、`get_page_text()` 越界返回空、全文单页 `jump_to_position` 返回 0
- **独立验收（2026-12-18）**：增量 116 passed、全量 **485/485**；4/4 变异验证均被测试拦截（扫描兜底/标题阈值/管线归属/主题重建各 1 项 FAIL）；真实场景边界 44/44 PASS（含 `set_pdf_reflow` 往返、重排只读标注门控、加载失败容错）。打包后解 PYZ 核验 `src.core.pdf_text_extractor` / `src.renderers.pdf_reflow_renderer` 模块及 `set_pdf_reflow` / `_toggle_pdf_reflow` 等符号均已进入 exe。

### 4.13 PDF 重排插图随文混排（`test_pdf_reflow_images.py`，6 项，全部通过）

- **图片块抽取**：`extract_pdf_blocks` 收集 type==1 图片块（image/ext/width/height/bbox），宽或高 <8px 的装饰图过滤（4x4 滤除、20x20 保留）
- **图文顺序**：`build_reflow_elements` 把文本行与图片按 (page, bbox.y, bbox.x) 统一排序，图片占位出现在正确文字之间；跨页 `<hr>` 保留；占位符 `%%OMNI_IMG_n%%` 经 html.escape 不被破坏
- **P0 兼容**：`build_reflow_html` 包装保持纯文字行为（无图片时不产出 `<img>`）
- **渲染器**：`load` 写盘后占位符替换为 `file:///` 绝对地址，图片落在按书 sha256 隔离的 `omni_reader_reflow_images` 目录；`close` 清理目录；`set_theme`/`set_font` 复用已写盘图片、路径仍有效
- **容错**：单图写盘失败降级 alt 文字不崩
- **独立验收（2026-12-18）**：增量 122 passed、全量 **491/491**；4/4 变异验证均被拦截（装饰图阈值/图文排序/路径替换/close 清理各 1 项 FAIL）；真实边界 8/8 PASS（含按书隔离、写盘异常降级、临时图片 bytes 一致性）。补充诊断：PyMuPDF 对源 PNG 重编码（101B→104B）属 fitz 行为，与 `extract_image` 流 hash 一致，非实现缺陷。打包后解 PYZ 核验 `build_reflow_elements` / `_IMAGE_TEMP_ROOT` / `_write_image` 等符号入包。

### 4.14 JPEG2000 插图裂图修复（`test_pdf_reflow_image_formats.py`，7 项，全部通过）

- **用户实测缺陷**：P1 图片版交付后用户截图反馈插图位置显示破图图标（文字/图注正常）。**根因（主理人实测定位）**：真实书《AI Agent开发与应用》插图全是 JPEG2000（`ext='jpx'`，魔数 `0000000c6a502020`），Qt6 的 QImage/QTextBrowser **不支持 JPEG2000**（实测 `QImage(.jpx).isNull()==True`、渲染仅出破图图标），而此前 QA 用 PNG 合成图，未覆盖真实图片编码——这是**测试盲区**，非实现逻辑错误。
- **修复**：`pdf_reflow_renderer.py` 新增 `_to_png_bytes()`——PIL `Image.open` → RGBA/RGB → save PNG，失败用 `fitz.Pixmap.tobytes("png")` 兜底；`_write_image()` 对 jpx/jp2/j2k/jpc/jpf/j2c 及未知格式转 PNG，Qt 原生格式（png/jpg/jpeg/bmp/gif/webp/tiff）原样写盘避免无谓开销。
- **堵盲区**：新测试用 PIL 生成 JPEG2000 字节插入合成 PDF，断言写盘为 .png 且 **`QImage` 能加载**、HTML file:/// 指向的文件可加载、**QTextBrowser 像素级对照**（转 PNG 后红色像素 >100，破图图标为 0）、灰度/Alpha jpx、原生格式不误转。
- **独立验收（2026-12-18）**：增量 22、全量 **498/498**（63 批）；变异验证——关闭转换逻辑后 5 FAIL（证实测试真能抓回归）；**真实书端到端 431 页：330 张图全部 `QImage` 可加载、0 失败、临时文件后缀全 .png 无 jpx 残留**。说明：变异"仅清空 `_JPEG2000_EXTS`"因 `raw_ext not in _QT_NATIVE_IMAGE_EXTS` 兜底分支而不 FAIL（不影响修复正确性，属冗余分支覆盖问题，非阻塞）。

### 4.15 扫描页 OCR 重排 + 内置 Tesseract（`test_pdf_ocr_reflow.py` 7 项 + `test_pdf_ocr_builtin.py` 10 项，全部通过）

- **框架（`test_pdf_ocr_reflow.py` 7 项）**：页级分流（`page_has_text_layer`，有文字层页不调 OCR）、OCR 伪块 schema 与 bbox 映射（像素→pt 缩放 + 页面偏移）、>85% 整页大图跳过（防 OCR 文字叠整页图）、`OcrWorker(QThread)` 分批识别 + `ocr_progress`/`ocr_finished` 信号、页级缓存键（文件 hash + page + dpi + lang + OCR_CACHE_VERSION）、低置信度原页缩略图兜底、fake OCR 端到端 HTML。框架独立 QA：5/5 PASS，变异测试 A（conf 门禁极端化）4 FAIL / B（整页图跳过反转）1 FAIL，证明用例有效。
- **内置引擎集成（`test_pdf_ocr_builtin.py` 10 项）**：`default_tesseract_cmd()` 源码态回溯 `vendor/tesseract`、打包态试 `sys.executable` 同级 / `_internal` / `sys._MEIPASS`；`create_tesseract_ocr()` 无参自动挂载内置引擎，优先级 显式 cmd > `OMNI_TESSERACT_CMD` > 内置 > PATH；tessdata 用临时 `TESSDATA_PREFIX` 子进程环境变量注入（pytesseract 0.3.13 在 Windows 以 `shlex.split(posix=False)` 解析 config，`--tessdata-dir` 带引号路径会失灵），调用后恢复；真实中文 OCR + 无引擎降级返回 []。
- **内置运行时**：Tesseract 4.1.1 + leptonica 1.78，自包含 19 个 DLL + 4 个语言包（chi_sim/chi_sim_vert/eng/osd），精简目录 `omni_reader/vendor/tesseract/` 38.3MB。获取路径：因官方 NSIS 安装包需管理员权限、conda 瘦包缺运行时，最终用 micromamba 拉 conda-forge 自包含构建（`h17c68af_6`，178MB）解出完整依赖闭包，补装传递依赖 `libdeflate.dll`，中文包从 tessdata_fast CDN 取得，再按 PE 传递闭包精简。`build.spec` 以 datas 收进 `_internal/tesseract`，pytesseract 入 hiddenimports。
- **端到端独立验收（2026-12-18，HEAD 4499ffe）**：① 源码态——生成 2 页无文字层扫描 PDF（msyh.ttc 铺满页），内置引擎产出 8 文本块、平均 conf 86.44、耗时 4.21s，重排 HTML 命中 6 个中文关键词、跨页 `<hr>` 正常、**0 个 `<img>`**（整页扫描图未重复叠加），11/11 PASS；② 打包态——包内 tesseract.exe CLI 识别中文 rc=0、输出正确，frozen 定位（有/无 `_MEIPASS`）均正确，9/9 PASS；③ 全量 **515/515**（82.52s，1 既有 imghdr 弃用警告），降级路径（引擎/语言包均失效）返回 [] 不崩溃且环境严格恢复；④ 变异——`vendor/tesseract` 路径改错后 3 个内置定位用例 FAIL，恢复后 sha256 逐字节一致。**结论：测试版 exe 可交付用户实测扫描版 PDF 重排，无阻断问题。**
- **已知边界**：Tesseract 4.x 中文识别偶有形近/同音错字（如"关"→"天"、"描"→"摘"），属识别精度正常水平；扫描书约 2s/页、大部头后台分批识别并显示进度，属预期。未做 GUI 层自动化点击实测（exe 无 CLI 文件入参），需用户手动开启「重排」开关验证。

---

## 5. 已知问题

### KNOWN-1: `test_epub_renderer_html_safety` 断言过时（已解决）

| 项目 | 内容 |
|------|------|
| 测试文件 | `tests/test_omni_reader.py` |
| 测试类/方法 | `TestBugInvestigation::test_epub_renderer_html_safety` |
| 原失败原因 | 测试断言 `assert "decompose" in content`，但 `epub_renderer.py` 已重构为使用 `re.sub` 正则移除 `<script>` 标签（第 248 行），不再使用 BeautifulSoup 的 `decompose()` 方法 |
| 根因 | 测试断言绑定了具体实现细节（`decompose` 方法名），而源码重构后改用了等效但不同的实现（`re.sub` 正则） |
| **状态** | **已解决（2026-07-31）**：将第 991 行 `assert "decompose" in content` 静态断言改为 `assert "re.sub" in content`，说明文案改为"应使用 re.sub 正则剥离 `<script>` 标签"；上方第 989 行 `"script" in content and "style" in content` 检查保留（证明处理了这两类标签）。实跑确认 `test_epub_renderer_html_safety` 通过，全套 175/175 转绿 |
| 路由判定 | **QA（测试代码问题）**：源码行为正确（仍移除 `<script>` 标签），仅测试断言需更新以匹配当前实现 |
| 引入时机 | EPUB 渲染器重构（保留原始 HTML 结构策略），早于本次翻页一致性回归 |

### KNOWN-2: 路径测试偶发失败（`test_userdata_under_app_dir` / `test_constants_paths_under_app_dir`）— 已解决（2026-07-31）

| 项目 | 内容 |
|------|------|
| 测试文件 | `tests/test_omni_reader.py` |
| 测试类/方法 | `TestPathUtils::test_userdata_under_app_dir`、`TestDataIsolation::test_constants_paths_under_app_dir` |
| 现象 | 在带 safe-delete 拦截器的环境下偶发失败：`_compute_userdata_dir` 清理探针的 `unlink` 被安全删除 shim 拦截并抛 `OSError`，被 `except (PermissionError, OSError)` 误判为"应用目录不可写"，回退到 `%LOCALAPPDATA%`，使 `USERDATA_DIR` 不在 `APP_DIR` 下 |
| 根因 | `constants.py::_compute_userdata_dir` 的 `except` 过宽：清理探针的 `unlink` 异常与"目录不可写"共用同一捕获分支 |
| 修复 | 收紧异常捕获范围——仅 mkdir + write_text 探测失败才回退；cleanup `unlink` 的失败单独吞掉，不影响便携判定 |
| 路由判定 | **Engineer（源码健壮性修复）**：测试断言本身正确（验证便携模式不变量），失败源于清理异常被误判为写权限问题 |
| 状态 | 已解决：修复后无需 `CODEBUDDY_SAFE_DELETE_SANDBOX=0` 亦 175/175 |

### KNOWN-3: 扫描版 PDF 行高反推两个残留缺陷（已修复，v1.5 / 2026-08-28）

代码审查 + 实证发现并修复 `reader_view.py` 扫描版行高检测的两个逻辑缺陷（详见 TDD §10.4 INC-16/INC-17）：

- **INC-16 缓存污染（P1，已修复）**：`_estimate_scanned_pdf_line_height` 在锚定页未渲染时借用"任意已渲染页"行高并**写入锚定页缓存**；缓存优先命中使锚定页渲染后**永不重算**，混合行高文档（标题页/正文、不同字号扫描页）首行对齐永久错。实证：页0=20/页1=40 双页，页1 未渲染借用页0 得 20，渲染页1 后仍返回 20（应=40）。修复：仅锚定页自身检测结果写入缓存，借用他页仅作本次返回。
- **INC-17 谐波/紧排误判（P2，已修复）**：`_detect_scanned_line_height` 取 `[lo,hi]` 内**全局最大峰**且 `lo` 下界过高（=max(6, h*0.015)），细黑条/稀疏行的各次谐波幅值相近时误取 2×/3× 谐波、紧排（真实行距<lo）直接被跳过。实证：紧排 10px/dpr=2 旧实现检测 **60**（应为 10）。修复：搜索下界降至 max(4, h*0.004)，峰选择改为"从 `lo` 起首个超阈局部极大=基频"。
- **回归测试**：新增 `tests/test_scanned_line_detection.py::test_estimate_cache_not_poisoned_by_other_page`（混合 20/40 重算为 40）、`test_detect_tight_lines_not_harmonic`（紧排 10px/dpr=2 → ≈10）；既有 16/20/24/28（dpr=1/2）用例不受影响。全套 272/272 通过。

---

### KNOWN-4: EPUB 翻页"倒退一行"重叠 + 文本遮罩行高不均偏差（INC-19 已修复 / INC-18 已识别待处理，v1.6 / 2026-08-31）

- **INC-19（P1，已修复）**：用户实测 EPUB 翻页会"倒退一行"。根因为旧 `_scroll_text_by_viewport` 采用"整屏滚动 `step=lines_per_page×line_h` + `_snap_scroll_to_line()` 倒退对齐"，`line_h` 外推全文遇标题/图片即偏，最后靠 snap 向上倒退补回（与上一屏重叠，倒退量可达 18px）。修复：←/→ 整页翻动改走 `_text_precise_forward_top` / `_text_precise_backward_top`（对齐**真实视觉行**行顶、单次 `setValue`、不倒退、零重叠）；视觉行表 `_text_visual_lines()` 基于 `QTextDocument` 只读布局查询（**绝不调用 `cursorForPosition()`**，避免滚动回调中 Qt 重入崩溃）并带缓存；文本底部遮罩 `_text_bottom_partial` 由均匀行高取模改为遍历真实视觉行表。取不到行信息时回退旧路径，不劣化。
- **INC-18（P1，已修复 2026-09-08，commit a0440a8）**：混合 PDF（部分页有文字、部分页是扫描/图片）底部遮罩走全局 `not self._pdf_lines` 判定，与翻页/落位按页判定不一致——视口完全落无文字页时遮罩隐藏（半行裸露）、视口跨页时遮罩吞下页开头内容（实证 96px 被吞）。修复：分流改按页 `_current_page_has_text_lines`；遮罩重构为至多两段且**永不跨越页边界**（文字段行表精确钳制、扫描段页顶锚定网格 + 行表补段）；纯文字/纯扫描护栏逐像素一致。回归测试 `tests/test_mixed_pdf_mask.py`（7 项），变异验证 4 处全部被杀，全量 441/441。
- **回归测试**：新增 `tests/test_epub_precise_page_turn.py`（27 项）覆盖精确落点 / 单次 setValue 不倒退 / 零重叠 / 无遗漏 / 前进后退可逆 / 遮罩按真实视觉行 / 取不到行信息回退；`test_page_turn_consistency.py` 为 101 项。全套 393/393 通过（2026-09-04 时点；现 476/476，见 §1 总计与 INC-24/25/26/18/29/31 修复记录）。
- **INC-29（P1，已修复 2026-12-17，commit ea52613 + dbb69fd）**：用户实测《地缘看世界》第 95~96 页崩溃，`pdf_enhance.qimage_to_gray_array` 报 `'NoneType' object has no attribute 'asstring'`。根因：第 96 页几乎空白、右缘有纵向线段，裁边算法误判为内容，`_compute_page_crop` 返回 `(1804,0,0,0)`（1812pt 页宽只剩 8pt）→ `zoom=1800/8=225` → `get_pixmap` 生成 1800×606,825（1.09GB）→ `scaled` 分配失败返回 null QImage → `constBits()` 为 None。修复：宽度轴裁边护栏 `CROP_MIN_KEEP_WIDTH_RATIO=0.3`（高度轴不加——纵向裁边不放大 zoom，首版误加会误伤 p4/106/157/187 的空白底边裁剪，QA Round1 判出后收窄）、渲染像素上限 12000px / 32M px、`qimage_to_gray_array` 空图兜底、`_render_visible_pages` 单页 try/except、`CROP_CACHE_VERSION` 2→3。QA 两轮复验：Round2 PASS（NoOne），全书 359 页仅 p96/p278 两页裁边变化、纵向裁边零丢失、33 次真实渲染零异常、变异 M1~M9 全杀，新增 `test_crop_sanity_and_render_guard.py` 9 项，全量 **468/468**。
- **INC-31（P3，已修复 2026-12-18，commit aa20f05）**：用户实测《地缘看世界》p145/p146/p147 左侧白边裁不掉并附截图。根因是正文相对页面缩进 184~248px，左边为灰度 230~245 的纸底/装订阴影带，每列 `<240` 像素 146~508 远超密度阈值 26 被判为内容，带内 `<128` 深色像素恒为 0。经三轮离线 A/B（359 页投影缓存 + 合成淡墨反例）确证"可信墨迹/调锚点/全局降阈值/自适应白阈值"均不可用，最终采用**边缘暗度占比**判据：左右缘候选列须 `cnt(<200)/cnt(<240)>=0.08` 才认定为内容（锚点/占比常量化、缓存 3→4，上/下缘与 INC-29 护栏不变）。真实 PDF 实测 crop_left：p145 1→180、p146 0→240、p147 0→178；p96 护栏仍归零、正常页不变；全量 359 页零误伤。新增 `test_crop_edge_ink.py` 8 项，专项 8/8、全量 **476/476**，用户实测测试版 exe 通过。已知边界：灰度 200~210 极淡墨正文会被误判（测试以 ≤190 为护栏）。


---

## 6. 数据隔离验证

| 检查项 | 结果 | 说明 |
|--------|------|------|
| 所有数据在 `<AppDir>/userdata/` 下 | PASS | `constants.py` 定义正确 |
| 无 `os.environ["APPDATA"]` 调用 | PASS | 全项目搜索无实际调用 |
| 无 `winreg` 使用 | PASS | 全项目搜索未发现 |
| 无 `os.path.expanduser` 调用 | PASS | 仅在 `path_utils.py` 文档字符串中提及（作为"不使用"的声明） |
| `os.environ["PATH"]` 使用 | PASS | `converter.py` 中读取 PATH 查找 `ebook-convert`，属于合理使用 |

---

## 7. 代码质量检查

| 检查项 | 结果 | 说明 |
|--------|------|------|
| 硬编码路径 | PASS | `converter.py` 的 calibre 搜索路径为合理默认值 |
| TODO/FIXME 标记 | PASS | 无未完成标记 |
| 异常处理 | PASS | `progress_store` 处理了 `JSONDecodeError` 和 `OSError` |
| 原子写入 | PASS | 使用 `tempfile.mkstemp` + `rename` |
| EPUB HTML 安全 | PASS | 使用 `re.sub` 移除 `<script>` 标签（重构后方案） |
| 键盘事件完整 | PASS | Space/PageDown/Up/Home/End 均已处理 |
| 目录树递归 | PASS | `_add_toc_item` 正确递归 |
| 搜索结果跳转 | PASS | 传递 page + position 参数 |
| 已删特性残留 | PASS | `PAGE_TURN_OVERLAP` 已完全移除，源码无残留 |
| 术语一致性 | PASS | 主题 light/dark/sepia、画布=QGraphicsView、文本区=QTextBrowser 统一 |

---

## 8. 测试覆盖率估算

| 模块 | 覆盖率 | 说明 |
|------|-------|------|
| `crypto_utils.py` | 100% | 所有公共方法已测试 |
| `path_utils.py` | 100% | 所有公共方法已测试 |
| `progress_store.py` | 90% | save/load/delete 已测试，原子写入异常路径未触发 |
| `annotation_store.py` | 90% | CRUD 已测试，update 部分字段未测试 |
| `book_manager.py` | 80% | `identify_format` 完全测试，`open_book` 因需实际文件未测试 |
| `image_cache.py` | 95% | LRU/put/get/clear 已测试，evict 未单独测试 |
| `pdf_renderer.py` | 75% | 裁边、TOC、行顶提取、全局裁边已测试 |
| `txt_renderer.py` | 30% | `_read_file` 已验证，主流程需实际文件 |
| `epub_renderer.py` | 25% | 实例化已验证，需实际 EPUB 文件 |
| `search_engine.py` | 20% | 仅测试边界条件，需 renderer 实例 |
| `reader_view.py`（翻页+遮罩+主题） | 85% | 翻页路由、整行翻页、snap、遮罩、画布背景全面覆盖 |
| UI 其他模块 | 15% | 仅验证导入和信号签名 |

**整体覆盖率估算: ~65%**

---

## 9. 交叉引用

- 翻页一致性详细报告：[../omni_reader/tests/REPORT_page_turn_consistency.md](../omni_reader/tests/REPORT_page_turn_consistency.md)
- 技术设计文档：[./TDD.md](./TDD.md)
- 产品需求文档：[./PRD.md](./PRD.md)
- 系统架构文档：[./ARCHITECTURE.md](./ARCHITECTURE.md)

---

*报告结束*
