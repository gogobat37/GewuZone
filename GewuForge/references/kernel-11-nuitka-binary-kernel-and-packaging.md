# GewuKernel 架构规范（11）：微内核 Nuitka 原生编译、空间级单二进制底座与纯契约域包闭源分发方案

本篇定义封存微内核 `runtime/kernel/` 的非明文编译构建与闭源分发协议：确立「母机开发态明文源码 + 发布态 Nuitka AOT 原生机器码」双轨同构架构，将微内核从“每域重复拷贝一份明文 `runtime/kernel/*.py`”升级为 **`GewuSpace` 空间级预编译二进制底座**与**零内核纯声明式业务域包**（Cartridge-Only `.zip`），并规定构建工具链隔离、网关多级探测调度、子进程解释器脱钩、哈希与公钥防降级验签以及 `forge publish` 防漏发源码硬熔断机制。

相关文档：
- [kernel-02-technical-architecture-and-spec.md](kernel-02-technical-architecture-and-spec.md)：单层纯文件微内核拓扑、窄腰 CLI 接口与只读门禁探针协议
- [kernel-04-ecosystem-and-migration-roadmap.md](kernel-04-ecosystem-and-migration-roadmap.md)：造域工程卷、共享技能包 `packs/` 与包管理生命周期
- [kernel-05-decoupling-and-isolation-architecture.md](kernel-05-decoupling-and-isolation-architecture.md)：多级挂载隔离、`Tier 2` 套接字守护与固件清单双检协议
- [kernel-06-space-topology-and-communication.md](kernel-06-space-topology-and-communication.md)：`GewuSpace` 统一空间拓扑、根网关调度与跨平台路径盲化
- [forge-declarative-slimming-plan.md](forge-declarative-slimming-plan.md)：瘦域归核架构方案与业务域纯声明式解耦边界
- [kernel-12-offline-license-and-readonly-degradation.md](kernel-12-offline-license-and-readonly-degradation.md)：纯标准库非对称离线授权、试用期控制与只读告警降级协议

> [!IMPORTANT]
> 架构核心不变量：微内核源码继续严守 `100%` Python 标准库实现与行数上限，不引入任何运行时第三方编译包；Nuitka 与 C 编译器（`clang` / `gcc` / `MSVC`）仅驻留于母机发版环境或跨平台构建流水线，客户目标运行端保持**零编译器依赖**（单执行体或独立目录模式下甚至无需预装 Python）；闭源发布模式（`--kernel-mode binary | cartridge-only`）执行严格的 **Fail-Closed 防漏发硬熔断**——缺少目标平台预编译件时直接阻断打包，绝不静默回退塞入任何明文 `.py` 内核源码。

## 1. 设计背景与闭源分发架构选型

### 1.1 明文分发面临的双重工程痛点

在开发态与早期内部协同阶段，每个业务域目录（`<Domain>/runtime/kernel/*.py`）内嵌一份明文 Python 微内核便于快速调试与单包自举。但面向外部商业交付与规模化分发时，明文微内核存在两项明显短板：

1. **核心资产与授权门禁暴露**：微内核承载因果图谱保鲜、`starlark_lite` 纯函数规则求值、防重放盲审状态机以及离线授权验签（详见 `kernel-12`）。若以明文 `.py`（或极易被开源反编译器还原的 `.pyc` 字节码）下发，接收方或失控本地 Agent 可轻易窥探内部实现，甚至通过注释几行校验代码绕过固件锁与商业授权控制。
2. **多域重复携带内核导致体积冗余与换代繁琐**：完成「瘦域归核」后，业务域与微内核之间仅通过 `DOMAIN.md`、`schema/*.yaml`、`schema/rules.star` 与 `rubrics/*.md` 纯文本契约交互。继续在 `GewuTicket`、`GewuProduct`、`GewuAtlas` 等每个业务域下重复复制同一套内核文件，既造成分发冗余，又迫使每次底座小版本升级都要对所有已安装域逐一执行固件搬运。

### 1.2 为什么现有窄腰架构天然适配 Nuitka AOT 原生编译

微内核前期确立的严格边界，消除了 Python 项目做原生编译时 `95%` 以上的常见障碍：

