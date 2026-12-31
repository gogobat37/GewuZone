---
name: bundle-export
description: 单向只读交付导出技能包（研发自包含交接归档目录与 Zip、可执行契约 Schema、主题 Design Tokens 派生、基线增量 CHANGELOG、脱敏盲测输入骨架、路由×角色×锚点矩阵、跨层三视角规格书与离线抽屉原型导览，单向写 60-exports/）。
---
# 单向只读交付包与自包含规格归档导出（`packs/bundle-export`）

本技能包为**单向派生导出**（`io_mode: export_only`）算子：只读扫描正式卡片与冻结 `manifest.json`，所有产物一律通过 `tool_sdk.atomic_write_sandbox` 写入 `60-exports/`，严禁反向改写正式数据卷。

## 1. 标准调用命令

1. **研发自包含交接归档包**（核验冻结基线哈希锁、剔除 `hidden_from_export: true` 答案槽位，物理打包卡片、`README-HANDOFF.md`、基于 `SPEC.baseline_pack` 的跨版增量 `CHANGELOG.md`、`DESIGN.md`、挂载或自动派生的 `design/tokens.css` 与 `tokens.json`、`contracts/schemas/<DAT>.schema.json`、`contracts/error-codes.json`、`contracts/route-role-anchor-matrix.json`、`prototype.html`、`scenarios.json`、`development.json`、脱敏 `acceptance-inputs.json`、被引用切片与离线导览至 `<SPEC>-handoff-archive.zip`）：
   - 正式冻结交接：`python3 packs/bundle-export/scripts/bundle_export.py bundle --domain-dir <Domain> --scope <Scope> --package <SPEC-xxxx> --require-frozen`
   - 草稿预览导出：`bundle_export.py bundle --domain-dir <Domain> --scope <Scope> --package <SPEC-xxxx> [--no-archive]`
2. **跨层串联三视角规格书与研究报告 A4 导出**（支持 GFM 表格渲染，串联 `SPEC/THM/CMP/PG/DAT/REQ/SCN`）：
   - 产品三视角规格书：`bundle_export.py spec-doc --domain-dir <Domain> --scope <Scope> [--packages SPEC-1,SPEC-2] [--view requirement|scenario|page] [--label v1]`
   - 深研交付物报告：`bundle_export.py report --domain-dir <Domain> --scope <Scope> [--ids ART-1] [--topic <话题>] [--no-appendix]`
   - 语义编译纯净稿件导出：`bundle_export.py emit --domain-dir GewuCompile --scope <Scope> [--package EMT-1] [--no-provenance] [--label v1]`（输出脱敏双链后的纯净 Markdown、A4 HTML、伴生配图与可选编译溯源附录至 `M03-exports/`）
3. **带离线卡片抽屉的原型导览编译与快照备份**：
   - 原型导览：`bundle_export.py tour --domain-dir <Domain> --scope <Scope> [--package SPEC-xxxx]`（单文件内嵌 4 视角聚光灯播放器与离线卡片正文弹窗，兼保留 Obsidian 跳转链接）
   - 导出列表与备份：`bundle_export.py list | backup | verify-backup --domain-dir <Domain> --scope <Scope> ...`
