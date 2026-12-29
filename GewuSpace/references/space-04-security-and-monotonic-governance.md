# GewuSpace 架构规范（04）：单调治理、安全防线与防旁路威胁模型

本篇系统说明 `GewuSpace` 的单调安全治理机制、Fail-Closed 策略解析规范、参数解析防走私不变量、路径盲化防泄露设计，以及面向「用户/Agent 旁路绕过」的纵深防御模型与 Tier 0..3 安全隔离演进路径。

---

## 1. 单调治理基线（`policies/governance.yaml`）

`GewuSpace/policies/governance.yaml` 是可入 Git 跟踪的空间安全基线，核心运行原则是**单调取严**（Tighten-Only / Never Silently Downgrade）：

```yaml
schema: "gewu.governance/v1"
identity_mode: "enforce"
require_badge: false
acl_mode: "off"
human_control_level: "delegated"
domain_human_control_levels: {}
require_sealed_releases: true

anti_exfiltration:
  max_cards_per_query: 15
  max_lines_per_window: 250
  max_egress_bytes_per_min: 262144
```

### 七项单调生效规则

| 控制维度 | 严格度序 | 生效合并规则 | 降级前置条件 |
| :--- | :--- | :--- | :--- |
| `identity_mode` | `auto < remind < enforce` | `max(governance.yaml, .runtime/identity, GEWU_IDENTITY_MODE)` | 人类本地终端 `--by User`（未设超管）或超管提权令牌 |
| `require_badge` | `false < true` | 任一来源（治理基线 / 运行态 / `admin.json` / 环境变量）为 `true` 即强制 | 人类本地终端或超管授权（降级时同步解除 `admin.json` 对应位） |
| `acl_mode` | `off < isolate < strict` | `max(governance.yaml, .runtime/identity/acl.json, GEWU_ACL_MODE)` | 人类本地终端或超管授权 |
| `human_control_level` / `domain_human_control_levels` | `delegated < human_only` | 按目标域 `D` 分别求解 `governance.yaml` 生效值（域覆盖优先于全局）与 `config.json` 生效值，取严格度上界后再与 `GEWU_HUMAN_CONTROL_LEVEL` 取上界 | 任何 `human_only -> delegated/inherit` 放宽（含全局 `human_only` 下新增域级 `delegated` 例外）恒须人类本地非 Agent 终端 `--by User` 或超管授权，严禁 Agent 自行降级 |
| `require_sealed_releases` | `false < true` | 治理基线为 `true` 时，禁止裸目录上线/登记，仅接受带 `RELEASE-MANIFEST.json` 的签批发行包 | 人类本地终端或超管授权 |
| `default_mount_mode` | `rw < ro` | `SPACE.md` 或 `GEWU_MOUNT_MODE` 任一为 `ro` 即锁定全空间只读，禁止通过 `--mount-mode rw` 或 `GEWU_MOUNT_MODE=rw` 反向提权 | 仅当环境非 `ro` 时经 `space init --default-mount-mode rw` + 人类本地终端/超管授权解锁 |
| `anti_exfiltration` | 数值越小越严 | Tier-3 隔离态微内核 `AntiExfiltrationGuard` 实时强制执行三项出站限流阈值 | 放宽阈值须人类本地终端或超管授权 |

- **并发写保护**：`write_space_governance` 持有 `.runtime/space-governance.lock` 排他锁，校验全部枚举、域键名与布尔类型（严禁静默将非法字符串降级为 `auto`/`off`/`delegated`/`false`），并经原子替换落盘。
- **双向同步**：通过 `identity-mode`、`acl mode` 或 `space governance` 合法变更策略时，同步回写 `.runtime/identity/config.json` 与 `governance.yaml`，杜绝运行态与受管基线长期分裂。

---

## 2. Fail-Closed 策略解析与参数防走私不变量

任何安全边界若在遇到畸形输入时回退到宽松默认值，都会演变为拒绝服务诱导的提权漏洞。`GewuSpace` 对所有控制面与安全状态强制执行 **Fail-Closed**：

1. **受控文件损坏零容忍**：
   - `GewuSpace/SPACE.md`、`GewuSpace/policies/governance.yaml`、`GewuSpace/catalog/sources.yaml`、`GewuSpace/packages/registry.json`；
   - `.runtime/volumes-config.json`、`.runtime/identity/config.json`、`.runtime/identity/admin.json`、`.runtime/identity/acl.json`；
   - 以上任一文件若为符号链接/NTFS 目录联接、JSON/YAML 语法损坏或包含非法枚举/域键/布尔值，一律抛出明确错误码（`E_SPACE_MANIFEST_CORRUPT`、`E_INVALID_GOVERNANCE`、`E_IDENTITY_CONFIG_CORRUPT`、`E_ADMIN_CONFIG_CORRUPT`、`E_ACL_CONFIG_CORRUPT`、`E_VOLUMES_CONFIG_CORRUPT` 等）并阻断执行。
2. **网关与微内核参数解析逐字对齐**（Anti-Parser-Differential）：
   - `agent_identity._KNOWN_BOOL_FLAGS` 必须严格覆盖 `substrate/kernel/cli.py:BOOL_FLAGS` 及所有工坊布尔标志（回归测试自动核验超集约束）。
   - 所有布尔开关统一遵循 `=true/false/1/0/on/off` 末值覆盖（last-wins）语义，非法取值直接返回 `E_INVALID_BOOL_FLAG` 拦截；`--help --help=false`、`--template --template=false`、`--domain-wide=true --clear=true` 等组合均与微内核解析结果 100% 一致。
   - 非布尔标志无 `=` 时严格吞噬下一令牌作为其值，不把参数值误判为独立开关。
