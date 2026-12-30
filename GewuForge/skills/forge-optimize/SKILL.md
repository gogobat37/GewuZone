---
name: forge-optimize
description: 聚合业务域试车或使用阶段的 trace-debug.jsonl、盲审返修记录与人类评估点选择题反馈（diag-feedback.jsonl），自动归因演进下一轮沙盘契约、评分标准、技能与避坑路书。
---
# 基于轨迹与诊断反馈的业务域定向优化（forge optimize）

当新域或存量域通过 `./gewu.command forge trial` 完成沙盘实境试车、问题建议记录与环境拆除（或运行期暴露高频摩擦）后，调用 `forge optimize` 自动生成可审计的契约演进沙盘，再用 `forge trial` 或 `forge certify` 验证闭环。

## 1. 信号归因与演进分层

1. **机器轨迹与自动问题捕获**（`90-system/logs/trace-debug.jsonl`、`state/reviews/*.json` 与 `auto-issues.jsonl`）：自动统计 `GUARD: PARAM_FIX`、高频错误码、受责卡片与盲审打回评语，沉淀 `usecases/UC-90-diag-remediation.md` 避坑路书并校准技能命令提示。
2. **沙盘试车问题与建议记录**（`90-system/logs/diag-feedback.jsonl` 与 `S10-system/companion/`）：读取测试过程中指令记录的问题、负约束建议与评估点反馈（`A`..`E`），逆向溯源至目标门禁 `rubrics/*.md`、上游门禁把关标准或创作端 `skills/*/SKILL.md`（严格守住 Rubric `<= 40` 行、Skill `<= 50` 行预算与文风门禁）。
3. **工程台账留痕、跨平台与上下文核查**：在 `vol://GewuForge/<YYMM>-<8hex>/` 派生收敛讨论卡并更新 `G02-mof` 议案指向新沙盘 `G03-sandbox/XX/domain_pkg`，对照 [UC-02 工作舱调优演进路书](../../usecases/UC-02-workpod-design-and-optimization-playbook.md) 核查 `tool_sdk.safe_temp_dir()`（禁裸 `TemporaryDirectory`）、跨平台入口、两段式检索节俭、`gap_notes` 与轻量书签沉淀；支持直接读取沙盘 `trial_data/`（或 `--from-trial <YYMM>-<8hex>` 归档包）以及经 `--from-audit <YYMM>-<8hex>` 导入 `GewuAudit` 审计报告，并衔接 `forge certify` 出厂认证。

## 2. 常用命令

```sh
./gewu.command forge trial start --target GewuContract
./gewu.command forge trial record --target GewuContract --note "补充违约金上限必填校验"
./gewu.command forge trial teardown --target GewuContract
./gewu.command forge optimize --target GewuContract --trial certify
./gewu.command forge optimize --target GewuSpace --from-audit <YYMM>-<8hex> --trial certify
```
