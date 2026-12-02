# OmniReader Lite — 标注功能增量架构设计（修订版 v2）

> 文档性质：架构设计稿（只描述结构、接口与交互，不含实现代码）。
> 适用版本：Python 3.13 + PyQt6 6.7.1 + PyMuPDF(fitz)，PyInstaller onedir。
> 首批范围：**仅 PDF**；标注数据存于外部 JSON（`userdata/books/{book_id}.json` 的 `annotations` 字段），**绝不改写原 PDF**。
> 配套：PRD（Alice 产出，任务 #1）+ 本设计（任务 #2）。本文档已合并 PRD 要点。

---

## 0. 决策变更记录（相对初版的关键修正）

初版采用「矩形区域标注 + fitz 词 bbox 命中测试选择层」模型。经用户最终反馈，所有决策点已闭合，以下为相对初版的关键修正：

| # | 初版设计 | 修订版（本稿） |
|---|----------|----------------|
| 1 | 矩形区域标注为主（高亮/划线都画矩形） | **以线段（两点）为主**：划线=`QGraphicsLineItem`（两点），高亮=`QGraphicsRectItem`（矩形底色）；二者**共用同一归一化四元组** `(x0,y0,x1,y1)`，语义随 `annotation_type` 变化 |
| 2 | 依赖 fitz 文字层做「选词」与「词 bbox 命中测试选择层」 | **彻底移除词 bbox 命中测试选择层**；标注几何完全由用户拖拽手势生成 |
| 3 | 交互分两套：「文字版选词」/「扫描版框选」 | **统一一套拖拽手势 + 标注模式门控**；文字版与扫描版手势完全相同 |
| 4 | 浮动工具条 `AnnotationToolbar` 承担选中后操作 | 新增 **`QGraphicsProxyWidget` 末端浮动按钮**（在 `QGraphicsScene` 内锚定在线/矩形末端，随缩放/滚动自动跟随；一次仅一个临时按钮） |
| 5 | 选中即弹工具条（高亮/划线/批注/取消） | 新增 **右键点击已画线/矩形 → 上下文菜单**（删除 / 编辑笔记 / 改高亮色）；通过「拖拽 vs 点击」事件区分与右键画线 |
| 6 | 左键拖拽直接画线 | 明确 **「标注模式」门控（或右键拖拽）作为画线前置**，解决左键拖拽与连续阅读滚动的冲突 |
| 7 | `selected_text` 必填（依赖选词） | `selected_text` **可空**（导出仅显示笔记），保留字段 |
| 8 | 面板常驻 / 导出路径未定 | **`AnnotationPanel` 按需弹出（不常驻）**；导出 Markdown/JSON 到**系统文档库** `QStandardPaths.DocumentsLocation`，文件名 `{书名}_标注.md/.json` |
| 9 | 几何模型模糊 | `Annotation.rect` 字段维持四元组不变，语义随类型变化；`book_manager.Annotation` **加 `rect` 并移除 `start_pos`/`end_pos`** |

---

## 1. PRD 要点合并（设计依据）

1. **功能三件套（一个 Annotation = 几何 + 可选 comment）**
   - 划线（`underline`）：默认工具，拖拽生成线段。
   - 高亮（`highlight`）：矩形底色，保留。
   - 批注/笔记（`comment`）：线的**可选附属字段**，非独立类型；点击末端按钮或右键菜单编写。
2. **几何模型**：线段两点（划线）/ 矩形底色（高亮），均用归一化四元组 `(x0,y0,x1,y1)`（相对裁边内容区 `[0,1]`）。
3. **交互手势（文字版/扫描版统一）**：
   - 必须保留「标注模式」门控（或右键拖拽）作为画线前置，否则左键拖拽与阅读滚动冲突。
   - 标注模式下左键拖拽画线段；右键拖拽作为画线可选快捷通道。
   - 两种格式手势完全相同，不再分「文字版选词 / 扫描版框选」。
