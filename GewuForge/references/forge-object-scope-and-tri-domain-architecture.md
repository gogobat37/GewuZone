# GewuForge 架构方案：时间有序对象卷（`2612-<8hex>`）、沙盘实境试车与 Forge / Audit 双治理域设计

> [!IMPORTANT]
> 本方案确立格物治理域层的统一对象存储模型与职责切分：取消 `10-forge/` 额外嵌套，将 `GewuForge`（造域发包、伴游录制与沙盘实境试车挂载）与 `GewuAudit`（安全与合规专项审计）划分为两个平级独立受管域；两域统一以**时间有序 `2612-<8hex>` 对象目录**作为一等作用域实例，原生支持标准化增删查改（CRUD）与星型单向协同，且**不破坏封存微内核窄腰与存量业务域数据卷布局**。

相关文档：
- [domain-spec-gewu-audit.md](domain-spec-gewu-audit.md)：`GewuAudit` 独立安全与合规专项审计域完整技术方案
- [kernel-03-data-and-orchestration-protocol.md](kernel-03-data-and-orchestration-protocol.md)：文本载体分工、16 位哈希与 `schema/*.yaml` 契约规范
- [kernel-06-space-topology-and-communication.md](kernel-06-space-topology-and-communication.md)：单一同构空间与星型 `peer-call` 协同拓扑
- [kernel-10-companion-workflow-recording-and-synthesis.md](kernel-10-companion-workflow-recording-and-synthesis.md)：伴游录制语义事件与宣言式编译协议
- [space-01-architecture-and-governance-boundary.md](../../GewuSpace/references/space-01-architecture-and-governance-boundary.md)：`GewuSpace` 空间总体架构与治理边界
- [space-06-forge-lifecycle-and-compliance-audit.md](../../GewuSpace/references/space-06-forge-lifecycle-and-compliance-audit.md)：`GewuSpace` 受管生命周期与双治理域协同协议

---

## 1. 演进动机与核心架构决策

早期版本将「造域工程卷」「伴游录制」「试车观测」与「安全合规审计」全部收敛在 `GewuForge` 单域内部，并以 `<TargetDomain>` 作为 `volumes/GewuForge-data/` 的一级目录名。在真实高频使用中暴露出四类结构性摩擦：

1. **零起手命名摩擦**：用户从零孵化一个业务域时，典型流程是“先口述需求 / 丢入参考文档 / 从伴游轨迹出发 → 边聊边收敛 → 可能中途改名甚至半路放弃”。强迫在第 1 步确定最终 PascalCase `<TargetDomain>` 导致起手成本高、放弃后残留尴尬的半成品域名目录、改名触发路径与双链断裂。
2. **多角色权限混杂**：日常伴游录制与试车评估需要向业务 Agent 或评审人员开放写权限，而母机发包/固件升级与全域合规审计属于高敏感控制操作；挤在同一域数据卷内难以在 `acl_mode: isolate` 下实现最小权限隔离。
3. **审计专题难以开放扩展**：合规审计不仅要覆盖固件与防旁路基线，后续还将演进出提示词注入（Prompt Injection）、供应链投毒、外泄红线、MCP/第三方脚本审查及自定义专项审计，挤在母机 `90-system/reports/` 下缺乏独立对象生命周期与灵活证据组织空间。
4. **避免破坏微内核目录扁平性**：若在 `GewuForge-data/` 下硬插 `10-forge/`、`20-companion/`、`30-audit/` 中间层级，既打破 `volumes/<Domain>-data/<Scope>/` 统一约定，又迫使微内核新增额外目录嵌套适配。

### 锁定的四项核心决策

| 决策项 | 目标形态 | 架构收益 |
| :--- | :--- | :--- |
| **治理域平级解耦与试车归核** | `GewuForge` 统一收口造域发包、Companion 伴游录制与 `forge trial` 沙盘实境试车挂载/拆除，`GewuAudit` 独立承担安全与合规专项审计 | 新域直接在 `30-sandbox/` 暴露给空间 Agent 试车并回收反馈，消除独立试车域跨卷同步开销，审计官与兵工厂职责分离 |
| **取消 `10-forge/` 中间层** | 两域全部直落标准平铺布局 `volumes/<Domain>-data/<ObjectId>/` | 100% 沿用微内核既有作用域围墙，零侵入 `GewuTicket` / `GewuProduct` / `GewuAtlas` 任何数据卷 |
| **统一 `2612-<8hex>` 对象主键** | 两个治理域的一级实例目录统一采用时间有序 `YYMM-<8hex>` 标识（例：`2612-4bdec4a3`） | 免预先起名、天然按时间排序、支持中途改名与无损放弃、所有对象具备统一 CRUD 生命周期 |
| **下级结构按域适度约束** | `GewuForge` 保持 `00-index..90-system` 工程流水线不变；`GewuAudit` 下级目录不强行写死，允许按专项审计自由扩展证据与报告结构 | 既守住造域发包与沙盘试车的确定性门禁，又赋予专项安全审计最大扩展弹性 |

