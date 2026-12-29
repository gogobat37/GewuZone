# 三层认知权限分治、状态机原位迭代、单层门禁回跳防环与建模规则（G06–G12）

本规则面向 `G06`–`G12` 阶段，确立「认知状态与执行权限三层隔离」「发现层六态与建模层七态同构状态机原位迭代」「受控单层回跳与精准影响锥增量重审」以及「9 节 `DESIGN.md` 主题、页面锚点与双套样例建模」闭环。

## 1. 三层认知权限分治与可逆/不可逆假设隔离（贯穿 G05–G13）

禁止在同一生成动作中把「严格守规」与「脑补缺口」混为一谈，写卡与审阅按以下三层分治：

1. **硬约束层**（零容忍脑补）：覆盖安全合规红线、角色鉴权与数据隔离（RBAC）、计费与账务精度、核心状态机不变量、存量接口契约、活跃 `REF` 约束、`PG.route_path` / `PG.roles` / `PG.anchors` 及 `DAT` 主外键与迁移守卫。**行为铁律**：只能转译 `PRD`/`REF` 切片或已归档 `DEC-*.md`；找不到依据必须在卡片正文标 `[待定：Q号]` 并写入 `open_questions` 阻塞追问，严禁为行文通顺自行编造阈值或规则。
2. **冲突裁决层**（禁静默覆盖）：覆盖多源文档打架、新诉求冲击已冻结 `SPEC` 或既有 `REF` 规范、同义字段定义不一致或优先级模糊。**行为铁律**：提取冲突双方切片与影响锥，写入目标卡片 `open_questions` 并向用户呈现 2 至 3 个明文 `A` / `B` / `C` 备选项与后果（严禁调用弹窗工具或私自二选一写死正文），拍板后经 `put --id <ID> --resolve-question` 自动沉淀只读决策档案 `S10-system/decisions/DEC-*.md` 并更新正式正文（若涉及跨主体或跨角色异步仲裁，则在 `GewuTicket` 开立 `dec_ticket` 并关联至 `card.decision_tickets`）。
3. **缺口补全层**（受控可逆推演）：仅限用于**可逆补全项**（空态/加载态/错误提示默认文案、常规列表筛选折叠与默认分页、原型演示 Mock 值与补充边界用例）。允许基于 9 节 `DESIGN.md` 与行业常规在草稿态卡片中先行补齐，但句末必须显式打标 `[推断：依据与默认假设]`，并在进入 `G13` 冻结前 100% 确认转正（剥离标签转为确定性条款）或剔除（`rules.star` 的 `gate_g13` 自动硬拦截任何残留 `[推断]` / `[待定]` / `[待确认]` 标签）。

## 2. `SCN` 与 `REQ` 正式目录统一六态原位讨论及消疑签批（G06 / G07）

1. **禁止 `wb-` 目录中转，发现层三卡统一六态原位迭代与两位标题序号前缀**（`[pending, in_review, confirmed, revising, offline, retired]`；所有新建或改题卡片的 `title` 均须带同类型递增 2 位序号前缀 `01-<标题>`、`02-<标题>`...，由 `rules.star` 硬校验并在各门禁查重）：
   - **`SCN` 原位生命周期**（`pending / revising -> in_review -> confirmed`）：先确认上游活跃 `STG == confirmed` 并调 `query --scope "<产品>" --brief "<主题>"` 盘点存量与常驻 `REF`，再用 `put --type scn` 直接在 `G06-scenario/` 创建 `status=pending` 的场景卡（写清触发角色、前置条件、主路径、异常恢复与终态，段末绑定 `[[PRD-xxxx-S0001#L12-L24]]` 切片双链）。在 `pending`/`revising` 态每轮讨论原位修正正文，收敛后执行 `put --id <SCN-ID> --set status=in_review` 送 `G06` 独立只读 Subagent `review-pack --focused` 盲审：判 `revise` 则置 `status=revising` 返修，判 `pass` 则置 `status=confirmed` 定案（定案后改写正文或标题前必须先置 `status=revising`）。
   - **`REQ` 原位生命周期与 `decision` 分诊**（`pending / revising -> in_review -> confirmed`）：基于 `confirmed` `SCN` 用 `put --type req` 直接在 `G07-requirement/` 创建 `status=pending` 的单职责需求卡（精确声明 `source_citations` 与 `constraint_ids` / `skip_refs`）。每次对话讨论在 `pending`/`revising` 态原位修正并通过 `put --id <REQ-ID> --resolve-question` 清零疑问；收敛后用原生 `put --type req --where status=pending --set status=in_review`（或 `--id ID1,ID2`）批量提审（严禁手写 Python 脚本改状态），送 `G07` 单一或多个并行只读 Subagent（`review-pack --focused [--shards N]` + `record-review [--partial]`）盲审，通过后批量置 `status=confirmed`；`STG`/`SCN`/`REQ`/`GRP`/`PT`/`DAT`/`SPEC` 描述统一采用 `> [!abstract]` 摘要 + 逻辑顺畅的短段落 + 分条/表格结构，拒绝分号堆砌长文，并用 `REQ.decision` 记录排期取舍（`accepted` 本期纳入、`deferred` 暂缓排期由 `gate_g12` 阻断入包、彻底放弃需求置 `decision=declined` 或 `trash --mode offline` 下线）。
