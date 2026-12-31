---
schema_version: "gewu.kernel/v3"
domain_id: "GewuResearch"
cli_alias: "research"
title: "格物深研知识工程与自治深研工作舱"
story_summary: "一任务一独立目录（GewuResearch-YYMM-8hex + MANIFEST-YYMM-8hex.md）：依次经 G01-dropzone 投递清空 → G02-source 转义入库 → G03-slices 语义切片 → G04-figures 读图归档 → G05-atoms 原子蒸馏 → G06-moc 概念地图 → G07-artifacts 成果物定稿，文档固定 ID 不移动只改状态机。"
workflow_topology: "stage_gate"
default_authority: "interactive"
domain_tier: "declarative"
uses_packs: ["fmt-convert", "url-harvest", "source-slice", "graph-search", "bundle-export", "semantic-probe"]
peer_domains: ["ticket", "product"]
---
# GewuResearch · 格物深研知识工程与自治深研工作舱

## 1. 统一任务目录与 7 阶门禁（`G01`–`G07`）

每个深研任务固定分配独立目录 `GewuResearch-YYMM-8hex/` 与固定清单 `MANIFEST-YYMM-8hex.md`（不修改目录名与清单名；标题、短标题、摘要、标签由脚本与 Agent 写入 `MANIFEST-YYMM-8hex.md` 的 YAML 与正文）。除 `G01-dropzone` 入库清空、`S10-system/archives` 原件归档与 `_inactive` 软删除外，文档固定 ID 不移动目录，仅通过状态机流转：

```text
GewuResearch-data/GewuResearch-YYMM-8hex/
├── G01-dropzone/           # G01 门禁：放入源文档，入库后清空
├── G02-source/             # G02 门禁：源文档转义 md（SRC-*, INQ-*）
├── G03-slices/             # G03 门禁：md 切片（<SRC-ID>/index.json + 切片 .md）
├── G04-figures/            # G04 门禁：读图与图解卡（FIG-*）
├── G05-atoms/              # G05 门禁：认识论原子卡（ATM-*, SLP-*）
├── G06-moc/                # G06 门禁：主题概念地图（MOC-*）
├── G07-artifacts/          # G07 门禁：成果物交付包（ART-*, role: package）
├── M01-decision/           # 冲突裁决（unmanaged）
├── M02-workbench/          # 人类工作台（unmanaged）
├── S10-system/             # assets / templates / archives / log / history / state / tmp
└── MANIFEST-YYMM-8hex.md   # 域与任务全量元信息 + dataviewjs 索引
```

```mermaid
flowchart LR
    G01["G01-dropzone (投递清空)"] --> G02["G02-source (转义入库)"]
    G02 --> G03["G03-slices (语义切片)"]
    G03 --> G04["G04-figures (读图归档)"]
    G04 --> G05["G05-atoms (原子蒸馏)"]
    G05 --> G06["G06-moc (概念地图)"]
    G06 --> G07["G07-artifacts (成果物定稿)"]
```

## 2. 声明式治理契约

- **1:1 目录与门禁对齐**：`G01` 至 `G07` 七道门禁与 `G01-dropzone` 至 `G07-artifacts` 七个阶段目录一一对应（`./gewu.command research gate --scope <GewuResearch-YYMM-8hex> --id G01..G07 --mode check`）。
- **纯文本与附件规范**：`G02`–`G07` 仅存纯文本文件（`.md` / `.json` / `.canvas`），原件归档至 `S10-system/archives/`，图片附件归档至 `S10-system/assets/{id}-{slug}/`。
- **全量 `MANIFEST` 驱动**：Web 端所有任务标题、短标题、摘要、标签与门禁态势统一从 `MANIFEST-YYMM-8hex.md` 读取。
