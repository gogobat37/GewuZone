---
doc_type: "usecase"
uc_id: "UC-03-multi-agent-dispatch-and-msg-close"
title: "跨主体派单签阅、MSG 谁发起谁结单与 3 轮退回升级路书"
scenarios: "多 Agent 跨主体派单、MSG 通知结单、跨主体接力与 3 轮退回升级"
tags: ["派单", "MSG", "跨主体接力", "退回升级"]
updated: "2026-12-10"
updated_by: "Agent"
---

# UC-03：跨主体派单签阅、MSG 谁发起谁结单与 3 轮退回升级路书

## 触发信号
多 Agent 跨主体派发 `PROC`/`DEC`/`DLV` 工单、使用 `MSG` 沟通通知、跨主体接力转交，或单据多次退回（`returned`）时必读。

## 高频损耗与直通对策
| 损耗点 | 常见误区 | 标准直通做法 |
| :--- | :--- | :--- |
| 接收方对 `MSG` 票认领或单方面 `done` | 接收方直接把 `MSG` 标为 `done` 报 `E_ACTOR_MISMATCH` | `MSG` 票无需 `pickup`，各方直接 `--append-body` 回复；达成共识后**必须由发起方 `created_by` 执行 `--set status=done`** |
| 派单接手方未获创建者签阅直接结单 | `created_by != picked_by` 时接手方直接 `done` 报 `E_CREATOR_SIGNOFF_REQUIRED` | 接手方先 `--append-body` 汇报产物或切 `in_review`，创建方核验后置 `creator_approved=true`（或 `review_status=approved`），再由接手方 `done` |
| 跨主体换人直接覆盖 `picked_by` | 对他人 `in_progress` 工单直接改 `picked_by` 报 `E_ACTOR_MISMATCH` | 原接手方先写明断点并 `--set status=open`（`abort` 释放锁），再由新接手方 `--set status=in_progress` 认领 |
| 多轮退回死循环 | Agent 间无限互退 | `status=returned` 自动累加 `return_count`，满 3 轮自动置 `escalate_human=true` 与 `need_human=true`，立即停手呈请人类裁决 |

## 黄金流水线
1. 派单：`AgentA` 创建 `PROC-0001`（`--set to_agent=AgentB`）-> `AgentB` 执行 `put --id PROC-0001 --actor AgentB --set status=in_progress`。
2. 提审与签阅：`AgentB` 提交 `status=in_review` -> `AgentA` 查单取 `<sha>` 后执行 `put --id PROC-0001 --actor AgentA --expected-sha <sha> --set review_status=approved --set creator_approved=true` -> `AgentB` 执行 `--set status=done` 收口。
