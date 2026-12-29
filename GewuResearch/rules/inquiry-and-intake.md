# 课题路由、网页四态分流与工作台收编规范

## 1. 默认扁平区与课题同构空间路由

1. **无课题默认路由**：投入 `00-dropzone/` 根目录且不传 `project_id` 的文档，经 `packs/fmt-convert` 保真净化后由 `research put --scope default --type source --attach origin_file=... [--attach assets_dir=...]` 落盘顶层 `20-library/SRC-*.md`，切片经 `packs/source-slice`（`--render-md`）挂载至 `40-memory/21-slices/<SRC-ID>/`。
2. **课题同构路由**（`50-projects/<课题id>/`）：创建 `PRJ` 清单卡后微内核自动初始化同构纯文本子目录（含课题专属投递通道 `00-dropzone/`）；投入 `50-projects/<课题id>/00-dropzone/` 或 `00-dropzone/<课题id>/`（或显式传 `--set project_id=<课题id>`）的卡片与 `slices_dir` 自动归入该课题对应分区，所有图片与二进制附件统一经 `assets_dir` 归入顶层 `90-system/assets/{id}-{slug}/<附件图片文件>`（保持 `20-library`、`30-artifacts`、`40-memory` 零二进制文件）。批量入库统一调用 `fmt_convert.py convert-batch` 与 `slice_build.py build-batch`。

## 2. 网页抓取四态分流与附件归档契约

通过 `packs/url-harvest/scripts/web_harvest.py fetch|resume` 抓取网页时按固定顺序分流：

1. **目录导航页**（`status = "nav_index"`）：有效链接 `>= 4` 且满足高链接密度时暂不入库，返回 `extracted_links` 交 Agent 决定是否下钻（深度上限 `3` 层）。
2. **`300` 字净正文阈值**：`< 300` 字且含有效链接返回 `thin_with_links` 交 Agent 决策；`< 300` 字且无链接判 `discarded_invalid` 舍弃；`>= 300` 字返回 `ok`，自动下载图片与文档附件至工作台 `assets/` 并重写指向 `90-system/assets/{{id}}-{slug}/<文件>`，供主 Agent 入账并挂载 `slices_dir`。

## 3. `60-workbench` 草稿收编、默认不读图与工单纪律

1. **草稿豁免与一键收编**：顶层 `60-workbench/`、`10-journal/` 及课题内 `50-projects/<课题id>/60-workbench/` 免死链与 YAML 校验；收编时剥离无效双链，执行 `./gewu.command research put --scope default --type artifact [--set project_id=<课题id>] --set report_framework=adopted_note --ingest-from <草稿路径>`（保留原稿加 `--keep-draft`）。
2. **默认不读图与附件统一外置**：入库默认仅将插图随 `assets_dir` 归档至 `90-system/assets/{id}-{slug}/`（`FIG` 与 `SLP` 附件同理），仅在用户显式指令读图时实读并建 `24-figures/` 纯文本图解卡。
3. **长任务 `PROC` 工单纪律**：涉及 `>= 3` 个门禁或预计改动 `> 30` 个文件时在 `GewuTicket` 开立 `PROC` 工单，认领后与结单前各执行一次 `./gewu.command research tool volume_git commit`。
