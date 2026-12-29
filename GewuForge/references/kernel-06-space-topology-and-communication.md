# GewuKernel 架构规范（06）：单一同构 GewuSpace 薄控制面、跨平台宿主适配与多域星型协同

本篇定义格物体系中「空间控制面（`GewuSpace/`）— 业务域（`<Domain>/`）— 共享技能包（`packs/`）— 数据卷（`volumes/`）」四层职责边界，确立**单一同构 `GewuSpace` 薄控制面**基线（不区分域空间与数据空间、空间层不装载业务微内核）、Windows / Linux / macOS 跨平台宿主适配收口规格、单调治理与固件双检安全不变量、零私密实例名的逻辑卷台账契约，以及零域间网状互调的多域星型协同模型；跨空间分级隔离（Tier 2/3）作为后续演进路线保留。

相关文档：
- [kernel-01-product.md](kernel-01-product.md)：问题复盘、窄腰命令集设计依据与整体分工
- [kernel-02-technical-architecture-and-spec.md](kernel-02-technical-architecture-and-spec.md)：单层微内核拓扑、原子落盘与目录迁移、状态流转、冷启动接班、门禁校验与盒外工具协议
- [kernel-03-data-and-orchestration-protocol.md](kernel-03-data-and-orchestration-protocol.md)：文本载体分工、`16` 位哈希、`DOMAIN.md` 与 `schema/*.yaml` 词典、二进制分类管控与切片取证协议
- [kernel-04-ecosystem-and-migration-roadmap.md](kernel-04-ecosystem-and-migration-roadmap.md)：母机造域工程卷、MOF 议案、待分发工具库、打包发布与 `gewu_pkg` 运维
- [kernel-05-decoupling-and-isolation-architecture.md](kernel-05-decoupling-and-isolation-architecture.md)：解耦边界与渐进式安全隔离部署拓扑

> [!IMPORTANT]
> 架构核心不变量：① 微内核 `runtime/` 保持纯标准库、零外部子进程、高频读写低于 `50 ms` 的纯文件 `.md` 账本机制不变，且**只存在于业务域内部**，`GewuSpace/` 自身不装载 `runtime/kernel/`；② `GewuSpace/` 受 Git 跟踪文件 `100%` 零宿主机物理路径、零明文密钥、零业务实例名；③ 治理基线运行期**只收紧不降级**，固件 16 位哈希双检 Fail-Closed 且禁止经台账同步洗白；④ 从本地开发（Tier 0）演进至跨用户隔离（Tier 2）或跨主机网闸隔离（Tier 3）时，仅替换传输驱动与宿主机槽位，无需修改业务域代码、`SKILL.md` 或窄腰 CLI 命令。

---

## 1. 四层实体边界与「空间不装内核」的设计依据

### 1.1 核心实体与所有权划分

| 实体层级 | 定位与形态 | 典型示例 | 核心职责与所有权边界 |
| :--- | :--- | :--- | :--- |
| **空间控制面**（Space Control Plane） | 零微内核的薄 TCB（Trusted Computing Base），纯标准库运维脚本 | `GewuSpace/` | 空间身份、跨平台环境自举、包供应链验签与生命周期、数据卷路由、执勤身份与单调治理、统一网关分发与出站护栏。**不解析业务卡片字段、不跑阶段门禁、不持有业务因果图**。 |
| **域**（Domain） | 独立可插拔的能力与规则包，自带封存微内核 | `GewuForge`、`GewuTicket`、`GewuProduct`、`GewuAtlas` | 持有 `DOMAIN.md`、`schema/`（含可选 `rules.star`）、`skills/`、`tools/`、`hooks/` 与只读封存 `runtime/`；仅面向逻辑句柄（`vol://<Domain>/<Scope>`）闭环运行，不感知宿主物理路径，不持有连接密钥。 |
| **共享技能包**（Pack） | 跨多域复用的无状态算子 | `packs/fmt-convert`、`packs/url-harvest` | `PACK.yaml + SKILL.md + scripts/*.py`，输入只读、草稿写 `workbench`、经 `put --attach` 入账；域经 `uses_packs` 引用，独立 `.zip` 自动随包封装 `_bundled_packs/`。 |
| **数据卷**（Volume） | 受控业务真相源账本 | `volumes/GewuProduct-data/PROD-0001/` | 一域一 Git 仓独立自治（`./gewu.command forge tool volume_git`）；可经 `./gewu.command volumes set` 免符号链接外置到独立数据目录；`singleton` 域固定 `default` 作用域，`scoped_instance` 域按实例隔离。 |

