# GewuSpace Release Notes

记录 `GewuSpace` 统一工作空间控制面的版本演进、安全加固与工程改良。所有版本变更严格遵守「空间层保持零微内核薄控制面、只收紧不降级、全路径脱敏与跨平台一致」基线。

---

## v1.0.2 — 业务域级人类权限管控等级（`human_control_level`）与架构规范更新

> **发布状态**：已定版 · **基线版本**：`1.0.1 -> 1.0.2` · **重点主题**：分级人类权限管控、业务域粒度覆盖、全量代执行审计与反自降级防线

在完整保留 `v1.0.1` 零微内核薄控制面、零明文超管口令、数据卷 ACL 与单调只读挂载全部防线的前提下，`v1.0.2` 为 Tier-0 人类受控操作引入按**业务域粒度**生效的权限管控等级机制，并同步更新空间架构技术参考文档：

### 1. 两档人类权限管控等级与业务域粒度

- **新增全局与域级治理字段**：`GewuSpace/policies/governance.yaml` 与 `.runtime/identity/config.json` 新增 `human_control_level`（全局默认 `delegated`）与 `domain_human_control_levels`（按规范 `domain_id` 精细覆盖，支持 `GewuSpace` 与任意在线业务域，别名如 `product`、`space` 自动归一化；支持 `--human-control-level inherit --domain <域>` 恢复继承全局）。
- **等级 1 `delegated`**（默认）：未初始化超管口令且 `acl_mode: off` 时，Agent 接受人类显式指令后，可携带 `--actor User` / `--by User` 代执行人类受控操作（门禁签批、工单预审批准、包定版发布、控制面更新与高危包/卷变更），并自动在 `.runtime/identity/admin-audit.jsonl` 写入带 `delegated_by` 与 `domain` 的审计记录。
- **等级 2 `human_only`**：必须由人类在本地非 Agent 终端亲自执行（或经 `admin elevate` 提权），阻断任何已识别 Agent 会话借 `--actor/--by User/Admin` 执行受控写操作并记录审计拦截轨迹。
- **跨控制面协同取严**：执行 `forge publish/upgrade-substrate --target <域>|--space` 与 `pkg offline/delete/update <域>` 时，同时求取调用域与目标域的生效等级上界 `max(caller, target)`，杜绝借母机或包管理工具绕过单域 `human_only` 锁定。

### 2. 单调性、反自降级与既有防线零削弱

- **严禁 Agent 自行降级**：任何导致生效等级由 `human_only` 放宽至 `delegated` 的操作（全局降级、域级降级或 `inherit` 回落、全局 `human_only` 下新增域级 `delegated` 例外），以及 `ro -> rw`、`identity_mode` / `acl_mode` 降级、关闭 `require_badge` / `require_sealed_releases`、放宽 `anti_exfiltration` 阈值和首次 `admin init`，在任何管控等级下均恒阻断 Agent 会话，必须由人类本地终端或超管提权完成。
- **单调上界合并与 Fail-Closed**：对目标域 `D` 分别求 `governance.yaml` 与 `config.json` 生效值并取严格度上界，再与环境变量 `GEWU_HUMAN_CONTROL_LEVEL` 取上界，确保篡改 `.runtime/identity/config.json` 无法放宽 `governance.yaml` 基线；任何非法枚举或域键名均触发 Fail-Closed（`E_INVALID_GOVERNANCE` / `E_IDENTITY_CONFIG_CORRUPT`）。
- **既有安全能力 100% 保留**：`admin.json` 零明文超管口令、`acl_mode` 隔离/白名单、跨 Agent 冒名拦截、`enforce` 匿名写入阻断、无 `--by User` 的高危控制面拦截及 `_SPACE_VALUE_FLAGS` 防参数走私均保持原优先级不变。

### 3. CLI 与技术文档同步更新

- `space governance` 与 `identity-mode` 新增 `--human-control-level delegated|human_only|inherit` 及 `--domain <业务域>` 参数，`space status` 与 `whoami` 实时回显全局与各业务域生效管控等级。
- 同步更新 [space-03-identity-auth-and-acl.md](references/space-03-identity-auth-and-acl.md)、[space-04-security-and-monotonic-governance.md](references/space-04-security-and-monotonic-governance.md)、[README.md](README.md) 与工作区根 `AGENTS.md`。

---

## v1.0.1 — 纵深安全加固、包清单收口与跨平台初始化统一

> **发布状态**：已定版 · **基线版本**：`1.0.0 -> 1.0.1` · **重点主题**：安全边界闭环、Fail-Closed 治理收敛、包与数据卷原子运维、三端初始化代码去重

在 `v1.0.0` 完成统一单一同构空间骨架落地之后，我们对 `GewuSpace` 展开了一次覆盖参数解析、权限与挂载单调性、固件完整性校验、离线包防篡改、垃圾回收、并发写锁以及三端初始化脚本的全链路审计。`v1.0.1` 集中修复了审计发现的 5 项高危（P0）、7 项重要（P1）及 8 项工程优化（P2）问题，并将空间发行包清单正式收口至 `GewuSpace/` 目录内。

### 1. 安全边界闭环（P0 修复）

