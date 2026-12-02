# OmniReader Lite — 需求/设计文档不一致点清单（v1.2 → v1.3）

> 编制：主理人 齐活林｜日期：2026-08-24
> 依据：当前代码实际状态 `crop-ab-fix` 分支（含 `8c820a9` 半行/翻页修复、`66adb26`/`8d53bb0` A+B 裁边修复）
> 范围：PRD.md（v1.2）、TDD.md（v1.2）、QA_REPORT.md（v1.2）、ARCHITECTURE.md（v1.1）
> 目的：列出文档与代码**已落地实现**之间的不一致，作为本轮文档修订（v1.3）的输入。
>
> **⚠️ 后续补充（2026-08-24，`fix-halfline-actual` 分支 / 提交 `1aa4bf5`）**：用户实测反馈"真实使用下页末半行、下一页未回退多显示半行"仍复现——根因是 `8c820a9` 的半行修复**仅在翻页键触发、且扫描版 snap 锚定场景原点**。已在 `1aa4bf5` 进一步扩展：① 自由滚动停止 200ms 后 settle-snap 对齐；② 扫描版 snap 改为按**当前页顶**锚定；③ `next_page`/`prev_page` 按**当前可见页**是否含文字行分支（混合文档停在扫描页走扫描路径）；④ 文字 PDF 自由滚动向上对齐最近行顶。本文档 #4 的"代码实际"公式（`top - (top % line_h)`）即被该提交推翻，v1.3 文档已同步更正为页顶锚定公式并补自由滚动说明。详见 TDD §8.4.2、PRD §5.8、QA_REPORT §1/§4.2。

---

## 概要

文档于 2026-07-30/31 定稿（v1.2），但此后有两批实质性代码改动**完全未反映到文档**：

1. **半行/翻页修复（`8c820a9`，2026-08-21）**：修正文字 PDF 行表末行底误用页底导致的 over-hide bug；扫描版 PDF 翻页后顶部对齐估算行网格，保证下一页首行完整。
2. **A+B 裁边修复（`66adb26`/`8d53bb0`，2026-08-21）**：裁边边缘判定由"首个非白像素"改为"内容密度阈值"，过滤页缘孤立噪点（如 p141 左缘 5px 伪影）；新增 `get_crop_rect` 逐页/全局安全网。

结果：文档多处把**已修复的 bug** 当成设计规范、把**已被替换的算法**当成现行算法。共梳理出 **11 项不一致**，其中 **#1/#3/#4/#5 为功能性严重不符**（影响读者对产品行为的正确理解与复现），**#2/#6/#7 为新增能力未文档化**，其余为版本/计数/措辞类。

---

## 不一致明细

### #1 裁边边缘判定算法：文档与代码完全相反（严重）
- **文档现状**
  - PRD §5.6 步骤 3：「四边扫描空白像素：阈值 `CROP_WHITE_THRESHOLD = 240`，**某边连续行/列像素均 ≥ 阈值即判定为空白**」
  - TDD §4.2.2 步骤 3：「上边：逐行检查所有像素是否 ≥ `CROP_WHITE_THRESHOLD`(240)」
  - TDD §8.1 伪代码：`if np.any(gray[row, :] < threshold): break`
- **代码实际（A+B，`pdf_renderer.py::_compute_page_crop`）**：
  - 四边判定改为「该边**非白像素数量达到最小内容阈值**才认定为内容」：
    ```python
    min_content_row = max(CROP_MIN_CONTENT_PIXELS, int(width  * CROP_MIN_CONTENT_RATIO))
    min_content_col = max(CROP_MIN_CONTENT_PIXELS, int(height * CROP_MIN_CONTENT_RATIO))
    if np.count_nonzero(gray[row, :] < threshold) >= min_content_row:  # 上/下
    if np.count_nonzero(gray[:, col] < threshold) >= min_content_col:  # 左/右
    ```
  - 旧 `np.any` 会把页缘 1 个孤立灰像素（如 p141 左缘 5px 噪点）误判为"该列有内容"→ 不裁白边；`count_nonzero` 阈值（默认 8）过滤掉此类噪点。
