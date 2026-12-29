# GewuKernel 架构规范（02）：单层纯文件微内核、状态流转、冷启动接班、门禁校验与盒外工具协议

本篇定义剥离外部进程与插件夹层后的单层纯文件微内核模块规格，涵盖 `put` 原子落盘校验、文件与目录受控迁移、状态流转职责划分、自动 `devlog` 与冷启动接班、门禁校验层次、标准命令批处理契约以及盒外 `Skill + tools/*.py` 的协作协议。

相关文档：
- [kernel-01-product.md](kernel-01-product.md)：问题复盘、窄腰命令集设计依据与整体分工
- [kernel-03-data-and-orchestration-protocol.md](kernel-03-data-and-orchestration-protocol.md)：文本载体分工、16 位哈希、`DOMAIN.md` 与 `schema/*.yaml` 词典、二进制分类管控与切片取证协议
- [kernel-04-ecosystem-and-migration-roadmap.md](kernel-04-ecosystem-and-migration-roadmap.md)：母机造域工程卷、MOF 议案、待分发工具库、打包发布与 `gewu_pkg` 运维
- [kernel-05-decoupling-and-isolation-architecture.md](kernel-05-decoupling-and-isolation-architecture.md)：解耦边界与渐进式安全隔离部署拓扑
- [kernel-06-space-topology-and-communication.md](kernel-06-space-topology-and-communication.md)：单一同构 `GewuSpace` 薄控制面、跨平台宿主适配边界、单调治理与多域星型协同
- [kernel-09-starlark-lite-rules-engine.md](kernel-09-starlark-lite-rules-engine.md)：微内核进程内 `starlark_lite`（`schema/rules.star`）纯函数规则引擎、应用范式与能力边界指南
- [forge-declarative-slimming-plan.md](forge-declarative-slimming-plan.md)：无状态共享技能包 `packs/`、双档脚本配额与瘦域归核实装档案

## 1. 单层微内核、开放词典与盒外工具总体拓扑

### 1.1 运行期协作拓扑

```mermaid
flowchart TD
    AGENT["业务 Agent (决策主体 · 支持无历史上下文接班)"]
    STAGE["显影舞台 cockpit.html (读取 stage-delta.json / 本地受控交互)"]

    subgraph DOMAIN_BOX["独立业务域包 {GewuDomain}/"]
        subgraph OWN["域自有演进区 (upgrade-substrate 升级时不覆盖)"]
            DMD["DOMAIN.md (扁平身份头 + domain_tier + uses_packs + 领域方法论)"]
            SCH["schema/*.yaml + rules.star (layout 目录边界 / meta 字段与伴生槽位 / gates 门禁 / starlark_lite 规则)"]
            DOCS["AGENTS.md (冷启动与意图路由) + rubrics/*.md (盲审评分表) + usecases/UC-*.md"]
            SKILLS["skills/*/SKILL.md (<= 50 行/卡 · 盒外作业流程与 put 入账约定)"]
            OUT_TOOLS["packs/* 共享无状态包 + tools/*.py (declarative 档 0 私有工具；assisted 档 <= 6 个 / <= 800 有效行，仅写 workbench/60-exports)"]
            HOOKS["hooks/*.py (按需配置 · <= 150 有效行纯只读探针 · gate 校验时后台调用)"]
        end

        subgraph SEALED["盒内单层微内核 runtime/ (16 位哈希锁定 · 8 文件约 5060 行 · 零外部进程依赖)"]
            NAV["账本导航与存储 (status --package / query / put --attach|--ingest-from|--replace-span / trash)"]
            QC["门禁与规则引擎 (gate + starlark_lite 进程内纯函数求值 + 有界只读 Hook + 独立盲审与冻结锁)"]
        end
    end

    subgraph VOL["受控数据卷 volumes/{Domain}-data/{Scope}/ (由 schema/layout.yaml 约束目录结构)"]
        INBOX["00-dropzone/ (只读大体积原件 · 不入 Git)"]
        CARDS["00-index/ & 10..50 业务分区/*.md (扁平 YAML 头 + Markdown 正文)"]
        ASSETS["90-system/assets/ (16 位哈希配图 · 0644) & decisions/ & logs/devlog.jsonl"]
        TMP["90-system/tmp/ (workbench 草稿区 · 不入 Git) & 60-exports/ (导出件 · 不入 Git)"]
    end

    AGENT -->|"冷启动调用 status (查看门禁缺口/devlog/未关工作台)"| NAV
    AGENT <-->|"读取 DOMAIN/SKILL/词典 · 调用 workbench & doc2md 整理草稿"| DMD & SKILLS & OUT_TOOLS
    OUT_TOOLS <-->|"读取原件 / 写入 tmp 草稿 / 调用 volume_git 提交或写入 60-exports"| INBOX & TMP
    AGENT -->|"put(--batch) 原子入账并收编配图 (--trace 记录意图)"| NAV
    AGENT -->|"执行 gate --id Gx"| QC
    STAGE -->|"只读渲染 / 受控操作"| NAV
    DMD & SCH & DOCS -.->|"装载词典约束与 dicts.* 命名空间"| NAV & QC
    QC -.->|"当门禁配置了 hooks 时在只读快照上运行"| HOOKS
    NAV & QC <--> CARDS & ASSETS
```

