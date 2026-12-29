---
doc_type: "usecase"
uc_id: "UC-01-cold-start"
title: "法务合同条款锚点审查、商务消疑与意见书冻结配方"
scenarios: "冷启动审查新签合同或局部复核对方返回的修订条款"
tags: ["冷启动", "合同", "风险条款", "意见书冻结"]
updated: "2026-12-10"
updated_by: "Agent"
---

# UC-01：法务合同条款锚点审查、商务消疑与意见书冻结配方

## 触发信号
新签合同审查或对方返回修订稿需局部复核受影响风险条款时启用。

## 高频损耗与直通对策
| 易踩误区 | 标准直通对策 |
| :--- | :--- |
| 对方仅改违约金条款却导致全案重审 | `RSK` 的 `upstream_ids` 绑定 `CTR-0001#S0004` 局部切片锚点，仅该条款标脏 |
| 风险表格漏写修订/拒绝底线触发断言拦截 | 在 `RSK` 末尾表格显式设置“修订/拒绝方案”列并给出可操作文本 |

## 黄金流水线
1. `status` + `query --brief` → `put` 入库 `CTR` 与 `LAW` → 过 `G1`；
2. `put --batch -` 建立 `RSK` → `--resolve-question` 清零争议 → 过 `G2`；
3. 建 `OPN` 意见书包 → `G3` `review-pack` + `record-review` + `human-signoff` 冻结出包。
