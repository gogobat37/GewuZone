# G1 门禁审阅标准单 · 文献入库、原件与附件归档及 21-slices 完整语义切片

## 核查维度

1. **纯文本分区、原件与文档名附件完整**：无课题文档直落 `20-library/`，课题文档落入 `50-projects/<课题id>/20-library/`，`20-library`、`30-artifacts`、`40-memory`（含 `24-figures`、`25-slips`）仅保存纯文本文件；提取的图片与附件通过 `assets_dir` 统一归档至 `90-system/assets/{id}-{slug}/<附件图片文件>` 且正文采用指向 `90-system/assets/{id}-{slug}/` 的合法相对路径；原件经 `origin_file` 归档于 `90-system/archives/`。
2. **四态分流与默认不读图**：目录导航页（`nav_index` / `index_candidate`）或不足 `300` 字的空壳页未混入正式文库；入库阶段默认不强做视觉读图。
3. **完整语义切片目录（`slices_dir`）**：入库文档已通过 `packs/source-slice/scripts/slice_build.py build --render-md` 构建并挂载 `slices_dir` 至 `40-memory/21-slices/{id}/`（课题内位于 `50-projects/<课题id>/40-memory/21-slices/{id}/`），包含 `index.json`、`<ID>-TOC.md`、`<ID>-S0001.md..Sxxxx.md` 与 `<ID>-evidence.json`，各切片 16 位指纹一致、零截断全行覆盖且零物理路径泄露。

## 判定底线

- 残留目录候选页、空壳页、坏本地图片路径、缺失 `assets_dir` 或 `slices_dir`、切片过期或检出宿主机物理路径任一项，判 `revise` 并指明 `SRC` 编号。
