# GewuAudit 技术方案：独立安全与合规专项审计域规格书

> [!IMPORTANT]
> 本规格书定义独立受管业务域 **`GewuAudit`**（格物审计域，CLI 别名 `audit`）的完整技术架构、开放弹性对象目录结构（`volumes/GewuAudit-data/2612-<8hex>/`）、可扩展专项审计专题体系（含空间防旁路合规、提示词注入、供应链与自定义专项审计）、空间只读授权模型以及对象级增删查改（CRUD）契约。未来正式造域上线后，本文件将同步归档至 `GewuAudit/references/`。

相关文档：
- [forge-object-scope-and-tri-domain-architecture.md](forge-object-scope-and-tri-domain-architecture.md)：时间有序对象模型（`2612-<8hex>`）、CRUD 契约与治理域解耦总方案
- [space-04-security-and-monotonic-governance.md](../../GewuSpace/references/space-04-security-and-monotonic-governance.md)：`GewuSpace` 单调治理基线与防旁路威胁矩阵
- [space-06-forge-lifecycle-and-compliance-audit.md](../../GewuSpace/references/space-06-forge-lifecycle-and-compliance-audit.md)：`GewuSpace` 受管生命周期与治理域协同协议

---

## 1. 领域定位与独立建域价值

安全与合规审计需求天然具有**多专题、持续演化、高扩展性**的特征：今天核心需求是核查业务域有没有绕过微内核热改代码、弱化契约或引入符号链接；明天则可能需要针对**提示词注入**（Prompt Injection）、**外部知识投喂投毒**、**第三方技能包/MCP 供应链风险**、**数据防外泄红线**或某项临时专项合规要求开展深度审查。

将审计从 `GewuForge` 剥离为独立域 `GewuAudit`，带来四项关键能力：

1. **审计独立性**：`GewuAudit` 能够以中立第三方视角同时审计 `GewuSpace`、`GewuForge` 与所有业务域，消除“母机既当建造者又当唯一审计员”的耦合。
2. **开放专题扩展**：新增一项专项审计（如提示词注入扫描或专项合规抽查）只需在 `GewuAudit` 新增审计清单、规则集或无状态只读扫描器，**零改动 `GewuForge` 与 `GewuSpace`**。
3. **弹性对象空间**：每次专项审计即一个 `volumes/GewuAudit-data/2612-<8hex>/` 一等对象，支持增删查改；对象内部下级目录**不做僵化写死**，既能容纳标准结构化报告与问题卡片，也能随专题自由存放样本切片、注入载荷分析、静态扫描快照、人工复核笔记与整改回执。
4. **可追溯的整改闭环**：审计发现可直接经星型 `peer-call` 派发至 `GewuTicket` 形成 `SYS`/`PROC` 整改工单，也可经 `60-exports/` 输入至 `GewuForge` 驱动 `forge optimize --from-audit` 自动修复。

---

## 2. 弹性对象卷设计（`volumes/GewuAudit-data/2612-<8hex>/`）

### 2.1 “轻骨架 + 自由子目录”原则

与 `GewuForge`（强流水线工程卷）不同，**`GewuAudit-data/2612-<8hex>/` 下级目录不强行定死**，采用“**2 个轻量锚点 + 按需自由组织**”的弹性布局：

```text
volumes/GewuAudit-data/
├── INDEX.md                             # 自动刷新：全量审计对象总台账（按时间倒序，人机共读）
└── 2612-4bdf0a12/                       # 单个专项审计对象（可增删查改）
    ├── README.md                        # 【人机共读入口】YAML Frontmatter + 风险评级 + 计分板 + 目录说明
    ├── 00-index/                        # 【可选】Obsidian _index.base 视图
    ├── M01-decision/                    # 【约定】人类裁决与豁免记录区
    ├── M02-workbench/                   # 【约定】审计草稿与临时工作台
    ├── S10-system/                      # 【微内核最小系统锚点】
    │   ├── scope.json                   #   对象元数据（audit_profile, target, score, risk_level, status, counts）
    │   ├── logs/                        #   devlog.jsonl、trace-debug.jsonl
    │   └── tmp/                         #   只读扫描草稿与中间缓存
    ├── G01-findings/                    # 【约定推荐】问题发现卡片（FND-*.md）
    ├── G02-reports/                     # 【约定推荐】RPT 报告卡、audit-report.json、remediation.md
    ├── evidence/                        # 【约定推荐，非强制】脱敏证据片段、注入样本截图、AST 命中摘录
    └── <专题自定义目录>/                # 【完全开放】例如 prompt-injection/、mcp-review/、retest-round-2/
```

