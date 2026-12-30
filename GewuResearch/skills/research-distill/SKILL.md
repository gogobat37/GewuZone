---
name: research-distill
description: GewuResearch G05 / G06 多 Subagent 并行认识论原子萃取（G05-atoms）、==@书签== 原子回写（put --replace-span）、冷冻代谢与并行 MOC 织网（G06-moc）技能。
---
# G05 / G06 认识论原子萃取、`==@书签==` 解答与并行 MOC 织网（`research-distill`）

## 1. 认识论原子卡并行萃取与冷冻代谢（`G05` · Map-Reduce）

1. **发现与快照**（Plan）：跑 `packs/source-slice/scripts/slice_query.py coverage --domain-dir GewuResearch --scope <任务目录> --source-types source` 与 `route-plan --scope <任务目录> --batch-size 8` 软导航查漏未覆盖切片，用 `research query --scope <任务目录> --type atomic --mount-mode ro` 拉活跃 `ATM` 快照；建「事实 → 切片锚点」映射，按 [UC-06](../../usecases/UC-06-epistemic-distillation-and-lenses.md) 28 模型周期表按需选 `1–2` 个透镜（不超 4 片可内联）。
2. **只读并行蒸馏**（Parallel Map）：2 批及以上或多源并发派只读 Subagent（仅用 `slice_query.py toc|read --scope <任务目录>`，禁读引原文 `SRC-` 卡，禁写盘），输出候选 JSON（`title`、`summary`、`epistemic_type`、`lens`、`confidence`、`falsification_cond`、`source_citations`、`body`、`merge_into_id`/`supersedes`），一卡一主张自由论证，文末写法 A 列 `## 参考来源与知识库索引`。
3. **消重落盘与代谢**（Reduce）：主 Agent 精选高密度命题、归并同义项 `source_citations`/`aliases` 后经单次 `research put --scope <任务目录> --batch -` 落盘至 `G05-atoms/`；旧卡替代或证伪后改引用并用 `research trash --scope <任务目录> --id <旧ATM> --mode offline` 冷冻。

## 2. 文档 `==@书签==` 并行查证与 `put --replace-span` 原子回写

运行 `python3 packs/graph-search/scripts/graph_search.py grep --domain-dir GewuResearch --scope <任务目录> --pattern "==@" --include-source --include-workbench` 并用 `research query --scope <任务目录> --id <目标卡ID>` 取 `approval_sha256`。多书签可并发派发只读 Subagent 先搜库内再联网查证；主 Agent 同事务建 `$slp1` 并回写（已切片 `SRC` 随后跑 `slice_build.py build --preserve-ids --render-md` 重挂 `slices_dir`）：

```json
[
  {"alias": "$slp1", "type": "slip", "title": "<解答标题>", "source_citations": ["<SRC-ID>#S0001"], "body": "# <解答标题>\n\n严谨解答正文。\n"},
  {"id": "<目标卡ID>", "expected_sha": "<sha16>", "replace_span": [{"old": "==@书签==", "new": "==[[$slp1|alias]]==", "occurrence": 1}]}
]
```

## 3. `MOC` 自主漫游、确定性编织与双轨评审（`G05` / `G06`）

1. **多方向自主漫游与预演**（Plan）：跑 `packs/graph-search/scripts/graph_search.py unlinked --domain-dir GewuResearch --scope <任务目录> [--re-roam]` 查成熟簇（`clusters >= 3`）与雏形簇（`proto_clusters` 1–2 张暂留孤岛待后续材料汇聚，严禁凑大杂烩 `MOC`）；按 [UC-07](../../usecases/UC-07-moc-weaving-and-roaming.md) 沿多个独立主题方向策划交叉标签精选 3–5 张，用 `graph_search.py moc-weave --domain-dir GewuResearch --scope <任务目录> --title "<主题>" [--tag "<标签>" | --ids "<ATM...>"] --dry-run` 预演 `closure_signals` 并合成受管折叠块（L1–L3 分层 + L4 安全 `mermaid` 脑图）。
2. **并行成文与保块刷新**（Parallel Map）：`cluster_count >= 2` 并发派只读 Subagent 实读 `ATM` 与切片（禁读引原文 `SRC-`），在折叠块前选 1–2 个模型成文（`[[目标全名|句中自然短语]]`），末章 `## 逻辑闭环评估与扩展研究建议` 结合 `closure_signals` 写已证、缺口与 2–4 条扩展建议，保留 `<!-- research:moc-index:start --> ... <!-- research:moc-index:end -->`；刷新传 `--moc-id <ID>` 仅换索引保散文。
3. **落盘与门禁双轨评审**（Reduce & Gate）：主 Agent 对齐双链并过 `mermaid_lint` 后经 `research put --scope <任务目录> --batch -` 落盘至 `G06-moc/`（刷新带 `--expected-sha`；若存在待核验或未覆盖的知识缺口，同步写入结构化 YAML `gap_notes` 字段供 `graph_search brief` 的 `open_gaps` 并列暴露）；执行 `gate --scope <任务目录> --id <G05|G06> --mode review-pack --focused` 与 `record-review` 完成验收（已过审指纹自动继承至 `G07`）。
