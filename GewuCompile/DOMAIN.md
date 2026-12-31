---
schema_version: "gewu.kernel/v3"
domain_id: "GewuCompile"
cli_alias: "semc"
title: "格物神经符号语义编译工作舱"
story_summary: "一单编译一独立作用域（默认 YYMM-8hex 或显式 CMP-YYMM-8hex）：依次经 C00-dropzone 原料投递 → C01-specs 立约与文风目标包 → C02-evidence 只读证据切片（S10-system/slices）→ C03-claims 强类型论断图与 CSP 根因核验 → C04-ir 推理骨架锁定与十秒前提拍板 → C05-emits 多目标成品发射与 M03-exports 纯净导出。"
workflow_topology: "stage_gate"
default_authority: "interactive"
domain_tier: "assisted"
uses_packs: ["fmt-convert", "url-harvest", "source-slice", "bundle-export", "semantic-probe"]
peer_domains: ["research", "ticket"]
---
# GewuCompile · 格物神经符号语义编译工作舱

## 1. 领域定位与三级编译档位（`O0` / `O1` / `O2`）

本域面向低容错率技术方案、深度方法论随笔、深研成果一源多投与长周期活文档维护，将高熵长文生成拆解为「前端立约与切片 → 中端强类型 `IR` 骨架与神经符号核验 → 人类十秒前提拍板 → 后端多文风渲染导出」的确定性流水线：

- **`O0` 直通清洗档**：跳过 `C03-claims` 与 `C04-ir`，由 `C01-specs` 直接驱动 `C05-emits` 成文并执行中英双语散文去套话与节奏方差核验，适用于轻量纪要与短同步文档。
- **`O1` 符号骨架档**（默认主力）：主模型自由思考后经 `tools/ir_ingest.py`（Lite-SAP 防强转守卫）写入 `C03-claims`，由 `rules.star` 与 `hooks/dag_grounding_check.py` 完成无环拓扑、切片归一化子串及 CSP 根因前沿核验，锁定 `C04-ir` 后发射至 `C05-emits` 与 `M03-exports/`。
- **`O2` 神经符号严苛档**：在 `O1` 基础上经 `pack-probes` 组装物理脱敏微批次分片，交异构只读探针并发核验相邻原文蕴含与隐含前提；连续两轮未决节点熔断降级为 `ASSUMPTION` 呈交人类拍板（归档 `S10-system/decisions/DEC-*.md`），成文后再经反向事实提取比对定版。

```mermaid
flowchart LR
    G01["G01 规格与语料切片 (C01+C02)"] --> G02["G02 符号拓扑与摘录硬门 (C03)"]
    G02 --> G03["G03 分片探针与骨架锁定 (C04)"]
    G03 --> G04["G04 多目标发射与导出 (C05 -> M03)"]
```

## 2. 专属数据卷拓扑与单源契约索引

- `C00-dropzone/`：双槽位原料暂存区（`evidence/` 与 `profiles/`），入库即移走。
- `C01-specs/` 至 `C05-emits/`：编译作业单（`JOB-*`）、文风目标包（`PRF-*`）、只读证据源（`SRC-*`）、原子论断卡（`CLM-*`）、锁定骨架（`IR-*`）、配图卡（`FIG-*`）与成品包（`EMT-*`，`role: package`）。
- `M01-decision/`、`M02-workbench/`、`M03-exports/` 与 `S10-system/`：主理人手写批注区、工作台草稿区、纯净成品导出区及微内核系统底座（含 `S10-system/slices/` 伴生语义切片库）。
- `blueprint.yaml`：单源编译生成 `schema/{layout,meta,lifecycle,gates}.yaml` 与 `schema/rules.star`。