---

## 2. 空间双治理域协同拓扑与信任边界

```mermaid
flowchart TB
    USR["人类 / Agent (经统一网关 ./gewu.command)"]

    subgraph SP["GewuSpace 薄控制面 (运行期独立 · 身份/ACL/单调治理/pkg)"]
        GW["统一网关总线 gewu + agent_identity + governance.yaml"]
    end

    subgraph GOV["治理域层 (平级独立 · 统一 2612-<8hex> 对象卷)"]
        FG["GewuForge (forge) / volumes/GewuForge-data/2612-<8hex>/ (含 companion + trial 沙盘暴露)"]
        AU["GewuAudit (audit) / volumes/GewuAudit-data/2612-<8hex>/"]
    end

    subgraph BIZ["在线业务域群 (GewuTicket / GewuProduct / GewuAtlas / ...)"]
        DM["受管业务域 + 各自 volumes/<Domain>-data/"]
    end

    USR --> GW
    GW --> FG
    GW --> AU
    GW --> DM

    FG -->|"发布 .zip / 升级 runtime 与 GewuSpace"| DM
    AU -.->|"受控只读扫描 (禁跨卷写)"| DM
    AU -.->|"受控只读扫描 (禁跨卷写)"| SP
    AU -->|"审计发现 JSON 反馈 / 整改工单"| FG
```

### 权限与信任链边界（安全红线）

1. **沙盘试车隔离暴露与认证印章留守 `GewuForge`**：`forge trial start` 将 `30-sandbox/XX/domain_pkg` 临时暴露至工作区 `AGENTS.md` 与 `.agents/skills/`，数据隔离在 `30-sandbox/XX/trial_data/` 并自动加指令记录反馈；决定 `forge publish` 能否放行的 `forge certify` 与 HMAC `candidate_sha16` 认证印章（使用 `GewuForge-data/<id>/90-system/tmp/.sb-seal.key`）由 `GewuForge` 自身签发与核验。
2. **只读跨卷审计授权由空间显式背书**：`GewuAudit` 需要只读核验 `GewuSpace/`、`packages/registry.json`、各在线域代码与只读数据卷；该只读扫描能力由 `GewuSpace` 在治理策略中显式授予 `GewuAudit`（`audit_readonly_domains: ["GewuAudit"]`），且硬约束 `GewuAudit` 对一切目标域及目标数据卷保持严格零写权限，仅可写入自身 `volumes/GewuAudit-data/2612-<8hex>/`。
3. **域间零代码耦合、零私自跨卷写**：`GewuAudit -> GewuForge / GewuTicket` 统一通过单向 `60-exports/` 只读交付包或声明在 `DOMAIN.md` `peer_domains` 中的单跳 `peer-call` 交互。
4. **`acl_mode: isolate` 推荐权限分级**：

| 域 | 普通业务 Agent | 评审 / 试车 Agent | 安全审计员 / 人类 |
| :--- | :---: | :---: | :---: |
| `GewuAudit` | `ro`（查阅自身相关审计报告） | `ro`（复核整改项） | `rw`（发起专项审计与结项） |
| `GewuForge` | `ro`（只读查卷，活跃试车挂载下可 `forge trial record` 记录反馈） | `ro` | `rw` + 超管口令（沙盘挂载、签批发布与升级） |

---

## 3. 时间有序对象标识（`YYMM-<8hex>`）精确规范

三个治理域的对象主键统一采用 `YYMM-<8hex>`（例如 `2612-4bdec4a3`），满足人类可读年月、机器纯十六进制标识、全文件系统安全以及**按目录名严格时间排序**四项要求。

### 3.1 位级编码规则（32-bit Time-Ordered Hex）

