# Gewu Zone（格物域）· 统一工作空间与微内核造域底座

本工作空间（`Workspace`）为**格物域**（`Gewu Zone / gewuz.com`）的本地运行与工程实现载体，采用**单一同构 `GewuSpace` 薄控制面架构**（不区分域空间与数据空间，空间层自身不装载业务微内核）：由 `GewuSpace/` 统一收口空间身份总纲（`SPACE.md`）、单调治理基线（`policies/governance.yaml`）、程序包注册表（`packages/`）、零实例名逻辑数据卷目录（`catalog/`）以及 Windows / Linux / macOS 跨平台宿主适配与空间运维工具（`tools/`），配合根部开放共享无状态技能包 `packs/`（通用算子 `Operator`），共同承载 `GewuForge`、`GewuTicket`、`GewuProduct`、`GewuResearch`、`GewuAudit`、`GewuCompile` 六个在线工作舱（`Pod` / `WorkPod`，底层工程载体为受管业务域 `GewuDomain`）。对外标准名词映射见 [白皮书-09 第 2 章](docs/格物白皮书-09-格物App桌面与多模式协同工作台.md)，跨工作舱神经符号微探针协同架构见 [主题专篇](docs/主题专篇-神经符号校验范式与跨工作舱协同架构.md) 与 [白皮书-10](docs/格物白皮书-10-GewuCompile-神经符号语义编译工作舱与微探针范式.md)。

系统按职责清晰分为四层：

- **统一空间控制面 `GewuSpace/`**：管理空间身份、跨平台工具链自举、单调只收紧不降级的三挡执勤守卫与防外泄限流基线、免符号链接可配置数据卷（默认 `./volumes/` 或外部独立数据目录）、零私密实例名 `vol://` 逻辑卷台账与业务域程序包生命周期，受管文件 `100%` 零宿主机物理路径与零明文密钥；
- **盒内单层纯文件微内核 `<Domain>/runtime/`**：仅承担本域卡片账本导航、门禁校验与进程内 `starlark_lite` 纯函数规则求值，无动态插件层、无外部子进程依赖，16 位哈希（`sha256[:16]`）与 `GewuSpace/packages/registry.json` 双向锁定，支持整目录原子替换升级；
- **工作舱总纲 `DOMAIN.md` 与开放式 `schema/` 词典**：`DOMAIN.md` 供人类与 Agent 共读领域方法论；`schema/{layout,meta,gates,rules.star,<methodology>.yaml}` 限定目录边界、字段白名单、单卡状态转移表与行业受控词表；
- **开放共享技能包 `packs/` 与盒外无状态 `tools/*.py` / `hooks/*.py`**：多工作舱共用的无状态算子（如 `fmt-convert`、`url-harvest`、`source-slice`、`graph-search`、`bundle-export`、`semantic-probe`）置于根 `packs/` 并随独立域 `.zip` 自动封装 `_bundled_packs/`；域内通用底座工具从 `substrate/tool-catalog/` 按需物化配发。

