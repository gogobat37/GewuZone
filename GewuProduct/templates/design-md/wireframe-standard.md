# DESIGN.md · 黑白结构线框标准（`wireframe_standard`）

> [!abstract] 遵循 9 节 `DESIGN.md` 视觉设计规范的高对比黑白灰线框设计系统，聚焦信息架构、页面锚点（`PG.anchors`）与核心交互状态验证，消除早期高保真色彩干扰。

## 1. Visual Theme & Atmosphere

采用工程图纸级单色对比（纸白画布 + 石墨主色 + 细线分界），信息密度适中，所有视觉权重留给页面主动作、数据表格列结构与空/错/载入状态反馈。

## 2. Color Palette & Roles

| 语义角色 | 色值 | 功能用途 |
| :--- | :--- | :--- |
| `canvas` | `#FFFFFF` | 页面主画布、表单弹层与数据表底色 |
| `surface-muted` | `#F8FAFC` | 顶栏、筛选区、表头与次级容器底色 |
| `ink-primary` | `#0F172A` | 标题、正文主文案与主操作按钮填充 |
| `ink-secondary` | `#475569` | 字段标签、辅助说明与空状态提示 |
| `border-hairline` | `#CBD5E1` | 1 px 容器描边、输入框边框与表格分隔线 |
| `signal-error` | `#B91C1C` | 表单校验错误提示与拒绝态边框 |

## 3. Typography Rules

字体族统一使用系统无衬线栈 `system-ui, "PingFang SC", "Noto Sans CJK SC", sans-serif`，数字与单号使用 `ui-monospace, monospace`。

| 层级 | 字号 | 字重 | 行高 | 适用位置 |
| :--- | :--- | :--- | :--- | :--- |
| `page-title` | `22px` | `700` | `1.35` | 页面主标题（`title` 槽位） |
| `section-heading` | `16px` | `600` | `1.40` | 卡片分组与抽屉标题 |
| `body` | `14px` | `400` | `1.60` | 表格单元格、表单输入与正文 |
| `caption` | `12px` | `500` | `1.45` | 状态徽标、字段校验提示与分页统计 |

## 4. Component Stylings

- **主次按钮**：主按钮 `#0F172A` 实底白字（圆角 `4px`，高 `36px`，内边距 `0 16px`）；次按钮 `#FFFFFF` 底 + `1px solid #0F172A`；禁用态透明度 `0.45`。
- **筛选与工具栏**（`filters` / `toolbar`）：置顶横向弹性排布，左侧检索与枚举筛选，右侧主操作按钮组。
- **数据表格与抽屉**（`table` / `form_overlay`）：表头 `#F8FAFC` 加粗，行高 `44px`；编辑抽屉宽 `480px`（小屏 `100%`），底部固定取消与提交栏。

## 5. Layout Principles

遵循 `8px` 基准间距（`4 / 8 / 16 / 24 / 32px`）；页面最大内容容器 `1280px`（`padding: 24px`），适配 `list@1`、`detail@1`、`edit@1` 三套标准线框槽位。

## 6. Depth & Elevation

常规卡片仅用 `1px solid #CBD5E1` 零阴影；模态框与抽屉使用遮罩 `rgba(15, 23, 42, 0.35)` 与单一浮层描边 `2px solid #0F172A`。

## 7. Do's and Don'ts

- **必须**：为每个 `PG.anchors` 声明的元素赋予精确的 `id="<anchor>"` 或 `data-anchor="<anchor>"`；内联全部 CSS/JS，保持 100% 离线可运行。
- **禁止**：引入任何外部 CDN 字体/脚本/图片，或使用超过 `1440px` 的固定像素宽度导致横向滚动溢出。

## 8. Responsive Behavior

- **桌面宽屏**（`1440 × 900`）：左侧导航 + 主内容区完整展开，筛选栏单行排列。
- **紧凑视口**（`1280 × 600`）：容器宽度自适应 `max-width: 100%`，工具栏自动换行，表格容器内部允许横向滚动而整页绝不产生横向溢出。

## 9. Agent Prompt Guide

基于本 `DESIGN.md` 生成单文件离线 HTML 原型：画布 `#FFFFFF`、主墨色 `#0F172A`、辅助底 `#F8FAFC`、描边 `#CBD5E1`、圆角 `4px`、基准字号 `14px`，完整覆盖关联 `PG` 的全部 `anchors` 并支持双视口无溢出交互。
