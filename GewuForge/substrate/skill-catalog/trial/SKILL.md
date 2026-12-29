---
name: trial
description: 在 GewuForge 沙盘隔离环境中开启本业务域实境试车走查（forge trial），自动捕获报错并按用户指令记录问题与建议（协同 Companion），测试完成后拆除环境并衔接 forge optimize 优化。
---
# 业务域沙盘实境试车走查与问题记录

当人类或空间内 Agent 需要在 `GewuForge` 隔离沙盘中体验本域全路径流转、检视交付物质量并记录改进建议时激活本技能，统一通过 `./gewu.command forge trial` 驱动，并可配合 `tools/trial_drive.py` 与 `tools/cockpit_stage.py` 执行（机器出厂量化认证请改用 `forge certify`）。

## 1. 沙盘隔离搭建与通俗选题

1. **沙盘挂载与零污染**：通过 `./gewu.command forge trial start --target {{DOMAIN_ID}}` 在 `vol://GewuForge/<ForgeScope>/30-sandbox/<SB>/trial_data/{{DOMAIN_ID}}-data/` 搭建隔离测试卷，把沙盘 `AGENTS.md` 与 `skills/*` 动态暴露至工作区，自动开启 `debug-trace` 并保存初始快照 `STEP-0`。
2. **强制日常通用选题**：自动选用生活或办公常见易懂题材（如家电选购对比、办公护腰方案、周末露营清单），**严禁**使用格物、微内核、门禁、卡片、原子化等系统元概念作为试车内容。
3. **自动捕获与指令记录双轨并存**：测试过程中所有参数纠偏、门禁拦截与盲审打回均自动采集入账；用户或 Agent 亦可随时调用 `forge trial record --target {{DOMAIN_ID}} --note "<问题或建议>"` 同步写入 Companion 账本与 `diag-feedback.jsonl`。

## 2. 步进汇报、回退与拆除闭环

1. **步进检查点与汇报**：每完成关键阶段可调用 `forge trial step-report --target {{DOMAIN_ID}} --step-id STEP-01` 保存快照并向用户直白汇报「当前进度与门禁 / 这一步做了啥 / 系统观察摩擦 / 沙盘交付物逻辑路径」，提供 `A. 继续 / B. 记建议 / C. 回退重跑 / D. 结束拆除`。
2. **测试完成拆除环境**：实操测试结束后执行 `./gewu.command forge trial teardown --target {{DOMAIN_ID}}` 干净拆除工作区暴露的入口与技能链接，随后交由 `./gewu.command forge optimize --target {{DOMAIN_ID}}` 归因演进下一轮沙盘。

## 3. 常用命令

```sh
./gewu.command forge trial start --target {{DOMAIN_ID}}
./gewu.command {{CLI_ALIAS}} status
./gewu.command forge trial record --target {{DOMAIN_ID}} --note "补充必填字段与交付校验建议"
./gewu.command forge trial step-report --target {{DOMAIN_ID}} --step-id STEP-01
./gewu.command forge trial rollback --target {{DOMAIN_ID}} --to STEP-0 --note "调整方案重做"
./gewu.command forge trial teardown --target {{DOMAIN_ID}}
```
