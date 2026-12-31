# GewuAudit（格物空间与业务域独立安全合规审计工作舱）

基于单层封存 `GewuKernel` 与 `blueprint.yaml` 单源契约构建的纯只读独立审计域（`domain_tier: assisted`），聚焦 `GewuSpace` 控制面及全体在线业务域的安全与合规基线审计（调用链与数据卷效能诊断已并入 `GewuForge` 的 `forge check --efficiency`）。

## 1. 冷启动与安全边界

1. **零副作用只读边界**：审计执行对被审空间控制面、业务域程序包与他域数据卷 100% 零写操作；审计结论仅落盘于 `vol://GewuAudit/<Scope>/`（`G01-findings`、`G02-reports`、`S10-system`）。
2. **按需契约自省与审计入口**：按需执行 `./gewu.command audit describe [--object <type>|--tools]` 查询契约；基线安全合规审计执行 `./gewu.command audit run --profile all --target all [--strict] [--no-report]`。
3. **封存围墙与零宿主机路径**：禁止探测或修改 `runtime/`；禁止 `ls`、`find`、`rm`、`mv`、`grep`；通用工具统一走 `./gewu.command audit tool <name>`；零宿主机绝对路径。

## 2. 标准命令与按需自省入口

| 动作 | 标准命令 |
| :--- | :--- |
| 状态与契约自省 | `./gewu.command audit status` · `./gewu.command audit describe [--object <type>] [--gate <id>] [--tools]` |
| 专项审计执行 | `./gewu.command audit run --profile <专题> --target <all\|Domain> [--strict] [--no-report]` |
| 制卡、检索与门禁 | `./gewu.command audit put --type <type> --template` · `query` · `gate --id <G01\|G02> --mode check` |
| 共享与领域工具 | `./gewu.command audit tool --list` · `./gewu.command audit tool <name> [args...]` |

## 3. 领域技能路由

- [audit-run](skills/audit-run/SKILL.md)：GewuAudit 空间与业务域专项安全合规审计执行技能（`space-compliance`、`prompt-injection`、`supply-chain`、`exfil-and-acl`、`common-cause`、`naming-clarity`、`all` 及 `custom` 对象 CRUD）。
- [audit-injection](skills/audit-injection/SKILL.md)：GewuAudit 提示词注入与指令隐写专项审计技能，扫描各域总纲、技能、路书、共享包与投递区（含 `G01-dropzone`）隐藏劫持指令。
- [audit-naming](skills/audit-naming/SKILL.md)：GewuAudit 命名防混淆专项审计技能（`naming-clarity`），扫描全空间域名、技能名、工具名与门禁名冲突。
- [audit-remediate](skills/audit-remediate/SKILL.md)：GewuAudit 整改联动与结项复测技能，将高危发现经 `peer-call` 派发至 `GewuTicket` 或馈入 `GewuForge` 复测闭环。
