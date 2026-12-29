---
name: research-slice
description: GewuResearch 自适应语义切片并行构建挂载（G03-slices/<SRC-ID>/）、任务全量切片锚点一键导出与影响锥重估技能。
---
# 自适应语义切片批量挂载、任务锚点总表与精准检索（`research-slice`）

## 1. 构建完整语义切片目录并批量挂载（`slices_dir`）

每篇入库来源卡（`G02-source/SRC-*.md`）在工作台通过 `packs/source-slice --render-md` 构建切片目录并挂载至 `G03-slices/<SRC-ID>/`（修订已切片 `SRC` 必须加 `--preserve-ids` 保号）：

```bash
./gewu.command research tool workbench open --scope <任务目录> --title "slice-batch"
# 多篇批量并行切片（待切 > 2 篇自动多线程并行，生成 batch-slices-put.json 单事务挂载）
python3 packs/source-slice/scripts/slice_build.py build-batch --domain-dir GewuResearch --scope <任务目录> --workbench <wb-id> --ids <SRC-1,SRC-2,...> --render-md
./gewu.command research put --scope <任务目录> --batch S10-system/tmp/<wb-id>/batch-slices-put.json
# 单篇构建或保号重切
python3 packs/source-slice/scripts/slice_build.py build --domain-dir GewuResearch --scope <任务目录> --id <SRC-ID> --workbench <wb-id> --render-md [--preserve-ids]
./gewu.command research put --scope <任务目录> --id <SRC-ID> --set ingested=true --set slice_count=<N> --attach slices_dir=S10-system/tmp/<wb-id>/<SRC-ID>-slices
```

## 2. 全量切片锚点一键速查、按片精读与影响锥重估

写作前用 `project-toc` **一次导出本任务全部合法 `SRC-xxxx#Sxxxx` 切片锚点与摘要**，无需逐个遍历 `G03-slices/` 子目录：

```bash
python3 packs/source-slice/scripts/slice_query.py project-toc --domain-dir GewuResearch --scope <任务目录> [--workbench <wb-id>]
python3 packs/source-slice/scripts/slice_query.py toc | read | segments | verify --domain-dir GewuResearch --scope <任务目录> --id <SRC-ID> [--slice S0001]
python3 packs/source-slice/scripts/slice_query.py search | route-plan | coverage --domain-dir GewuResearch --scope <任务目录> ...
python3 packs/source-slice/scripts/slice_query.py reassess | impact --domain-dir GewuResearch --scope <任务目录> ...
```

## 3. 切片专读与 `G03` 算子核验红线

- **严禁回读或双链 `G02-source/` 原文 `SRC-` 卡**：`source_citations` 精确指向 `SRC-xxxx#S0001`，正文双链带自然语义别名 `[[SRC-xxxx-S0001|自然短语]]`。
- **`G02` / `G03` 确定性核验**：运行 `./gewu.command research gate --scope <任务目录> --id G02 --mode check` 与 `--id G03 --mode check` 一步校验来源入库、切片完整性、指纹锁及图片 `![[S10-system/assets/{id}-{slug}/{file}]]` 双链规范。
