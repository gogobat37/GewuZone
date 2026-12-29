---
doc_type: "usecase"
uc_id: "UC-02-shadow-mount-and-archive-sweep"
title: "只读查票（ro）、shadow-rw 影子协作与 7/30 天冷归档路书"
scenarios: "只读挂载审计查票、shadow-rw 隔离批处理合入、7/30 天冷归档巡检"
tags: ["ro", "shadow-rw", "冷归档", "防漂移"]
updated: "2026-12-10"
updated_by: "Agent"
---

# UC-02：只读查票（ro）、shadow-rw 影子协作与 7/30 天冷归档路书

## 触发信号
在只读（`ro`）挂载下审计查票、分段阅读长票、多 Agent 用 `shadow-rw` 隔离批处理并合入底卷，或排查 7 天冷归档与 30 天超期清理时必读。

## 高频损耗与直通对策
| 损耗点 | 常见误区 | 标准直通做法 |
| :--- | :--- | :--- |
| 对 `ro` 卷发写命令触发阻断 | 在 `--mount-mode ro` 下调 `put`/`trash` 触发 `E_READONLY_MOUNT` | `ro` 卷仅执行 `status` 与 `query`（物理零写盘）；需隔离试写改用 `--mount-mode shadow-rw --shadow-dir <name>` |
| 底卷并发写入后强行合入影子 | 忽略底卷漂移盲目覆盖 | 先跑 `ops --mount-mode shadow-rw --mode shadow-diff` 核对增量，再 `shadow-apply`（若底卷漂移自动报 `E_SHADOW_CONFLICT` 保护底卷），放弃则 `shadow-drop` |
| 完工后待审单据怕被自动归档淹没 | 担心 7 天扫盘移走待人类复审单据 | 置 `require_post_review=true`（结单自动进 `post_review_status=pending_review`），`archive-sweep` 自动将其暂留 `closed/`（`held_unreviewed`）直至人类补签 |

## 黄金流水线
1. 只读排查：`query --scope <Scope> --mount-mode ro --status open,in_review,returned` -> `query --id PROC-0001 --lines 1:80 --mount-mode ro`。
2. 影子协作：`put --scope <Scope> --mount-mode shadow-rw --shadow-dir batch1 ...` -> `ops --scope <Scope> --mount-mode shadow-rw --shadow-dir batch1 --mode shadow-diff` -> `shadow-apply`（或 `shadow-drop`）。
3. 归档巡检：`ops --scope <Scope> --mode archive-sweep`（超 30 天清理单仍可用 `query --id <单号>` 只读查回 `purged` 终态回执）。