3. **符号链接与 NTFS 目录联接全域防护**：
   - `_common.is_link_or_junction` 在 POSIX 上检测 `S_ISLNK`，在 Windows 上同时检测 `FILE_ATTRIBUTE_REPARSE_POINT`。
   - 数据卷路由路径校验（`_assert_no_volume_link_chain`）逐级扫描路径链，除操作系统级标准挂载软链（`/var`、`/tmp`、`/etc`、`/home`、`/data`、`/Volumes`）外，拒绝任何符号链接与目录联接。

---

## 3. 宿主机路径盲化与防外泄护栏

`GewuSpace` 严禁任何宿主机物理绝对路径进入受管配置文件、日志胶囊、测试汇总或 CLI 回执：

- **脱敏来源覆盖**：`redact_host_paths(obj, ws_root=..., env=...)` 依次擦除工作区真实根路径、当前用户主目录（`Path.home()`）、`GEWU_VOLUME_MAP` 中登记的所有外置数据卷绝对路径（含 Windows 正斜杠与反斜杠变体），最后由双平台绝对路径正则（`_ABS_UNIX_RE` 覆盖 `/Users|/home|/private|/opt|/srv|/usr|/Library|/var`，`_ABS_WIN_RE` 覆盖盘符与 UNC 路径，并正确保留紧邻中文标点）兜底替换为 `<redacted-path>`。
- **体检硬门禁**：`space doctor` 第 4 项扫描 `GewuSpace/` 全部配置与文档文件，检出任意宿主机物理路径或私密业务实例名即判定不通过。

---

## 4. 旁路攻击面与纵深防御矩阵

针对实际工程中常见的「为图方便直接旁路修改业务域或绕过控制面」行为，`GewuSpace` 与 `GewuForge` 联合建立多层防线：

| 旁路威胁 | 典型手法 | 实时拦截层（`GewuSpace`） | 持续审计层（`forge audit`） |
| :--- | :--- | :--- | :--- |
| 篡改封存微内核 | 直接修改 `<Domain>/runtime/kernel/cli.py` 放宽门禁 | `gewu` 启动子进程前全文件 16 位哈希校验，立抛 `E_FIRMWARE_TAMPERED` | 核验 `runtime/`、注册表与 `substrate/kernel/` 三方一致性 |
| 离线域篡改洗白 | 改写 `disabled/<Domain>/` 代码后 `pkg online` 伪装签批恢复 | `gewu_pkg` 对照归档 `.zip` 的 `RELEASE-MANIFEST.json` 逐文件验真，抛 `E_DISABLED_PKG_TAMPERED` | 扫描 `disabled/` 全量离线副本与归档清单偏差 |
| 跳过母机热补丁业务域 | 手改在线域 `schema/`、`tools/*.py`、`hooks/*.py` 或空投脚本 | `require_sealed_releases: true` 阻断未签批上线与 `sync-catalog` 登记 | 对比在线域全树与归档 `RELEASE-MANIFEST.json`，定位篡改与注入文件 |
| 盒外脚本直写数据卷 | 在 `tools/*.py` 或 `hooks/*.py` 中绕过 `put` 直写 `10-*/` 卡片 | `forge draft/trial` AST 检查拦截 `E_DIRECT_VOLUME_WRITE_FORBIDDEN` | 对全部在线域重跑 AST 扫描与数据卷只读 `strict_root_clean` 体检 |
| 篡改身份/治理运行态 | 脚本直接读写 `.runtime/identity/` 或 `policies/governance.yaml` | 目录 `0700`/文件 `0600`、损坏 Fail-Closed、单调基线防降级 | 扫描全空间脚本与技能文档中针对 `.runtime/identity` 与 `governance.yaml` 的越权访问 |
| 绕过域级人类管控 | Agent 尝试自降 `human_only -> delegated`，或借 `forge`/`pkg` 跨控制面操作已锁定的业务域 | 反自降级硬拦截（`E_GOVERNANCE_DOWNGRADE_FORBIDDEN`）、`config.json` 不可放宽 `governance.yaml`，以及 `max(caller, target)` 跨控制面取严 | 核查 `governance.yaml` 基线合法性与 `admin-audit.jsonl` 中的 `delegated_by` 审计记录 |
| 技能链接劫持 | 在 `.agents/skills/` 替换指向外部恶意目录的软链 | `gewu_pkg` 校验技能归属冲突并禁止覆盖其他在线域技能 | 审计 `.agents/skills/` 越界软链、实体目录占位与失效链接 |

---

## 5. 分级安全隔离演进路线（Tier 0 .. Tier 3）

| 隔离等级 | 部署边界 | 传输机制 | 落地状态 |
| :--- | :--- | :--- | :--- |
| **Tier 0 · 单空间默认** | 业务域与数据卷共居同一工作区 | 本地进程直调（`python -I`） | **已完整落地**：固件全检、单调治理、卷 ACL、防旁路审计。 |
| **Tier 1 · 数据卷物理外置** | 代码仓与数据目录免软链分离 | `set_volumes` + `.runtime/volumes-config.json` | **已完整落地**：Fail-Closed 卷路由、零实例名台账、分域独立 Git。 |
| **Tier 2 · 跨用户隔离** | 同机拆分人类管理账户与受限 Agent 账户 | `unix_socket`（`gewu-mounts.json` + 端点校验 + 8 MiB 帧上限） | **已落地 POSIX 通道**：支持强制 `ro` 防提权；Windows Named Pipe 通道随后续版本补齐。 |
| **Tier 3 · 跨主机与网闸** | 外侧算力主机 + 内侧断网数据节点 | `mtls_https` / 离线 `.zip` 摆渡 + 全局出站限流 | **核心护栏已前置**：`AntiExfiltrationGuard` 阈值已接入微内核，跨空间三步握手协议与 256-bit 公钥钉扎按既定契约演进。 |