### 1.2 为什么 `GewuSpace` 不安装 `runtime/kernel/`

1. **职责与数据模型不同构**：微内核是面向 Markdown 卡片 DAG、`STALE` 溯源传播、阶段门禁与盲审冻结的业务账本引擎；空间管理的是确定性的环境自举、包台账、卷路由与身份基线。空间级人类审批与变更留痕已由在线 `GewuTicket` 域（`SYS / PROC / MSG / DEC / DLV`）承担，再装一套内核既无真实因果卡片可跑，又与工单域职责重叠。
2. **避免自举与升级死锁**：`gewu_pkg`、`space doctor` 与 `init_*` 是验签、安装、回滚和修复各域 `runtime/kernel/` 的底座。若空间自身也依赖微内核，一旦空工作区冷启动或内核升级契约不兼容，连救砖命令自身都会被锁死。薄控制面保证任何时刻都能独立自举与恢复。
3. **保持各域微内核版本解耦**：微内核随域封存（`<Domain>/runtime/` + 16 位 `substrate-manifest.json`），`Domain A` 可停留在稳定版而 `Domain B` 独立升级；`GewuSpace/packages/registry.json` 只记录并双检各域各自的固件哈希，空间层不绑定单一内核版本。
4. **业务域不得反向依赖空间**：各域运行于 `python -I` 隔离模式且 `runtime/` 受 16 位哈希独立封存，禁止 `import GewuSpace`（否则破坏 `.zip` 独立封存与跨版本解耦）。平台差异中仅 `4~5` 行 Python 标准库文件锁（`msvcrt` / `fcntl`）与 `UTF-8 + LF` 落盘约定留在盒内，其余全部由空间承担（见 §3）。

### 1.3 单一同构空间基线（取消域空间/数据空间角色分化）

现网基线为**单一同构 `GewuSpace`**：一个工作区即一个空间，业务域与数据卷共居（数据卷可免软链外置），不设 `role: domain / data` 角色字段，不设 `policies/bindings.yaml` 与 `stubs/` 跨空间存根目录（`space doctor` 将其检出为残留拆分配置并报错）。高敏数据隔离通过「数据卷外置 + `ro` 挂载 + ACL 实例隔离 + Tier 2 套接字通道」在同一空间内达成；跨主机网闸形态作为演进路线保留（见 §7）。

```mermaid
flowchart LR
    subgraph SPACE["GewuSpace 薄控制面（零微内核 · 纯标准库 TCB）"]
        GOV["SPACE.md + policies/governance.yaml · 空间身份 · 单调守卫与防外泄基线"]
        PKG["packages/ + catalog/ · 16 位固件双检台账 · 零实例名 vol:// 逻辑卷目录"]
        TLS["tools/ · init_* · gewu_space · gewu_pkg · set_volumes · agent_identity · _common"]
        GOV --> PKG --> TLS
    end

    subgraph DOMAINS["在线业务域（各自封存 runtime/ · 零域间网状互调）"]
        D1["GewuForge / GewuTicket / GewuProduct / GewuAtlas"]
        RT["runtime/（账本导航 + 门禁 + starlark_lite）"]
        D1 --> RT
    end

    subgraph DATA["数据资产层"]
        PK["packs/（共享无状态技能包）"]
        VOL["volumes/ 或外置数据目录（一域一 Git 仓）"]
    end

    AG["Agent / 人类（唯一编排主体）"] -->|"./gewu.command 统一网关"| TLS
    TLS ==>|"固件双检 · 身份/ACL 守卫 · 免软链卷寻址"| RT
    PK -.->|"uses_packs 只读输入 -> workbench -> put 入账"| D1
    RT -->|"vol:// 逻辑句柄读写"| VOL
```

---

## 2. `GewuSpace/` 目录结构与核心配置契约

### 2.1 空间根目录与 `GewuSpace/` 拓扑

空间根目录仅保留入口文档、统一总线、`GewuSpace/`、在线域目录、共享 `packs/`、受控数据卷及隐藏运行态（原根部散落的 `wstools/`、`packages/` 已统一收口，`ObPack` 视图配置包已整体剔除；遵循脚本用 `_`、文件夹与文档用 `-` 的命名规范）：

