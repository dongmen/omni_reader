# 测试报告 — OmniReader Lite 翻页一致性回归

> 版本 v1.2 | 更新 2026-07-31 | 状态 发布 | 负责 QA 工程师

## 基本信息
- 被测模块：`src/ui/reader_view.py`（导航键事件过滤器、翻页路由、底部半行遮罩、画布背景主题化）
- 测试文件：
  - `tests/test_page_turn_consistency.py`（87 项）
  - `tests/test_reader_view_theme_background.py`（3 项）
- 运行环境：Windows 10, Python 3.13.14, pytest 9.1.1, venv 隔离环境
- 运行命令：`cd omni_reader && QT_QPA_PLATFORM=offscreen venv/Scripts/python.exe -m pytest tests/ -v`

## Summary
- 总用例数：90  |  通过：90  |  失败：0
- 估算覆盖率要点：事件过滤器拦截逻辑、EPUB/TXT 整行翻页步长一致性、`_snap_scroll_to_line` 只向上对齐、PDF 行级翻页（`_pdf_lines`）、扫描版 PDF 连续滚动回退、底部半行遮罩（文字版 & 扫描版 & 文本模式）、画布背景跟随主题（INC-12）均已覆盖
- 路由判定：**NoOne（全部通过，未发现源码 Bug）**
- 轮次：Round 1（全部通过，一次过）

## 翻页行为（当前实现）

### 文字版 PDF
走 `_pdf_lines` 行表精确翻页（`next_page` / `prev_page` 中的行级分支）：
- **next_page**：取 `_pdf_last_fully_visible_index(top, vp)` 得最后一条完整可见行，目标滚动位置 = 下一条行（`last_full + 1`）的行顶；若越界则跳到 `vbar.maximum()`。保证前进、无重叠、不丢内容。
- **prev_page**：取 `_pdf_first_visible_line_index(top)` 得视口顶所在行索引 `k`，按可见行数 `n_visible` 回退到 `k - n_visible` 行的行顶；首行回退到 `0`。

### 扫描版 PDF（无文字行）
`_pdf_lines` 为空时回退到连续滚动分支：
- **next_page**：`min(top + vp, vbar.maximum())` — 按视口高度连续向下滚动一个整屏，可跨页接续，不截断于页底。
- **prev_page**：`max(top - vp, 0)` — 按视口高度连续向上滚动一个整屏，可跨页接续，不越界为负。

### EPUB/TXT 模式
走 `handle_key_navigation` 的文本分支：forward（Space/PageDown/Down）与 backward（PageUp/Up）按整行步长 `setValue(value ± lines_per_page * line_h)` 翻页，翻页后调用 `_snap_scroll_to_line()` 对齐行顶。Home/End 分别跳到 `0` / `maximum`。

## 底部半行遮罩

### 扫描版 PDF 遮罩
- `_estimate_scanned_pdf_line_height(top)`：优先用当前可见页高度 / 40 估算行高，结果夹在 `[16, 40]` 区间；页面布局缺失时回退 `constants.DEFAULT_SCANNED_PDF_LINE_HEIGHT`（=28）。
- `_update_pdf_line_mask` 空行分支：`partial = (top + vp) % line_h`，若 `partial > 0` 则绘制矩形覆盖 `[view_bottom - partial, view_bottom]`，颜色取 `get_reader_background_color(theme, for_text=False)`。

### 文字版 PDF 遮罩
- `_update_pdf_line_mask` 行表分支：基于 `_pdf_lines` 精确计算最后一条完整可见行的底部 `clip_bottom`，遮罩覆盖 `[clip_bottom, view_bottom]`，颜色同上（`for_text=False`）。

### 文本模式（EPUB/TXT）遮罩
- `_text_mask_widget`（QLabel）+ `_update_text_line_mask`：计算视口底部不足一行的余数 `partial = (top + vp) % line_h`，遮罩覆盖视口底部 `[h - partial, h]`，颜色取 `get_reader_background_color(theme, for_text=True)`。

