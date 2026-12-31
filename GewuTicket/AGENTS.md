# GewuTicket（多主体协同与系统变更工单工作舱）

基于单层封存 `GewuKernel`（`layout.mode = state_bucket`）与 `blueprint.yaml` 单源契约构建，承载跨主体派单协同、系统文件变更治理（`SYS`）、16 位防重放审阅、冷归档与 `ro / shadow-rw` 隔离。

## 1. 冷启动与安全边界

1. **先查在途、按需自省**：首轮执行 `./gewu.command ticket status`（默认作用域 `WS-0001`）与 `./gewu.command ticket query --status open,in_progress,in_review,returned`，按稳定 `request_key` 复用在途单；按需执行 `./gewu.command ticket describe [--object sys_ticket|--rules|--views|--tools]` 自省契约。
2. **SYS 系统变更硬红线**：改动任何受管系统文件前须持有 `pre_review_status=approved` 且 `status=in_progress` 的 `SYS` 票，登记 `start_commit` 与 `write_scope`，完工提交后执行 `./gewu.command ticket tool sys_git_verify --scope WS-0001 --id <SYS单号>` 核验结单。
3. **防重放审阅与封存围墙**：修改审阅状态或 `write_scope` 须先 `query --id <单号>` 读取 16 位 `approval_sha256` 传入 `--expected-sha`；禁止探测或手改 `runtime/`；禁止 `ls`、`find`、`rm`、`mv`、`grep`；零宿主机绝对路径。

## 2. 标准命令与按需自省入口

| 动作 | 标准命令 |
| :--- | :--- |
| 状态与契约自省 | `./gewu.command ticket status` · `./gewu.command ticket describe [--object <type>] [--gate <id>] [--tools]` |
| 制卡、检索与门禁 | `./gewu.command ticket put --type <type> --template` · `query` · `gate --id <GateID> --mode check` |
| 共享与领域工具 | `./gewu.command ticket tool --list` · `./gewu.command ticket tool <name> [args...]` |

## 3. 领域技能路由

- [ticket-create](skills/ticket-create/SKILL.md)：格物协同工单域作用域初始化、标准工单（SYS/MSG/DEC/PROC/DLV）立项建单与 request_ke…
- [ticket-flow](skills/ticket-flow/SKILL.md)：格物协同工单域认领接手、无损跨主体接管、多轮回复、提交门禁审阅（in_review）、退回计次（returned…
- [ticket-gate](skills/ticket-gate/SKILL.md)：格物协同工单域前置与完工防重放审阅（--expected-sha）、SYS 起止提交结单、重开、7/30 天冷归…
- [ticket-triage](skills/ticket-triage/SKILL.md)：格物协同工单域只读查阅单据详情、队列按状态与审阅态筛选、分段精读与已清理归档票回查技能（兼容 ro 挂载）。
