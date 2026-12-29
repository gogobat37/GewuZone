---
name: forge-ops
description: GewuForge 工程卷状态查看、16 位固件清单自检、Debug 轨迹开关与错因诊断、回归测试运行与显影舞台运维技能。
---
# 母机状态、舞台、轨迹诊断与自检运维

1. **查看造域工程卷进度**：执行 `./gewu.command forge status --scope <GewuDomain>` 或 `./gewu.command forge query --scope <GewuDomain> --brief "<需求摘要>"`。
2. **校验固件清单与提交信息**：执行 `./gewu.command forge ops --mode verify-firmware` 核对 `runtime/substrate-manifest.json` 16 位文件哈希锁；提交代码前用 `ops --mode validate-commit --target .git/GEWU_COMMIT_MSG --actor <Agent>` 校验格式。
3. **单域与作用域 Debug 轨迹开关、效能诊断与 ATIF v2.0 导出**：通过 `./gewu.command <alias> ops --mode debug-trace [--domain-wide | --scope <ScopeID>] [--level debug|off|inherit] [--max-entries 500] [--clear]` 控制单域或单作用域全轨迹记录（`trace-debug.jsonl` 采用 O(1) 追加、先脱敏后截断与 `modified_fields` / 血缘键 `session_id` / `parent_trace`）；执行 `./gewu.command forge check --target <Domain|all> --efficiency [--strict-efficiency]` 可按需执行调用链与数据卷效能诊断（串行写入簇、冗余门禁重验、守卫盲试、耗时 SLO、单例探针盲扫与大卷哈希放大，兼容 `S10-system`/`90-system` 与 `G03-slices`/`21-slices`）；执行 `./gewu.command forge trace-export --target <Domain> [--scope <ScopeID>] [--output <rel.atif.jsonl>] [--format jsonl|json|archive] [--include-admin-audit] [--include-copilot]` 可将 `trace-debug.jsonl`、`devlog.jsonl`、盲审裁决、人类评估点反馈与可选副驾对话账本（`.runtime/copilot-ledger/*.jsonl`）只读归并为标准 ATIF v2.0 轨迹。
4. **启动显影舞台**：执行 `./gewu.command forge ops --scope <GewuDomain> --mode cockpit` 在 `127.0.0.1` 随机端口启动受令牌保护的本地微桥查看门禁与卡片关系。
5. **回归测试运行**：`./gewu.command forge test --scenario release --parallel 4` 全量回归；`--parallel N` 按测试动态派发至 N 个工作子进程（负载均衡、逐项隔离），`--only <子串>` 定向复跑、`--shard k/n` 静态分片、`--fail-fast` 首败即停、`--report-file` 增量落盘 JSON。跑器为所有 Python 子进程统一注入 `-X pycache_prefix`（字节码缓存写 `.runtime/pycache/`，替代 `-B` 禁写），封存 `runtime/` 与试车 `trial_data/` 零 `__pycache__` 污染；试车缓存置于工作区 `.runtime/pycache/`，避开 trial 逐文件路径泄露扫描。
