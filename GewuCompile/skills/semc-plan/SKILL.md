---
name: semc-plan
description: GewuCompile 前端立项建契约（JOB）、实例化文风目标包（PRF）与原料转译切片（G01）技能。
---
# 前端立项、文风绑定与证据语料切片（G01）

1. **查态与开工作台**：执行 `./gewu.command semc status [--scope <Scope>]` 确认作用域与 `C00-dropzone/` 待处理文件，调用 `./gewu.command semc tool workbench open --scope <Scope> --title "g01-intake"` 获取 `S10-system/tmp/wb-*` 临时目录。
2. **原料转译与语义切片**（`grounded` 有源模式）：
   - 若 `C00-dropzone/evidence/` 有 PDF/DOCX/笔记原件，先经共享 `fmt-convert`（或 `./gewu.command semc tool doc2md`）转译为净室 Markdown，再用 `put --batch -` 配合 `--attach origin_file=...` 入账至 `C02-evidence/SRC-*.md`；若复用上游深研成果，调用 `python3 GewuCompile/tools/ir_ingest.py import-research --research-scope-root <ResearchScopeDir> --out-batch <wb>/res-src.json` 生成 `upstream_research` 批次单并 `put --batch` 入库。
   - 调用共享 `source-slice` 为每张活跃 `SRC-*` 生成切片与 `index.json`，并经 `put --id <SRC_ID> --attach slices_dir=...` 挂载至 `S10-system/slices/{id}/`（锁死 `edition_sha16 == body_sha256`）。
3. **原子创建 `JOB` 与 `PRF`**：参照本目录 `profiles/` 下的标准文风母本，将编译作业单 `JOB-*`（明确 `compile_tier: O0|O1|O2`、`evidence_mode: grounded|pure_gen`、8 至 160 字 `domain_axiom_header` 与 `required_facets`）及 1 至多个目标文风包 `PRF-*` 组装为 JSON 数组，通过单次 `./gewu.command semc put --scope <Scope> --batch -` 原子落盘至 `C01-specs/`。
4. **G01 过门**：执行 `./gewu.command semc gate --scope <Scope> --id G01 --mode check` 核验契约与切片完整性；若 `compile_tier == "O0"` 直接跳转 `semc-emit`，否则进入 `semc-ir`。