2. **双覆盖率核验、`G07` 不可逆脑补盲审拦截与人类签批**：
   - 微内核 `G07` 硬检上游 `SCN == confirmed`、全部 `confirmed` `SCN` 均被 `in_review|confirmed` `REQ` 覆盖、每份活跃 `REF` 已挂载或显式 `skip_refs`，配合 `slice_query.py coverage` 核对切片覆盖；
   - 独立只读 Subagent 盲审严格对照所引 `G03-slices/` 切片与 `DEC-*.md`，凡发现无依据私自写死的不可逆硬约束一律判 `revise`；全产品 `open_questions` 100% 清零且盲审通过置 `confirmed` 后由人类执行 `G07 human-signoff`（`in_review -> confirmed` 指纹零漂移，无需二次重审）。

## 3. 新增文档/新信息触发 `STG`/`SCN`/`REQ` 重估（增删改）、单层回跳与下游影响修正

当任何阶段（`G05`–`G13`）**添加新文档**（`PRD`/`REF`）、**更新既有文档**或**用户通过对话提供新信息**时，严格按「入账切片 → 全量重估与影响预检 → 删卡自底向上解绑 → 增改逐层收敛 → 下游精准修正」执行：

1. **来源入账、分级重估与下游影响预检**（防边界偏移与防过匹配误改）：
   - **新增伴生卡优先**：新文档默认直接 `intake_dropzone.py ingest` 新建独立 `PRD`/`REF`，对话新信息优先尾部追加或新建伴生 `interactive` `PRD`（零切片边界漂移）；仅局部修订独立章节时才用 `--update-id` / `--preserve-ids`（若触发 `E_SLICE_BOUNDARY_SHIFT` 熔断，立即改建伴生来源卡）。完成后直接过 `gate --id G01|G02|G03|G04 --mode check`；
   - 动刀前运行只读重估与影响锥预检：
     - `python3 packs/source-slice/scripts/slice_query.py reassess --domain-dir GewuProduct --scope "<产品>" [--sources <新增或变更ID/切片>] [--query "<用户新信息关键词>"]`：结果物理拆分为 **`must_review`**（`structural_hit` / `is_stale` 硬依赖命中卡，须逐一评估修改或 `--touch-fresh`）与 **`lexical_candidates`**（DF 过滤高频领域词后的弱相关语义候选，**默认严禁自动切入 `revising`**，仅当人类或 Agent 确认确有语义冲突或废止关联时再纳入变更清单），同步输出未引用新切片（`uncited_new_slices`）、覆盖缺口与下游影响锥；
     - `python3 packs/source-slice/scripts/slice_query.py impact --domain-dir GewuProduct --scope "<产品>" --ids <拟改或拟删卡/切片> [--action modify|delete]`：获取自顶向下修正序（`update_order`）、自底向上删卡解绑序（`delete_order` 与 `blocking_fields`）、`blast_ratio`、`touched_frozen_specs` 与 `recommended_target_gate`。若存在策略/范围冲突、`avalanche_warning: true` 或 `requires_reopen: true`（触及已冻结 `SPEC`），先向人类汇报变更影响清单与明文 `A`/`B`/`C` 裁决方案（已冻结包须由人类执行 `gate --id G13 --package <SPEC> --mode reopen-revision` 解冻，高爆炸半径先在 `--mount-mode shadow-rw` 预演）。
