---
name: graph-search
description: 纯只读 BM25 + 双链权威加权检索、1..3 跳图谱桥接扩展、书签/正则 grep、课题概览与未入网原子卡聚类发现技能包（兼容 ro 挂载）。
---
# 图谱权威加权检索与孤立聚类软导航（`packs/graph-search`）

本技能包为**纯只读**（`io_mode: read_only`）算子，零任何写盘行为，兼容 `--mount-mode ro` 只读挂载与 `sidecar_slots.slices_index` / 历史切片归档。

## 1. 标准调用命令

1. **两档图谱检索**（默认档 `default` 直返 BM25 + 双链权威度命中摘要与中英同义/MOC 查询扩展；深度档 `--mode deep` 紧凑展开 1..3 跳桥接节点，支持 `--limit`/`--top-k`、`--project`/`--topic`、`--verbose`、`--no-expand`）：
   - `python3 packs/graph-search/scripts/graph_search.py search --domain-dir <Domain> --scope <Scope> --query "<问题>" [--project <课题id>] [--mode deep] [--limit 10]`
2. **按编号精读章节与全文/书签扫描**：
   - 章节精读：`graph_search.py get --domain-dir <Domain> --scope <Scope> --ids "<ID1,ID2>" [--outline | --section "<标题>"]`
   - 书签或正则扫描（替代原 `slip_ops.py scan`）：`graph_search.py grep --domain-dir <Domain> --scope <Scope> --pattern "==@[^=]+==" --regex --include-source [--limit 25]`
3. **课题概览、孤岛聚类漫游与 `MOC` 确定性编织预演**：
   - 课题概览与 `60-workbench` 草稿清单只读列举（默认紧凑输出各课题计数与簇摘要，传 `--verbose` 展开孤岛全明细）：`graph_search.py brief --domain-dir <Domain> --scope <Scope> [--project <课题id>] [--list-workbench] [--verbose]`
   - 孤岛原子卡聚类漫游：`graph_search.py unlinked --domain-dir <Domain> --scope <Scope> [--topic <话题>] [--min-cluster 3] [--re-roam]`（输出成熟簇 `clusters`、2 卡雏形簇 `proto_clusters`、`suggested_tag` 与 `epistemic_breakdown`）。
   - `MOC` 确定性编织预演与受管块合成：`graph_search.py moc-weave --domain-dir <Domain> --scope <Scope> (--title "<主题>" | --moc-id <MOC-ID>) [--topic <课题>] [--tag "<标签>"] [--keyword "<关键词>"] [--ids "<ATM1,ATM2>"] [--dry-run]`（纯只读合成 L1–L3 认识论分层、L4 安全 Mermaid 脑图、`<!-- research:moc-index:start --> ... <!-- research:moc-index:end -->` 折叠索引与 `closure_signals` 闭环缺口信号；刷新模式无损保留人类与 Agent 散文，成文后经 `./gewu.command <alias> put --type moc` 或 `--id <MOC-ID> --expected-sha` 原子入账）。
