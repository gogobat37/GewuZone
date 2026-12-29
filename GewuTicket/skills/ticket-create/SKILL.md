---
name: ticket-create
description: 格物协同工单域作用域初始化、标准工单（SYS/MSG/DEC/PROC/DLV）立项建单与 request_key 幂等复用技能。
---
# 格物工单 · 立项建单与作用域配置

先调用 `./gewu.command ticket put --type proc_ticket --template` 查看标准字段骨架；长正文通过 `--body-file -` 经标准输入传入。

## 1. 标准调用方式

- **初始化工单作用域**（按需创建各票种状态桶、`INDEX.md` 与 `02-工单总调度台.base`）：
  `./gewu.command ticket ops --scope <WS-0001|PROD-0001|GewuForge> --mode init-scope`
- **开立 `SYS` 系统变更票**（自动置 `pre_review_status=pending` 与 `need_human=true`）：
  `./gewu.command ticket put --scope <Scope> --actor <Agent> --type sys_ticket --set title="<系统变更摘要>" --set request_key="<稳定任务键>" --set write_scope="[GewuForge/substrate]" --set start_commit="<sha1>" --body-file -`
- **开立 `PROC` / `MSG` / `DEC` / `DLV` 协同工单**：
  `./gewu.command ticket put --scope <Scope> --actor <Agent> --type <proc_ticket|msg_ticket|dec_ticket|dlv_ticket> --set title="<标题>" --set request_key="<稳定任务键>" [--set to_agent="<目标Agent|all>"] --body-file -`

## 2. 幂等防撞与票种纪律

- 标准票种限定为 `sys_ticket`、`msg_ticket`、`dec_ticket`、`proc_ticket`、`dlv_ticket`，仅 `SYS` 允许声明 `write_scope`。
- 同一任务重试传相同 `request_key` 自动幂等复用在途原票；若同 `request_key` 标题或 `write_scope` 冲突会报 `E_KEY_CONFLICT`，须用 `query --id` 查原票并追加进展，禁止换键名掩盖冲突。
