---
name: audit-remediate
description: GewuAudit 整改联动与结项复测技能，将高危发现经 peer-call 派发至 GewuTicket 或馈入 GewuForge optimize 闭环核销。
---
# 整改派单与复测结项（audit-remediate）

1. 查阅对象内 `G02-reports/remediation.md` 与 `G01-findings/FND-*.md`，按 `P0 -> P1 -> P2` 排序推进整改。
2. 通过 `./gewu.command peer-call --from GewuAudit --to GewuTicket -- put ...` 派发 `SYS`/`PROC` 整改工单，或在 `GewuForge` 执行 `forge optimize --from-audit <id>`。
3. 复测通过后更新 `FND` 状态为 `fixed`，执行 `audit gate --scope <id> --id G02 --mode signoff --by <签批人>` 冻结结项。