- **零第三方 C 扩展链接包袱**：`GewuForge/substrate/kernel/` 仅依赖 Python 标准库（`json`、`sqlite3`、`hashlib`、`ast`、`socket`、`subprocess` 等），不含动态二进制科学计算或深度学习重包，Nuitka 转译 C 代码并静态/动态链接 `libpython` 的成功率与可移植性极高。
- **进程级 JSON 窄腰与零外部 `import` 耦合**：`workshop/tool_linter.py` 已在静态 AST 层禁止一切盒外脚本（`packs/`、`tools/`、`hooks/`）执行 `import kernel` 或 `import runtime`。外部世界与微内核的唯一交互面是根网关 `./gewu.command` 发起的标准命令行参数、标准输入输出 JSON 胶囊以及 `Tier 2` Unix Domain Socket 帧协议。将 `python3 runtime/kernel/cli.py` 替换为原生可执行文件 `gewu-kernel`，所有业务域契约与共享技能包零代码改动。

### 1.3 非明文分发技术路线对比与选型结论

| 技术路线 | 抗逆向与防篡改强度 | 母机打包端要求 | 客户运行端要求 | 架构选型定位 |
| :--- | :--- | :--- | :--- | :--- |
| **纯字节码归档**（`.pyc` / `kernel.pyz`） | 弱（仅防肉眼与 Agent 直读，反编译工具可高比例还原源码） | 零额外依赖（内置 `compileall`） | 须安装同次版本 Python（字节码魔数强绑定） | **不作为商业闭源方案**，仅可用于内部防误读 |
| **动态扩展模块**（`Cython` / `mypyc` 产 `.so` / `.pyd`） | 高（编译为原生机器码） | Python 编译包 + 系统 C 编译器 + `python3-dev` | 无需编译器，但须安装匹配的「OS × Python 次版本」环境 | 备选方案，矩阵维度较多（受宿主 Python 小版本制约） |
| **Nuitka 原生二进制**（`standalone` / `onefile`） | **高**（全模块转译 C 级机器码并剥离符号表，内嵌解释器） | 母机发版环境安装 `nuitka`、`zstandard` 与系统 C 编译器 | **零依赖**（无需编译器，亦不依赖目标机是否预装 Python） | **本地离线闭源交付主力方案** |
| **远端或受控容器守护**（扩展 `Tier 2/3` 为网络 RPC） | **极高**（内核零字节落入客户端磁盘） | 容器镜像构建链 | 需网络连接受控服务端或高权限隔离容器 | 面向高敏集中管控客户的补充部署形态 |

## 2. 空间级单二进制底座与纯契约域包拓扑

### 2.1 演进后的工作区与域包目录结构

闭源发布态下，微内核二进制统一上收至 `GewuSpace/bin/<platform-arch>/` 空间底座集中托管；业务域退化为纯粹的「声明式业务卡带」（Cartridge），不再随域重复存放内核代码：

```mermaid
flowchart LR
    subgraph FORGE["母机发版环境 (GewuForge)"]
        SRC["substrate/kernel/*.py (明文标准库源码 + 内置授权公钥)"]
        NUI["forge build-kernel (Nuitka + clang/gcc/MSVC)"]
        PRE["substrate/prebuilt/{darwin-arm64,linux-x86_64,win-amd64}/"]
        PUB["forge publish --kernel-mode binary | cartridge-only"]
        SRC --> NUI --> PRE --> PUB
    end

    subgraph TARGET["客户目标运行空间 (零源码 · 零编译器)"]
        GW["根网关 gewu / gewu.command / gewu.cmd"]
        BIN["GewuSpace/bin/<platform-arch>/gewu-kernel(.exe) + substrate-manifest.json"]
        LIC["GewuSpace/license.json (非对称离线签名证书)"]
        DOM["<Domain>/ (DOMAIN.md + schema/*.yaml + rules.star + rubrics/ + skills/ + hooks/)"]
        PCK["packs/* (开放无状态共享技能包)"]
        VOL["volumes/<Domain>-data/<Scope>/ (受控业务账本卷)"]
        GW -->|"校验 manifest 签名与哈希后拉起"| BIN
        BIN -->|"读取契约 (GEWU_CARTRIDGE_PATH)"| DOM
        BIN -->|"离线公钥验签"| LIC
        BIN <-->|"唯一正式写入口"| VOL
        PCK -->|"只读查询 / 草稿写 workbench"| BIN
    end

    PUB -->|"Workspace 空间包 (.zip)"| BIN
    PUB -->|"Cartridge-Only 纯契约域包 (.zip)"| DOM
```

