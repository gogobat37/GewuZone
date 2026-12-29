---
name: audit-run
description: GewuAudit 空间与业务域专项安全合规审计执行技能，支持空间合规、提示词注入、供应链、外泄防线、共因失效、命名防混淆（及 all）与 custom 对象 CRUD。
---
# 专项安全合规审计执行与台账管理（audit-run）

1. 安全与合规基线审计：`./gewu.command audit run --profile space-compliance|prompt-injection|supply-chain|exfil-and-acl|common-cause|naming-clarity|copilot-forensics|all --target all [--strict] [--no-report]`（自动创建 `<YYMM>-<8hex>` 对象并入账 `G01-findings/` 与 `G02-reports/`；其中 `copilot-forensics` 纯只读交叉核验副驾对话账本、网关日志与 `admin-audit.jsonl`）。
2. 新建空白自定义审计对象：`./gewu.command audit ops --mode init-scope --title "<专项名称>" --profile custom`。
3. 查阅、筛选与管理历史对象：`./gewu.command audit ops --mode list-scopes [--profile <专题>] [--status open]`、`update-scope`、`archive-scope` 与 `delete-scope`。
4. 如需诊断业务域调用链与数据卷效能，改走母机热检 `./gewu.command forge check --target <all|Domain> --efficiency`。
