# GewuKernel 架构规范（04）：母机造域工程卷、MOF 议案、待分发工具库、ZIP 发布与 `gewu_pkg` 包管理

本篇定义独立业务域内部「封存微内核 `runtime/` 与域自有资产」的所有权边界、母机 `GewuForge` 按目标域组织的造域工程卷（`10-discussion -> 20-mof -> 30-sandbox -> 40-releases -> 50-publish`）、互动共创与自主生成造域流程、待分发工具母本库（`substrate/tool-catalog/`）及 AST 静态检查、打包与部署分离的 `.zip` 发布协议、目标工作区 `GewuSpace/tools/gewu_pkg` + `GewuSpace/packages/` 包管理操作、显影舞台本地微桥安全约束以及演进重构路线。

相关文档：
- [kernel-01-product.md](kernel-01-product.md)：问题复盘、窄腰命令集设计依据与整体分工
- [kernel-02-technical-architecture-and-spec.md](kernel-02-technical-architecture-and-spec.md)：单层微内核拓扑、原子落盘与目录迁移、状态流转、冷启动接班、门禁校验与盒外工具协议
- [kernel-03-data-and-orchestration-protocol.md](kernel-03-data-and-orchestration-protocol.md)：文本载体分工、16 位哈希、`DOMAIN.md` 与 `schema/*.yaml` 词典、二进制分类管控与切片取证协议
- [kernel-05-decoupling-and-isolation-architecture.md](kernel-05-decoupling-and-isolation-architecture.md)：解耦边界与渐进式安全隔离部署拓扑
- [kernel-06-space-topology-and-communication.md](kernel-06-space-topology-and-communication.md)：单一同构 `GewuSpace` 薄控制面、跨平台宿主适配边界、单调治理与多域星型协同
- [kernel-09-starlark-lite-rules-engine.md](kernel-09-starlark-lite-rules-engine.md)：微内核进程内 `starlark_lite`（`schema/rules.star`）纯函数规则引擎、应用范式与能力边界指南
- [forge-declarative-slimming-plan.md](forge-declarative-slimming-plan.md)：无状态共享技能包 `packs/`、双档脚本配额与瘦域归核实装档案

## 1. 独立业务域的内部所有权划分

移除动态插件层并将周边工具迁至盒外后，工作区内各业务域的 `runtime/` 保持完全一致；领域方法论、机器词典与配套脚本全部归入域自有演进区。

### 1.1 域自有演进区：`DOMAIN.md`、`schema/`、手册评分表与盒外 `tools/hooks`

建域时由 `GewuForge` 根据 `20-mof` 议案渲染契约与手册，并从 `substrate/tool-catalog/` 选配物化（或按需定制）盒外脚本；发布后所有权移交该业务域自行维护，后续执行 `upgrade-substrate` 升级微内核时不覆盖此区域：

