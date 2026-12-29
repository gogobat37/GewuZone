# 交互原型双视口复测、认识论去噪冻结、双域 DLV 交接与弹性盲测验收规则（G12–G13）

本规则面向 `G12` 与 `G13` 阶段的双模式交付、受控回流、认识论去噪冻结、`GewuProduct × GewuTicket` 双域结构化交接与弹性盲测验收闭环。

## 1. 双模式交付、双视口复测与原型体验受控双轨回流（G12）

1. **默认画原型与免画直交独立挑战**：每个 `SPEC` 默认 `delivery_mode: prototype`；仅「画不出来」「用户明确不用画」或非 GUI 形态可选 `direct`（微内核 `G12` 硬检 `delivery_reason` 受控格式、`direct_challenge_status == "pass"`、具名 `direct_challenge_by != created_by` 且 `direct_challenge_sha256 == body_sha256`）。
2. **`workbench` 双视口复测与伴生挂载**（`G12`）：
   - 开启 `./gewu.command product tool workbench open` 并读取生效 `THM`（9 节 `DESIGN.md`）与包内 `PG.anchors`，调用 `tools/proto_replay.py scaffold` 与 `proto_replay.py check` 在离线 CSP 下回放 `1440 × 900` 与 `1280 × 600` 双视口交互剧本；
   - 复测通过后执行 `./gewu.command product put --type prototype --attach entry_html=S10-system/tmp/<wb>/<SPEC>/prototype.html --attach scenarios=S10-system/tmp/<wb>/<SPEC>/scenarios.json` 原子落盘至 `G12-prototype/<PT-ID>/`，纳入 `SPEC.member_ids` 后关闭工作台；过 `G12` 时 `hooks/check_proto_dom.py` 按包核验 DOM 锚点、线框槽位与离线安全。
3. **原型体验后的受控双轨回流**（根除整篇换版雪崩）：人类体验离线 HTML 原型或内嵌离线卡片弹窗的 `M03-exports/tours/<SPEC>-tour.html` 导览后：
   - **界面与可逆补全微调轨**：纯布局、交互提示文案或 `[推断：...]` 体验项调整，直接在 `PG`/`PT` 内更新（顺手将已拍板的 `[推断]` 转为确定性描述），重跑 `proto_replay.py check` 与 `G12 --focused` 增量盲审（未改卡 `carried_pass` 免重审）；
   - **业务规则与需求局部回跳轨**：若触发业务规则、权限或场景分支变更，执行 `modeling-and-quality.md` 第 3 节**单层有界回跳**——先跑 `slice_query.py impact` 定界（已冻结包先经人类授权 `reopen-revision`），对原 `PRD` 原地局部修订并传 `slice_build.py build --render-md --preserve-ids` 保号重切，对契约未受波及的直接脏下游用 `put --touch-fresh` 语义阻尼截断，仅对受影响下游顺流跑 `--focused` 聚焦重审归位（仅整篇推翻作废时才走 `derived_from` 新建 `PRD` + 旧卡 `offline`）。

## 2. 认识论去噪冻结、自包含交接归档与双域 `DLV` 结构化协同（G13 / G13a）

1. **前置认识论去噪、建模卡定案校验、签批冻结与自包含归档导出**（`G13`）：
   - **去噪与定案硬门禁**：提审 `G13` 前，包内 `CMP`/`PG`/`DAT`/`PT` 必须已从 `G12` 盲审通过置为 `status=confirmed`，且包内 `SPEC` 及全部非原件成员卡（`REQ`/`THM`/`CMP`/`GRP`/`PG`/`DAT`/`PT`/`SCN`）正文的 `[推断]`、`[待定]`、`[待确认]` 标签必须 100% 清零（`rules.star` 中 `gate_g13` 自动硬拦截未定案卡或残留标签）；
   - **签批冻结与强制锁校验导出**：经 `gate --id G13 --package <SPEC> --mode review-pack --focused` → 独立 Subagent `record-review` → 人类 `human-signoff` 后，微内核自动冻结 `G13-spec/<SPEC>/release/<pack>/manifest.json` 并将包内 `CMP`/`PG`/`DAT`/`PT` 自动置为 `frozen` 锁定（`REQ` 保持 `confirmed` 产品需求定案态，不混入研发工单进度）；随即执行 `bundle_export.py bundle --domain-dir GewuProduct --scope "<产品>" --package <SPEC> --require-frozen`（以及按需 `spec-doc` / `tour`），向 `M03-exports/` 输出单一自包含归档 `<SPEC>-handoff-archive.zip`（内含全部卡片、`README-HANDOFF.md` 开工总览与工程非功能检查单、基于 `SPEC.baseline_pack` 自动对比两版冻结快照产出的卡片/DOM 锚点/Schema 字段级增量 `CHANGELOG.md`、`DESIGN.md`、挂载或自动派生的 `design/tokens.css` 与 `tokens.json`、`contracts/schemas/<DAT>.schema.json`、`contracts/error-codes.json`、`contracts/route-role-anchor-matrix.json`、`prototype.html`、`scenarios.json`、离线卡片弹窗导览、`development.json`、脱敏 `acceptance-inputs.json`、被引用切片与含 GFM 表格的 `spec-full.html`，物理熔断杜绝 `acceptance.json` 泄露）。
