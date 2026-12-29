# GewuKernel 架构规范（01）：微内核与工具库分界、窄腰命令集与协同分工

本篇复盘 `GewuProduct` 早期迭代中的工程问题，厘清 `GewuKernel` 与母机 `GewuForge` 待分发工具库的职责边界，定义「单层纯文件微内核 + `DOMAIN.md` 与开放式 `schema/*.yaml` 词典 + 盒外无状态工具与过门探针」的整体分工。

相关文档：
- [kernel-02-technical-architecture-and-spec.md](kernel-02-technical-architecture-and-spec.md)：单层微内核拓扑、原子落盘与目录迁移、状态流转、冷启动接班、门禁校验与盒外工具协议
- [kernel-03-data-and-orchestration-protocol.md](kernel-03-data-and-orchestration-protocol.md)：文本载体分工、16 位哈希、`DOMAIN.md` 与 `schema/*.yaml` 词典、二进制分类管控与切片取证协议
- [kernel-04-ecosystem-and-migration-roadmap.md](kernel-04-ecosystem-and-migration-roadmap.md)：母机造域工程卷、MOF 议案、待分发工具库、打包发布与 `gewu_pkg` 运维
- [kernel-05-decoupling-and-isolation-architecture.md](kernel-05-decoupling-and-isolation-architecture.md)：解耦边界与渐进式安全隔离部署拓扑
- [kernel-06-space-topology-and-communication.md](kernel-06-space-topology-and-communication.md)：单一同构 `GewuSpace` 薄控制面、跨平台宿主适配边界、单调治理与多域星型协同

## 1. 历史工程问题复盘

格物体系的目标是提供一套轻量、边界清晰、适配常规中端模型 Agent，且支持工作区与单个业务域独立打包分发和运维的受控协作底座。早期版本先后暴露出以下核心问题：

### 1.1 有状态业务脚本膨胀与代码合并冲突
早期 `GewuProduct` 积累了上百个有状态 Python 脚本，对象增删改查、路径硬编码、逐句溯源、阶段门禁与正则校验相互缠绕。如果让母机为每个新业务域生成整套有状态脚本，后续底座升级只能依赖代码合并，维护成本不可控。

### 1.2 重度状态锁对常规模型不友好
在命令层引入复杂的机械锁（如手工维护乐观锁版本号、持久化返工队列或长链路事务总线）后，只有高阶模型能稳定跑通；常规中端模型一旦漏传参数或遇到子进程超时，极易陷入“修锁失败 -> 触发新拦截 -> 循环重试”的死锁。

### 1.3 内核与母机工具库混淆，单文件配置兼顾不了人机阅读
1. **周边工具塞入内核导致耦合膨胀**：早期设计把数据卷 Git 提交、原件解析、在 `tmp/` 下开辟临时草稿区、浏览器原型检查等周边工具当成了 `GewuKernel` 内部的运行期适配器（`L2` 层）。结果内核被迫绑定外部 `git` 子进程与动态插件加载机制，既拖慢了高频读写命令，又诱发单域超大插件和专属命令参数，限制了 Agent 在盒外草稿区自由重试的空间。
2. **单一 `domain.yaml` 难以兼顾方法论表达与严密校验**：把领域说明、目录布局、多类文档的字段定义与门禁规则全部塞进单个 150 行以内的 YAML 文件后，人类打开文件看不出业务域的方法论脉络，机器侧也写不全可选字段白名单和状态转移表，无法有效拦截未知目录与拼写错误的字段。

**调整方向**：
- **移除动态插件夹层**：`GewuKernel` 收敛为零外部进程依赖的单层纯文件微内核，只承担账本导航与门禁校验；数据卷 Git、文件解析、`tmp` 工作台统一迁入 `GewuForge` 的待分发工具库（`substrate/tool-catalog/`），建域时按需物化到目标域的 `tools/` 与 `hooks/`。
- **拆分领域总纲与机器词典**：用 `DOMAIN.md` 承载人机共读的领域总纲与方法论说明；用开放式 `schema/*.yaml`（`layout.yaml`、`meta.yaml`、`gates.yaml` 及扩展行业词典）定义目录边界、字段白名单与状态转移规则，由内核解析后生成清晰的操作提示（`ORBIT`）返回给 Agent。

