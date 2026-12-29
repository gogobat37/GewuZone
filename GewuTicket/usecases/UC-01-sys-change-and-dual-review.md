---
doc_type: "usecase"
uc_id: "UC-01-sys-change-and-dual-review"
title: "冷启动、SYS 系统变更起止提交与防重放审阅路书"
status: "verified"
bound_firmware_sha16: "cb339501b40dec2e"
bound_substrate_version: "3.0.0"
last_verified_at: "2026-12-26"
scenarios: "冷启动接班、修改受管系统文件、办理 SYS 预审与起止提交结单"
tags: ["冷启动", "SYS", "防重放审阅", "系统变更"]
updated: "2026-12-10"
updated_by: "Agent"
---
# UC-01：冷启动、SYS 系统变更起止提交与防重放审阅路书

## 适用场景

接手冷启动任务，或需要修改任何域系统文件（`AGENTS.md`、`DOMAIN.md`、`schema/`、`rubrics/`、`skills/`、`GewuForge/`、`GewuSpace/`、`packs/`、根网关）办理 `SYS` 票预审、施工与结单时使用。

## 常见误区与处理对策

| 常见误区 | 推荐做法 |
| :--- | :--- |
| 未刷最新摘要直接改 `pre_review_status=approved` 报 `E_EXPECTED_SHA_REQUIRED` / `E_VERSION_MISMATCH` | 每次审阅前先运行 `query --id <SYS-xxxx>` 读取最新 16 位 `approval_sha256` 传入 `--expected-sha` |
| 重试时换标题重复建票 | 传入稳定 `--set request_key="<task-key>"` 幂等复用同主体同分类在途原票 |
| `SYS` 票结单未核销 `[L1]` 或漏填 `finish_commit` 触发 `E_DONE_GATE_BLOCKED` | 完成测试与提交后，结单传 `--set status=done --set complete_l1=true --set finish_commit="<sha2>" --append-body "完成反馈：..."` |

## 常用命令序列

1. 确认干净 Git 基线，`git rev-parse --short HEAD` 记录 `<sha1>`。
2. `put --scope <Scope> --actor <Agent> --type sys_ticket --set title="..." --set request_key="..." --set write_scope="[...]" --set start_commit="<sha1>" --body "## 1 断点\n\n- [ ] [L1] <任务与验收>"`
3. 获人类批准后：`query --id SYS-0001` 取 `<app_sha>` -> `put --id SYS-0001 --actor User --expected-sha <app_sha> --set pre_review_status=approved --append-body "<真实授权原话>"` -> `put --id SYS-0001 --actor <Agent> --set status=in_progress`
4. 施工、回归测试并提交 `<sha2>` 后：`put --id SYS-0001 --actor <Agent> --set status=done --set complete_l1=true --set finish_commit="<sha2>" --append-body "完成反馈：start_commit=<sha1>; finish_commit=<sha2>; tests=..."`