### 1.2 工作区标准目录结构

```text
Workspace/
├── AGENTS.md & README.md               # 工作区总入口（含各在线域 <!-- forge:<id>:entry --> 受管区块）
├── gewu / gewu.command / gewu.cmd      # 统一网关入口（读取各在线域头部元数据完成命令分发，含 space/pkg/volumes 控制面路由）
├── GewuSpace/                          # 空间控制面（零微内核薄控制面 · 跨平台宿主适配层 · 100% 零宿主机物理路径）
│   ├── SPACE.md                        #   空间身份总纲（space_id / space_fingerprint / default_mount_mode）
│   ├── policies/governance.yaml        #   单调治理基线（identity_mode / require_badge / acl_mode / anti_exfiltration）
│   ├── packages/                       #   业务域安装包台账与回滚目录
│   │   ├── registry.json               #     已安装域台账（版本、active/offline 状态、16 位固件哈希、上线时间）
│   │   ├── archive/                    #     上线后归档的 <Domain>-vX.zip 原包与升级前备份包
│   │   └── disabled/                   #     执行 offline 下线后暂存的域程序目录（保留 volumes 数据卷不动）
│   ├── catalog/                        #   逻辑数据资产目录（零私密实例名落盘）
│   │   ├── volumes-registry.json       #     域级逻辑卷台账（domain_id / scope_mode / vol:// 句柄）
│   │   └── sources.yaml                #     受控外部数据源声明（预留）
│   └── tools/                          #   跨平台空间运维工具集（init_mac.sh / init_linux.sh / init_win.cmd /
│                                       #   gewu_space.py / gewu_pkg / set_volumes / agent_identity.py /
│                                       #   workspace_tools.py / _common.py）
├── packs/                              # 开放式无状态共享技能包（fmt-convert / url-harvest / source-slice / graph-search / bundle-export）
│   ├── tool_sdk.py                     #   无状态沙箱底座（只读快照查询、workbench/60-exports 围墙原子写与路径脱敏）
│   └── <pack-id>/                      #   PACK.yaml + SKILL.md + scripts/*.py（独立域 .zip 自动随包封装 _bundled_packs/）
│
├── GewuForge/                          # 母机工坊域（开发空间驻留；纯生产业务空间可不部署）
│   ├── DOMAIN.md & AGENTS.md & schema/ & rubrics/ & skills/ & usecases/
│   ├── workshop/                       #   母机造域与打包发布模块（mof -> sandbox -> release -> publish）
│   ├── runtime/                        #   16 位哈希锁定的单层纯文件微内核
│   └── substrate/                      #   面向新业务域的母本载荷库（kernel/ + tool-catalog/ + pack-catalog/ + skill-catalog/ + seed-templates/）
│
├── GewuProduct/                        # 在线独立业务域示例（可由 <Domain>-vX.zip 验签上线）
│   ├── DOMAIN.md                       #   领域总纲（扁平 YAML 身份头 + 结构化方法论与对象关系说明）
│   ├── AGENTS.md                       #   <= 8,000 字节：安全边界、冷启动步骤与“业务意图 -> SKILL.md”路由表
│   ├── schema/                         #   开放式机器词典与纯函数规则目录：
│   │   ├── layout.yaml                 #     数据卷分区结构、unmanaged_dirs 与根目录净空约束（<= 80 行）
│   │   ├── meta.yaml                   #     文档 YAML 字段白名单、类型、伴生槽位 sidecar_slots 与状态转移表（<= 240 行）
│   │   ├── gates.yaml                  #     阶段门禁依赖 DAG、覆盖率、跨卡断言与 hooks 配置（<= 160 行）
│   │   ├── rules.star                  #     可选 starlark_lite 进程内多行纯函数规则集（<= 360 行，零 I/O）
│   │   └── <methodology>.yaml          #     按需扩展的行业受控词表（挂载为 dicts.<name> 供人机共读）
│   ├── rubrics/                        #   G*.md 各门禁盲审评分表（<= 40 行/门）
│   ├── skills/ & usecases/             #   */SKILL.md（<= 50 行/卡）与 UC-*.md 避坑路书
│   ├── tools/                          #   tool-catalog 标准底座 + assisted 档无状态草稿探针（declarative 档 0 私有工具；assisted 档自有 <= 6 个 / <= 800 有效行）
│   ├── hooks/                          #   按需配备的过门后台只读探针（纯只读零写盘）
│   └── runtime/                        #   只读封存微内核（substrate-manifest.json 16 位哈希锁定）
│
└── volumes/                            # 受控业务数据卷目录（与域程序包分离，delete 域不删除数据卷；可经 volumes set 免软链外置）
    ├── GewuForge-data/<TargetDomain>/  #   Forge 造域工程卷（00-index / 10-discussion / 20-mof / 30-sandbox / 40-releases / 50-publish）
    └── GewuProduct-data/PROD-0001/     #   业务域实例卷（00-index / 00-dropzone / 10..50 业务分区 / 60-exports / 90-system）
```