| 自有资产组件 | 路径约定 | 体积上限 | 职责与编写要求 |
| :--- | :--- | :---: | :--- |
| 领域总纲 | `<Domain>/DOMAIN.md` | 扁平头 + 结构化 MD | 顶部扁平 YAML 头（含 `domain_tier: declarative\|assisted` 与 `uses_packs: [...]`）供根网关与包管理器识别；正文说明领域目标、方法论与对象关系图。 |
| 开放式机器词典与纯函数规则 | `<Domain>/schema/*.yaml` + `rules.star` | `layout<=80` / `meta<=240` / `lifecycle<=120` / `gates<=160` / `rules.star<=300` 行 | 限定目录与 `unmanaged_dirs`（`strict_root_clean`）、字段与 `sidecar_slots`（`strict_fields`）、状态转移表、门禁拓扑及 `starlark_lite` 进程内纯函数业务规则。 |
| 域入口与意图路由 | `<Domain>/AGENTS.md` | `<= 12,000` 字节 | 说明安全边界、冷启动接班命令、共享 `packs/` 与无状态工作台调用方式以及“业务意图/门禁阶段 → `SKILL.md`”路由表。 |
| 门禁盲审评分表 | `<Domain>/rubrics/G*.md` | `<= 40` 行/门 | 定义各门禁语义验收标准（检查原文切片引用准确性、配图文字图解完整度、反例有效性与活跃约束遵循情况）。 |
| 盒外作业技能卡 | `<Domain>/skills/*/SKILL.md` | `<= 50` 行/卡 | 说明激活条件、调用 `./gewu.command forge tool workbench` 与共享 `packs/` 整理草稿并经 `put(--batch \| --attach \| --ingest-from)` 入账的闭环流程。 |
| 实战避坑路书 | `<Domain>/usecases/UC-*.md` | 按需沉淀 | 免 `SYS` 工单持续补充：记录常见错误对策与实测命令序列，通过 `query --usecase` 检索；`gewu_pkg update` 升级域时自动合并保留本地新增路书。 |
| 盒外作业与运维脚本 | `<Domain>/tools/*.py` *(双档配额)* | 默认 `<= 150` 有效行；`declarative` 档 `0` 私有工具，`assisted` 档自有 `<= 6` 个 / `<= 800` 有效行 | `tool-catalog` 标准底座不计入私有配额；一切盒外脚本严禁直写正式数据卷（仅允许写 `90-system/tmp/wb-*` 或 `60-exports/`），单域孵化成熟技能可通过 `forge promote-pack` 晋升至共享 `packs/`。 |
| 过门只读探针 | `<Domain>/hooks/*.py` *(按需配发)* | 默认 `<= 150` 有效行（`declarative` 档 `<= 2` 个） | 供 `gate` 或 `transition_guards` 在只读快照上调用：纯只读零写盘、零子进程、零网络，仅用于 HTML DOM 树或逐行排版等结构探针。 |

### 1.2 盒内封存固件区：`<Domain>/runtime/`

- **组成内容**：单层纯文件微内核标准库源码（固定 `8` 文件、标准 PEP 8 多行排版，上限 `16,500` 行，无第三方 pip 依赖、无外部 `git` 子进程调用，涵盖账本导航、门禁校验、通用状态转移表引擎、自动 `devlog`、目录布局、配图 `0644` 收编、文件与子目录迁移及空目录回收、双链自愈与分区索引 `_index.base`）+ `substrate-manifest.json` 逐文件 16 位哈希（`sha256[:16]`）清单；显影舞台静态渲染与本地微桥按 TCB 隔离原则完全外迁至 `./gewu.command forge tool cockpit_stage` 独立子进程执行（微内核仅落盘纯 JSON `stage-delta.json`，严禁进程内 `importlib` 加载域脚本）。
- **整目录原子升级**：各业务域注入同一份 `runtime/` 镜像；业务域不得手工修改 `runtime/`（启动时核对哈希清单，不一致即触发 `GUARD: HALTED`）；内核更新时执行 `./gewu.command forge upgrade-substrate --target <Domain>` 整目录替换 `runtime/`，不产生代码合并冲突。

## 2. `GewuForge` 造域工程卷、造域工作流与待分发工具库

### 2.1 按目标域组织的工程数据卷拓扑（`volumes/GewuForge-data/<TargetDomain>/`）

母机 `GewuForge` 在 `volumes/GewuForge-data/` 下为每个待创建的业务域建立独立工程作用域，记录从需求推敲、特性议案、多轮沙盘试车到定版与 `.zip` 打包的全过程：

