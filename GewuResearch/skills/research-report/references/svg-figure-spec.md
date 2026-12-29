# 报告配图 1440x810 分层可编辑 SVG 与扁平矢量风格规范

生成研究报告（`30-artifacts/ART-*.md` 或 `50-projects/<课题id>/30-artifacts/ART-*.md`）配图时，默认画布规格为 **`1440 * 810`**（`16:9`），必须产出**分层可编辑的 `.svg` 矢量图**，视觉风格遵循 [design-flat-vector.md](design-flat-vector.md)。

## 1. 刚性技术规格（`packs/fmt-convert/scripts/fmt_convert.py validate-svg` 自动校验）

1. **画布尺寸**：`<svg xmlns="http://www.w3.org/2000/svg" width="1440" height="810" viewBox="0 0 1440 810">`。
2. **语义图层分组**（至少包含 2 个带语义 `id` 的 `<g>` 图层，便于在主流矢量图形工具中分层编辑）：
   - `<g id="layer-canvas">`：纯白底板 `#ffffff` 与斜切/平铺色带（如淡蓝洗色 `#e9f2fe`、浅灰 `#f8f8f8`、青柠色板 `#d3f1a7` 或主蓝斜切带 `#1868db`）。
   - `<g id="layer-cards">`：`rx="20"` 圆角白底卡片（`fill="#ffffff" stroke="#b7b9be" stroke-width="1"`，零阴影）、胶囊标签（`rx="22"` `fill="#1868db"`）与属性芯片（`rx="4"` `fill="#f0f1f2"`）。
   - `<g id="layer-connectors">`：`#1868db` / `#0052cc` 矢量箭头连线与状态指示点（成功态 `#5b7f24`）。
   - `<g id="layer-typography">`：真实可编辑 `<text>` 文本节点（严禁转曲为纯 `<path>`，严禁嵌套位图 `<image>`）。
3. **扁平矢量视觉令牌硬约束**（源自 `design-flat-vector.md`）：
   - **纯色平涂、严禁渐变**：禁止使用任何线性渐变或径向渐变滤镜元素。
   - **色彩分工**：唯一高饱和主色 `#1868db`；标题文字用 `#101214`，正文用 `#292a2e`（禁纯黑 `#000000`），辅助说明与芯片文字用 `#505258`，分割细线用 `1 px` `#b7b9be` 或 `#dddee1`。
   - **字体栈**：`font-family="system-ui, 'PingFang SC', 'Noto Sans CJK SC', sans-serif"`（大标题 `font-weight="600"` 或 `"700"`，正文 `16px` `"400"`）。

## 2. 标准分层 SVG 骨架示例

```xml
<svg xmlns="http://www.w3.org/2000/svg" width="1440" height="810" viewBox="0 0 1440 810">
  <g id="layer-canvas">
    <rect width="1440" height="810" fill="#ffffff"/>
    <polygon points="0,620 1440,540 1440,810 0,810" fill="#e9f2fe"/>
    <rect x="120" y="56" width="168" height="36" rx="18" fill="#1868db"/>
  </g>
  <g id="layer-cards">
    <rect x="120" y="210" width="368" height="320" rx="20" fill="#ffffff" stroke="#b7b9be" stroke-width="1"/>
    <rect x="536" y="210" width="368" height="320" rx="20" fill="#ffffff" stroke="#b7b9be" stroke-width="1"/>
    <rect x="952" y="210" width="368" height="320" rx="20" fill="#ffffff" stroke="#101214" stroke-width="2"/>
  </g>
  <g id="layer-connectors">
    <line x1="488" y1="370" x2="536" y2="370" stroke="#1868db" stroke-width="2"/>
    <polygon points="536,370 526,364 526,376" fill="#1868db"/>
    <line x1="904" y1="370" x2="952" y2="370" stroke="#1868db" stroke-width="2"/>
    <polygon points="952,370 942,364 942,376" fill="#1868db"/>
  </g>
  <g id="layer-typography" font-family="system-ui, 'PingFang SC', 'Noto Sans CJK SC', sans-serif">
    <text x="204" y="79" fill="#ffffff" font-size="14" font-weight="600" text-anchor="middle">ARCHITECTURE</text>
    <text x="120" y="148" fill="#101214" font-size="40" font-weight="600">核心机制与架构演进总览</text>
    <text x="152" y="264" fill="#101214" font-size="24" font-weight="700">阶段一</text>
    <text x="152" y="308" fill="#292a2e" font-size="16" font-weight="400">关键输入与约束边界说明</text>
  </g>
</svg>
```
