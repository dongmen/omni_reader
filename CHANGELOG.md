# 变更记录

> 版本 v1.3-dev | 更新 2026-12-02 | 状态 开发中

本文件格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

---

## [Unreleased]

### 新增

- **扫描页 OCR 重排 + 内置 Tesseract（P2）**：无文字层扫描页现在也能文字流式重排。页级自动分流——有文字层页走原抽取路径、无文字层页调后台 OCR，识别结果伪装成同 schema 文本块与正文统一排序；>85% 页面的整页图跳过避免文字叠图，低置信度页兜底原页缩略图。`OcrWorker(QThread)` 分批识别（5 页/批）+ 进度信号不阻塞 UI，页级缓存（文件 hash+page+dpi+lang+版本）让改字体/主题不重复识别。**内置 Tesseract 4.1.1**（免安装、免管理员权限）：`pdf_ocr.py` 懒加载挂载、自动定位随包引擎，tessdata 经临时 `TESSDATA_PREFIX` 注入；随包分发 38MB 精简运行时（19 DLL + chi_sim/chi_sim_vert/eng/osd 四语言包），`build.spec` 以 datas 收进 `_internal/tesseract`。新增 `tests/test_pdf_ocr_reflow.py` 7 项 + `test_pdf_ocr_builtin.py` 10 项，全量 **515/515**；端到端独立 QA：源码态扫描 PDF 中文识别 conf 86.44、0 个 `<img>` 叠加、11/11 PASS，打包态引擎 CLI 识别正确 9/9 PASS，变异测试有效。**已知边界**：中文偶有形近错字、约 2s/页后台识别属预期。
- **PDF 重排插图随文混排（P1）**：重排模式现在提取 PDF 正文中的插图（type==1 图片块），按 bbox 与文字行统一排序，**图片出现在原位置的文字之间**，不再丢失。图片写入按书哈希隔离的临时目录（`omni_reader_reflow_images`，与 EPUB 图片目录分开防串图），以 `file:///` 嵌入 QTextBrowser；CSS `img{max-width:100%}` 随窗口宽度自适应。宽或高 <8px 的装饰性小图自动过滤；写图失败降级为 alt 文字不崩；`close()` 清理临时目录、主题/字号切换复用已写盘图片不失效。扫描页整页图仍不在本项（属 P2 OCR）。新增 `tests/test_pdf_reflow_images.py` 6 项；独立 QA 增量 122、全量 **491/491**、4/4 变异拦截、真实边界 8/8。
  - **JPEG2000 裂图修复（commit 30a4b01）**：用户实测发现真实书插图（jpx 格式）显示破图——Qt6 不支持 JPEG2000。修复：`_to_png_bytes()` 用 PIL 把 jpx/jp2 等转 PNG（fitz 兜底），原生格式不误转。新增 `test_pdf_reflow_image_formats.py` 7 项（像素级验证破图→正常图）；独立 QA 全量 **498/498**，真实书 431 页 330 张图全部可加载、0 失败。
- **PDF 文字流式重排（P0 MVP，手动开关，只读）**：新增工具栏「重排」开关，对**有文字层**的 PDF 抽取正文、按字号中位数识别标题（h2/h3）、按行距与句末标点合并段落、跨页插入分隔线，输出带 light/dark/sepia 三套主题 CSS 的 HTML，复用 EPUB/Markdown 既有的 `QTextBrowser` 全文流式管线——按窗口宽度流式排版（非拉伸/非旋转），适合 PC 宽窗口连续阅读。扫描版（无文字层）给出「OCR 将在后续版本支持」的友好提示，不崩溃。路线 A：**重排模式只读**——进入重排自动取消并禁用标注入口，切回原版后恢复。新增 `src/core/pdf_text_extractor.py`（不依赖 Qt、可离线单测）、`src/renderers/pdf_reflow_renderer.py`（对齐 MarkdownRenderer 接口）及 `tests/test_pdf_reflow.py` 9 项；开关切换按比例保留阅读位置（虚拟百分比 ↔ 真实页码）。独立 QA：增量 116 passed、全量 **485/485**，4/4 变异验证均被测试拦截，真实场景边界 44/44 PASS。OCR（P2）与重排态标注/目录跳转体验（P1/P3）见 TDD 待优化。
- **扫描件文字加深（PDF，可调强度）**：针对扫描/复印后"纸发灰、墨发浅"的 PDF，按页自适应做 2%/98% 分位色阶拉伸（逐页独立统计，非全局参数），并把结果与恒等映射按用户强度混合。正常文字页（对比度已达标）与彩色页（黑色封面/图表，按预览色度判定）自动跳过；强度 0–100% 在设置中可调，默认关闭。灰度渲染 + Qt `Indexed8` 色彩表应用 LUT，完整链路约 +33ms/页（1200px 物理宽），入缓存后零成本。新增 `tests/test_pdf_enhance.py` 18 项，全量 459/459。

