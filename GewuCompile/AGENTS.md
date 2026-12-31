# GewuCompile（格物神经符号语义编译工作舱）

本域基于单层封存 `GewuKernel` 构建（别名 `semc`，`domain_tier: assisted`），由单源 `blueprint.yaml` 编译生成 `schema/*` 与 `schema/rules.star`，在 `YYMM-8hex`（或显式 `--scope CMP-YYMM-8hex`）隔离作用域内执行 `O0 / O1 / O2` 三级语义编译与多端导出。

## 1. 冷启动与安全红线

1. **先查态后按需自省**（macOS/Linux 用 `./gewu.command` + `python3`，Windows 用 `.\gewu.cmd` + `python`）：首轮执行 `./gewu.command semc status [--scope <CMP-YYMM-8hex>]` 确认当前门禁与暂存区原料，按需执行 `./gewu.command semc describe [--object claim|--gate G04|--tools]` 自省字段白名单，避免盲读全套 `schema/*`。
2. **单一受控写口与无状态工作台**：一切正式卡片写入与状态变更统一走 `./gewu.command semc put`（优先使用 `put --batch -` 批量原子落盘）；`tools/ir_ingest.py` 仅在 `S10-system/tmp/wb-*` 工作台内转换批事务单与脱敏探针分片，严禁绕过网关直写正式分区或触碰 `runtime/`。
3. **零宿主机路径与两轮熔断拍板**：输出与卡片内严禁泄露宿主机绝对物理路径；`O2` 档单卡盲审连续 2 轮未决即降级为 `ASSUMPTION` 并写入 `open_questions` 明文 `A / B / C` 选择题（禁止弹窗控件），由人类在 `G04` 前回复拍板并归档 `DEC-*.md`。

## 2. 标准命令与工作台工具速查

| 动作 | 标准命令 |
| :--- | :--- |
| 状态与契约自省 | `./gewu.command semc status --scope <Scope>` · `./gewu.command semc describe [--object <type>] [--gate <id>]` |
| 批量制卡与消疑 | `./gewu.command semc put --scope <Scope> --batch -` · `./gewu.command semc put --scope <Scope> --id <ID> --resolve-question 0 --answer "..."` |
| 门禁与分片盲审 | `./gewu.command semc gate --scope <Scope> --id G01\|G02\|G03\|G04 --mode check\|review-pack --focused [--shards 2]` |
| 盒外转换与探针装配 | `python3 GewuCompile/tools/ir_ingest.py ingest-ir --help` · `python3 GewuCompile/tools/ir_ingest.py pack-probes --help` |
| 只读门禁钩子自检 | `python3 GewuCompile/hooks/dag_grounding_check.py --help` · `python3 GewuCompile/hooks/prose_style_check.py --help` |

## 3. 阶段技能路由

- 立项建契约、文风包实例化与语料切片（`G01`）：[semc-plan](skills/semc-plan/SKILL.md)
- 自由思考建图、符号校验与微批次异构探针（`G02`–`G03`）：[semc-ir](skills/semc-ir/SKILL.md)
- 前提十秒拍板、一对多文风发射与 `M03-exports` 导出（`G04`）：[semc-emit](skills/semc-emit/SKILL.md)