```text
<SpaceRoot>/
├── AGENTS.md                         # 空间入口（在线域 <!-- forge:<id>:entry --> 受管锚点块）
├── README.md & INSTALL.md            # 人类说明与初始化手册
├── gewu / gewu.command / gewu.cmd    # 统一网关（极简 TCB：域调度 + space/pkg/volumes 控制面路由）
├── GewuSpace/                        # 【空间控制面 · 100% 零宿主机物理路径 · 零明文密钥 · 零业务实例名】
│   ├── SPACE.md                      #   空间身份总纲（space_id / space_fingerprint / default_mount_mode）
│   ├── policies/
│   │   └── governance.yaml           #   单调治理基线（identity_mode / require_badge / acl_mode / anti_exfiltration）
│   ├── packages/                     #   业务域包生命周期目录
│   │   ├── registry.json             #     安装台账（版本、active/offline、16 位固件哈希、归档指针）
│   │   ├── archive/                  #     上线留档 <Domain>-vX.zip 与升级备份包（不入 Git）
│   │   └── disabled/                 #     offline 下线暂存域程序包（不入 Git）
│   ├── catalog/
│   │   ├── volumes-registry.json     #   域级逻辑卷台账（domain_id / scope_mode / vol:// 句柄，零实例名）
│   │   └── sources.yaml              #   受控外部数据源声明（预留，零密钥）
│   └── tools/                        #   跨平台空间运维工具集（宿主适配层）
│       ├── init_mac.sh / init_linux.sh / init_win.cmd
│       ├── gewu_space.py             #     space status/init/sync-catalog/doctor/check-volumes/gc/governance
│       ├── gewu_pkg(.command/.cmd)   #     pkg init/list/verify/online/offline/update/delete
│       ├── set_volumes(.command/.cmd)#     volumes status/set/reset
│       ├── agent_identity.py         #     执勤身份、工牌、超管口令、卷 ACL 与空间写操作守卫
│       ├── workspace_tools.py        #     .gitignore 边界维护、分域数据仓委托与隔离浏览器装配
│       └── _common.py                #     平台适配底座（链接/锁/原子写/路径脱敏/卷解析 Fail-Closed）
├── packs/                            # 开放共享无状态技能包（tool_sdk.py + <pack-id>/）
├── <GewuDomain>/                     # 在线格物域（各自封存 runtime/，含 DOMAIN.md/schema/skills/tools/hooks）
├── volumes/                          # 默认数据卷根（可经 volumes set 免软链外置；不入 Git）
├── .agents/                          # 宿主技能发现链接（在线域 skills 与共享包技能投影；不入 Git）
└── .runtime/                         # [不入 Git / 不打包] 易失运行态（install-env、identity、volumes-config、锁、溢写）
```

> [!NOTE]
> `.runtime/` 与受管文件的职责区分：`.runtime/` 仅存放可随时删除并由 `init_*` 重建的易失运行态（虚拟环境、身份会话、卷配置指针、进程锁、`_spills/` 溢写缓存）；`GewuSpace/` 受 Git 跟踪文件只承载可克隆即用的确定性基线。`space gc` 负责按 TTL 清理过期会话与超期溢写文件，不触碰正式业务数据。

### 2.2 `GewuSpace/SPACE.md`（空间身份总纲）

```markdown
---
schema_version: "gewu.space/v1"
space_id: "sp-forge11-4d7a9c1e"
space_name: "forge-11"
space_fingerprint: "4d7a9c1e8b3502f6"
default_mount_mode: "rw"
---
```

- `space_id` 须匹配 `^sp-[a-z0-9][a-z0-9-]{1,36}-[0-9a-f]{8}$`（`space init` 对单字符 slug 自动补位，杜绝自产 ID 与 `space doctor` 正则自相矛盾）；`space_name` 经 JSON 转义写入，禁止换行与 `---` 注入。
- `default_mount_mode` 为**全空间默认挂载基线**：`rw` 常态；设为 `ro` 时网关向所有域子进程注入 `GEWU_MOUNT_MODE=ro`，微内核与工坊命令一律拒绝写操作（只读封存态），且不可经 `--mount-mode rw` 提权。
- 不设 `role` 字段；`space doctor` 检出 `role`、`policies/bindings.yaml` 或 `stubs/` 即判定为残留拆分配置。
- **空间发布与克隆语义**：`forge publish --bundle workspace [--with-domains A,B] [--deploy-to <目录>]` 产出含 `GewuSpace/SPACE-BUNDLE-MANIFEST.json` 16 位完整性清单的空间包（协议见 kernel-04 §3.1）；`space verify-bundle <zip>` 优先校验 `GewuSpace/SPACE-BUNDLE-MANIFEST.json` 并向后兼容旧版根目录清单。部署克隆**沿用包内 `space_id`**（同一空间的副本），需要独立身份时在克隆内另行 `space init --name <新名>`（自动派生独立 `space_id` 与随机盐 `space_fingerprint`）；治理基线随包克隆且单调性规则照常生效。

