# G01–G03 门禁审阅标准单 · 文献入库、原件与配图归档及 G03-slices 完整语义切片

## 核查维度

1. **纯文本分区、原件与文档名附件完整**：来源文档落入 `G02-source/`，`G02-source`、`G04-atoms`、`G05-moc`、`G06-artifacts` 仅保存纯文本文件；提取的图片与附件通过 `assets_dir` 统一归档至 `S10-system/assets/{id}-{slug}/<附件图片文件>` 且正文采用 `![[S10-system/assets/{id}-{slug}/{file}]]` 双链或合法相对路径；原件经 `origin_file` 归档于 `S10-system/archives/` 并清空 `G01-dropzone/`。
2. **四态分流与默认免独立读图门**：目录导航页（`nav_index` / `index_candidate`）或不足 `300` 字的空壳页未混入正式文库；`G03` 自动核验含图来源已挂载 `assets_dir`，不设空转读图门。
3. **完整语义切片目录（`slices_dir`）**：入库文档已通过 `packs/source-slice/scripts/slice_build.py build --render-md` 构建并挂载 `slices_dir` 至 `G03-slices/{id}/`，包含 `index.json`、`<ID>-TOC.md`、`<ID>-S0001.md..Sxxxx.md` 与 `<ID>-evidence.json`，各切片 16 位指纹一致、零截断全行覆盖且零物理路径泄露。

## 判定底线

- 残留目录候选页、空壳页、坏本地图片路径、缺失 `assets_dir` 或 `slices_dir`、切片过期或检出宿主机物理路径任一项，判 `revise` 并指明 `SRC` 编号。
