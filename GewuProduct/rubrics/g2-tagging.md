# G03 门禁算子核验规范参考：自适应语义切片伴生挂载与结构完整性核验

> [!note] 执行机制：`G03` 门禁在 `schema/gates.yaml` 中已设为纯确定性算子门禁（由微内核 + `schema/rules.star` 的 `gate_g03` 自动核验，执行 `gate --id G03 --mode check` 即可过门，**无需派发 Subagent 盲审**）；本文档仅作算子规则的人类可读清单参考。

1. **G03-1 自适应语义切片生成、目录挂载与版本对齐**：每份活跃 `PRD` 与 `REF` 均已通过 `intake_dropzone.py ingest`（或 `packs/source-slice/scripts/slice_build.py build --render-md` + `put --id <ID> --attach slices_dir=...`）将 `index.json`、`<ID>-TOC.md` 与 `<ID>-S0001..SN.md` 原子挂载至 `G03-slices/<ID>/`，且 `source_id` 与卡号一致、`edition_sha16` 与当前 `body_sha256` 一致（正文修改后须重建切片）。
2. **G03-2 切片完整性与零截断校验**：`slices` 数组非空且长度等于 `slice_count`，`truncated` 为 `false`，`covered_lines == total_lines >= 1`，每条切片均具备非空 `id`、正字符数 `chars >= 1` 与合法 16 位十六进制 `sha16` 指纹。
3. **切片专读与疑点外置**：切片完成后下游仅通过 `G03-slices/`（`TOC` 与 `Sxxxx`）或 `slice_query.py toc/read` 及 `G04-figures/` 查阅来源，无明确指令禁止读取 `<ID>-<slug>.md` 完整全文；深读发现的信息缺口或口径冲突可记入卡片 `open_questions`（可标 `[D->G07]` 延期或同步开 `GewuTicket` `DEC`）。
