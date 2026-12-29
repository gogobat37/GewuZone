# GewuSpace/tools · 空间环境初始化与治理运维工具集

面向工作区克隆初始化、空间健康治理、外部数据卷绑定与业务域包生命周期管理的空间级配套工具集（支持 macOS / Linux / Windows）。命名遵循工作区统一连接符约定：脚本使用 `_`（如 `init_mac.sh`、`gewu_space.py`、`gewu_pkg`、`set_volumes`、`workspace_tools.py`），文件夹与文档使用 `-`。

## 1. 包含工具与职责边界

| 分类 | 脚本入口 | 适用平台与职责 |
| :--- | :--- | :--- |
| 环境初始化（macOS） | `GewuSpace/tools/init_mac.sh` | 检测或下载独立 `CPython` 至 `.runtime/install-env/python`，委托共享核心 `_init_core.py` 完成域扫描、空工作区底座引导、`.runtime/install-env/venv` 装配与启动器校准。 |
| 环境初始化（Linux） | `GewuSpace/tools/init_linux.sh` | 面向 `x86_64` / `aarch64` glibc 检测或下载独立 `CPython`，委托共享核心 `_init_core.py` 装配隔离 `venv` 并校准 `gewu.command` 与空间工具启动器。 |
| 环境初始化（Windows） | `GewuSpace/tools/init_win.cmd` | 检测或下载独立 `CPython`，委托共享核心 `_init_core.py`（含便携版 `MinGit` 下载与 NTFS 目录联接适配）装配隔离 `venv` 并校准 `gewu.cmd`。 |
| 跨平台初始化核心 | `GewuSpace/tools/_init_core.py` | 统一承载三端环境初始化的域发现（含 `uses_packs` 对应 `PACK.yaml` 依赖与共享包技能链接）、空工作区底座自举、隔离环境校验与回执写入。 |
| 统一空间治理与体检 | `GewuSpace/tools/gewu_space.py`（启动器：`gewu_space.command` / `.cmd` 或 `./gewu.command space`） | 单一空间模型（不拆分域空间与数据空间）：管理 `GewuSpace/SPACE.md`、`policies/governance.yaml`、`catalog/volumes-registry.json` 与 `catalog/sources.yaml`，支持 `status`、`init`、`sync-catalog`、`doctor`（6 项空间健康与固件双检）、`verify-bundle`（空间包 16 位清单只读校验）、`check-volumes`、`gc` 与 `governance`。 |
| 业务域包生命周期管理 | `GewuSpace/tools/gewu_pkg`（启动器：`gewu_pkg.command` / `.cmd` 或 `./gewu.command pkg`） | 配合 `GewuSpace/packages/` 与根 `packs/` 执行 `init`、`list`、`verify`（16 位哈希与防路径穿越验签）、`online`（同步隔离 `venv`、随包共享 `packs/`、根 `AGENTS.md`、`.agents/skills/` 与 `catalog`）、`offline [--prune-env]`、`update`（保留本地 `usecases/` 并做存量卷只读兼容性干跑回滚）与 `delete`（仅删离线程序包，不触碰数据卷）。 |
| 外部数据卷目录配置 | `GewuSpace/tools/set_volumes`（启动器：`set_volumes.command` / `.cmd` 或 `./gewu.command volumes`） | 在不建任何符号链接的前提下，通过 `.runtime/volumes-config.json` 将本工作区的数据卷根目录指向外部真实目录（`status` / `set <target_dir>` / `reset`），自动刷新逻辑卷台账并统一脱敏为 `vol://`。 |
| 工作区配套与边界体检 | `GewuSpace/tools/workspace_tools.py` | 幂等维护根 `.gitignore`（确保外层代码仓忽略 `/volumes/` 与运行态目录），按域委托各在线域自身的 `tools/volume_git.py` 初始化本域独立数据卷 Git 仓，将 `GewuSpace/obpack.zip` 部署到数据卷根目录的 `.obsidian/` 及各域数据卷根目录 `<Domain>-data/.obsidian/`（首次部署时预置 Claudian 的启动工作目录），并按需部署隔离无头浏览器环境。 |
| Agent 执勤身份与三挡守卫 | `GewuSpace/tools/agent_identity.py` | 由根网关 `./gewu` 调用，联动 `GewuSpace/policies/governance.yaml` 基线与 `.runtime/identity/` 运行态，管理三挡守卫（`enforce` / `remind` / `auto`）、防撞名英文代号分配、工牌校验、PBKDF2 超管口令及数据卷读写 ACL。 |

## 2. 代码仓与分域数据卷 Git 治理分工

- **外层代码与空间配置仓**（工作区根 `.git`）：严格忽略 `/volumes/` 与 `/.runtime/`，受管源码、空间总纲、契约、共享 `packs/`、脚本与根文档变更由 `GewuTicket` 的 `SYS` 工单同频治理。
- **业务数据卷**（`<Domain>-data/.git`）：采用**一域一仓与本域自治**策略，由各业务域自身的 `tools/volume_git.py`（配合 `<alias>-volume-git` 技能）独立完成 `init`、`status` 与按 `--scope` 隔离快照 `commit`。

## 3. 快速使用

### 环境初始化与空间体检

```sh
sh GewuSpace/tools/init_mac.sh
./gewu.command space status
./gewu.command space doctor
```

Windows CMD 执行 `GewuSpace\tools\init_win.cmd` 与 `.\gewu.cmd space doctor`。

### 业务域包管理（`./gewu.command pkg`）

```sh
./gewu.command pkg init
./gewu.command pkg list
./gewu.command pkg verify GewuContract-v1.zip
./gewu.command pkg online GewuContract-v1.zip
./gewu.command pkg update GewuContract GewuContract-v2.zip
./gewu.command pkg offline GewuContract
./gewu.command pkg delete GewuContract
```

详见 [安装手册](../../INSTALL.md)。

### 外部数据卷目录配置（免符号链接）

```sh
./gewu.command volumes status
./gewu.command volumes set ../ws-data
./gewu.command volumes reset
```