### 2.3 `GewuSpace/policies/governance.yaml`（单调治理基线）

```yaml
schema: "gewu.governance/v1"
identity_mode: "enforce"
require_badge: false
acl_mode: "off"

anti_exfiltration:
  max_cards_per_query: 15
  max_lines_per_window: 250
  max_egress_bytes_per_min: 262144
```

单调性规则（运行期只收紧不降级）：

1. **生效值取严**：`resolve_mode / is_badge_required / resolve_acl_mode` 对 `.runtime/identity/` 运行态与本基线按严格度取 `max`（`auto < remind < enforce`；`off < isolate < strict`；工牌任一来源为 `true` 即强制），环境变量只允许收紧。陈旧的本机运行态不得反向降级从 Git 拉取的收紧基线。
2. **降级鉴权以生效基线为准**：未初始化超管口令时，降级判定读取的是**生效基线**而非缺省运行态——新克隆工作区（无 `.runtime/`）即便基线为 `enforce / strict`，普通 Agent 会话也无法无鉴权降级；降级须人类显式 `--by User` 或超管提权。
3. **双向同步**：`identity-mode --set` 与 `acl mode --set` 在写运行态的同时同步回写本基线（`set_mode` / `acl_set_mode` 均调用 `write_space_governance`），杜绝两处配置永久分裂。
4. **防外泄阈值真实接入**：`anti_exfiltration` 三项阈值由微内核 `main()` 在 Tier-3 隔离态实例化 `AntiExfiltrationGuard` 时读取生效（单次 `query` 卡片数、`--lines` 窗口行数、60 秒出站字节滑窗），不再是仅回显的空壳配置；`space governance --max-cards/--max-lines/--max-egress-bytes` 修改阈值须人类或超管授权。

### 2.4 `GewuSpace/packages/registry.json`（固件双检台账）与防洗白同步

- 台账按 `domain_id` 记录各域 `firmware_files_sha16`（对 `substrate-manifest.json` 文件映射排序 JSON 的 `sha256[:16]`）。微内核 `verify_substrate_manifest` 与根网关 `_verify_space_registry_firmware` **双侧 Fail-Closed**：注册表为符号链接、损坏或结构非法一律 `GUARD: HALTED`，绝不静默放行；域目录名与 `domain_id` 不一致时按 `domain_id` 优先查表。
- `space sync-catalog` 在 `.pkg.lock` 排他锁内执行，且**禁止洗白**：在线域固件自检未通过（文件哈希不符、存在未登记文件或符号链接）直接拒绝写入；台账已锁定的 `firmware_files_sha16` 与现算值不一致时返回 `E_FIRMWARE_TAMPERED`，绝不以篡改后的清单覆写基线。合法升级只能经 `pkg online/update` 或 `forge upgrade-substrate` 的验签链路更新哈希。
- 注册表内容无变化时零写盘（不产生时间戳抖动），避免频繁弄脏外层代码仓。

### 2.5 `GewuSpace/catalog/volumes-registry.json`（零实例名逻辑卷台账）

```json
{
  "schema": "gewu.volumes-registry/v1",
  "space_id": "sp-forge11-4d7a9c1e",
  "volumes": [
    {"domain_id": "GewuAtlas", "cli_alias": "atlas", "volume_name": "GewuAtlas-data", "logical_uri": "vol://GewuAtlas", "scope_mode": "singleton", "status": "online"}
  ]
}
```

