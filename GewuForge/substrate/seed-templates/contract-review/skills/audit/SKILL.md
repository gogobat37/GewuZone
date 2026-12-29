---
name: {{CLI_ALIAS}}-audit
description: 合同风险条款拆解、消疑拍板与审查意见书 G3 签批冻结技能。
---
# 风险条款审查与意见书冻结

1. **批量拆解风险**：用 `put --batch -` 批量创建 `risk_clause`，`upstream_ids` 绑定 `CTR-xxxx#Sxxxx`，正文表格写明修订/拒绝底线并配 Mermaid 图。
2. **消疑定案**：商务待决项先挂 `open_questions`，拍板后执行 `put --id RSK-xxxx --resolve-question 0 --answer "..." --by <法务负责人>`。
3. **意见书冻结**：过 G2 后创建 `review_opinion` 包，执行 `G3` `review-pack` → `record-review` → `human-signoff` 冻结交付。
