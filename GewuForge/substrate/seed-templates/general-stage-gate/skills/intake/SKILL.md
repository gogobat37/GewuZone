---
name: {{CLI_ALIAS}}-intake
description: {{DOMAIN_TITLE}}冷启动分诊、原件入库与 G1 完整性核验技能。
---
# 来源入库与存量分诊

1. **先查后写**：执行 `./gewu {{CLI_ALIAS}} status --scope <Scope>` 与 `./gewu {{CLI_ALIAS}} query --scope <Scope> --brief "<需求/材料摘要>"`，确认存量卡片与活跃 `POL` 约束。
2. **原件转译入库**：投递区有原件时先在草稿台调用 `./gewu.command {{CLI_ALIAS}} tool doc2md` 提取文本与配图，再调用 `./gewu {{CLI_ALIAS}} put --scope <Scope> --type source_doc --asset <配图路径> --body-file -` 入库；口述或纯文本直接用 `put --type source_doc --body-file -` 建卡，保留 `#S0001` 切片标题。
3. **G1 过门**：核销待识图资产后，依次执行 `gate --id G1 --mode check` → `review-pack --focused` → 盲审后 `record-review --payload -`。