4. **末端浮动按钮**：`QGraphicsProxyWidget` 放进 `QGraphicsScene`、锚定在线/矩形末端（scene 坐标），随缩放/滚动自动跟随；线滚出视口按钮自然不可见（满足「翻页后消失」）；继续画线时旧按钮随旧标注引用移除（见 §6 假设 A）。点击按钮弹 `CommentDialog` 写笔记（存同一 Annotation 的 `comment`）。一次仅显一个临时按钮。
5. **删除/编辑**：右键点击已画的线/矩形 → 弹出菜单（删除 / 编辑笔记 / 改高亮色）。区分「右键拖动=画线」与「右键点击=菜单」。
6. **高亮触发**：标注模式内提供工具切换（划线/高亮），默认划线。选高亮后拖拽产生矩形底色。
7. **`selected_text`**：可空；导出只显示笔记。
8. **面板/导出**：按需弹出 `AnnotationPanel`（不常驻）；导出 Markdown/JSON 到系统文档库。
9. **首批范围**：仅 PDF；外部 JSON 层，绝不改原 PDF。

---

## 2. 实现方案（Implementation Approach）

### 2.1 核心技术挑战
- **栅格叠加而非文本层**：PDF 以 `QPixmap` 栅格渲染进 `QGraphicsScene`，无原生文本层。标注是绘制在 scene 上的**几何叠加层**，与原 PDF 解耦（不回写）。
- **坐标稳定性**：标注以「相对裁边内容区 `[0,1]` 的归一化四元组」存储，渲染时由 `reader_view._page_layouts` + `_render_width` 换算为 scene 像素坐标。裁边/缩放/resize 触发 `_layout_pdf_pages()` 后，叠加层必须**重建**（不是平移）。
- **手势冲突**：连续滚动阅读下，左键拖拽默认无选中行为（栅格无文本层）。标注模式门控把「画线」限定在显式模式下，避免与滚动/选择冲突。
- **生命周期管理**：末端 `ProxyWidget` 按钮是临时单例，需随「继续画线 / 翻页 / 销毁标注」正确移除。

### 2.2 框架与库选择（沿用现有栈，不新增第三方依赖）
- **PyQt6 `QGraphicsView` / `QGraphicsScene` / `QGraphicsLineItem` / `QGraphicsRectItem`**：渲染与叠加层基础设施（已有）。
- **`QGraphicsProxyWidget`**：将末端按钮（`QPushButton`）嵌入 scene，实现「锚定在线/矩形末端、随缩放/滚动自动跟随」。**这是本方案相对初版唯一新增的关键 Qt 能力**。
- **`QStandardPaths.DocumentsLocation`**：导出目标目录（系统文档库），跨平台一致。
- **`fitz`**：**本方案不需要**词 bbox 命中测试；`PdfRenderer` 无需新增公开 API（其 `get_page_line_spans` 等仅服务整行翻页，保持不变）。reader_view 已有 `_page_layouts` 与 `_render_width`，坐标换算完全可在 reader_view 内完成，无需向 renderer 暴露新辅助。
- **数据层**：沿用 `annotation_store.py` 的原子写入（`_read_book_data`/`_write_book_data`），仅改造字段。

### 2.3 架构分层
```
MainWindow（标注模式开关 + 导出入口 + 面板容器）
   │
   ├─ ReaderView（PDF 连续滚动容器）
   │     ├─ QGraphicsScene（页面 pixmap + 标注叠加层 + 末端 ProxyWidget 按钮）
   │     ├─ AnnotationOverlay  ← 新增：管理线/矩形 item + 单例末端按钮
   │     └─ 事件过滤（鼠标拖拽/右键 区分 drag vs click）
   │
   ├─ AnnotationToolbar（改造：标注模式工具条：划线/高亮切换 + 取色 + 退出模式）
   ├─ AnnotationPanel  ← 新增：按需弹出，列表 + 导出/删除
   │
   └─ 数据/导出层
         ├─ book_manager.Annotation（改造：+rect，−start_pos/end_pos）
         ├─ annotation_store（改造：rect 读写）
         └─ annotation_exporter  ← 新增：MD/JSON 导出到文档库
```

---

## 3. 数据模型（Data Model）

### 3.1 `book_manager.Annotation` 改造（文件 `src/core/book_manager.py`，dataclass 原位于 **L50–L62**）

