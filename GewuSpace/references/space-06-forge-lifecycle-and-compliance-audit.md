# GewuSpace 架构规范（06）：母机受管生命周期与空间/业务域合规审计

本篇定义 `GewuForge` 对 `GewuSpace` 的全生命周期受管协议（创建、草拟、试车、优化、签批发布与原子无损升级），以及 `GewuForge` 面向空间与下属全部业务域的防旁路、完整性与安全合规审计体系（`./gewu.command forge audit`）。

---

## 1. `GewuSpace` 的母机受管生命周期

尽管 `GewuSpace` 在运行期完全独立于 `GewuForge` 与所有业务域，但它的工程演进与业务域一样，纳入 `GewuForge` 工程卷 `vol://GewuForge/GewuSpace/`（`10-discussion -> 20-mof -> 30-sandbox -> 40-releases -> 50-publish`）统一治理：

```mermaid
flowchart LR
    A["forge draft --target GewuSpace：草拟/导入 30-sandbox/XX/space_pkg + 静态核验"] --> B["forge trial --target GewuSpace：独立空工作区试车认证 + candidate_sha16"]
    B --> C["forge publish --target GewuSpace：人类签批封存 40-releases/vX + GewuSpace-vX.zip"]
    C --> D["forge upgrade-substrate --space：原子升级目标空间控制面并保留身份/策略/数据卷"]
    C --> E["forge publish --bundle workspace：打包完整空间包 + SPACE-BUNDLE-MANIFEST.json"]
    D --> F["forge audit：持续审计空间与全部业务域合规/安全/旁路"]
    F -->|"发现缺陷或演进需求"| G["forge optimize --target GewuSpace：聚合审计报告与轨迹并派生下一轮沙盘"]
    G --> B
```

### 受管生命周期命令契约

| 阶段 | 命令形态 | 核心行为与不变量 |
| :--- | :--- | :--- |
| **草拟 / 建沙盘** | `./gewu.command forge draft --target GewuSpace [--from-online] [--space-version <X.Y.Z>] [--sandbox <id>]` | 在 `vol://GewuForge/GewuSpace/30-sandbox/XX/space_pkg/` 净室装配空间控制面候选树（排除 `.runtime/`、`volumes/`、`archive/*.zip`），执行静态校验（必需文件、零符号链接、`py_compile`、`sh -n`、`CRLF/LF` 契约、零宿主机路径泄露、零反向依赖 `GewuForge/runtime`、`agent_identity._KNOWN_BOOL_FLAGS` 与微内核布尔开关对齐），并写入 `DSC`/`MOF` 卡片与 HMAC 沙盘印章。 |
| **沙盘试车认证** | `./gewu.command forge trial --target GewuSpace [--sandbox <id>]` | 校验沙盘防伪印章后，在**完全不包含 `GewuForge` 和任何业务域的独立临时空工作区**中加载 `space_pkg/`：实测 `space status`、`space doctor`（6/6）、`pkg list`、`volumes status`、单调 `ro` 挂载防提权与受控解锁、空工作区 `_init_core.discover_domains` 自举，实证运行时独立性；计算 16 位 `candidate_sha16` 并写入 `trial-report.json`，将 `MOF` 推进至 `certified`。 |
| **审计归因优化** | `./gewu.command forge optimize --target GewuSpace [--audit-scope SpaceAudit] [--trial full]` | 读取 `vol://GewuForge/<AuditScope>/90-system/reports/latest-audit.json` 中的空间与跨域审计发现，生成结构化优化清单 `optimization-report.json` 与讨论记录，自动派生下一轮沙盘 `30-sandbox/XX+1/space_pkg/`，支持联动 `--trial full` 复验。 |
| **签批定版发布** | `./gewu.command forge publish --target GewuSpace --expected-sha <sha16> --by <签批人> --note "<说明>" [--pack-only]` | 核验人类签批、超管权限与试车 `candidate_sha16`，净室封存 `40-releases/vX/` 与 `SPACE-RELEASE-MANIFEST.json`（全文件 16 位哈希），并产出独立控制面升级包 `50-publish/GewuSpace-vX.zip`。需要连同预置业务域整包克隆新空间时，继续使用 `forge publish --bundle workspace [--with-domains ...] [--space-name ...] [--require-sealed] [--deploy-to ...]`。 |
| **无损原子升级** | `./gewu.command forge upgrade-substrate --space [--from <GewuSpace-vX.zip>] [--target-workspace <dir>]` | 对输入升级包做 Zip-Slip 与 `SPACE-RELEASE-MANIFEST.json` 全量验签；备份目标空间旧控制面后，原子更新 `gewu`、`gewu.command`、`gewu.cmd`、`.gitattributes`、`GewuSpace/tools/`、`GewuSpace/references/`、`GewuSpace/README.md`、`GewuSpace/release-note.md` 及 `SPACE.md` 的 `space_version`，**100% 原样保留目标空间身份与业务数据**（含 `space_id`、`space_name`、`space_fingerprint`、`default_mount_mode`、`policies/governance.yaml`、`packages/`、`catalog/`、`packs/` 与 `volumes/`）；升级后自动执行 `space doctor`（6/6）冒烟，失败整体回滚。 |

