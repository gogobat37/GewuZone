---
name: forge-companion
description: GewuForge 伴游实操录制（start / record / status / answer）与声明式业务域自动凝结（synthesize / --evolve）技能，通过带跑真实业务直接合成零代码域与黄金试车基准。
---
# 伴游实操录制与声明式业务域凝结（forge companion）

当用户希望免写、免改抽象设计方案，直接拿 `1~2` 单真实业务带着 Agent 实操一遍并自动生成新业务域（或为存量域录制新增业务支线）时启用本技能（详见 `GewuForge/references/kernel-10-companion-workflow-recording-and-synthesis.md`）。

## 1. 伴游带跑与语义信号录制纪律

1. **开启伴游集与草稿台**：先调用 `./gewu.command forge companion start --target <GewuDomain> --alias <alias> --title "<域名称>" [--episode EP-01 --branch standard]`，在 `90-system/companion/` 初始化事件账本与 `wb-companion-EP-01` 工作台。
2. **实物即契约**（边干活边记 4 类核心信号）：在协助用户处理真实业务单的过程中，严禁只聊天不记账，每步关键交互即时调用 `forge companion record`（或 `--batch -`）原子落盘：
   - **原始投喂**（`--kind input`）：记录 `--modalities pdf,xlsx,url` 与 `--source-file`，供合成器自动匹配 `uses_packs`；
   - **停顿拍板点**（`--kind checkpoint`）：用户在某环节要求人工过目或分支选择时记录 `--stage` 与 `--signoff`，自动映射为门禁节点；
   - **纠偏负约束**（`--kind correction`）：用户指出缺漏或错误时记录 `--object-hint`、`--rule-kind`、`--must-contain`、`--forbid-words` 与 `--fields`，自动编译为 `schema/rules.star` 纯函数断言与门禁评分红线；
   - **签收黄金实物**（`--kind artifact`）：用户认可阶段清单或终稿交付物时通过 `--accepted --body-file -` 快照留存真实章节与字段骨架（遇现有共享包无法覆盖的专用计算可记 `--kind capability_gap`）。
3. **消歧拍板与一键凝结试车**：录制完成后先调 `status`（或 `synthesize --prepare-questions`）；若有待决分歧，仅向用户呈现最多 `5` 道 `A..E` 单选题并通过 `answer` 回写，随后执行 `synthesize --trial full`（存量域新支线加 `--evolve`）一键产出沙盘与黄金正反例重放报告。

## 2. 标准命令序列

```sh
./gewu.command forge companion start --target GewuAudit --alias audit --title "采购合规审计域" --episode EP-01
./gewu.command forge companion record --target GewuAudit --kind input --modalities pdf,xlsx --summary "投喂主合同与报价表"
./gewu.command forge companion record --target GewuAudit --kind correction --object-hint audit_finding --must-contain "## 整改底线" --forbid-words "待定,TBD" --fields "risk_level" --summary "必须含整改底线且禁留待定词"
./gewu.command forge companion record --target GewuAudit --kind artifact --object-hint audit_report --role package --accepted --title "采购审计报告" --body-file -
./gewu.command forge companion status --target GewuAudit
./gewu.command forge companion answer --target GewuAudit --question-id Q-01 --choice A
./gewu.command forge companion synthesize --target GewuAudit --trial full
```
