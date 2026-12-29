---
doc_type: "usecase"
uc_id: "UC-02-shadow-mount-and-archive-sweep"
title: "只读查票（ro）、shadow-rw 影子协作与 7/30 天冷归档路书"
status: "verified"
bound_firmware_sha16: "cb339501b40dec2e"
bound_substrate_version: "3.0.0"
last_verified_at: "2026-12-26"
scenarios: "只读挂载审计查票、shadow-rw 隔离批处理合入、7/30 天冷归档巡检"
tags: ["ro", "shadow-rw", "冷归档", "防漂移"]
updated: "2026-12-10"
updated_by: "Agent"
---
# UC-02：只读查票（ro）、shadow-rw 影子协作与 7/30 天冷归档路书

## 适用场景

在只读（`ro`）挂载下审计查票、分段阅读长票、多 Agent 用 `shadow-rw` 隔离批处理并合入底卷，或排查 7 天冷归档与 30 天超期清理时使用。

## 常见误区与处理对策

| 常见误区 | 推荐做法 |
| :--- | :--- |
| 在 `--mount-mode ro` 下调用 `put` 或 `trash` 触发 `E_READONLY_MOUNT` | `ro` 卷仅执行 `status` 与 `query`（零写盘）；需要隔离试写时改用 `--mount-mode shadow-rw --shadow-dir <name>` |
| 忽略底卷并发写入直接覆盖合入影子 | 先运行 `ops --mount-mode shadow-rw --mode shadow-diff` 核对增量，再 `shadow-apply`（若底卷漂移自动报 `E_SHADOW_CONFLICT` 保护底卷），放弃则 `shadow-drop` |
| 担心 7 天扫盘移走待人类复审的结单单据 | 结单时置 `require_post_review=true`（自动进入 `post_review_status=pending_review`），`archive-sweep` 会将其暂留 `closed/`（`held_unreviewed`）直至人类补签 |

## 常用命令序列

1. 只读排查：`query --scope <Scope> --mount-mode ro --status open,in_review,returned` -> `query --id PROC-0001 --lines 1:80 --mount-mode ro`。
2. 影子协作：`put --scope <Scope> --mount-mode shadow-rw --shadow-dir batch1 ...` -> `ops --scope <Scope> --mount-mode shadow-rw --shadow-dir batch1 --mode shadow-diff` -> `shadow-apply`（或 `shadow-drop`）。
3. 归档巡检：`ops --scope <Scope> --mode archive-sweep`（超 30 天清理单仍可用 `query --id <单号>` 只读查回 `purged` 终态回执）。