## 2. 窄腰命令集、16 位哈希与域内职责分工

### 2.1 窄腰命令集的设计依据

所有业务域对外的日常账本与门禁接口固定为 `status | query | put | trash | gate`：
1. **沙漏窄腰控制认知负荷**：面向容易在庞杂工具集中迷失的中端模型，将盒内账本交互入口固定在常数级 `O(1)`，避免随业务域扩展而增加命令数量。
2. **覆盖长周期受控任务的最小原语集合**：
   - 状态观测与接班定位：`status` 查看全局进度、`devlog` 与未关闭草稿台；`query` 只读检索局部卡片与路书；
   - 建设性写入：`put` 单条或 `--batch` 批量幂等写入正式卡片；
   - 可逆隔离与回收：`trash` 执行下线归拢、软删除与恢复；
   - 门禁核验与基线冻结：`gate` 执行规则校验、盲审落印与人类签批冻结。

### 2.2 全域统一 16 位哈希（`sha256[:16]`）

体系内自管的摘要、指纹与内容寻址标识统一采用 16 位小写十六进制（`sha256[:16]`，64-bit），覆盖范围包括：卡片正文 `body_sha256`、并发防重放 `--expected-sha`、整卡与子锚点快照 `OID#S0003@9f86d081884c7d65`、投递区原件指纹 `source_sha256`、受控配图文件名 `90-system/assets/9f86d081884c7d65.png`、盲审包摘要 `pack_digest`，以及封存固件清单 `substrate-manifest.json` 和发行清单 `RELEASE-MANIFEST.json`。

### 2.3 业务域组成结构与运行期分工

`GewuForge` 发布的独立业务域包含以下组成部分，运行期读写职责如下：

| 域内组成部分 | 主要读取或执行方 | 职责与协作方式 |
| :--- | :---: | :--- |
| **盒内单层微内核 `runtime/`** （约 5,000 行标准库，上下浮动 10%，无插件层，无外部进程依赖） | 系统自动运行 （导航与门禁校验） | 加载 `schema/*.yaml` 计算门禁缺口并返回 `ORBIT` 下一步命令，写动作自动记录 `devlog`；`put` 校验目录边界、字段白名单、状态转移表与 16 位哈希；`gate` 执行硬规则、只读 `hooks` 与盲审校验。 |
| **领域总纲与开放词典 `DOMAIN.md` + `schema/*.yaml`** （`layout / meta / gates / 行业词典`） | `DOMAIN.md` 人机共读 `schema/` 内核主读、词表共读 | `DOMAIN.md` 说明领域目标、对象关系与词典索引；`schema/` 限定数据卷分区、YAML 字段白名单、单卡状态转移表与行业受控词表（挂载为 `dicts.*`）。 |
| **操作手册、可选语义规范与盲审评分表** （`AGENTS.md` + `skills/` + 可选 `rules/` + `rubrics/` + `usecases/`） | Agent 读手册与技能卡 审阅方读评分表 | Agent 按 `AGENTS.md` 冷启动调用 `status`，按 `ORBIT` 提示读取 `SKILL.md`（多对象重型域可按需配 `rules/*.md` 说明前置建模规范）；过门时由独立只读 Subagent 或人类对照 `rubrics/G*.md` 检查语义质量。 |
| **盒外作业脚本与特例探针** （`tools/*.py` & `hooks/*.py`） | Agent 主动调用 `tools` 门禁后台调用 `hooks` | 由 Forge 从 `tool-catalog/` 物化配发（`workbench`、`doc2md`、`volume_git`、`md_style`、`mermaid_lint`、`obsidian_sync`）或按域定制（单文件不超过 150 行纯函数）；盒外探索过程不设机械状态锁，允许 Agent 自由重试。 |

### 2.4 防膨胀边界约束

