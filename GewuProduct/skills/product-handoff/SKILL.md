---
name: product-handoff
description: Stage 8（G13 / G13a / G13b）调用 packs/bundle-export 导出含可执行 Schema、Design Tokens 与 baseline_pack 增量 CHANGELOG 的自包含交接归档包、GewuTicket DLV 协同及契约反漂移盲测结单技能。
---
# Stage 8 · 自包含研发交接归档（含 Schema / Tokens / CHANGELOG）、DLV 协同与盲测结单（G13 / G13a / G13b）

1. **生成自包含研发交接归档包、脱敏输入骨架与跨层三视角规格书**（单向输出至 `M03-exports/`，强校验冻结基线，严禁泄露 `acceptance.json` 答案，物理打包卡片、`README-HANDOFF.md`、基于 `SPEC.baseline_pack` 的卡片/DOM 锚点/Schema 字段级增量 `CHANGELOG.md`、`DESIGN.md`、`design/tokens.css` 与 `tokens.json`、`contracts/schemas/*.schema.json`、`contracts/error-codes.json`、`contracts/route-role-anchor-matrix.json`、`prototype.html`、`scenarios.json`、`development.json`、脱敏 `acceptance-inputs.json`、被引用切片与离线抽屉导览至 `<SPEC>-handoff-archive.zip`）：
   ```sh
   python3 packs/bundle-export/scripts/bundle_export.py bundle --domain-dir GewuProduct --scope "<产品名>" --package <SPEC-ID> --require-frozen
   python3 GewuProduct/tools/fixture_check.py export-inputs --scope "<产品名>" --spec <SPEC-ID>
   python3 packs/bundle-export/scripts/bundle_export.py spec-doc --domain-dir GewuProduct --scope "<产品名>" --packages <SPEC-ID> --view scenario|requirement|page
   ```
2. **G13a `GewuTicket` `DLV` 双域四步结构化派单、签收与退回回跳**：
   - **Step 1 开立结构化 `dlv_ticket`**：在 `GewuTicket` 开立 `dlv_ticket`（传 `--set member_ids=[]` 并写入 `source_domain="GewuProduct"`、`source_scope="<产品名>"`、`package_id="<SPEC-ID>"`、`pack_digest`、`bundle_sha16`、`archive_sha16` 与 `bundle_path="vol://GewuProduct/<产品名>/M03-exports/<SPEC-ID>-handoff-archive.zip"`，正文含覆盖全包 `REQ` 的交付验收明细表）：
     ```sh
     ./gewu.command ticket put --type dlv_ticket \
       --set title="<产品名> `<SPEC-ID>` 研发交接包" --set request_key="dlv-<产品名>-`<SPEC-ID>`-`<pack_digest>`" \
       --set member_ids=[] --set source_domain="GewuProduct" --set source_scope="<产品名>" --set package_id="`<SPEC-ID>`" \
       --set pack_digest="`<pack_digest>`" --set bundle_sha16="`<bundle_sha16>`" --set archive_sha16="`<archive_sha16>`" \
       --set bundle_path="vol://GewuProduct/<产品名>/M03-exports/`<SPEC-ID>`-handoff-archive.zip" --body-file -
     ```
   - **Step 2 双域关联收口**（保持已冻结 `SPEC` 基线零篡改与 `REQ` `status=confirmed`）：直接对未锁定的包内 `confirmed` `REQ` 绑定交付单号（微内核保持 `G01`–`G13` 全绿零漂移）：
     ```sh
     ./gewu.command product put --scope "<产品名>" --id `<REQ-ID>` --set ticket_id="`<DLV-ID>`"
     ```
   - **Step 3–4 签收或退回受控回跳**：研发核验 `archive_sha16` 与契约一致并盲测通过后签收 `DLV` `status=done`；若发现上游规格冲突将 `DLV` 退回 `status=returned`，产品侧经人类授权执行 `gate --id G13 --package <SPEC-ID> --mode reopen-revision --by User --note "..."` 解冻（包内 `CMP`/`PG`/`DAT`/`PT` 自动恢复 `confirmed`，改文前切 `revising`），登记 `put --id <SPEC-ID> --set change_ticket="<DLV-ID>" --set 'dev_tasks=["<DLV-ID>"]' --set baseline_pack="<原pack_digest>"`，按单层有界回跳（`slice_query.py impact`、`max_backjump_depth = 1`、同源 `<= 2` 次防环、`--preserve-ids`、`--touch-fresh`、`review-pack --focused`）重签 `G13` 后重导含 `CHANGELOG.md` 的归档包并刷新 `DLV` 最新指纹。
3. **G13b 隐藏验收集弹性与 Schema 结构盲测回执挂载**（支持 `subset`、`ignore_keys`、`unordered_arrays`、`numeric_tolerance`、`schema_check`，由 `hooks/check_acceptance_receipt.py` 防样例与 Schema 漂移）：
   ```sh
   ./gewu.command product tool workbench open --scope "<产品名>" --title "acc-<SPEC>" --actor <验收人>
   python3 GewuProduct/tools/fixture_check.py acceptance-verify --scope "<产品名>" --workbench <wb-id> --spec <SPEC-ID> --observed '{"DAT-xxxx":"S10-system/tmp/<wb-id>/obs.json"}' --actor <验收人>
   ./gewu.command product put --scope "<产品名>" --id <REQ-ID> --attach acceptance_receipt=S10-system/tmp/<wb-id>/<REQ-ID>-receipt.json --actor <验收人>
   ./gewu.command product tool workbench close --scope "<产品名>" --id <wb-id>
   ```
