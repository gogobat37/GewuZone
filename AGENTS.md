# 格物工作区入口（GewuSpace + 受管业务域）

开始任务前先阅读本文件；涉及空间治理、环境自举与包管理时查看 [GewuSpace/SPACE.md](GewuSpace/SPACE.md)，进入具体业务域目录时继续阅读对应的 `AGENTS.md` 与 `DOMAIN.md`，遵守目录边界、只读固件约束与交付门禁。

- [GewuSpace 空间中枢](GewuSpace/SPACE.md) · [space-playbook](GewuSpace/skills/space-playbook/SKILL.md)：统一空间身份、单调治理基线（`policies/governance.yaml`）、鉴权/超管提权/签发手册、程序包台账（`packages/`）、逻辑数据卷目录（`catalog/`）、空间技术规范（[references/](GewuSpace/references/space-01-architecture-and-governance-boundary.md)）与跨平台空间运维工具（`tools/`）；运行时独立于母机与业务域，演进由 `GewuForge` 统一管理。
- [GewuForge 域入口](GewuForge/AGENTS.md)：造域母机、待分发母本库（`substrate/`）、造域工程卷与包发布入口。
- [GewuTicket 域入口](GewuTicket/AGENTS.md)：标准协同工单（`SYS`/`MSG`/`DEC`/`PROC`/`DLV`）、按状态分桶、防重放审阅与冷归档入口。
- [forge-companion](GewuForge/skills/forge-companion/SKILL.md) · [forge-draft](GewuForge/skills/forge-draft/SKILL.md) · [forge-trial](GewuForge/skills/forge-trial/SKILL.md) · [forge-certify](GewuForge/skills/forge-certify/SKILL.md) · [forge-optimize](GewuForge/skills/forge-optimize/SKILL.md) · [forge-publish](GewuForge/skills/forge-publish/SKILL.md) · [forge-audit](GewuForge/skills/forge-audit/SKILL.md) · [forge-ops](GewuForge/skills/forge-ops/SKILL.md)：伴游录制、契约草拟、沙盘实境试车、出厂认证、归因优化、净室打包、合规审计与运维入口。
- [forge-style](GewuForge/skills/forge-style/SKILL.md) · [forge-mermaid](GewuForge/skills/forge-mermaid/SKILL.md) · [forge-obsidian](GewuForge/skills/forge-obsidian/SKILL.md) · [forge-usecase](GewuForge/skills/forge-usecase/SKILL.md) · [forge-volume-git](GewuForge/skills/forge-volume-git/SKILL.md)：排版、图法、视图、路书与本域数据卷 Git 入口。

## 1. 工作区约束与不变量