> **现网基线与空间收口说明**：全部在线域已完成单层微内核切换（`DOMAIN.md + schema/*.yaml` 与 16 位哈希锁定的 `runtime/kernel/`），同时保留对旧版单文件 `domain.yaml` 的向后兼容读取。工作区已完成 `GewuSpace/` 单一同构收口：原根部 `wstools/` 与 `packages/` 统一迁入 `GewuSpace/tools/` 与 `GewuSpace/packages/`，`ObPack` 视图配置包已整体剔除；空间层保持零微内核薄控制面，Windows / Linux / macOS 宿主适配统一收口于 `GewuSpace/tools/`（详见 [kernel-06](kernel-06-space-topology-and-communication.md)）。

## 2. 单层微内核核心机制

### 2.1 `put` / `put --batch -` 原子落盘的校验流程

单层微内核在排他文件锁（`flock`/`msvcrt`）内先对整批卡片完成内存预演校验，全部通过后才落盘；任一卡片未通过时整批不写入磁盘：
1. **文件名与防冲突主键 `ID` 核验**：支持 `compact_hash`（`2` 位时间序 + `6` 位随机熵，默认防多人离线 Git 撞号）、`yymm_hash` 与存量 `sequential` 序号；校验 `ID` 前缀一致、对象类型不可更改、跳过已退役废号、拒绝改写已冻结或已超期清理的卡片（遇人工合并同号冲突可通过 `ops --mode resolve-id-conflict` 自动换号并重写对应下游快照与双链）；对 `title` 过滤非法路径字符后生成 `<ID>-<短标题>.md`。
2. **数据卷目录边界与反软链检查**：`ro` 只读挂载直接拒绝写入；核验作用域根目录满足 `schema/layout.yaml` 的 `strict_root_clean` 约束（禁止未声明目录）；逐级拒绝 `..` 路径穿越与符号链接，通过 `os.path.realpath` 将落盘路径限制在对象所属分区内。
3. **16 位哈希（`sha256[:16]`）校验与快照更新**：核对 `--expected-sha` 拦截并发重放；比对现有正文哈希识别外部手工编辑；重算并写入 16 位 `body_sha256`（若对象声明 `immutable_body: true` 则禁止修改已创建卡片的正文）；自动生成上游整卡或子锚点的 16 位快照 `upstream_snapshots`。
4. **扁平 YAML 字段白名单与状态转移校验**：禁止嵌套字典与对象数组；开启 `strict_fields: true` 拦截一切未在公共头或 `schema/meta.yaml`（`required / optional`）中声明的字段，拼写错误直接返回 `PARAM_FIX` 与合法字段提示；校验字段类型、枚举值、全局唯一锚点、上下游引用存在性、单卡布尔断言（可引用 `dicts.*`）及状态转移规则。
5. **Markdown 正文与伴生配图检查**：剥离模板注释；拦截指向不存在卡片或子锚点的双链 `[[...]]`；校验 Mermaid 代码块闭合、无裸 HTML 标签、无孤立节点与死胡同状态；将 GFM 管道表解析为 `card.tables`；对临时区待收编配图校验静态媒体后缀白名单与大小上限（默认 `<= 2 MB`），以 `0644` 无执行位权限按 `<16位哈希>.<ext>` 移入 `90-system/assets/`。
6. **原子替换写盘**：在目标同目录写入 `.gw-xxxx.tmp` → `flush() + os.fsync()` → `os.chmod(0o644)` → `os.replace()`。

