---
doc_type: "usecase"
uc_id: "UC-05-batch-and-focused-review"
title: "原子批量建卡、聚焦盲审收口与规格门禁直通路书"
status: "verified"
bound_firmware_sha16: "cb339501b40dec2e"
bound_substrate_version: "3.0.0"
last_verified_at: "2026-12-28"
scenarios: "批量创建 SCN/REQ/PG/DAT 卡片、使用 $alias 互引、多轮聚焦盲审防球门漂移、G08-G13 规格一次过门"
tags: ["批处理", "聚焦盲审", "carried_pass", "G08", "G12", "G13"]
updated: "2026-12-28"
updated_by: "Agent"
---
# UC-05：原子批量建卡、聚焦盲审收口与规格门禁直通路书

## 1. 适用场景与触发信号

- 一次需创建或更新多张关联的 `STG`、`SCN`、`REQ`、`GRP`、`PG`、`DAT`、`SPEC` 卡片，希望单次原子落盘减少往返。
- `G05..G13` 盲审进入第 2 轮，希望仅复核返修卡、锁定未变已过卡防止球门漂移。

## 2. 高频损耗与直通对策

| 损耗点 | 常见误区 | 直通做法 |
| :--- | :--- | :--- |
| 逐张建卡反复查号拼引用 | 一批 6 张卡调 12 次命令，容易写错编号 | 用 `put --scope <Scope> --batch - --compact` 配合 `"alias": "$req1"` 与 `"upstream_ids": ["$scn1#S0001"]` 单次原子提交并获取 `alias_map` |
| 策略正文裸写示例双链触发断链 | 写 `[[PG-xxxx#锚点]]` 示范格式导致断链检查失败 | 格式示例双链一律用反引号包裹（如 `` `[[PG-xxxx#锚点]]` ``） |
| 次轮盲审重审全部未改卡导致发散 | 第 2 轮重新全文送审，审阅者对已通过卡挑新毛病 | 次轮调用 `gate --id <Gxx> --mode review-pack --focused`，已过未变卡自动锁定 `carried_pass`，满 3 轮未收口自动升级人类裁决 |
| 免画原型 `direct` 在 `G12` 被拒 | 漏写规范 `delivery_reason` 或漏置 `direct_challenge_status=pass` | 先确认属于「画不出来：」「用户明确不用画：」或「形态契约直交：」，经独立盲审挑战后置 `direct_challenge_status=pass` 再过 `G12` |
| `SPEC` 正文手写动态成员清单致 G12 后被迫重审 | 在 `SPEC` 正文写「页面与契约将在后续补入」，补齐成员后若改正文会改变 `body_sha256` 触发连锁重审 | `SPEC` 正文仅写稳定的交付范围、变更清单与边界，成员清单统一以 `frontmatter.member_ids` 及交接导出自动汇总表为准 |
| G07/G13 盲审后 Agent 试跑 `--by User` 撞墙 | 把文档示例中的 `human-signoff --by User` 当作 Agent 连续命令直接执行触发 `E_ACTOR_SPOOF_BLOCKED` | 严守人类签批边界：严格模式下 Agent 进入 `AWAITING_HUMAN_SIGNOFF` 后直接输出带 `--expected-sha <pack_digest>` 的签批命令停手等待，绝不尝试代签 |

## 3. 最短执行流水线与验收锚点

1. `cat batch.json | ./gewu.command product put --scope <Scope> --batch - --compact`
2. 首轮 `gate --id <Gxx> --mode review-pack` → 独立只读审阅 `record-review` → 若有返修卡修订后次轮用 `review-pack --focused` 收口。
3. 验收锚点：`G07` 与 `G13` 取得人类 `human-signoff` 签批；全门禁盲审收敛 `<= 2` 轮。
