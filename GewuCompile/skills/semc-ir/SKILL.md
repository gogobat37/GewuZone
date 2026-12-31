---
name: semc-ir
description: GewuCompile 中端自由思考建图、Lite-SAP 防强转入库、CSP 根因回溯与分片探针锁骨架（G02-G03）技能。
---
# 中端推理建图、符号核验与分片探针锁定（G02–G03）

1. **自由推演与紧凑签名输出**：在 `S10-system/tmp/wb-*/raw-ir.txt` 先用 `<thinking>` 无约束推演论点依赖与反方失效边界，随后输出含 `job_id` 与 `claims[{id, kind, facet, assertion, upstream_ids, slice_ref, exact_quote}]` 的 JSON 对象（`FACT` 必填 `SRC-xxxx#Sxxxx` 与原文摘录，全图至少含 1 张 `COUNTER`）。
2. **Lite-SAP 转换与批量入账**：
   - 运行 `python3 GewuCompile/tools/ir_ingest.py ingest-ir --raw-file <wb>/raw-ir.txt --out-batch <wb>/claims-batch.json --job-id <JOB_ID> --evidence-mode <grounded|pure_gen>`；若触发 `Anti-Coercion` 缺参报错，修正草稿后重转。
   - 执行 `./gewu.command semc put --scope <Scope> --batch S10-system/tmp/<wb>/claims-batch.json` 一次性写入 `C03-claims/`。
3. **G02 符号硬门与 CSP 根因微创回溯**：执行 `./gewu.command semc gate --scope <Scope> --id G02 --mode check`；若 `dag_grounding_check.py` 返回 `blame_ids`（仅含最上游根因脏节点），仅针对根因卡局部修补，严禁整图推翻重写。
4. **G03 微批次异构探针与两轮熔断**（`O2` 必跑，`O1` 直接锁 `IR-*`）：
   - 导出分片审阅包：`./gewu.command semc gate --scope <Scope> --id G03 --mode review-pack --focused --shards 2`，并用 `python3 GewuCompile/tools/ir_ingest.py pack-probes` 生成物理剥离全局主旨的分片文件，并发派发 2 个只读 reviewer Subagent 按 `rubrics/g3-neural-probe.md` 核验后 `record-review --partial`。
   - 单卡第 2 轮仍未过审时立即熔断：将其 `epistemic_kind` 改为 `ASSUMPTION` 并在 `open_questions` 登记 `"[D->G04] 待拍板前提：...（A: 确认成立 / B: 收缩边界 / C: 剔除分支）"`，最后通过 `put --batch -` 汇总生成 `C04-ir/IR-*.md`（`status=locked`）。
