---
schema_version: "gewu.kernel/v3"
domain_id: "{{DOMAIN_ID}}"
cli_alias: "{{CLI_ALIAS}}"
title: "{{DOMAIN_TITLE}}"
workflow_topology: "stage_gate"
domain_tier: "declarative"
uses_packs: ["fmt-convert", "source-slice"]
default_authority: "interactive"
---
# {{DOMAIN_ID}} · {{DOMAIN_TITLE}}

## 1. 领域定位与方法论

本域面向标准企业 SOP 审查与阶段交付，将只读原件提取、分析结论溯源与交付包基线冻结收敛至统一账本。正式卡片正文仅保留当前生效结论，未决事项统一挂入 `open_questions`，消疑时归档至 `90-system/decisions/`。

```mermaid
flowchart LR
    SRC["SRC 来源原件切片"] & POL["POL 制度约束"] --> FND["FND 分析事项"]
    FND --> DLV["DLV 交付结论包"]
    G1["G1 来源核验"] --> G2["G2 分析收敛"] --> G3["G3 签批冻结"]
```

## 2. 开放机器词典索引

- `schema/layout.yaml`：数据卷分区结构与根目录净空白名单（`strict_root_clean: true`）。
- `schema/meta.yaml`：各对象字段白名单（`strict_fields: true`）、状态转移表与单卡不变量。
- `schema/gates.yaml`：阶段门禁依赖 DAG、覆盖率条件与盲审评分表映射。
