---
name: ticket-flow
description: 格物协同工单域认领接手、无损跨主体接管、多轮回复、提交门禁审阅（in_review）、退回计次（returned）、暂缓恢复与弃权取消技能。
---
# 格物工单 · 在途流转、无损接管、提审、退回与暂缓

`open`、`in_progress`、`in_review`、`returned` 共居 `<CAT>/active/` 原地流转；`paused` 迁入 `<CAT>/paused/`；`cancelled` 迁入 `<CAT>/closed/`（自动记录 `cancelled_from`）。

## 1. 标准调用方式

- **认领接手或接单返修**（未过 `pre_review_status=approved` 会触发 `GUARD: INPUT_REQUIRED` 阻断；`returned` 校验 `return_to`）：
  `./gewu.command ticket put --scope <Scope> --id <单号> --actor <Agent> --set status=in_progress`
- **跨会话 / 新 Agent 无损接管**（原办理人或定向目标离线时，凭 16 位 `--expected-sha` + `--set takeover=true` 与接管说明一步接棒，自动记录 `handoff_from` 且不累加 `return_count`）：
  `./gewu.command ticket put --scope <Scope> --id <单号> --actor <NewAgent> --expected-sha <sha16> --set status=in_progress --set takeover=true --append-body "<接管断点说明>"`
- **多轮进展回复**（不改状态与接手人；`MSG` 消息票无需认领，各方直接在 `open` 态回复，对话流追加不污染下游新鲜度与签阅核心摘要）：
  `./gewu.command ticket put --scope <Scope> --id <单号> --actor <Agent> --append-body "<真实进展或核验反馈>"`
- **提交阶段门禁审阅**（切入 `in_review`）：
  `./gewu.command ticket put --scope <Scope> --id <单号> --actor <Agent> --set status=in_review --set review_gate=<G1|G2|DEC> --append-body "<送审证据>"`
- **退回上游返修**（切入 `returned`，自动累计 `return_count`，满 3 轮自动标记 `escalate_human` 提醒升级人类裁决）：
  `./gewu.command ticket put --scope <Scope> --id <单号> --actor <退回方> --set status=returned --set return_to=<目标主体> --set return_reason="<退回原因>"`
- **暂缓搁置与条件恢复**：
  `put --id <单号> --actor <主体> --set status=paused --set pause_reason="<原因>" --set resume_when="<恢复条件>"` / `put --id <单号> --actor <主体> --set status=open --append-body "<恢复依据>"`
- **跨主体接力弃权与终止取消**：
  `put --id <单号> --actor <接手方或接管方> --expected-sha <sha16> --set status=open --append-body "<交接断点>"` / `put --id <单号> --actor <主体> --set status=cancelled --append-body "<终止依据>"`
