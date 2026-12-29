# DESIGN.md · 深色高密运维台（`dark_ops`）

> [!abstract] 遵循 9 节 `DESIGN.md` 视觉设计规范的深色高信息密度监控与运维控制台风格，采用深石板暗底、单像素微光分隔线与高辨识信号色。

## 1. Visual Theme & Atmosphere

面向长时间值守的深色精密仪表台：弱化装饰性色块，使用冷灰暗色阶区分容器深度，关键状态与实时指标通过等宽字体与高对比信号点亮。

## 2. Color Palette & Roles

| 语义角色 | 色值 | 功能用途 |
| :--- | :--- | :--- |
| `canvas` | `#0B0F17` | 全局底层背景 |
| `surface-panel` | `#111827` | 主业务卡片、表格与侧栏表面 |
| `surface-elevated` | `#1F2937` | 悬浮弹层、筛选输入框与表头表面 |
| `primary` | `#10B981` | 主执行按钮、在线正常指示与高亮焦点 |
| `ink-primary` | `#F9FAFB` | 标题、关键数值与主文案 |
| `ink-muted` | `#9CA3AF` | 次要标签、时间戳与辅助说明 |
| `border-hairline` | `#374151` | 1 px 面板分界线与表格行线 |
| `signal-warn` | `#F59E0B` | 延迟升高、待人工确认告警 |
| `signal-crit` | `#EF4444` | 阻断异常与失败状态 |

## 3. Typography Rules

正文采用 `system-ui, "PingFang SC", "Noto Sans CJK SC", sans-serif`；日志、哈希、延迟与流水号统一使用 `ui-monospace, monospace`。

| 层级 | 字号 | 字重 | 行高 | 适用位置 |
| :--- | :--- | :--- | :--- | :--- |
| `kpi-value` | `26px` | `700` | `1.20` | 核心实时监控读数（等宽） |
| `page-title` | `18px` | `600` | `1.35` | 控制台顶栏标题 |
| `panel-title` | `14px` | `600` | `1.40` | 监控面板与表格分区标题 |
| `body-dense` | `13px` | `400` | `1.50` | 高密表格行与配置项说明 |

## 4. Component Stylings

- **按钮**：主操作 `#10B981` 配深色字 `#06281E`（字重 `600`，圆角 `4px`，高 `32px`）；次操作 `#1F2937` 底 + `1px solid #374151`。
- **高密数据表**：表头 `#1F2937`，行高 `38px`，悬停高亮 `#1E293B`。

## 5. Layout Principles

`8px` 紧凑间距体系（面板内边距 `16px`，栅格间距 `12px`），最大化首屏有效数据展示面积。

## 6. Depth & Elevation

深色模式下不依赖投影表达层级，严格按 `#0B0F17 -> #111827 -> #1F2937` 三级表面明度阶梯与 `1px solid #374151` 细线界定层次。

## 7. Do's and Don'ts

- **必须**：保证正文对比度 `>= 7:1`；所有 `PG.anchors` 对应可交互 DOM 节点；零外部网络请求。
- **禁止**：使用纯黑 `#000000` 大面积刺眼反差，或外链任何第三方样式库与图标库。

## 8. Responsive Behavior

`1440 × 900` 与 `1280 × 600` 双视口下顶栏与告警摘要条固定可见，多列面板按 `grid-template-columns: repeat(auto-fit, minmax(280px, 1fr))` 自适应排布且零横向溢出。

## 9. Agent Prompt Guide

按本 `DESIGN.md` 生成深色单文件离线 HTML 原型：背景 `#0B0F17`、面板 `#111827`、主信号绿 `#10B981`、细线 `#374151`、紧凑圆角 `4px`，指标与编号采用等宽字体并覆盖全部 `PG.anchors`。