- **影响**：文档描述的算法是 A+B 修复**之前**的版本，且正是被修复的缺陷。按文档复现会得到"白边裁不掉"的旧行为，与产品实际表现相反。
- **处置**：PRD §5.6、TDD §4.2.2 步骤 3、TDD §8.1 伪代码均须改为密度阈值描述（见 v1.3 修订）。

### #2 裁边新增常量未文档化（中等）
- **缺失常量**：`CROP_MIN_CONTENT_RATIO: float = 0.01`、`CROP_MIN_CONTENT_PIXELS: int = 8`（位于 `constants.py`，紧邻 `CROP_SAFETY_MARGIN`）。
- **文档现状**：PRD NF-13 仅列 `CROP_WHITE_THRESHOLD=240`、`CROP_SAFETY_MARGIN=2`；TDD §3.1 Constants 类图仅列 `CROP_WHITE_THRESHOLD`/`CROP_SAFETY_MARGIN`。
- **处置**：PRD NF-13、TDD Constants 类图补充这两个固定参数及语义（"内容像素占比阈值 / 绝对下限，防窄维度阈值过小"）。

### #3 行表末行底描述仍是"被修复的 bug"（严重）
- **文档现状**：TDD §8.7.2「`bottom_scene = 下一行 top_scene（**末行取 page_bottom**）`」；PRD §5.8.1 / TDD §4.2.4 B 暗含"末行底 = 页底"逻辑。
- **代码实际（半行修复，`reader_view.py::_rebuild_pdf_lines`）**：
  - 改为使用**真实行底** `bottom_scene = int(page_top + rel_bottom * scale)`，其中 `(rel_top, rel_bottom)` 来自新增 `get_page_line_spans`（取 line bbox 真实 `y1`）；
  - **删除**了"末行底 = page_bottom"特例（该特例会让末行底被写成含裁边白边的页底，> 真实文字底，导致遮罩误遮已完整的末行——即 over-hide bug）。
- **影响**：文档把已修复的 over-hide bug 当成设计规范描述，误导维护者。
- **处置**：TDD §8.7.2 改为"末行底取真实文字行底（来自 `get_page_line_spans`），不再回退到 page_bottom"；PRD §5.8.1 相应措辞修正。

### #4 扫描版 PDF 翻页首行对齐新方法未文档化（严重）
- **文档现状**：TDD §8.4.2、§4.2.4 D 描述扫描版回退为 `min(top+vp, maximum)` / `max(top-vp, 0)`（整屏前进/后退），**无对齐步骤**。
- **代码实际（`8c820a9`，已被 `1aa4bf5` 推翻并扩展）**：
  - 当时新增 `_snap_scanned_top_to_line(top) = top - (top % line_h)`，`line_h` 来自 `_estimate_scanned_pdf_line_height`（优先页高/40，回退 `DEFAULT_SCANNED_PDF_LINE_HEIGHT=28`，夹 [16,40]）。
  - `next_page` 回退分支：`new_top = min(top+vp, max)` 后 `snapped = _snap_scanned_top_to_line(new_top); if snapped > top: new_top = snapped`；`prev_page` 同理。
  - 目的：翻到下一页时其**首行绝不能仍是半行**，需倒退约半行到一行确保首行完整（用户明确约束）。
- **⚠️ 该公式在 `1aa4bf5` 已被推翻**：用户实测"真实使用下仍复现半行"证明 `8c820a9` 的 snap 锚定**场景原点（0）**而非页顶，且**仅在翻页键触发、自由滚动不 snap**。`1aa4bf5` 改为 `_snap_scanned_top_to_line(top) = page_top + (offset - offset % line_h)`（按当前页顶锚定），并新增自由滚动 settle-snap + 按当前可见页分支。v1.3 文档已按 `1aa4bf5` 现状更正。
- **影响**：扫描版"下一页首行完整"这一关键行为在文档中完全缺失，无法据文档理解/验证该特性。
- **处置**：TDD §8.4.2 / §4.2.4 D 补 snap 对齐步骤（按页顶锚定）；PRD §5.8 补对应需求与自由滚动说明（见 #5）。

