---
name: fmt-convert
description: 多格式文档无状态转译（DOCX/PPTX/XLSX/CSV/HTML/RTF/PDF/工程图）、Markdown 归一化、长文防拦截分段落稿与入库前预检打包及分层 SVG 校验技能包。
---
# 多格式无状态转译、长文预检打包与配图核验（`packs/fmt-convert`）

本技能包遵循无状态沙箱铁律：只读读取 `00-dropzone/` 或外部输入，一切提取稿（`extracted.md`）、长文草稿、媒体资产与批量入库单**仅写入 `90-system/tmp/wb-*` 临时工作台**，正式入账一律经 `./gewu.command <alias> put` 完成（隔离 `venv` 默认内置 `PyMuPDF`）。

## 1. 标准原件转译流水线

1. **开启工作台并转译原件**（支持单篇 `convert` 与并行批量 `convert-batch`）：
   - 先用 `./gewu.command <alias> tool workbench open --scope <Scope> --title "intake"` 获取 `<wb-id>`；
   - 单篇：`python3 packs/fmt-convert/scripts/fmt_convert.py convert <原件路径> --domain-dir <Domain> --scope <Scope> --workbench <wb-id>`；
   - 批量：`python3 packs/fmt-convert/scripts/fmt_convert.py convert-batch --domain-dir <Domain> --scope <Scope> --workbench <wb-id> [--project-id <课题id>] [--parallel-threshold 2]`，超 2 篇自动启用多核并行（PDF 独立进程复用隔离 `venv`），直出 `batch-put-*.json` 供 `put --batch` 单次入账。
2. **长文防拦截落稿、入库前排版/切片引文预检与批量打包**（`draft_pack.py`）：
   - 防客户端参数 URL 误拦截分段/Base64 落稿（支持写 `90-system/tmp/<wb-id>` 或 `--to-project-workbench <课题id|default>` 直写免检 `60-workbench/`，加 `--fix` 同步外置加粗全角标点）：`draft_pack.py write --domain-dir <Domain> --scope <Scope> (--workbench <wb-id> | --to-project-workbench <课题id|default>) --name art1.md [--b64 <str> | --b64-stdin] [--append] [--fix]`；
   - 毫秒级预检、切片锚点核验与加粗贴边全角标点自动外置（`--mode workbench --fix` 原位落盘免检区草稿）：`draft_pack.py lint --domain-dir <Domain> --scope <Scope> --file <90-system/tmp/<wb-id>/art1.md|50-projects/<课题>/60-workbench/draft.md> [--mode card|workbench] --object-type artifact --report-framework <fw> [--fix]`；
   - 免越界组装批量入库单：`draft_pack.py pack-batch --domain-dir <Domain> --scope <Scope> --workbench <wb-id> --spec <spec.json|->`，生成 `90-system/tmp/<wb-id>/batch-drafts-put.json` 供 `put --batch` 一次落盘。
3. **分层可编辑 SVG 校验与入账**：
   - 用 `fmt_convert.py validate-svg <svg文件> [--width 1440 --height 810]` 校验纯色分层 `<g id="...">` 与 `<text>` 节点后经 `put --attach assets_dir=<90-system/tmp/<wb-id>/assets>`（归入 `90-system/assets/{id}-{slug}/`）或 `put --asset` 收编。
