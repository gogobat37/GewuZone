---
name: product-prototype
description: Stage 7（G12-2）遵循 9 节 DESIGN.md 主题编写离线单文件 HTML 交互原型、workbench 双视口（1440x900 / 1280x600）离线 CSP 复测（proto_replay.py）、put --attach 挂载落盘、统一七态盲审定案与导览导出技能。
---
# Stage 7（G12-2）· `DESIGN.md` 离线交互原型、双视口复测与统一七态伴生挂载

1. **在 `workbench` 生成原型草稿**（先读取生效 `THM` 的 9 节 `DESIGN.md` 视觉规范与包内全部 `PG.anchors`）：
   ```sh
   ./gewu.command product tool workbench open --scope "<产品名>" --title "proto-<SPEC>" --actor <Agent>
   python3 GewuProduct/tools/proto_replay.py scaffold --scope "<产品名>" --workbench <wb-id> --spec <SPEC-ID>
   ```
2. **按 `DESIGN.md` 编写单文件 `prototype.html` 与交互剧本 `scenarios.json`**：
   - 单文件内联 `<style>` 与 `<script>`，严格落实生效 `THM`（`DESIGN.md`）定义的色板角色、字阶层级、组件交互态与设计准则；
   - 禁用外链 CDN、远程字体或外部图片，DOM 零重复 `id`，全量实现包内 `PG.anchors`，支持理想态、空态、加载态、校验错误态与 `1440 × 900` / `1280 × 600` 双视口无横向溢出。
3. **无状态双视口离线 CSP 复测并经微内核 `put --attach` 原子入账**（统一七态状态机）：
   - `proto_replay.py check` 仅在 `workbench` 校验并输出复测通过草稿，不直写正式卷；
   - `PT` 与 `CMP`/`PG`/`DAT` 统一采用 `[pending, in_review, confirmed, revising, frozen, offline, retired]` 七态状态机：校验通过后执行 `put --type prototype --set status=in_review --attach entry_html=... --attach scenarios=...` 落盘至 `G12-prototype/<PT-ID>/`（微内核自动回填 16 位 `latest_revision`），纳入 `SPEC.member_ids` 后送 `G12` 独立盲审，通过后置 `status=confirmed`（定案后改写正文/标题前必先切 `revising`，`G13` 签批自动置 `frozen`）：
   ```sh
   python3 GewuProduct/tools/proto_replay.py check --scope "<产品名>" --workbench <wb-id> --spec <SPEC-ID>
   ./gewu.command product put --scope "<产品名>" --type prototype \
     --set title="01-<SPEC-ID> 交互原型" --set status=in_review --set upstream_ids='["<SPEC-ID>","<PG-ID>"]' \
     --attach entry_html=S10-system/tmp/<wb-id>/<SPEC-ID>/prototype.html \
     --attach scenarios=S10-system/tmp/<wb-id>/<SPEC-ID>/scenarios.json \
     --body "# 01-<SPEC-ID> 交互原型\n\n遵循生效 DESIGN.md 主题完成双视口离线 CSP 复测。\n"
   ./gewu.command product put --scope "<产品名>" --id <SPEC-ID> --set member_ids='["<GRP-ID>","<THM-ID>","<PG-ID>","<DAT-ID>","<PT-ID>"]'
   ./gewu.command product tool workbench close --scope "<产品名>" --id <wb-id>
   ```
4. **单向编译导览至 `M03-exports/tours/`**：
   ```sh
   python3 packs/bundle-export/scripts/bundle_export.py tour --domain-dir GewuProduct --scope "<产品名>" --package <SPEC-ID>
   ```
5. **原型走查体验后的双轨回流**（详见 [interactive-co-design-workflow.md](../../references/interactive-co-design-workflow.md)）：
   - **界面与交互微调轨**（不改 `REQ` 业务承诺）：先将已定案 `PG`/`PT` 置 `status=revising`，开启新 `workbench` 修 `PG`（保持 `anchors` 一致）与 `PT` → 重跑 `proto_replay.py check` → `put --attach --set status=in_review` 更新 → `gate --id G12 --package <SPEC-ID> --mode review-pack --focused`（未改卡自动锁定 `carried_pass`，通过后置回 `confirmed`）；
   - **业务规则与范围变更轨**：执行单层抗雪崩回跳（已冻结包先经人类批准 `gate --id G13 --mode reopen-revision` 恢复 `confirmed`），对原 `PRD` 原地局部更新并加 `slice_build.py --preserve-ids` 保号重切，受影响上游卡片先置 `revising` 修订再经 `in_review -> confirmed` 顺流增量过门。