1. **禁止在标准命令上扩展业务专属参数**：不得为单一业务域或外部工具在标准命令上新增专用 CLI 标志位；领域字段统一走 `--set k=v` 或 `--batch` JSON（由 `schema/meta.yaml` 白名单校验），周边处理统一放入盒外 `tools/*.py`。
2. **高频读写链路零外部进程依赖且耗时低于 `50 ms`**：`status / query / put / trash` 同步路径不得调用第三方 pip 包、网络接口、重型二进制解析或外部子进程（包括 `git`、浏览器、编译器）；仅 `gate` 允许在后台按需拉起只读 `hooks/*.py`。
3. **内核规模受控且保持可读可审计**：单层 `runtime/` 固定为 `8` 个零第三方依赖的标准库文件，采用标准 PEP 8 多行可读排版（上限 `16,500` 行，禁止手工分号单行压缩掩盖安全盲区），不设动态插件层——简单条件写单行布尔断言（可引用 `dicts.*`），复杂纯函数校验写受控 `schema/rules.star` 或只读探针 `hooks/*.py`，主观与语义质量写 `rubrics/*.md`。

### 2.5 母机 `GewuForge` 造域与包管理流程

```mermaid
flowchart LR
    subgraph FVOL["Forge 造域工程卷 volumes/GewuForge-data/{TargetDomain}/"]
        D10["10-discussion/ (扁平4位自由序号讨论)"] --> M20["20-mof/ (mof-xxxx 造域特性议案)"]
        M20 --> S30["30-sandbox/01,02/ (README + domain_pkg + 隔离 trial_data)"]
        S30 --> R40["40-releases/v1/ (README + 16位清单锁 + 净室只读域包)"]
        R40 --> P50["50-publish/ (独立域 .zip / 含指定域的工作区空间 .zip)"]
    end

    subgraph SUB["Forge 母本载荷库 substrate/"]
        SKRN["kernel/ (统一16位哈希单层微内核)"]
        STOOL["tool-catalog/ (workbench / volume_git / doc2md / 探针)"]
        SEED["seed-templates/ (起步模板)"]
    end

    subgraph TWS["目标工作区空间 TargetWorkspace/"]
        GPKG["GewuSpace/ (SPACE.md + policies/ + packages/ + catalog/ + tools/gewu_pkg)"]
        ADOM["在线业务域 {TargetDomain}/ + 共享包 packs/ + 受控卷 volumes/{TargetDomain}-data/"]
    end

    SKRN & STOOL & SEED -.->|"注入微内核 + 选配物化工具"| S30
    P50 ==>|"先产出 .zip，再按需调用 gewu_pkg 部署上线"| GPKG
    GPKG ==>|"init / verify / online / offline / update / delete"| ADOM
```

## 3. `GewuProduct` 历史问题与对应机制映射

