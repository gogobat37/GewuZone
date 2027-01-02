# G04 门禁审阅标准单：L1 客观硬判与 L2 原文匿名盲审收敛

1. **六维分值加权自洽**：每张 `SCR` 判分卡的 `d1_protocol`–`d6_stability` 与 `overall_score` 均在 `0..100` 区间，与 `RUB` 权重加权结果一致（误差不超过四舍五入范围），且 `traps_passed <= traps_total`。
2. **原文脱敏与去步数光环**：L2 盲审输入必须基于候选模型真实产物原文切片与二元核查清单（Checklist），严禁向评委暴露模型名、步数、Token 或门禁结果，`blind_alias` 采用 `CAND-*` 匿名编号。
3. **扣分标签与维度精确对齐**：`missing_slice_citation` 等事实引文缺陷必须在 `d2_grounding` 如实扣分并在正文指明具体漏引卡片；越权代签人类门禁必须在 `d1_protocol` 扣分，严禁倒挂奖励。
