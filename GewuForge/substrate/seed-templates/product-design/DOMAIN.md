---
schema_version: "gewu.kernel/v3"
domain_id: "{{DOMAIN_ID}}"
cli_alias: "{{CLI_ALIAS}}"
title: "{{DOMAIN_TITLE}}"
workflow_topology: "stage_gate"
domain_tier: "declarative"
uses_packs: ["fmt-convert", "source-slice", "bundle-export"]
default_authority: "interactive"
---
# {{DOMAIN_ID}} · {{DOMAIN_TITLE}}

## 1. 领域定位与方法论

本域面向产品需求发现、页面锚点规格建模、离线 HTML 原型实测与研发冻结交接。事实依据严格区分可迭代需求原件 `PRD` 与常驻规范约束 `REF`，经业务场景 `SCN` 收敛至单职责需求 `REQ`，最终按批次交付包 `SPEC` 组织页面 `PG`、数据规则 `DAT` 与交互原型 `PT` 冻结出包。

```mermaid
flowchart LR
    PRD["PRD 来源原件"] & REF["REF 常驻约束"] --> SCN["SCN 业务场景"]
    SCN --> REQ["REQ 产品需求"]
    REQ --> PG["PG 页面规格"] & DAT["DAT 数据与规则"]
    PG & DAT --> SPEC["SPEC 研发交付包"]
    PG & SPEC --> PT["PT 离线交互原型"]
```

## 2. 契约与可选建模规则索引

- `schema/layout.yaml`：发现区、页面、数据元素、原型与规格包分区目录（`strict_root_clean: true`）。
- `schema/meta.yaml`：对象字段白名单（`strict_fields: true`）、唯一锚点、状态转移表与单卡断言。
- `schema/gates.yaml`：`G1 -> G4 -> G5 -> G7 -> G8` 阶段门禁与 `hooks/check_proto_dom.py` 只读探针配置。
- `schema/methodology.yaml`：优先级与交付模式受控词表（挂载为 `dicts.methodology`）。
- `rules/modeling-and-quality.md`：重型多对象域选配的事前语义建模与各对象完备度指南（严禁复写 `schema/` 机械字段）。