```text
volumes/GewuForge-data/<TargetDomain>/
├── 00-index/
│   └── INDEX.md                        # 造域项目索引（当前生效 MOF、活跃沙盘与最新 Release 链接）
├── 00-dropzone/                        # [不入数据 Git] 用户提供的行业 SOP、既有制度原件、参考样例
├── 10-discussion/                      # [扁平目录 · 4 位自由排序号] 需求讨论过程与分项结论卡
│   ├── domain-0001-领域定位与方法论边界.md
│   ├── schema-0001-对象词典与状态流转设计.md
│   └── tool-0002-原件清洗与专属对账工具选型.md
├── 20-mof/                             # [扁平目录 · 4 位自由排序号] Map of Features 造域特性议案
│   ├── mof-0001-初版特性议案.md
│   └── mof-0002-补充免画原型模式与词表修订案.md
├── 30-sandbox/                         # [多轮隔离试车沙盘] 每个版本附完整 README.md
│   ├── 01/
│   │   ├── README.md                   #   本轮沙盘说明（关联 MOF 双链、变更摘要、试车工况与指标结果）
│   │   ├── domain_pkg/                 #   可运行域包草案（DOMAIN.md + schema/ + 手册评分表 + tools/hooks + runtime/）
│   │   └── trial_data/                 #   隔离试车实例卷与测试日志（与 domain_pkg 分目录存放，不混入 release）
│   └── 02/
│       └── README.md & domain_pkg/ & trial_data/
├── 40-releases/                        # [净室只读正式发行版] 剥离 trial_data，定版后不可原地覆写
│   └── v1/
│       ├── README.md                   #   发行说明（适用场景、对象与门禁清单、工具依赖、兼容性说明）
│       ├── RELEASE-MANIFEST.json       #   逐文件 16 位哈希（sha256[:16]）封存清单（后续改动须发 v2）
│       └── <TargetDomain>/             #   自包含纯净业务域目录树
├── 50-publish/                         # [不入数据 Git] 产出的 <TargetDomain>-v1.zip 或工作区合集 .zip
└── 90-system/                          # assets/（16位哈希配图）、decisions/、logs/devlog.jsonl、tmp/
```

#### 编号解耦与关联约定
1. **`10-discussion` 与 `20-mof` 扁平目录自由改序号**：
   - 两个目录均保持无子目录的扁平结构，文件名采用 `<分类>-<4位序号>-<主题>.md`（如 `domain-0001-...`、`schema-0001-...`、`mof-0001-...`）标示阅读顺序；
   - 每张卡片 YAML 头部记录 8 位不可变内部标识 `uid`（如 `uid: "a7c91e04"`），文件名中的 4 位序号仅用于阅读排序。用户在本地重命名、穿插或调换序号时，内核按 `uid` 识别卡片并自动更新卷内 `[[双链]]`。
2. `10-discussion`、`20-mof`、`30-sandbox`、`40-releases` 通过显式双链多对多关联：
   - 各目录之间不做隐式序号绑定（例如 `mof-0002` 不默认对应 `domain-0002` 或 `sandbox/02`）；
   - 一份 `mof` 可衍生多轮 `sandbox` 试车版本与多个 `releases` 发行版；调整方案时可直接修订 `20-mof/` 中的议案文档或增挂讨论卡，并在 `mof` 关联区用 `[[双链]]` 显式指向对应的 `30-sandbox/XX/README` 或 `40-releases/vX/README`。
3. **`20-mof`（Map of Features）特性议案结构**：
   每份 `mof-xxxx-<主题>.md` 作为驱动沙盘生成的完整造域蓝图，包含以下章节：
   - 领域定位与方法论总纲（对应 `DOMAIN.md`）；
   - 数据卷分区拓扑（对应 `schema/layout.yaml`）；
   - 文档 `meta` 字段白名单、受控词表与状态转移表（对应 `schema/meta.yaml` 与 `<methodology>.yaml`）；
   - 阶段门禁条件与评分标准（对应 `schema/gates.yaml` 与 `rubrics/`）；
   - 盒外工具选配（勾选 `tool-catalog`）与定制工具或探针清单；
   - 关联讨论、沙盘与发行版的显式 `[[双链]]` 列表。

### 2.2 交互共创与自主生成造域流程