### 修复

- **白边裁不掉（INC-31）：扫描页左/右缘浅色纸底被当成正文**：《地缘看世界》p145/p146/p147 等页正文相对页面缩进，左侧是灰度 230~245 的泛黄纸底/装订阴影带，每列 `<240` 像素数远超密度阈值却被判为内容，裁边起点锁死在页边、白边整条不裁。修复：`CropWorker._compute_page_crop` 的**左右缘**增加"暗度占比"判定——候选列须 `cnt(<200)/cnt(<240) >= 0.08` 才认定为正文，占比不足判为纸底带跳过；上/下缘与 INC-29 宽度护栏不变。新增常量 `CROP_EDGE_INK_ANCHOR=200` / `CROP_EDGE_INK_RATIO=0.08`，缓存版本 3→4。实测 crop_left：p145 1→180、p146 0→240、p147 0→178，全书 359 页零误伤。新增 `tests/test_crop_edge_ink.py` 8 项，全量 476/476。已知边界：灰度 200~210 极淡墨正文可能被误判为纸底。

- **渲染崩溃（INC-29）：退化裁边导致 GB 级位图分配失败**：`CropWorker._compute_page_crop` 对“几乎空白但边缘有线段”的页面误判内容边界（如《地缘看世界》第 96 页，1812pt 页宽只剩 8pt），`zoom = 渲染宽度 / 裁边宽度` 被放大到 225 倍，`get_pixmap` 申请 1.09GB 位图，`scaled` 分配失败返回 null QImage，`qimage_to_gray_array` 取 `constBits()` 得 None 后抛 AttributeError 中断滚动渲染。修复：① 裁边增**宽度轴**合理性护栏 `CROP_MIN_KEEP_WIDTH_RATIO=0.3`（保留率过低则放弃该页横向裁边；高度轴不加，避免误伤空白底边裁剪）；② 渲染前像素估算上限 `MAX_RENDER_HEIGHT_PX=12000` / `MAX_RENDER_PIXELS=32_000_000`，超限退回整页；③ `qimage_to_gray_array` 空图兜底、增强分支回退 RGB；④ `_render_visible_pages` 单页异常隔离；⑤ `CROP_CACHE_VERSION` 2→3。新增 `tests/test_crop_sanity_and_render_guard.py` 9 项，全量 468/468。

- **PDF 裁边 A+B（边缘孤立噪点过滤 + 逐页/全局安全网）**：
  - **A（实质修复）**：`_compute_page_crop` 的四边判定由 `np.any(灰度 < 阈值)` 改为"该边非白像素数达到最小内容阈值"才认定为内容（新增常量 `CROP_MIN_CONTENT_RATIO=0.01`、`CROP_MIN_CONTENT_PIXELS=8`）。过滤扫描页左/右缘的孤立灰噪点（如 p141 左缘 5px 噪点），避免白边裁不掉。实测真实书籍第 141 页 `crop_left` 由旧算法 `0` 变为新算法 `53`（pt），上/右/下三边不变、无副作用；p153/p209 同样修复，p161/p225/p105/p121 等白边回收更充分。
  - **B（防御性安全网）**：`get_crop_rect` 逐页模式返回 `max(逐页裁边, 全局下界)`。当前全局裁边取各页 min（最保守），故对已知缓存页恒等；仅当页 key 不在 `_per_page_crop`（默认 `[0,0,0,0]`）时抬升到全局下界兜底。p141 的真实修复 100% 来自 A。
  - 新增回归测试（`test_omni_reader.py`）：`test_compute_page_crop_filters_stray_left_noise`（过滤左缘噪点）、`test_get_crop_rect_per_page_safety_net`（安全网）、`test_crop_content_density_constants`（常量合理）、`test_compute_page_crop_threshold_axis_orientation`（守护阈值轴向 width/height 不互换）。变异测试确认上述测试可有效拦截对应回归。原生 `pytest` **181 passed**。
  - 已知低危项已加固（A+B 同源提交 `66adb26`）：`get_crop_rect` 逐页分支原索引 `glob[i]`，若裁边缓存 JSON 被截断至不足 4 元素会 `IndexError`。已改为 `glob = (list(self._global_crop) + [0, 0, 0, 0])[:4]` 先补齐长度再索引，对合法 4 元素全局裁边零行为变化，仅防护损坏缓存导致的崩溃。

