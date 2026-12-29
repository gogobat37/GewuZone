# GewuSpace 架构规范（01）：总体架构、控制面边界与母机治理关系

本篇确立 `GewuSpace` 统一工作空间控制面的总体设计原则、四层实体边界、目录结构与空间身份契约，并明确 **`GewuSpace` 运行时完全独立、演进生命周期由 `GewuForge` 统一受管** 的双向解耦模型。

相关文档：
- [space-02-gateway-bus-and-routing.md](space-02-gateway-bus-and-routing.md)：统一网关总线、子进程沙箱、固件执行前校验与星型协同路由
- [space-03-identity-auth-and-acl.md](space-03-identity-auth-and-acl.md)：多主体执勤身份、工牌防冒签、零明文超管口令与卷级 ACL
- [space-04-security-and-monotonic-governance.md](space-04-security-and-monotonic-governance.md)：单调治理基线、只读挂载不可降级、Fail-Closed 策略与防旁路威胁模型
- [space-05-package-volume-and-cross-platform.md](space-05-package-volume-and-cross-platform.md)：包供应链生命周期、免软链外部数据卷路由与三端宿主适配层
- [space-06-forge-lifecycle-and-compliance-audit.md](space-06-forge-lifecycle-and-compliance-audit.md)：`GewuForge` 对 `GewuSpace` 的全生命周期管理与空间/域合规安全审计

> [!IMPORTANT]
> **四项架构不变量**：
> 1. **零微内核薄控制面**：`GewuSpace/` 仅以纯 Python 标准库与跨平台薄壳维护空间身份、治理基线、包台账、卷路由与运维工具，自身不装载业务微内核 `runtime/kernel/`。
> 2. **运行时完全独立**：`GewuSpace` 与根网关 `gewu` 运行时不依赖 `GewuForge` 或任何在线业务域；剥离 `GewuForge` 的纯净业务空间可独立完成初始化、包上下线、权限治理与健康体检。
> 3. **演进由母机受管**：如同各独立业务域，`GewuSpace` 的草拟、沙盘试车认证、审计归因优化、签批定版发布与原子升级由 `GewuForge` 在 `vol://GewuForge/GewuSpace/` 工程卷中统一治理。
> 4. **零泄露确定性基线**：`GewuSpace/` 受 Git 跟踪文件 100% 零宿主机绝对物理路径、零明文密钥、零私密业务实例名，命名严格遵守「脚本用 `_`、文件夹与文档用 `-`」。

---

## 1. 四层实体拓扑与所有权划分

格物工作区采用**单一同构空间**形态（不拆分域空间与数据空间），工作区内所有受管实体按职责划分为四个正交层级：

| 层级 | 位置 | 核心载体 | 职责边界 |
| :--- | :--- | :--- | :--- |
| **空间控制面**（Space Control Plane） | `GewuSpace/` + 根 `gewu` | `SPACE.md`、`policies/`、`packages/`、`catalog/`、`tools/`、`references/` | 空间身份、单调安全基线、统一网关分发、执勤身份与 ACL、包供应链验签、免软链卷路由与三端环境自举。不解析业务卡片、不运行业务阶段门禁。 |
| **受管业务域**（Managed Domain） | `<GewuDomain>/` | 封存 `runtime/`、`DOMAIN.md`、`schema/`、`skills/`、`tools/`、`hooks/` | 独立闭环的领域规则与能力包；通过逻辑句柄 `vol://<Domain>/<Scope>` 读写本域账本，禁止 `import GewuSpace` 或跨域直读写他域数据卷。 |
| **共享技能包**（Shared Pack） | `packs/<pack-id>/` | `PACK.yaml`、`SKILL.md`、`scripts/*.py` | 跨多域复用的无状态算子（如 `fmt-convert`、`graph-search`、`source-slice`）；只读输入、草稿写 `workbench`、经微内核 `put` 入账。 |
| **业务数据卷**（Data Volume） | `volumes/<Domain>-data/` 或外置目录 | 按域隔离的 Markdown 卡片账本与 `90-system/` | 真相源持久化层；一域一 Git 仓自治（`tools/volume_git.py`），物理独立于代码仓与程序包生命周期（`pkg delete` 严禁触碰数据卷）。 |

