---
name: {{CLI_ALIAS}}-review
description: {{DOMAIN_TITLE}}事项拆解、消疑裁决、G2 盲审与 G3 签批冻结技能。
---
# 分析建模、消疑与基线冻结

1. **批量建卡**：先看 `./gewu {{CLI_ALIAS}} put --type finding --template`，再用 `put --batch - --compact`（支持 `"$alias"` 同事务互引）一次性落盘分析卡，精确绑定 `SRC#Sxxxx` 锚点。
2. **挂疑与消疑**：遇歧义写入 `open_questions`；定案后调用 `put --id <ID> --resolve-question 0 --answer "..." --by <决定人>` 归档外置 `DEC`。
3. **G2 / G3 闭环**：过 G2 确认全部事项后，建立 `deliverable` 交付包并通过 `G3` `review-pack` → `record-review` → `human-signoff` 完成基线冻结出包。
