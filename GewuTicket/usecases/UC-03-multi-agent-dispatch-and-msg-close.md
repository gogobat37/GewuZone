---
doc_type: "usecase"
uc_id: "UC-03-multi-agent-dispatch-and-msg-close"
title: "跨主体派单签阅、MSG 结单与无损接管路书"
status: "verified"
bound_firmware_sha16: "cb339501b40dec2e"
bound_substrate_version: "3.0.0"
last_verified_at: "2026-12-26"
scenarios: "多 Agent 跨主体派单、MSG 通知结单、原会话失联无损接管与 3 轮退回升级"
tags: ["派单", "MSG", "跨主体接力", "无损接管", "退回升级"]
updated: "2026-12-14"
updated_by: "Agent"
---
# UC-03：跨主体派单签阅、MSG 结单与无损接管路书

## 适用场景

多 Agent 跨主体派发 `PROC` / `DEC` / `DLV` 工单、使用 `MSG` 沟通通知、原办理会话离线后新 Agent 随时接手推进，或处理多次退回（`returned`）单据时使用。

## 常见误区与处理对策

| 常见误区 | 推荐做法 |
| :--- | :--- |
| 接收方无防撞摘要直接把 `MSG` 标为 `done` 报 `E_ACTOR_MISMATCH` | `MSG` 票达成共识后优先由发起方 `created_by` 结单；若原发起会话已离线，接棒方传 `--expected-sha <sha16> --set takeover=true --set status=done --append-body "<收口依据>"` 代为结单留痕 |
| `created_by != picked_by` 时接手方未获签阅直接结单，或签阅后又改写交付正文导致 `review_status=stale` | 接手方定稿后再切 `in_review`，由创建方或独立审阅方凭 `--expected-sha` 签 `review_status=approved`（或 `creator_approved=true`）；签阅绑定核心交付摘要，改稿后须重签 |
| 原接手方失联后新 Agent 盲目覆盖 `picked_by` 报 `E_ACTOR_MISMATCH` | 新 Agent 先 `query --id` 取最新 `approval_sha256`，再执行 `--expected-sha <sha16> --set status=in_progress --set takeover=true --append-body "<接管说明>"` 无损接棒（不增加 `return_count`） |
| Agent 之间多轮互退陷入循环 | `status=returned` 自动累加 `return_count`，满 3 轮自动置 `escalate_human=true` 与 `need_human=true`，立即停手呈请人类裁决 |

## 常用命令序列

1. 派单与无损接棒：`AgentA` 创建 `PROC-0001`（`--set to_agent=AgentB`）-> 若 `AgentB` 会话中断，`AgentC` 执行 `put --id PROC-0001 --actor AgentC --expected-sha <sha16> --set status=in_progress --set takeover=true --append-body "接替推进"`。
2. 提审与签阅：`AgentC` 提交 `status=in_review` -> `AgentA`（或独立审阅方 `ReviewerX`）执行 `put --id PROC-0001 --actor ReviewerX --expected-sha <sha16> --set review_status=approved` -> `AgentC` 执行 `--set status=done` 收口。