- **修复布尔开关解析分歧与参数走私**：网关层 `agent_identity.py` 现与微内核 `cli.py:_parse_flags` 保持逐字一致的 `=true/false/1/0/on/off` 末值覆盖语义，堵住 `--help --help=false`、`--template --template=false`、`--domain-wide=true --clear=true` 等组合绕过；同步补齐 `--keep-draft`、`--overwrite-content`、`--sync-catalog-tools` 至已知布尔开关白名单，消除值吞噬导致的命令伪装。
- **堵住空间工具只读/帮助短路绕过**：`inspect_space_tool_dispatch` 在遇到 `--` 终止符时停止扫描选项，并严格跳过值参数（如 `--name`、`--space-name` 等）对应的参数值，彻底阻断 `space init --name --help`、`pkg online -- --help` 等伪装为帮助查询的写操作绕过。
- **落实只读挂载（`ro`）单调不可降级**：在 `_common.py` 新增 `resolve_effective_mount_mode()`，并在 `gewu`、`agent_identity.py`、`gewu_space.py`、`gewu_pkg`、`set_volumes` 与 `workspace_tools.py` 全链路统一执行。只要 `GewuSpace/SPACE.md` 的 `default_mount_mode: ro` 或进程环境变量 `GEWU_MOUNT_MODE=ro` 任一成立，任何环境变量覆盖、子命令参数或 `identity-mode` / `acl` 变更都无法将空间降级回 `rw`；仅当环境变量非 `ro` 时，允许人类或持令牌超管通过 `space init --default-mount-mode rw` 执行受控解锁。
- **补齐微内核固件执行前全量哈希校验**：根网关 `gewu` 在 `subprocess` 启动 `runtime/kernel/cli.py` 之前，先对照 `runtime/substrate-manifest.json` 逐文件核验 `runtime/` 下所有文件的 16 位 SHA-256 摘要，并拒绝未登记文件与符号链接，彻底防止「清单未变但内核文件被篡改」的绕过风险。

### 2. 治理、权限与完整性收敛（P1 修复）

- **全链路 Fail-Closed 策略读取**：`SPACE.md`、`governance.yaml`、`admin.json`、`acl.json` 任一文件损坏、含非法枚举/布尔值或为符号链接/NTFS 目录联接时，一律拒绝继续执行而非静默回退到宽松默认值。
- **堵住读操作 ACL 冒名与作用域越界**：当 `acl_mode != "off"` 时，读操作同样强制执行会话/工牌一致性校验与作用域授权检查，杜绝冒用他方代号绕过 `perm: none`；同时修正 `acl_mode == "strict"` 判定顺序，并使 `scope_bindings` 统一按规范 `domain_id`（兼容 `cli_alias`）匹配。
- **一次性提权口令原子消费与多标志提交修复**：`space governance` 改为「前置全参数校验 + 单次统一鉴权」，修复 `--once` 搭配多个标志位时二次核销失败及半提交问题；`_has_valid_dispatch_nonce(..., consume=True)` 在文件锁内原子核销并禁止向子进程透传；`_prune_sessions` 保留尚未过期的在途 `dispatch_nonce` 避免误杀并发回放窗口；`admin init` 轮换口令时同步吊销旧版提权授权；`acl revoke` 同步清理名册与会话中的 `bound_scopes`。
- **离线域恢复防篡改与严控未签批登记**：`pkg online <已下线域>` 恢复原已签批域时，逐文件核验其与归档 `.zip` 内 `RELEASE-MANIFEST.json` 的一致性（允许在线演进的 `usecases/*.md`，严禁篡改代码/契约或注入非 Markdown 文件）；在 `require_sealed_releases: true` 下，`pkg init` 与 `space sync-catalog` 均拒绝静默将未签批目录登记为合法业务域。
- **修复 `space gc` 溢出目录路径与超时参数边界**：`space gc` 修正扫描路径为 `.runtime/workbenches/*/*/_spills/`（对齐内核实际落盘位置），并拦截 `NaN` / `Infinity` / 负数 TTL。
- **打通空工作区底座自举闭环**：新抽离的 `_init_core.py` 支持零在线域空工作区（含 `GewuSpace/SPACE.md` 或 `packages/archive/*.zip`）直接完成 Python、隔离 `venv` 与启动器初始化，消除裸机冷启动死锁；同步补齐 `uses_packs` 对应 `packs/<pid>/PACK.yaml` 依赖收集与 `packs/<pid>/SKILL.md` 发现链接同步。

### 3. 目录收口与工程优化（P2 改良）