目标工作区物理目录布局如下：

```text
Workspace/
├── gewu / gewu.command / gewu.cmd               # 极薄调度网关（保留明文标准库引导，无核心业务与验签私钥）
├── GewuSpace/
│   ├── license.json                             # 离线授权证书（含有效期/试用期与授权域清单，见 kernel-12）
│   ├── bin/
│   │   ├── substrate-manifest.json              # 预编译底座多平台 16 位哈希与母机数字签名清单
│   │   ├── darwin-arm64/
│   │   │   └── gewu-kernel                      # macOS Apple Silicon 原生编译底座（或 standalone 目录）
│   │   ├── linux-x86_64/
│   │   │   └── gewu-kernel                      # Linux x86_64 原生编译底座
│   │   └── win-amd64/
│   │       └── gewu-kernel.exe                  # Windows x64 原生编译底座
│   ├── packages/
│   │   └── registry.json                        # 记录 require_binary_kernel: true 与底座固件指纹锁
│   └── tools/                                   # 空间级包管理与身份管理薄工具
├── packs/                                       # 开放无状态共享技能包（fmt-convert / source-slice 等）
├── GewuProduct/                                 # 纯契约业务域（无 runtime/kernel/*.py 明文源码！）
│   ├── DOMAIN.md                                # 声明 schema_version: "gewu.kernel/v2" 与 min_kernel_version
│   ├── AGENTS.md
│   ├── schema/                                  # layout.yaml / meta.yaml / lifecycle.yaml / gates.yaml / rules.star
│   ├── rubrics/
│   ├── skills/
│   ├── tools/                                   # 仅保留 <= 6 个无状态草稿台算子（declarative 域为 0 个）
│   └── hooks/                                   # 纯只读门禁探针
└── volumes/                                     # 客户本地受控数据卷
```

### 2.2 三种发布模式（`--kernel-mode`）契约

`forge publish` 支持按交付对象显式指定内核封装策略：

| 发布模式 | 适用目标 | `.zip` 包内微内核形态 | 典型分发场景 |
| :--- | :--- | :--- | :--- |
| `cartridge-only` | 单个独立业务域（默认闭源推荐） | **零内核文件**（仅含契约、手册、探针与 `_bundled_packs/`，体积通常 `< 150 KB`） | 向已部署 `GewuSpace` 二进制底座的客户增发或升级新行业域卡带 |
| `binary` | `Workspace` 空间包或需独立自举的单域包 | 空间包打入 `GewuSpace/bin/<platform>/`；单域包打入 `<Domain>/runtime/bin/<platform>/`，**严禁含任何 `runtime/kernel/*.py`** | 客户首次离线整包安装 `GewuSpace` 工作区，或升级空间二进制底座 |
| `source` | 母机内部研发与开源基准测试 | 保留传统 `<Domain>/runtime/kernel/*.py` 明文固件清单 | 仅限母机研发仓自测，生产闭源流水线显式禁用 |

### 2.3 平台与架构标准化标识符

微内核预编译产物统一采用 `<os>-<arch>` 规范命名，由网关通过 `sys.platform` 与 `platform.machine()` 确定性映射：

| 操作系统 | `platform.machine()` 原始值 | 标准化 `<platform-arch>` 标识 | 可执行文件名 |
| :--- | :--- | :--- | :--- |
| macOS | `arm64` / `aarch64` | `darwin-arm64` | `gewu-kernel` |
| macOS | `x86_64` / `amd64` | `darwin-x86_64` | `gewu-kernel` |
| Linux | `x86_64` / `amd64` | `linux-x86_64` | `gewu-kernel` |
| Linux | `aarch64` / `arm64` | `linux-aarch64` | `gewu-kernel` |
| Windows | `AMD64` / `x86_64` | `win-amd64` | `gewu-kernel.exe` |

