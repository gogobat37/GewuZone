---
doc_type: "usecase"
uc_id: "UC-02-methodology-self-bootstrapping"
title: "以通用深研母方法自举演化新专业报告方法论"
status: "verified"
bound_firmware_sha16: "cb339501b40dec2e"
bound_substrate_version: "3.0.0"
last_verified_at: "2026-12-26"
scenarios: "在 GewuResearch 中用 general_research 母框架深研并去仪式化提纯新方法论，按 ART- 交付包独立闭环过 G4 并导出报告"
tags: ["方法论自举", "新增研报框架", "去仪式化剪枝", "autonomous_deliberation", "general_research"]
updated: "2026-12-15"
updated_by: "Agent"
---
# UC-02 · 以通用深研母方法自举演化新专业报告方法论

## 1. 适用场景

当团队需要新增一套专业分析或工程设计方法论（如威胁建模 STRIDE、技术决策 ADR 等），使用 `GewuResearch` 端到端走完 `G1 -> G4` 全流程提纯该方法论。因跨越 `4` 道门禁（`>= 3`），属长任务，须配合 `GewuTicket` `PROC` 工单与两次数据卷 Git 提交推进。

## 2. 标准自举闭环步骤

1. **建 `PROC` 工单并提交起始数据卷 Git 基线**：
   - 执行 `./gewu.command ticket put --scope WS-0001 --type proc_ticket --set "title=2612-方法论自举：STRIDE 去仪式化提纯" ...` 认领开单；
   - 执行 `./gewu.command research tool volume_git commit -m "research: start 2612-方法论自举 baseline"`。
2. **去仪式化蒸馏 `22-atomics` 与编织 `23-moc`**（`G1 -> G3`）：
   - 采集一手标准文献入 `50-projects/2612-方法论自举/20-library/` 并通过 `packs/source-slice --render-md` 挂载 `slices_dir` 至 `40-memory/21-slices/`；
   - 剥离面向人类跨部门签字与凑数交叉表的行政噪音，将防幻觉的排他主权、因果锚点与反例边界提炼为 `ATM-` 原子卡（声明 `source_citations: ["SRC-xxxx#S0001"]`），用 `graph_search.py unlinked` 聚类后编织自然别名双链 `MOC-` 综述。
3. **合成 `30-artifacts` 交付包并按包闭环结单**（`G4`）：
   - 经 `research put --type artifact` 生成 `ART-` 交付包（`report_framework: autonomous_deliberation` 或 `general_research`，关联 `member_ids` 与 `source_citations`）；
   - 执行 `./gewu.command research gate --scope default --id G4 --package <ART-ID> --mode review-pack --focused`，由主 Agent 按 Rubric 以 `self_checklist` 提交本卡专属核验依据；仅在用户明确要求时另做独立复核；
   - 按需执行 `python3 packs/bundle-export/scripts/bundle_export.py report --domain-dir GewuResearch --scope default --ids <ART-ID>` 导出离线报告，再执行 `volume_git.py commit` 并将 `PROC` 工单置为 `done`。