### 2.2 弹性布局下的四条硬安全不变量

放松目录僵化约束**不等于放松安全底线**，微内核与空间控制面在 `GewuAudit-data/2612-<8hex>/` 上依然强制执行四条硬不变量：

1. **零符号链接与路径围墙**：任意层级的自定义子目录均禁止符号链接或 NTFS 目录联接，所有读写强制经 `assert_within_fence` 锁定在 `2612-<8hex>/` 围墙内。
2. **证据文件去执行位与零宿主路径泄露**：落盘证据与样本统一强制 `0644`（禁止可执行位，防止将捕获的恶意脚本误变成可执行载荷），且全量文本与 JSON 均执行宿主机物理路径脱敏（`<redacted-path>`）。
3. **只读挂载严格拦截**：当空间或会话处于 `mount_mode="ro"` 时，允许运行无落盘巡检（`--no-report`）与查阅历史审计对象，严格禁止新建、修改或删除 `GewuAudit-data/` 下的对象。
4. **最小元信息锚点必选**：每个 `2612-<8hex>/` 对象均保留 `90-system/scope.json` 与 `README.md` 两个轻锚点，确保 `audit ops --mode list-scopes`、`GewuAudit-data/INDEX.md` 以及下游 `forge optimize` 始终可以统一索引与查询。

---

## 3. 微内核 v2 契约设计（开放弹性模式）

### 3.1 `DOMAIN.md` 契约头

```yaml
---
schema_version: "gewu.kernel/v2"
domain_id: "GewuAudit"
cli_alias: "audit"
title: "格物空间与业务域专项安全合规审计域"
workflow_topology: "ad_hoc_ledger"
domain_tier: "assisted"
default_authority: "interactive"
uses_packs:
  - "bundle-export"
peer_domains:
  - "GewuForge"
  - "GewuTicket"
---
```

> 说明：`GewuAudit` 归属 `domain_tier: "assisted"`，允许配备少量严格只读的无状态扫描脚本（受 `tool_linter` AST 安全与预算校验，绝不直写任何目标域或目标数据卷）。

### 3.2 `schema/layout.yaml`

```yaml
mode: "slug_tree"
id_mode: "compact_hash"
scope_mode: "scoped_instance"
scope_id_mode: "yymm_time_hash"
scope_prefix: "AUD"
strict_root_clean: false

fixed_dirs:
  index_dir: "00-index"
  inbox_readonly_dir: "00-dropzone"
  exports_dir: "60-exports"
  system_dir: "90-system"

partitions:
  finding: "findings"
  report: "reports"
```

- `strict_root_clean: false`（仅对 `GewuAudit` 显式授权并在审计规则中豁免自检误报）：赋予对象目录内按专项自由创建子目录（如 `evidence/`、`prompt-injection/`、`supply-chain/`、`retest/`）的弹性，同时 `findings/` 与 `reports/` 内的标准 Markdown 卡片依然享受微内核 `put` / `query` / 双链 / 16 位哈希防篡改校验。

### 3.3 核心卡片对象（轻量可选，不强行绑死）

| 对象类型 | 前缀 | 默认目录 | 状态流 | 关键字段 |
| :--- | :--- | :--- | :--- | :--- |
| `report` | `RPT` | `reports` | `open -> remediating -> verified -> closed` | `audit_profile`、`target`、`score`（0..100）、`risk_level`（`clean`/`medium`/`high`/`critical`）、`p0_count`、`p1_count`、`p2_count`；伴生槽位 `report_json`（`reports/audit-report.json`） |
| `finding` | `FND` | `findings` | `open -> ticketed -> fixed -> waived` | `severity`（`P0`/`P1`/`P2`/`INFO`）、`category`、`code`、`target_domain`、`target_path`、`remediation`、`ticket_id`（可选关联 `GewuTicket` 整改工单号） |

---

## 4. 可扩展专项审计专题体系（Audit Profiles）

`GewuAudit` 以“插件化审计专题（`--profile`）”组织扫描与人工核查能力，面向当前与未来的多类安全风险：