### 2.2 文件与子目录受控迁移

1. **单卡跨目录迁移**（先立新、后删旧）：锁内校验新路径边界 → 在目标路径完成原子写盘 → `unlink()` 删除旧文件 → 若文件名变化则将旧文件名记入 `aliases` 并批量更新同卷内的 `[[双链]]`。
2. **空子目录自动回收**：旧文件删除后沿父目录向该对象分区根目录回溯，已腾空的业务子目录自动调用 `rmdir()` 清理。
3. **整目录改名合并与配图相对路径重算**：
   - 用户在本地文件管理器中拖拽或重命名业务子目录后，下次调用命令时由 `scan_cards()` 自动识别新路径；
   - Agent 调整子目录统一调用 `<domain> ops --scope <ID> --mode move-subdir --partition <key> --from "<旧子目录>" --to "<新子目录>"`；
   - 当卡片所在目录深度变化时，内核自动重算正文中指向 `90-system/assets/<16位哈希>.<ext>` 的 `../` 相对层级，避免图片断链。

### 2.3 状态流转的职责划分

| 状态类别 | 执行引擎位置 | 规则定义位置 | 运行机制 |
| :--- | :---: | :---: | :--- |
| 单卡生命周期状态 | `Kernel`（`id_store.py`） 约 60 行通用转移表与边守卫求值器 | `schema/meta.yaml`（或 `schema/lifecycle.yaml`）的 `transitions` 与 `transition_guards` | `put` 修改状态时，先核对 `old.status -> card.status` 是否在有向边白名单内，再对绑定在该边上的单行布尔守卫 `{old, card, actor, dicts}` 求值（如前置审批、认领人或发起人校验），并按状态自动归入对应冷热目录。 |
| 阶段门禁状态 | `Kernel`（`gate_engine.py`） 固定无状态门禁引擎 | `schema/gates.yaml` 门禁 `depends_on` DAG 与准出条件 | 门禁沿 `PENDING -> IN_REVIEW -> PASSED -> FROZEN` 推进；当上游卡片后续被修改或执行 `reopen-revision` 时，内核实时比对 16 位哈希自动将门禁回退至待复核状态，无需在磁盘维护返工队列。 |
| 盒外工具作业顺序 | 不设状态机 | `skills/*/SKILL.md` 作业步骤说明 | 何时开工作台、调用几次解析或 OCR、何时清理草稿均由 Agent 根据草稿质量自行决定，不在盒外探索环节设置阻塞锁。 |

### 2.4 自动记录 `devlog` 与跨会话冷启动接班

1. **写动作自动追加 `devlog.jsonl`**：
   - 仅当改变账本状态的动作（`put`、`trash`、`gate` 录审/签批/返修/授权、`ops` 目录迁移/影子合入）成功落盘时，由内核自动向 `90-system/logs/devlog.jsonl` 追加一行记录（耗时 `< 0.1 ms`，不纳入数据 Git）：客观字段 `{ts, action, actor, summary}` 由内核填充，主观意图由 Agent 通过可选参数 `--trace "..."` 传入；
   - 只读命令（`status`、`query`）不写任何日志，保证零写盘并与 `ro` 只读挂载兼容。
2. **新会话冷启动接班流程**：
   切换对话窗口或新 Agent 接手任务时，无需依赖历史聊天记录：
   - 先调用 `<domain> status`：`10 ms` 内获取当前所处门禁与未过关原因、`recent_devlog` 最近 10 条写操作流水、`stale_objects` 待复核卡片、待决 `open_questions`、`mandate` 授权范围、`active_workbenches`（内核只读扫描 `90-system/tmp/` 发现的未关闭草稿台）以及 `orbit_next` 建议命令；
   - 若 `active_workbenches` 非空，可调用 ``./gewu.command forge tool workbench` get` 直接复用前任已整理的草稿继续 `put`，避免重复解析原件；
   - 在多主体派单场景下，配合 `GewuTicket` 调用 `ticket query --status open,in_progress,in_review,returned` 核对在途工单认领归属与返修意见。