[快速开始](#快速开始) · [空间与微内核组成](#统一空间控制面与单层微内核组成) · [空间治理、造域与包管理](#空间治理造域工坊与-gewu_pkg-包管理) · [标准命令与跨窗口接班](#面向业务-agent-的标准命令与冷启动接班) · [代码与数据分仓策略](#代码与数据分仓策略)

## 快速开始

首次克隆或解压工作空间后，按 [安装手册](INSTALL.md) 初始化本地隔离运行环境，随后在工作空间根目录执行（Windows 将 `./gewu.command` 替换为 `.\gewu.cmd`）：

```sh
# 1. 空间跨平台环境体检、健康诊断与在线域查询
sh GewuSpace/tools/init_mac.sh --check-only --skip-browser --json
./gewu.command space status
./gewu.command space doctor
./gewu.command space check-volumes
./gewu.command list-domains

# 2. 运行母机完整回归测试套件
./gewu.command forge test --scenario release
```

## 统一空间控制面与单层微内核组成

```mermaid
flowchart LR
    subgraph SPACE["GewuSpace 零内核薄控制面与跨平台宿主适配层"]
        GOV["SPACE.md + policies/governance.yaml · 空间身份与单调守卫/限流基线"]
        PKG["packages/ + catalog/ · 16 位固件双检注册表与零实例名 vol:// 逻辑卷台账"]
        TLS["tools/ · init_* / gewu_space / gewu_pkg / set_volumes / agent_identity"]
        GOV --> PKG --> TLS
    end

    subgraph PACKS["开放共享无状态技能包 packs/"]
        SPK["tool_sdk.py + fmt-convert / url-harvest / source-slice / graph-search / bundle-export / semantic-probe"]
    end

    subgraph DOMAINS["在线受管工作舱 WorkPods (Forge / Ticket / Audit / Research / Product / Compile)"]
        OWN["域自有演进区 (DOMAIN.md + schema/ + rules.star + tools/ 与 hooks/)"]
        SRT["盒内单层纯文件微内核 runtime/ (账本导航 + 门禁校验 · 16 位哈希双检)"]
        OWN --> SRT
    end

    TLS ==>|"统一网关 ./gewu.command 路由 · 固件双检 · 免软链数据卷寻址"| SRT
    SPK -.->|"uses_packs 只读输入 -> workbench 草稿 -> put 入账"| OWN
```

| 组成部分 | 目录位置 | 职责与规模约束 |
| :--- | :--- | :--- |
| 空间控制面与跨平台适配层 | `GewuSpace/{SPACE.md,policies/,packages/,catalog/,tools/}` | 极简标准库可信基（不装业务微内核、不捆绑编辑器私有插件包）：`SPACE.md` 声明空间身份与 `default_mount_mode`；`policies/governance.yaml` 固化单调守卫与 `anti_exfiltration` 阈值；`packages/` 管理在线、归档与离线域包；`catalog/volumes-registry.json` 登记零私密实例名的 `vol://<Domain>` 逻辑卷目录；`tools/` 统一屏蔽 Windows / Linux / macOS 平台差异。 |
| 盒内单层微内核 | `GewuForge/substrate/kernel/` → 注入 `<Domain>/runtime/` | 固定 `8` 个零第三方依赖的 Python 标准库文件（标准 PEP 8 多行排版，上限 `16,500` 行，零业务域耦合、无外部子进程依赖），16 位哈希与 `GewuSpace/packages/registry.json` 双向锁定：高频读写 `< 50 ms`、`status` 快速返回门禁缺口与未关 `active_workbenches`。 |
| 领域总纲、开放词典与共享技能包 | `<Domain>/{DOMAIN.md,schema/,AGENTS.md,rubrics/,skills/,usecases/,tools/,hooks/}` + `packs/<pack-id>/` | `DOMAIN.md` + `schema/{layout,meta,gates,rules.star}` 声明契约；跨多域复用的重型无状态解析与检索能力收敛于 `packs/`，单脚本 `<= 150` 行盒外工具经 `tool_linter` AST 校验物化配发。 |

详细设计见 [kernel-01](GewuForge/references/kernel-01-product.md) 至 [kernel-10](GewuForge/references/kernel-10-companion-workflow-recording-and-synthesis.md)。

## 空间治理、造域工坊与 `gewu_pkg` 包管理

```sh
# 1) 空间状态、分域数据卷 Git 巡检、运行态 GC 与六项健康检查
./gewu.command space status
./gewu.command space sync-catalog
./gewu.command space check-volumes
./gewu.command space gc
./gewu.command space doctor
./gewu.command space governance --identity-mode enforce --by User

# 2) 免符号链接配置外部或默认数据卷根目录（配置存于 .runtime/volumes-config.json）
./gewu.command volumes status
./gewu.command volumes set ../ws-data
./gewu.command volumes reset

# 3) 业务域包生命周期管理（上线归档至 GewuSpace/packages/archive/，下线至 GewuSpace/packages/disabled/）
./gewu.command pkg list
./gewu.command pkg verify GewuContract-v1.zip
./gewu.command pkg online GewuContract-v1.zip

# 4) 造域工坊（伴游录制自动凝结或模板草拟 -> 标准/诊断试车 -> 轨迹自动优化 -> 16 位指纹签批发布 -> 固件升级）
./gewu.command forge companion start --target GewuAudit --alias audit --title "采购合规审计域"
./gewu.command forge draft --target GewuContract --alias contract --title "法务合同审查域" --template contract-review
./gewu.command forge trial --target GewuContract --mode diagnose
./gewu.command forge optimize --target GewuContract --trial full
./gewu.command forge publish --target GewuContract --expected-sha <candidate_sha16> --by <签批人> --note "签批定版发布"
./gewu.command forge upgrade-substrate --target GewuContract

# 5) 发布空间包（含 GewuSpace/SPACE-BUNDLE-MANIFEST.json 完整性清单；可预置域并一键部署自举到新目录）
./gewu.command forge publish --bundle workspace --with-domains GewuContract --by <签批人> --note "签批发布空间"
./gewu.command space verify-bundle GewuWorkspace-bundle-v1.zip
./gewu.command forge publish --bundle workspace --with-domains GewuContract --deploy-to ../new-space --by <签批人> --note "签批发布并部署"
```

## 面向业务 Agent 的标准命令与冷启动接班

| 标准命令 | 职责与批处理能力 | 调用示例 |
| :--- | :--- | :--- |
| `status` | 零写盘，`10 ms` 内返回门禁缺口、最近 10 条 `devlog`、`STALE` 待复核卡、分级疑问、未关 `active_workbenches` 草稿台与 `orbit_next` | `./gewu.command product status --scope PROD-0001` |
| `put` | `< 50 ms` 单条或 `--batch -` 批量原子写入（校验 `schema/meta.yaml` 白名单与状态转移表、支持 `"$alias"` 批内互引、16 位哈希配图 `0644` 收编并自动记录 `devlog`） | `cat slices.json \| ./gewu.command product put --scope PROD-0001 --batch - --compact` |
| `query` | 零写盘检索、`--id A,B,C` 批量读卡、`--brief` 存量分诊、`--usecase` 路书匹配（兼容 `ro` 只读挂载） | `./gewu.command product query --scope PROD-0001 --q "" --limit 10` |
| `trash` | 下线移入 `_inactive/` 并回收空子目录（`offline`），软删归档与恢复（`delete` / `restore`），自动记录 `devlog` | `./gewu.command product trash --scope PROD-0001 --id RSK-0001 --mode offline` |
| `gate` | 执行内置硬规则、`rules.star` 与 `dicts.*` 断言、可选后台只读 `hooks`、16 位 `pack_digest` 按卡混合盲审及 `human-signoff` 签批冻结 | `./gewu.command product gate --scope PROD-0001 --id G1 --mode check` |

## 代码与数据分仓策略

| 仓库 / 区域 | 跟踪内容 | 版本与忽略规则 |
| :--- | :--- | :--- |
| 工作空间根代码仓 | `GewuSpace/`（含 `SPACE.md`、`policies/`、`packages/registry.json`、`catalog/`、`tools/`）、`packs/`、在线业务域程序目录、根网关与说明文档 | `.gitignore` 排除 `/volumes/`、`/.agents/`、`/.local/`、`/.runtime/`、`GewuSpace/packages/.pkg.lock`、`GewuSpace/packages/disabled/*` 与 `.zip` 缓存；受管文件修改走 `SYS` 工单并按显式路径提交。 |
| 数据卷目录（`./volumes/` 或外部数据目录） | `<Domain>-data/<Scope>/` 下的正式 `.md` 卡片、裁决记录与 `90-system/assets/<16位哈希>.<ext>` 过筛轻量配图 | 由各域 `tools/volume_git.py` 一域一仓使用临时索引独立提交；`00-dropzone/` 原始大文件、`90-system/tmp/` 工作台草稿、`90-system/logs/devlog.jsonl` 操作流水及导出包均排除在 Git 之外。 |
