---
name: semc-ir
description: GewuCompile 中端大语料防稀释采矿、自由思考建图、Lite-SAP 防强转入库、CSP 根因回溯与 3 行微探针锁骨架（G02-G03）技能。
---
# 中端防稀释采矿、推理建图与 3 行微探针锁定（G02–G03）

1. **大语料防注意力稀释分级读取**（建图前必查）：
   - 调用共享 `python3 packs/semantic-probe/scripts/semantic_probe.py mine-plan --domain-dir GewuCompile --scope <Scope>` 评估活跃切片规模；
   - `<= 30` 片可按维度直接点读；`31..150` 片严禁全量顺读，须先调 `packs/source-slice/scripts/slice_query.py project-toc --compact` 按 `required_facets` 靶向抽读；`150+` 片按微批次派只读采矿子智能体并发提取带 `SRC-xxxx#Sxxxx` 与 `exact_quote` 的候选事实，主智能体零原文接触合拢 `IR`（单张 `IR` 控制在 `15` 张 `CLM` 内，超长白皮书按章拆分子 `IR`）。
2. **自由推演与 Lite-SAP 防强转入账**：
   - 在 `S10-system/tmp/wb-*/raw-ir.txt` 先以 `<thinking>` 推演论点依赖与反方失效边界，再输出含 `job_id` 与 `claims[{id, kind, facet, assertion, upstream_ids, slice_ref, exact_quote}]` 的 JSON（有源 `FACT` 必填切片锚点与摘录，无源 `pure_gen` 禁用 `FACT` 且精确百分比必填 `ASSUMPTION`）。
   - 执行 `python3 GewuCompile/tools/ir_ingest.py ingest-ir --raw-file <wb>/raw-ir.txt --out-batch <wb>/claims-batch.json --job-id <JOB_ID> --evidence-mode <grounded|pure_gen>`，再经 `./gewu.command semc put --scope <Scope> --batch S10-system/tmp/<wb>/claims-batch.json` 原子写入 `C03-claims/`。
3. **G02 符号硬门与 CSP 根因微创回溯**：执行 `./gewu.command semc gate --scope <Scope> --id G02 --mode check`；若返回最上游根因 `blame_ids`，仅局部修补根因卡，严禁整图重写。
4. **G03 骨架落盘与物理剥离 3 行微探针**（`O2` 必跑盲审，`O1` 锁 `IR-*` 后直接过门）：
   - 先汇总所有活跃 `CLM-*` 创建并锁定 `C04-ir/IR-*.md`（`status=locked`）；`O1` 档直接执行 `./gewu.command semc gate --scope <Scope> --id G03 --mode check` 过门。
   - `O2` 档在锁定 `IR-*` 后导出分片包 `./gewu.command semc gate --scope <Scope> --id G03 --mode review-pack --focused --shards 2`，调用 `ir_ingest.py pack-probes`（或 `packs/semantic-probe`）生成仅含相邻 `3` 行原文窗口、直接父卡与 `IR` 骨架的脱敏分片，派独立签到只读 `reviewer` 核验后 `record-review --partial`。
   - 单卡连续 `2` 轮未决立即熔断转 `ASSUMPTION`（修订后对 `IR-*` 执行 `put --touch-fresh` 刷新快照），在 `open_questions` 写入 `"[D->G04] 待拍板前提：...（A: 推荐方案 / B: 收缩边界 / C: 停机补料）"`。
