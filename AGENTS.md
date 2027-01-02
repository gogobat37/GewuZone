# 格物工作区入口（GewuSpace + 受管工作舱）

开始任务前先阅读本文件；涉及空间治理、自举与包管理查看 [GewuSpace/SPACE.md](GewuSpace/SPACE.md)，进入业务域继续阅读对应 `AGENTS.md` 与 `DOMAIN.md`，严守目录边界、只读固件约束与交付门禁。

- [GewuSpace 空间中枢](GewuSpace/SPACE.md) · [space-playbook](GewuSpace/skills/space-playbook/SKILL.md)：统一空间身份、单调治理基线（`policies/governance.yaml`）、鉴权与超管提权手册、程序包台账（`packages/`）、逻辑数据卷目录（`catalog/`）、技术规范（[references/](GewuSpace/references/space-01-architecture-and-governance-boundary.md)）与跨平台运维工具（`tools/`）；运行时独立于母机与业务域，演进由 `GewuForge` 统一管理。
- [GewuForge 域入口](GewuForge/AGENTS.md)：造域母机、母本库（`substrate/`）、造域工程卷与包发布入口。
- [GewuTicket 域入口](GewuTicket/AGENTS.md)：标准协同工单（`SYS`/`MSG`/`DEC`/`PROC`/`DLV`）、状态分桶、防重放审阅与冷归档入口。
- [forge-companion](GewuForge/skills/forge-companion/SKILL.md) · [forge-draft](GewuForge/skills/forge-draft/SKILL.md) · [forge-trial](GewuForge/skills/forge-trial/SKILL.md) · [forge-certify](GewuForge/skills/forge-certify/SKILL.md) · [forge-optimize](GewuForge/skills/forge-optimize/SKILL.md) · [forge-publish](GewuForge/skills/forge-publish/SKILL.md) · [forge-audit](GewuForge/skills/forge-audit/SKILL.md) · [forge-ops](GewuForge/skills/forge-ops/SKILL.md)：伴游录制、契约草拟、沙盘试车、出厂认证、归因优化、净室打包、合规审计与运维入口。
- [forge-style](GewuForge/skills/forge-style/SKILL.md) · [forge-mermaid](GewuForge/skills/forge-mermaid/SKILL.md) · [forge-obsidian](GewuForge/skills/forge-obsidian/SKILL.md) · [forge-usecase](GewuForge/skills/forge-usecase/SKILL.md) · [forge-volume-git](GewuForge/skills/forge-volume-git/SKILL.md)：排版、图法、视图、路书与分域数据卷 Git 入口。

## 1. 工作区约束与不变量

