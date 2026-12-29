# DESIGN.md · 现代企业级浅色（`enterprise_light`）

> [!abstract] 遵循 9 节 `DESIGN.md` 视觉设计规范的高清晰度企业级业务界面设计语言，强调主色单点聚焦、高可读表格密度与稳健的状态语义色。

## 1. Visual Theme & Atmosphere

明亮克制的企业工作台风格：纯白信息卡片悬浮于冷灰浅底画布之上，仅将高饱和品牌蓝用于最高优先级主操作与激活态导航。

## 2. Color Palette & Roles

| 语义角色 | 色值 | 功能用途 |
| :--- | :--- | :--- |
| `primary` | `#1868DB` | 主操作按钮、激活标签页指示线与文字链接 |
| `primary-hover` | `#0052CC` | 主按钮悬停与按下反馈 |
| `canvas` | `#F4F5F7` | 工作台全局背景画布 |
| `surface-card` | `#FFFFFF` | 内容面板、数据表格、抽屉与弹窗表面 |
| `ink-primary` | `#101214` | 页面大标题、关键金额与核心指标 |
| `ink-body` | `#292A2E` | 常规正文与表格数据 |
| `border-subtle` | `#DFE1E6` | 卡片描边、输入框默认边框与行分隔线 |
| `status-success` | `#1F845A` | 已通过、已生效、已完成语义标签 |
| `status-warning` | `#B65C02` | 待审核、即将超时预警标签 |
| `status-danger` | `#CA3521` | 驳回、异常阻断与高风险删除确认 |

## 3. Typography Rules

采用现代无衬线字体栈 `system-ui, "PingFang SC", "Noto Sans CJK SC", sans-serif`；金额、哈希与编号开启 `font-variant-numeric: tabular-nums`。

| 层级 | 字号 | 字重 | 行高 | 适用位置 |
| :--- | :--- | :--- | :--- | :--- |
| `display-metric` | `28px` | `700` | `1.25` | 看板核心统计指标 |
| `page-title` | `20px` | `600` | `1.40` | 页面顶栏主标题 |
| `card-title` | `16px` | `600` | `1.45` | 模块卡片与抽屉标题 |
| `body` | `14px` | `400` | `1.55` | 表单控件、表格正文与说明 |
| `badge` | `12px` | `600` | `1.35` | 状态胶囊与表头辅助标注 |

## 4. Component Stylings

- **按钮**：主按钮 `#1868DB` 白字（圆角 `6px`，高 `36px`）；次按钮白底 `#DFE1E6` 描边；危险动作 `#CA3521`。
- **卡片与面板**：`#FFFFFF` 背景，`1px solid #DFE1E6` 边框，圆角 `8px`，内边距 `20px`。
- **输入框与选择器**：高 `36px`，圆角 `6px`，聚焦态 `border-color: #1868DB` + `box-shadow: 0 0 0 2px rgba(24,104,219,0.18)`。

## 5. Layout Principles

`8px` 栅格系统；左侧导航宽 `220px`，右侧主工作区自适应（最大内宽 `1280px`，区块间距 `16px`）。

## 6. Depth & Elevation

页面层级靠 `#F4F5F7` 画布与 `#FFFFFF` 卡片的明度差区分；下拉菜单与模态框采用轻量阴影 `0 8px 24px rgba(9, 30, 66, 0.14)`。

## 7. Do's and Don'ts

- **必须**：保持单一主品牌色 `#1868DB`；所有异步与提交动作提供明确状态反馈提示；完整绑定 `PG.anchors`。
- **禁止**：外链任何在线资源、在大面积背景使用刺眼渐变、或固定超宽容器破坏 `1280px` 视口。

## 8. Responsive Behavior

- **`1440 × 900`**：三栏/双栏指标卡并排展示，侧边栏常驻。
- **`1280 × 600`**：指标卡自动弹性缩放，弹层内容区开启 `max-height: 80vh; overflow-y: auto` 保证底部操作按钮可见。

## 9. Agent Prompt Guide

按本 `DESIGN.md` 生成单文件离线 HTML：画布 `#F4F5F7`、白卡 `#FFFFFF`、主色 `#1868DB`、边框 `#DFE1E6`、圆角 `6px–8px`，表格开启等宽对齐数字并完整覆盖 `PG.anchors`。
