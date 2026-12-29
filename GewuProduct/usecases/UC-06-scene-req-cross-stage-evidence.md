---
doc_type: "usecase"
uc_id: "UC-06-scene-req-cross-stage-evidence"
title: "跨阶段取证、DAT 双套盲测与研发交接闭环路书"
status: "verified"
bound_firmware_sha16: "cb339501b40dec2e"
bound_substrate_version: "3.0.0"
last_verified_at: "2026-12-28"
scenarios: "SCN/REQ 引用策略级共享条款、演练卷隔离实验、DAT 双套模拟数据盲测与自包含研发交接包"
tags: ["跨阶段取证", "演练隔离", "双套样例", "研发交接", "盲测"]
updated: "2026-12-28"
updated_by: "Agent"
---
# UC-06：跨阶段取证、DAT 双套盲测与研发交接闭环路书

## 1. 适用场景与触发信号

- `SCN`/`REQ` 引用全局口径或跨章节共享异常规则，需避免跨阶段溯源断层。
- 需对复杂规则 `DAT` 建立开发/验收双套隔离测试集，在 `G13` 冻结后向研发交付自包含规格包并完成盲测验收。
- 需要做破坏性边界实验或门禁演练，同时保护正式产品卷不被污染。

## 2. 高频损耗与直通对策

| 损耗点 | 常见误区 | 直通做法 |
| :--- | :--- | :--- |
| 跨阶段共享规则断链 | 全局口径只挂在 `STG`，下游 `SCN`/`REQ` 漏引导致审阅缺依据 | `SCN`/`REQ` 的 `upstream_ids` 同时引用 `STG` 与具体 `PRD#Sxxxx` 切片，确保图谱溯源完整 |
| 对正式卷做边界实验造成脏数据 | 在正式产品作用域里试建探针卡或测试争议 | 所有实验与演练传 `--rehearsal <演练名>` 在 `S10-system/tmp/` 隔离演练卷执行，绝不污染正式卷 |
| 开发与验收样例雷同或泄露答案给研发 | 把 `acceptance.json` 塞进研发交接包导致“照答案写死” | 用 `tools/fixture_check.py validate` 强校验两套输入不雷同且含反例，经 `put --attach dev_fixture=... --attach acc_fixture=...` 挂载；`packs/bundle-export/scripts/bundle_export.py bundle` 自动过滤 `hidden_from_export: true` 的 `acc_fixture` |
| 研发交付偏离规格仍草率结单 | 仅凭口头汇报认定 `REQ` 已通过验收 | 运行 `tools/fixture_check.py acceptance-verify` 对齐隐藏验收集生成工作台回执，经 `put --id <REQ> --attach acceptance_receipt=...` 回填 16 位 `acceptance_sha256` 再结 `DLV` |

## 3. 最短执行流水线与验收锚点

1. `python3 GewuProduct/tools/fixture_check.py validate --scope "<产品名>" --workbench <wb-id> --id <DAT> --development <dev.json> --acceptance <acc.json>` → `./gewu.command product put --scope "<产品名>" --id <DAT> --attach dev_fixture=... --attach acc_fixture=...`
2. `G13` 冻结后执行 `python3 packs/bundle-export/scripts/bundle_export.py bundle --domain-dir GewuProduct --scope "<产品名>" --package <SPEC>` 并在 `GewuTicket` 派发 `DLV`。
3. 研发交付后执行 `python3 GewuProduct/tools/fixture_check.py acceptance-verify --scope "<产品名>" --workbench <wb-id> --spec <SPEC> --observed '<json>'`，再将生成的回执经 `put --id <REQ> --attach acceptance_receipt=...` 挂载验签并完成 `DLV` 结单。