```mermaid
flowchart TB
    subgraph CTRL["GewuSpace 薄控制面（零微内核 · 运行时独立）"]
        GW["根网关 gewu / .command / .cmd"]
        ID["身份与策略: SPACE.md + governance.yaml + agent_identity.py"]
        PM["供应链与目录: gewu_pkg + packages/ + catalog/"]
        OS["宿主适配与自举: _common.py + _init_core.py + init_*"]
        GW --> ID
        GW --> PM
        PM --> OS
    end

    subgraph DOMS["在线业务域（各自封存 runtime/ · 零反向依赖空间）"]
        D_T["GewuTicket（协同工单）"]
        D_P["GewuProduct / GewuAtlas / 自定义域"]
        D_F["GewuForge（造域与空间治理母机 · 可选装配）"]
    end

    subgraph SHARED["共享算子与真相源"]
        PK["packs/（无状态共享技能包）"]
        VOL["volumes/ 或外置数据目录（一域一 Git 仓）"]
    end

    USER["人类 / Agent（唯一顶层编排主体）"] -->|"./gewu.command"| GW
    GW ==>|"固件全量校验 + 身份/ACL/ro 守卫"| D_T
    GW ==>|"固件全量校验 + 身份/ACL/ro 守卫"| D_P
    GW ==>|"固件全量校验 + 身份/ACL/ro 守卫"| D_F
    D_F -.->|"工程态管理: draft / trial / optimize / publish / upgrade / audit"| CTRL
    PK -.->|"uses_packs"| D_P
    D_T --> VOL
    D_P --> VOL
    D_F --> VOL
```

---

## 2. 为什么空间控制面不装载微内核

1. **避免冷启动与升级死锁**：空间工具（`init_*`、`gewu_pkg`、`space doctor`）承担着裸机冷启动、固件验签、异常回滚与修复业务域 `runtime/` 的底层救砖职责。若空间层自身依赖微内核，一旦内核契约升级失败或空工作区未装配域包，控制面将失去自救能力。
2. **解耦各业务域的微内核演进节奏**：不同业务域随包封存各自版本的 `runtime/`（由 `substrate-manifest.json` 锁定），空间台账 `GewuSpace/packages/registry.json` 按域独立双检，不强迫所有域同步停机升级。
3. **防止域与空间的双向耦合**：业务域在 `python -I` 隔离模式下运行，严禁 `import GewuSpace`，确保每个业务域 `.zip` 发行包具备完全独立的可移植性与封存完整性。

---

## 3. 运行时独立与母机受管的双轨模型

`GewuSpace` 与普通业务域遵循同一条治理哲学——**运行期解耦、工程期受管**：

| 阶段 | 运行依赖 | 主导实体 | 核心契约 |
| :--- | :--- | :--- | :--- |
| **运行期**（Runtime） | 仅依赖 Python 3.9+ 标准库与宿主 OS 工具 | `GewuSpace` 自身 | 工作区即使卸载 `GewuForge`，`space` / `pkg` / `volumes` / 身份认证 / 业务域路由依然 100% 完整运行。 |
| **工程期**（Engineering） | 依赖 `GewuForge` 工坊引擎与测试套件 | `GewuForge` | 在 `vol://GewuForge/GewuSpace/` 维护 `10-discussion -> 20-mof -> 30-sandbox -> 40-releases -> 50-publish` 工程卷，通过 `draft -> trial -> optimize -> publish -> upgrade-substrate --space` 完成版本演进；通过 `forge audit` 持续巡检空间与所有业务域的合规性与完整性。 |

---

## 4. `GewuSpace/` 目录骨架与运行态边界