- **只持久化域级逻辑映射**：不落盘业务实例名（`scopes`）、不落盘 `updated_at` 时间戳——外部数据卷中的客户实例名绝不进入受 Git 跟踪的代码仓，切换数据卷或包操作不再频繁弄脏工作树。
- **运行态动态枚举**：`space status / sync-catalog / check-volumes` 的返回胶囊中实时扫描数据卷给出 `scopes / scope_count / volume_git_initialized`，并按 `schema/layout.yaml` 的 `scope_mode` 感知——`singleton` 域（如 `GewuAtlas`）只报告 `default` 作用域，绝不把 `00-index / 20-library / 90-system` 等分区目录误报为业务实例。
- **ACL 过滤**：开启卷级 ACL 时，运行态枚举经 `check_target_scope_read_acl` 逐作用域过滤，受限 Agent 无法借空间命令枚举他人私有实例。

### 2.6 数据卷路由（免符号链接 · Fail-Closed）

- `./gewu.command volumes set <path>` 将数据卷根指向外部真实目录，配置存于 `.runtime/volumes-config.json`（相对路径存储，零宿主绝对路径入受管文件）；**禁止指向工作区内部非 `volumes/` 目录**（含自定义目录），杜绝业务数据误入外层代码仓。
- `read_volumes_config / resolve_volumes_info` 对损坏配置、非法 `GEWU_VOLUME_MAP` **Fail-Closed 拒绝回退默认卷**（`E_VOLUMES_CONFIG_CORRUPT`），防止脑裂写错卷；目标路径组件含符号链接一律拒绝（macOS 系统级 `/var`、`/tmp`、`/etc` 软链除外）。
- `space doctor` 第 6 项对默认 `./volumes/` 允许首次写入懒创建（新克隆体检不误报），对外置目录要求真实存在且非符号链接。

---

## 3. 跨平台宿主适配层：收口进空间的 95% 与留在盒内的 5%

宿主级 Windows / Linux / macOS 差异**统一收口于 `GewuSpace/tools/`**，业务域与共享 `packs/` 彻底摆脱宿主操作系统感知：

| 适配维度 | 平台差异点 | 收口位置与职责 |
| :--- | :--- | :--- |
| 运行时与工具链自举 | CPython（MSVC / glibc / Darwin）、Windows 缺省无 Git（便携 `MinGit`）、无头浏览器（`node.exe` / `bin/node`）、venv 结构（`Scripts\python.exe` / `bin/python`） | `init_{win.cmd,linux.sh,mac.sh}` + `workspace_tools.py`：统一装配至 `.runtime/install-env/`，向子进程透明注入 `PATH` 与 UTF-8 环境（`-I -X utf8 -B`）；`init_*` 自动向上两级探测 `GewuSpace/tools/` 所处工作区根。 |
| 文件系统、链接与权限 | Windows 无管理员权限无法建 Symlink（自动降级 NTFS Junction `mklink /J`，删除须 `rmdir`）、文件占用致 `os.replace` 偶发 `PermissionError`、`.runtime` 权限收紧（`icacls` / `chmod 0600`） | `_common.py`：`is_link_or_junction / create_dir_link / remove_link_or_junction`、带退避重试的 `atomic_write_text`、跨平台 `file_lock`；`init_win.cmd` 技能链接 Junction 降级与失败明确报错。 |
| 路径格式与防泄露脱敏 | Windows 盘符/UNC/反斜杠/大小写不敏感 vs POSIX 路径与 macOS 系统级 `/var` 软链 | `_common.py` + 根网关 `gewu`：统一归一化为 POSIX 相对路径与 `vol://` 逻辑地址，双正则（`_ABS_UNIX_RE / _ABS_WIN_RE`）全量擦除宿主机物理路径。 |
| 换行符与启动器门面 | `.cmd` 强制 `CRLF`，`.sh / .command / gewu` 强制 `LF`（混用即报错） | `GewuSpace/tools/.gitattributes` 固定换行；`init_*` 校准根网关与空间工具可执行位；根部仅保留 `< 10` 行纯转发壳 `gewu.command / gewu.cmd`。 |
| 跨进程隔离传输槽 | Tier-2 在 Linux/macOS 走 `AF_UNIX`，Windows 差异由网关分发驱动屏蔽 | 根网关 `gewu` 的 `gewu-mounts.json` 传输分发（演进中补齐 Windows Named Pipe / Loopback 通道），业务域零改动。 |

**唯一留在盒内、不反向依赖空间的部分**：封存微内核与盒外单文件脚本内的 `4~5` 行 Python 标准库文件锁（`msvcrt.locking` / `fcntl.flock`）及 `UTF-8 + LF` 落盘约定。因各域运行于 `python -I` 且 `runtime/` 受 16 位哈希独立封存，禁止 `import GewuSpace`；除此之外的一切平台重逻辑全部由空间承担。