2. **`STG`/`SCN`/`REQ` 增删改执行纪律、枢纽 `STG` 防扇出与逐层分层新鲜度推进**（单层回跳 `max_backjump_depth = 1`）：
   - **枢纽 `STG` 防一跳扇出铁律**：微内核门禁指纹包含 `upstream_snapshots`，修改被大量 `SCN` 共享的全局 `product_brief` `STG` 会导致全部直连 `SCN` 丢失 `G06` `carried_pass` 而被迫重审；因此**新增或调整子域/迭代策略时，一律优先新建独立的 `batch_strategy` `STG` 卡**，仅在全局核心不变量确实改变时才修改全局 `STG`。
   - 删（下线/删除废弃的 `STG`/`SCN`/`REQ`）— 严禁自顶向下强删，必须自底向上解绑：先按 `impact --action delete` 返回的 `delete_order`（`SPEC -> PT -> PG/DAT/CMP -> GRP -> REQ -> SCN -> STG`）逐级处理受影响下游——将需保留但引用了拟删卡的 `confirmed` 下游先置 `status=revising`，移除 `blocking_fields` 中的元数据引用与正文双链（若下游本身也随之废弃则先下线该下游），随后对废弃目标执行 `trash --id <ID> --mode offline --note "<废弃原因>"`（`REQ`/`GRP`/`CMP`/`PG`/`DAT` 受 `offline_before_delete` 保护，彻底移出回收区时再补 `trash --mode delete`；`STG`/`SCN` 推荐 `offline` 留痕，确认彻底移除时可 `delete`）。
   - **增与改**（新增/修改 `STG`/`SCN`/`REQ`）— 逐层自顶向下过门收敛：微内核 `rules.star` 已在 `G05`/`G06`/`G07` 实行**单趟高性能分层新鲜度守卫**（`G05` 仅核验 `STG` 对 `PRD`/`REF` 的新鲜度、`G06` 核验 `SCN`、`G07` 核验 `REQ`，**不会被尚未修正的更下游 `SCN`/`REQ`/`PG`/`DAT`/`PT`/`SPEC` 过期态死锁阻塞**）：
     - 先处理 **`G05`**（`STG`）：新增 `STG`（递增两位前缀、`pending`）、修改既有 `STG`（`confirmed -> revising -> 修改`）或对无契约影响的脏 `STG` 执行 `put --touch-fresh` → 置 `in_review` 过 `G05 review-pack --focused`（未改卡 `carried_pass` 免重审）→ 置 `confirmed`；
     - 再处理 **`G06`**（`SCN`）：基于最新 `confirmed` `STG` 执行 `SCN` 增/改/`--touch-fresh` → `in_review` → `G06 --focused` 盲审 → `confirmed`；
     - 再处理 **`G07`**（`REQ`）：基于最新 `confirmed` `SCN` 与活跃 `REF` 执行 `REQ` 增/改/`--touch-fresh`，跑 `slice_query.py coverage --source-types prd,ref` 核查漏引与覆盖、清零 `open_questions` 归档 `DEC-*.md` → `in_review` → `G07 --focused` 盲审 → `confirmed` → 人类 `G07 human-signoff`。
3. **下游受影响文档修正、写围栏与 `--touch-fresh` 语义阻尼**（`G08`–`G13`）：
   - **影响锥写围栏**：按 `update_order`（`GRP/THM -> CMP/PG/DAT/PT -> SPEC`）及 `query --stale-only` 逐卡核对受影响下游，严禁顺手改写 `unaffected_ids` 无关卡片；
   - **语义阻尼截断**：若上游修订未改变某张直接脏下游的业务契约，**严禁改写正文**，直接执行 `./gewu.command product put --scope "<产品>" --id <ID> --touch-fresh --trace "核实上游局部修订不影响本卡契约"` 仅刷新 `upstream_snapshots`（`confirmed` 态免切 `revising`），保持 `body_sha256` 不变自动恢复更下游新鲜度；
   - **受影响下游修正与复测**：对契约实质变更的下游先切 `revising` 修正（新增 `REQ` 纳入 `SPEC.requirement_ids` 并补齐 `PG`/`DAT`/`CMP`；`DAT` 变更同步重跑 `fixture_check.py validate`；`PG`/`PT` 变更同步重跑 `proto_replay.py check`），按包运行 `G08`–`G11`、`G12`、`G13`（`enforce_upstream_freshness: true` 保证全包零过期），未改卡自动 `carried_pass` 免重审，改版 `SPEC` 登记 `baseline_pack` 以产出增量 `CHANGELOG.md`。