```text
<WorkspaceRoot>/
├── AGENTS.md                           # 工作区总入口（含在线域受管锚点块）
├── README.md / INSTALL.md / LICENSE    # 人类总览与跨平台安装手册
├── .gitignore / .gitattributes         # 忽略运行态与数据卷；锁定跨平台 LF/CRLF 契约
├── gewu / gewu.command / gewu.cmd      # 统一总线入口（TCB 根网关）
├── GewuSpace/                          # 【空间控制面 · 版本化受管目录】
│   ├── SPACE.md                        #   空间身份总纲（space_version / space_id / fingerprint / default_mount_mode）
│   ├── README.md                       #   空间管理中枢速查手册
│   ├── release-note.md                 #   GewuSpace 版本发布日志（Blog 风格）
│   ├── SPACE-BUNDLE-MANIFEST.json      #   工作区整包发行/部署 16 位完整性清单
│   ├── references/                     #   空间架构技术设计文档（space-01..06）
│   ├── policies/
│   │   └── governance.yaml             #   单调安全治理基线（可入 Git）
│   ├── packages/
│   │   ├── registry.json               #   在线/离线域安装台账与 16 位固件哈希锁
│   │   ├── archive/                    #   已签批域发行包与升级备份归档（不入 Git）
│   │   └── disabled/                   #   offline 下线暂存域目录（不入 Git）
│   ├── catalog/
│   │   ├── volumes-registry.json       #   零实例名域级逻辑卷台账（可入 Git）
│   │   └── sources.yaml                #   受控外部数据源白名单声明（零密钥）
│   └── tools/                          #   跨平台控制面脚本与公共底座
│       ├── _common.py                  #     平台链接/文件锁/原子写/路径脱敏/策略校验底座
│       ├── _init_core.py               #     三端共享初始化核心（空空间引导/PACK 依赖/技能同步）
│       ├── agent_identity.py           #     执勤身份、工牌、超管口令、ACL 与空间写守卫
│       ├── gewu_space.py(.command/.cmd)#     空间状态、体检、同步、GC、验包与治理命令
│       ├── gewu_pkg(.command/.cmd)     #     域包验签、上下线、兼容性干跑升级与安全删除
│       ├── set_volumes(.command/.cmd)  #     免符号链接数据卷目录配置
│       ├── workspace_tools.py          #     .gitignore 维护、分域 Git 委托与隔离浏览器装配
│       ├── init_mac.sh / init_linux.sh / init_win.cmd
│       └── .gitattributes
├── packs/                              # 开放共享无状态技能包
├── <GewuDomain>/                       # 在线受管业务域
├── volumes/                            # 默认数据卷根（可外置；不入外层 Git）
├── .agents/skills/                     # 技能发现投影链接（不入 Git）
└── .runtime/                           # 易失运行态（venv/identity/volumes-config/locks/_spills；不入 Git/不打包）
```

### `GewuSpace/SPACE.md` 身份契约

```yaml
---
schema_version: "gewu.space/v1"
space_version: "1.0.1"
space_id: "sp-ws04-885340b0"
space_name: "ws-04"
space_fingerprint: "885340b04f94ec27"
default_mount_mode: "rw"
---
```

- `space_version`：遵循语义化版本（`X.Y.Z`），由 `GewuSpace/tools/_common.py` 的 `SPACE_VERSION` 与 `forge publish --target GewuSpace` / `forge upgrade-substrate --space` 保持同步。
- `space_id`：须匹配 `^sp-[a-z0-9][a-z0-9-]{1,36}-[0-9a-f]{8}$`。克隆整包默认继承源 `space_id`；执行 `./gewu.command space init --name <新名>` 或打包时传入 `--space-name <新名>` 会自动生成带随机盐的独立 `space_id` 与 16 位 `space_fingerprint`。
- `default_mount_mode`：仅允许 `"rw"` 或 `"ro"`；解析失败或为非法值时 Fail-Closed 阻断，不回退放行。

---

## 5. 治理域演进蓝图（`GewuForge` × `GewuAudit`）

为进一步消除单域职责混杂与零起手命名摩擦，空间之上的治理域层演进为两个平级独立受管域，统一采用**时间有序 `2612-<8hex>` 对象卷**（支持标准增删查改 CRUD，不引入额外中间目录层）：

- **`GewuForge`**（`volumes/GewuForge-data/2612-<8hex>/`）：统一收口造域工程卷、伴游实操录制（`companion`）、沙盘隔离环境挂载试车与自动/指令问题记录及拆除（`trial`）、出厂认证签章（`certify`）、归因优化（`optimize`）、净室发包与固件/空间升级；
- **`GewuAudit`**（`volumes/GewuAudit-data/2612-<8hex>/`）：独立安全与合规专项审计域（下级目录开放弹性），由 `GewuSpace` 显式授予受控只读跨域扫描能力，覆盖空间防旁路基线、提示词注入、供应链与自定义专项审计。

详见 [space-06-forge-lifecycle-and-compliance-audit.md](space-06-forge-lifecycle-and-compliance-audit.md) 与 [forge-object-scope-and-tri-domain-architecture.md](../../GewuForge/references/forge-object-scope-and-tri-domain-architecture.md)。