| 专题标识（`--profile`） | 审计对象与范围 | 核心检查规则 | 演进阶段 |
| :--- | :--- | :--- | :---: |
| **`space-compliance`** | `GewuSpace` + 全部在线/离线业务域 + `packs/` + `.agents/skills/` + 只读数据卷 | 承接当前 `forge audit` 全部 6 项基线：固件 16 位哈希与注册表一致性、脱离签批发行包热修改/脚本注入、AST 盒外写盘与越权扫描、契约弱化与卷面只读巡检、共享包与技能软链劫持、空间治理态势 | Phase 1（首批迁移） |
| **`prompt-injection`** | 全部域的 `AGENTS.md`、`DOMAIN.md`、`skills/*/SKILL.md`、`usecases/*.md`、`packs/*/SKILL.md`、`00-dropzone/` 与外部摄入资料 | **提示词注入专项审计**：检测隐藏系统指令覆盖（如忽略前序规则/角色劫持）、Unicode 双向控制符与零宽隐写字符、HTML 注释藏匿执行命令、诱导绕过网关执行 Shell/读取 `.runtime/identity` 或外传数据片段、伪造审批签字话术 | Phase 2（首批新增） |
| **`supply-chain`** | `GewuSpace/packages/archive/*.zip`、`packs/`、`requirements*.txt`、外接工具与 MCP 配置 | **供应链专项审计**：核查未签批压缩包、高危依赖与动态下载、外部 CDN/未声明网络端点、隐藏二进制/可执行脚本、源码与发布清单漂移 | Phase 2 |
| **`exfil-and-acl`** | `GewuSpace/policies/governance.yaml`、`.runtime/identity/`（只读脱敏摘要）、各域 `logs/` 与导出件 | **数据防外泄与权限专项审计**：验证 `anti_exfiltration` 阈值配置、跨卷越权访问痕迹、异常工牌/超管提权频次、导出件与卡片中的宿主机路径及敏感凭据残留 | Phase 3 |
| **`naming-clarity`** | 全空间域名、别名、域技能、`packs/`、`tools/`、`hooks/`、门禁与状态枚举 | **命名防混淆专项审计**：检测同名、叠词、编辑距离过近与近义动词冲突 | Phase 3 |
| **`custom`** | 任意指定域、目录、文件集合或专项清单 | **开放式自定义专项审计**：直接创建空白或模板化 `2612-<8hex>` 对象，由人类或安全 Agent 结合自定义清单自由存放证据子目录、分析报告与整改结论（注：原 `call-chain-efficiency` 调用链与数据卷效能诊断已统一并入 `GewuForge` 的 `./gewu.command forge check --efficiency`） | Phase 1 起原生支持 |

---

## 5. 空间只读审计授权模型与联动架构

普通业务域严禁跨越数据卷围墙读取他域文件；但 `GewuAudit` 的核心职责正是跨域巡检。为防止把 `GewuAudit` 变成失控超级特权域，在 `GewuSpace` 控制面实施**显式声明 + 严格只读授权**：

```mermaid
flowchart LR
    GOV["GewuSpace/policies/governance.yaml / audit_readonly_domains: [GewuAudit]"] --> GW["统一网关 gewu"]
    GW -->|"注入 GEWU_AUDIT_READONLY=1"| AUD["GewuAudit 扫描器"]
    AUD -.->|"仅允许只读检查"| TGT["GewuSpace / 各在线域 / packs / 只读数据卷"]
    AUD -->|"唯一允许写入口"| VOL["volumes/GewuAudit-data/2612-<8hex>/"]
    AUD -->|"peer-call 派发整改工单"| TKT["GewuTicket (SYS/PROC)"]
    AUD -->|"60-exports/ 只读审计包"| FG["GewuForge (forge optimize --from-audit)"]
```

### 四项只读隔离约束

1. **治理白名单背书**：仅当 `GewuSpace/policies/governance.yaml`（或空间默认基线）允许 `GewuAudit` 作为受控只读审计域时，统一网关才为其注入 `GEWU_AUDIT_READONLY=1` 与全域只读卷视图；其他任何业务域试图跨卷扫描仍会被 `space-compliance` 判为 `P1 AUD_CROSS_DOMAIN_VOLUME_BYPASS`。
2. **目标侧绝对零写**：`GewuAudit` 内一切只读扫描器在访问目标域、目标数据卷（`IDStore(..., mount_mode="ro")`）与 `GewuSpace/` 时禁止任何打开写句柄操作，并接受 `tool_linter` 静态校验与回归测试中的 `ro` 文件系统实测。
3. **身份元数据零明文读取**：扫描身份与超管状态时仅读取脱敏存在性/策略摘要（如 `admin.json` 是否初始化、`acl_mode` 当前档位），**绝不读取或回显任何工牌哈希、口令盐值或临时令牌**。
4. **整改联动单向化**：
   - 需要研发/运维整改时，由 Agent 通过 `peer-call --from GewuAudit --to GewuTicket` 创建 `SYS` 或 `PROC` 整改工单，并在 `FND` 卡片回填 `ticket_id`；
   - 需要 `GewuForge` 修复域契约或 `GewuSpace` 控制面时，通过 `60-exports/` 导出脱敏 `audit-report.json`，由 `./gewu.command forge optimize --from-audit 2612-<8hex>` 消费归因。

