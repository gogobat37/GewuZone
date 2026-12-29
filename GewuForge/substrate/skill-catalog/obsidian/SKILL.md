---
name: "{{CLI_ALIAS}}-obsidian"
description: "编写和校验 {{DOMAIN_ID}} 数据卷中的双链、属性、提示块（Callout）、00-index 与各分区 _index.base 数据看板、工单调度台、JSON Canvas 白板及 DQL 元数据查询时启用。"
---
# 双链、数据看板（`.base`）与拓扑白板（`.canvas`）视图规范

编写或维护数据卷内的 Markdown 内部双链、`.base` 数据视图、`.canvas` 拓扑白板与标签时启用，正文排版同步遵循 [{{CLI_ALIAS}}-style](../{{CLI_ALIAS}}-style/SKILL.md)。

| 工作内容 | 语法参考 |
| :--- | :--- |
| 业务卡片、内部双链、块引用、嵌入与提示块 | [双链增强型 Markdown](references/obsidian-markdown.md) |
| 独立拓扑白板的节点、分组、坐标与连线 | [JSON Canvas 拓扑白板](references/json-canvas.md) |
| 扁平卡片按状态分组的 `.base` 看板与公式过滤 | [数据视图看板（.base）](references/obsidian-bases.md) |
| 基于索引属性的 DQL 与脚本聚合查询 | [索引属性查询（DQL）](references/obsidian-dataview.md) |

## 1. `00-index/` 集中导航台与各分区原位 `_index.base`

数据卷采用扁平或按主题子目录存放卡片，不因热态状态变化频繁搬迁路径，依托 `.base` 视图按 `status` 或 `object_type` 动态聚合：
- **集中导航区**（`00-index/`）：`00-工作台导航.base`（汇总全部看板入口）、`01-总索引.base`（全域活跃对象总览）、`02-工单总调度台.base`（与 `GewuTicket` 同作用域联动的工单看板）及 `11..50` 各业务分区镜像 `.base` 与 `topology.canvas` 因果白板。
- **分区原位视图与双链标签硬规范**：各业务分区根下保留 `_index.base`；YAML `tags` 严禁包含 `:`、`#` 或空格（微内核自动将 `STG:主题` 规范化为 `STG-主题` 避免渲染异常）；正文内部双链严禁用反引号包裹（禁写 `` `[[...]]` ``）、严禁带作用域内目录前缀或 `.md` 后缀，统一写最短唯一文件名 `[[文件名]]` 或 `[[完整文件名|显示名]]`；文末自动导航块输出真实文件名双链（禁止 `file://` 或硬编码库名的桌面端私有 URI 协议链接）。

## 2. 视图与白板同步校验命令

```sh
python3 {{DOMAIN_DIR}}/tools/base_kanban.py sync --scope <ScopeID>
python3 {{DOMAIN_DIR}}/tools/base_kanban.py check --scope <ScopeID>
python3 {{DOMAIN_DIR}}/tools/obsidian_sync.py sync-bases --scope-root <ScopeDir> --partitions-json '<json>'
python3 {{DOMAIN_DIR}}/tools/obsidian_sync.py build-canvas --scope-root <ScopeDir>
python3 {{DOMAIN_DIR}}/tools/obsidian_sync.py check-canvas <ScopeDir>/00-index/topology.canvas
```
