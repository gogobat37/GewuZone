---
name: product-intake
description: Stage 1-2 文档与对话统一来源入库与读图编排：投递区文件经 intake_dropzone.py ingest/figures 一键归档转译切片，对话原始需求经 put --type prd(source_kind=interactive) 入账切片，后续补料原位更新加 --preserve-ids 保号重切（出口门禁 G01–G04）。
---
# Stage 1 · 文档与对话统一来源入账、配图读图与保号增补（G01–G04）

1. **通过微内核盘点投递区与原始输入形态**（先调 `./gewu.command product status --scope "<产品名>"` 读取 `data.staging_zones`、`data.staging_files_count` 与 `data.awaiting_staging_input`，或调 `intake_dropzone.py list`，**严禁用 `Glob`、`ls` 或 `find` 猜物理路径**；若 `awaiting_staging_input: true` 且用户未口述需求，须停手告知投递路径并询问放入原件还是直接在对话提供需求）：
   ```sh
   python3 GewuProduct/tools/intake_dropzone.py list --scope "<产品名>"
   ```
2. **投递文件一键四步流水线入库与原位更新**（`doc-prd/` 自动入 `prd`［哪怕仅数行极简诉求］，`doc-ref/` 自动入 `ref`［如过往产品设计与规范文档］；自动按同类型递增为 `title` 补齐 `01-`、`02-` 序号前缀，落位 `G02-source/`；**入库成功后原件自动从 `G01-dropzone/` 移入 `S10-system/archives/`，失败回滚不删原件**；若是已有文件卡的修订新版，可传 `--file <相对路径> --update-id <PRD/REF-ID>` 原位更新并自动启用 `--preserve-ids` 保号重切）：
   ```sh
   python3 GewuProduct/tools/intake_dropzone.py ingest --scope "<产品名>" [--file G01-dropzone/doc-prd/<新版.md> --update-id <PRD/REF-ID>] --actor <Agent>
   ```
   - 若返回 `pending_figures` 非空，多模态 Agent 逐图阅读 `S10-system/assets/` 图片后执行 `figures` 落盘至 `G04-figures/`（图文矛盾同步挂入 `open_questions`）：
   ```sh
   python3 GewuProduct/tools/intake_dropzone.py figures --scope "<产品名>" --id <PRD/REF> --payload - --actor <Agent> <<'EOF'
   [{"asset": "<文件名.png>", "title": "<图题>", "summary": "<核心业务结论>", "details": "<角色、分支与异常细节>"}]
   EOF
   ```
3. **对话需求输入直接入账与保号增量演进**（与文档入口统一汇入 `G03 -> G07` 主干）：
   - 用户通过对话提供原始需求（无论是一句话目标配大量 `doc-ref/` 文档，还是对话直接给出完整需求与产品逻辑），忠实整理用户原意（零脑补）写入 `PRD(source_kind=interactive)` 并挂载 `G03-slices/`：
   ```sh
   ./gewu.command product put --scope "<产品名>" --type prd --set title="01-<主题需求记录>" --set source_kind=interactive --set request_key="intake-<主题>" --body-file -
   ./gewu.command product tool workbench open --scope "<产品名>" --title "slice-prd" --actor <Agent>
   python3 packs/source-slice/scripts/slice_build.py build --domain-dir GewuProduct --scope "<产品名>" --id <PRD-ID> --workbench <wb-id> --render-md
   ./gewu.command product put --scope "<产品名>" --id <PRD-ID> --set slice_count=<N> --attach slices_dir=S10-system/tmp/<wb-id>/<PRD-ID>-slices
   ./gewu.command product tool workbench close --scope "<产品名>" --id <wb-id>
   ```
   - **新增伴生卡优先防边界雪崩 vs 局部保号修订**：新增需求或对无标题/合并长文做大改时，**优先新建伴生 `PRD`/`REF` 来源卡**（0% 切片边界偏移）；已有 `interactive` `PRD` 优先尾部追加并加 `slice_build.py build --render-md --preserve-ids`（若中部大改引发切片边界连锁漂移，将自动以 `E_SLICE_BOUNDARY_SHIFT` 熔断拦回，改建伴生卡即可）；既有 `PRD` 为文件原件（`source_kind=file`）时严禁覆盖其正文，应新建伴生对话卡（`source_kind=interactive`，如 `02-对话补充与变更记录`）并切片；仅旧文档整体作废时才新建 `--set derived_from="<旧ID>"` 并在自底向上解绑下游后将旧卡 `trash --mode offline`。
4. **G01–G04 算子检验过门及变更重估**（无需 Subagent 盲审）：执行 `./gewu.command product gate --scope "<产品名>" --id G01 --mode check`、`--id G02 --mode check` 与 `--id G03 --mode check` 直接过门（`G03` 不受下游过期态阻塞）；若是中途新增文档或补充新信息，随即运行 `python3 packs/source-slice/scripts/slice_query.py reassess --domain-dir GewuProduct --scope "<产品名>" --sources <变更卡或切片>` 评估需增/删/改的 `STG`/`SCN`/`REQ` 及下游影响（**切片完成后，后续 `G05`–`G13` 一律只读 `G03-slices/` 与 `G04-figures/`，无明确指令严禁读 `<ID>-<slug>.md` 全文**）。
