---
schema_version: "gewu.kernel/v3"
domain_id: "{{DOMAIN_ID}}"
cli_alias: "{{CLI_ALIAS}}"
title: "{{DOMAIN_TITLE}}"
workflow_topology: "stage_gate"
domain_tier: "declarative"
uses_packs: ["fmt-convert", "source-slice"]
default_authority: "interactive"
autonomy_level: "A1"
---
# {{DOMAIN_ID}} · {{DOMAIN_TITLE}}

## 1. 领域定位与方法论

本域面向企业法务合同审查与风险交接。Agent 在 `90-system/tmp/` 工作台内调用 `./gewu.command {{CLI_ALIAS}} tool doc2md` 提取只读合同原件文本与印章配图，对照常驻法规红线 `LAW` 逐条识别风险条款 `RSK` 并给出明确的修订或拒绝底线，经盲审与人类签批后冻结输出法务审查意见书 `OPN`。

```mermaid
flowchart LR
    CTR["CTR 合同原件"] & LAW["LAW 法规约束"] --> RSK["RSK 风险条款"]
    RSK --> OPN["OPN 审查意见书"]
    G1["G1 合同与法规入库"] --> G2["G2 风险识别收敛"] --> G3["G3 意见书签批冻结"]
```

## 2. 开放机器词典索引

- `schema/layout.yaml`：合同、法规、风险条款与意见书分区目录（`strict_root_clean: true`）。
- `schema/meta.yaml`：字段白名单（`strict_fields: true`）、风险等级枚举、状态转移表与修订底线不变量。
- `schema/gates.yaml`：阶段门禁依赖 DAG、覆盖率与包成员校验。