## 3. Nuitka 编译流水线与环境隔离规格

### 3.1 构建端与运行端环境严格脱钩

1. **普通工作区初始化零污染**：`GewuSpace/tools/init_{mac,linux,win}` 绝不安装 `nuitka` 或探测 C 编译器，确保终端用户与业务域 `.venv` 维持极简秒级初始化。
2. **母机按需构建环境**：仅在执行 `./gewu.command forge build-kernel` 的发版构建机（或三端持续集成构建节点）配置独立构建虚拟环境 `.local/build-venv/` 及系统编译器：
   - **Python 构建依赖**：`nuitka>=2.4`、`zstandard>=0.22`、`ordered-set`；
   - **系统 C 工具链**：macOS 使用系统命令行工具自带 `clang`；Linux 使用 `gcc`、`patchelf` 与 `python3-dev`；Windows 使用 `MSVC` 构建工具或 Nuitka 受控缓存的 `MinGW64`。
3. **不支持跨操作系统交叉编译的工程解法**：由于 Nuitka 需调用目标操作系统原生链接器绑定对应平台 `libpython`，单台开发机仅编译本机平台二进制用于本地闭源试车；正式三端发行包由三端构建节点分别执行 `forge build-kernel --platform <platform-arch>`，将产物汇总归档至母机 `GewuForge/substrate/prebuilt/<platform-arch>/`，随后 `forge publish` 即可在任意单机离线组装覆盖全平台（或指定平台列表）的发行包。

### 3.2 `standalone` 与 `onefile` 双形态选型与冷启动优化

高频 Agent 工作流中，`status / put / query` 单次调用耗时直接影响交互体感。Nuitka 提供两种产出形态，工程规范如下：

1. **`standalone` 独立目录形态**（推荐作为 `GewuSpace/bin/<platform-arch>/` 默认形态）：
   - 产物为 `GewuSpace/bin/<platform-arch>/kernel.dist/gewu-kernel(.exe)` 及同目录内嵌动态库；
   - **优势**：进程启动无需解压任何临时归档，冷启动延迟稳定在 **`15 ~ 30 ms`**（甚至优于明文 CPython 逐文件解析 `.py` AST 的启动耗时），且天然适配无临时目录执行权限的加固服务器。
2. **`onefile` 单执行体形态**（适合极简拷贝分发）：
   - 产物为单个压缩可执行文件 `GewuSpace/bin/<platform-arch>/gewu-kernel(.exe)`；
   - **关键防抖配置**：默认 Nuitka `--onefile` 每次运行均向系统临时目录解压载荷会导致数百毫秒额外延迟。必须显式配置固定缓存路径 `--onefile-tempdir-spec="{CACHE_DIR}/gewu-kernel-{VERSION}-{SHA16}"`（或由 `gewu` 网关设置受控缓存目录 `.runtime/bin-cache/`），实现**首次运行一次解压、后续调用 `< 30 ms` 零解压直跑**，同时由 `verify_substrate_manifest` 校验解压目录关键二进制摘要以防本地缓存投毒。

### 3.3 `forge build-kernel` 标准构建流程与编译参数

母机新增工坊构建子命令：

```sh
./gewu.command forge build-kernel \
  [--layout standalone|onefile] \
  [--public-key-file <离线公钥PEM或JSON路径>] \
  [--output-dir GewuForge/substrate/prebuilt]
```

标准构建步骤（全过程在临时净室构建目录执行，绝不修改 `GewuForge/substrate/kernel/` 源码）：

1. **净室拷贝与编译期常量固化**：
   - 将 `GewuForge/substrate/kernel/` 拷贝至临时构建沙箱 `build_stage/kernel/`；
   - 生成编译期只读常量模块 `build_stage/kernel/_build_consts.py`，写入 `COMPILED_BINARY = True`、`SUBSTRATE_VERSION`、构建时间戳、源码树整体 `source_tree_sha16` 以及从 `--public-key-file` 读取的离线授权验签公钥模数（见 `kernel-12`），使公钥与闭源强制开关直接编译进 C 常量段。