4. **单层回跳锁与防乒乓死循环熔断**（预算 `<= 2`）：全作用域同一时刻仅允许 1 个活跃回修事务，通过 `put --trace "backjump[1/2]: G12->G05 | roots=..."` 登记书签并在回到源门禁前严禁嵌套二跳；同一主干门累计跨门回跳超 `2` 次或同卡跨门被反复退修达 `2` 次时，立即停手写入 `open_questions` 并向人类输出明文 `A`/`B`/`C` 选择题（禁弹窗）一锤定音。
5. **人类随时更删改识别、手写防覆盖、删档零恢复与 Git 树洁净纪律**：人类直接在外部增删改库内卡片、随手新建手写 `.md` 或调整 `.base` 视图拥有最高优先级。写卡前须检视 `status` 返回的 `human_changes`（`human_edited` / `human_deleted` / `human_added_unmanaged` / `human_edited_views`）：对人类手改卡须先 `query --id <ID>` 实读并完整融合保留人类手写内容再带最新 `--expected-sha` 写入（严禁绕过 `E_HUMAN_EDIT_CONFLICT` 整篇覆写，优先 `--replace-span` / `--append-body`）；对人类直接删除的文档**严禁追查原因、严禁从 `volume_git`/归档/回收站恢复或重建**，仅在引用方卡片清理失效 `upstream_ids` / `source_citations` / `member_ids` 与断链，确认后执行 `product ops --scope "<产品>" --mode sync-human-changes` 收口；若数据卷已启用 `.git`，同步执行 `product tool volume_git checkpoint-human --scope "<产品>"` 将人类增删改（含删档记录）独立提交，保持数据卷 Git 工作树洁净（`clean: true`）后再执行 Agent 写入。

## 4. 建模四卡统一七态状态机、9 节 `DESIGN.md` 主题与可执行契约（G08–G11 / G12）

1. **`SPEC` 多轴状态、建模四卡统一七态状态机与 9 节 `DESIGN.md` 主题**：用 `status --scope "<产品>" --package <SPEC>` 查看包级多轴状态；建模与原型四卡（`CMP`/`PG`/`DAT`/`PT`）统一采用 `[pending, in_review, confirmed, revising, frozen, offline, retired]` 七态状态机——草拟打磨期保持 `pending`/`revising`，提审 `G12` 前置 `in_review`，独立只读 Subagent 盲审判 `revise` 则退回 `revising`、判 `pass` 则置 `confirmed` 定案（`before_put` 硬拦截 `confirmed` 态直接改写正文或标题，改前必先切 `revising`；`G13` 签批自动冻结为 `frozen`，`reopen-revision` 解冻自动恢复 `confirmed`）。`SPEC` 仅纳入 `status=confirmed` 且 `decision != deferred/declined` 的需求，正文仅写交付范围、不做边界与**工程非功能与上线核对表**（权限与数据隔离、并发幂等与事务、性能与埋点可观测、灰度开关/存量迁移与回滚预案；不适用项必须显式写 `N/A：原因`，严禁手写将来时态或动态成员列表）；跨迭代演进时填写 `SPEC.baseline_pack` 供导出包自动生成跨版增量 `CHANGELOG.md`；主题 `THM` 遵循 9 节 `DESIGN.md` 规范并在 `SPEC.theme_id` 绑定。
2. **页面规格 `PG` 唯一锚点与工程契约字段**：在 `PG.anchors` 声明跨页唯一锚点（`unique_anchors: true`），完整填写 `route_path`、`roles`、`surface_kind`、`uses_components`、`uses_data`（及线框模式下的 `template_ref` 与 `slots`），并在正文覆盖动作级权限点、防重提交容错及性能埋点核对表，供导出包自动编译 `route-role-anchor-matrix.json`。
3. **数据契约 `DAT` 可执行 JSON Schema 与双套样例断言**（`contract_schema`）：正文须明确入参/出参结构、幂等并发与迁移回滚边界，且末表须包含拒绝/异常反例；对于核心实体、接口或规则类 `DAT`，在构建台编写 `schema.json` 并执行 `tools/fixture_check.py validate --schema <schema.json> --development <dev.json> --acceptance <acc.json>` 同步硬校验双套样例的字段类型、必填项、枚举值集与数值区间（`acceptance.json` 单条用例可按需配置 `match`：`mode: "subset"`、`ignore_keys`、`unordered_arrays`、`numeric_tolerance`、`schema_check: true`），经 `put --id <DAT> [--attach contract_schema=...] --attach dev_fixture=... --attach acc_fixture=...` 原子入账并锁定 16 位 `contract_schema_sha256` 与 `fixture_revision`。
