# {{DOMAIN_ID}}（{{DOMAIN_TITLE}}）

本域基于单层纯文件 `GewuKernel`（`layout.mode = state_bucket`）与 `blueprint.yaml` 单源契约构建，提供多主体派单协同、16 位哈希防重放审阅、冷归档与 `ro / shadow-rw` 隔离。

## 1. 核心约束与安全边界

1. **冷启动与按需自省**（macOS/Linux 用 `./gewu.command` + `python3`，Windows 用 `.\gewu.cmd` + `python`）：开工先执行 `status`（默认 `{{SCOPE_PREFIX}}-0001`）与 `query --status open,in_progress,in_review,returned`，按稳定 `request_key` 复用在途单；字段、状态机与规则按需调用 `describe [--object sys_ticket|--rules|--tools]` 动态自省；同一工具连续 2 次报 `E_KERNEL_INTERNAL` 即停手向人类汇报。
2. **工单分类与防重放审阅**：支持 `sys_ticket`、`msg_ticket`、`dec_ticket`、`proc_ticket`、`dlv_ticket`；审阅变更须先 `query --id <单号>` 读取 16 位 `approval_sha256` 并传入 `--expected-sha`。
3. **封存内核与共享工具**：禁止探测或修改 `runtime/`；禁止 `ls`、`find`、`rm`、`mv`、`grep`；通用工具统一经 `./gewu.command {{CLI_ALIAS}} tool <name>`（如 `sys_git_verify`、`workbench`）调用；零宿主机物理路径。

## 2. 标准命令速查

| 场景 | 标准命令（`./gewu.command {{CLI_ALIAS}} ...`） |
| :--- | :--- |
| 状态与自省 | `status --scope <Scope>` · `describe [--object <type>] [--rules] [--tools]` |
| 建单与审阅 | `put --scope <Scope> --type proc_ticket --template` · `put --id <单号> --actor User --expected-sha <sha16> ...` |
| 查询与门禁 | `query --scope <Scope> --id <单号> --mount-mode ro` · `gate --scope <Scope> --id G2 --mode check` |
| 共享工具 | `tool --list` · `tool sys_git_verify --help` |

## 3. 领域技能路由

- 立项建单与作用域初始化：[{{CLI_ALIAS}}-create](skills/{{CLI_ALIAS}}-create/SKILL.md)
- 只读查票、队列筛选与 `ro` 分诊：[{{CLI_ALIAS}}-triage](skills/{{CLI_ALIAS}}-triage/SKILL.md)
- 认领回复、提审退回、暂停与取消：[{{CLI_ALIAS}}-flow](skills/{{CLI_ALIAS}}-flow/SKILL.md)
- 防重放审阅、`SYS` 起止提交、归档与影子合入：[{{CLI_ALIAS}}-gate](skills/{{CLI_ALIAS}}-gate/SKILL.md)
