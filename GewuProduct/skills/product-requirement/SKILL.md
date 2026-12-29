---
name: product-requirement
description: Stage 5 与 Stage 8a/8b 需求全生命周期治理：直接在正式目录基于统一六态状态机（pending/revising -> in_review -> confirmed）与 decision 分诊字段原位迭代单职责 REQ、场景与切片双覆盖率核对、疑问清零归档 DEC-*.md 及 DLV 交接与验收回执挂载（出口门禁 G07 / G13b）。
---
# Stage 5 & 8b · 需求正式目录统一六态收敛、覆盖率核对、全产品消疑与验收回执（G07 / G13b）

1. **单职责 `REQ` 正式目录原位建卡、统一六态迭代与 `decision` 分诊**：
   - 基于 `confirmed` `SCN`、`STG` 与活跃 `REF`（一律用 `./gewu.command product search --scope "<产品名>" --q "..."` 检索切片与已确认成卡，严禁读取原文档 `.md`），按 `put --type req --template` 结构化撰写（`> [!abstract]` + 诉求短段 + 分条规则 + 正反例验收，文字顺畅易懂；`title` 须带同类型唯一递增 2 位序号前缀 `01-<需求标题>`、`02-<需求标题>`...），用 `put --type req`、`--batch -` 或 `--batch-dir wb-<8hex>` 批量入库（多卡改状态统一用 `put --type req --where status=... --set ...` 或 `--id ID1,ID2`，**严禁手写 Python 脚本改卡**）：讨论打磨期保持 `status=pending`（已定案 `confirmed` 需求改写正文或标题前**必须先置 `status=revising`**，`before_put_requirement` 硬拦截直接改文），收敛后置 `--set status=in_review` 送 `G07` 独立只读 Subagent 盲审，通过后无损置 `--set status=confirmed`（排期取舍通过 `decision: accepted|deferred|declined` 表达，`gate_g12` 自动拦截 `deferred`/`declined` 需求纳入 `SPEC`，彻底废弃需求执行 `trash --mode offline` 下线）；
   - 完整填写 `change_kind`、`priority`、`owner_group`、`upstream_ids`、`source_citations`（精确到 `PRD-xxxx#S0001:L12-L24`）、`constraint_ids`（精确到 `REF-xxxx#S0001:L05-L18`，不适用规范显式填 `skip_refs=["REF-xxxx: 理由"]`）；正文保持流畅完整叙事，切片双链 `[[PRD-xxxx-S0001#L12-L24]]` / `[[REF-xxxx-S0001]]` 统一置于每段末尾；
   - **三层认识论纪律**：鉴权/RBAC、计费精度、状态机不变量、外部接口契约与数据迁移等**硬约束/不可逆假设零容忍脑补**（缺依据必须挂入 `open_questions` 并标 `[待定：Q号]` 阻塞追问）；可逆交互补全在草稿期显式标注 `[推断：依据与默认假设]`，并在进入 `G13` 冻结前 100% 清零转化为显式验收约束；
   - **新增文档/新信息重估增删改与语义阻尼防级联**（`--touch-fresh`）：上游新增/修订 `PRD`/`REF`、`STG` 或 `SCN` 后，先跑 `slice_query.py reassess` 与 `slice_query.py impact --action delete`（若需废弃 `REQ`，先按 `delete_order` 解绑下游 `SPEC`/`PG`/`DAT`/`CMP` 再执行 `trash --id <REQ-ID> --mode offline`［彻底移出可再 `delete`］）；对新增/修改 `REQ` 按 `pending/revising -> in_review -> confirmed` 走 `G07 --focused` 分层新鲜度盲审（不被未修正的下游 `PG`/`DAT`/`PT`/`SPEC` 阻塞）；若某张 `confirmed` `REQ` 仅因上游措辞微调变 `stale` 但自身业务契约与验收条件完全无需改动，直接执行 `./gewu.command product put --scope "<产品名>" --id <REQ-ID> --touch-fresh --trace "核验上游变更不影响本需求契约"` 原地刷新上游快照（免切 `revising`、保持 `body_sha256` 不变以自动恢复下游新鲜度）。
2. **全产品疑问 100% 清零**（`G07` 为 `question_policy: H`，消疑结果由微内核自动归档至只读目录 `S10-system/decisions/DEC-*.md` 并写入卡片 `decisions`）：
   ```sh
   ./gewu.command product put --scope "<产品名>" --id <卡号> --resolve-question 0 --answer "<生效裁决结论>" --by <决定者>
   ```
3. **覆盖率软导航、独立 Subagent 单次盲审定案与人类签批边界**：
   ```sh
   python3 packs/source-slice/scripts/slice_query.py coverage --domain-dir GewuProduct --scope "<产品名>" --source-types prd,ref
   ./gewu.command product gate --scope "<产品名>" --id G07 --mode check
   ./gewu.command product put --scope "<产品名>" --type req --where status=pending --set status=in_review
   ./gewu.command product gate --scope "<产品名>" --id G07 --mode review-pack --focused [--shards 3]
   ./gewu.command product gate --scope "<产品名>" --id G07 --mode record-review [--partial] --actor <独立审阅者> --payload -
   ./gewu.command product put --scope "<产品名>" --type req --where status=in_review --set status=confirmed --set decision=accepted
   ```
   - 盲审通过并将采纳需求置为 `confirmed`（指纹与 `in_review` 完全一致，无需二次重审）进入 `AWAITING_HUMAN_SIGNOFF` 后，若未获空间人类代签授权，**Agent 严禁在会话内自行试跑 `--by User`**，应直接向人类汇报盲审结论并给出以下签批命令等待确认：
   ```sh
   ./gewu.command product gate --scope "<产品名>" --id G07 --mode human-signoff --by User --expected-sha <pack_digest> --note "<采纳决定>"
   ```
4. **G13a 交接派单绑定与 G13b 伴生验收回执挂载**：`REQ` 只描述产品需求确认状态（定案后恒为 `confirmed`，研发执行进度归属 `GewuTicket` `dlv_ticket`）；`G13a` 开立 `dlv_ticket` 后执行 `put --id <REQ> --set ticket_id="<DLV-ID>"` 联动派单（不污染 `G07`–`G13` 指纹）；研发交付后经 `tools/fixture_check.py acceptance-verify` 在构建沙箱生成回执草稿，再执行 `put --id <REQ> --attach acceptance_receipt=S10-system/tmp/<wb>/<REQ>-receipt.json` 原子回填 16 位 `acceptance_sha256` 回执。