设计签名（仅结构，非实现）：
```python
@dataclass
class Annotation:
    annotation_id: str                       # UUID4
    book_id: str
    annotation_type: str                     # "underline" | "highlight"  （移除初版 "comment" 独立类型）
    page: int                                # 0-indexed PDF 页
    rect: tuple[float, float, float, float]  # (x0,y0,x1,y1) 归一化[0,1]，相对裁边内容区
    selected_text: str = ""                  # 可空；导出仅显示笔记
    highlight_color: str = "yellow"          # 键名见 constants.HIGHLIGHT_COLORS
    comment: str = ""                        # 可选附属笔记，非独立类型
    created_at: str = ""                     # ISO 8601 UTC
```
**改动点（精确行号）**：
- **L55** `annotation_type: str  # "highlight"|"underline"|"comment"` → 改为 `"underline"|"highlight"`，并注明 `comment` 已降为字段。
- **L57 `start_pos: float`** 与 **L58 `end_pos: float`** → **删除**，替换为 **`rect: tuple[float, float, float, float]`**（建议插在 `page` 之后、`selected_text` 之前，即原 L56 之后）。
- `selected_text`/`highlight_color`/`comment`/`created_at` 保留（L59–L62 不变）。

**`rect` 语义约定（随 `annotation_type`）**：
- `underline`：四元组为拖拽的**两个端点** `(x0,y0,x1,y1)`（归一化），渲染时画 `QGraphicsLineItem(x0,y0 → x1,y1)`。
- `highlight`：四元组为拖拽**对角两点**，渲染时取 `min/max` 得包围盒，画半透明 `QGraphicsRectItem`。

### 3.2 `annotation_store.py` 改造（文件 `src/core/annotation_store.py`）

| 函数 | 行号范围 | 改动 |
|------|----------|------|
| `load_annotations` | L106–L130 | 构造 `Annotation` 时 **移除 `start_pos`/`end_pos`**（L123–L124），**新增 `rect=ann_data.get("rect", (0,0,0,0))`** |
| `save_annotation` | L133–L173 | `ann_dict`（L149–L159）**移除 `start_pos`/`end_pos`**（L153–L154），**新增 `"rect": annotation.rect`** |
| `delete_annotation` | L176–L188 | 不变 |
| `update_annotation` | L191–L217 | 允许字段白名单（L209–L213）**移除 `start_pos`/`end_pos`，新增 `"rect"`**；`comment`/`highlight_color`/`annotation_type`/`page` 保留 |

> 导出/导入兼容性：旧数据无 `rect` 字段时 `get("rect", (0,0,0,0))` 兜底；`start_pos`/`end_pos` 不强行迁移（首批即新模型）。

### 3.3 颜色常量（沿用 `src/constants.py` **L127–L132** `HIGHLIGHT_COLORS`）
`{"yellow":"#FFF176","blue":"#64B5F6","green":"#81C784","red":"#E57373"}`。`Annotation.highlight_color` 存**键名**（如 `"yellow"`）；划线默认色可用 `"red"` 或复用高亮键，UI 层映射为实际色值。

---

## 4. 选区与交互（Selection & Interaction）

### 4.1 标注模式门控（前置条件）
- `reader_view` 新增状态：`_annotation_mode: bool`（默认 `False`）、`_annotation_tool: str`（默认 `"underline"`）。
- 进入模式：主窗口「标注」开关 → `reader_view.set_annotation_mode(True)`。模式内左键拖拽=画线。
- 右键拖拽作为**画线可选快捷通道**：即便未显式进模式，右键拖拽也直接画线（右键拖拽本身就构成「门控」，不与左键滚动冲突）。

### 4.2 统一拖拽手势（文字版/扫描版完全相同）
- **左键拖拽（仅标注模式内）** 或 **右键拖拽（始终）**：从 `press` 记录起点 scene 坐标，`move` 实时预览临时线/矩形，`release` 提交。
- 提交时：`press` 所在页 = 该标注的 `page`（用 §5 的 `_page_at_scene_y`）；两端 scene 坐标经 `_normalized_for` 转为归一化四元组（clamp 到 `[0,1]`），存 `rect`。
- 默认工具 `underline`；切到 `highlight` 后拖拽生成矩形底色。

### 4.3 右键「拖拽 vs 点击」区分
- `graphics_view` 的 `mousePress` 记录起点 + 时间戳；`mouseRelease` 时：
  - 位移 < **DRAG_THRESHOLD_PX（建议 4px）** 且落在**已有标注 item** 上 → **弹出上下文菜单**（删除 / 编辑笔记 / 改高亮色）。
  - 位移 ≥ 阈值 → 视为**画线**（拖拽手势，见 §4.2）。
- 右键 press 落在**空白**且拖拽 → 画线；右键 press 空白且未拖拽 → 无操作。

