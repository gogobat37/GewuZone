---
name: product-review-freeze
description: Stage 6-8 规格包（SPEC）微内核原生多轴状态诊断（status --package）、免画原型（direct）独立挑战、G12 骨架原型/规则验货、认识论去噪、抗雪崩单层门禁回跳与 G13 同版签批冻结技能（出口门禁 G08–G11 / G12 / G13）。
---
# Stage 6–8 · 规格包多轴状态、抗雪崩回跳、认识论去噪与同版冻结（G08–G11 / G12 / G13）

1. **微内核原生包级多轴状态、新增信息重估、单层抗雪崩回跳与下游修正**：
   ```sh
   ./gewu.command product status --scope "<产品名>" --package <SPEC-ID>
   python3 packs/source-slice/scripts/slice_query.py reassess --domain-dir GewuProduct --scope "<产品名>" [--sources <PRD/REF或切片>] [--query "<新信息关键词>"]
   python3 packs/source-slice/scripts/slice_query.py impact --domain-dir GewuProduct --scope "<产品名>" --ids <卡片或PRD-xxxx#Sxxxx> [--action modify|delete]
   ```
   - **单层门禁回跳与增删改收口**（`max_backjump_depth = 1`）：新增文档或用户提供新信息需重新评估 `STG`/`SCN`/`REQ` 时，先用 `reassess` 识别漏引切片、脏卡与相关候选卡；需下线/删除卡片时先按 `impact --action delete` 的 `delete_order` 自底向上解绑下游（触及冻结 `SPEC` 先由人类 `reopen-revision`）再 `trash --mode offline`；增改按 `G05 -> G06 -> G07` 分层新鲜度顺流过门，最后按 `update_order` 修正或 `--touch-fresh` 下游 `GRP/THM/CMP/PG/DAT/PT/SPEC` 回到原门禁（在途回跳归位前禁二次嵌套回跳）；
   - **三道防雪崩闸门与写围栏**：① 原位改 `PRD/REF` 重切时必传 `slice_build.py build --render-md --preserve-ids`（或 `intake_dropzone.py ingest --file ... --update-id <ID>`）锁定未变章节 `Sxxxx`；② 业务契约未受实质影响的直接 `stale` 下游执行 `put --id <ID> --touch-fresh --trace "..."` 原地刷新快照阻断级联；③ 仅允许修改 `impact` 影响锥内的卡片并走 `review-pack --focused`，**未受影响卡片直接复用 `carried_pass` 免改免重审**（若 `blast_ratio > 30%` 或 `avalanche_warning` 为真，先在 `--mount-mode shadow-rw` 预演）；
   - **跨门禁死循环熔断**：同一源门禁累计触发跨门禁回跳 `<= 2` 次、同一卡片跨门禁反复修改 `<= 2` 次；第 3 次触发时立即停手熔断，将冲突写入目标正式卡片 `open_questions` 并在对话向人类输出明文 `A`/`B`/`C` 选择题（禁止调用弹窗工具，或开 `GewuTicket` `DEC` 单）交人类一锤定音。
2. **建包、`DESIGN.md` 主题绑定、免画直交独立挑战与 G08–G11 范围过门**：
   - 通过 `./gewu.command product put --scope "<产品名>" --type spec --set title="01-<规格包名称>"` 创建规格包（所有新建卡 `title` 均须带同类型唯一递增 2 位序号前缀；绑定 `theme_id` 与已定案 `confirmed` 且非 `deferred`/`declined` 的 `requirement_ids`）；`SPEC` 正文仅写稳定的交付范围、变更清单与边界，**严禁手写将来时态或动态成员列表**；
   - 默认 `delivery_mode: prototype`；若选 `direct`，须由**独立于创建人的具名审阅者**挑战通过后绑定 `body_sha256`，再执行 `gate --scope "<产品名>" --id G12 --package <SPEC-ID> --mode check|review-pack|record-review`。
3. **G12 骨架、DAT 伴生样例与原型独立盲审定案**：
   - `delivery_mode: prototype` 须先完成 `proto_replay.py check` 与 `put --type prototype --attach entry_html=...`；将包内 `CMP`/`PG`/`DAT`/`PT` 置为 `status=in_review`；
   - 支持**多 Subagent 并行分片盲审**（适用于 `G05`–`G13` 任意门禁）：先跑 `gate --scope "<产品名>" --id <Gx> [--package <SPEC-ID>] --mode review-pack --focused --shards <N>` 获取确定性分片（临时分片材料可放 ``./gewu.command product tool workbench` open` 分配的 `S10-system/tmp/wb-<8hex>/`），并行唤醒多个独立只读 `reviewer` Subagent（`./gewu.command checkin --client <client> --model <model> --role reviewer --subagent`），各自调 `gate --id <Gx> --mode record-review --partial --actor <Reviewer_i> --payload -` 并发回填本分片 `verdicts`，覆盖全部待审卡后微内核自动原子汇总门禁结论；盲审通过后用 `put --id ID1,ID2 --set status=confirmed` 批量定案。
4. **G13 认识论去噪、建模卡定案校验、人类签批冻结与受控解冻**：
   - 进入 `G13` 前，包内 `CMP`/`PG`/`DAT`/`PT` 必须均为 `confirmed`，且包内 `SPEC` 及全部非原件成员卡正文的 `[推断]`、`[待定]`、`[待确认]` 假设标签必须**全面清零**（否则 `gate_g13` 自动拦截）；
   - Agent 执行 `gate --scope "<产品名>" --id G13 --package <SPEC-ID> --mode review-pack --focused` → **独立只读 Subagent 回填 `record-review`**；
   - 进入 `AWAITING_HUMAN_SIGNOFF` 后，未获空间人类代签授权时**严禁 Agent 自行试跑 `--by User`**，应停手给出带 `--expected-sha <pack_digest>` 的签批命令供人类执行；签批后微内核自动冻结 `G13-spec/<SPEC>/release/<pack>/manifest.json` 并将包内 `CMP`/`PG`/`DAT`/`PT` 自动置为 `frozen`（`REQ` 保持 `confirmed`）；
   - 已冻结包改版须经人类授权执行 `gate --scope "<产品名>" --id G13 --package <SPEC-ID> --mode reopen-revision --by User --note "<改版原因>"`（微内核自动将包内 `CMP`/`PG`/`DAT`/`PT` 恢复为 `confirmed`）。