---

## 4. 空间控制面能力全景与命令面

| 能力域 | 核心职责 | 命令形态 |
| :--- | :--- | :--- |
| 空间身份与环境自举 | 唯一 `space_id` 与指纹、`default_mount_mode` 全空间挂载基线；零依赖装配 CPython / Git / venv / 隔离浏览器；六项健康体检（根目录净空、零符号链接、SPACE.md 契约、零路径泄露与台账结构、固件双检、卷目录健康） | `space status \| init \| doctor`；`sh GewuSpace/tools/init_mac.sh --check-only --skip-browser --json` |
| 包供应链生命周期 | 防 Zip Slip / 压缩炸弹 / 符号链接验签，16 位清单与固件双检，别名与技能防冲突；原子上下线（venv 依赖、`_bundled_packs`、AGENTS.md 锚点、技能链接、冒烟）；热升级保留 `.local/` 与 `usecases/` 并做存量卷只读干跑回滚；`delete` 物理禁触碰数据卷；空间包完整性只读校验 | `pkg init \| list \| verify \| online \| offline \| update \| delete`；`space verify-bundle <zip>` |
| 数据卷路由与巡检 | 免软链外置卷、Fail-Closed 防脑裂、零实例名逻辑台账；跨域一键巡检各 `<Domain>-data/.git` 干净度与共享 `packs/` 引用盘点 | `volumes status \| set \| reset`；`space check-volumes` |
| 执勤身份与卷 ACL | 单调治理基线、`<Codename>-<client>` 防撞名代号、PBKDF2 工牌防冒签、零明文超管口令（失败冷却 + TTL/`--once` 令牌 + 审计）、`isolate/strict` 实例级读写隔离 | `whoami \| checkin \| identity-mode \| admin \| acl`；`space governance` |
| 统一网关与出站护栏 | 危险环境变量剥离、固件双检后 `python -I -X utf8 -B` 分发、`peer_domains` 白名单单跳协同、全回执路径盲化、Tier-3 防拖库限流与大回执溢写 | `./gewu.command <domain> <cmd>`；`peer-call --to <域> -- <cmd>` |
| 受控外部数据源（预留） | `catalog/sources.yaml` 声明外部连接器白名单与只读/限流/脱敏护栏；真实凭据仅存 `.runtime/secrets/` 或宿主环境，按域授权注入 | 目录预留，凭据代理随演进落地 |
| 运行态运维与宿主投影 | 在线域与共享包 `SKILL.md` 统一投影至 `.agents/skills/`（Windows Junction 降级）；过期会话与超期 `_spills/` 安全清理 | `space gc [--spill-ttl-hours N]`；`init_*` 技能同步 |

**空间写操作守卫**：`space init / sync-catalog / gc / governance`、`pkg` 写子命令与 `volumes set / reset` 统一经 `inspect_space_tool_dispatch` 校验——`ro` 挂载（含 `SPACE.md` 基线）直接拒绝；已启用超管口令时须有效提权令牌（一次性令牌原子核销并签发 `dispatch_nonce` 防重放）；开启卷 ACL 时已签到 Agent 会话禁止直接执行空间级变更；直调 `GewuSpace/tools/*.command` 与经根网关调用执行同一套守卫，无旁路。

---

## 5. 多域星型协同与零域间网状互调

### 5.1 Agent 即顶层编排主体

Agent 位于所有在线域上方，按 `SKILL.md` 通过 `./gewu.command <domain> <cmd>` 串联多域动作。域 A 代码内部禁止 `import` 域 B 模块或跨目录直读写 `volumes/<DomainB>-data/`（`tool_linter` AST 静态拦截）。确需域间单跳调用时，仅放行 `DOMAIN.md` `peer_domains` 显式声明的白名单（`peer-call --to <target> -- <cmd>`，空声明拒绝一切 peer 调用），调用链恒定保持单层星型结构，从拓扑上消除调用环路与跨卷锁死锁。

### 5.2 无锁多域松耦合协同三式