## 画布背景跟随主题（INC-12）
- `_apply_graphics_view_theme_background(theme)`：依据 `get_reader_background_color(theme, for_text=False)` 设置画布（QGraphicsView）背景色，替代旧实现的硬编码 `#808080`，确保画布背景与 PDF 底部半行遮罩取同一套颜色、无色差 bar。
- `set_theme()` 中调用此方法，切换主题即时生效。

## 覆盖的测试点

### 1. 事件过滤器拦截（TestNavEventFilter，12 项）
- `test_event_filter_intercepts_each_nav_key[7 个键]`：NAV_KEYS 中每个键对 `_text_browser` / `_text_browser.viewport()` / `_graphics_view` / `_graphics_view.viewport()` 调用 `eventFilter` 均返回 True。
- `test_event_filter_passes_non_nav_keys`：Key_A / Key_Return 等非导航键返回 False，且 `handle_key_navigation` 不被调用。
- `test_event_filter_ignores_non_keypress_events`：非 KeyPress 事件（Resize）返回 False。
- `test_event_filter_relays_correct_key_to_handler`：拦截导航键时确实以正确 key 调用 `handle_key_navigation`。
- `test_event_filter_returns_false_when_handler_declines`：handler 返回 False 时事件放行（兜底原生处理）。
- `test_nav_keys_frozenset_is_complete`：`NAV_KEYS` 恰好为 7 个预期键。

### 2. EPUB/TXT 模式整行翻页（TestTextModeRouting，7 项）
- `test_forward_keys_scroll_by_whole_line_step[3 个键]`：Space/PageDown/Down → `vbar.setValue(value + step)`，step = `lines_per_page * line_h`（行高整数倍），翻页后调用 `_snap_scroll_to_line()`。
- `test_backward_keys_scroll_by_whole_line_step[2 个键]`：PageUp/Up → `vbar.setValue(value - step)`，步长同为行高整数倍。
- `test_home_end_setvalue_in_text_mode`：Home → `setValue(0)`，End → `setValue(maximum)`。
- `test_non_nav_keys_not_handled_in_text_mode`：非导航键不被处理，不触发任何滚动。

### 3. _snap_scroll_to_line 只向上对齐（TestSnapScrollNoPushDown，6 项）
- `test_snap_aligns_to_visual_line_top`：视口顶部落在一行中间 → 向上对齐到视觉行行顶（`block_top + line_y`），而非 block 顶。
- `test_snap_does_not_push_down_when_line_top_above_current`：`line_top > 当前值`（对齐良好）→ 不调用 `setValue`（不向下推）。
- `test_snap_uses_block_top_when_first_visual_line`：光标落在 block 首行（`line_y=0`）时，`line_top == block_top`。
- `test_snap_returns_early_when_no_document`：无 document 时直接返回。
- `test_snap_returns_early_when_block_invalid`：block 无效时直接返回。
- `test_snap_returns_early_when_no_layout`：无 layout 时直接返回。

### 4. PDF 模式翻页路由（TestPdfModeUnaffected，6 项）
- `test_forward_keys_route_to_next_page[3 个键]`：Space/PageDown/Down → `next_page()`。
- `test_backward_keys_route_to_prev_page[2 个键]`：PageUp/Up → `prev_page()`。
- `test_pdf_home_end_route_to_go_to_page`：Home → `go_to_page(0)`，End → `go_to_page(page_count-1)`。

### 5. PDF 扫描版连续滚动步长一致性（TestPdfModeNoOverlapStep，4 项）
- `test_space_and_pagedown_share_same_full_step`：Space 与 PageDown 从同一初始位置出发落点一致（连续滚动一个视口高）。
- `test_pdf_down_maps_to_next_page_like_space`：Down 同样走 `next_page()`，落点一致。
- `test_pdf_pageup_and_up_map_to_prev_page`：PageUp/Up 走 `prev_page()`，落点为上一页精确 y。
- `test_pdf_home_and_end_route_to_go_to_page`：Home/End 分别跳到第 0 页与最后 1 页。

