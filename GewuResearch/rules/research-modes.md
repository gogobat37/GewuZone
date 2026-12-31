# 课题目录模型与快慢真双轨研究模式运行规范

`GewuResearch` 采用一任务一独立目录 `GewuResearch-data/GewuResearch-YYMM-8hex/`（配固定清单 `MANIFEST-YYMM-8hex.md`），统一划分为 `G01-dropzone`、`G02-source`、`G03-slices`、`G04-atoms`、`G05-moc`、`G06-artifacts` 六个阶段目录与 `M01-decision`、`M02-workbench`、`S10-system`。在 `G03` 完成切片与配图挂载后，原生分叉为**快轨（`G04F`）**与**慢轨（`G04 -> G05`）**两条并行支干，并汇合于终门 **`G06`**。

## 1. 快轨模式：互动快速聚焦（`interactive_focus`，`G03 -> G04F -> G06`，默认推荐）

适用于用户边读边校准方向的敏捷深研闭环：

1. **立项与两轮聚焦**：创建或更新 `MANIFEST` 主清单卡；先在 `G02-source/` 生成 `INQ-01-需求理解.md`（`round=01`，`inquiry_stage=requirement_understanding`）列出需求边界与 `3–5` 个可选方向，并用 `research put --scope <任务目录> --id <INQ-ID> --set status=awaiting_feedback` 置为待反馈（`G04F` 自动阻断未反馈抢跑）；用户选定后将 `INQ-01` 置为 `confirmed` 并生成 `G02-source/INQ-02-<话题>.md`（`round=02`，`inquiry_stage=topic_focus`，`status=confirmed`）明确信源策略与预设报告大纲（卡片状态流转统一走 `put --id --set status=...`，不走 `ops`）。
2. **语义保真入账、切片与快轨直出**：
   - 经 `packs/url-harvest` / `packs/fmt-convert` 对外部资料执行不改语义的格式净化转译（图片与附件入 `assets_dir`，任意原文格式零误报）并经 `research put --scope <任务目录> --type source` 入账，再由 `packs/source-slice`（`--render-md`）构建并挂载 `slices_dir` 过 `G01`–`G03`；
   - 核心证据齐备即停止扩展检索，过 `G04F` 快轨预检后直接从 `G03-slices/` 成文入账 `G06-artifacts/ART-*.md`（免前置 `ATM` / `MOC`，慢轨 `G04`/`G05` 自动放行），缺失证据如实记入信息缺口。
3. **自检与迭代**：按 `g4-interactive-focus.md` 完成 `G06` 验收交付；收到反馈后建 `INQ-03-<话题>.md` 并更新 `MANIFEST` 的 `current_round`。

## 2. 慢轨模式：自主深度论证（`autonomous_deliberation`，`G03 -> G04 -> G05 -> G06`）

适用于委托 Agent 自主深度演进的复杂课题：

1. **短周期收口**（最多 `1–3` 轮）：通常 `INQ-01`、`INQ-02` 后即成文，确需反证补采时增 `INQ-03`；第 `3` 轮或核心证据充足时必须收口。
2. **多 Subagent 并行萃取与按簇织网（`G04 -> G05`）**：主 Agent 按 `slice_query.py route-plan` 将 `G03-slices/` 切分为互不重叠批次，并发调度多个只读 Subagent 提炼候选 `ATM`（`OBJ / SUB / SYN / HYP`），集中跨批同义消重后单次 `research put --batch -` 落盘 `G04-atoms/` 并过 `G04` 盲审；再用 `graph_search.py unlinked` 发现独立原子簇，并发派发只读 Subagent 起草各簇 `MOC`，主 Agent 对齐术语与 `mermaid_lint` 后批量入账 `G05-moc/` 并过 `G05` 盲审（单源短片或单小簇可直接内联处理）。
3. **核验交付与暂停反馈（`G06`）**：合成 `G06-artifacts/ART-*` 报告，按 `--package <ART-ID>` 以异源只读 Subagent `subagent_blind`（受限宿主可降级 `self_checklist`）完成 `G06` 验收；文末列出已证结论、信息缺口与下一轮补采建议并等待用户反馈。
