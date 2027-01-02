---
name: eval-corpus
description: GewuEval 16 题高区分度语料夹具（FIX）、正交评分细则（RUB）与基准题库（CASE）校验、装载及无真值隔离投放技能（G01-G02）。
---
# 高区分度语料夹具与基准题库装载（G01–G02）

跨平台入口：macOS/Linux 用 `./gewu.command` + `python3`，Windows 用 `.\gewu.cmd` + `python`。

1. **查看与校验 4 域 16 题套件**：执行 `./gewu.command eval tool eval_corpus list` 查看 `product`（6 题，含跨文档指代、三跳逻辑死锁与多轮信念修正）、`research`（4 题，含辛普森悖论）、`compile`（3 题，含 4500 字高噪长文）与 `audit-ticket`（3 题）；执行 `eval_corpus verify` 校验全部夹具 SHA256 指纹。
2. **单 Scope 一键装载题库**：同一评测批次跨多模型共用单一评测 `<Scope>`，执行 `./gewu.command eval tool eval_corpus seed-suite --scope <Scope> --suite all`（或指定子套件）经微内核批量创建 `FIX`、`RUB`、`CASE`。
3. **无真值安全投放**：试跑前执行 `./gewu.command eval tool eval_corpus stage --scope <Scope> --fixture <FIX-ID> [--turn 1|2]`，仅将多文档 `dropzone/` 与去提示化 `task_prompt.md` 投放到 `S10-system/tmp/` 工作台，物理隔绝 `ground_truth` 防偷看。
4. **G01 / G02 独立盲审过门**：核验 `gate --scope <Scope> --id G01 --mode check` 与 `G02`，交独立 `reviewer` 子代理完成审阅定案。
