# GewuProduct HTML 原型运行时、复测落盘与导览契约

本参考文档定义交互原型在 `GewuProduct` Stage 7（`G12-2`）中的双件套物理边界、离线安全策略（CSP）、`proto_replay.py` 双视口无状态复测协议、9 节 `DESIGN.md` 视觉消费以及 `bundle_export.py tour` 离线导览契约。

## 1. 原型双件套职责边界与正式挂载流水线

`GewuProduct` 严格区分「独立可交互 HTML 原型本体」与「微内核 `PT` 台账卡片」，禁止将二者混同或颠倒顺序：

| 产物文件 | 所属路径 | 职责与写入方式 |
| :--- | :--- | :--- |
| 草稿与复测剧本 | `S10-system/tmp/wb-*/prototype.html` 与 `scenarios.json` | 由 ``./gewu.command product tool workbench` open` + `tools/proto_replay.py scaffold` 创建，供 Agent 迭代编写单文件交互原型与测试步骤 |
| **正式独立 HTML 原型** | `G12-prototype/<PT-ID>/prototype.html`（附同目录 `scenarios.json`） | **交互原型唯一正式载体**；在 `tools/proto_replay.py check` 双视口复测通过后，统一由微内核 `put --type prototype --attach entry_html=... --attach scenarios=...` 原子挂载（`0644`） |
| **`PT` 元数据台账卡** | `G12-prototype/PT-xxxx-<标题>.md` | 经 `./gewu.command product put --type prototype` 写入，由 `attachments` 自动计算 16 位 `latest_revision`，正文仅记录覆盖页面锚点、多态分支与复测结论 |
| 离线原型导览 | `M03-exports/tours/TOUR-<SPEC-ID>.html`（或 `PRODUCT-TOUR.html`） | 由 `packs/bundle-export/scripts/bundle_export.py tour` 读取已挂载的 `PT` 原型编译输出至 `M03-exports/tours/` |

- **两条硬红线**：
  1. **禁止纯 `.md` 伪原型**：未挂载独立 `.html` 伴生文件（例如只建 `PT-xxxx.md` 文字说明或在 Markdown 代码块内塞片段）会被 `G12` `hooks/check_proto_dom.py` 直接拦截。
  2. **禁止先建空 `PT` 卡占位**：须先完成 `PG.anchors` 建模，再在 `workbench` 完成 HTML 编写并通过 `proto_replay.py check` 复测，最后执行 `put --type prototype --attach entry_html=... --attach scenarios=...` 入账并挂入 `SPEC.member_ids`。

## 2. 锚点契约与 9 节 `DESIGN.md` 主题消费规范

编写原型 HTML/CSS/JS 时遵守以下兼容约定：

1. **全产品唯一锚点直达**：包内 `PG.anchors` 声明的每个锚点（如 `pg-review-filter`）必须在原型 HTML 中拥有同名 DOM `id="pg-review-filter"`（或 `data-anchor="pg-review-filter"`），且单文件 HTML 内严禁出现重复 `id`。
2. **多视图路由与弹层切换**：单文件内多页面或抽屉通过内存状态与原生 `<dialog>`（`showModal()` / `close()`）切换，关闭弹层后归还触发按钮焦点。
3. **消费 `THM-xxxx` `DESIGN.md` 规范**：读取 `SPEC.theme_id` 指向的 `THM` 卡片正文（或其伴生 `G09-components/themes/<THM-ID>/DESIGN.md`）中的第 2 节调色板（Color Palette & Roles）、第 3 节字阶排版表（Typography Rules）、第 4 节组件样式与第 5 节布局间距，映射为内联 `<style>` 中的语义 CSS 变量。
4. **单页自洽**：交付给研发的 `G12-prototype/<PT-ID>/prototype.html` 本体保持纯净业务界面，零外部依赖。

## 3. 严格离线 CSP 契约

`tools/proto_replay.py` 以隔离无头浏览器环境或静态 AST DOM 检查器验证原型时，拦截所有外部网络请求并强制执行如下 Content-Security-Policy 边界：

```text
default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; connect-src 'none'
```

由此对应五项硬约束：

1. **单文件自足**：全部样式内联于 `<style>`，全部交互逻辑内联于 `<script>`，零外部 `<link href="http...">` 或 `<script src="...">`。
2. **零外部字体与 CDN**：禁止引用在线字体服务、CDN 图标库或前端框架外链；字体统一采用系统无衬线字体栈。
3. **图标与图像离线化**：图标采用内联 `<svg aria-hidden="true">`；插图使用内联 SVG 或 `data:` URI，语义图像必带 `alt`。
4. **零网络调用**：禁止 `fetch`、`XMLHttpRequest`、`WebSocket`；查询、筛选、新增、编辑、校验与状态切换全部由内存 JSON 与同步纯函数驱动。
5. **安全渲染**：动态用户输入优先写入 `textContent` 或经显式 HTML 转义函数处理，避免直接拼接未转义字符串至 `innerHTML`。

## 4. `proto_replay.py` 与 `scenarios.json` 双视口复测契约

