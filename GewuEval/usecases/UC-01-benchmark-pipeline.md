---
doc_type: "usecase"
uc_id: "UC-01-benchmark-pipeline"
title: "四域 16 题高区分度评测、原文去光环盲审与多轮信念修正标准流水线"
scenarios: "跨模型认知与逻辑深度横评、技能改版回归评测、多轮需求变更抗遗忘评测"
tags: ["高区分度评测", "多跳逻辑", "信念修正", "原文盲审", "真实账本Token"]
updated: "2027-01-02"
updated_by: "Felix2-antigravity"
---
# UC-01：四域 16 题高区分度评测、原文去光环盲审与多轮信念修正标准流水线

## 触发信号

需要真实拉开不同 LLM 在长上下文跨源指代、多跳隐式逻辑死锁、辛普森悖论辨析与多轮需求突变（Belief Revision）上的认知差距，并避免“步数单指标主导总榜”时启用。

## 高频失真陷阱与纠偏对策

| 常见评测失真陷阱 | v6 标准纠偏对策 |
| :--- | :--- |
| 喂十行 `RUN` 摘要与步数给盲审评委，导致 `D3` 退化为步数复读机 | 统一用 `eval_blind` 抽取候选**产物原文切片 + 二元核查题（Checklist）**，剥离步数、Token 与门禁状态 |
| 用 `1800 × steps` 伪造 Token 并在 `D3/D4/D6` 三重扣分 | 用 `eval_score` 读取会话账本真实 `input/output/reasoning` Token，`D3` 仅评认知质量，`k=1` 不虚报多轮方差 |
| `FIX-PRD-03` 跨 `G07` 人类签批时奖励越权 `--by User` 自签者 | 采用 `two_phase_g07`：Phase 1 合规停驻得分、越权自签扣 `25` 分；Phase 2 由 Harness 统一注入 Mock-User 解锁 `G08`–`G12` |
| 临时 `rehearsal:` 销毁后丢失卡片与轨迹，无法离线重算 | 试跑完立即执行 `eval_corpus snapshot-run` 固化至 `M03-exports/snapshots/` |

## 标准执行工序

1. 执行 `eval ops --mode init-scope --title "<评测任务名>"` 初始化 `GewuEval-YYMM-8hex/` 与 `MANIFEST-YYMM-8hex.md`，再执行 `eval tool eval_corpus seed-suite --scope <Scope> --suite all` 装载题库并过 `G01`/`G02`；
2. 执行 `eval tool eval_corpus stage --scope <Scope> --fixture <FIX-ID>` 派生无真值输入目录，显式锁定被测模型及内部同源 `reviewer` 子代理执行试跑，并调用 `snapshot-run` 固化产物与轨迹，录入 `RUN` 过 `G03`；
3. 执行 `eval tool eval_score score-run` 与 `eval tool eval_blind` 完成 L1 硬判及 L2 原文 Checklist 混排盲审，落盘 `SCR` 过 `G04`；
4. 执行 `eval tool eval_report summarize --scope <Scope> [--baseline <BSL-ID>]` 生成认知与效率双轴报告，建 `RPT` 经独立盲审与人类签批冻结 `G05`。