2. **`G13a` 双域结构化交接四步协议**（`GewuProduct × GewuTicket`）：
   - **第一步**（核验冻结产物）：确认 `SPEC.status == "frozen"`，记录 `release_pack_digest`、`bundle_sha16`、`archive_sha16` 与 `archive_zip` 相对路径；
   - **第二步**（开立结构化 `DLV` 交付单）：在 `GewuTicket` 对应工作区开立 `dlv_ticket`（可同批创建关联研发执行单 `proc_ticket` 填入 `member_ids`，或先置 `member_ids=[]` 由研发认领拆单），在元数据显式写入 `source_domain="GewuProduct"`、`source_scope="<产品>"`、`package_id="<SPEC>"`、`pack_digest="<16位摘要>"`、`bundle_sha16="<16位摘要>"`、`archive_sha16="<16位摘要>"`、`bundle_path="M03-exports/<SPEC>-handoff-archive.zip"`，正文包含覆盖全包 `REQ` 的交付验收明细表；
   - **第三步**（双域关联收口，保持冻结 `SPEC` 零篡改且 `REQ` 状态恒为 `confirmed`）：`G13` 签批后 `SPEC` 本体处于 `frozen` 锁定基线态（严禁在不解冻情况下改写已签批的 `SPEC` 文件）；在 `GewuProduct` 直接对包内 `confirmed` `REQ` 登记交付单号 `put --id <REQ> --set ticket_id="<DLV-ID>"`（`ticket_id` 列入 `FINGERPRINT_IGNORE_FIELDS`，微内核保持 `G01`–`G13` 全绿零漂移，研发排期与完工状态由 `GewuTicket` `DLV` 承载）；若在 `G13` 冻结前或解冻返修期内已建有在途协同单，可同步在未冻结 `SPEC.dev_tasks` 预登记 `["<DLV-ID>"]`；
   - **第四步**（差异退回与受控解冻联动）：研发若发现规格冲突或不可逆缺口，在 `GewuTicket` 将 `DLV` 置为 `status=returned` 并写明 `return_reason`；确需改卡时，人类在 `GewuProduct` 执行 `gate --id G13 --package <SPEC> --mode reopen-revision --by User --note "<原因>"` 解冻（微内核自动将包内 `CMP`/`PG`/`DAT`/`PT` 恢复为 `confirmed`，改文前切 `revising`），在 `SPEC` 登记 `change_ticket="<DLV-ID>"`、`dev_tasks='["<DLV-ID>"]'` 与上一版 `baseline_pack="<原pack_digest>"`，完成单层回跳增量重审与 `G13` 重签冻结后，重新导出含增量 `CHANGELOG.md` 的自包含归档并刷新 `DLV` 上的最新 `pack_digest`、`bundle_sha16` 与 `archive_sha16`（严禁研发基于过期指纹结单）。

## 3. 脱敏输入骨架、可执行 Schema 弹性盲测与伴生回执结单（G13b）

1. **脱敏盲测输入分发**：研发自测或联调阶段，通过自包含归档内的 `fixtures/<DAT>/acceptance-inputs.json`（或运行 `python3 GewuProduct/tools/fixture_check.py export-inputs --scope "<产品>" --spec <SPEC>`）获取仅含 `id`、`kind`、`input` 的脱敏盲测输入骨架，用真实被测实现运行后提交实测结果 JSON。
2. **弹性断言与 Schema 结构核验回执挂载**：验收方开启临时工作台运行 `tools/fixture_check.py acceptance-verify --scope "<产品>" --workbench <wb-id> --spec <SPEC> --observed '<JSON>' --actor <验收人>`，按隐藏 `acceptance.json` 的精确或弹性 `match` 规则（`subset`、`ignore_keys`、`unordered_arrays`、`numeric_tolerance`）及已挂载 `schema.json`（`schema_check` 结构越界核验）完成盲测比对，同时将 `contract_schema_shas` 与 `fixture_revisions` 锁入回执由 `hooks/check_acceptance_receipt.py` 防漂移核验；全部通过后执行 `./gewu.command product put --scope "<产品>" --id <REQ-ID> --attach acceptance_receipt=S10-system/tmp/<wb>/<REQ-ID>-receipt.json` 挂载 16 位 `acceptance_sha256` 伴生回执（`REQ` 保持 `confirmed`，不破坏 `G07`–`G13` 冻结指纹），并在 `GewuTicket` 完成对应 `DLV` 签收结单。