- **`SPACE-BUNDLE-MANIFEST.json` 收口至 `GewuSpace/`**：工作空间发行包总清单由工作区根目录迁入 `GewuSpace/SPACE-BUNDLE-MANIFEST.json`，保持工作区根目录清爽；`forge publish --bundle workspace` 默认写入新路径，`space verify-bundle` 优先校验 `GewuSpace/SPACE-BUNDLE-MANIFEST.json` 并向后兼容旧版根目录清单（同时拒绝双清单并存歧义），补充 Zip-Slip、符号链接、特殊文件、大小写重名与解压膨胀比防护。
- **三端初始化脚本去重与行尾固化**：将原本在 `init_mac.sh`、`init_linux.sh`、`init_win.cmd` 中重复维护的约 2,400 行 Python 逻辑统一收口至 [GewuSpace/tools/_init_core.py](tools/_init_core.py)，三端脚本各司其职保留 OS 专属的独立 CPython 引导层；修复 `init_win.cmd` 的 `--opt=val` 解析、Windows 环境下 `venv` 目录联接卸载及 `INSTALL_RECEIPT.json` 的 `volume_initialized` 准确反映；新增根目录 `.gitattributes` 锁定跨平台 LF/CRLF 契约。
- **包运维与工具细节打磨**：
  - `gewu_pkg`：安装随包共享技能包时增加 SemVer 防降级保护与失败回滚机制；`pkg update` 将备份归档延后至只读数据卷兼容干跑通过后生成，避免失败干跑污染 `archive/`；`pkg offline` 将注册表写回与技能恢复纳入回滚保护；`pkg init` 存在失败项时返回非零退出码；参数错误统一输出结构化 JSON。
  - `gewu_space.py`：`space init --name <新名>` 克隆改名时自动生成带随机盐的独立 `space_fingerprint`；`space doctor` 增补幽灵活跃域检测、归档包 `RELEASE-MANIFEST.json` 验真与策略 YAML 合法性核验；`space check-volumes` 统一优先调用隔离 `venv` Python 并纳入超时失败统计。
  - `_common.py` / `gewu` / `set_volumes` / `workspace_tools.py`：修复平铺 YAML 双引号转义往返翻倍、`set_volumes --reset --admin-token` 参数转发、Windows 并发文件锁重试退避、宿主机绝对路径与 `GEWU_VOLUME_MAP` 全量脱敏、`unix_socket` 端点安全白名单与 8 MiB 帧上限，以及 `workspace_tools.py` 对 `https://` 镜像、超时和只读挂载模式的全面遵守。

### 4. 架构技术文档沉淀与 `GewuForge` 空间受管闭环

- **沉淀空间技术文档集（`GewuSpace/references/space-01..06`）**：系统梳理并固化总体架构与控制面边界（`space-01`）、统一网关总线与星型协同（`space-02`）、多主体执勤身份与卷级 ACL（`space-03`）、单调安全治理与防旁路威胁模型（`space-04`）、包供应链/数据卷路由与跨平台适配（`space-05`），以及母机受管生命周期与合规审计规范（`space-06`）。
- **`GewuSpace` 纳入 `GewuForge` 全生命周期受管**：运行期保持 100% 独立（零依赖 `GewuForge` 与业务域微内核），工程期统一通过 `forge draft/trial/optimize/publish --target GewuSpace` 与 `forge upgrade-substrate --space` 完成沙盘验证、独立空工作区试车认证、签批打包及无损原子升级（完整保留目标空间身份、策略基线、台账与数据卷）。
- **新增空间与业务域合规防旁路审计（`./gewu.command forge audit`）**：六维自动核查封存固件与台账完整性、脱离母机热补丁与脚本注入、盒外脚本 AST 安全与直写旁路、契约弱化与数据卷只读污染、共享包/技能劫持及空间控制面态势，给出可执行整改建议并将 Markdown / JSON 报告持久化至 `vol://GewuForge/<Scope>/90-system/reports/`。

---

## v1.0.0 — 格物统一工作空间（GewuSpace）初版基线

> **发布状态**：历史基线 · **架构形态**：单一同构薄控制面

`v1.0.0` 确立了格物生态单一同构工作空间（`GewuSpace`）的核心设计，彻底消除早期「域空间 / 数据空间」双轨割裂：

- **统一空间身份与薄控制面**：以 [SPACE.md](SPACE.md) 定义空间标识（`space_id`、`space_name`、`space_fingerprint`、`default_mount_mode`），空间层零微内核，仅维护身份、治理策略、程序包台账、数据卷目录与运维工具。
- **单调治理与多主体执勤身份**：落地 `policies/governance.yaml` 与 `tools/agent_identity.py`，提供 Agent 进场打卡（`checkin`）、防撞名英文代号、工牌绑定（`--require-badge`）、人类管理员提权（`admin init/elevate/revoke`）与卷级 ACL 控制（`acl grant/revoke/bind-scope`）。
- **受管业务域程序包生命周期**：提供 `tools/gewu_pkg` 实现业务域发行包的验签（`verify`）、上线（`online`）、下线（`offline`）、带存量数据卷兼容干跑与本地 `usecases/` 保留的无损升级（`update`），以及严守数据卷隔离的安全删除（`delete`）。
- **逻辑数据卷目录与免符号链接解耦**：通过 `tools/set_volumes` 与 `catalog/volumes-registry.json` 支持将业务数据目录无损迁移至外部存储路径，不依赖符号链接。
- **跨平台零依赖自举与空间体检**：提供 macOS / Linux / Windows 三端初始化脚本、隔离 `.runtime/install-env/venv` 管理、`space doctor` 六维体检以及工作空间整包发布与 `verify-bundle` 离线验真能力。