2. **调用 Nuitka AOT 编译**：
   ```sh
   python3 -m nuitka \
     --standalone \
     --follow-imports \
     --include-package=kernel \
     --python-flag=no_site,no_warnings \
     --noinclude-pytest-mode=nofollow \
     --noinclude-setuptools-mode=nofollow \
     --remove-output \
     --lto=yes \
     --output-filename=gewu-kernel \
     build_stage/kernel/cli.py
   ```
   - 显式启用 `--python-flag=no_site` 等效于源码态的 `python3 -I`，隔绝宿主机用户目录第三方包注入；
   - 启用 `--lto=yes`（链接时优化）并对产出二进制与动态库剥离调试符号（macOS/Linux 执行 `strip -x`），大幅压缩体积并消除函数局部变量与行号调试信息。
3. **编译产物冒烟自检与清单签发**：
   - 构建器自动在临时空工作区拉起新编译的 `gewu-kernel capabilities` 与最小账本 `put -> query -> gate` 闭环自检，确认退出码为 `0` 且输出合法脱敏 JSON；
   - 计算产出目录内全部二进制文件的 `16` 位哈希（及完整 `SHA-256`），生成 `GewuForge/substrate/prebuilt/<platform-arch>/substrate-manifest.json`。

## 4. 统一网关 `gewu` 探测调度与子进程脱钩机制

### 4.1 网关三级内核探测优先级与防降级锁

根网关 `gewu` 在加载任意 v2 业务域（含 `DOMAIN.md`）时，不再硬编码要求 `<Domain>/runtime/kernel/cli.py` 必须存在，而是按以下优先级确定内核执行入口：

1. **优先级 1**（空间共享二进制底座）：`GewuSpace/bin/<platform-arch>/kernel.dist/gewu-kernel(.exe)` 或 `GewuSpace/bin/<platform-arch>/gewu-kernel(.exe)`；
2. **优先级 2**（域内嵌独立二进制）：`<Domain>/runtime/bin/<platform-arch>/kernel.dist/gewu-kernel(.exe)` 或 `<Domain>/runtime/bin/<platform-arch>/gewu-kernel(.exe)`；
3. **优先级 3**（母机开发态明文源码）：`<Domain>/runtime/kernel/cli.py`。

**防明文劫持降级硬规则**（Anti-Downgrade Lock）：
- 当 `GewuSpace/packages/registry.json` 中声明 `"require_binary_kernel": true`（所有通过闭源空间包初始化的生产环境默认置为 `true`）时，**网关严禁回退至优先级 3 明文源码**。
- 即便有人手工在某个业务域下伪造了一份明文 `<Domain>/runtime/kernel/cli.py` 企图绕过编译二进制中的授权校验，网关也会直接忽略或拒绝，强制使用经哈希与公钥签名双重核验的二进制底座；若当前平台二进制缺失，直接返回 `GUARD: HALTED`（`E_BINARY_KERNEL_MISSING`）。

### 4.2 业务域寻址与盒外脚本 Python 解释器脱钩

将微内核抽离为独立编译二进制后，必须解决两项与源码态不同的运行时路径问题：

1. **通过 `GEWU_CARTRIDGE_PATH` 绑定目标业务域**：
   - 源码态下 `cli.py` 默认通过 `Path(__file__).resolve().parents[2]` 推断所在业务域目录；升级为 `GewuSpace/bin/` 共享二进制后，`__file__` 指向空间二进制目录而非具体业务域。
   - 根网关 `gewu` 在拉起二进制内核时，统一在清洗后的受控环境变量中显式注入 `GEWU_CARTRIDGE_PATH=<Domain绝对路径>` 与 `GEWU_WORKSPACE_ROOT=<工作区根路径>`（现有 `cli.py:main()` 已原生支持优先读取这两个环境变量！）。
