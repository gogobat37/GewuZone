# GewuProduct（产品需求、规格建模与原型冻结交接工作舱）

基于单层封存 `GewuKernel` 与 `blueprint.yaml` 单源契约驱动的产品工程域（`domain_tier: assisted`）。每个任务在 `GewuProduct-data/GewuProduct-YYMM-8hex/` 下独立运行，清单固定为 `MANIFEST-YYMM-8hex.md`，13 级阶段目录与 `G01`–`G13` 门禁 1:1 对应（`G01-dropzone` → `G02-source` → `G03-slices` → `G04-figures` → `G05-strategy` → `G06-scenario` → `G07-requirement` → `G08-group` → `G09-components` → `G10-pages` → `G11-data-rule` → `G12-prototype` → `G13-spec`，辅以 `M01-decision`、`M02-workbench`、`S10-system`）。文档固定 ID 不移动，仅修改状态机。

## 1. 冷启动与安全边界

1. **先查态、按需自省**：首轮调用 `./gewu.command product status` 获取 `<Scope>`，按需执行 `./gewu.command product describe [--object <type>|--gate <id>|--rules|--tools]` 动态获取字段白名单与门禁条件；撰写前阅读 [rules/modeling-and-quality.md](rules/modeling-and-quality.md)。
2. **封存围墙与工具分层**：禁止探测或修改 `runtime/`；禁止 `ls`、`find`、`rm`、`mv`、`grep`；通用工具统一调用 `./gewu.command product tool <name>`，显影舞台支持 `./gewu.command product ops --scope <Scope> --mode cockpit`；零宿主机绝对路径。
3. **门禁盲审与交互停手**：默认 `delivery_mode=prototype` 对齐 `PG#anchor` 与离线 HTML 原型；过门优先 `subagent_blind` 独立盲审；交互模式下每过一门停手汇报。
4. **人类随时更删改最高优先级、零恢复与 Git 洁净铁律**：操作前核查 `product status` 的 `human_changes`；遇人类手改卡（`human_edited`）或 `E_HUMAN_EDIT_CONFLICT` 先 `query --id` 实读并融合保留人类手写内容再传最新 `--expected-sha`（优先 `--replace-span`/`--append-body`），绝不覆写未纳管手写笔记与手改 `.base` 视图；遇人类删档（`human_deleted`）**严禁追查原因或从 Git/归档恢复重建**，仅清引用方断链后执行 `ops --mode sync-human-changes`；若数据卷已启用 Git，随手执行 `product tool volume_git checkpoint-human --scope <Scope>` 将人类增删改独立入库提交，确保 Git 树始终洁净再继续 Agent 写作。

## 2. 标准命令与按需自省入口

| 动作 | 标准命令 |
| :--- | :--- |
| 状态与契约自省 | `./gewu.command product status` · `./gewu.command product describe [--object <type>] [--gate <id>] [--tools]` |
| 制卡、检索与门禁 | `./gewu.command product put --type <type> --template` · `query` · `gate --id <GateID> --mode check` |
| 共享与领域工具 | `./gewu.command product tool --list` · `./gewu.command product tool <name> [args...]` |

## 3. 领域技能路由

- [product-brief](skills/product-brief/SKILL.md)：统一入口下的对话/极简输入原位共创协议（G01-G07）：将对话诉求或极简文档与参考规范统一归拢切片过 G01-G04，在 G05-strategy..G07-requirement 原位修订定稿。
- [product-discovery](skills/product-discovery/SKILL.md)：G05-G06 信息缺口驱动的设计策略（STG）与业务场景（SCN）统一六态治理与独立盲审。
- [product-handoff](skills/product-handoff/SKILL.md)：G13 调用 packs/bundle-export 导出含可执行 Schema、Design Tokens 与增量 CHANGELOG 的自包含交接归档包。
- [product-intake](skills/product-intake/SKILL.md)：G01-G04 文档与对话统一来源入库（G01-dropzone -> G02-source）与读图编排（G04-figures）。
- [product-modeling](skills/product-modeling/SKILL.md)：G08-G11 业务模块（GRP）、页面主规格（PG）唯一锚点与共享数据契约（DAT）建模。
- [product-playbook](skills/product-playbook/SKILL.md)：GewuProduct 总控入口。统一管理 GewuProduct-YYMM-8hex 任务目录、MANIFEST-YYMM-8hex.md 与 G01-G13 全流程。
- [product-prototype](skills/product-prototype/SKILL.md)：G12 遵循 9 节 DESIGN.md 主题编写离线单文件 HTML 交互原型与双视口实测（G12-prototype）。
- [product-qa](skills/product-qa/SKILL.md)：产品查库与循证问答技能：零写盘联合检索 G03-slices 与 12 类正式设计卡片。
- [product-report](skills/product-report/SKILL.md)：GewuProduct 问题反馈与改进诉求归口协同技能（联动 GewuTicket）。
- [product-requirement](skills/product-requirement/SKILL.md)：G07 需求全生命周期治理：在 G07-requirement 原位迭代单职责 REQ、双覆盖率核对与疑问清零。
- [product-review-freeze](skills/product-review-freeze/SKILL.md)：G12-G13 规格包（SPEC）多轴状态诊断、直交挑战、原型验货与 G13 签批冻结。
- [product-slice](skills/product-slice/SKILL.md)：G03 自适应语义切片构建与伴生目录挂载（G03-slices/）。
- [product-system](skills/product-system/SKILL.md)：G09 基于 9 节 DESIGN.md 的设计主题（THM）与公共组件（CMP）管理（G09-components/）。
- **前半段 3 行微探针与后半段静态编译**（`packs/semantic-probe`）：`G05–G07`（`STG/SCN/REQ`）先经 `verify-grounding` 零成本核验切片子串与覆盖率，再用 `pack-probes` 组装 `3` 行物理剥离微探针专抓不可逆硬规则脑补（极简输入下 `80%` 可逆细节标 `[惯例默认]` 直通，`20%` 不可逆红线配 `A` 推荐行业惯例套餐拍板落盘 `DEC-*.md`）；`G08–G11`（`PG/DAT`）以静态锚点与 Schema 契约编译核验为主，交互走查合流至 `G12` 原型 DOM 实测。
