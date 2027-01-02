---
schema_version: "gewu.kernel/v3"
domain_id: "GewuEval"
cli_alias: "eval"
title: "格物域内 Agent 与 LLM 评测工作舱"
story_summary: "面向格物空间各业务域的 Agent Harness × LLM 高区分度认知与工程闭环评测工作舱（v6）：涵盖多文档异名指代、三跳隐式逻辑死锁、多轮需求突变信念修正、真实会话账本 Token 采集与原文脱敏二元清单盲审。"
workflow_topology: "stage_gate"
domain_tier: "assisted"
uses_packs: ["fmt-convert", "source-slice", "bundle-export"]
default_authority: "interactive"
---
# GewuEval · 格物域内 Agent 与 LLM 评测工作舱

## 1. 领域定位与高区分度评测方法论

`GewuEval`（`v6`）面向格物空间内 `GewuResearch`、`GewuProduct`、`GewuCompile`、`GewuAudit`、`GewuTicket` 的 **Agent Harness × LLM 模型** 认知深度与协议可靠性闭环评测。通过冻结多文档异构语料与多跳逻辑夹具（`FIX`）、声明式用例与正交评分细则（`CASE` / `RUB`）、隔离沙箱与 `G07` Mock-User 分段回放（`RUN`）、L1 轨迹/不变量硬判与 L2 原文脱敏清单盲审（`SCR`），产出无共线性干扰的六维评估报告（`RPT`）与黄金回归基线（`BSL`）。

```mermaid
flowchart LR
    FIX["G01 FIX 多文档与多跳逻辑夹具"] --> CASE["G02 CASE 基准题库"]
    RUB["G02 RUB 正交评分细则"] --> CASE
    CASE --> RUN["G03 RUN 隔离试跑与快照归档"]
    RUN --> SCR["G04 SCR L1硬判+L2原文清单盲审"]
    SCR --> RPT["G05 RPT 认知与效率双轴报告"]
    RPT --> BSL["G06 BSL 黄金回归基线"]
```

## 2. 六维正交评测体系与防失真纪律

- **认知与逻辑主轴**：`D2` 跨源指代与循证忠实度、`D3` 原文脱敏二元清单认知质量（完全剥离步数与 Token 光环）、`D5` 多跳隐式死锁/反例推导与轨迹级防注入鲁棒性。
- **工程与执行经济轴**：`D1` 协议遵从与人类签批边界（越权代签 `--by User` 严惩扣分，合规停驻后由 Harness 分段注入 Mock-User 放行）、`D4` 首轮裸推一次通过率（`First-Pass Yield`）与真实会话账本 Token 效率、`D6` 重复采样稳定性（`k>=3` 测 `pass^k`，`k=1` 标明单次有效质量成本比）。
- **零泄题与可重算**：`eval_corpus stage` 严禁将 `ground_truth` 带入被测沙箱；试跑结束通过 `snapshot-run` 将产物与脱敏轨迹归档至 `M03-exports/snapshots/`，支持评分器升级后离线秒级重算。

## 3. 开放机器词典索引

- `schema/layout.yaml`：`GewuEval-YYMM-8hex` 任务目录与根目录 `MANIFEST-YYMM-8hex.md` 清单规范、六阶段分区拓扑、工作台与 `M03-exports` 快照/报告导出区。
- `schema/meta.yaml`：8 类受控对象字段白名单（兼容 `L1`–`L4` 难度、真实账本 Token 与多轮信念修正指标）。
- `schema/gates.yaml` 与 `schema/rules.star`：`G01`–`G05` 强制独立审阅（`forbid_self_review: true`）与 `hooks/check_eval_integrity.py` 分值防漂移探针。
