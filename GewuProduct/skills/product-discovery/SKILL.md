---
name: product-discovery
description: Stage 3-4 信息缺口驱动的设计策略与业务场景统一六态治理（STG/SCN pending/revising -> in_review -> confirmed）、长文分批路线图（slice_query.py route-plan）、存量分诊、独立 Subagent 单次聚焦盲审与分级挂疑技能（出口门禁 G05 / G06）。
---
# Stage 3–4 · 缺口驱动策略、场景统一六态收敛与单次独立盲审（G05 / G06）

> [!important] 切片专读、统一六态原位迭代与段末双链铁律：来源完成 `G03-slices/` 切片后，本阶段与后续阶段一律通过 `./gewu.command product search --scope "<产品名>" --q "..." [--zone slices|figures|cards]` 检索切片、图解与已确认卡片，**严禁读取原文档 `<ID>-<slug>.md`**；`STG`/`SCN` 按 `put --type stg|scn --template` 结构化撰写（`> [!abstract]` + 短段落 + 分条规则，文字顺畅易读）；`STG` 与 `SCN` **一律直接在 `G05-strategy..G07-requirement/{strategy,scenarios}/` 正式目录建卡并基于 `[pending, in_review, confirmed, revising, offline, retired]` 六态状态机原位迭代**（提审置 `in_review`，盲审 `pass` 置 `confirmed`，`revise` 或定案后改文必先置 `revising`），严禁绕行 `wb-` 目录中转；所有引文精确到切片或行区间（`PRD-xxxx#S0001:L12-L24`），正文双链（`[[PRD-xxxx-S0001]]` / `[[PRD-xxxx-S0001#L12-L24]]`）**统一置于每段末尾**。

1. **Stage 3 · 信息量与缺口驱动的 `STG` 原位构建与收敛**（`G05`）：
   - **按信息量与缺口谱系定方向**：先盘点 `PRD`/`REF` 切片与 `query --brief` 存量——① 需求完备型（详尽文档或完整逻辑对话）聚焦边界收敛、术语字典（`glossary`）、高风险坏实现陷阱与长文 `slice_query.py route-plan` 分批路线图；② 极简需求 + 富 `REF` 参考规范型重点梳理**既有 `REF#Sxxxx` 继承映射、新旧冲突明文 A/B/C 裁决点与差量硬缺口**；③ 探索高缺口型重点框定问题域、核心角色主闭环与分期边界；
   - **正式目录状态机原位迭代与新增信息重估（增删改 + 防枢纽扇出）**：通过 `./gewu.command product put --scope "<产品名>" --actor <作者> --type stg --set title="01-<策略标题>"` 直接在 `G05-strategy/` 建卡（所有新建或改题卡 `title` 须带同类型唯一递增 2 位序号前缀 `01-`、`02-`...，`rules.star` 硬拦截缺失或重号；讨论期置 `status=pending`，定案后重议必先置 `status=revising`；全局 `STG` 遵守最小因果扇出，仅绑定总览/术语切片）；中途新增文档或用户提供新信息时，先跑 `slice_query.py reassess` 分级审视 `must_review`（必审）与 `lexical_candidates`（仅语义提示、默认不动），**新增/调整子领域策略一律优先新建独立 `batch_strategy` `STG`**（避免改动被大量 `SCN` 共享的全局 `STG` 引发一跳 `carried_pass` 失效风暴），对废弃策略先跑 `impact --action delete` 按 `delete_order` 自底向上解绑下游 `SCN`/`REQ` 后再 `trash --mode offline`；`G05` 实行单趟分层新鲜度核验（不被未修正的更下游 `SCN`/`REQ`/`PG` 阻塞），收敛后置 `in_review` 送 `G05 --focused` 独立盲审（未改卡 `carried_pass` 免审），通过后置 `confirmed`。
2. **Stage 4 · 存量分诊与场景（`SCN`）原位构建、增删改重估与收敛**（`G06`）：
   - 先确认上游活跃 `STG == confirmed` 并执行 `./gewu.command product query --scope "<产品名>" --brief "<主题>"` 核对存量与活跃 `REF`；
   - 用 `put --actor <作者> --type scn --set title="01-<场景标题>"` 直接在 `G06-scenario/` 建卡（同类型递增 2 位序号前缀，讨论期置 `status=pending`，定案后重议必先置 `status=revising`）：写清角色、前提、主路径、异常恢复与终态（硬约束零脑补，可逆默认标 `[推断：...]`），在每段末尾挂载切片双链；上游新信息触发重估时同样支持对 `SCN` 增/改/`--touch-fresh` 或自底向上解绑后 `trash --mode offline`（`G06` 实行分层新鲜度核验，不被未修正的 `REQ`/`PG` 阻塞）；经对话讨论原位修正确认后置 `put --id <SCN-ID> --set status=in_review` 送 `G06 --focused` 独立盲审，通过后置 `status=confirmed`。
3. **争议分级外置与 `DEC-` 归档**：原文冲突或不可逆缺口写入 `open_questions` 并提供明文 `A`/`B`/`C` 选择题（禁弹窗；`G01..G06` 可标 `[D->G07] 问题 | 暂行假设` 延期，拍板调 `put --resolve-question` 自动沉淀只读决策档案 `S10-system/decisions/DEC-*.md`，跨主体异步裁决才在 `GewuTicket` 开 `dec_ticket` 关联至 `decision_tickets`）。
4. **G05 / G06 独立只读 Subagent 单次聚焦盲审闭环**（严禁主 Agent 自审）：
   ```sh
   ./gewu.command product put --scope "<产品名>" --type stg --where status=pending --set status=in_review
   ./gewu.command product gate --scope "<产品名>" --id G05 --mode review-pack --focused [--shards 2]
   ./gewu.command product gate --scope "<产品名>" --id G05 --mode record-review [--partial] --actor <独立审阅者> --payload -
   ./gewu.command product put --scope "<产品名>" --type stg --where status=in_review --set status=confirmed
   ```