- **末行/翻页半行修复**：
  - 文字型 PDF 行表携带**真实文字底**——`PdfRenderer` 新增 `get_page_line_spans(page)` 返回每行 `(rel_top, rel_bottom)`（用 bbox 真实底 `y1`），`get_page_line_tops` 改为薄封装保持 `list[float]` 契约；`_rebuild_pdf_lines` 删除"末行底 = 页底"特例，所有行（含末行）均用真实文字底。修复底部半行遮罩**误遮已完整末行**的问题。
  - 扫描版/无文字 PDF 翻页（next/prev）后视口顶对齐**估算行网格**（`_snap_scanned_top_to_line`，倒退 0~1 行），确保下一页/上一页**首行完整**（用户要求：允许底部露半行，但首行绝不能仍是半行）。
  - EPUB/TXT 已通过 `_snap_scroll_to_line` 保证首行完整，本次未改动。
  - 新增/更新回归测试（`test_page_turn_consistency.py`），原生 `pytest` **177 passed**。

### 待开发

- 批注导出（Markdown / TXT）
- 双页并排模式
- 鼠标滚轮速度设置
- 触屏手势翻页

---

## [1.2.0] - 2026-07-31

### 修复

- **INC-01**：清除已删除的翻页重叠比例死代码常量 `PAGE_TURN_OVERLAP`，消除残留。
- **INC-02**：PDF 底部半行遮罩颜色改为跟随主题背景色（`get_reader_background_color(theme, for_text=False)`），深色/护眼模式下不再显示白条。
- **INC-03**：`progress_store` 中已删除的 `crop_cache` 模板字段清除，裁边缓存独立落盘至 `userdata/cache/pdf/{sha256}_crop.json`。
- **INC-10**：裁边模式切换后经单一信号路径（`crop_completed → _on_crop_completed`）触发重布局，消除重复布局问题。
- **INC-11**：EPUB/TXT 文本模式底部半行遮罩已实现（`_update_text_line_mask`），遮罩颜色跟随主题文本区背景色（`for_text=True`），与 PDF 模式体验一致。
- **健壮性修复（`constants.py`）**：`::_compute_userdata_dir` 收紧异常捕获范围——仅当便携模式写权限探测（mkdir + write_text）失败才回退 `%LOCALAPPDATA%`；清理探针的 `unlink` 失败不再被误判为"目录不可写"，避免被安全删除拦截器误触发回退、导致 `USERDATA_DIR` 跑到 AppData（`test_userdata_under_app_dir` / `test_constants_paths_under_app_dir` 原生全绿）。
- **QA-1（测试代码修复）**：修正 `test_epub_renderer_html_safety` 陈旧断言（`decompose` → `re.sub`），与重构后的 EPUB 安全过滤实现对齐；源码移除 `<script>` 行为不变。

### 新增

- **扫描版 PDF 连续跨页翻页**：无可提取文字行的扫描版 PDF（`_pdf_lines` 为空）改为按视口高度连续跨页滚动，不截断于页底。
- **扫描版 PDF 底部半行遮罩**：使用估算行高（`_estimate_scanned_pdf_line_height`：优先按可见页高度/40 估算，回退 `DEFAULT_SCANNED_PDF_LINE_HEIGHT=28`，夹在 [16,40] 区间）计算视口底部不足一行的部分并以遮罩盖住。
- **NF-16 底部遮罩与画布背景跟随主题**：PDF 画布（QGraphicsView）背景跟随主题（INC-12），与遮罩取同一套颜色源，无色差 bar。
- **NF-17 扫描版 PDF 连续跨页翻页与底部遮罩**：新增非功能需求，覆盖扫描版 PDF 翻页与遮罩体验。
- 新增 `README.md`（仓库根唯一入口）。
- 新增 `CHANGELOG.md`（版本变更记录）。
- 新增 `LICENSE`（MIT 开源许可证）。

### 变更

- **INC-12**：PDF 画布（QGraphicsView）背景跟随主题，深色/护眼模式下画布不再显示固定的灰色背景。
- **文档规范化**：PRD/TDD 更新至 v1.2，ARCHITECTURE 更新至 v1.1（高层系统总览）；统一文档版本头格式、术语表、交叉引用相对路径。

### 移除

