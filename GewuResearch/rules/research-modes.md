# 课题目录模型与默认双研究模式运行规范

`GewuResearch` 采用“扁平默认区 + 课题同构空间（`50-projects/<课题id>/`）”结构。无课题文档直落顶层 `20-library/`、`30-artifacts/` 与 `40-memory/{21-slices,22-atomics,23-moc,24-figures,25-slips}`；命名课题（如 `2612-多流派综述`）在 `50-projects/<课题id>/` 下自动创建同构子目录与 `manifest-<课题id>.md`。

## 1. 模式一：互动快速聚焦模式（`interactive_focus`，默认推荐）

适用于用户边读边校准方向的敏捷深研闭环：

1. **立项与两轮聚焦**：创建 `PRJ` 主清单卡；先在 `10-inquiry/` 生成 `INQ-01-需求理解.md`（`round=01`，`inquiry_stage=requirement_understanding`）列出需求边界与 `3–5` 个可选方向，并用 `research put --scope default --id <INQ-ID> --set status=awaiting_feedback` 置为待反馈；用户选定后将 `INQ-01` 置为 `confirmed` 并生成 `INQ-02-<话题>.md`（`round=02`，`inquiry_stage=topic_focus`）明确信源策略与预设报告大纲（卡片状态流转统一走 `put --id --set status=...`，不走 `ops`）。
2. **语义保真入账、切片与报告直出**：
   - 经 `packs/url-harvest` / `packs/fmt-convert` 对外部资料执行不改语义的格式净化转译（图片与附件入 `assets_dir`，任意原文格式零误报）并经 `research put --type source --set project_id=<课题id>` 入账，再由 `packs/source-slice`（`--render-md`）构建并挂载 `slices_dir`；
   - 核心证据齐备即停止扩展检索，直接从 `21-slices` 成文入账 `30-artifacts/`（免前置 `ATM` / `MOC`），缺失证据如实记入信息缺口。
3. **自检与迭代**：按 `g4-interactive-focus.md` 完成 `self_checklist` 交付；收到反馈后建 `INQ-03-<话题>.md` 并更新 `manifest` 的 `current_round`。

## 2. 模式二：自主论证模式（`autonomous_deliberation`）

适用于委托 Agent 自主深度演进的复杂课题：

1. **短周期收口**（最多 `1–3` 轮）：通常 `INQ-01`、`INQ-02` 后即成文，确需反证补采时增 `INQ-03`；第 `3` 轮或核心证据充足时必须收口。
2. **多 Subagent 并行萃取与按簇织网**：主 Agent 按 `slice_query.py route-plan` 将 `21-slices` 切分为互不重叠批次，并发调度多个只读 Subagent 提炼候选 `ATM`（`OBJ / SUB / SYN / HYP`），集中跨批同义消重后单次 `research put --batch -` 落盘；再用 `graph_search.py unlinked` 发现独立原子簇，并发派发只读 Subagent 起草各簇 `MOC`，主 Agent 对齐术语与 `mermaid_lint` 后批量入账（单源短片或单小簇可直接内联处理）。
3. **核验交付与暂停反馈**：合成 `ART` 报告，按需以 `self_checklist` 或异源只读 Subagent `subagent_blind` 完成 `G2`、`G3`、`G4` 核验；文末列出已证结论、信息缺口与下一轮补采建议并等待用户反馈。