### #5 新需求"下一页首行必须完整"未写入 PRD（严重）
- **用户明确约束（本次对话）**："对于不能正确遮掉末尾半行的文件类型：可以退一步，我能忍受显示末尾存在半行的情况，但**不能下一页的首行也显示半行**……下一页的要倒退多显示大约半行到一行的内容，确保这一行能完整显示。"
- **文档现状**：PRD NF-09 / P0-03a / §5.8 仅有"底部半行遮罩""翻页从被遮行行顶接续"，**未写入"翻页后首行必须完整对齐"这一约束**，尤其对扫描版 PDF。
- **处置**：在 NF-09 / P0-03a / §5.8 显式补充该约束（技术允许时首行完整；扫描版以 snap 对齐实现）。

### #6 `get_page_line_spans` 新方法未文档化（中等）
- **文档现状**：TDD §8.7.1 仅文档化 `get_page_line_tops(page) -> list[float]`；PdfRenderer 类图（§3.1）仅列 `get_page_line_tops`。
- **代码实际**：新增 `get_page_line_spans(page) -> list[tuple[float,float]]`（真实 `(rel_top, rel_bottom)`），且 `_rebuild_pdf_lines` 已改调它；`get_page_line_tops` 退化为 `get_page_line_spans` 的薄封装（保持 `list[float]` 契约，旧测试不变）。
- **处置**：TDD §8.7.1 补 `get_page_line_spans` 文档；§3.1 PdfRenderer 类图增列该方法。

### #7 `get_crop_rect` 逐页/全局安全网（B 修复）未文档化（低）
- **文档现状**：PRD/TDD 均未提及 `get_crop_rect` 的 per_page 分支行为。
- **代码实际（A+B，`pdf_renderer.py::get_crop_rect`）**：per_page 分支返回 `crop = [max(per[i], glob[i]) for i in range(4)]`（逐页裁边不低于保守全局下界）。
- **诚实说明（QA 结论）**：当前管线中 `_compute_global_crop` 对四边取 min（最保守），对任意已缓存页恒有 `glob[i] <= per[i]`，故此处 `max` 是 **no-op**；仅对"页 key 缺缓存（默认 `[0,0,0,0]`）"时抬升到全局下界兜底。代码注释已标注。
- **处置**：PRD/TDD 在裁边模式章节补一句说明该安全网及其 no-op 现状（避免读者误以为 B 修了具体页面）。

### #8 QA 报告测试计数过时（中等）
- **文档现状**：QA_REPORT.md 称「**175** passed」「TestPdfRenderer 12/12」。
- **代码实际**：A+B 新增 4 个测试（噪点过滤 / 安全网 / 常量 / 阈值轴向守护），半行修复 (`8c820a9`) 新增 `TestLastLineNotOverHidden`、`TestScannedNextPageSnap`；`1aa4bf5` 再增 `TestHalfLineFreeScrollFixes` 4 项 + 调整 1 项落点，此后计数持续演进——A+B 裁边 4 项、半行修复 2 项、自由滚动 4 项、扫描版行高 11 项、EPUB 精确翻页 27 项、MOBI/AZW3 图片 54 项、Markdown 14 项等。**2026-09-04 实测全量 393 项全部通过**（16 个测试文件）。
- **处置**：QA_REPORT 测试总数与分布已更新为 **393**，并补齐此前缺失的 `test_epub_image_resource`(54) / `test_markdown_renderer`(14) / `test_mobi_support`(13) / `test_epub_large_image_pageturn`(4) 四行。

