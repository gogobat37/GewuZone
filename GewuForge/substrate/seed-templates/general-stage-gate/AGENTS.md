# {{DOMAIN_ID}}（{{DOMAIN_TITLE}}）

本域基于单层纯文件 `GewuKernel` 构建，由 `blueprint.yaml` 单源编译 `schema/*` 管理分区、字段白名单与阶段门禁。

## 1. 冷启动与契约自省

1. **先自省与再查态**（macOS/Linux 用 `./gewu.command` + `python3`，Windows 用 `.\gewu.cmd` + `python`）：首轮执行 `status` 获取 `<Scope>`（首次自动分配 `{{SCOPE_PREFIX}}-YYMM-xxxx`），按需执行 `describe [--object <type>|--gate <id>|--tools]` 动态自省契约，避免全量通读 `schema/*`；同一工具连续 2 次报 `E_KERNEL_INTERNAL` 即停手向人类汇报。
2. **封存围墙与共享工具**：禁止探测或修改 `runtime/`；禁止执行 `ls`、`find`、`rm`、`mv`、`grep`；通用运维统一经 `./gewu.command {{CLI_ALIAS}} tool <name>`（如 `workbench`、`doc2md`、`md_style`、`mermaid_lint`、`obsidian_sync`、`usecase_store`、`volume_git`、`trial_drive`）调用。
3. **零宿主机路径与审阅停手**：回复与卡片禁止出现宿主机绝对路径；过门审阅优先派发独立只读 Subagent 执行 `subagent_blind` 盲审（无子代理宿主可显式 `self_checklist`）；交互模式下每过一门停手汇报，未决分歧挂入 `open_questions`。

## 2. 标准命令速查

| 命令 | 标准用法 |
| :--- | :--- |
| `status` | `./gewu.command {{CLI_ALIAS}} status --scope <Scope>` |
| `describe` | `./gewu.command {{CLI_ALIAS}} describe [--object finding] [--gate G2] [--tools]` |
| `put` | `./gewu.command {{CLI_ALIAS}} put --scope <Scope> --type finding --template` |
| `query` | `./gewu.command {{CLI_ALIAS}} query --scope <Scope> --brief "<原话>"` |
| `gate` | `./gewu.command {{CLI_ALIAS}} gate --scope <Scope> --id G2 --mode check` |
| `tool` | `./gewu.command {{CLI_ALIAS}} tool --list` |

## 3. 领域技能路由

- 来源清洗与入账：[{{CLI_ALIAS}}-intake](skills/{{CLI_ALIAS}}-intake/SKILL.md)
- 分析建卡与过门冻结：[{{CLI_ALIAS}}-review](skills/{{CLI_ALIAS}}-review/SKILL.md)