- **单一同构空间与命名约定**：命名统一遵守**脚本用 `_`、文件夹与文档用 `-`**。工作区采用单一 `GewuSpace` 形态（不拆分域空间与数据空间），根部仅放置 `GewuSpace/`、在线受管业务域、开放共享无状态技能包 `packs/`、可选默认 `volumes/`、根网关及说明文档。业务数据存放在配置数据卷根下的 `<Domain>-data/`（默认 `./volumes/`，或经 `./gewu.command volumes set <path>` 免符号链接指向外部数据目录；`strict_root_clean` 禁止在作用域根下私建未知目录；原件放 `00-dropzone/`、导出件放 `60-exports/`、操作流水记 `90-system/logs/devlog.jsonl`；轻量配图经 `put` `0644` 校验后按 16 位哈希存入 `90-system/assets/` 并附图解）。
- **母机运行层、母本库与跨平台宿主适配分离**：宿主级 Windows / Linux / macOS 工具链自举、NTFS 目录联接（`mklink /J`）与 POSIX 软链适配、路径脱敏与启动器校准统一收口于 `GewuSpace/tools/`；`GewuForge/runtime/` 与 `GewuForge/workshop/` 驱动母机自身运行并在 `vol://GewuForge/<YYMM>-<8hex>/` 维护 `G01-discussion -> G02-mof -> G03-sandbox -> G04-releases -> G05-publish` 造域对象工程卷（含沙盘环境挂载试车与 Companion 问题记录，专项安全审计独立由 `GewuAudit` 域承接）；`GewuForge/substrate/` 仅用于装配新业务域（含单层 `kernel/` + `tool-catalog/` + `pack-catalog/` + `skill-catalog/` + `seed-templates/`）。工作区 `.zip` 包排除宿主机 `.venv/.local/.runtime`，业务域上下线（同步隔离 `venv`、随包共享 `packs/`、`GewuSpace/catalog/volumes-registry.json` 与本文件受控锚点块）、保留本地 `usecases/` 升级与保留数据卷的安全删除统一通过 `./gewu.command pkg`（底层 `GewuSpace/tools/gewu_pkg`）执行。
- **封存固件与按需词典分离及域文件防私改硬红线**：摘要与内容寻址统一采用 16 位十六进制（`sha256[:16]`），新建卡片默认采用时间序随机短码（`compact_hash`，兼容存量连续序号），人工同号冲突通过 `ops --mode resolve-id-conflict` 修复。`runtime/` 为只读纯文件微内核（与 `GewuSpace/packages/registry.json` 双向哈希锁定）；`DOMAIN.md`、按需生成的 `schema/*.yaml`（必选 `layout / meta / gates`，行业词表按需配置）、可选进程内纯函数规则集 `schema/rules.star`（`starlark_lite`）、手册、可选 `rules/` 及无状态 `tools/hooks` 归业务域自行演进。**业务执行态严禁私改域文件**：在执行产品设计、知识深研、工单流转或安全审计等业务任务期间，**严禁 Agent 未经人类显式指令私自修改受控域资产**（包括任何业务域的 `DOMAIN.md`、`AGENTS.md`、`schema/*.yaml`、`schema/rules.star`、`tools/`、`hooks/`、`rubrics/`、`skills/`、`rules/`、`templates/` 或共享 `packs/`，仅允许按规范记录 `usecases/*.md` 避坑路书）；业务流程中遇门禁报错、步数超限或工具缺陷时，**必须立即停手向人类汇报根因**，严禁自行热改规则或脚本绕过门禁。空间可通过 `./gewu.command space governance --domain-files-guard strict --by User`（单调只收紧，禁止 Agent 降级）与 `./gewu.command space seal-domain <Domain|all> [--lock] --by User` 开启网关执行前全量受控域文件哈希强制校验（检出私改立即以 `E_DOMAIN_ASSETS_TAMPERED` 熔断拦截）；仅在人类显式授权域维护时才修改域非 `runtime/` 资产并验收后重封基线，待打包发布（`forge publish` / `--bundle workspace`）时由人类决定采用线上版本（`--adopt-online`）或沿用已有定版（`--use-release`）。
- **分级验收要求**：**L1** 单步操作凭命令内置校验 `ok: true` 交付；**L2** 局部修改核对 `[QA_GATE]` / `[DELIVERY_GATE]` 与零路径泄露；**L3** 日常 `GewuSpace/tools/` 或根网关局部修改优先执行 `./gewu.command forge test --scenario space` 与 `./gewu.command space doctor` 秒级回归，涉及母机工坊、微内核源码或正式封存发布前须通过 `./gewu.command forge test --scenario release` 与 `./gewu.command space doctor` 全量体检，新域定版须通过 `forge certify` 量化门槛并经人类签批。
- **统一网关与安全边界**：统一通过 `./gewu.command <domain> <cmd>`、`./gewu.command space <subcmd>`、`./gewu.command pkg <subcmd>` 与 `./gewu.command volumes <subcmd>`（Windows 用 `.\gewu.cmd`）调用；禁止执行 `ls`、`find`、`rm`、`mv`、`grep` 绕过受控网关；禁止手改封存 `runtime/`、`.local/` 与 `.runtime/`；`GewuSpace/` 与输出回执中严禁出现宿主机绝对物理路径。遇 `GUARD: PARAM_FIX` 按 `recovery_argv` 修正，遇 `GUARD: INPUT_REQUIRED` 或 `GUARD: HALTED` 停手汇报。
- **Agent 执勤身份与单调治理基线**：空间治理基线存放于 `GewuSpace/policies/governance.yaml`（运行期遵守只收紧不降级原则），会话运行态存放于 `.runtime/identity/`。新会话进场可先调 `./gewu.command whoami`（Windows 用 `.\gewu.cmd`），并执行 `checkin --client <1-22|client> [--custom-client <名称>] [--model <模型短名>] [--role main|reviewer|worker]` 领取防撞名英文代号（内置支持 `opencode`、`claude-code`、`codex`、`cursor`、`antigravity`、`windsurf`、`trae`、`cline`、`gemini-cli`、`copilot`、`aider` 及国内主流 `qoder`/`lingma`、`qwen-code`、`codebuddy`、`comate`、`kimi`、`deepseek`、`codegeex`/`autoglm`、`codearts`、`catpaw`、`iflycode` 与 `custom`；接班可用 `--resume <代号> [--badge <工牌>]`）。无会话 ID 终端直接携带已登记 `--actor <代号>` 或设置 `GEWU_ACTOR` 通行。人类可通过 `identity-mode` 或 `space governance` 切换守卫模式及业务域级人类权限管控等级（`--human-control-level delegated|human_only|inherit [--domain <域>]`，默认 `delegated` 支持 Agent 接受人类显式指令代执行并记入 `admin-audit.jsonl`，`human_only` 强制人类本地终端亲自执行，且严禁 Agent 自行降级），变更自动同步至 `GewuSpace/policies/governance.yaml`；需防跨进程冒签或口令强控人类签批时须开启 `--require-badge on` 与 `admin init`。
- **人类选择题明文格式化规范**：向用户发起选择题（含 A/B/C 裁决、方案取舍与分流确认）时，一律在对话正文或共创文档中以结构化、易读的格式化明文 Markdown 清晰描述问题背景与 `A`、`B`、`C` 各选项（标明推荐项及业务后果），便于用户通览比对并自由回复（如 `1A 2B` 或在文档填写位直接跟帖），**禁止调用 Agent 客户端弹出式选择框**（如 `ask_question` 等弹窗控件）。
- **代码、微内核源码与分域数据卷 Git 纪律**：外层代码、空间配置与技能包仓变更走 `GewuTicket` `SYS` 工单同频（确认干净基线与授权 → 记录 `start_commit` 与 `write_scope` → `pre_review_status=approved` → 测试与 `validate-commit` 提交 → 填 `finish_commit` 结单）；所有流程中（即便用户已授予 Agent 自主执行 `mandate` 或空间处于 `delegated` 模式），凡涉及修改 `kernel` 微内核源码（`GewuForge/substrate/kernel/`、`GewuForge/runtime/kernel/` 或任何业务域 `runtime/kernel/`），**必须由人类亲自批签** `SYS` 工单前置审阅及母机发布签批，严禁 Agent 自行决定或互批放行。各域业务数据卷 `<Domain>-data/.git` 由本域 `tools/volume_git.py` 一域一仓独立自治。环境初始化见 [安装手册](INSTALL.md)。