### 4.4 末端浮动按钮（`QGraphicsProxyWidget`）
- 每次成功提交一个标注后，在该标注末端（scene 坐标 `(x1,y1)`）放置**唯一** `QGraphicsProxyWidget`（内嵌 `QPushButton`，图标如 ✎）。
- 该按钮 `zValue` 高于线/矩形、低于底部半行遮罩（`_pdf_mask_item` 用 1000，标注 item 用 ~500，按钮用 ~900）。
- 随缩放/滚动自动跟随（因是 scene 坐标图元）；线滚出视口时按钮自然不可见（满足「翻页后消失」）。
- 点击按钮 → 弹 `CommentDialog` → `update_annotation(comment=...)` → 刷新。
- **一次仅一个临时按钮**：开始新拖拽或打开菜单前，先移除旧按钮（见 §6 假设 A）。

---

## 5. 渲染叠加层（Render Overlay）

### 5.1 新增 `src/ui/annotation_overlay.py`：`AnnotationOverlay`
- 持有 `dict[annotation_id, Union[QGraphicsLineItem, QGraphicsRectItem]]` 与单例 `_active_button: Optional[QGraphicsProxyWidget]`。
- 方法（设计级）：
  - `add(ann)`：依 `annotation_type` 调 reader_view 的 `_scene_coords_for(ann.rect, ann.page)` 得到像素坐标，创建 `LineItem` 或 `RectItem`（半透明填充 + 描边色=映射后的 `highlight_color`），`zValue=500`，加入 scene。
  - `remove(annotation_id)` / `clear()`：移除 item（及可能关联的按钮）。
  - `show_end_button(ann)` / `hide_end_button()`：管理单例 ProxyWidget。
  - `rebuild(all_annotations)`：清空并依列表重建（供 `_layout_pdf_pages` 后调用）。

### 5.2 坐标换算辅助（落在 `reader_view`，无需改 `PdfRenderer`）
```python
# 以下为 reader_view 新增方法的"签名 + 语义"，非实现
def _page_at_scene_y(self, scene_y: float) -> int:
    """复用既有 _pdf_anchor_page_index 逻辑（L250–L264），返回 scene_y 所在页索引。"""

def _normalized_for(self, scene_pos: QPointF, page: int) -> tuple[float, float]:
    lay = self._page_layouts[page]
    nx = clamp(scene_pos.x() / self._render_width, 0.0, 1.0)
    ny = clamp((scene_pos.y() - lay["y"]) / lay["height"], 0.0, 1.0)
    return (nx, ny)

def _scene_coords_for(self, rect, page) -> tuple[float, float, float, float]:
    lay = self._page_layouts[page]
    x0 = rect[0] * self._render_width
    y0 = lay["y"] + rect[1] * lay["height"]
    x1 = rect[2] * self._render_width
    y1 = lay["y"] + rect[3] * lay["height"]
    return (x0, y0, x1, y1)
```
> 说明：归一化相对「裁边内容区」，`render_width` 即裁边后内容宽度（像素），`lay["height"]` 即裁边后内容高度（像素），与 `PdfRenderer` 渲染对齐，故换算精确、无需 renderer 暴露新 API。

### 5.3 `reader_view` 关键集成点（精确行号）
- **鼠标事件**：在既有 `eventFilter`（**L1431–L1446**）中扩展，对 `QEvent.Type.MouseButtonPress/Move/Release` 且 `self._renderer` 为 `PdfRenderer` 时，转交新增 `_handle_annotation_mouse_press/move/release`（安装事件过滤的对象已含 `_graphics_view` 与其 viewport，见 `_install_nav_event_filter` **L1414–L1429**）。
- **叠加层重建**：在 `_layout_pdf_pages()` 末尾（`_render_visible_pages()` 之后、约 **L690–L695** 调用 `_rebuild_pdf_lines()`/`_update_pdf_line_mask()` 处）新增 `self._annotation_overlay.rebuild(load_annotations(self._book.book_id))`。这样缩放/裁边/resize 重排后标注随页面重新定位。
- **开书加载**：`open_book()`（**L145–L180**）在 PDF 分支 `_layout_pdf_pages()` 后调用 `rebuild`。
- **关闭书籍**：`close_book()`（**L182–L198**）`scene.clear()` 前先 `self._annotation_overlay.clear()`（避免悬空引用，与 `_pdf_mask_item=None` 同理）。
- **z 层级**：标注 item `zValue=500`，末端按钮 `zValue=900`，底部半行遮罩 `_pdf_mask_item` 维持 `zValue=1000`（见 `_update_pdf_line_mask` L1152/L1185），保证遮罩永远盖住标注、标注盖住页面 pixmap。