---

## 2. 空间与业务域防旁路合规审计（`./gewu.command forge audit`）

为及时发现用户或 Agent 为满足临时需求而**旁路修改业务域、脱离微内核与空间控制面监控、破坏封存完整性或引入安全漏洞**的行为，`GewuForge` 提供专用审计引擎 `GewuForge/workshop/space_audit.py`，通过根网关 `./gewu.command forge audit` 调用。

### 2.1 合规与防旁路检查矩阵

| 审计维度 | 检查标识 | 重点识别的违规与旁路行为 | 典型级别 |
| :--- | :--- | :--- | :---: |
| **封存固件与台账完整性** | `firmware_integrity` | `runtime/` 文件与 `substrate-manifest.json` 哈希不符、未登记内核文件、符号链接、注册表 `firmware_files_sha16` 失配、相对 `substrate/kernel/` 固件版本滞后、注册表幽灵活跃域或工作区未登记影子域。 | `P0` / `P1` |
| **脱离母机热补丁检测** | `release_integrity` | 对比在线域及 `disabled/` 离线域与归档 `.zip` 内 `RELEASE-MANIFEST.json`：识别私自修改 `tools/*.py` / `hooks/*.py` / `DOMAIN.md` / `schema/*.yaml` / `schema/rules.star`、注入未登记脚本文件、删除受管文件，或在 `require_sealed_releases: true` 下存在未签批域。 | `P0` / `P1` |
| **内核与空间监控旁路扫描** | `kernel_bypass_and_ast` | 重跑 `tool_linter` AST 安全与预算扫描（拦截直写数据卷、探针写盘、禁用危险模块、`eval/exec`、`shell=True`、命名违规与脚本膨胀）；进一步扫描跨域直访 `volumes/<Other>-data`、域内 `import GewuSpace`、篡改 `.runtime/identity/` 或 `policies/governance.yaml`、硬编码私钥/令牌、外部 CDN 引用、宿主机路径泄露与目录符号链接。 | `P0` / `P1` / `P2` |
| **契约、规则与卷面一致性** | `contract_and_gates` | 执行微内核 `load_and_lint_domain` 校验 `schema/*.yaml` 与 `schema/rules.star` 沙箱；识别被私自弱化的 `strict_root_clean: false` 或 `strict_fields: false`、缺失 `uses_packs`；以**纯只读模式**（`mount_mode="ro"`）扫描各域数据卷，拦截人工私建未知目录、卷内符号链接与绕过 `put` 手改导致的损坏卡片。 | `P0` / `P1` / `P2` |
| **共享技能包与发现链接安全** | `packs_and_skills` | 检查 `packs/*/` 零符号链接、`PACK.yaml` / `SKILL.md` 完整性及脚本 AST 安全；检查 `.agents/skills/` 防止越界软链劫持、实体目录占位或失效死链。 | `P0` / `P1` / `P2` |
| **空间控制面态势与卫生** | `space_control_plane` | 校验 `GewuSpace/SPACE.md`、`governance.yaml`、`sources.yaml`、`volumes-registry.json`、`references/` 与 `SPACE-BUNDLE-MANIFEST.json` 收口状态；检出根 `AGENTS.md` 受管锚点损坏、弱安全态势（如 `acl_mode != off` 但未初始化超管口令、`identity_mode: auto`）及 `GewuSpace/tools/` 语法/行尾/路径泄露。 | `P0` / `P1` / `P2` |

### 2.2 报告落盘契约与整改建议