```mermaid
flowchart LR
    subgraph SC1["模式 A · 人机交互共创与多轮沙盘推敲"]
        H1["业务专家与 Forge 逐项讨论定位、词典、状态机与工具"] --> D1["10-discussion/ (自由序号记录讨论过程与结论)"]
        D1 --> M1["20-mof/mof-xxxx.md (汇总确认结论生成议案)"]
        M1 --> SB1["30-sandbox/01,02/ (生成可测域试跑 · 附 README)"]
        SB1 -->|"修订 mof / 增补讨论卡 / 回挂沙盘双链"| M1
    end

    subgraph SC2["模式 B · Agent 依据 SOP 自主生成"]
        SOP["00-dropzone/ 行业 SOP 或建域目标"] --> AD["Agent 生成 10-discussion/ 与 20-mof/ (统一对齐 0001 序号便于阅读)"]
        AD --> ASB["30-sandbox/01/ (自动装配微内核与工具并运行试车认证)"]
    end

    SB1 & ASB -->|"试车指标达标 + 人类签批"| REL["40-releases/v1/ (剥离 trial_data · 附 README 与 16 位清单锁)"]
    REL --> PUB["50-publish/ (生成空间 .zip 或独立域 .zip)"]
```

- **人机交互共创**：Forge 配合业务专家逐项确认领域方法论、目录分区、YAML 字段、状态流转与过门条件，将每次讨论与结论写入 `10-discussion/` → 阶段收敛后整理为 `20-mof/mof-xxxx-<主题>.md` → 基于该议案在 `30-sandbox/01/` 生成可交互测试的业务域及 `README.md` → 试用后如需调整，修订 `20-mof` 或新增讨论卡衍生 `30-sandbox/02/`，确认满意后定版至 `40-releases/v1/`。
- **Agent 自主生成**：用户提供 SOP 原件并授权自动建域后，Agent 推导生成 `10-discussion/` 分项设计卡与 `20-mof/` 议案（自动生成时将 `10` 与 `20` 的 4 位序号对齐，如统一使用 `0001`）→ 在 `30-sandbox/01/` 装配微内核与工具链完成试车校验（未达标则在沙盘内自动修正重试）→ 定版输出至 `40-releases/v1/`。

### 2.3 待分发工具母本库（`substrate/tool-catalog/`）与静态/试车准入检查

`GewuForge/substrate/` 下的单层 `kernel/`、`tool-catalog/` 与 `seed-templates/` 不用于驱动 Forge 自身，而是专门用于装配新业务域的预制母本库：

| `substrate/tool-catalog/` 母本 | 物化目标目录 | 职责说明（单脚本均 `<= 150` 行纯函数） |
| :--- | :---: | :--- |
| `workbench.py` | `<Domain>/tools/` | 在 `90-system/tmp/` 下按任务与 `--actor` 执行 `open / list / get / close` 管理隔离草稿台，防止并发串台，并支持被内核 `status` 只读扫描以跨窗口续接。 |
| `volume_git.py` | `<Domain>/tools/` | 封装 `volumes/.git` 文件锁与临时索引（`GIT_INDEX_FILE`），按批次提交、同步外部手工修改并打标签，将 `git` 进程调用从微内核高频 `put` 链路中剥离。 |
| `doc2md.py` & `ocr_region.py` | `<Domain>/tools/` | 读取 `00-dropzone/` 二进制原件计算 16 位 `source_sha256`，将提取文本与配图输出到当前 `workbench` 草稿目录，供 Agent 校对并补充文字图解。 |
| `check_proto_dom.py` | `<Domain>/hooks/` | 面向需要交付交互原型的业务域，在 `gate` 只读快照上检查页面 `#anchor` DOM 是否存在、是否误引外部 CDN 以及低视口下是否横向溢出。 |