### 2.5 门禁校验（`gate`）的层次分工

Agent 过门统一调用 `./gewu.command <alias> gate --id <Gx> --mode check`（无需手传 `--hook`），内核按 `schema/gates.yaml` 依次执行：
1. **确定性硬规则**（标配，`< 10 ms`）：检查必选对象、状态收敛、`covered_by` 正向覆盖率、零 `STALE_UPSTREAM`、到期 `open_questions` 清零、作用域根目录净空以及单行布尔断言（支持 `dicts.*` 词表与违规卡号 `Auto-Blame` 定位）。
2. **外部只读实测探针**（按需配置）：`<Domain>/hooks/*.py` 仅用于纯文本检查无法覆盖、必须调用外部程序实测产物的门禁（例如检查 HTML 原型 DOM 锚点或运行编译测试）。内核导出只读临时快照后启动有界超时子进程（`1 MiB` 输出流上限）运行一次；纯文档门禁无需配置。
3. **独立盲审评分表**（核心门禁配置）：`<Domain>/rubrics/G*.md`（不超过 40 行）。通过 `review-pack [--focused]` 导出带 16 位 `pack_digest` 的只读审阅包交给独立只读 Subagent 或人类审阅，再由 `record-review` 按卡记录结论；单张卡片连续满 3 轮未通过时自动触发熔断升级，交由人类裁决。
4. **门禁指纹与验收回执职责分离**（`pack_digest` 与 `receipt_sha16`）：`pack_digest` 用于锁定门禁审阅时的卡片实质内容（正文、上游快照与关键字段），对正向演进态（如 `accepted -> designed -> completed`）折叠为等价完成标记 `@ok` 并跳过纯后置结单回执字段（如 `acceptance_sha256`），确保下游结单推进不会误作废 `G5..G8` 历史签批；而回执真实性与绑定完整性（例如 `acceptance_sha256` 对 `SPEC` 与双套 `DAT` 夹具的绑定校验）由各业务域自带的 `lifecycle.yaml` 状态守卫与只读 `hooks/*.py` 探针专项把关。

## 3. 盒外 `Skill + 工具脚本` 协作时序与 `SKILL.md` 样板

```mermaid
sequenceDiagram
    participant K as 盒内单层 GewuKernel
    participant A as 业务 Agent
    participant T as 盒外 tools/*.py (workbench / doc2md / volume_git)
    participant R as 独立只读审阅方 / 人类

    A->>K: 1. 冷启动调用 ./gewu.command product status --scope PROD-0001
    K-->>A: 返回门禁缺口 (G1 缺 slice)、最近 devlog、active_workbenches=[] 与 ORBIT 提示
    A->>T: 2. 开启草稿台：./gewu.command forge tool workbench open --scope PROD-0001 --title "洗原件"
    T-->>A: 返回隔离草稿目录 90-system/tmp/wb-01/
    loop 盒外自由解析与整理 (无内核状态锁，失败不污染正式卷)
        A->>T: 调用 `./gewu.command forge tool doc2md` 解析 00-dropzone/prd.pdf -> tmp/wb-01/
        T-->>A: 返回原件 16 位哈希、初筛文本与配图清单
        A->>T: 对照 schema/ 词表打标签并补充配图文字图解，组装 tmp/wb-01/slices.json
        T-->>A: 生成完整的批量切片草案
    end
    A->>K: 3. 批量入账：cat tmp/wb-01/slices.json | ./gewu.command product put --batch - --trace "入库初版切片"
    K-->>A: 校验 meta 白名单与状态机 + 0644 收编 16 位哈希配图 + 自动记录 devlog
    A->>T: 4. 卷快照与清台：volume_git.py commit 提交快照 -> workbench.py close 清理草稿
    A->>K: 5. 门禁核验：gate --id G1 --mode check -> review-pack -> 审阅方 R -> record-review
    R-->>A: 对照 rubrics/g1-intake.md 审阅通过
    K-->>A: G1 通过，停手汇报人类或按授权进入下一门禁
```

### `SKILL.md` 编写样板（控制在 30 行以内）

