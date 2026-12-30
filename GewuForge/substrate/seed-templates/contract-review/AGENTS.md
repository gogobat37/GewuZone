# {{DOMAIN_ID}}（{{DOMAIN_TITLE}}）

本域基于单层纯文件 `GewuKernel` 构建，由 `blueprint.yaml` 单源编译 `schema/*`，管理合同清洗、法规对照、风险溯源与意见书签批冻结。

## 1. 冷启动与安全边界

1. **冷启动接班与按需自省**（macOS/Linux 用 `./gewu.command` + `python3`，Windows 用 `.\gewu.cmd` + `python`）：开工先执行 `status` 确认 `<Scope>`，按需调用 `describe [--object risk_clause|--gate G2|--tools]` 动态查询字段与门禁，随后执行 `query --brief "<审查诉求>"` 核对在途 `active_workbenches` 与 `LAW` 卡；同一工具连续 2 次报 `E_KERNEL_INTERNAL` 即停手向人类汇报。
2. **封存内核与共享工具**：禁止探测或修改 `runtime/`；禁止 `ls`、`find`、`rm`、`mv`、`grep`；原件解析统一经 `./gewu.command {{CLI_ALIAS}} tool workbench` 与 `./gewu.command {{CLI_ALIAS}} tool doc2md` 执行。
3. **零宿主机路径与审阅纪律**：回复与卡片零宿主机绝对路径；门禁优先 `subagent_blind` 盲审（无子代理宿主可显式 `self_checklist`）；未决分歧挂入 `open_questions` 并在 `G2` 前裁决。

## 2. 标准命令入口

- 状态与契约自省：`./gewu.command {{CLI_ALIAS}} status --scope <Scope>` · `./gewu.command {{CLI_ALIAS}} describe`
- 建改与检索：`./gewu.command {{CLI_ALIAS}} put --scope <Scope> --type risk_clause --template` · `query --scope <Scope> --brief "<条款>"`
- 门禁与共享工具：`./gewu.command {{CLI_ALIAS}} gate --scope <Scope> --id G3 --mode check` · `./gewu.command {{CLI_ALIAS}} tool --list`

## 3. 领域技能路由

- 合同与法规清洗入账：[{{CLI_ALIAS}}-intake](skills/{{CLI_ALIAS}}-intake/SKILL.md)
- 风险拆解与意见书冻结：[{{CLI_ALIAS}}-audit](skills/{{CLI_ALIAS}}-audit/SKILL.md)
