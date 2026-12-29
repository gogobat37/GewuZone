---
doc_type: "usecase"
uc_id: "UC-02-revision-and-recovery"
title: "退回返修、冻结解冻改版与断点恢复路书"
status: "verified"
bound_firmware_sha16: "cb339501b40dec2e"
bound_substrate_version: "3.0.0"
last_verified_at: "2026-12-28"
scenarios: "评审被退回、修改已冻结 PG/DAT、上游局部修订触发 STALE、中途换 Agent 接班"
tags: ["返修", "解冻改版", "STALE", "断点恢复", "冻结"]
updated: "2026-12-28"
updated_by: "Agent"
---
# UC-02：退回返修、冻结解冻改版与断点恢复路书

## 1. 适用场景与触发信号

- 推进至任意阶段（`G05`–`G13`）时，用户**新增 `PRD`/`REF` 文档**、**投递文档修订新版**或**在对话中补充新信息**，需要重新评估 `STG`/`SCN`/`REQ`（增、删、改）、评估下游影响并修正受影响文档。
- `G06..G13` 审阅或研发交接被退回，需要定位影响面并返修重审。
- 修改已被 `G13` 冻结的 `PG`/`DAT`/`PT` 时触发 `E_CARD_FROZEN` 拦截。
- 上游 `PRD#S0001` 局部条款修订后触发下游 `STALE_UPSTREAM` 待复核，或中途跨窗口接班恢复进度。

## 2. 高频损耗与直通对策

| 损耗点 | 常见误区 | 直通做法 |
| :--- | :--- | :--- |
| 新增文档或对话新信息导致边界偏移或过度误改 | 强改 `source_kind=file` 原件、对无标题/合并长文中段大改触发切片边界连锁漂移，或把 `reassess` 弱相关词法候选全部切入 `revising` | **默认新建伴生 `PRD`/`REF`**（零边界漂移；原位 `--update-id`/`--preserve-ids` 仅用于独立章节局部修订，遇 `E_SLICE_BOUNDARY_SHIFT` 熔断立即改建伴生卡）；`reassess` 必先处置 `must_review`（硬命中+标脏），`lexical_candidates` 仅作语义提示默认不动 |
| 改动全局枢纽 `STG` 引发一跳 `SCN` 重审风暴 | 为子域新规则直接修改被十余张 `SCN` 引用的全局 `product_brief` `STG`，导致全部直连 `SCN` 丢失 `G06` `carried_pass` | 新增/调整子域策略一律**优先新建独立的 `batch_strategy` `STG`**，尽量不改动被大量 `SCN` 共享的全局 `STG` |
| 删除/下线废弃 `STG`/`SCN`/`REQ` 撞 `E_HAS_ACTIVE_DEPENDENTS` | 直接对上游 `STG`/`SCN`/`REQ` 调 `trash --mode offline/delete` 被下游引用拦回 | 先跑 `slice_query.py impact --ids <拟删卡> --action delete` 获取 `delete_order` 与 `blocking_fields`，按 `SPEC -> PT -> PG/DAT/CMP -> GRP -> REQ -> SCN -> STG` 自底向上解绑下游引用（`confirmed` 先置 `revising`，冻结 `SPEC` 先人类 `reopen-revision`），再 `trash --mode offline`（彻底移出可再 `delete`） |
| 原地强改已冻结卡片 | 直接 `put` 已冻结 `PG`/`DAT` 触发 `E_CARD_FROZEN` | 先取得人类授权执行 `gate --scope <Scope> --id G13 --package <SPEC> --mode reopen-revision --by User --note "<原因>"` 受控解冻，修订复测后重新冻结 |
| 局部修订引发全盘重审 | `upstream_ids` 只写整卡 `PRD-0001` 导致改一节全盘标脏 | `upstream_ids` 精确写到切片锚点（如 `PRD-0001#S0002`）；改完按 `G05 -> G06 -> G07` 分层新鲜度顺流过门，对无契约变动脏卡执行 `put --id <ID> --touch-fresh` 阻尼，未改卡自动 `carried_pass` 免审 |
| 换人接班盲猜上次停在哪一步 | 靠记忆猜进度或漏接临时草稿台 | 运行 `status --scope <Scope>` 读取最近 10 条 `devlog`、门禁缺口与 `active_workbenches`，直接在正式目录续接 `pending`/`revising`/`in_review` 在途卡片 |
| 返修后忘记重编导览与交接包 | 改完原型或规格直接提审导致导览过期 | 返修后依次重跑 `proto_replay.py check` / `fixture_check.py validate`、`packs/bundle-export/scripts/bundle_export.py tour` 与 `gate --mode review-pack --focused` |
| 人类在外部手工修改卡片或 `.base` 视图 | Agent 整篇 `put --body` 触发 `E_HUMAN_EDIT_CONFLICT` 或企图覆盖手写内容 | 先 `query --id <ID>` 实读人类手写改动并融合保留，再携带最新 `--expected-sha`（或优先 `--replace-span`/`--append-body`）更新；人类手改 `.base` 视图与新建未纳管 `.md` 一律保留不覆盖，确认后执行 `ops --mode sync-human-changes` 并对启用 Git 的数据卷执行 `product tool volume_git checkpoint-human --scope <Scope>` 保持 Git 树洁净 |
| 人类直接删除库内卡片引发断链 | 见 `E_BROKEN_UPSTREAM` / `E_HUMAN_DELETED_CARD` 后试图追问原因或从 Git/归档恢复 | **严禁追查删档原因、严禁恢复或重建已删文件**；查看 `status.data.human_changes.human_deleted`，仅清理或降级引用方卡片中的失效引用与双链，执行 `ops --mode sync-human-changes` 收口后跑 `product tool volume_git checkpoint-human --scope <Scope>` 将删档干净记入 Git 保持工作树洁净 |

## 3. 最短执行流水线与验收锚点

1. **来源入账与全量重估**：新文档 `intake_dropzone.py ingest [--file ... --update-id <ID>]` 或对话新信息更新/新建 `interactive` `PRD` + `slice_build.py --render-md --preserve-ids` → `gate --id G01|G02|G03|G04 --mode check` → `python3 packs/source-slice/scripts/slice_query.py reassess --domain-dir GewuProduct --scope "<Scope>" [--sources ...] [--query "..."]`。
2. **删卡自底向上解绑 + 增改分层过门**：拟删卡先跑 `slice_query.py impact --ids <ID> --action delete` 按 `delete_order` 解绑（触及冻结包先 `reopen-revision`）后 `trash --mode offline`；随后逐层执行 `G05(STG) -> G06(SCN) -> G07(REQ)` 增/改/`--touch-fresh` 与 `--focused` 聚焦盲审定案。
3. **下游修正与重冻交付**：按 `update_order` 及 `query --stale-only` 修正或 `--touch-fresh` 受影响的 `GRP/THM/CMP/PG/DAT/PT/SPEC`，顺流过 `G08–G11 -> G12 -> G13 --focused` 重冻并刷新 `bundle_export.py tour` 与 `bundle --require-frozen`。