在前缀 `YYMM-`（UTC 两位年份 + 两位月份，如 `2612-`）已承载年月信息的基础上，后 8 位小写十六进制（32 bit）采用 ULID / UUIDv7 风格的位拼接：

- **高 22 bit**（bit 31..10）：本月 UTC 1 日 `00:00:00Z` 至今的精确秒数 `sec_in_month`。单月最长 31 天共 `2,678,400` 秒，严格小于 `2^22 = 4,194,304`（溢出零风险，完整覆盖秒级时间轴）。
- **低 10 bit**（bit 9..0）：密码学随机熵 `rand10 = secrets.randbits(10)`（每秒 1,024 个不撞名槽位）。
- **合成公式**：

```python
month_start = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
sec_in_month = max(0, int((now - month_start).total_seconds())) & 0x3FFFFF
packed = (sec_in_month << 10) | secrets.randbits(10)
object_id = f"{now.strftime('%y%m')}-{packed:08x}"
```

### 3.2 核心数学与工程不变量

1. **严格字典序即时间序**：ASCII 码中 `'0'..'9' < 'a'..'f'`，高位 22 bit 为零填充定长秒计数，因此任意两次创建时间相差 `>= 1` 秒的对象（跨秒、跨日、跨月、跨年至 2099 年），均有 `id_1 < id_2`；在 Finder、Obsidian、终端与 Git 中自然按创建时间排序。
2. **同秒防撞保证**：分配器在目标域数据卷目录下检测同名冲突；若同秒偶发碰撞，优先在低 10 bit 重抽随机位（最多 16 次），极端高并发下将 `packed` 递增 1 并确保单调不回退。
3. **无损时间反解**：任意给定 `YYMM-<8hex>`，均可离线还原精确至秒的 UTC 创建时间：`sec_in_month = int(hex8, 16) >> 10`，`created_utc = datetime(2000 + yy, mm, 1, tzinfo=timezone.utc) + timedelta(seconds=sec_in_month)`。
4. **正则校验规范**：标准格式为 `^[0-9]{4}-[0-9a-f]{8}$`，严格兼容微内核现有 `_validate_scope_id` 字符集（无 `/`、`\`、`..`、空白与保留前导字符 `.` / `_`）。

---

## 4. 对象一等 CRUD 生命周期契约

`2612-<8hex>` 在三个域中不是被动目录，而是具备完整增、删、改、查能力的一等作用域对象（Object Scope），统一通过微内核 `ops` 原语暴露：

| 操作 | 命令形态（以 `<alias>` 代表 `forge` / `trail` / `audit`） | 语义与安全护栏 |
| :--- | :--- | :--- |
| **增**（Create） | `./gewu.command <alias> ops --mode init-scope [--title "<简述>"] [--meta-json / --tags ...]` | 免传 `--scope`，微内核按 `scope_id_mode: "yymm_time_hash"` 自动签发新的 `2612-<8hex>`，写入 `90-system/scope.json` 并刷新域根 `INDEX.md`。`forge draft` / `trial start` / `audit run` 无 `--scope` 时亦可隐式创建。 |
| **查列表**（List / Query） | `./gewu.command <alias> ops --mode list-scopes [--status <状态>] [--target <域名>] [--kind <类型>] [--q <关键词>]` | 按时间倒序返回全部对象摘要（`id`、`title`、`status`、`target_domain`/`profile`、`created_at`、`updated_at`、`cards_count`），支持按状态/拟定域名/关键词过滤，兼顾纯只读（`ro`）。 |
| **查详情**（Read / Get） | `./gewu.command <alias> status --scope 2612-<8hex>` 与 `query --scope 2612-<8hex>` | 返回该对象内卡片统计、门禁进度、元数据与内容检索结果。 |
| **改元信息**（Update / Bind / Rename） | `./gewu.command <alias> ops --mode update-scope --scope 2612-<8hex> [--title "..."] [--status active\|abandoned\|archived] [--target-domain <Domain>]` | 更新对象标题、标签、生命周期状态或拟定绑定域名，同步刷新 `90-system/scope.json` 与域根 `INDEX.md`；不重命名物理目录，保证双链与 Git 历史零断裂。 |
| **软归档**（Archive / Abandon） | `./gewu.command <alias> ops --mode archive-scope --scope 2612-<8hex> --note "<原因>"` | 默认推荐的“下线”方式：将 `scope.json` 状态置为 `archived` 或 `abandoned`，保留历史溯源，在默认列表折叠（加 `--include-archived` 可查）。 |
| **删**（Delete） | `./gewu.command <alias> ops --mode delete-scope --scope 2612-<8hex> --by <操作者> --note "<原因>" [--force]` | **受控物理删除对象**：强制校验路径围墙、只读挂载拦截与防误删保护——若 `GewuForge` 对象已产生 `40-releases/vX/` 正式签批版本，或对象处于锁定态，默认拒绝物理删除（须人类/超管授权并显式 `--force`）；删除动作记入域级审计流水 `.scope-lifecycle.jsonl` 并刷新 `INDEX.md`。 |

### 微内核最小声明式增强设计（向后 100% 兼容）

为在三域统一落地该对象模型而**不引入 `scopes_dir` 复杂度**，`GewuForge/substrate/kernel/` 仅需三处轻量声明式扩展（预计净增 `<= 70` 行，微内核总规模约 `5,160 / 5,500` 行）：

1. **`schema/layout.yaml` 新增可选键 `scope_id_mode`**（枚举：`default | yymm_time_hash`，默认 `default`）：
   - 当域声明 `scope_id_mode: "yymm_time_hash"` 且未传 `--scope` 时，`resolve_volume_and_scope` 与 `ops --mode init-scope` 直接签发 `2612-<8hex>`。
   - 存量域（`GewuTicket` / `GewuProduct` / `GewuAtlas`）未声明该键，行为 100% 不变。
2. **增强 `ops --mode list-scopes`**：读取各作用域的 `90-system/scope.json`（含 `title`、`status`、`target_domain`、`kind`/`profile`、`updated_at`），默认按 `scope_id` 倒序输出并支持过滤参数。
3. **新增 `ops --mode update-scope | archive-scope | delete-scope`**：提供标准对象改、归档、受控删原语，严格校验 `mount_mode != "ro"`、路径围墙、`--by` 身份与防删已定版/锁定对象保护。

---

## 5. `GewuForge-data/2612-<8hex>/` 造域工程卷设计

`GewuForge` 取消 `10-forge/` 中间层级，直接以 `volumes/GewuForge-data/2612-<8hex>/` 存放每个造域工程项目，**下级 8 个标准目录与现行契约完全一致不变**：

```text
volumes/GewuForge-data/
├── INDEX.md                         # 自动维护：造域工程对象总台账（人机共读，按时间倒序）
└── 2612-4bdec4a3/                   # 单个造域项目对象（免预先起名，支持中途改名与放弃）
    ├── 00-index/                    #   项目主页与 Obsidian _index.base 看板
    ├── 00-dropzone/                 #   原始需求文档 / 外部资料 / 归档交接包
    ├── 10-discussion/               #   讨论收敛卡片（此时 target_domain 允许为空）
    ├── 20-mof/                      #   特性议案（收敛最终 target_domain 与 cli_alias）
    ├── 30-sandbox/                  #   隔离试车沙盘（01/domain_pkg + trial_data）
    ├── 40-releases/                 #   净室定版（v1/RELEASE-MANIFEST.json）
    ├── 50-publish/                  #   签批压缩包（<TargetDomain>-v1.zip）
    └── 90-system/                   #   scope.json、devlog.jsonl、.sb-seal.key、锁与状态