2. **严禁在编译二进制内直接用 `sys.executable` 拉起 `hooks/*.py`**：
   - **Nuitka 经典陷阱**：在 Nuitka 编译后的进程中，`sys.executable` 指向的是**编译后的 `gewu-kernel` 二进制自身**，而非系统 `python3` 解释器！若 `gates.py:_run_ro_hook()` 继续执行 `[sys.executable, "-I", "-B", "hooks/check_xxx.py"]`，会导致递归拉起 `gewu-kernel` 并报参数错误 `E_UNEXPECTED_POSITIONAL`。
   - **标准脱钩协议**：新增内核辅助函数 `resolve_host_python(workspace_root, domain_root)`，按固定顺序解析用于运行盒外只读 `hooks/*.py` 的纯净 Python 解释器：
     1. 根网关显式注入的受控环境变量 `GEWU_HOST_PYTHON`（由外层 `gewu` 启动时记录其自身解释器路径）；
     2. 域专属或空间共享虚拟环境（`.local/venvs/<Domain>/bin/python3` 或 `.venv/bin/python3`，Windows 为 `Scripts/python.exe`）；
     3. `shutil.which("python3")` / `shutil.which("python")`（校验实际路径不等于当前 `gewu-kernel` 二进制自身）；
     4. 若目标机器完全未装 Python 且当前门禁声明了 `hooks/*.py`，则明确返回 `E_HOOK_PYTHON_MISSING` 指引执行空间环境初始化（而纯 `schema/*.yaml + schema/rules.star` 的零探针纯声明式门禁在无 Python 裸机上依然 `100%` 正常运行！这也进一步彰显了 `kernel-09` 进程内 `starlark_lite` 替代盒外 Python 探针的巨大价值）。

### 4.3 固件清单哈希与母机数字签名双重防篡改

在明文态下，`verify_substrate_manifest` 核对文件 `16` 位哈希与 `registry.json` 的 `firmware_files_sha16`。在闭源商业分发态下，为防止本地高权限用户同时替换 `gewu-kernel` 二进制并重新伪造 `substrate-manifest.json` 与 `registry.json` 中的哈希值：

1. **清单签名锚定**：母机在 `forge build-kernel / publish` 生成 `substrate-manifest.json` 时，使用母机离线私钥对清单规范化 JSON（`domain/platform/version/files`）附加 `signature` 字段；
2. **双向互验**：
   - 外层网关拉起前快速核对 `substrate-manifest.json` 与 `registry.json` 的 `16` 位摘要；
   - 编译进机器码的 `gewu-kernel` 启动时，用机器码内置公钥校验 `substrate-manifest.json` 的签名合法性，并核验自身可执行文件磁盘字节流哈希与签名清单一致，形成完整闭环。

## 5. `forge publish` 防漏发熔断与 `gewu_pkg` 升级协同

### 5.1 `forge publish` 闭源打包与防源码泄露硬扫描

在 `GewuForge/workshop/engine.py` 的发布流水线中增加三道安全闸门：

1. **预编译底座完备性检查**：当 `--kernel-mode binary` 时，检查请求的目标平台（默认当前平台或 `--platforms darwin-arm64,linux-x86_64,win-amd64`）在 `GewuForge/substrate/prebuilt/` 下均存在通过验签的二进制产物；任一平台缺失立即抛出 `E_BINARY_KERNEL_MISSING` 中止发布，**严禁回退拷贝 `substrate/kernel/*.py`**。
2. **契约版本声明写入**：当 `--kernel-mode cartridge-only` 时，在 `RELEASE-MANIFEST.json` 中写入：
   ```json
   {
     "package_kind": "domain-cartridge",
     "kernel_mode": "cartridge-only",
     "kernel_schema": "gewu.kernel/v2",
     "min_substrate_version": "2.2.0",
     "uses_packs": ["fmt-convert", "source-slice"]
   }
   ```
3. **出包后 ZIP 条目零源码终检**（Post-Archive Audit）：压缩包 `.zip` 写入磁盘后、返回成功胶囊前，发布器自动重新打开 `.zip` 遍历 `namelist()`：凡在 `binary` 或 `cartridge-only` 模式下检出任何匹配 `(^|/)runtime/.*\.py$` 或 `_build_consts\.py$` 的条目，立即物理删除该 `.zip` 并抛出 `E_SOURCE_LEAK_BLOCKED`（`GUARD: HALTED`）。

### 5.2 `gewu_pkg`（`./gewu.command pkg`）安装与升级兼容规则

