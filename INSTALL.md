# 格物域（Gewu Zone）工作空间安装与初始化手册

工作空间（`Workspace`）采用**单一同构 `GewuSpace` 空间控制面与各工作舱/业务域 `<Domain>-data/` 独立数据卷分仓自治**（不区分域空间与数据空间）管理。本仓库不包含预编译虚拟环境（`.runtime/`）或业务数据（`volumes/`）。无论是通过 `git clone` 还是拷贝目录部署，首次使用前均通过 `GewuSpace/tools/` 对应平台脚本完成跨平台环境自举与体检，后续空间治理、外部数据卷绑定与业务域包上下线统一通过 `./gewu.command space`、`./gewu.command volumes` 与 `./gewu.command pkg` 管理。

## 1. 第一步：运行 `GewuSpace/tools` 初始化环境

在工作空间根目录按宿主平台执行：

- **macOS**（`arm64` / `x86_64`）：
  ```sh
  sh GewuSpace/tools/init_mac.sh
  ```
- **Linux**（`x86_64` / `aarch64` glibc）：
  ```sh
  sh GewuSpace/tools/init_linux.sh
  ```
- **Windows**（CMD，`x86_64` / `arm64`）：
  ```bat
  GewuSpace\tools\init_win.cmd
  ```

### 初始化器自动完成的工作

1. **Python 3.9+ 与 Git 检测**：检测本机可用 Python 3.9+（含 `venv`、`ensurepip`、`ssl`）与 Git；本机缺失时支持自动下载官方 SHA-256 校验的独立 CPython `3.12.16` 至 `.runtime/install-env/python`（Windows 同步支持便携版 `MinGit`）。
2. **空间与分域数据卷边界核验**：确认根代码仓忽略 `/volumes/` 与 `/.runtime/`，并按在线域委托各域自身的 `tools/volume_git.py` 初始化本域独立数据卷 Git 仓。
3. **动态发现工作舱（业务域）与隔离环境装配**：自动发现工作空间内所有在线工作舱（受管业务域），建立或复用 `.runtime/install-env/venv`，按需安装域声明依赖并执行 `pip check`。
4. **统一网关启动器与技能发现同步**：校准 `gewu`、`gewu.command` / `gewu.cmd` 与 `GewuSpace/tools/*.command` 可执行权限，将在线域的 `skills/*/SKILL.md` 同步至 `.agents/skills/`（Windows 无管理员权限自动降级为目录联接 `mklink /J`），并逐域验证 `capabilities`。
5. **Obsidian 配置包部署**：将 `GewuSpace/obpack.zip` 解压并同步拷贝到数据卷根目录的 `.obsidian/` 及各域数据卷根目录 `<Domain>-data/.obsidian/`（无论以 `volumes/` 整体还是单独以某域 `<Domain>-data/` 作为 Obsidian 库打开均直接生效；已有同名文件会被覆盖）。首次部署时会把 Claudian 的启动工作目录预置为工作空间根目录，已有设置不覆盖。

### 常用可选参数

- `--check-only`：纯只读体检，不修改任何磁盘文件。
- `--with-browser`：按需安装可选的隔离无头浏览器及套件（Node.js + Playwright Chromium；默认不安装）。
- `--skip-browser`：跳过隔离无头浏览器安装（默认行为，保留参数兼容）。
- `--offline --wheels-dir <dir>`：纯离线环境安装依赖包。
- `--reinstall`：重建 `.runtime/install-env/venv`。
- `--json`：输出机器可读的 JSON 初始化与体检回执。

详细空间目录职责与跨平台适配工具说明见 [GewuSpace/README.md](GewuSpace/README.md) 与 [GewuSpace/tools/README.md](GewuSpace/tools/README.md)。

## 2. 第二步：核对空间状态、外部数据卷与回归自检

初始化完成后，使用统一网关验证空间治理、数据卷台账与在线域就绪状态：

```sh
./gewu.command space status
./gewu.command space doctor
./gewu.command space check-volumes
./gewu.command volumes status
# 可选：免符号链接将数据卷目录指向外部数据仓（如 ../ws-data）
./gewu.command volumes set ../ws-data
./gewu.command pkg init
./gewu.command forge test --scenario smoke
```

## 3. 第三步：打造与管理独立业务域生命周期

按 [GewuForge 域入口](GewuForge/AGENTS.md) 与 [实战路书 UC-01](GewuForge/usecases/UC-01-zero-code-domain-forging.md) 依次执行 `companion / draft -> trial -> publish` 生成独立业务域 `.zip` 包，并通过 `./gewu.command pkg verify | online | offline | update | delete`（或 `./GewuSpace/tools/gewu_pkg.command`，Windows 使用 `.\gewu.cmd pkg`）管理业务域上下线与升级。

## 4. 从已发布空间包安装（克隆部署）

源工作空间经 `./gewu.command forge publish --bundle workspace [--with-domains A,B] --by <签批人> --note "<授权指令>"` 产出 `GewuWorkspace-bundle-vN.zip`（含 `GewuSpace/SPACE-BUNDLE-MANIFEST.json` 16 位完整性清单，排除宿主机 `.venv/.local/.runtime`）。目标机器两种安装方式：

```sh
# 方式一：源工作空间一键部署自举（目标须为工作空间外新建/空目录；自动 pkg init + space doctor + 各域 capabilities 冒烟，失败整体回滚）
./gewu.command forge publish --bundle workspace --with-domains GewuContract --deploy-to ../new-space --by <签批人> --note "签批发布并部署"

# 方式二：拷走 zip 手动安装（先只读校验完整性，再解压初始化）
./gewu.command space verify-bundle GewuWorkspace-bundle-v1.zip
mkdir new-space && cd new-space
unzip ../GewuWorkspace-bundle-v1.zip
./gewu.command pkg init
./gewu.command space doctor
```

克隆沿用包内 `space_id`（同一空间副本）；需要独立空间身份时在克隆内执行 `./gewu.command space init --name <新空间名>`。治理基线随包克隆，单调只收紧规则照常生效。
