---
name: eval-corpus
description: GewuEval 16 题高区分度语料夹具（FIX）、正交评分细则（RUB）与基准题库（CASE）校验、装载及无真值隔离投放技能（G01-G02）。
---
# 高区分度语料夹具与基准题库装载（G01–G02）

跨平台入口：macOS/Linux 用 `./gewu.command` + `python3`，Windows 用 `.\gewu.cmd` + `python`。

1. **标准任务立项与清单初始化（对齐 `GewuProduct`）**：新建评测批次统一执行 `./gewu.command eval tool eval_corpus init-task --title "<评测任务全名>" [--short-title "<短标题>"] [--summary "<摘要>"] [--tags "<标签>"]`，自动创建 `GewuEval-YYMM-8hex/` 并在根目录落盘 `MANIFEST-YYMM-8hex.md`（与 WebOS 及 `GewuProduct` 命名规则 100% 一致，禁止手造非标准目录名）。
2. **查看与校验 4 域 16 题套件**：执行 `./gewu.command eval tool eval_corpus list` 与 `eval_corpus verify` 校验全部夹具 SHA256 指纹。
3. **单 Scope 一键装载题库**：同一评测批次跨多模型共用单一评测 `<Scope>`，执行 `./gewu.command eval tool eval_corpus seed-suite --scope <Scope> --suite all`（或 `--fixtures FIX-PRD-04,...`）经微内核批量创建 `FIX`、`RUB`、`CASE`。
4. **无真值安全投放与 `G01` / `G02` 过门**：试跑前执行 `./gewu.command eval tool eval_corpus stage --scope <Scope> --fixture <FIX-ID> [--turn 1|2]`，仅将多文档 `dropzone/` 与去提示化 `task_prompt.md` 投放到 `S10-system/tmp/` 工作台，物理隔绝 `ground_truth`；过 `G01`/`G02` 独立盲审后执行 `space manifest-sync --sync-gates` 刷新清单门禁态。
