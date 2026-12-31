---
schema_version: "gewu.kernel/v3"
domain_id: "GewuProduct"
cli_alias: "product"
title: "格物产品设计与研发交接工作舱"
story_summary: "一任务一独立目录（GewuProduct-YYMM-8hex + MANIFEST-YYMM-8hex.md）：按 G01-dropzone → G02-source → G03-slices → G04-figures → G05-strategy → G06-scenario → G07-requirement → G08-group → G09-components → G10-pages → G11-data-rule → G12-prototype → G13-spec 十三道门禁推进，文档固定 ID 不移动只改状态机。"
workflow_topology: "stage_gate"
default_authority: "interactive"
domain_tier: "assisted"
uses_packs: ["fmt-convert", "source-slice", "bundle-export", "semantic-probe"]
peer_domains: ["ticket"]
---
# GewuProduct · 格物产品设计与研发交接工作舱

## 1. 统一任务目录与 13 阶门禁（`G01`–`G13`）

每个产品设计任务分配固定独立目录 `GewuProduct-YYMM-8hex/` 与固定清单 `MANIFEST-YYMM-8hex.md`，13 道门禁与 13 个阶段目录一一对齐：

```text
GewuProduct-data/GewuProduct-YYMM-8hex/
├── G01-dropzone/           # G01 门禁：放入源文档，入库后清空
├── G02-source/             # G02 门禁：源文档转义 md（PRD-*, REF-*）
├── G03-slices/             # G03 门禁：md 切片（<ID>/index.json + 切片 .md）
├── G04-figures/            # G04 门禁：配图读图（<ID>/index.json + FIG-*.md）
├── G05-strategy/           # G05 门禁：设计策略（STG-*）
├── G06-scenario/           # G06 门禁：业务场景（SCN-*）
├── G07-requirement/        # G07 门禁：需求规格（REQ-*）
├── G08-group/              # G08 门禁：业务模块（GRP-*）
├── G09-components/         # G09 门禁：主题与公共组件（THM-*, CMP-*）
├── G10-pages/              # G10 门禁：页面主规格（PG-*）
├── G11-data-rule/          # G11 门禁：数据规则与契约（DAT-*）
├── G12-prototype/          # G12 门禁：交互原型实测（PT-*）
├── G13-spec/               # G13 门禁：交付规格包签批（SPEC-*, role: package）
├── M01-decision/           # 冲突裁决（unmanaged）
├── M02-workbench/          # 人类工作台（unmanaged）
├── S10-system/             # assets / templates / archives / log / history / state / tmp
└── MANIFEST-YYMM-8hex.md   # 域与任务全量元信息
```

## 2. 声明式治理契约

- **1:1 目录与门禁对齐**：`G01` 至 `G13` 与 `G01-dropzone` 至 `G13-spec` 一一对应。
- **固定 ID 不移动原则**：除 `G01-dropzone` 入库清空、`S10-system/archives` 归档与 `_inactive` 软删除外，所有文档保持固定 ID 与固定目录，仅经 `put --set status=<新状态>` 修改状态机。
