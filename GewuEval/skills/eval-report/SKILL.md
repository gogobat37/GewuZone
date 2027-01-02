---
name: eval-report
description: GewuEval 认知主轴与执行经济双轴评估报告（RPT）汇总、极差方向精确比对与黄金回归基线（BSL）封印技能（G05）。
---
# 认知与效率双轴评估报告及基线封印（G05）

跨平台入口：macOS/Linux 用 `./gewu.command` + `python3`，Windows 用 `.\gewu.cmd` + `python`。

1. **生成双轴对比报告草稿**：执行 `./gewu.command eval tool eval_report summarize --scope <Scope> [--baseline <BSL-ID>]`，在 `60-exports/` 输出报告草稿，独立呈现「认知理解与多跳逻辑得分（`D2/D3/D5` + `Checklist` + 信念修正）」与「协议及执行经济（`D1/D4` + `First-Pass Yield` + 真实 Token）」，并精确计算极差收窄/扩大方向。
2. **披露盲区并落盘 `RPT`**：核实 `gap_notes`（明确披露采样次数 `k`、Token 账本来源与覆盖题集），通过 `./gewu.command eval put --scope <Scope> --type eval_report --set member_ids=[...] --body-file <草稿>` 写入 `G05-reports/deliverables/`。
3. **G05 独立盲审与人类签批冻结**：依次执行 `gate --scope <Scope> --id G05 --mode check`、独立审阅子代理 `record-review` 与人类签批 `human-signoff`，同版锁定成员 `SCR`/`RUN`/`CASE`。
4. **封印回归基线（`BSL`）**：确认本批次真实绑定有效后，以 `put --type baseline --set status=sealed` 落盘 `G06-baselines/BSL-*`（失效旧基线可流转至 `superseded`）。