---

## 6. 标注模式切换 / 删除编辑 / 面板导出（其余交互）

### 6.1 标注模式工具条（改造 `src/ui/annotation_toolbar.py`）
- 将既有 `AnnotationToolbar`（**L23–L132**）由「选中后浮动条」改为「标注模式常驻工具条」：
  - 工具切换：划线 / 高亮（信号 `tool_changed(str)` 替代原 `underline_requested`/`highlight_requested`）。
  - 高亮取色：沿用 `HIGHLIGHT_COLORS` 下拉（原 L57–L72 颜色菜单保留，改为 `color_changed(str)`）。
  - 「退出标注模式」按钮（新增 `exit_mode_requested`）。
  - 保留 `CommentDialog`（**L135–L167**）不变。
- 该工具条仅在标注模式 `True` 时显示（主窗口统一管理显隐）。

### 6.2 删除 / 编辑（右键菜单，§4.3 触发）
- 菜单项：删除 → `delete_annotation(id, book_id)` + `overlay.remove(id)`；
- 编辑笔记 → `CommentDialog` → `update_annotation(comment=...)`；
- 改高亮色 → 取色子菜单 → `update_annotation(highlight_color=...)` + 重绘该 item。

### 6.3 面板与导出（新增 `src/ui/annotation_panel.py` + `src/core/annotation_exporter.py`）
- `AnnotationPanel`：**不常驻**，主窗口「标注列表」动作触发 `show()`。列出本书标注（页、类型、颜色、笔记摘要），提供：删除、编辑、导出 Markdown、导出 JSON、关闭。信号 `export_requested(fmt: str, book_id: str)`。
- `annotation_exporter`：
  - `export_markdown(book, annotations, dest_dir)` / `export_json(book, annotations, dest_dir)`。
  - 目标目录：`QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)`。
  - 文件名：`{book.title}_标注.md` / `{book.title}_标注.json`（书名含非法字符时做 sanitize）。
  - 导出内容：Markdown 仅含**笔记**（页码 + 类型 + `comment`，`selected_text` 可空故不强制）；JSON 为完整 `Annotation` 列表。

### 6.4 主窗口接入（文件 `src/ui/main_window.py`）
- `_init_toolbar`（**L113–L211**，在 settings 动作 L207–L211 之后）新增：
  - 「标注模式」开关 `QAction`（checkable）→ `reader_view.set_annotation_mode`。
  - 「标注列表」`QAction` → 显示 `AnnotationPanel`。
  - 实例化并持有 `AnnotationToolbar`、`AnnotationPanel`，连接信号。
- `_load_book`（**L379–L419**）：开书后 `reader_view` 内部已 `rebuild` 叠加层（见 §5.3），无需额外调用。

---

## 7. 文件清单与改动点（精确路径 + 行号）

| 文件 | 类型 | 改动点（行号/位置） |
|------|------|--------------------|
| `src/core/book_manager.py` | 改造 | `Annotation` dataclass **L50–L62**：删 `start_pos`(L57)/`end_pos`(L58)，加 `rect`；`annotation_type` 注释改 `"underline"\|"highlight"`（L55） |
| `src/core/annotation_store.py` | 改造 | `load_annotations` L106–L130（去 start/end_pos、加 rect）；`save_annotation` L149–L159（同）；`update_annotation` 白名单 L209–L213（同） |
| `src/ui/reader_view.py` | 改造（核心） | 新增状态/方法；扩展 `eventFilter` L1431–L1446；` _layout_pdf_pages` 末尾 ~L690–L695 调 `rebuild`；`open_book` L145–L180、`close_book` L182–L198 接入；新增坐标换算方法（§5.2） |
| `src/ui/annotation_overlay.py` | **新增** | `AnnotationOverlay`：线/矩形 item 管理 + 单例末端 ProxyWidget 按钮 |
| `src/ui/annotation_toolbar.py` | 改造 | `AnnotationToolbar` L23–L132 改为标注模式工具条（划线/高亮切换 + 取色 + 退出）；保留 `CommentDialog` L135–L167 |
| `src/ui/annotation_panel.py` | **新增** | `AnnotationPanel`：列表 + 删除/编辑/导出，信号 `export_requested` |
| `src/core/annotation_exporter.py` | **新增** | `export_markdown` / `export_json` → `QStandardPaths.DocumentsLocation` |
| `src/ui/main_window.py` | 改造 | `_init_toolbar` L113–L211 后加「标注模式」开关 + 「标注列表」；持有并接线 `AnnotationToolbar`/`AnnotationPanel` |
| `src/constants.py` | 不变 | 沿用 `HIGHLIGHT_COLORS` L127–L132（可选新增 `ANNOTATION_DRAG_THRESHOLD_PX`） |

