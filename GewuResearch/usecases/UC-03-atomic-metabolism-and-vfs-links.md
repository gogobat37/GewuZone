---
doc_type: "usecase"
uc_id: "UC-03-atomic-metabolism-and-vfs-links"
title: "原子卡片更新代谢、_inactive 冷冻隔离、双链自愈更名与课题重漫游"
status: "verified"
bound_firmware_sha16: "cb339501b40dec2e"
bound_substrate_version: "3.0.0"
last_verified_at: "2026-12-26"
scenarios: "新实证修正旧原子卡、假说转正或证伪、trash --mode offline 冷冻旧卡、graph_search unlinked 重漫游生成含 Mermaid 的新 MOC"
tags: ["代谢", "冷冻隔离", "双链自愈", "moc", "mermaid", "unlinked"]
updated: "2026-12-15"
updated_by: "Agent"
---
# UC-03 · 原子卡片更新代谢、`_inactive` 冷冻隔离与课题重漫游

> [!abstract] 依托微内核原生 `research put` 双链自愈、`research trash --mode offline|restore` 冷冻隔离与只读 `packs/graph-search` 孤立原子聚类，在不破坏 `MOC / ART` 自然别名双链的前提下完成卡片代谢与重漫游织网。

## 1. 最短标准命令序列

1. **建卡前碰撞预检与上下游图谱探查**：
   ```bash
   ./gewu.command research query --scope default --type atomic --q "候选命题断言关键词"
   ./gewu.command research query --scope default --id <ATM-ID> --with-graph
   ```
2. **原子卡代谢与 `_inactive/` 冷冻隔离**（冷冻后自动退出常规检索）：
   - **迭代替代**：通过 `./gewu.command research put --scope default --batch -` 在单事务中新建修正后 `ATM`（设置 `supersedes: "<ATM-old>"`）并同步更新引用它的 `MOC`，随后执行 `./gewu.command research trash --scope default --id <ATM-old> --mode offline --note "已被新实证替代"`；
   - **假说转正或证伪**：获实证支撑时直接 `research put --scope default --id <ATM-hyp> --set epistemic_type=OBJ`；被反例推翻时清理在线引用后执行 `research trash --scope default --id <ATM-hyp> --mode offline --note "实测反例推翻"`（需解冻时传 `--mode restore`）。
3. **双链自愈安全更名**：
   ```bash
   ./gewu.command research put --scope default --id <ATM-keep> --set "title=更新后的完整断言标题"
   ```
4. **单步重漫游课题原子卡生成新 `MOC`**（按说明需要绘制 `mermaid`）：
   ```bash
   python3 packs/graph-search/scripts/graph_search.py unlinked --domain-dir GewuResearch --scope default --topic <课题> --re-roam
   ./gewu.command research put --scope default --type moc --set "topic=<课题>" --set "title=<新视角主题地图>" --body-file -
   ./gewu.command research tool mermaid_lint <MOC文件路径>
   ```

## 2. 人类直接更删改库内文件的识别与零恢复处置

1. **先查 `human_changes`**：执行 `./gewu.command research status --scope default` 查看 `human_edited`（手改正文卡）、`human_deleted`（人类直接删档）、`human_added_unmanaged`（手写未纳管 `.md`）与 `human_edited_views`（手改 `.base` 视图）。
2. **手改正文卡融合保留**：触发 `E_HUMAN_EDIT_CONFLICT` 时先执行 `./gewu.command research query --scope default --id <ID>` 完整实读人类手写内容并融合保留，再携带最新 `--expected-sha <approval_sha256>` 更新（优先 `--replace-span` / `--append-body`）；严禁抹除手写段落、严禁擅删未纳管手写文件或覆写手改视图。
3. **人类删档不追查不恢复，并保持数据卷 Git 树洁净**：若某文档出现在 `human_deleted` 或报 `E_HUMAN_DELETED_CARD` / `E_BROKEN_UPSTREAM`，**严禁追问删档原因、严禁从 `volume_git`/归档/回收站恢复或重建**；仅在仍引用它的 `ATM` / `MOC` / `ART` 上清理失效 `source_citations` 与双链，随后同步元信息并执行人类变更 Git 检查点（将人类修改、新增与删档独立提交，不与后续 Agent 写作混杂且立即恢复 `clean: true`）：
   ```bash
   ./gewu.command research ops --scope default --mode sync-human-changes --actor <代号>
   ./gewu.command research tool volume_git checkpoint-human --scope default
   ```