### 6. PDF 连续翻页零重叠（TestPdfContinuousNoOverlap，1 项）
- `test_continuous_forward_backward_full_step_no_overlap`：连续前进 N 次再后退 N 次：每步滚动 exactly 一个视口高，页码单调推进，往返后回到原点（无漂移）。

### 7. PDF 页边界翻页 / 连续滚动专项（TestPdfPageBoundaryNoHalfLine，10 项）
- 高页连续滚动一个视口高（可跨页）；连续滚动再前进不跳过内容；prev 对称回退；prev 连续后退一个视口高；首页 prev 不越界；末页 next 连续滚动；空 `_page_layouts` 不崩溃；每步前进恰好一个视口高；往返无漂移（混合页高）；零重叠不变量。

### 8. 整行翻页专项不变量（TestWholeLinePagingInvariants，17 项）
- 步长落在行网格上（4 组行高/视口参数化）；底部无半行（顶部/底部均在行边界，6 组初始值参数化）；snap 只向上无重叠；snap 绝不向下推；往返无漂移（4 组初始值参数化）。

### 9. PDF 按整行翻页 + 底部半行遮罩（TestPdfWholeLinePaging，16 项）
- 前进到下一行顶（vp 为行高整数倍，无遮罩）；底部半行遮罩覆盖正确区间；前进后遮罩跟随更新；无重叠不变量；后退 N 行；往返无漂移；首行后退不越界；末行前进到 maximum；行表为空回退连续滚动 + 扫描版遮罩；遮罩隐藏（行表空 / 无完整行 / 整行填满视口）；`_rebuild_pdf_lines` 行表构建；`_rebuild_pdf_lines` 跳过无文字页；二分查找行索引；最后完整可见行索引。

### 10. get_page_line_tops 单元测试（TestGetPageLineTops，8 项）
- 基本行顶提取（无裁边）；裁边过滤；去重（近重复合并）；缓存命中；无文字返回空；`_doc` 为 None；页码越界；多 block 行混合。

### 11. 画布背景跟随主题（TestReaderViewThemeBackground，3 项）
- `test_canvas_background_follows_theme_on_set_theme`：切换 light/dark/sepia 主题后，画布背景色即时更新为对应主题色，不残留硬编码灰色 `#808080`。
- `test_canvas_background_matches_pdf_mask_color`：画布背景色与 PDF 底部半行遮罩取同一套颜色（`for_text=False`），无色差 bar。
- `test_canvas_background_initialized_to_default_theme`：构造时画布背景初始化为默认主题（light）色。

## 发现的问题
**无源码 Bug。** 90 项用例全部通过，Round 1 一次过。

## 测试方法说明（offscreen 资源处理）
offscreen 平台下 `QTextBrowser` / `QGraphicsView` 的真实滚动条 `pageStep()` 与最大值不可靠，无法稳定验证像素级滚动高度。因此采用**受控滚动条替身**（有状态 `setValue` / `value`，记录 delta）确定性验证"路由一致性"与"步长计算一致"，而非依赖真实像素渲染。EPUB/TXT 测试使用 `patch.object(rv_mod, 'isinstance', ...)` 临时进入文本分支；PDF 测试使用真实 `PdfRenderer` 保证 `isinstance` 走 PDF 分支。`get_page_line_tops` 单元测试用 mock `_doc` + 假页 + 受控 `get_text("dict")` 返回值驱动。

## 结论
翻页一致性修复生效：PageDown、空格、方向键、Home、End 在 TXT/EPUB 与 PDF 两种模式下均统一走 `handle_key_navigation`。文字版 PDF 走 `_pdf_lines` 行表精确翻页；扫描版 PDF 回退到连续滚动（`top ± vp`）。底部半行遮罩在三种模式（文字版 PDF / 扫描版 PDF / EPUB-TXT）下均正确跟随主题背景色。画布背景跟随主题（INC-12）。无 `PAGE_TURN_OVERLAP` 残留。回归通过。

## 交叉引用
- 技术设计文档：[../../docs/TDD.md](../../docs/TDD.md)
- QA 测试报告：[../../docs/QA_REPORT.md](../../docs/QA_REPORT.md)
