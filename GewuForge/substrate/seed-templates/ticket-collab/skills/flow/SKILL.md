---
name: {{CLI_ALIAS}}-flow
description: {{DOMAIN_TITLE}}认领接手、多轮回复、提交阶段审阅、退回计次、暂缓恢复与弃权取消技能。
---
# 格物工单 · 在途流转、提审、退回与暂缓

`open`、`in_progress`、`in_review`、`returned` 共居 `<CAT>/active/` 原地流转；`paused` 迁入 `<CAT>/paused/`；`cancelled` 迁入 `<CAT>/closed/`（自动记录 `cancelled_from`）。

## 标准调用方式

- **认领接手与接单返修**（未过 `pre_review_status=approved` 会触发 `GUARD: INPUT_REQUIRED` 阻断；`returned` 校验 `return_to`）：
  `./gewu.command {{CLI_ALIAS}} put --scope <Scope> --id <单号> --actor <Agent> --set status=in_progress`
- **多轮进展回复**（不改状态与接手人；`MSG` 消息票无需认领，各方直接在 `open` 态回复）：
  `./gewu.command {{CLI_ALIAS}} put --scope <Scope> --id <单号> --actor <Agent> --append-body "<真实进展或核验反馈>"`
- **提交阶段门禁审阅**（切入 `in_review`）：
  `./gewu.command {{CLI_ALIAS}} put --scope <Scope> --id <单号> --actor <Agent> --set status=in_review --set review_gate=<G1|G2|DEC> --append-body "<送审证据>"`
- **退回上游返修**（切入 `returned`，自动累计 `return_count`，满 3 轮自动标记 `escalate_human` 提醒升级人类裁决）：
  `./gewu.command {{CLI_ALIAS}} put --scope <Scope> --id <单号> --actor <退回方> --set status=returned --set return_to=<目标主体> --set return_reason="<退回原因>"`
- **暂缓搁置与条件恢复**：
  `put --id <单号> --actor <主体> --set status=paused --set pause_reason="<原因>" --set resume_when="<恢复条件>"` 或 `put --id <单号> --actor <主体> --set status=open --append-body "<恢复依据>"`
- **跨主体接力弃权与终止取消**：
  `put --id <单号> --actor <原接手方> --set status=open --append-body "<交接断点>"` 或 `put --id <单号> --actor <主体> --set status=cancelled --append-body "<终止依据>"`