- **落盘位置**：默认写入 `GewuForge` 数据卷 `vol://GewuForge/<Scope>/90-system/reports/`（全空间审计默认 `Scope = SpaceAudit`，指定 `--target <Domain>` 时默认 `Scope = <TargetDomain>`）：
  - `AUDIT-<YYYYMMDDTHHMMSSZ>-<sha8>.md`：面向人类与 Obsidian 的完整审计报告（总体评分、风险等级、分域计分板、Mermaid 汇总、逐项问题证据与可执行整改命令）；
  - `AUDIT-<YYYYMMDDTHHMMSSZ>-<sha8>.json`：面向 `forge optimize` 与自动化流水线的结构化报告；
  - `latest-audit.md` / `latest-audit.json`：最新审计结果指针副本。
- **合规与只读兼容**：`90-system/reports/` 严格位于 `GewuForge/schema/layout.yaml` 的合法目录边界内（满足 `strict_root_clean: true` 且纳入 `GewuForge-data/.git` 追踪），且不污染 `10-discussion` / `20-mof` 造域门禁卡片。传入 `--no-report` 可在纯只读（含 `ro` 挂载）环境下零写盘执行审计；传入 `--strict` 在存在任意 `P0` 或 `P1` 问题时返回非零退出码（`2`），便于接入 CI 门禁。
- **零路径泄露**：所有落盘报告与控制台回执均经过 `redact_host_paths` 脱敏，100% 不包含宿主机绝对物理路径。

---

## 3. 演进架构：双域解耦治理（`GewuForge` × `GewuAudit`）与空间授权协议

为兼顾运行期最小权限隔离、沙盘实境试车零污染与专项安全审计（如提示词注入、供应链投毒、数据防外泄等）的开放扩展，空间治理域层采用 `GewuForge` 与 `GewuAudit` 双域平级架构，统一采用时间有序 **`2612-<8hex>` 对象卷**并支持标准化增删查改（CRUD）：

```mermaid
flowchart LR
    SP["GewuSpace 控制面：governance.yaml + 网关 gewu + ACL"]
    FG["GewuForge (forge)：volumes/GewuForge-data/2612-<8hex>/ (含 companion + trial 沙盘挂载)"]
    AU["GewuAudit (audit)：volumes/GewuAudit-data/2612-<8hex>/"]
    DM["在线业务域群：GewuTicket / GewuProduct / GewuAtlas"]

    SP ==>|"身份/ACL/固件校验"| FG
    SP ==>|"显式只读审计背书"| AU
    AU -.->|"受控只读扫描 (禁跨卷写)"| SP
    AU -.->|"受控只读扫描 (禁跨卷写)"| DM
    AU -->|"审计报告 / 整改反馈"| FG
```

### 3.1 `GewuSpace` 控制面配合的三项轻量治理契约

1. **只读跨域审计白名单**（`policies/governance.yaml`）：配置项 `audit_readonly_domains: ["GewuAudit"]`。统一网关仅对命中该白名单且通过 16 位固件验签的审计域注入 `GEWU_AUDIT_READONLY=1` 与全域只读视图，确保 `GewuAudit` 对目标域与目标数据卷严格零写权限，同时阻止其他业务域借道跨卷读取。
2. **分层 ACL 基线**（`acl_mode: isolate`）：默认对普通业务 Agent 授予各自业务域及活跃沙盘试车挂载卷读写权限（含试车期间 `forge trial record` 问题记录），对 `GewuAudit` 与 `GewuForge` 工程控制操作默认保持只读权限（防止越权改母机或发包）。
3. **沙盘试车挂载与兼容路由**：`GewuForge` 通过 `forge trial start` 将 `30-sandbox/XX/domain_pkg` 临时暴露至工作区 `AGENTS.md` 与 `.agents/skills/`，试车完成后经 `forge trial teardown` 干净拆除；`./gewu.command forge audit` 保留为空间合规快检兼容入口。

### 3.2 完整子域技术规格索引

- 总架构与 `2612-<8hex>` 对象 CRUD 规范：[forge-object-scope-and-tri-domain-architecture.md](../../GewuForge/references/forge-object-scope-and-tri-domain-architecture.md)
- `GewuAudit` 独立安全与合规专项审计域规格书：[domain-spec-gewu-audit.md](../../GewuForge/references/domain-spec-gewu-audit.md)
