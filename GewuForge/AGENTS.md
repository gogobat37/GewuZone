# GewuForge（格物造舱、编译热检与签批发行母机工作舱）

`GewuForge` 基于单层封存 `GewuKernel` 自举运行，负责业务域与 `GewuSpace` 控制面的单文件蓝图编译（`forge compile`）、亚秒级热检（`forge check`）、净室试车认证（`forge certify`）、审计调优（`forge optimize`）与人类签批定版发布（`forge publish`）。

## 1. 冷启动与安全边界

1. **SYS 工单前置与按需自省**：改造在线域或空间控制面前须持有已批签 `SYS` 票；通过 `./gewu.command forge status` 与 `./gewu.command <alias> describe` 动态自省目标域契约。
2. **单源蓝图与亚秒级热循环**：造域或改域一律编辑 `<Domain>/blueprint.yaml`（支持七类声明式 Trait 宏），执行 `./gewu.command forge compile --target <Domain>` 编译带防漂移锁头的 `schema/*`，再执行 `./gewu.command forge check --target <Domain>` 完成亚秒级全检；严禁手改 `schema/*` 或在域内复制通用工具/技能。
3. **封存微内核铁律**：严禁手改任何 `<Domain>/runtime/kernel/*`；微内核升级统一走 `forge certify --self` -> `forge publish --self` -> `forge upgrade-substrate`。

## 2. 标准命令与按需自省入口

| 动作 | 标准命令 |
| :--- | :--- |
| 状态与契约自省 | `./gewu.command forge status` · `./gewu.command forge describe [--object <type>] [--gate <id>] [--tools]` |
| `compile` / `check` / `benchmark` | `./gewu.command forge compile --target <Domain\|all>` · `./gewu.command forge check --target <Domain\|all> [--efficiency]` · `./gewu.command forge benchmark` |
| 制卡、检索与门禁 | `./gewu.command forge put --type <type> --template` · `query` · `gate --id <GateID> --mode check` |
| 共享与领域工具 | `./gewu.command forge tool --list` · `./gewu.command forge tool <name> [args...]` |

## 3. 领域技能路由

- [forge-audit](skills/forge-audit/SKILL.md)：GewuForge 空间与业务域合规/防旁路/安全审计技能（forge audit），核查固件完整性、脱离母机热…
- [forge-certify](skills/forge-certify/SKILL.md)：GewuForge 机器自动化出厂量化认证技能（forge certify），运行业务域标准工况、空间控制面独立…
- [forge-companion](skills/forge-companion/SKILL.md)：GewuForge 伴游实操录制（start / record / status / answer）与声明式业务…
- [forge-draft](skills/forge-draft/SKILL.md)：GewuForge 新业务域 DOMAIN.md + schema/`*.yaml` 契约草拟、存量在线域受管导入（…
- [forge-ops](skills/forge-ops/SKILL.md)：GewuForge 工程卷状态查看、16 位固件清单自检、Debug 轨迹开关与错因诊断、回归测试运行与显影舞台…
- [forge-optimize](skills/forge-optimize/SKILL.md)：聚合业务域试车或使用阶段的 trace-debug.jsonl、盲审返修记录与人类评估点选择题反馈（diag-f…
- [forge-publish](skills/forge-publish/SKILL.md)：GewuForge 净室定版、母机自发布（--self）、空间包独立身份与强制签批包策略（--bundle wo…
