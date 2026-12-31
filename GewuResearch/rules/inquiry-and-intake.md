# 课题路由、网页四态分流与工作台收编规范

## 1. 一任务一目录与 6 阶固定分区路由

1. **投递入账路由**（`G01` -> `G03`）：投入当前任务 `G01-dropzone/` 的文档，经 `packs/fmt-convert` 保真净化后由 `research put --scope <任务目录> --type source --attach origin_file=... [--attach assets_dir=...]` 落盘 `G02-source/SRC-*.md`（自动清空 `G01-dropzone/`），切片经 `packs/source-slice`（`--render-md`）挂载至 `G03-slices/<SRC-ID>/`。
2. **纯文本分区与附件外置**：创建 `PRJ` 清单卡或初始化作用域后，微内核自动初始化 `G01-dropzone` 至 `G06-artifacts`、`M01-decision`、`M02-workbench` 与 `S10-system`；所有图片与二进制附件统一经 `assets_dir` 归入 `S10-system/assets/{id}-{slug}/<附件图片文件>`（由 `G03` 确定性核验，保持 `G02`–`G06` 零二进制文件）。批量入库统一调用 `fmt_convert.py convert-batch` 与 `slice_build.py build-batch`。

## 2. 网页抓取四态分流与附件归档契约

通过 `packs/url-harvest/scripts/web_harvest.py fetch|resume` 抓取网页时按固定顺序分流：

1. **目录导航页**（`status = "nav_index"`）：有效链接 `>= 4` 且满足高链接密度时暂不入库，返回 `extracted_links` 交 Agent 决定是否下钻（深度上限 `3` 层）。
2. **`300` 字净正文阈值**：`< 300` 字且含有效链接返回 `thin_with_links` 交 Agent 决策；`< 300` 字且无链接判 `discarded_invalid` 舍弃；`>= 300` 字返回 `ok`，自动下载图片与文档附件至工作台 `assets/` 并重写指向 `S10-system/assets/{{id}}-{slug}/<文件>`，供主 Agent 入账并挂载 `slices_dir`。

## 3. `M02-workbench` 草稿收编、默认不读图与工单纪律

1. **草稿豁免与一键收编**：任务内 `M02-workbench/` 与 `M01-decision/` 免死链与 YAML 校验；收编时剥离无效双链，执行 `./gewu.command research put --scope <任务目录> --type artifact --set report_framework=adopted_note --ingest-from <草稿路径>` 原子迁入 `G06-artifacts/`（保留原稿加 `--keep-draft`）。
2. **默认不设独立读图门**：入库默认仅将插图随 `assets_dir` 归档至 `S10-system/assets/{id}-{slug}/` 并在 `G03` 核验挂载指纹；仅在用户显式指令读图或沉淀复用配图说明时实读并在 `G06-artifacts/` 登记 `FIG-*` 纯文本图解卡。
3. **长任务 `PROC` 工单纪律**：涉及 `>= 3` 个门禁或预计改动 `> 30` 个文件时在 `GewuTicket` 开立 `PROC` 工单，认领后与结单前各执行一次 `./gewu.command research tool volume_git commit`。