> `PdfRenderer`（`src/renderers/pdf_renderer.py`）**无需改动**：本方案不依赖词 bbox 命中测试，其 `get_page_line_spans` 等仅服务翻页，保持不变。

---

## 8. 任务分解（T01–T04，线性依赖）

> 依赖链：数据层 → 选区+渲染 → 面板+导出 → 测试。每任务含 ≥3 文件，符合分组原则。

### T01 — 数据层改造（P0，无前置依赖）
- **源文件**：`src/core/book_manager.py`、`src/core/annotation_store.py`
- **内容**：`Annotation` 加 `rect`、移除 `start_pos`/`end_pos`、`annotation_type` 枚举收敛；store 三处读写适配 `rect`。
- **依赖**：无。

### T02 — 选区 + 渲染叠加层（P0，依赖 T01）
- **源文件**：`src/ui/reader_view.py`、`src/ui/annotation_overlay.py`、`src/ui/annotation_toolbar.py`（工具栏改造为模式条）
- **内容**：标注模式门控、统一拖拽手势（左键模式内/右键拖拽）、坐标换算、`LineItem`/`RectItem` 渲染、单例 `ProxyWidget` 末端按钮、`_layout_pdf_pages` 后 `rebuild`、右键 drag/click 区分。
- **依赖**：T01。

### T03 — 面板 + 导出 + 主窗口接入（P1，依赖 T02）
- **源文件**：`src/ui/annotation_panel.py`、`src/core/annotation_exporter.py`、`src/ui/main_window.py`
- **内容**：`AnnotationPanel` 按需弹出（删除/编辑/导出）、Markdown/JSON 导出到文档库、主窗口「标注模式」开关与「标注列表」入口、工具栏接线。
- **依赖**：T02。

### T04 — 测试与集成验证（P1，依赖 T03）
- **源文件**：`tests/test_annotation_*.py`（新增）+ 复用 `tests/` 现有框架
- **内容**：`rect` 归一化↔scene 坐标换算单测；store 增删改；末端按钮单例生命周期；导出文件格式与路径；与既有翻页/缩放/裁边回归（不破坏 `_pdf_lines`/遮罩）。
- **依赖**：T03。

```mermaid
graph LR
    T01[T01 数据层] --> T02[T02 选区+渲染]
    T02 --> T03[T03 面板+导出+接入]
    T03 --> T04[T04 测试]
```

---

## 9. 类图（Mermaid classDiagram）

```mermaid
classDiagram
    class Annotation {
        +str annotation_id
        +str book_id
        +str annotation_type  %% "underline"|"highlight"
        +int page
        +tuple rect  %% (x0,y0,x1,y1) 归一化[0,1]
        +str selected_text
        +str highlight_color
        +str comment
        +str created_at
    }

    class AnnotationStore {
        +load_annotations(book_id) list~Annotation~
        +save_annotation(ann) void
        +delete_annotation(id, book_id) void
        +update_annotation(id, book_id, **kwargs) void
    }

    class ReaderView {
        +bool _annotation_mode
        +str _annotation_tool
        +set_annotation_mode(bool) void
        +set_annotation_tool(str) void
        +_page_at_scene_y(y) int
        +_normalized_for(pos, page) tuple
        +_scene_coords_for(rect, page) tuple
        +eventFilter() bool
    }

    class AnnotationOverlay {
        +dict _items
        +ProxyWidget _active_button
        +add(ann) void
        +remove(id) void
        +rebuild(list) void
        +show_end_button(ann) void
        +hide_end_button() void
    }

    class AnnotationToolbar {
        +tool_changed(str)
        +color_changed(str)
        +exit_mode_requested()
        +show_for_mode() void
    }

    class AnnotationPanel {
        +export_requested(fmt, book_id)
        +show() void
        +populate(list) void
    }

    class AnnotationExporter {
        +export_markdown(book, anns, dest) Path
        +export_json(book, anns, dest) Path
    }

    class CommentDialog {
        +get_comment() str
    }

    class PdfRenderer {
        <<已有·不改>>
    }

    ReaderView "1" *-- "1" AnnotationOverlay : owns
    ReaderView ..> AnnotationStore : uses
    ReaderView ..> CommentDialog : opens
    AnnotationOverlay ..> Annotation : renders
    AnnotationToolbar ..> ReaderView : set_mode/tool
    AnnotationPanel ..> AnnotationExporter : export
    AnnotationPanel ..> AnnotationStore : delete/update
    AnnotationExporter ..> Annotation : reads
    AnnotationStore ..> Annotation : (de)serialize
    MainWindow "1" *-- "1" ReaderView
    MainWindow "1" *-- "1" AnnotationToolbar
    MainWindow "1" *-- "1" AnnotationPanel
```