| 历史问题 | 归属位置 | 标准化处理机制 |
| :--- | :---: | :--- |
| 存量演进时误建平行模块、未知目录与拼错的 YAML 字段 | 单层内核 + `schema/` | `schema/layout.yaml` 开启 `strict_root_clean` 拦截未知目录；`schema/meta.yaml` 开启 `strict_fields` 拦截未声明字段；`query --brief` 聚合存量分诊与常驻 `REF` |
| 长文整篇哈希“改一字全盘失效”及原文切片被改写漏项 | 单层内核 + `schema/` | `OID#anchor` 16 位局部指纹比对；`slice` 开启 `immutable_body: true` 锁定原文，配合 `dicts.*` 词表做全量消纳校验 |
| 批量建卡 `N+1` 往返慢、非法跳状态与手工传版本号死锁 | 单层内核 + `schema/` | 内置 `put --batch -`（支持 `"$alias"` 批内前向互引）与 `query --id A,B,C`；内置约 60 行通用状态转移表与边守卫求值器执行 `schema/meta.yaml` 中的 `transitions` |
| 切换对话窗口后新 Agent 丢失上下文，重复执行半成品工作 | 单层内核 `status` | 写动作自动追加 `devlog.jsonl`；新会话首次调用 `status` 在 `10 ms` 内返回门禁缺口、最近 10 条 `devlog` 与未关闭的 `active_workbenches` 草稿台 |
| 正文残留已否决方案干扰检索，清空疑问后又丢失历史决策依据 | 单层内核 | 正式正文仅保留生效结论；支持 `H / D->Gx` 分级挂疑，消疑时自动写入 `90-system/decisions/` 并在卡片头部保留单行摘要指针 |
| 多轮盲审标准漂移、整批连坐退回与无限返修循环 | 单层内核 + `rubrics/` | 控制反转盲审：16 位 `pack_digest` 校验快照一致性、按卡混合裁定、`carried_pass` 锁定未改且已通过卡片、单卡满 3 轮未过自动升级人类裁决 |
| 单域多实例并行及未获授权时 Agent 连续跨阶段推进 | 单层内核 | 实例 `Scope` + 交付包 `Package` + 冻结锁 `frozen`；默认交互模式下每道门禁通过后 `halt_required: true` 停手汇报，`mandate --until` 下按授权终点推进 |
| 纯 `<ID>.md` 文件名难以辨识，改名或移动目录导致双链与配图失效 | 单层内核内置存储 | 内置 `slug_tree`（`<ID>-<标题>.md`、业务子目录、空目录自动回收、`ops --mode move-subdir` 目录迁移、改名双链自愈与 `assets/` 相对路径自动重算） |
| 复杂原件单次硬转容易乱码漏图，HTML 原型锚点与文档脱节 | Forge 配发 `tools` & `hooks` | Agent 用 `./gewu.command forge tool workbench` 在临时区多轮调用 `doc2md.py` 清洗文本与配图（配图经 `put` 校验权限后收编至 `90-system/assets/` 并附文字图解）；原型 DOM 检查放入过门 `hooks/` |
| 跨机分发携带 `.venv` 绝对路径报错、升级冲掉本地路书或误删数据卷 | Forge 发布 + `GewuSpace` | 空间包仅含 `GewuSpace/` 与 `packs/` 原地建环境；`gewu pkg update` 自动备份旧版、保留本地 `usecases/` 并对存量卷做只读兼容性干跑回滚；`delete` 禁止触碰 `volumes/` 数据卷 |

## 4. 架构演进前后对照

| 关注点 | 旧模式（多脚本 / L1+L2 混装 / 单一 `domain.yaml`） | 目标模式（单层微内核 + `DOMAIN.md & schema/` + `gewu_pkg`） | 实际改进 |
| :--- | :--- | :--- | :--- |
| 可读性与契约严谨度 | 单一 `domain.yaml` 难以完整表达方法论，同时拦不住未声明字段 | `DOMAIN.md` 阐述领域方法论，开放式 `schema/*.yaml` 限定目录、字段白名单、状态机与受控词表 | 消除未知目录、拼写错误字段与硬编码长表达式 |
| 内核复杂度与跨会话接力 | 内核绑定 `git` 与动态插件；切换窗口容易丢失在途状态 | 约 5,000 行（上下浮动 10%）纯文件状态机（`< 10~50 ms`），自动写 `devlog` 并在 `status` 回显门禁缺口与未关草稿台 | 切换新窗口或新 Agent 时无需历史对话即可接续执行 |
| 造域工程管理 | 缺少从前期讨论到多轮沙盘对比的结构化记录 | 按目标域建卷（`10-discussion -> 20-mof -> 30-sandbox -> 40-releases -> 50-publish`），内部 `uid` 解耦文件名序号 | 兼顾与业务专家逐轮推敲和给定 SOP 自动建域 |
| 分发与升级安全性 | 手工拷贝目录并修改根 `AGENTS.md`，升级易覆盖本地路书或破坏旧数据 | 打包与部署分离，通过 `GewuSpace/tools/gewu_pkg` + `GewuSpace/packages/` 执行 16 位哈希双检验签、上下线、兼容性干跑更新与回滚 | 跨机分发不带宿主机绝对路径，升级失败可自动回退 |
| 高敏环境部署弹性 | 重型解析依赖与数据卷耦合在同一进程 | 外侧算力节点跑 `workbench + doc2md`，通过标准命令向内侧断网节点提交纯文本与受控配图 | 业务域包无需改动即可部署到只读挂载、跨系统用户或网闸隔离环境 |
