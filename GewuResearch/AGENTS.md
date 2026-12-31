# GewuResearch（知识工程与自治深研工作舱）（格物深研知识工程与自治深研域）

基于单层封存 `GewuKernel` 与 `blueprint.yaml` 单源契约构建的声明式知识工程域（`domain_tier: declarative`，`scope_mode: scoped_instance`）。每个任务在 `GewuResearch-data/GewuResearch-YYMM-8hex/` 下独立运行，清单固定为 `MANIFEST-YYMM-8hex.md`（不改目录名与清单文件名；Agent 根据用户交互与文档内容更新 `MANIFEST-YYMM-8hex.md` YAML 与正文中的 `title`、`short_title`、`summary`、`tags`）。

## 1. 目录结构与不移动原则

- `G01-dropzone/`：放入源文档，入库后清空
- `G02-source/`：源文档转义 md（`SRC-*.md`）与研究问询（`INQ-*.md`）
- `G03-slices/`：md 切片（`<SRC-ID>/index.json` + 切片 `.md`）
- `G04-figures/`：读图与图解卡（`FIG-*.md`）
- `G05-atoms/`：原子卡（`ATM-*.md`）与书签卡（`SLP-*.md`）
- `G06-moc/`：概念地图（`MOC-*.md`）
- `G07-artifacts/`：成果物（`ART-*.md`，`role: package`）
- `M01-decision/`：冲突裁决归档
- `M02-workbench/`：人类工作台草稿（豁免检查）
- `S10-system/`：`assets`、`templates`、`archives`、`log`、`history`、`state`、`tmp`
- `MANIFEST-YYMM-8hex.md`：域与任务全量元信息与索引

**固定 ID 不移动原则**：除 `G01-dropzone` 入库清空、`S10-system/archives` 归档与软删除（`_inactive`）外，文档固定 ID 与路径不移动，仅经 `put --set status=<状态>` 修改状态机。

## 2. 标准命令（macOS/Linux 用 `./gewu.command` + `python3`；Windows 用 `.\gewu.cmd` + `python`）

| 动作 | 标准命令 |
| :--- | :--- |
| 状态与契约自省 | `./gewu.command research status --scope <GewuResearch-YYMM-8hex>` · `./gewu.command research describe` |
| 建卡与状态流转 | `./gewu.command research put --scope <GewuResearch-YYMM-8hex> --type <type> ...` · `./gewu.command research put --scope <GewuResearch-YYMM-8hex> --id <ID> --set status=<状态>` |
| 检索与门禁 | `query --scope <scope>` · `search --scope <scope>` · `gate --scope <scope> --id G01\|G02\|G03\|G04\|G05\|G06\|G07 --mode check` |

## 3. 门禁与目录 1:1 映射

`G01`（`G01-dropzone` 投递清空） → `G02`（`G02-source` 文献与问询入库） → `G03`（`G03-slices` 语义切片完整） → `G04`（`G04-figures` 读图覆盖） → `G05`（`G05-atoms` 认识论原子盲审） → `G06`（`G06-moc` 概念地图织网） → `G07`（`G07-artifacts` 研究交付包签批冻结）。

- **神经符号微探针与大语料防稀释**（`packs/semantic-probe` + `md_style check-prose`）：切片总数 `> 30` 时先调 `semantic_probe.py mine-plan` 与 `slice_query.py project-toc --compact` 分治采矿；`G05-atoms` 客观命题 `OBJ` 可调 `verify-grounding` 核验 `92%` 切片子串并以 `pack-probes` `3` 行微探针防跨段夸大（跨步推论降格为 `HYP`）；`G06-moc` 支持开放漫游型与编译态论证型 `MOC` 双形态。
