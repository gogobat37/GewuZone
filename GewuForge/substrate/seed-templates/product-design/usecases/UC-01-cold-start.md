---
doc_type: "usecase"
uc_id: "UC-01-cold-start"
title: "产品八阶精简闭环、页面唯一锚点与冻结规格增量返修"
scenarios: "冷启动新建产品规格、页面原型锚点校验与冻结 SPEC 增量返修"
tags: ["冷启动", "产品", "原型锚点", "解冻返修"]
updated: "2026-12-10"
updated_by: "Agent"
---

# UC-01：产品八阶精简闭环、页面唯一锚点与冻结规格增量返修

## 触发信号
新建产品规格或需对已冻结 `SPEC` 做增量变更时启用。

## 高频损耗与直通对策
| 易踩误区 | 标准直通对策 |
| :--- | :--- |
| 直接修改已冻结的 `PG/DAT` 报错 `E_CARD_FROZEN` | 先调用 `gate --id G8 --package SPEC-xxxx --mode reopen-revision --note "..."` 受控解冻 |
| `G7` 原型实测报锚点缺失 | 确保 `PG.anchors` 中的每个锚点均在 `PT` HTML 中存在同名 `id="..."` 或 `data-anchor="..."` |
