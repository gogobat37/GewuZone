---
name: audit-naming
description: GewuAudit 命名防混淆专项审计技能（naming-clarity），扫描全空间域名、技能名、工具名、门禁名与阶段/状态枚举中的重名、叠词、近音拼写与近义动词冲突。
---
# 命名清晰度与防混淆专项审计（audit-naming）

面向全空间或单域执行只读命名防混淆核查，阻断 Agent 与人类因相近名称误选命令、技能或门禁。

1. **执行全空间命名防混淆巡检**：
   `./gewu.command audit run --profile naming-clarity --target all --strict`
2. **仅核查单个业务域（免落盘快检）**：
   `./gewu.command audit run --profile naming-clarity --target <Domain> --strict --no-report`
3. **审计覆盖 5 类命名空间**：域名与 `cli_alias`、域技能与共享 `packs/`、`tools/` 与 `hooks/` 脚本、`schema/gates.yaml` 门禁 ID 与标题、`DOMAIN.md` 阶段标题与对象/状态/模式枚举。
4. **整改闭环**：高危（`P0/P1`）发现通过 `audit-remediate` 派单至 `GewuTicket` 或馈入 `forge optimize --from-audit` 重命名收口。
