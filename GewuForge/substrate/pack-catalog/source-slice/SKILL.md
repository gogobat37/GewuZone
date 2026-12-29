---
name: source-slice
description: 自适应 Markdown 语义切片并行构建（支持 --preserve-ids 保号，经 put --batch 入账）、课题全量切片锚点一键导出与影响锥预检技能包。
---
# 自适应语义切片、课题锚点总表与影响锥导航（`packs/source-slice`）

本技能包采用「工作台并行生成切片 → 微内核 `put --batch` 单次挂载 → `project-toc` 一键导出全课题合法切片锚点表 → 只读 `coverage` / `impact` 查漏与影响评估」的声明式闭环。

## 1. 标准调用流水线

1. **在工作台生成语义切片并挂载入账**（默认 `--min-chars 800 --target-chars 2000 --max-chars 4000` 贪婪合并；修订已切片来源传 `--preserve-ids` 保号）：
   - 单篇：`python3 packs/source-slice/scripts/slice_build.py build --domain-dir <Domain> --scope <Scope> --id <ID> --workbench <wb-id> [--render-md] [--preserve-ids]`；
   - 批量并行（待切 `> 2` 篇自动多线程并行，生成 `batch-slices-put.json` 供单次 `put --batch` 挂载）：
     `python3 packs/source-slice/scripts/slice_build.py build-batch --domain-dir <Domain> --scope <Scope> --workbench <wb-id> [--ids <ID1,ID2>] [--from-put-result <put.json|->] [--batch-manifest <batch-manifest.json>] [--render-md]`；
   - 执行 `./gewu.command <alias> put --scope <Scope> --batch S10-system/tmp/<wb-id>/batch-slices-put.json` 原子挂载。
2. **课题全量切片锚点一键速查、单篇精读与跨源检索**：
   - **一键导出全课题/全库切片锚点表**（省去逐个遍历 `21-slices` 目录；大课题推荐加 `--compact` 或 `--filter "<关键词>"` 抑制百 KB 全表回吐，传入 `--workbench <wb-id>` 时全表落工作台且标准输出自动精简）：
     `python3 packs/source-slice/scripts/slice_query.py project-toc --domain-dir <Domain> --scope <Scope> [--project <课题id>] [--compact] [--filter "<关键词>"] [--workbench <wb-id>]`；
   - 单篇目录与按片精读：`slice_query.py toc | read | segments | verify --domain-dir <Domain> --scope <Scope> --id <ID> [--slice S0001]`；
   - 跨源切片检索：`slice_query.py search --domain-dir <Domain> --scope <Scope> [--project <课题id>] --query "<关键词>"`。
3. **分批路线图、覆盖率软导航查漏与影响锥预检**：
   - `slice_query.py route-plan | coverage --domain-dir <Domain> --scope <Scope> [--project <课题id>]`（支持多课题隔离查漏）；`slice_query.py reassess | impact --domain-dir <Domain> --scope <Scope> ...`。
