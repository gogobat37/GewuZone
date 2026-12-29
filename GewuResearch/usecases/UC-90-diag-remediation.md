---
doc_type: "usecase"
uc_id: "UC-90-diag-remediation"
title: "诊断试车高频摩擦与走查避坑路书"
status: "verified"
bound_firmware_sha16: "cb339501b40dec2e"
bound_substrate_version: "3.0.0"
last_verified_at: "2026-12-26"
scenarios: "诊断试车避坑与门禁返修收敛"
tags: ["诊断", "避坑", "门禁"]
updated: "2026-12-16"
updated_by: "ForgeOptimizer"
---
# UC-90：诊断试车高频摩擦与走查避坑路书

## 1. 适用场景与触发信号

汇总 `GewuResearch` 试车轨迹与人类评估点反馈沉淀的实操避坑清单。

## 2. 高频损耗与直通对策

| 信号来源 | 暴露问题 | 直通对策 |
| :--- | :--- | :--- |
| `E_SELF_REVIEW_FORBIDDEN`（1 次） | 参数或状态未对齐契约 | 先调 `put --template` 或 `status` 按 `recovery_argv` 直通执行 |
| `E_STATUS_NOT_CONVERGED`（1 次） | 参数或状态未对齐契约 | 先调 `put --template` 或 `status` 按 `recovery_argv` 直通执行 |
| `E_VERIFY_HOOK_FAILED`（1 次） | 参数或状态未对齐契约 | 先调 `put --template` 或 `status` 按 `recovery_argv` 直通执行 |
| `G4` 选项 `A` | 用户认可课题方向与第一轮需求理解，继续生成选购对比提纲并推进资料研究 | 按更新后的评分标准与创作技能逐项自检 |
| `G4` 选项 `E` | SandboxTrial(2612-4d8f7847): GewuResearch 沙盘试车共记录 5 步决策与改进建议 | 按更新后的评分标准与创作技能逐项自检 |
| `PARAM_FIX`（`ops --id`） | 误以为状态迁移走 `research ops --id ... --status ...` 或 `--kind` | 改卡片状态一律走 `research put --scope default --id <ID> --set status=<状态>`，冷冻走 `trash`，详见 [UC-05](UC-05-card-status-transition-and-ops-boundary.md) |
| `enforce` 首次写盘暂停 | 未先 `checkin` 即调用 `research put` 被身份守卫拦截 | 先执行 `./gewu.command checkin --client <client> --model <模型短名>` 报到（无会话 ID 终端加 `--actor <代号>`） |

## 3. 最短执行流水线与验收锚点

1. 开启分段交互试车：`./gewu.command research tool trial_drive start --scope <实例>`。
2. 制卡过门后执行 `queue` 与 `answer` 完成评估点闭环。
