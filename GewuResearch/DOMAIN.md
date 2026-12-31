---
schema_version: "gewu.kernel/v3"
domain_id: "GewuResearch"
cli_alias: "research"
title: "格物深研知识工程与自治深研工作舱"
story_summary: "一任务一独立目录（GewuResearch-YYMM-8hex + MANIFEST-YYMM-8hex.md）：经 G01-dropzone 投递清空 → G02-source 转义入库 → G03-slices 语义切片与配图归档后，按慢轨（G04-atoms 原子蒸馏 → G05-moc 概念地图）或快轨（G04F 问询聚焦直连）双轨分流并汇合至 G06-artifacts 成果物盲审定稿。"
workflow_topology: "stage_gate"
default_authority: "interactive"
domain_tier: "declarative"
uses_packs: ["fmt-convert", "url-harvest", "source-slice", "graph-search", "bundle-export", "semantic-probe"]
peer_domains: ["ticket", "product"]
---
# GewuResearch · 格物深研知识工程与自治深研工作舱

## 1. 统一任务 6 阶目录与快慢真双轨门禁（`G01`–`G06` + `G04F`）

每个深研任务固定分配独立目录 `GewuResearch-YYMM-8hex/` 与固定清单 `MANIFEST-YYMM-8hex.md`（不修改目录名与清单名；标题、短标题、摘要、标签由脚本与 Agent 写入 `MANIFEST-YYMM-8hex.md` 的 YAML 与正文）。除 `G01-dropzone` 入库清空、`S10-system/archives` 原件归档与 `_inactive` 软删除外，文档固定 ID 不移动目录，仅通过状态机流转：

```text
GewuResearch-data/GewuResearch-YYMM-8hex/
├── G01-dropzone/           # G01 门禁：放入源文档，入库后清空
├── G02-source/             # G02 门禁：源文档转义 md（SRC-*, INQ-*）
├── G03-slices/             # G03 门禁：md 切片与配图归档核验（<SRC-ID>/index.json + 切片 .md）
├── G04-atoms/              # G04 慢轨门禁：认识论原子卡与书签卡（ATM-*, SLP-*）
├── G05-moc/                # G05 慢轨门禁：主题概念地图（MOC-*）
├── G06-artifacts/          # G06 汇合终门：成果物交付包与图解卡（ART-* role: package, FIG-*）
├── M01-decision/           # 冲突裁决（unmanaged）
├── M02-workbench/          # 人类工作台（unmanaged）
├── S10-system/             # assets / templates / archives / log / history / state / tmp
└── MANIFEST-YYMM-8hex.md   # 域与任务全量元信息 + dataviewjs 索引
```

```mermaid
flowchart LR
    G01["G01-dropzone (投递清空)"] --> G02["G02-source (转义入库)"]
    G02 --> G03["G03-slices (切片与配图挂载)"]
    G03 --> G04["G04-atoms (慢轨：原子蒸馏)"]
    G04 --> G05["G05-moc (慢轨：概念地图)"]
    G05 --> G06["G06-artifacts (汇合：成果物盲审定稿)"]
    G03 --> G04F["G04F (快轨：问询聚焦预检)"]
    G04F --> G06
```

## 2. 声明式治理契约

- **6 阶精简目录与快慢真双轨分流汇合**：砍除独立空转读图门，将源文档配图挂载核验内聚至 `G03`，`FIG-*` 纯文本图解说明卡随交付物归入 `G06-artifacts/`；`G03` 后按研究模式原生分叉为**慢轨深度论证**（`G04` 原子蒸馏 → `G05` 概念地图）与**快轨互动聚焦**（`G04F` 问询收敛与切片直连预检），最终汇合于 `G06` 按包条件盲审定稿（零虚线回环）。
- **纯文本与附件规范**：`G02`–`G06` 仅存纯文本文件（`.md` / `.json` / `.canvas`），原件归档至 `S10-system/archives/`，图片附件归档至 `S10-system/assets/{id}-{slug}/`。
- **全量 `MANIFEST` 驱动**：Web 端所有任务标题、短标题、摘要、标签与门禁态势统一从 `MANIFEST-YYMM-8hex.md` 读取。
