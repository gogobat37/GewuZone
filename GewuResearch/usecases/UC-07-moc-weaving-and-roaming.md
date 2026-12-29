---
doc_type: "usecase"
uc_id: "UC-07-moc-weaving-and-roaming"
title: "MOC 自主漫游发现、确定性编织（moc-weave）与无损刷新路书"
status: "verified"
bound_firmware_sha16: "cb339501b40dec2e"
bound_substrate_version: "3.0.0"
last_verified_at: "2026-12-26"
scenarios: "从活跃原子卡群自主漫游发现成熟簇与雏形簇、用交叉标签策划多张 MOC、通过 graph_search.py moc-weave 预演与合成 L1-L3 分层和 L4 安全 Mermaid 折叠索引、撰写综述与闭环建议、刷新已有 MOC 无损保留人类与 Agent 散文"
tags: ["MOC", "织网", "漫游", "moc-weave", "unlinked", "mermaid", "逻辑闭环", "单向图谱"]
updated: "2026-12-20"
updated_by: "Owen-antigravity"
---
# UC-07 · MOC 自主漫游发现、确定性编织与无损刷新路书

## 1. 核心原则（移植自参考版 GewuResearch MOC 编织规范）

1. **漫游是雷达，不是地图**：`graph_search.py unlinked` 按共享非通用标签与双链连通性聚出成熟簇（`clusters >= 3` 张）与 2 卡雏形簇（`proto_clusters`），附带 `suggested_tag`、`hub_id` 与 `epistemic_breakdown`（`OBJ/SUB/SYN/HYP` 分布）；正式多张 `MOC` 应由 Agent 围绕具体问题策划**交叉标签**，每张 `MOC` 精选 **3–5 张**高密度原子卡（2 卡雏形簇先用 `research put --id <ATM> --set tags=...` 补 1–2 个交叉标签，不硬凑数量）。
2. **综述优先于索引，结构自由而不退化为拼盘**：受管折叠索引块（`<!-- research:moc-index:start --> ... <!-- research:moc-index:end -->`）是附录导航，**不是正文替代品**。Agent 须实读原子卡与 `21-slices` 切片，在折叠块前围绕核心问题写连贯专题文章：从现象或实例切入，按 `1–2` 个思维模型展开机制对比、权衡边界与本格 CESM L1–L5 认知阶梯，正文引用一律用自然语义别名 `[[目标全名|句中自然短语]]` 融入句子（禁裸露编号、禁包裹反引号、禁读引 `20-library` 原文 `SRC-` 卡）。
3. **末章逻辑闭环评估与 2–4 条可执行扩展建议**：每张 `MOC` 在受管折叠块前必须包含 `## 逻辑闭环评估与扩展研究建议`，结合 `moc-weave` 返回的 `closure_signals`（`obj_count` / `sub_syn_count` / `hyp_count` / `unmapped_atomic_count` / `gaps_hint`，卡片数仅供盘点）回到开篇问题：① 区分哪些判断已有充分证据、哪一步仍靠推断；② 指出关键知识缺口（如一手实测基准、反例边界、待证 `HYP` 验证路径）；③ 给出 **2–4 条可执行的建议扩展研究内容**及支持或翻转判断的结果条件。
4. **单向 DAG 零回写与无损保散文刷新**：`MOC` 仅在正文与自身 `upstream_ids` 单向下指活跃原子卡，**严禁回写原子卡 YAML**；后续新增原子卡需要刷新既有 `MOC` 时，用 `moc-weave --moc-id <MOC-ID>` 自动保留 `<!-- research:moc-index:start --> ... <!-- research:moc-index:end -->` 之外的全部人类与 Agent 散文，仅原子替换折叠索引块。

## 2. 高频损耗与直通对策