```

### 5.1 `90-system/scope.json` 元数据契约

```json
{
  "schema": "gewu.forge-project/v1",
  "scope_id": "2612-4bdec4a3",
  "title": "法务合同审查域孵化",
  "project_status": "drafting",
  "target_domain": "GewuContract",
  "cli_alias": "contract",
  "target_kind": "domain",
  "source_trial_id": "2612-4bdec105",
  "latest_sandbox": "02",
  "latest_release": "v1",
  "created_at": "2026-12-15T09:17:37Z",
  "updated_at": "2026-12-15T10:05:12Z",
  "created_by": "User"
}
```

- `target_kind` 枚举：`domain`（业务域）｜`space`（`GewuSpace` 控制面）｜`forge_self`（母机自举）｜`workspace_bundle`（整空间打包）。
- `project_status` 枚举：`exploring`（讨论探索中，可无域名）｜`drafting`（已建沙盘）｜`certified`（试车认证通过）｜`released`（已签批定版）｜`abandoned`（已放弃）｜`archived`（已归档）。

### 5.2 双向寻址与域名绑定规则

| 使用场景 | 调用方式 | 工程卷解析行为 |
| :--- | :--- | :--- |
| **零摩擦起手讨论** | `./gewu.command forge ops --mode init-scope --title "想做一个财务报销域"` | 自动分配 `2612-<8hex>`，`project_status="exploring"`，`target_domain=""`，立即支持丢文档到 `00-dropzone/` 与写 `10-discussion/`。 |
| **从沙盘试车归档包启动造域** | `./gewu.command forge draft --from-trial 2612-4bdec105 [--scope 2612-xxxx] [--target GewuContract]` | 读取沙盘试车归档包 `60-exports/trial-bundle/`；未传 `--scope` 时新建 `2612-<8hex>` 并在 `scope.json` 记入 `source_trial_id`。 |
| **推进既有探索卷并定名** | `./gewu.command forge draft --scope 2612-4bdec4a3 --target GewuContract --alias contract` | 将 `target_domain="GewuContract"` 绑定到该探索卷并推进至 `drafting`。 |
| **按已知域名续接**（含 `GewuSpace` / `--self`） | `./gewu.command forge trial --target GewuSpace`（不传 `--scope`） | 扫描 `GewuForge-data/*/90-system/scope.json` 反查唯一绑定 `target_domain == "GewuSpace"` 的活跃 `2612-<8hex>` 自动复用；若存在多个同域名探索卷则要求显式传 `--scope 2612-<8hex>` 消歧；若尚未建卷则自动新建一个 `2612-<8hex>` 并绑定。 |
| **发布前中途改名** | `./gewu.command forge ops --mode update-scope --scope 2612-4bdec4a3 --target-domain GewuScholar` | 当 `40-releases/` 尚无已封存定版时允许安全改名；一旦存在 `40-releases/vX/` 签批定版则锁定 `target_domain`（防串域发布污染）。 |

### 5.3 存量工程卷兼容与迁移策略

- `GewuForge/workshop/engine.py` 在反查目标域工程卷时，优先匹配 `2612-<8hex>` 且 `scope.json.target_domain == <Target>` 的活跃卷，同时向后兼容存量以 `<TargetDomain>` 命名的历史卷（如现有 `GewuForge-data/GewuForge/` 可经一次性迁移脚本转为 `GewuForge-data/2612-<8hex>/` 并标记 `target_domain="GewuForge"`，旧 `SpaceAudit/` 数据迁至 `GewuAudit-data/`）。
- 域根 `INDEX.md` 在每次 `init-scope` / `update-scope` / `draft` / `trial` / `publish` / `archive-scope` / `delete-scope` 后原子刷新，保证人类打开 `GewuForge-data/INDEX.md` 一眼看全所有工程卷。

---

## 6. 分阶段实施与 L3 验收路线图

| 阶段 | 核心交付物 | 验收门槛 |
| :--- | :--- | :--- |
| **Phase 1：微内核对象原语** | `substrate/kernel/{schema.py,cli.py}` 支持 `scope_id_mode: "yymm_time_hash"` 与 `list/update/archive/delete-scope`；`forge upgrade-substrate` 同步在线域 `runtime/` | 微内核 `<= 5,500` 行；`space doctor` 6/6；现有 38 项测试零回归 |
| **Phase 2：沙盘实境试车归核** | `GewuForge` 内置 `forge trial start / record / status / teardown`，将 `30-sandbox` 新域暴露到空间供 Agent 实测并与 Companion 共享问题账本 | 沙盘零污染挂载、自动捕获与指令记录、拆除还原与 `forge optimize` 演进闭环实测通过 |
| **Phase 3：`GewuAudit` 独立建域上线** | 按 [domain-spec-gewu-audit.md](domain-spec-gewu-audit.md) 建域并 `pkg online` 上线；接入 `GewuSpace` 显式只读审计背书；内置 `space-compliance` 与 `prompt-injection` 2 项初始审计专题，`forge audit` 转为兼容代理 | 12 类防旁路篡改 + 提示词注入样例检出率 100%；零跨卷写；`ro` 挂载拦截有效 |
| **Phase 4：`GewuForge` 工程卷全面切换 `2612-<8hex>`** | `GewuForge/schema/layout.yaml` 启用 `scope_id_mode: "yymm_time_hash"`；实装双向寻址、`INDEX.md` 自动台账与现场数据迁移 | 从零免起名探索 → 改名 → 沙盘 → 试车 → 发布 → 放弃/删除全路径回归通过；`forge test --scenario release` 全绿 |