### #9 PRD 待确认项 Q10 / Q11 实际已解决（低）
- **Q10**："TDD 尚未记录 INC-12，需同步更新 TDD？" —— TDD §10.4 已含 INC-12（✅ 已修复）。应关闭。
- **Q11**："TDD 当前版本为 v1.1，需对齐至 v1.2？" —— TDD 当前为 **v1.2**。应关闭。
- **处置**：PRD §7 将 Q10/Q11 标记为 ✅ 已解决。

### #10 ARCHITECTURE §6 默认裁边模式与 PRD 矛盾（中等）
- **ARCHITECTURE §6 #1**："默认**全书统一裁边**（取内容区域并集，最保守）"。
- **PRD P1-09 / §5.6 设置图**：默认**逐页独立裁边**（`CROP_MODE_PER_PAGE`，图中 ● 选中"逐页独立裁边"）；代码 `DEFAULT_CROP_MODE = per_page` 一致。
- **处置**：ARCHITECTURE §6 #1 改为"默认逐页独立裁边，提供全书统一切换"。

### #11 文档版本整体停滞（低）
- 四份文档最新为 2026-07-30/31，而 A+B 与半行修复均于 **2026-08-21** 落地，未在任何文档反映。
- **处置**：PRD/TDD/QA_REPORT 升 v1.3，ARCHITECTURE 升 v1.2，修订记录补 2026-08-21 两批修复与 2026-08-24 文档校准。

---

## 修订映射（本轮 v1.3 动作）

| 不一致 | 修订文件 | 动作 |
|--------|---------|------|
| #1 | PRD §5.6 / TDD §4.2.2 / §8.1 | 裁边算法改为"内容密度阈值" |
| #2 | PRD NF-13 / TDD §3.1 类图 | 补 `CROP_MIN_CONTENT_RATIO`/`PIXELS` |
| #3 | TDD §8.7.2 / PRD §5.8.1 | 末行真实底，删 page_bottom 特例 |
| #4 | TDD §8.4.2 / §4.2.4 D / PRD §5.8 | 扫描版翻页 snap 对齐 |
| #5 | PRD NF-09 / P0-03a / §5.8 | 补"下一页首行必须完整" |
| #6 | TDD §8.7.1 / §3.1 类图 | 补 `get_page_line_spans` |
| #7 | PRD §5.6 / TDD §4.2.2 | 补 `get_crop_rect` 安全网（no-op 诚实标注） |
| #8 | QA_REPORT.md | 测试数 175→**393**（2026-09-04 实测，16 文件分布同步） |
| #9 | PRD §7 | 关闭 Q10/Q11 |
| #10 | ARCHITECTURE §6 | 默认模式改为逐页独立 |
| #11 | 全部四份 | 升 v1.3 / v1.2 + 修订记录 |

> 注：所有修订以实际源码为准，修订后由主理人交叉核对，不再出现"文档描述 = 旧算法/旧 bug"的情况。

---

# 第二轮审计（2026-09-04，对齐 08-31~09-03 代码变更）

以 master `74f7ba5` 为基准，逐份核对 PRD / TDD / ARCHITECTURE 与现行源码。首轮 #1~#11 已闭环（#8 测试计数于同日 `e277bd4` 更正为 393）。本轮新发现 6 项：

## 概要

| 编号 | 严重度 | 主题 | 根源提交 |
|------|--------|------|---------|
| #12 | 严重 | Markdown (.md) 支持完全未文档化 | `433706b`（09-03） |
| #13 | 中 | `get_crop_rect` 逐页兜底已移除，PRD/TDD 仍描述"max 安全网" | `87c726e`（08-24，晚于当天 10:03 的文档校准） |
| #14 | 中 | MOBI/AZW3 转换方案文档部分滞后（选型表与 4f12436 新增的时序图自相矛盾） | `4f12436`（09-01） |
| #15 | 低 | EPUB 图片管线五缺陷修复未文档化 | `46e2e4c`（09-02） |
| #16 | 低 | EPUB ←/→ 精确前进、大图翻页修复、`TextAnnotationLayer.refresh_item` 未回写 PRD | `fccc109`/`1c1510e`/`749fd6e` |
| #17 | 低 | TDD/ARCHITECTURE 版本头滞后（头标 08-31，实际 09-01 已改） | `4f12436` |