| 损耗点 | 典型误区 | 直通做法 |
| :--- | :--- | :--- |
| 无筛选条件直接织网 | 只传 `--title` 不传 `--tag`/`--keyword`/`--ids`，把整个库所有活跃原子卡一锅端进一张巨型 `MOC` | 先跑 `unlinked` 看簇与标签，再用 `--tag` / `--keyword` / `--ids` + `--dry-run` 核对 `matched_count` 与 `included_ids` 后再正式合成 |
| 同名新建重复 `MOC` | 已有同名 `MOC` 却重新 `put --type moc` 造成双胞胎地图 | 留意 `moc-weave` 返回的 `existing_conflict_id` 告警；刷新一律改传 `--moc-id <ID>`，经 `research query --id <ID>` 取 `approval_sha256` 后带 `--expected-sha` 原地更新 |
| 刷新覆盖人类手写综述 | 重写整篇 `MOC` 导致受管索引块外的人类批注或原有闭环段落丢失 | 用 `moc-weave --moc-id <ID>` 自动提取外部散文并替换受管块；同时受微内核 `E_HUMAN_EDIT_CONFLICT` 保护，必须先实读融合再传最新 `--expected-sha` |
| Mermaid 含 `<br>` 或孤岛节点 | 手写脑图塞入 HTML `<br>` 或未连线节点被 `mermaid_lint` / `check_card_style.py` 拦截 | 直接复用 `moc-weave` 生成的 L4 安全 `flowchart LR`（无 `htmlLabels`、无 `<br>`、双引号包裹短标签、全节点连通 `ROOT`），落盘前顺手过 `research tool mermaid_lint` |

## 3. 标准两步走执行流水线

1. **孤岛漫游发现**（只读）：
   ```bash
   python3 packs/graph-search/scripts/graph_search.py unlinked --domain-dir GewuResearch --scope default [--project <课题id>] [--min-cluster 3] [--re-roam]
   ```
   检查 `clusters`（成熟簇）与 `proto_clusters`（2 卡雏形簇），按枢纽卡 `hub_id` 配合 `graph_search.py search --mode deep` 实读关联上下文。
2. **两步编织：`--dry-run` 预演 -> 合成受管折叠索引块**（只读零写盘）：
   ```bash
   # Step 2a: 预演命中卡片、认识论分层与闭环缺口信号
   python3 packs/graph-search/scripts/graph_search.py moc-weave \
     --domain-dir GewuResearch --scope default \
     --title "<围绕具体问题的主题标题>" [--project <课题id>] \
     [--tag "<交叉标签1,标签2>" [--match-all-tags]] [--keyword "<关键词>"] [--ids "<ATM1,ATM2,ATM3>"] \
     --dry-run

   # Step 2b: 正式合成受管折叠索引块（L1-L3 分层 + L4 安全 Mermaid 脑图）
   python3 packs/graph-search/scripts/graph_search.py moc-weave \
     --domain-dir GewuResearch --scope default \
     --title "<主题标题>" [--project <课题id>] --ids "<精选3~5张ATM>"
   ```
3. **撰写宏观综述与闭环评估并经微内核原子落盘**：
   - 将受管块 `managed_block` 置于文末，在其上方基于实读卡片写出连贯综述（自然别名双链）与 `## 逻辑闭环评估与扩展研究建议`（2–4 条扩展建议）；
   - 多簇并行时，派发只读 Subagent 分簇起草 JSON，主 Agent 合并校验后单次提交：
     ```bash
     ./gewu.command research put --scope default --actor <代号> --batch -
     ```
4. **刷新已有 `MOC`**（无损保留人类与 Agent 散文）：
   ```bash
   # 1) 实读现卡获取最新 approval_sha256（核对 human_edited 状态）
   ./gewu.command research query --scope default --id <MOC-ID>
   # 2) 纯只读重算受管折叠块并与外部散文无损拼接
   python3 packs/graph-search/scripts/graph_search.py moc-weave \
     --domain-dir GewuResearch --scope default --moc-id <MOC-ID> --tag "<标签>"
   # 3) 携最新 --expected-sha 原地原子更新，随后过 G3 评审
   ./gewu.command research put --scope default --actor <代号> --id <MOC-ID> --expected-sha <approval_sha256> --set 'upstream_ids=[...]' --body-file -
   ./gewu.command research gate --scope default --id G3 --mode review-pack --focused
   ```
