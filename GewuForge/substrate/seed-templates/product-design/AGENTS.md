# {{DOMAIN_ID}}（{{DOMAIN_TITLE}}）

基于单层纯文件 `GewuKernel` 与 `blueprint.yaml` 单源契约驱动的产品需求、页面锚点规格、离线原型实测与研发冻结交接域。

## 1. 冷启动与安全边界

1. **冷启动与按需自省**（macOS/Linux 用 `./gewu.command` + `python3`，Windows 用 `.\gewu.cmd` + `python`）：首轮调用 `status` 确认 `<Scope>`，按需调用 `describe [--object <type>|--gate <id>|--tools]` 获取字段白名单与门禁条件；撰写前阅读 [rules/modeling-and-quality.md](rules/modeling-and-quality.md)；同一工具连续 2 次报 `E_KERNEL_INTERNAL` 即停手向人类汇报。
2. **封存内核与共享工具**：禁止探测或手改 `runtime/`；禁止 `ls`、`find`、`rm`、`mv`、`grep`；通用工具统一调用 `./gewu.command {{CLI_ALIAS}} tool <name>`；回复与卡片零宿主机绝对路径。
3. **原型实测与交互停手**：规格包默认 `delivery_mode=prototype` 绘制离线 HTML 原型并与 `PG#anchor` 对齐（`G7` 自动触发 `hooks/check_proto_dom.py`）；门禁优先走 `subagent_blind` 盲审，每过一门停手汇报。

## 2. 领域技能路由

- 来源清洗、需求分诊与场景拆解：[{{CLI_ALIAS}}-discovery](skills/{{CLI_ALIAS}}-discovery/SKILL.md)
- 页面规格、原型实测与冻结交接：[{{CLI_ALIAS}}-delivery](skills/{{CLI_ALIAS}}-delivery/SKILL.md)