- 删除独立的 `.mermaid` 文件，图表内嵌至对应文档。
- 删除过期交付总结 `omni_reader/overview.md`（内容已并入 README，产物名更正为 `OmniReader`）。
- 清理垃圾文件 `omni_reader/_delete_nul.py`（删除 `nul` 的尝试脚本）。注：`omni_reader/nul`（102 字节，Windows 保留设备名）在本环境操作系统级不可删除，已被 `.gitignore` 排除、无害；如需清除请于正常 Windows 环境下手动删除或重启后删除。

---

## [1.1.0] - 2026-07-20

### 修复

- **BUG-1**（P1）：`pdf_renderer.py` 缺少 `QObject` 导入，导致 PDF 渲染器无法实例化。
- **BUG-2**（P1）：`txt_renderer.py` 使用 `QSize` 而非 `QSizeF`，导致 TXT 页面尺寸计算错误。
- **BUG-3**（P2）：`pymupdf` 版本不兼容 Python 3.13，升级至兼容版本。

### 新增

- 应用图标（`assets/icon.ico`）及图标生成脚本（`tools/gen_icon.py`）。
- `build.bat` 打包脚本，封装 PyInstaller 构建命令。
- `start.bat` 启动脚本。
- 单实例互斥锁（`Global\OmniReaderLite_SingleInstance`），防止多开。
- 全局异常捕获钩子（`sys.excepthook` + Windows MessageBox），运行时异常弹窗而非闪退。

### 变更

- HiDPI 缩放策略设为 `PassThrough`，高分辨率下文字更清晰。
- PDF 裁边默认模式改为逐页独立裁边（`CROP_MODE_PER_PAGE`）。

---

## [1.0.0] - 2026-06-02

### 新增

- **P0-01 多格式解析**：支持 EPUB / PDF / MOBI / AZW3 / TXT 打开与渲染。
- **P0-02 PDF 自适应裁边排版**：自动检测页面白边，裁剪后内容区域填满阅读窗口。
- **P0-03 PDF 连续滚动模式**：裁边后上下页垂直连续排列，页间 4px 灰色分隔线。
- **P0-03a PDF 整行连续翻页**：文字版 PDF 按完整文字行翻页，底部半行以遮罩隐藏。
- **P0-04 阅读进度记忆**：每本书记录最后阅读位置，下次打开自动跳转。
- **P0-05 键盘翻页**：Space / PageDown / PageUp / ↑ / ↓ 统一路由到翻页。
- **P0-06 便携绿色运行**：不写注册表，所有数据存于程序目录。
- **P0-07 Windows 10/11 兼容**：支持 Win10 1903+ 及 Win11，含受保护目录路径降级。
- **P0-08 HiDPI 清晰渲染**：devicePixelRatio 感知渲染 + 1.5x 超采样。
- **P1-01 自定义字体**：系统字体扫描 + 手动导入 .ttf/.otf。
- **P1-02 字号调节**：JumpSlider 滑块 10–36pt，点击即跳。
- **P1-03 书签管理**：添加/删除/重命名书签，导航栏列出全部书签。
- **P1-04 批注与高亮划线**：高亮四色可选（黄/蓝/绿/红），批注文字持久化。
- **P1-05 导航栏**：目录树 + 书签列表两个 Tab。
- **P1-06 侧栏全文搜索**：后台线程搜索，结果含页码 + 上下文高亮。
- **P1-07 EPUB 全书连续阅读**：全书 HTML 一次加载，章间无缝连续滚动。
- **P1-08 多种缩放模式**：适合页面 / 适合宽度 / 适合内容 / 自定义百分比。
- **P1-09 PDF 裁边模式可选**：逐页独立裁边 vs 全书统一裁边（取内容并集）。
- **P1-10 三种主题**：浅色（light）/ 深色（dark）/ 护眼（sepia）。
- **P1-11 阅读历史**：最近 10 本书，一键重新打开。
- **NF-01 ~ NF-15**：便携路径降级、EPUB spine 顺序、SVG 兼容、图片路径修正、字体 CSS 优先级、TXT 编码检测、亚像素对齐、全局异常捕获、整行翻页行对齐、滑块点击即跳、懒渲染视口缓冲、裁边结果缓存、裁边阈值固化、全书统一裁边取并集、裁边后台线程计算。
- 项目初始源码（27 个 .py 源文件 + 3 个测试文件 + 图标工具）。
- `requirements.txt` 依赖声明。
- `build.spec` PyInstaller 打包配置。

---

[Unreleased]: #
[1.2.0]: #120---2026-07-31
[1.1.0]: #110---2026-07-20
[1.0.0]: #100---2026-06-02