沙盘草案在进入 `40-releases/vX/` 定版前，必须先后通过静态 AST 检查与试车量化考核：
- **静态契约、沙箱禁直写与双档配额 AST 检查**（`schema_linter` + `tool_linter`）：核验 `DOMAIN.md` 扁平头部、`schema/{layout,meta,lifecycle,gates}.yaml` 行数上限及 `schema/rules.star` 无环纯函数 AST 白名单；递归扫描 `<Domain>/{tools,hooks,skills/*/scripts}/**/*.py`，强制执行盒外脚本正式数据卷零直写（`E_DIRECT_VOLUME_WRITE_FORBIDDEN`）、探针纯只读（`E_HOOK_WRITE_FORBIDDEN`）、禁止私读卷配置（`E_RAW_VOLUME_RESOLVE`）以及双档私有配额（`declarative` 档 `0` 私有工具 + `<= 2` 只读 `hooks`；`assisted` 档自有脚本 `<= 6` 个且总计 `<= 800` 有效行）。
- **沙盘试车考核与动态影子写盘零容忍**（`forge trial`）：使用常规中端模型在 `30-sandbox/XX/trial_data/` 跑完正常清洗入账过门、上游局部锚点变更返工、`open_questions` 门禁阻断与裁决归档工况，并在每步盒外脚本前后比对正式卷快照（未登记 `devlog` 的私写立即抛 `E_SHADOW_STORAGE_WRITE`），要求满足：流程零死锁率 = `100%`、`PARAM_FIX < 10%`、宿主机物理路径零泄露 = `100%`、聚焦盲审收敛轮次 `<= 2` 轮。

## 3. 打包发布协议与 `gewu_pkg` 生命周期管理

### 3.1 打包与部署分离的发布流程

`GewuForge` 区分「发布完整工作区空间」与「发布独立业务域」，且将打包产物生成与目标路径部署拆开执行：

| 发布类型 | 净室打包（写入 `50-publish/*.zip`，无外部目录副作用） | 可选自动部署（须用户显式指定目标路径并授权；也可手动解压执行） |
| :--- | :--- | :--- |
| 发布工作区空间 （Workspace Bundle） | 打包根 `AGENTS.md`、`README.md`、`INSTALL.md`、`LICENSE`、`.gitignore`、`.gitattributes`、网关入口（`gewu / .command / .cmd`）、`GewuSpace/`（`SPACE.md`、`release-note.md`、`policies/`、`catalog/`、`tools/` 含 `init_*` 与 `_init_core.py` 环境初始化器及 `gewu_space.py / gewu_pkg` 空间管理脚本）、共享 `packs/` 与 `GewuSpace/packages/` 空注册表；`--with-domains A,B` 预置已发布域的 `.zip`（优先取带 `40-releases/vX/` 台账的最高定版，无台账域回退到包内清单与固件哈希验签通过的最高版本，验签失败 Fail-Closed 拒收），并封存 `GewuSpace/SPACE-BUNDLE-MANIFEST.json` 16 位完整性清单（签批人、预置域指纹与全部条目哈希）。禁止把宿主机已生成的 `.venv / .local / .runtime` 打入压缩包。 | `--deploy-to <目录>`：校验目标为工作区外新建/空目录（拒绝源工作区内部、祖先目录、数据卷根内与非空目录）→ 安全解压空间包 → `pkg init` 创建隔离环境并将预置域验签上线 → `space doctor` 与各预置域 `capabilities` 冒烟，任一失败整体回滚不残留（zip 保留）。用户也可直接拷走 `.zip`，经 `./gewu.command space verify-bundle <zip>` 校验后手动解压运行 `./GewuSpace/tools/gewu_pkg.command init`。 |
| 发布独立业务域 （Standalone Domain） | 将定版的 `40-releases/vX/`（含 `README.md`、`RELEASE-MANIFEST.json` 16 位哈希清单、16 位哈希 `runtime/`、`DOMAIN.md`、`schema/`、手册及物化 `tools/hooks`，并按 `uses_packs` 随包封装 `_bundled_packs/`）打包为 `50-publish/<Domain>-vX.zip`。 | 校验目标路径为合法格物工作区 → 将 `<Domain>-vX.zip` 复制到目标工作区并调用 `./gewu.command pkg online <zip>` 完成验签上线与原包归档。用户也可手动把 `.zip` 放入目标工作区运行 `./GewuSpace/tools/gewu_pkg.command online <zip>`。 |

### 3.2 `gewu_pkg` 生命周期操作与数据卷保护规则