1. **技能级多域编排**：如 `GewuProduct` 门禁冻结取得 16 位 `pack_digest` 后，Agent 调 `ticket put --type dlv_ticket --set request_key="..."` 开立交付工单（确定性 `request_key` 保障重试幂等），两域代码层零感知。
2. **共享包算子串联**：`packs/` 无状态算子只读输入、草稿写 `workbench`、经 `put --attach` 入账，多域复用同一份实现，升级经 `forge promote-pack` 晋升闭环。
3. **静态外部文本指针与回执对账**：卡片以普通字符串字段（如 `external_refs: ["ticket:WS-0001/DLV-0001@<sha16>"]`）登记外部逻辑坐标与 16 位快照，不混用本卷 `[[双链]]`；任一协同域下线或替换，其余域账本读写与门禁校验 100% 独立运行。

---

## 6. 安全隔离分级（Tier 0..3）与现网落地状态

| 安全等级 | 部署形态 | 传输通道 | 现网状态 |
| :--- | :--- | :--- | :--- |
| **Tier 0 · 默认单空间** | 业务域与本地/外置 `volumes/` 共居单一 `GewuSpace` | `self`（免外部配置） | **已落地**：微内核 `strict_root_clean / strict_fields`、16 位固件双检、`SYS` 工单保护、单调治理与卷 ACL。 |
| **Tier 1 · 数据卷外置** | 代码仓与数据目录物理分离（`volumes set ../ws-data`） | `local_dir`（免软链配置指针） | **已落地**：Fail-Closed 卷解析、零实例名台账、分域 Git 自治。 |
| **Tier 2 · 跨用户隔离** | 同机拆分人类桌面账户与受限 Agent 账户 | `unix_socket`（`gewu-mounts.json` 声明，`SO_PEERCRED` 校验） | **已落地基础通道**：网关套接字转发与强制 `ro` 提权拦截；Windows 通道与 `allowed_peer_uids` 系统锁定槽随演进补齐。 |
| **Tier 3 · 跨机与网闸** | 外侧算力主机 + 内侧断网数据节点 | `mtls_https` / 离线 `.zip` 摆渡 | **演进预留**：空间级全局 `AntiExfiltrationGuard` 阈值已接入微内核；mTLS 传输驱动、跨空间三步握手（互认 -> 暴露能力同步 -> 单跳调用）与 A/B 双托管模式为后续阶段目标。 |

**跨空间演进保留约束**（后续阶段实施时不得破坏现网基线）：单跳上限 `hop_limit = 1` 防嵌套死锁与代理人混淆越权；复合主体 `<actor>@<caller_space_id>` 防撞名；数据侧不信任域侧转发的会话授权，人类签批走本地直连轨或挑战口令轨；`256-bit` 公钥钉扎与一次性 `nonce` 防重放。届时 `GewuSpace/` 目录结构、业务域代码与窄腰命令保持不变，仅新增传输驱动与宿主机分级槽位。

---

## 7. 存量工作区平滑演进路线

| 阶段 | 建设目标 | 状态与关键改动 |
| :--- | :--- | :--- |
| **阶段 1 · `GewuSpace` 单一同构收口** | 建立零内核薄控制面 | **已完成**：`wstools/` 与 `packages/` 迁入 `GewuSpace/tools/` 与 `GewuSpace/packages/`，整体剔除 `ObPack`；落地单调治理基线、固件双检 Fail-Closed 与防洗白同步、零实例名逻辑卷台账、`singleton` 感知与 ACL 过滤、空间写操作守卫、`default_mount_mode` 与 `anti_exfiltration` 真实接入、`space check-volumes / gc` 运维命令；保留根 `packs/` 与 `companion / optimize / promote-pack` 全部母机能力。 |
| **阶段 2 · Tier 2 通道完善与运行态治理** | 跨用户隔离与全局待办聚合 | 补齐 Windows 隔离传输通道、系统锁定槽 `allowed_peer_uids`、全空间未关草稿台与待人类审批工单聚合视图。 |
| **阶段 3 · 跨空间三步协议与分级槽位** | 跑通 Tier 3 与草稿台合并 | 落地宿主机系统槽/用户槽解析器、`256-bit` 公钥钉扎三步握手、单跳锁与复合主体、特权挑战签批；`workbench` 落位 `.runtime/workbenches/` 并在总线层合并 `status` 与分块二进制流。 |
| **阶段 4 · 异构连接器与因果向量同步** | 交付外部数据源受控接入 | 由母机发布双面结构守护域（内侧管理账本面 + 对外服务动作面），提供 `tabular:// / stream:// / blob:// / sink://` 窄腰动作集、防伪造取证存根与基于 `CausalGraph` 的向量增量同步/失活撤回。 |
