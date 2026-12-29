---
name: product-slice
description: Stage 2 自适应语义切片构建与伴生目录挂载（packs/source-slice --render-md -> put --attach slices_dir 至 G03-slices/）、目录精读与声明式切片引文（source_citations）覆盖率软导航技能（出口门禁 G03）。
---
# Stage 2 · 自适应语义切片挂载与声明式引文准备（G03）

1. **在工作台构建自适应语义切片目录并挂载入账**（文件原件经 `intake_dropzone.py ingest` 已自动完成切片；对话简报首次入账或原位修订已入账 `PRD/REF` 正文后用 `packs/source-slice --render-md` + `put --attach slices_dir` 挂载至 `G03-slices/<ID>/`；**凡原位修订已有切片的 `PRD/REF`，必须附加 `--preserve-ids` 锁定未变章节 `Sxxxx` 编号**，防止插删章节导致后续切片编号顺延雪崩）：
   ```sh
   ./gewu.command product tool workbench open --scope "<产品名>" --title "slice-<ID>" --actor <Agent>
   python3 packs/source-slice/scripts/slice_build.py build --domain-dir GewuProduct --scope "<产品名>" --id <PRD/REF> --workbench <wb-id> --render-md [--preserve-ids]
   ./gewu.command product put --scope "<产品名>" --id <PRD/REF> --attach slices_dir=S10-system/tmp/<wb-id>/<PRD/REF>-slices
   ./gewu.command product tool workbench close --scope "<产品名>" --id <wb-id>
   ```
   - 挂载后 `G03-slices/` 下包含 `index.json`（含 `total_clauses` 与 `figure_links`）、层级+总表 `<ID>-TOC.md`、带完整元数据与路径重写（`../../S10-system/assets/<ID>/`、`../G04-figures/`）的 `<ID>-S0001.md`..`<ID>-Sxxxx.md` 以及 `<ID>-evidence.json` 16 位指纹锁（默认贪婪合并 `--min-chars 800 --target-chars 2000 --max-chars 4000`，确保非短文每片严格超过 800 字避免切碎；重复挂载时微内核自动清理过期残余切片文件；`--preserve-ids` 仅使真实变更切片的 `sha16` 变化，未变切片保持原 `Sxxxx` 与 `sha16`，下游零误伤）。
2. **只读目录浏览、按片精读、条款切分、指纹验真、重估影响锥与切片专读铁律**（兼容 `--mount-mode ro`）：
   ```sh
   python3 packs/source-slice/scripts/slice_query.py toc --domain-dir GewuProduct --scope "<产品名>" --id <PRD/REF> --offset 0 --top-k 20
   python3 packs/source-slice/scripts/slice_query.py read --domain-dir GewuProduct --scope "<产品名>" --id <PRD/REF> --slice S0001 [--skim | --end-slice S0003]
   python3 packs/source-slice/scripts/slice_query.py segments --domain-dir GewuProduct --scope "<产品名>" --id <PRD/REF> [--slice S0001]
   python3 packs/source-slice/scripts/slice_query.py verify --domain-dir GewuProduct --scope "<产品名>" --id <PRD/REF>
   python3 packs/source-slice/scripts/slice_query.py reassess --domain-dir GewuProduct --scope "<产品名>" [--sources <PRD/REF或切片>] [--query "<新信息关键词>"]
   python3 packs/source-slice/scripts/slice_query.py impact --domain-dir GewuProduct --scope "<产品名>" --ids <PRD-xxxx#S0002|STG/SCN/REQ-xxxx> [--action modify|delete]
   ```
   - **切片专读与 `search` 检索硬红线**：文档完成切片后，后续全部流程统一调用 `./gewu.command product search --scope "<产品名>" --q "..."`（或 `--mode get --id <ID>#Sxxxx` / `slice_query.py`）检索切片、图解与已定案卡片；微内核自动屏蔽已切片原文档，**严禁再读取 `<ID>-<slug>.md` 完整全文**。
3. **声明式切片引文与全切片双链**：
   - 新项目不再维护 `35-slice-tags/`、`45-figure-tags/`、`tags-state.json` 或 `EVD-*.md`；后续 `STG`、`SCN`、`REQ` 的 `upstream_ids`、`constraint_ids`、`source_citations` 一律精确指向切片或行区间（如 `PRD-xxxx#S0001:L10-L24`），`wb` 草稿与正式卡片正文统一使用裸切片双链 `[[PRD-xxxx-S0001]]` 或双链行定位 `[[PRD-xxxx-S0001#L10-L24]]` 并**置于每个自然段末尾**（微内核自动脚注亦优先渲染切片双链，禁止回链完整来源原件）；
   - 随时运行 `slice_query.py coverage --domain-dir GewuProduct --scope "<产品名>"` 软导航查看尚未被下游引用的切片段落。
4. **G03 算子检验过门**（无需 Subagent 盲审）：确认所有活跃 `PRD`/`REF` 已挂载最新 `slices_dir` 后，直接执行 `./gewu.command product gate --scope "<产品名>" --id G03 --mode check`，由微内核与 `rules.star` 确定性算子核验 `source_id`、`edition_sha16 == body_sha256`、零截断全行覆盖与每片 16 位 `sha16` 指纹即可过门（无需导出 `review-pack` 或派发 Subagent；`G05`–`G13` 仍须独立只读 Subagent 盲审）。