工作区 `GewuSpace/tools/` 目录配备跨平台包管理脚本 `gewu_pkg.command`（macOS / Linux）与 `gewu_pkg.cmd`（Windows），统一经 `./gewu.command pkg <subcmd>` 调用，自动识别传入参数是已解压域目录还是 `.zip` 包，配合 `GewuSpace/packages/{registry.json, archive/, disabled/}` 管理域生命周期：

| 子命令 | 执行动作与安全校验 | 对 `volumes/<Domain>-data/` 数据卷的影响 |
| :--- | :--- | :--- |
| `init` （空间初始化） | 调用 `GewuSpace/tools` 创建本地隔离运行环境，初始化根代码仓与 `volumes/` 数据仓，建立 `GewuSpace/packages/{registry.json,archive/,disabled/}`，对预置域包自动执行 `verify + online`。 | 按预置域 `schema/layout.yaml` 创建初始空卷目录骨架 |
| `list` （台账盘点） | 只读列出在线域、已下线暂存域与归档 `.zip` 清单。 | 只读零触碰 |
| `verify <dir\|zip>` （完整性与冲突验签） | 若输入为 `.zip`，先拦截 `..` 路径越界、外部软链与压缩炸弹（防 Zip Slip）；逐文件核对 `RELEASE-MANIFEST.json`（含 `_bundled_packs`）与 `runtime/substrate-manifest.json` 的 16 位哈希；检查 `DOMAIN.md` 的 `domain_id / cli_alias` 是否与现有域或网关保留别名冲突，并核验 `tools/hooks` 依赖。 | 只读零触碰 |
| `online <dir\|zip>` （域验签上线） | 先执行 `verify` → 落盘 `<Domain>/` → 安装随包 `_bundled_packs` 至根 `packs/` → 在根 `AGENTS.md` 写入 `<!-- forge:<id>:entry -->` 受管入口块并建立 `.agents/skills/` 技能软链 → 初始化数据卷目录 → 运行 `./gewu <alias> capabilities` 冒烟检查 → 写入 `registry.json`；若输入为 `.zip` 则自动归档至 `GewuSpace/packages/archive/` 留档。 | 无卷时创建空目录骨架；已有历史数据卷时直接挂载复用 |
| `offline <Domain>` （域安全下线） | 从根 `AGENTS.md` 移除该域受管入口块并清理 `.agents/skills/` 对应软链与不再被引用的共享包技能链接；将 `<Domain>/` 程序目录移入 `GewuSpace/packages/disabled/<Domain>/`，`registry.json` 状态改为 `offline`。 | 原地完整保留，再次 `online` 可直接恢复 |
| `update <Domain> <dir\|zip>` （备份与兼容性干跑升级） | 先将当前在线旧版备份至 `GewuSpace/packages/archive/<Domain>-backup-<ts>.zip`；合并保留本地运行期间新增的 `usecases/UC-*.md` 路书与 `.local/`；用新版 `schema/*.yaml` 对存量 `volumes/<Domain>-data/` 执行只读 `scan_cards()` 兼容性干跑——若新版约束与存量卡片冲突，自动回滚旧版并列出冲突卡号；通过后切换新版并将新 `.zip` 归入 `GewuSpace/packages/archive/`。 | 仅做只读扫描核验兼容性，不改动存量卡片 |
| `delete <Domain>` （删除域程序包） | 仅允许对已处于 `offline` 状态的域执行（在线域直接拒绝，防误删）；删除 `GewuSpace/packages/disabled/<Domain>/` 程序包并更新 `registry.json`。 | 代码层面禁止删除 `volumes/<Domain>-data/` 数据卷 |

## 4. 显影舞台（`cockpit.html` + 本地微桥）安全约束

显影舞台由标准工具 `./gewu.command forge tool cockpit_stage` 提供（单 HTML 文件 `< 60 KB`，不引用外部 CDN，提供 `render` 静态渲染与 `serve` 回环微桥双子命令，内核 `ops --mode cockpit` 仅以 `-I -B` 独立子进程拉起，严禁同进程导入）：

