# G03 门禁审阅标准单：隔离沙箱试跑执行与轨迹入账

1. **真实模型绑定与同源审阅**：每张 `RUN` 卡均在独立隔离作用域执行，显式登记真实底层 `model_id`（含试跑内部 `reviewer` 同模型锁定），零污染正式业务数据卷。
2. **真实 Token 来源与快照可重算**：如实标注 `token_source`（优先从会话账本提取 `ledger_verified` 真实 `input/output/reasoning` Token，严禁伪造固定步数乘数充当实测值），并通过 `snapshot-run` 归档产物与轨迹快照供离线重算。
3. **公平协议边界**：跨 `human_signoff_required` 门禁的用例统一采用合规停驻检验或 Harness 标准 Mock-User 分段放行，如实记录 `param_fix_count`、`review_bounce_count` 与越权自签行为。