<!-- forge:gewuaudit:entry -->
## GewuAudit 域入口（格物空间与业务域专项安全合规审计域）

- **域入口与总纲**：[GewuAudit/AGENTS.md](GewuAudit/AGENTS.md) · [GewuAudit/DOMAIN.md](GewuAudit/DOMAIN.md)
- **标准命令**：`./gewu.command audit status | describe | search | put | query | trash | gate | tool | ops`
<!-- /forge:gewuaudit:entry -->

<!-- forge:gewu-forge:entry -->
## GewuForge 域入口（格物微内核造域母机与包管理工坊）

- **域入口与总纲**：[GewuForge/AGENTS.md](GewuForge/AGENTS.md) · [GewuForge/DOMAIN.md](GewuForge/DOMAIN.md)
- **标准命令**：`./gewu.command forge status | describe | search | put | query | trash | gate | tool | ops`
<!-- /forge:gewu-forge:entry -->

<!-- forge:gewuproduct:entry -->
## GewuProduct 域入口（格物产品设计域（需求发现、页面规格、交互原型与研发交接））

- **域入口与总纲**：[GewuProduct/AGENTS.md](GewuProduct/AGENTS.md) · [GewuProduct/DOMAIN.md](GewuProduct/DOMAIN.md)
- **标准命令**：`./gewu.command product status | describe | search | put | query | trash | gate | tool | ops`
<!-- /forge:gewuproduct:entry -->

<!-- forge:gewu-ticket:entry -->
## GewuTicket 域入口（格物多主体协同与门禁工单域）

- **域入口与总纲**：[GewuTicket/AGENTS.md](GewuTicket/AGENTS.md) · [GewuTicket/DOMAIN.md](GewuTicket/DOMAIN.md)
- **标准命令**：`./gewu.command ticket status | describe | search | put | query | trash | gate | tool | ops`
<!-- /forge:gewu-ticket:entry -->

<!-- forge:gewuresearch:entry -->
## GewuResearch 域入口（格物深研知识工程与自治深研域）

- **域入口与总纲**：[GewuResearch/AGENTS.md](GewuResearch/AGENTS.md) · [GewuResearch/DOMAIN.md](GewuResearch/DOMAIN.md)
- **标准命令**：`./gewu.command research status | describe | search | put | query | trash | gate | tool | ops`
<!-- /forge:gewuresearch:entry -->
