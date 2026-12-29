---
doc_type: "usecase"
uc_id: "UC-01-cold-start"
title: "冷启动分诊、局部锚点防雪崩与聚焦盲审黄金流水线"
scenarios: "冷启动接手新实例、原件局部修订防雪崩与多轮聚焦盲审"
tags: ["冷启动", "局部锚点", "批处理", "聚焦盲审"]
updated: "2026-12-10"
updated_by: "Agent"
---

# UC-01：冷启动分诊、局部锚点防雪崩与聚焦盲审黄金流水线

## 触发信号
接手新实例或增量修订原件某一条款时启用。

## 高频损耗与直通对策
| 易踩误区 | 标准直通对策 |
| :--- | :--- |
| 整卡引用长文导致改一处全盘标脏 | `upstream_ids` 与双链精确写到切片锚点（如 `SRC-0001#S0002`） |
| 逐张建卡引发多次往返 | 使用 `put --batch - --compact` 配合 `"$alias"` 单次原子提交 |
| 次轮盲审重审全部未改卡 | 传 `gate --id G2 --mode review-pack --focused` 自动锁定 `carried_pass` |

## 黄金流水线
1. `./gewu.command {{CLI_ALIAS}} status` + `query --brief` 核清存量与约束；
2. `put --batch -` 建源卡与分析卡；
3. `gate --mode review-pack --focused` → 独立盲审 `record-review` → `G3` `human-signoff` 冻结。