`proto_replay.py check` 在 `1440 × 900` 与 `1280 × 600` 双视口下执行 `scenarios.json`，同时捕获未处理 JS 运行时异常（`pageerror`）与整页横向溢出。标准剧本格式如下：

```json
{
  "sha256": "9e45fbe4a0c1f202",
  "viewports": [
    { "width": 1440, "height": 900 },
    { "width": 1280, "height": 600 }
  ],
  "steps": [
    { "fill": "#keyword-input", "value": "门户公告" },
    { "click": "查询" },
    { "expect": "#pg-article-table", "state": "visible", "text": "门户公告" },
    { "click": "#btn-open-editor" },
    { "expect": "#pg-article-editor", "state": "open" }
  ]
}
```

编写 HTML 与 `scenarios.json` 对齐以下四项执行细节：

1. **支持的步骤原语**：
   - `{"click": "<按钮文案 | #id | .class>"}`：以 `#` 或 `.` 开头时按 CSS 选择器定位首个元素点击；否则调用 `page.getByRole('button', { name, exact: true }).click()` 精确匹配按钮可访问名；
   - `{"fill": "<CSS 选择器>", "value": "<文本>"}` / `{"select": "<CSS 选择器>", "value": "<选项值>"}` / `{"press": "<按键名>"}`：表单输入、下拉选择与键盘按键（如 `Escape`、`Enter`）；
   - `{"expect": "<CSS 选择器>", "state": "visible" | "hidden" | "open" | "closed", "text": "<预期包含的子串>"}`：等待目标进入可见或隐藏状态，若提供 `text` 则核验归一化文本包含预期子串。
2. **按钮语义与文案唯一性**：通过文案点击的交互入口必须使用真实 `<button type="button">`（或 `role="button"`），同屏可见按钮避免重名冲突；重复行动作按钮优先使用稳定 `#id` 或 `.class` 选择器定位。
3. **同步确定性 DOM 更新**：回放器在点击后立即断言目标可见性与文本，不等待异步定时器；主流程与校验分支须在事件回调内同步更新 DOM，加载态通过独立的「模拟加载态」切换控件展示。
4. **复测草稿与微内核原子挂载**：执行 `proto_replay.py check --scope "<产品名>" --workbench <wb-id> --spec <SPEC-ID>` 通过后，工具在工作台生成校准后的 `prototype.html` 与 `scenarios.json` 草稿，再由 `./gewu.command product put --type prototype --attach entry_html=... --attach scenarios=...` 原子挂载至 `G12-prototype/<PT-ID>/` 并写入 16 位 `latest_revision`。

## 5. `G12` 过门探针、离线导览与 `G13` 交接防漂移

1. **`hooks/check_proto_dom.py` 四重门禁硬校验**：
   - 包内每张正式 `PT` 卡片必须挂载有效 `G12-prototype/<PT-ID>/prototype.html`（或兼容存量 `entry_html`）且指纹与 `latest_revision` 一致；
   - 单文件 HTML 内零重复 DOM `id`；
   - 包内所有 `PG.anchors` 在原型 DOM 中 100% 命中，选用黑白线框模板（`list@1` / `detail@1` / `edit@1`）时 `PG.slots` 合法绑定本页锚点；
   - 零外部 `http(s)://` 引用，且无超过 `1440 px` 的内联固定像素宽度。
2. **`bundle_export.py tour` 离线导览编译**：将包内 `PT` 原型安全编码进 `M03-exports/tours/TOUR-<SPEC-ID>.html` 供评审与演示离线浏览。
3. **`bundle_export.py bundle` 研发交接包防漂移**：`G13` 冻结后执行 `bundle_export.py bundle`，逐项校验冻结基线 `release/<pack_digest>/manifest.json` 内全部伴生制品 16 位指纹（发生外部篡改立即抛 `E_FROZEN_ARTIFACT_DRIFT`），并在 `exported_sidecars` 记录原型与开发样例。

## 6. DOM 布局与无障碍自查基准

| 维度 | 稳健判据 |
| :--- | :--- |
| 页面级横向溢出 | `document.documentElement.scrollWidth <= window.innerWidth + 2`（`1440 × 900` 与 `1280 × 600` 双视口） |
| 表格操作列换行 | 同一单元格内全部操作按钮 `getBoundingClientRect().top` 取整后处于同一水平线 |
| 表单标签折行 | 标签高度不超过自身 `lineHeight × 1.6` |
| 同级控件相交 | 筛选栏与工具栏相邻同级控件 `a.right <= b.left + 1` |
| 表头与单元格截断 | 表头不发生省略截断；单行省略的长文本单元格具备 `title` 全文提示 |
| 双重纵向滚动条 | 同一业务区域内不出现外层容器与内层容器同时出现纵向滚动条 |
| 键盘与焦点闭环 | 主流程支持 `Tab` / `Enter` / `Escape` 操作，`:focus-visible` 清晰可见，弹层关闭后焦点归还触发控件 |
| 语义与无障碍 | 纯图标按钮具备 `aria-label` 或 `title`，语义 `<img>` 具备 `alt`，状态反馈具备明确中文标签 |
