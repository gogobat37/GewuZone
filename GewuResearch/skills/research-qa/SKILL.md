---
name: research-qa
description: GewuResearch 两档无状态图谱检索（packs/graph-search BM25 + 双链权威重排 + 多跳下钻）与标准 Markdown 循证问答技能。
---
# 两档图谱知识检索与标准 Markdown 完整成文问答（`research-qa`）

## 1. 两档只读检索策略（`packs/graph-search` + `packs/source-slice`）

`packs/graph-search/scripts/graph_search.py` 采用纯只读零写盘三层词元切分与字段加权 BM25 + 双链入链权威度与二跳簇凝聚度重排（兼容 `ro` 挂载）：

- **默认严格分区隔离**：自动排除原文 `SRC-` 卡、`_inactive`、`M02-workbench` 与 `S10-system`；主力命中 `MOC`（`G06-moc/`）、`ATM`/`SLP`（`G05-atoms/`）与 `INQ`（`G02-source/`），次选 `G03-slices/` 语义切片。

1. **第一档**（默认直答档，内置中英术语同义与 `MOC` 双语查询扩展）：常规概念、机制、参数与结论问答直接调用：
   ```bash
   python3 packs/graph-search/scripts/graph_search.py search --domain-dir GewuResearch --scope <任务目录> --query "<问题关键词>" [--limit 10] [--terms '"精确短语", 词B']
   ```
   返回 `[QA_GATE: DEFAULT_READY]`，自带 `summary`、认识论属性（`OBJ / SUB / SYN / HYP`）与自适应 `passage`，直接综合成文作答。
2. **第二档**（图谱深度挖掘档）：跨专题综合、多流派对比或默认档未覆盖细节时，以 `MOC` 与切片 `TOC` 为线索下钻（全程禁读原文 `SRC-` `.md`）：
   ```bash
   python3 packs/graph-search/scripts/graph_search.py search --domain-dir GewuResearch --scope <任务目录> --mode deep --query "<核心问题>" [--hops 3] [--verbose]
   python3 packs/graph-search/scripts/graph_search.py brief --domain-dir GewuResearch --scope <任务目录> [--list-workbench] [--verbose]
   python3 packs/graph-search/scripts/graph_search.py get --domain-dir GewuResearch --scope <任务目录> --ids <ID1,ID2> [--outline | --section "<章节>"]
   python3 packs/source-slice/scripts/slice_query.py read --domain-dir GewuResearch --scope <任务目录> --id <SRC-ID> --slice S0001
   ```

## 2. 客户端回答成文总原则（标准 Markdown 输出、禁堆砌索引）

- **双媒介分界**：客户端回复一律使用**标准 Markdown**，严禁把库内 `[[卡片全名|自然短语]]`、`> [!abstract]` 或 `==...==` 原样带入对话输出（双链一律还原为自然纯文本）。
- **不遗漏、不编造、连贯成文**：严格区分已证实事实（`OBJ`）与待验假说（`HYP`）；将检索到的知识重组为结论先行、逻辑顺畅的完整论述，**严禁写成「某卡片提到……」的索引拼盘**；仅在用户明确要求出处时以 `- 《文档标题》（SRC-xxxx）` 标准格式列出，且零宿主机物理路径泄露。
