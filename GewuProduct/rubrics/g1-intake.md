# G01 门禁算子核验规范参考：来源文档、对话简报、原件归档与配图卫生（G01-1 / G01-2）

> [!note] 执行机制：`G01` / `G02` 门禁在 `schema/gates.yaml` 中已设为纯确定性算子门禁（由微内核 + `schema/rules.star` 的 `gate_g02` 自动核验，执行 `gate --id G01 --mode check` / `gate --id G02 --mode check` 即可过门，**无需派发 Subagent 盲审**）；本文档仅作算子规则的人类可读清单参考。

1. **G01-1 来源入账与原件原子归档**：文件类 `PRD` / 活跃 `REF` 经 `tools/intake_dropzone.py ingest`（或工作台 `packs/fmt-convert` + `put --attach origin_file=G01-dropzone/...`）入账后，原件已自动从 `G01-dropzone/` 移入 `G02-source/<ID>-<slug>/S10-system/archives/<ID>-original-<原文件名>`，且 `sidecar_shas` 中 `origin_file` 与 `source_sha256`、归档实测哈希三方一致（严禁依据卡片正文反向重建归档副本）；网页类须填 `source_url`；对话口述需求须按 `source_kind: interactive` 并附稳定 `request_key` 固化为 `PRD`。
2. **G01-2 配图资产收编、读图落盘与路径卫生**：来源卡片正文非空、零「待补充」占位符、零宿主机绝对物理路径；正文引用的全部本地配图均须经 `assets_dir`（`S10-system/assets/`，`0644` 媒体消毒）或 `put --asset`（`S10-system/assets/`）入库（禁止残留未入库的本地相对图片路径）；凡抽取了 `S10-system/assets/` 配图的来源卡，必须完成读图并经 `intake_dropzone.py figures` 挂载 `G04-figures/`（含 `index.json` 与 `FIG-*.md`）。
3. **旧版派生与下线留痕**：来源实质修订通过新建派生卡（`derived_from`）并将旧版下线留痕。
