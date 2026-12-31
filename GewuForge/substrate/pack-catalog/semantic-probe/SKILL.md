---
name: semantic-probe
description: 跨工作舱共享的神经符号切片子串核验、CSP 最上游根因归责、3 行物理剥离微探针分片与大语料防注意力稀释采矿技能包。
---
# 神经符号切片子串核验与 3 行物理剥离微探针（`packs/semantic-probe`）

本技能包为 `GewuCompile`、`GewuResearch` 与 `GewuProduct` 等工作舱提供统一的**代码算子预筛 + 3 行物理剥离微探针 + 大语料渐进防稀释**底座，仅允许向 `<system_dir>/tmp/wb-*` 工作台输出脱敏探针分片。

## 1. 标准调用命令

1. **切片 `92%` 归一化子串核验与 CSP 最上游根因归责**（只读，`0 Token`）：
   - `python3 packs/semantic-probe/scripts/semantic_probe.py verify-grounding --domain-dir <WorkPod> --scope <Scope> [--cards-dir C03-claims|G05-atoms|G07-requirement]`
   - 自动扫描 `S10-system/slices`、`G03-slices` 或 `21-slices`，执行无环拓扑检测、原文摘录 `92%` 归一化子串匹配，并仅输出无脏祖先的最上游根因卡 `blame_ids`。
2. **组装 `3` 行物理剥离微探针分片**（剃除全文宏观叙事滤镜，盲审开销降约一个数量级）：
   - `python3 packs/semantic-probe/scripts/semantic_probe.py pack-probes --domain-dir <WorkPod> --scope <Scope> --workbench <wb-xxxx> --review-pack-file <rp.json> [--axiom-header "<领域公理基线>"] [--window 3]`
   - 为客观事实或不可逆硬业务规则提取命中点上下各 `3` 行原文窗口及已归档 `DEC-*.md` 裁决，供独立签到的只读 `reviewer Subagent` 单轮核验局部蕴含与越权脑补。
3. **大语料防注意力稀释分级采矿规划**（只读，切片总数 `> 30` 时强制前置调用）：
   - `python3 packs/semantic-probe/scripts/semantic_probe.py mine-plan --domain-dir <WorkPod> --scope <Scope> [--threshold 30] [--batch-size 12]`
   - `31..150` 片引导调用 `slice_query.py project-toc --compact` 按维度靶向点读；`150+` 片输出微批次清单派只读采矿子智能体分治提取候选事实，主智能体零原文接触合拢骨架。

## 2. 极简输入二八分流纪律

- 可逆常规体验细节显式标注 `[惯例默认]`（或 `PREMISE`）后由微探针直接放行；涉及计费、权限、物理删除等不可逆红线严禁私自写死，须打包「`A`：推荐行业惯例套餐 / `B`：保守风控套餐」归档 `DEC-*.md` 后放行。