| 操作命令 | 包类型 | 执行动作与兼容性核验 |
| :--- | :--- | :--- |
| `pkg online <Domain>.zip` | `cartridge-only` 纯契约域包 | 1. 校验 `RELEASE-MANIFEST.json` 哈希锁；2. 检查本地 `GewuSpace/bin/<当前平台>/`（或母机源码底座）版本 `>= min_substrate_version`，版本过低报 `E_KERNEL_UPGRADE_REQUIRED`；3. 解包共享 `_bundled_packs/` 至 `packs/`，部署纯契约域目录并登记 `registry.json` |
| `pkg update <Workspace>.zip` | 含 `GewuSpace/bin/` 的空间底座包 | 1. 验签新二进制底座；2. 对工作区内所有在线业务域执行只读 `ops --mode verify-firmware` 与 `status --mount-mode ro` 兼容性干跑；3. 全部通过后原子替换 `GewuSpace/bin/`，任一域不兼容则自动回滚旧版二进制 |
| `forge upgrade-substrate --target <D>` | 母机仓或混合仓存量域 | 支持 `--to-cartridge-only` 一键剥离存量业务域下的明文 `<Domain>/runtime/`，平滑切换至 `GewuSpace/bin/` 统一底座 |

## 6. 错误码契约与分阶段落地计划

### 6.1 新增错误码一览

| 错误码 | 守卫级别 | 触发条件 | 恢复或处置指引 |
| :--- | :--- | :--- | :--- |
| `E_BINARY_KERNEL_MISSING` | `GUARD: HALTED` | 闭源打包缺少目标平台预编译件，或 `require_binary_kernel: true` 运行空间缺少本机架构二进制 | 在构建端补跑 `forge build-kernel` 或安装含对应 `<platform-arch>` 的空间底座包 |
| `E_SOURCE_LEAK_BLOCKED` | `GUARD: HALTED` | `binary / cartridge-only` 发布包终检发现残留 `runtime/**/*.py` 明文文件 | 自动销毁问题包并排查打包过滤白名单 |
| `E_KERNEL_DOWNGRADE_FORBIDDEN` | `GUARD: HALTED` | 生产闭源空间检测到企图回退执行明文 `runtime/kernel/cli.py` | 移除违规明文目录，保持由 `GewuSpace/bin/` 签名二进制接管 |
| `E_KERNEL_UPGRADE_REQUIRED` | `GUARD: INPUT_REQUIRED` | 待上线纯契约域包要求的 `min_substrate_version` 高于当前空间二进制底座版本 | 先执行 `./gewu.command pkg update` 升级 `GewuSpace` 底座包 |
| `E_HOOK_PYTHON_MISSING` | `GUARD: INPUT_REQUIRED` | 裸机未安装 Python 解释器但当前门禁配置了盒外 `hooks/*.py` 子进程探针 | 运行空间 `init` 配齐虚拟环境，或将探针规则迁移至进程内 `schema/rules.star` |

### 6.2 分阶段实施路线（`SYS` 工单拆分建议）

1. **阶段一**（解释器脱钩与网关多级探测）：在 `gates.py` 落地 `resolve_host_python` 消除 `sys.executable` 自递归隐患；在 `gewu` 与 `GewuSpace/tools/gewu_pkg` 支持 `GewuSpace/bin/<platform-arch>/` 探测、`GEWU_HOST_PYTHON` 传递、`require_binary_kernel` 防降级锁与 `cartridge-only` 无内核域包识别（与源码态 `100%` 向后兼容）。
2. **阶段二**（`forge build-kernel` 与 `publish` 闭源模式）：在 `GewuForge/workshop/` 新增独立编译驱动模块 `binary_builder.py`，打通净室常量注入、Nuitka `standalone / onefile` 编译、冒烟自检、`substrate/prebuilt/` 归档以及 `forge publish --kernel-mode binary|cartridge-only` 零源码终检门禁。
3. **阶段三**（存量域切换纯契约形态与三端构建流水线）：为三端持续集成节点配置自动构建脚本产出预编译底座，验证 `GewuTicket`、`GewuProduct`、`GewuAtlas` 在剥离域内 `runtime/` 明文源码、仅靠 `GewuSpace/bin/gewu-kernel` 驱动下 `100%` 通过全量 `release` 回归套件。
