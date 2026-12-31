---
schema_version: "gewu.kernel/v3"
domain_id: "GewuForge"
cli_alias: "forge"
title: "格物微内核造舱母机与包管理工作舱"
workflow_topology: "stage_gate"
default_authority: "interactive"
peer_domains:
  - "GewuAudit"
---
# GewuForge · 格物微内核造舱母机与包管理工作舱

## 1. 领域定位与方法论

`GewuForge` 负责伴游实操录制造域（`companion`）、业务域与 `GewuSpace` 空间控制面契约草拟与命名防混淆核验（`draft`）、沙盘隔离环境挂载试车与自动/指令问题记录及拆除（`trial`）、机器出厂量化认证（`certify`）、真实事故反推 GDB 双轨基准评测（`benchmark`）、轨迹与审计反馈归因优化（`optimize`）、净室打包发布（`publish`）、单域技能晋升（`promote-pack`）、存量域微内核与 `GewuSpace` 控制面原子升级（`upgrade-substrate`）以及全空间防旁路合规安全审计（`audit`），将驱动母机运行的 `GewuForge/runtime/`、`workshop/` 与面向新域配发的 `GewuForge/substrate/`（含单层微内核 `kernel/`、盒外工具库 `tool-catalog/`、官方共享技能包库 `pack-catalog/`、通用技能库 `skill-catalog/` 与起步模板 `seed-templates/`）物理隔离。

母机在 `volumes/GewuForge-data/<YYMM>-<8hex>/` 为每个造域项目维护独立的时间序对象工程卷（支持无预命名零门槛探索、定版前自由更名、归档放弃以及 `ops --mode init-scope / list-scopes / update-scope / archive-scope / delete-scope` 一等对象增删查，并与 `GewuAudit` 专项安全审计域解耦协作），内部按讨论收敛、特性议案、隔离试车沙盘、净室定版与压缩包分发的顺序演进，并强制对生成文档执行 `md_style.py` 排版归一化与去套话校验。

```mermaid
flowchart LR
    G01["G01-discussion 讨论对齐（轻门）"] --> G02["G02-mof 契约草拟（盲审）"]
    G02 --> G03["G03-sandbox 沙盘试车（机器门）"]
    G03 --> G04["G04-releases 签批定版（重门）"]
    G04 --> G05["G05-publish 净室发布（轻门）"]
```

## 2. 开放机器词典索引

- `schema/layout.yaml`：按 `<YYMM>-<8hex>` 时间序短码对象隔离的造域工程卷目录边界（`scope_id_mode: "yymm_time_hash"`、`G01-discussion` 至 `G05-publish`、`M01-decision` / `M02-workbench` 与 `S10-system`）。
- `schema/meta.yaml`：`discussion` 与 `mof` 卡片的 `uid_ordered` 编号解耦、字段白名单与试车量化不变量。
- `schema/gates.yaml`：5 级轻重分层门禁（`G01` 轻门讨论对齐、`G02` 契约静态防膨胀与盲审、`G03` 隔离沙盘自动化量化认证、`G04` 人类签批定版冻结、`G05` 净室压缩包发布轻门；新业务域亦可按需配备 `schema/rules.star` 编写微内核进程内 `starlark_lite` 纯函数规则，详见 `references/kernel-09-starlark-lite-rules-engine.md`）。
