---
name: research-qa
description: GewuResearch 两档无状态图谱检索（packs/graph-search BM25 + 双链权威重排 + 多跳下钻）与标准 Markdown 循证问答技能。
---
# 两档图谱知识检索与标准 Markdown 完整成文问答（`research-qa`）

## 1. 两档只读检索策略（`packs/graph-search` + `packs/source-slice`）

`packs/graph-search/scripts/graph_search.py` 采用纯只读零写盘三层词元切分与字段加权 BM25 + 双链入链权威度与二跳簇凝聚度重排（兼容 `ro` 挂载）：

- **默认严格分区隔离**：自动排除原文 `SRC-` 卡、`_inactive`、`M02-workbench` 与 `S10-system`；主力命中 `MOC`（`G05-moc/`）、`ATM`/`SLP`（`G04-atoms/`）与 `INQ`（`G02-source/`），次选 `G03-slices/` 语义切片。

1. **第一档**（轻量定位与默认直答档，macOS/Linux 用 `python3` / `./gewu.command`，Windows 用 `python` / `.\gewu.cmd`）：
   - **极简定位（省上下文推荐）**：`--mode locate` 仅返回 `id / title / summary / score`（零正文摘录），命中后再按需 `get --ids` 精读：
     ```bash
     python3 packs/graph-search/scripts/graph_search.py search --domain-dir GewuResearch --scope <任务目录> --mode locate --query "<问题关键词>" [--limit 10]
     ```
   - **默认直答档**（默认 `passage` 上限 500 字，可用 `--passage-max-chars` 调大）：
     ```bash
     python3 packs/graph-search/scripts/graph_search.py search --domain-dir GewuResearch --scope <任务目录> --query "<问题关键词>" [--limit 10] [--terms '"精确短语", 词 B']
     ```
   返回 `[QA_GATE: DEFAULT_READY]`，自带 `summary`、认识论属性（`OBJ / SUB / SYN / HYP`）与精简 `passage`，直接综合成文作答。
2. **第二档**（图谱深度挖掘档）：跨专题综合、多流派对比或默认档未覆盖细节时，以 `MOC`（含 `brief` 输出的 `open_gaps` 缺口清单）与切片 `TOC` 为线索下钻（全程禁读原文 `SRC-` `.md`）：
   ```bash
   python3 packs/graph-search/scripts/graph_search.py search --domain-dir GewuResearch --scope <任务目录> --mode deep --query "<核心问题>" [--hops 3] [--verbose]
   python3 packs/graph-search/scripts/graph_search.py brief --domain-dir GewuResearch --scope <任务目录> [--list-workbench] [--verbose]
   python3 packs/graph-search/scripts/graph_search.py get --domain-dir GewuResearch --scope <任务目录> --ids <ID1,ID2> [--outline | --section "<章节>"]
   python3 packs/source-slice/scripts/slice_query.py read --domain-dir GewuResearch --scope <任务目录> --id <SRC-ID> --slice S0001
   ```

## 2. 客户端回答成文与自由模式轻量沉淀

- **双媒介分界**：客户端回复一律使用**标准 Markdown**，严禁把库内 `[[卡片全名|自然短语]]`、`> [!abstract]` 或 `==...==` 原样带入对话输出（双链一律还原为自然纯文本）。
- **不遗漏、不编造、连贯成文**：严格区分已证实事实（`OBJ`）与待验假说（`HYP`）；将检索到的知识重组为结论先行、逻辑顺畅的完整论述，**严禁写成「某卡片提到……」的索引拼盘**；仅在用户明确要求出处时以 `- 《文档标题》（SRC-xxxx）` 标准格式列出，且零宿主机物理路径泄露。
- **自由对话轻量沉淀（`SLP` 书签通道）**：若自由对话补采了外部权威证据或发现了可复用检索路径（如官方索引页、本机验证法），严禁静默写盘，可在文末用明文选项询问用户是否沉淀为 1 张轻量 `SLP` 书签卡；经用户明确确认后，用 `research put --scope <已有课题> --type slip --set "title=..." --set "source_hint=..."` 直接入账（不走完整 G01–G06 流程）。