## 明细与处置

- **#12（严重）Markdown 未文档化**：PRD §一 支持格式、P0-01、追溯矩阵；TDD §1 选型表、§2.2 模块表、§4 渲染引擎；ARCHITECTURE 目录树/分层图/分层表均无 Markdown。**处置**：TDD 新增 §4.5（mistune 3.x GFM + Pygments 行内高亮 + `TEXT_MODE_RENDERERS`/`FULL_HTML_RENDERERS` 常量 + `get_toc` 标题层级）；PRD 升 v1.5（支持格式 + P1-12 需求项 + 追溯矩阵行）；ARCHITECTURE 升 v1.7（目录树 + 分层图 MR 节点 + 分层表）。对应 TDD §10.4 **INC-20**。
- **#13（中）裁边安全网描述过时**：`87c726e` 移除 per_page 的 `max(逐页, 全局下界)` 兜底（无白边页把 glob 拉到 0 → 其他页白边残留），但因当天文档校准（90d4541，10:03）先于该提交（11:35）落笔，PRD §5.6、TDD §8.1、TDD INC-13"配套安全网（B）"三处一直描述已删除的行为。**处置**：PRD §5.6 改"逐页独立取值"；TDD §8.1 更正 + INC-13 追记。对应 TDD **INC-21**。
- **#14（中）MOBI 方案文档部分滞后**：`4f12436` 只更新了 TDD 时序图与错误处理表，§1 选型表仍写"外部依赖 calibre、不内嵌"（**与时序图自相矛盾**）、§2.2 模块表 converter.py 仍写"调用 calibre"且缺 `mobi_converter.py` 行、§9 旧行"calibre 不可用时保留原格式"、PRD Q2 未更新。**处置**：TDD 三处更正 + 补模块行；PRD Q2 更新为"内嵌 mobi 库优先、calibre 可选回退"。对应 TDD **INC-22**。
- **#15（低）EPUB 图片管线修复未文档化**：按书哈希隔离临时目录、以文档 href 为基准解析相对路径、manifest 全 image/* 扫描、`<head/>` 展开注入样式、异常不再静默。**处置**：TDD §4.3.1 步骤 5 改写。
- **#16（低）零散行为修复未回写 PRD**：EPUB ←/→ 精确前进（INC-19，TDD 已录、PRD P0-05 未更新）、大图 Space/PageDown 修复（1c1510e）、文本标注刷新修复（749fd6e）。**处置**：均为实现级细节、对外行为契约未变，在 TDD **INC-23** 项内留痕，不单独展开章节。
- **#17（低）版本头滞后**：TDD/ARCHITECTURE 头标 v1.6/08-31 但实际最后修订为 09-01（4f12436）。**处置**：本轮统一升 TDD v1.7 / ARCHITECTURE v1.7（2026-09-04），PRD 升 v1.5，并在 TDD 头部补 v1.7 修订说明。

## 修订映射（第二轮）

| 编号 | 文件与位置 | 动作 |
|------|-----------|------|
| #12 | PRD §一/P0-01/P1-12/8.1、TDD §1/§2.2/§4.5、ARCHITECTURE §2 | 补 Markdown 全链路文档 |
| #13 | PRD §5.6、TDD §8.1、TDD INC-13 | 逐页独立取值；INC-13 补追记 |
| #14 | TDD §1 选型表/§2.2 模块表/§9 错误表、PRD Q2 | 内嵌 mobi 库优先，补 `mobi_converter.py` |
| #15 | TDD §4.3.1 步骤 5 | 图片资源管线五约束 |
| #16 | TDD INC-23 | 留痕（行为契约未变） |
| #17 | TDD/ARCHITECTURE/PRD 版本头 | 统一升版 + 修订说明/记录 |