---

## 10. 时序图（Mermaid sequenceDiagram）

### 10.1 划线创建 + 末端按钮笔记
```mermaid
sequenceDiagram
    participant U as 用户
    participant MW as MainWindow
    participant RV as ReaderView
    participant OL as AnnotationOverlay
    participant ST as AnnotationStore
    participant Dlg as CommentDialog

    U->>MW: 点「标注模式」开关
    MW->>RV: set_annotation_mode(True)
    RV->>MW: 显示 AnnotationToolbar(划线/高亮)
    U->>RV: 标注模式内左键拖拽（press→move→release）
    RV->>RV: _page_at_scene_y + _normalized_for → rect
    RV->>ST: save_annotation(Annotation)
    RV->>OL: add(ann)  %% LineItem/RectItem @ z=500
    RV->>OL: show_end_button(ann)  %% 唯一 ProxyWidget @ z=900
    Note over RV,OL: 翻页/继续画线 → hide_end_button()（旧按钮随旧标注引用移除）
    U->>OL: 点击末端按钮
    OL->>Dlg: open(ann)
    U->>Dlg: 输入笔记并确认
    Dlg->>RV: comment
    RV->>ST: update_annotation(comment=...)
```

### 10.2 右键菜单（删除 / 编辑 / 改色）
```mermaid
sequenceDiagram
    participant U as 用户
    participant RV as ReaderView
    participant OL as AnnotationOverlay
    participant ST as AnnotationStore
    participant Dlg as CommentDialog

    U->>RV: 右键点击已有线/矩形（位移<阈值）
    RV->>RV: 判定为 click（非 drag）
    RV->>U: 弹菜单(删除/编辑笔记/改高亮色)
    alt 删除
        U->>RV: 选「删除」
        RV->>ST: delete_annotation(id, book_id)
        RV->>OL: remove(id)
    else 编辑笔记
        U->>Dlg: 输入并确认
        Dlg->>RV: comment
        RV->>ST: update_annotation(comment=...)
    else 改高亮色
        U->>RV: 选颜色
        RV->>ST: update_annotation(highlight_color=...)
        RV->>OL: remove(id) + add(ann)  %% 重绘
    end
```

### 10.3 导出到系统文档库
```mermaid
sequenceDiagram
    participant U as 用户
    participant MW as MainWindow
    participant AP as AnnotationPanel
    participant ST as AnnotationStore
    participant EX as AnnotationExporter
    participant FS as QStandardPaths.DocumentsLocation

    U->>MW: 点「标注列表」
    MW->>AP: show()
    AP->>ST: load_annotations(book_id)
    ST-->>AP: list[Annotation]
    AP->>U: 渲染列表
    U->>AP: 点「导出 Markdown/JSON」
    AP->>EX: export_markdown/json(book, anns, dest)
    EX->>FS: writableLocation(DocumentsLocation)
    EX->>FS: 写 {书名}_标注.md/.json
    EX-->>U: 完成提示
```

---

## 11. 风险（保留真实风险，移除已拍板项）

> 已拍板项（几何模型、手势统一、ProxyWidget、右键菜单、导出路径等）不再列为风险；以下为仍需工程关注的点。