```markdown
---
name: slice-ingest
description: 开启 tmp 工作台将只读原件清洗为锁定原文的切片与图解，批量入账并提交卷快照。
---
# 原件清洗、配图图解与切片批量入账

## 1. 冷启动检查与开启工作台
先调用 `status` 确认 `G1` 缺口：若 `active_workbenches` 已有同任务在途草稿台则直接复用，否则执行 `./gewu.command forge tool workbench open --scope <PROD> --title "intake"` 获取 `<wb>` 目录（禁止修改 `00-dropzone/` 原件）。

## 2. 盒外解析与整理（草稿落入 `<wb>/`）
1. 初筛提取：`./gewu.command forge tool doc2md <原件> -o <wb>/raw.md` 提取文本、16 位 `source_sha256` 与配图。
2. 补强与打标：遇乱码表格或扫描页时补调 `tools/ocr_region.py`；为每张有效配图编写结构化文字图解，对照 `schema/` 受控词表打标签并组装 `<wb>/slices.json`。

## 3. 批量入账与卷提交
- 批量入账：`cat <wb>/slices.json | ./gewu.command product put --scope <PROD> --batch - --compact --trace "ingest slices"`（原件残缺或配图模糊时不得臆造，写入 `"open_questions": ["<具体缺口>"]`）。
- 批次提交与清台：若域内配备了 `./gewu.command forge tool volume_git`，执行 `./gewu.command forge tool volume_git commit --scope <PROD> -m "ingest slices"`，随后执行 `./gewu.command forge tool workbench close --id <wb>`。

## 4. 门禁核验与停手边界
执行 `./gewu.command product gate --scope <PROD> --id G1 --mode check`；收到 `INPUT_REQUIRED` 或 `halt_required=true` 时停手向人类汇报。
```

## 4. 标准命令与批处理接口契约

通用可选参数：`--scope <ScopeID>`、`--package <PkgID>`、`--subdir "<业务子目录>"`、`--rehearsal <Name>`、`--mount-mode rw|ro|shadow-rw`、`--actor <ID>`、`--trace "<写入 devlog 的操作意图>"`。

| 标准命令 | 调用示例 | 主要参数与批处理支持 | 读写属性与行为说明 |
| :--- | :--- | :--- | :--- |
| `status` | `./gewu.command product status --scope PROD-0001` | 可选 `--gate G5`、`--package SPEC-0001` | 零写盘；`10 ms` 内返回门禁缺口、包级多轴状态（`gates / freeze / sidecars / member_progress` 与 `unscoped_active_ids`）、最近 10 条 `devlog`、`STALE` 卡片、分级疑问、未关 `active_workbenches` 与 `orbit_next`。 |
| `put` | `./gewu.command product put --batch - --compact` | `--batch -`（支持 `"$alias"` 互引）、`--id`、`--attach <slot>=<wb_path>`、`--ingest-from <unmanaged_path>`、`--replace-span` / `--with-span`、`--replace-section`、`--append-body`、`--expected-sha`、`--resolve-question`、`--touch-fresh`、`--template` | `< 50 ms` 文件锁事务；校验 `schema/meta.yaml` 白名单、`sidecar_slots` 伴生槽位、`source_citations` 切片引文、`transitions` 状态转移表与 `schema/rules.star` 不变量，自动写 `devlog`、自愈双链并刷新分区索引。 |
| `query` | `./gewu.command product query --id SLC-0001,SLC-0002` | `--id A,B,C` 批量读卡、`--brief` 存量分诊、`--usecase` 路书检索、`--type`、`--status`、`--where`、`--stale-only`、`--q`、`--lines M:N`、`--with-graph` | 零写盘；兼容 `ro` 只读挂载。 |
| `trash` | `./gewu.command product trash --id REQ-0008 --mode offline` | `--id <OID>` + `--mode offline \| delete \| restore` + `--note` | `offline` 移入 `_inactive/` 并回收腾空的子目录；`delete` 归档至 `90-system/history/retired/`，自动写 `devlog`。 |
| `gate` | `./gewu.command product gate --id G1 --mode check` | `--id <GateID>` + `--mode`：`check` \| `review-pack [--focused]` \| `record-review --payload -` \| `human-signoff` \| `reopen-revision` \| `mandate --until <Gx>` | 依次执行硬规则与可选后台 `hooks`，导出 16 位 `pack_digest` 盲审包，支持按卡混合裁定、满 3 轮熔断及签批冻结。 |
