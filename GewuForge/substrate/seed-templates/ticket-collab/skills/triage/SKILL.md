---
name: {{CLI_ALIAS}}-triage
description: {{DOMAIN_TITLE}}只读查阅单据详情、队列按状态与审阅态筛选、分段精读与已清理归档票回查技能（兼容 ro 挂载）。
---
# 格物工单 · 只读查阅、队列筛选与看板同步

所有 `status` 与 `query` 调用零写盘，可在 `rw`、`ro`、`shadow-rw` 挂载模式下安全执行。

## 标准调用方式

- **查看作用域全景与门禁状态**：
  `./gewu.command {{CLI_ALIAS}} status --scope <Scope> [--mount-mode ro]`
- **查单票详情与当前防重放 `approval_sha256`**（大票加 `--lines 1:80` 分段精读；超 30 天已清理单同样按原 ID 只读返回 `purged` 终态回执）：
  `./gewu.command {{CLI_ALIAS}} query --scope <Scope> --id <SYS-0001,PROC-0001> [--lines 1:80] [--with-graph] [--mount-mode ro]`
- **队列筛选**（按票种、状态、预审或后审状态与关键词）：
  `./gewu.command {{CLI_ALIAS}} query --scope <Scope> [--type sys_ticket] [--status open,in_review,returned] [--where pre_review_status=pending] [--where post_review_status=pending_review] [--q "<关键词>"]`
- **手动刷新台账与工单总调度台看板**（`00-index/02-工单总调度台.base`）：
  `./gewu.command {{CLI_ALIAS}} ops --scope <Scope> --mode dispatch-sync`