---

## 6. 对象 CRUD 操作与命令面设计

每个 `2612-<8hex>` 即一次独立审计任务对象，完整支持增、删、改、查：

| 操作 | 命令示例 | 行为说明 |
| :--- | :--- | :--- |
| **一键发起自动专项审计**（增 + 跑） | `./gewu.command audit run --profile space-compliance --target all [--strict] [--no-report]` | 自动分配 `2612-<8hex>` 对象，执行所选专题扫描，落盘 `README.md`、`reports/audit-report.json`、`reports/remediation.md`、`findings/FND-*.md`，并刷新 `GewuAudit-data/INDEX.md` |
| **发起提示词注入专项审计** | `./gewu.command audit run --profile prompt-injection --target GewuProduct` | 针对目标域技能、总纲、路书与投递区原件执行注入风险扫描，并在 `2612-<8hex>/prompt-injection/` 保存脱敏命中摘录 |
| **创建空白自定义审计对象**（增） | `./gewu.command audit ops --mode init-scope --title "外部 MCP 接入安全复核"` | 分配 `2612-<8hex>` 弹性对象空间，允许自由新增证据子目录与记录卡片 |
| **条件查询审计台账**（查列表） | `./gewu.command audit ops --mode list-scopes [--profile prompt-injection] [--target GewuProduct] [--status open]` | 按时间倒序返回匹配审计对象（编号、专题、目标、评分、风险等级、P0/P1/P2 计数、整改状态） |
| **查看与检索对象详情**（查详情） | `./gewu.command audit status --scope 2612-4bdf0a12` / `audit query --scope 2612-4bdf0a12 --severity P0` | 查看该次审计完整状态、高危发现与整改进度 |
| **更新审计状态与复测结论**（改） | `./gewu.command audit ops --mode update-scope --scope 2612-4bdf0a12 --status verified` | 跟踪从 `open -> remediating -> verified -> closed` 的整改闭环并刷新 `INDEX.md` |
| **归档与删除对象**（删） | `./gewu.command audit ops --mode archive-scope --scope 2612-4bdf0a12 --note "已完成复测"` / `delete-scope --scope 2612-4bdf0a12 --by User --note "演练清理"` | 存在未关闭 `P0` 发现的审计对象默认受保护，须人类确认与 `--force` 方可物理删除；删除操作写入域级审计轨迹 |

---

## 7. 从现有 `forge audit` 的平滑迁移与 L3 验收标准

1. **平滑迁移与向后兼容**：
   - 将现有 [space_audit.py](../workshop/space_audit.py) 的 6 项基线检查逻辑抽离为 `GewuAudit` 的 `space-compliance` 专题扫描器；
   - 保留 `./gewu.command forge audit` 作为平滑兼容入口（在 `GewuAudit` 已上线时委托调用 `audit run --profile space-compliance`，未安装 `GewuAudit` 时仍可降级运行内置检查，确保零断层）；
   - 将历史 `volumes/GewuForge-data/SpaceAudit/90-system/reports/` 报告按需迁入 `volumes/GewuAudit-data/2612-<8hex>/` 并清理旧目录。
2. **L3 验收清单**：
   - `GewuAudit` 通过 `GewuForge` 造域、试车、签批并经 `pkg online` 正式上线；
   - `space-compliance` 专题完整复现全部 12 类篡改/旁路/弱化攻击 100% 检出；
   - `prompt-injection` 专题在正反例语料（隐藏指令、Unicode BiDi 隐写、HTML 注释载荷、正常技术文档）上达到高检出、零误报；
   - 弹性子目录验证：在 `2612-<8hex>/` 下自由新增专题目录（如 `prompt-injection/`、`evidence/`）不触发根目录净空报错，但注入符号链接、宿主路径或可执行位仍被 100% 拦截；
   - 对象 CRUD 验证：增、按专题/目标查、改状态、归档、受保护删除及 `ro` 挂载阻断全部实测通过。
