---
name: research-inquiry
description: GewuResearch 独立任务立项（GewuResearch-data/GewuResearch-YYMM-8hex/ + MANIFEST-YYMM-8hex.md）、互动快速聚焦快轨（G04F + INQ-01..0N 循环）与自主论证慢轨（G04/G05 多 Subagent 并行萃取与 MOC 织网）核心调度技能。
---
# 课题立项、互动快速聚焦快轨与自主论证慢轨调度（`research-inquiry`）

## 1. 一任务一目录（`scoped_instance`）与首轮问询

`GewuResearch` 采用固定任务目录 `GewuResearch-data/GewuResearch-YYMM-8hex/` 与固定清单 `MANIFEST-YYMM-8hex.md`（不改目录名与清单文件名；Agent 根据交互与文档更新 `MANIFEST-YYMM-8hex.md` YAML 与正文中的 `title`、`short_title`、`summary`、`tags`）。所有 CLI 命令统一携带 `--scope <任务目录>`：

```bash
# 如尚未由 WebOS 初始化作用域，先执行：
./gewu.command research ops --scope <任务目录> --mode init-scope --title "<课题名称>"
# 落盘首轮 INQ-01-需求理解（若 MANIFEST 已由 WebOS 创建，直接新建 INQ 即可）
cat <<'JSON' | ./gewu.command research put --scope <任务目录> --batch -
[
  {"alias": "inq1", "type": "inquiry", "set": {"project_id": "<任务目录>", "round": "01", "inquiry_stage": "requirement_understanding", "research_mode": "interactive_focus", "title": "需求理解", "status": "awaiting_feedback"}, "body": "## 需求理解与方向建议\n\n列出 3-5 个候选研究方向供用户聚焦。\n"}
]
JSON
```

## 2. 快轨：互动快速聚焦模式（`interactive_focus`，`G03 -> G04F -> G06`，默认）

1. **第一轮 `INQ-01-需求理解`**：在 `G02-source/INQ-01-需求理解.md` 落盘 `status=awaiting_feedback` 后停下收集用户反馈（此时 `G04F` 门禁自动拦截未确认的 `awaiting_feedback` 状态，防止抢跑；所有卡片状态迁移统一走 `put --scope <任务目录>`，绝不走 `ops`）。
2. **第二轮 `INQ-02-<话题>`**：用户选定方向后，在单次 `put --scope <任务目录> --batch -` 事务中将 `INQ-01` 置为 `confirmed` 并新建 `G02-source/INQ-02-<话题>.md`（`round=02`，`inquiry_stage=topic_focus`，`status=confirmed`）写清检索策略与预设完整报告大纲；每轮外网采集控制在 2–4 篇核心权威来源即先入库切片并汇报进展，禁止无上限连续抓取。
3. **查证即成文（过 `G04F` 直达 `G06`）**：检索材料经语义保真转译通过 `source` 入库 `G02-source/SRC-*.md`、原件归档 `S10-system/archives/`、附件归档 `S10-system/assets/` 并挂载 `slices_dir` 至 `G03-slices/<SRC-ID>/`；执行 `gate --scope <任务目录> --id G04F --mode check` 确认快轨就绪（慢轨 `G04`/`G05` 自动豁免放行），立即仅从切片整理完整报告落入 `G06-artifacts/ART-*.md`（`report_framework=interactive_focus`），并按 `--package <ART-ID>` 过 `G06` 验收后交付。
4. **反馈驱动下一轮**：用户阅读报告并反馈后，在 `G02-source/` 创建 `INQ-03-<话题>.md` 进入下一轮。

## 3. 慢轨：自主论证模式（`autonomous_deliberation`，`G03 -> G04 -> G05 -> G06`）

1. **最多 `1–3` 轮先出首版**：通常走完 `INQ-01 -> INQ-02`，确需补证时增加 `INQ-03`；每轮简短汇报进展，核心证据够或到第 `3` 轮即收口，不无限自动演进。
2. **多 Subagent 并行原子萃取与织网**：对支撑首版结论的多源切片执行 `research-distill`，按 `slice_query.py route-plan --scope <任务目录>` 并发派发只读 Subagent 提炼候选 `ATM`（落入 `G04-atoms/`）、按 `graph_search.py unlinked --scope <任务目录>` 并发派发只读 Subagent 按簇起草 `MOC`（落入 `G05-moc/`），由主 Agent 跨批同义消重并经单次 `put --scope <任务目录> --batch -` 锁安全入账。
3. **核验首版并暂停**：合成 `G06-artifacts/ART-*`（`report_framework=autonomous_deliberation`，关联 `member_ids`、`source_citations`），依次执行 `gate --scope <任务目录> --id G04|G05|G06` 完成验收后交付。末尾列出缺口、下一轮补采资料、是否需进一步复核或作图，等待用户反馈再进入下一轮。
