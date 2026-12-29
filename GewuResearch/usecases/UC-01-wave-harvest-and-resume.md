---
doc_type: "usecase"
uc_id: "UC-01-wave-harvest-and-resume"
title: "冷启动课题拆解、波次采集与四态分流伴生入账闭环"
status: "verified"
bound_firmware_sha16: "cb339501b40dec2e"
bound_substrate_version: "3.0.0"
last_verified_at: "2026-12-26"
scenarios: "在 90-system/tmp/wb-* 中拆解课题与波次检索，通过 packs/fmt-convert 与 packs/url-harvest 四态分流转译并本地化图片与文档附件，经 research put 入账并挂载 assets_dir 与 slices_dir"
tags: ["冷启动", "课题调研", "波次采集", "断点接班", "url-harvest", "文档入库"]
updated: "2026-12-15"
updated_by: "Agent"
---
# UC-01 · 冷启动课题拆解、波次采集与四态分流伴生入账闭环

## 1. 适用场景

适用于在统一知识库下针对无课题归属文件（默认归入 `0000-default`）或指定命名课题（`YYMM-<课题>`）开展多格式文献入库、波次网页断点续采，或仅执行单步文档入库短任务（`1` 道门禁且预计改动 `<= 30` 个文件）。

## 2. 标准作业步骤

1. **核验身份、现场与临时工作台开启**：
   ```bash
   ./gewu.command whoami
   ./gewu.command research status --scope default
   ./gewu.command research tool workbench open --scope default --title "2612-分布式共识综述"
   ```
   仅做少量文档入库属短任务，免开 `PROC` 工单；若跨越 `>= 3` 道门禁或预计改动 `> 30` 个文件，先在 `GewuTicket` 开立 `PROC` 工单并执行 `./gewu.command research tool volume_git commit` 固化起始快照。
2. **波次检索或四态分流抓取网页**（`packs/url-harvest`）：
   ```bash
   python3 packs/url-harvest/scripts/web_harvest.py harvest --domain-dir GewuResearch --scope default --workbench <wb-id> --query "分布式共识拜占庭容错" --top-k 8
   python3 packs/url-harvest/scripts/web_harvest.py fetch --domain-dir GewuResearch --scope default --workbench <wb-id> --urls "<精选URL>"
   ```
   算子自动拦截目录导航页（`nav_index`）与 `< 300` 字含链页（`thin_with_links`）交 Agent 决策是否下钻，直接舍弃 `< 300` 字无链页（`discarded_invalid`）。
3. **转译 `00-dropzone` 原件、正式入账并挂载 `assets_dir` 与 `slices_dir`**（`G1`）：
   ```bash
   python3 packs/fmt-convert/scripts/fmt_convert.py convert <00-dropzone原件> --domain-dir GewuResearch --scope default --workbench <wb-id>
   ./gewu.command research put --scope default --type source --set "title=<标题>" --set "project_id=2612-分布式共识综述" --set source_kind=file --set "source_name=<原文件名>" [--set asset_count=<N>] --body-file 90-system/tmp/<wb-id>/extracted.md --attach "origin_file=00-dropzone/<原件相对路径>" [--attach "assets_dir=90-system/tmp/<wb-id>/assets"]
   python3 packs/source-slice/scripts/slice_build.py build --domain-dir GewuResearch --scope default --id <SRC-ID> --workbench <wb-id> --render-md
   ./gewu.command research put --scope default --id <SRC-ID> --set ingested=true --set slice_count=<M> --attach slices_dir=90-system/tmp/<wb-id>/<SRC-ID>-slices
   ./gewu.command research tool workbench close --scope default --id <wb-id>
   ```
