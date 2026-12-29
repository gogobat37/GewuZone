---
name: ticket-gate
description: 格物协同工单域前置与完工防重放审阅（--expected-sha）、SYS 起止提交结单、重开、7/30 天冷归档与 shadow-rw 影子合入技能。
---
# 格物工单 · 防重放审阅、结单归档与影子合入

人类或授权主体办理前置、门禁或完工审阅及调整 `SYS` `write_scope` 前，须先调用 `query --id <单号>` 取最新 16 位 `approval_sha256` 并填入 `--expected-sha`（无真实用户指令禁止代签；凡 `SYS` 工单 `write_scope` 命中 `kernel` 或 `runtime` 微内核源码，在任何流程中均**必须由人类亲自批签**，严禁 Agent 代审或互批）。

## 1. 标准调用方式

- **前置审阅、门禁审阅与完工审阅**：
  `./gewu.command ticket put --scope <Scope> --id <单号> --actor <审阅人> --expected-sha <approval_sha256> --set <pre_review_status|review_status|post_review_status>=approved --append-body "<真实授权依据>"`
- **正常结单与人类重开**（`MSG` 由发起方 `created_by` 直接 `done`；派单须创建方先签阅 `creator_approved=true`；`SYS` 须附合法 7~40 位十六进制 `finish_commit` 与 `--set complete_l1=true`）：
  `./gewu.command ticket put --scope <Scope> --id <SYS-0001> --actor <接手方> --set status=done --set complete_l1=true --set finish_commit="<sha2>" --append-body "完成反馈：start_commit=<sha1>; finish_commit=<sha2>; tests=<实测摘要>"`
  `./gewu.command ticket put --scope <Scope> --id <单号> --actor <人类> --set status=open --append-body "<重开原因>"`
- **`SYS` 盒外真实 Git 提交拓扑与 `write_scope` 核验**（纯内核不调 `git`，结单前调用核验真实提交祖先关系与改动范围，无 `.git` 时自动降级标注 `declared_only`）：
  `./gewu.command ticket tool sys_git_verify --ticket <SYS-0001> --scope <Scope> [--finish <sha2>] [--allow-dirty]`
- **7 天冷归档与 30 天超期清理**（`done`/`cancelled` 自动顺带执行，`post_review_status=pending_review` 自动暂留 `closed/` 防漏）：
  `./gewu.command ticket ops --scope <Scope> --mode archive-sweep`
- **`shadow-rw` 增量影子核验、防漂移合入与丢弃**：
  `./gewu.command ticket ops --scope <Scope> --mount-mode shadow-rw [--shadow-dir <名称>] --mode shadow-diff|shadow-apply|shadow-drop`