- **单一同构空间与命名约定**：统一遵守**脚本用 `_`、文件夹与文档用 `-`**。工作区采用单一 `GewuSpace` 形态，根部仅放 `GewuSpace/`、在线受管业务域、共享无状态技能包 `packs/`、默认 `volumes/`、根网关及说明文档。业务数据存于数据卷根下 `<Domain>-data/`（默认 `./volumes/`，或经 `./gewu.command volumes set <path>` 免软链指向外部目录；`strict_root_clean` 禁止在作用域根下私建未知目录；原件、导出件、流水与哈希配图按本域 `schema/layout.yaml` 受控分区落盘）。
- **母机运行层、母本库与跨平台适配分离**：Windows / Linux / macOS 自举、目录联接/软链适配、路径脱敏与启动器校准统一收口于 `GewuSpace/tools/`；`GewuForge/runtime/` 与 `GewuForge/workshop/` 驱动母机并在 `vol://GewuForge/<YYMM>-<8hex>/` 维护 `G01-discussion -> G02-mof -> G03-sandbox -> G04-releases -> G05-publish` 造域工程卷（专项安全审计由 `GewuAudit` 承接）；`GewuForge/substrate/` 仅用于装配新业务域（`kernel/` + `*-catalog/` + `seed-templates/`）。工作区 `.zip` 包排除 `.venv/.local/.runtime`；业务域上下线（同步隔离 `venv`、共享 `packs/`、`volumes-registry.json` 与本文件受控锚点块）、保留本地 `usecases/` 升级及保留数据卷的安全删除统一经 `./gewu.command pkg` 执行。
- **封存固件与域文件防私改硬红线**：摘要与内容寻址统一用 16 位十六进制（`sha256[:16]`），新卡默认用 `compact_hash`（同号冲突经 `ops --mode resolve-id-conflict` 修复）。`runtime/` 为只读纯文件微内核（与 `GewuSpace/packages/registry.json` 双向哈希锁定）；`DOMAIN.md`、`schema/*.yaml`、`schema/rules.star`、手册与无状态 `tools/hooks` 归业务域演进。**业务执行态严禁私改域文件**：业务任务期间**严禁 Agent 未经人类显式指令私自修改受控域资产**（任何域的 `DOMAIN.md`、`AGENTS.md`、`schema/*`、`tools/`、`hooks/`、`rubrics/`、`skills/`、`rules/`、`templates/` 或共享 `packs/`，仅允许按规范沉淀 `usecases/*.md`）；遇门禁报错、步数超限或工具缺陷**必须立即停手向人类汇报根因**，严禁热改规则或脚本绕过门禁。空间可通过 `./gewu.command space governance --domain-files-guard strict --by User`（单调只收紧）与 `./gewu.command space seal-domain <Domain|all> [--lock] --by User` 开启执行前受控资产哈希强校验（违规即 `E_DOMAIN_ASSETS_TAMPERED` 熔断）；仅人类显式授权维护时可改非 `runtime/` 资产并重封基线，打包发布时由人类裁决 `--adopt-online` 或 `--use-release`。
- **分级验收要求**：**L1** 单步操作凭内置校验 `ok: true` 交付；**L2** 局部修改核对 `[QA_GATE]` / `[DELIVERY_GATE]` 与零路径泄露；**L3** `GewuSpace/tools/` 或根网关局部修改执行 `./gewu.command forge test --scenario space` 与 `./gewu.command space doctor`，母机工坊、微内核源码或正式封存发布前须通过 `./gewu.command forge test --scenario release` 与 `./gewu.command space doctor`，新域定版须通过 `forge certify` 并经人类签批。
- **统一网关与安全边界**：统一经 `./gewu.command <domain|space|pkg|volumes> ...`（Windows 用 `.\gewu.cmd`）调用；禁止用 `ls`、`find`、`rm`、`mv`、`grep` 绕过受控网关；禁止手改封存 `runtime/`、`.local/` 与 `.runtime/`；`GewuSpace/` 与输出回执严禁出现宿主机绝对物理路径。遇 `GUARD: PARAM_FIX` 按 `recovery_argv` 修正，遇 `GUARD: INPUT_REQUIRED` 或 `GUARD: HALTED` 停手汇报。
- **Agent 执勤身份与单调治理基线**：治理基线存于 `GewuSpace/policies/governance.yaml`（只收紧不降级），会话态存于 `.runtime/identity/`。新会话先调 `./gewu.command whoami`，再执行 `checkin --client <1-22|client> [--custom-client <名称>] [--model <模型短名>] [--role main|reviewer|worker|planner]` 领取英文代号（接班用 `--resume <代号> [--badge <工牌>]`）；无会话 ID 终端携带 `--actor <代号>` 或 `GEWU_ACTOR` 通行。人类可经 `identity-mode` 或 `space governance` 切换守卫模式及域级人类管控等级（`--human-control-level delegated|human_only|inherit [--domain <域>]`，`delegated` 允许 Agent 奉命代执行并记入 `admin-audit.jsonl`，`human_only` 强制人类终端亲签，严禁 Agent 降级）；防跨进程冒签与口令强控签批须开启 `--require-badge on` 与 `admin init`。
- **人类选择题明文格式化规范**：发起选择题（A/B/C 裁决、方案取舍与分流确认）时，一律在对话正文或共创文档中以结构化明文 Markdown 清晰列出背景及 `A`、`B`、`C` 选项（标明推荐项及业务后果）供用户自由回复（如 `1A 2B`），**禁止调用客户端弹出式选择框**（如 `ask_question` 等弹窗控件）。
- **代码、微内核源码与分域数据卷 Git 纪律**：外层代码、空间配置与技能包仓变更走 `GewuTicket` `SYS` 工单同频（确认干净基线与授权 → 记 `start_commit` 与 `write_scope` → `pre_review_status=approved` → 测试与 `validate-commit` → 填 `finish_commit` 结单）；凡涉及修改 `kernel` 微内核源码（`GewuForge/substrate/kernel/`、`GewuForge/runtime/kernel/` 或业务域 `runtime/kernel/`），无论是否授予 `mandate` 或 `delegated`，**必须由人类亲自批签** `SYS` 工单预审及母机发布签批，严禁 Agent 自决或互批。各域数据卷 `<Domain>-data/.git` 由本域 `tools/volume_git.py` 一域一仓自治。环境初始化见 [安装手册](INSTALL.md)。

