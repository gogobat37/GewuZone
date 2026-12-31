---
schema_version: "gewu.kernel/v3"
domain_id: "GewuAudit"
cli_alias: "audit"
title: "格物空间与工作舱专项安全合规审计工作舱"
workflow_topology: "ad_hoc_ledger"
domain_tier: "assisted"
default_authority: "interactive"
uses_packs:
  - "bundle-export"
peer_domains:
  - "GewuForge"
  - "GewuTicket"
---
# GewuAudit · 格物空间与工作舱专项安全合规审计工作舱

## 1. 领域定位与方法论

`GewuAudit` 聚焦于 `GewuSpace` 控制面、全部在线/离线业务域、共享 `packs/` 与技能发现链的**纯粹安全与合规基线审计**（`space-compliance`、`prompt-injection`、`supply-chain`、`exfil-and-acl`、`common-cause`、`naming-clarity`、`all`）及 `custom` 自定义专项审计（原调用链与数据卷效能诊断已统一并入 `GewuForge` 的 `./gewu.command forge check --efficiency`）。每次审计即一个时间有序对象 `volumes/GewuAudit-data/<YYMM>-<8hex>/`，采用 `G01-findings` / `G02-reports` + `M01-decision` / `M02-workbench` + `S10-system` 结构与两级轻重分层门禁（`G01` 轻门自动采集校验、`G02` 重门人类签批冻结），对象根部保持开放弹性以自由存放脱敏证据子目录。

```mermaid
flowchart LR
    RUN["audit run --profile <安全专题>"] --> FND["G01-findings/ FND 分级发现卡"]
    RUN --> RPT["G02-reports/ RPT 审计报告与 JSON"]
    FND --> TKT["peer-call GewuTicket 整改工单"]
    RPT --> FG["GewuForge forge optimize --from-audit"]
```

## 2. 安全只读边界

- 仅在 `GewuSpace/policies/governance.yaml` 显式声明 `audit_readonly_domains: ["GewuAudit"]` 且通过 16 位固件验签后执行跨域只读扫描；对所有目标域与目标数据卷严格零写权限。
- 所有正式审计报告与发现卡片均经微内核 `put` 入账，脱敏零宿主路径并遵守 `0644` 无执行位与零符号链接不变量。
