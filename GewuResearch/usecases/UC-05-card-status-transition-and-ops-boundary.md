---
doc_type: "usecase"
uc_id: "UC-05-card-status-transition-and-ops-boundary"
title: "卡片状态迁移（put --id --set status）、ops 运维边界与 enforce 身份报到速查"
status: "verified"
bound_firmware_sha16: "cb339501b40dec2e"
bound_substrate_version: "3.0.0"
last_verified_at: "2026-12-26"
scenarios: "修改 INQ/PRJ/ART/ATM/MOC 卡片状态（awaiting_feedback、confirmed、in_review、completed）、区分 put --id 与 ops --mode、避开 ops --id 触发 GUARD: PARAM_FIX、identity_mode enforce 冷启动 checkin"
tags: ["状态迁移", "put", "ops", "PARAM_FIX", "awaiting_feedback", "checkin", "identity", "避坑"]
updated: "2026-12-20"
updated_by: "Iris-antigravity"
---
# UC-05 · 卡片状态迁移（`put --id --set status`）、`ops` 运维边界与 `enforce` 身份报到速查

> [!abstract] 澄清 `GewuResearch` 中卡片状态流转的唯一正确入口（`research put --id <ID> --set status=<状态>`）与 `research ops` 运维命令的边界，消除因误读 `ops --help` 状态类参数导致的重复 `GUARD: PARAM_FIX` 试探，并给出 `identity_mode: enforce` 冷启动报到速查。

## 1. 核心铁律：改卡片状态一律走 `put --id`，绝不走 `ops`

1. **先查允许状态枚举**：不同卡片类型支持的 `status` 白名单不同，不确定时先执行零写盘自省：
   ```bash
   ./gewu.command research describe --object inquiry
   ./gewu.command research describe --object project
   ./gewu.command research describe --object artifact
   ```
2. **原地迁移状态或更新字段**（唯一入口）：对已存在的卡片复用 `put`，传入 `--id <ID>` 与 `--set status=<目标状态>`（可同时更新其他白名单字段）：
   ```bash
   # INQ-01 完成后置为等待用户反馈
   ./gewu.command research put --scope default --id <INQ-ID> --set status=awaiting_feedback

   # 用户选定方向后确认 INQ-01，并推进 PRJ 轮次
   ./gewu.command research put --scope default --id <INQ-ID> --set status=confirmed
   ./gewu.command research put --scope default --id <PRJ-ID> --set current_round=02

   # ART 交付包提审前切换至 in_review
   ./gewu.command research put --scope default --id <ART-ID> --set status=in_review
   ```
3. **冷冻下线与恢复例外**：要将卡片移入 `_inactive/` 冷冻隔离（`offline`）或解冻还原，统一走 `trash`（不要手改 `status=offline`）：
   ```bash
   ./gewu.command research trash --scope default --id <ID> --mode offline --note "<冷冻原因>"
   ./gewu.command research trash --scope default --id <ID> --mode restore --note "<恢复原因>"
   ```

## 2. 高频踩坑对照：为何 `research ops` 会报错或返回固件指标

| 误用命令 | 实际返回 | 根因与正解 |
| :--- | :--- | :--- |
| `research ops --id <ID> --status awaiting_feedback` | `GUARD: PARAM_FIX`（未知参数 `--id`） | `ops` 不针对单张卡片操作，不接受 `--id`；改卡片状态应走 `research put --scope default --id <ID> --set status=awaiting_feedback` |
| `research ops --kind transitions --id <ID>` | 同上（未知参数 `--id`） | `--kind` 是作用域元数据字段（写入 `scope.json`），不是状态流转子命令；查允许状态应走 `research describe --object <type>` |
| `research ops --kind help` / `--kind kinds` | `ok: true`，返回 `firmware` 与 `lint_metrics` | `ops` 未传 `--mode` 时默认执行 `verify-firmware` 固件自检，不会列出 `ops` 模式目录 |

> [!tip] `ops --help` 中 `--status` / `--target` / `--kind` / `--to` 的真实用途
> - `--status`、`--target`、`--kind`、`--profile`、`--title` 仅用于**作用域级**元数据维护（`--mode init-scope | update-scope | archive-scope`），写入 `scope.json`，与具体业务卡片无关。
> - `--partition`、`--from`、`--to` 仅用于 `--mode move-subdir` 批量迁移目录。
> - `GewuResearch` 常用 `ops --mode` 仅限运维场景：`verify-firmware`（默认）、`resolve-id-conflict`、`move-subdir`、`dispatch-sync`、`debug-trace`、`cockpit`、`shadow-diff|shadow-apply|shadow-drop`、`validate-commit`。

## 3. 冷启动 `identity_mode: enforce` 身份报到速查

当工作区处于 `identity_mode: enforce` 时，首次执行写盘命令（`put` / `trash` / `gate` / 写型 `ops`）会因未绑定执勤身份而暂停提示。按以下两步即可一次通过：

```bash
# 1. 新会话报到领取代号（示例客户端：opencode / claude-code / codex / cursor / antigravity）
./gewu.command checkin --client <client> --model <模型短名>

# 2. 随后正常执行写盘；若终端无会话 ID 自动绑定，则显式携带已登记 --actor <代号>（或设置 GEWU_ACTOR）
./gewu.command research put --scope default --id <ID> --set status=awaiting_feedback --actor <已登记代号>
```