<!-- forge:gewuaudit:entry -->
## GewuAudit 域入口（格物空间与工作舱专项安全合规审计工作舱）

- **域入口与总纲**：[GewuAudit/AGENTS.md](GewuAudit/AGENTS.md) · [GewuAudit/DOMAIN.md](GewuAudit/DOMAIN.md)
- **标准命令**：`./gewu.command audit status | describe | search | put | query | trash | gate | tool | ops`
<!-- /forge:gewuaudit:entry -->

<!-- forge:gewu-forge:entry -->
## GewuForge 域入口（格物微内核造域母机与包管理工坊）

- **域入口与总纲**：[GewuForge/AGENTS.md](GewuForge/AGENTS.md) · [GewuForge/DOMAIN.md](GewuForge/DOMAIN.md)
- **标准命令**：`./gewu.command forge status | describe | search | put | query | trash | gate | tool | ops`
<!-- /forge:gewu-forge:entry -->

<!-- forge:gewuproduct:entry -->
## GewuProduct 域入口（格物产品设计与研发交接工作舱）

- **域入口与总纲**：[GewuProduct/AGENTS.md](GewuProduct/AGENTS.md) · [GewuProduct/DOMAIN.md](GewuProduct/DOMAIN.md)
- **标准命令**：`./gewu.command product status | describe | search | put | query | trash | gate | tool | ops`
<!-- /forge:gewuproduct:entry -->

<!-- forge:gewu-ticket:entry -->
## GewuTicket 域入口（格物多主体协同与门禁工单域）

- **域入口与总纲**：[GewuTicket/AGENTS.md](GewuTicket/AGENTS.md) · [GewuTicket/DOMAIN.md](GewuTicket/DOMAIN.md)
- **标准命令**：`./gewu.command ticket status | describe | search | put | query | trash | gate | tool | ops`
<!-- /forge:gewu-ticket:entry -->

<!-- forge:gewuresearch:entry -->
## GewuResearch 域入口（格物深研知识工程与自治深研工作舱）

- **域入口与总纲**：[GewuResearch/AGENTS.md](GewuResearch/AGENTS.md) · [GewuResearch/DOMAIN.md](GewuResearch/DOMAIN.md)
- **标准命令**：`./gewu.command research status | describe | search | put | query | trash | gate | tool | ops`
<!-- /forge:gewuresearch:entry -->

<!-- forge:gewucompile:entry -->
## GewuCompile 域入口（格物神经符号语义编译工作舱）

- **域入口与总纲**：[GewuCompile/AGENTS.md](GewuCompile/AGENTS.md) · [GewuCompile/DOMAIN.md](GewuCompile/DOMAIN.md)
- **标准命令**：`./gewu.command semc status | describe | search | put | query | trash | gate | tool | ops`
<!-- /forge:gewucompile:entry -->

<!-- forge:gewueval:entry -->
## GewuEval 域入口（格物域内 Agent 与 LLM 评测工作舱）

- **域入口与总纲**：[GewuEval/AGENTS.md](GewuEval/AGENTS.md) · [GewuEval/DOMAIN.md](GewuEval/DOMAIN.md)
- **标准命令**：`./gewu.command eval status | describe | search | put | query | trash | gate | tool | ops`
<!-- /forge:gewueval:entry -->
