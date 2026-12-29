# G12 门禁审阅标准单：规格骨架、认知权限核验与直交数据规则实测（direct）

1. **G12-1 骨架完备、建模卡提审/定案状态与工程非功能边界清晰**：包内 `DAT`/`PG`/`CMP` 已从 `pending`/`revising` 置为 `in_review` 提审（盲审通过后置 `confirmed` 定案），`SPEC` 骨架无留空或「待补充」，`direct_challenge_status: pass` 且 `direct_challenge_sha256` 未因正文变更失效；包内每条 `REQ` 均由实质 `DAT` 或非 GUI 接口面 `PG` 承接；硬约束字段（鉴权隔离、状态守卫、计费精度、幂等并发、数据迁移与灰度回滚，不适用项须写 `N/A：原因`）严格忠于上游 `REQ`/`REF`/`DEC`，零私自编造不可逆规则，可逆默认项显式标 `[推断：...]` 并在 `G13` 前去噪。
2. **DAT 锚定、REF 继承与拒绝反例表**：包内全部 `DAT` 结构清晰易读（`> [!abstract]` 摘要 + 字段/状态守卫分条或分表 + 非功能边界 + 末表拒绝反例与错误码口径），锚定有效 `REQ` 或活跃 `REF`、零「待补充」（支持多 Subagent `--partial` 并行复核）。
3. **G12-2 可执行 Schema、双套模拟数据与弹性断言校验通过**：`rule`/`contract`/`entity` 型 `DAT` 已通过 `tools/fixture_check.py validate [--schema <schema.json>]` 校验互不雷同的 `development` 与隐藏 `acceptance` 双套样例（含反例与 Schema 字段/必填/枚举一致性，可按需配置 `subset`/`ignore_keys`/`unordered_arrays`/`numeric_tolerance`/`schema_check`），并经 `put [--attach contract_schema=...] --attach dev_fixture=... --attach acc_fixture=...` 正式挂载入账。
