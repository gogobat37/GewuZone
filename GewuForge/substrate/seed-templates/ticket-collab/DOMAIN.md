---
schema_version: "gewu.kernel/v3"
domain_id: "{{DOMAIN_ID}}"
cli_alias: "{{CLI_ALIAS}}"
title: "{{DOMAIN_TITLE}}"
workflow_topology: "stage_gate"
default_authority: "interactive"
---
# {{DOMAIN_ID}} · {{DOMAIN_TITLE}}

## 1. 领域定位与方法论

本域面向多主体派单协同与系统变更治理，按 `SYS`（系统变更，强制前置审阅与起止提交校验）、`MSG`（跨主体通知讨论，发起方结单）、`DEC`（争议拍板）、`PROC`（过程执行与派单）及 `DLV`（成果交付包）分类建账，在 `active / paused / closed / archive` 状态桶中推进流转，并自动维护置顶 `INDEX.md` 台账与 `00-index/02-工单总调度台.base` 看板。

```mermaid
flowchart LR
    SYS["SYS 系统变更单"] & DEC["DEC 决策拍板单"] & MSG["MSG 消息通知单"] --> PROC["PROC 过程执行单"]
    SYS & DEC & PROC --> DLV["DLV 成果交付包"]
    G1["G1 立项预审"] --> G2["G2 执行收口与权限探针"] --> G3["G3 交付签收冻结"]
```

## 2. 开放机器词典索引

- `schema/layout.yaml`：状态桶布局（`mode: state_bucket`）、置顶 `INDEX.md` 白名单、归档保留策略与根目录净空约束。
- `schema/meta.yaml`：各工单字段白名单（`strict_fields: true`）、瞬态操作入参、审阅枚举与单卡不变量。
- `schema/lifecycle.yaml`：结单锁定态、托管时间戳保护、前置审阅超管门控与回收防护配置。
- `schema/views.yaml`：置顶 `INDEX.md` 五栏协同台账与 `00-index/02-工单总调度台.base` 声明式投影配置。
- `schema/rules.star`：工单立项、认领、跨主体接管、审阅防漂移与结单状态机纯函数规则。
- `schema/gates.yaml`：门禁依赖 DAG、`hooks/check_ticket_vol.py` 无执行位探针与交付冻结配置。