1. **栅格线段精度 / 坐标稳定性**：标注是 scene 几何叠加层，不嵌入原 PDF。跨缩放/裁边模式重排时依赖 `_page_layouts`+`_render_width` 的归一化↔scene 换算必须稳定，否则线段错位；大缩放比下端点亚像素抖动需 `Antialiasing`（reader_view 已设，L82）。
2. **大书性能**：标注 item 数量随标注数线性增长。建议叠加层也按可见页**懒创建/回收**（类比 `_render_visible_pages` L697–L747），仅渲染当前视口内页的标注，避免一页同显数百条 item 拖慢交互。
3. **`ProxyWidget` 缩放/重排**：按钮锚定 scene 坐标，随缩放/滚动自动跟随（优点）；但其**像素尺寸不随 zoom 缩放**，极端缩放下位置/视觉需校准；`zValue` 须高于线/矩形、低于底部半行遮罩（z=1000），避免被遮罩或页面 pixmap 遮挡。单例生命周期（继续画线/翻页/销毁）须严格管理，防止悬空 `ProxyWidget`。
4. **右键 drag vs click 歧义**：阈值（位移像素 + 可选时长）需调参，避免「想点菜单却画线」或反之。桌面 PDF 首批，触屏无右键暂不考虑（需在 UX 上另给入口）。
5. **裁边模式切换导致旧标注偏移**：`rect` 相对「裁边内容区」，若用户中途改裁边模式（全局/逐页），已存标注归一化坐标会映射到新裁边后的不同像素位置，可能落到白边/错位移。需在 PRD/UX 上确认策略（建议：切换裁边时提示或将旧标注按页重映射/置灰）。见 §12 假设 B。
6. **导出目录权限/命名**：写 `DocumentsLocation` 需处理目录不存在、权限不足、书名含非法文件名字符（sanitize）；并发写入与原子性建议复用 `progress_store` 的临时文件+rename 思路。

---

## 12. 待确认 / 假设（Open Questions & Assumptions）

- **假设 A（末端按钮生命周期）**：「继续画线时旧按钮随旧标注移除」理解为——末端按钮是**临时单例**，绑定「最近创建/激活的标注引用」；开始新拖拽或打开菜单时**移除旧按钮**（旧按钮不再跟踪旧标注），**标注数据本身不删除、全部持久化为叠加层 item**。若产品意图是「画新线即丢弃上一条标注」，需推翻此假设（强烈不建议，会误删用户数据）。
- **假设 B（裁边切换）**：首批实现中，切换裁边模式后旧标注按归一化坐标重新换算显示（可能偏移），不在本稿内做自动重映射；具体 UX 待产品确认（见 §11 风险 5）。
- **假设 C（划线语义）**：`underline` 渲染为拖拽两点的直线段（`QGraphicsLineItem`），非水平下划线；高亮为两点包围盒的矩形底色。若产品期望「划线永远水平贴合文字行」，需改渲染策略（但本方案刻意不依赖文字层，故采用纯线段）。
- **假设 D（跨页拖拽）**：一次拖拽落在一页内；若拖拽跨页（连续滚动），`page` 取拖拽起点所在页，端点 clamp 到该页 `[0,1]`，不跨页拆分。

---

## 13. 附录：设计级接口清单（非实现代码）

- `book_manager.Annotation`：+`rect: tuple[float,float,float,float]`；−`start_pos`/`end_pos`；`annotation_type ∈ {"underline","highlight"}`。
- `annotation_store`：`load/save/delete/update_annotation`（字段含 `rect`，无 `start_pos`/`end_pos`）。
- `reader_view`：
  - 状态 `_annotation_mode: bool`、`_annotation_tool: str`、`_annotation_overlay: AnnotationOverlay`。
  - `set_annotation_mode(bool)`、`set_annotation_tool(str)`。
  - 坐标换算 `_page_at_scene_y` / `_normalized_for` / `_scene_coords_for`。
  - 事件：`eventFilter` 扩展处理 `MouseButtonPress/Move/Release`（PDF + 标注相关）。
  - 重建钩子：`_layout_pdf_pages()` 末尾调 `overlay.rebuild(...)`；`open_book`/`close_book` 接入。
- `annotation_overlay.AnnotationOverlay`：`add`/`remove`/`rebuild`/`show_end_button`/`hide_end_button`。
- `annotation_toolbar.AnnotationToolbar`：信号 `tool_changed(str)`、`color_changed(str)`、`exit_mode_requested()`。
- `annotation_panel.AnnotationPanel`：信号 `export_requested(fmt, book_id)`；`populate(list)`、`show()`。
- `annotation_exporter`：`export_markdown(book, anns, dest_dir) -> Path`、`export_json(book, anns, dest_dir) -> Path`，目标 `QStandardPaths.DocumentsLocation`，文件名 `{title}_标注.md/.json`。
