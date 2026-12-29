---
name: forge-certify
description: GewuForge 机器自动化出厂量化认证技能（forge certify），运行业务域标准工况、空间控制面独立认证与母机 L3 自举回归（--self），产出 candidate_sha16 与 certified 印章供 forge publish 签批。
---
# 机器出厂量化认证与母机自举回归（certify）

本技能专用于发布前的**无交互自动化出厂认证**（在沙盘搭建测试环境将新域暴露至工作区供 Agent 实操测试并记录问题建议，请使用 `./gewu.command forge trial start --target <Domain>`）。

1. **业务域隔离沙盘出厂认证**：在受管 `draft`（含 `--from-online`）或 `optimize` 通过契约、AST 与命名防混淆校验后，执行 `./gewu.command forge certify --target <GewuDomain>`（试车数据隔离写入 `G03-sandbox/XX/trial_data/`）。
2. **母机 L3 自举回归与空间控制面认证**：
   - 母机自举认证：执行 `./gewu.command forge certify --self [--self-scenario release|smoke]`，核验 `substrate/kernel` 与 `runtime/kernel` 16 位固件一致性、微内核行数预算（`<= 16500`）与 L3 回归套件，产出全树 `candidate_sha16` 与 `S10-system/state/self-trial-report.json`。
   - 空间控制面认证：执行 `./gewu.command forge certify --target GewuSpace [--sandbox <id>]`，在独立空工作区中实测 `space status`、`space doctor`（6/6）、单调 `ro` 挂载与空工作区自举，产出 16 位 `candidate_sha16`。
3. **核对四项硬门槛**：确认 `zero_deadlock_rate == 100`、`param_fix_rate < 10`、`zero_path_leak_rate == 100`、`blind_review_rounds <= 2`，且 `G02-mof` 状态晋升为 `certified` 后，交人类核对指纹执行 `forge publish`。
4. **未达标回修草案**：若任一指标或命名防混淆检查未通过，仅在受管沙盘 `domain_pkg/` 修正契约、工具脚本或 `Rubric` 判据后重新执行 `forge certify`。