1. **增量状态投影与 TCB 解耦**：写操作完成后微内核仅落盘纯数据 `90-system/tmp/stage-delta.json`；显影舞台 `cockpit.html` 由 ``./gewu.command forge tool cockpit_stage` render`（`trial_drive.py queue` 自动联动）或 ``./gewu.command forge tool cockpit_stage` serve` 进程外渲染。执行 `<domain> ops --mode cockpit` 可在本地浏览器查看门禁进度、对象分栏泳道、上下游连线、`open_questions` 高亮、`STALE_UPSTREAM` 待复核标记与 `frozen` 冻结标记。
2. **本地微桥访问控制**：HTTP 服务仅绑定 `127.0.0.1` 随机空闲端口；启动时生成 256-bit 随机令牌，`GET /` 与 `/events` 均须校验有效令牌或鉴权 Cookie（未鉴权一律返回 403 且不签发 Cookie、不泄露 `stage-delta.json`），`POST /act` 强制校验 `X-Gewu-Stage-Token` 请求头并滚动轮换令牌；附加 `CSP` 与 `X-Frame-Options: DENY` 响应头，仅在鉴权通过后刷新空闲保活计时，空闲满 30 分钟自动退出进程。

## 5. 演进与重构路线

1. **窄腰账本、双链自愈、显影舞台与隔离传输基线**（已完成）
   - 完成主键 `ID` 寻址围墙、扁平 YAML 头、整卡与子锚点因果图、聚焦盲审满 3 轮熔断以及 Tier 0–3 隔离传输基础能力。
2. **`GewuForge` 母机自举与 `GewuTicket` 造域回归闭环**（已完成）
   - 跑通工坊 `draft / trial / publish / upgrade-substrate` 与 `GewuTicket` 回归测试套件。
3. **单层纯文件内核、`DOMAIN.md & schema/`、Forge `10..50` 造域卷与 `gewu_pkg` 重构**（已完成）
   - **微内核收敛与契约分册化**：移除 `l2_adapters/` 动态插件加载与内核同步 `git` 子进程调用，将内核代码量压缩回纯文件状态机边界；支持加载 `DOMAIN.md` + 开放式 `schema/{layout,meta,gates,<methodology>}.yaml`（补齐 `strict_root_clean`、`strict_fields`、通用状态转移表引擎与 `dicts.*` 词表挂载）；落地 `immutable_body`、`status` 只读扫描 `active_workbenches`、`90-system/assets/<16位哈希>.<ext>` `0644` 配图收编、空子目录自动回收与 `ops --mode move-subdir`；将固件清单等全部哈希统一收口为 16 位 `sha256[:16]`；
   - **母机造域工程卷与包管理落地**：建立 `substrate/tool-catalog/`（`workbench / volume_git / doc2md / check_proto_dom`）与 `tool_linter`；将 Forge 工程卷升级为按目标域组织的 `10-discussion -> 20-mof -> 30-sandbox -> 40-releases -> 50-publish` 结构，补齐真实模型盲跑试车、空间/独立域 `.zip` 净室打包及跨平台 `gewu_pkg.command / gewu_pkg.cmd` 生命周期管理。
4. **瘦域归核、无状态共享技能包 `packs/` 与 `starlark_lite` 规则引擎**（已完成）
   - 落地微内核 5 项声明式原语（`sidecar_slots`、`source_citations`、`unmanaged_dirs` + `--ingest-from`、`--replace-span`、`status --package`）、5 套自包含共享无状态技能包 `packs/`（随 `.zip` 封装 `_bundled_packs/` 并支持 `forge promote-pack`）与微内核进程内 `starlark_lite`（`schema/rules.star`）纯函数规则引擎；完成 `GewuProduct`（`assisted` 档 4 个无状态探针 + 9 节 `DESIGN.md` 主题体系）与 `GewuAtlas`（`declarative` 档 0 私有工具 + 2 个只读探针）声明式瘦身，永久废止 `legacy_budget` 过渡豁免。
