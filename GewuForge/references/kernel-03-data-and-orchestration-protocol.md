# GewuKernel 架构规范（03）：文本载体分工、16 位哈希、`DOMAIN.md` 与开放式 `schema/*.yaml` 及切片协议

本篇定义 JSON、纯 Markdown、扁平 YAML+MD 与 `schema/*.yaml` 词典的职责边界、全域 16 位哈希（`sha256[:16]`）规范、主键 `ID` 与目录布局及迁移约定、二进制资产分类管控、原文档切片取证协议、Markdown 正文结构化语法约定，以及 `DOMAIN.md` + `schema/*.yaml` 的声明式编排规格。

相关文档：
- [kernel-01-product.md](kernel-01-product.md)：问题复盘、窄腰命令集设计依据与整体分工
- [kernel-02-technical-architecture-and-spec.md](kernel-02-technical-architecture-and-spec.md)：单层微内核拓扑、原子落盘与目录迁移、状态流转、冷启动接班、门禁校验与盒外工具协议
- [kernel-04-ecosystem-and-migration-roadmap.md](kernel-04-ecosystem-and-migration-roadmap.md)：母机造域工程卷、MOF 议案、待分发工具库、打包发布与 `gewu_pkg` 运维
- [kernel-05-decoupling-and-isolation-architecture.md](kernel-05-decoupling-and-isolation-architecture.md)：解耦边界与渐进式安全隔离部署拓扑
- [kernel-06-space-topology-and-communication.md](kernel-06-space-topology-and-communication.md)：单一同构 `GewuSpace` 薄控制面、跨平台宿主适配边界、单调治理与多域星型协同
- [kernel-09-starlark-lite-rules-engine.md](kernel-09-starlark-lite-rules-engine.md)：微内核进程内 `starlark_lite`（`schema/rules.star`）纯函数规则引擎、应用范式与能力边界指南

## 1. 文本载体分工与 16 位哈希规范

### 1.1 文本载体职责划分

不同格式的文本载体只承担各自最擅长的数据角色，避免让模型手拼超长转义 JSON，也避免把领域方法论与机器校验规则混写进同一份 YAML：

| 数据载体 | 适用范围与定位 | 设计目的 |
| :--- | :--- | :--- |
| 纯 JSON / JSONL | 用于机器瞬态通信、追加流水与受管伴生数据槽位：CLI 返回胶囊、`put --batch -` 管道输入、`stage-delta.json`、`90-system/logs/devlog.jsonl` 以及经 `sidecar_slots` 声明、由 `put --attach` 锁哈希入账的伴生制品（如 `slices_index` 切片索引、开发/验收双套样例与盲测回执）。 | 禁止盒外脚本私自维护未入账旁路 `.json` 状态文件；一切伴生 JSON 均由微内核统一锁 16 位哈希并投影至 `card.sidecars.<slot>`。 |
| 纯 Markdown | 用于人类与 Agent 阅读的操作手册与盲审标准：`AGENTS.md`、`skills/*/SKILL.md`、`usecases/UC-*.md`、`rubrics/*.md` 以及 `unmanaged_dirs` 自由草稿。 | 保持自然语言可读性，不引入多余结构束缚。 |
| 扁平 YAML 头 + Markdown 正文 | 用于领域总纲 `DOMAIN.md` 与数据卷正式业务卡片：顶部扁平 YAML 头记录身份元数据、受管状态、`source_citations` 切片引文、`sidecar_shas` 与 16 位溯源快照；下方 Markdown 正文撰写领域方法论或业务结论。 | 单文件保存完整元数据与正文，内核可快速解析头部，同时兼容各类本地 Markdown 编辑器。 |
| 开放式 `schema/*.yaml` + `rules.star` | `*.yaml` 承载纯静态目录布局 `layout`、字段与伴生槽位 `meta`、生命周期 `lifecycle`、门禁拓扑 `gates` 与行业受控词表 `dicts.*`；`schema/rules.star` 以标准 Python 纯函数子集（`starlark_lite`）承载多条件不变量、跨卡核对与精确归责。 | 让静态数据结构回归干净 YAML，将复杂业务规则交由微内核进程内零副作用 AST 引擎求值，彻底告别 YAML 引号与正则转义地狱。 |

### 1.2 全域 16 位哈希规范（`sha256[:16]`）

体系内生成和校验的摘要、指纹与内容寻址标识统一采用 UTF-8 文本或原始字节 SHA-256 的前 16 位小写十六进制字符（`sha256[:16]`，64-bit）：
- 单卡正文摘要：`body_sha256: "7c4a8d09ca3762af"`；
- 上游整卡与子锚点快照：`upstream_snapshots: ["SLC-0003@9f86d081884c7d65", "REF-0001#sec-auth@e3b0c44298fc1c14"]`；
- 投递区原始二进制文件摘要：`source_sha256: "4b227777d4dd1fc6"`；
- 受控伴生配图文件名：`90-system/assets/9f86d081884c7d65.png`；
- 并发防重放校验码（`--expected-sha`）、盲审包内容摘要（`pack_digest`，仅锁定卡片实质内容且折叠正向状态演进以保持过门稳定）、领域验收回执指纹（`receipt_sha16` / `acceptance_sha256`，由业务域盒外工具生成并由域只读探针与状态守卫专项核验）、封存固件清单（`substrate-manifest.json`）及域发行清单（`RELEASE-MANIFEST.json`）中的文件摘要。

### 1.3 格式复杂度控制约束

1. **业务卡片正文不自定义代码块 DSL**：正文中供机器提取的结构化信息仅使用宿主中立的原生语法——双链（`[[...]]`）、GFM 管道表与 Mermaid 图，不依赖特定笔记软件的私有插件语法。
2. **YAML 头部保持扁平结构**（`GW-Frontmatter-Subset`）：卡片与 `DOMAIN.md` 的 YAML 头部仅允许标量与扁平字符串列表，禁止嵌套字典和对象数组，用不到 80 行标准库代码即可无歧义解析。
3. **争议外置、正文只留生效结论**：正式卡片正文只写当前生效的业务结论，不保留已否决方案、方案对比辩论过程或 `<!-- 请填写... -->` 模板注释。
4. **词典分册行数上限与三层规则边界**：`schema/layout.yaml <= 80` 行、`schema/meta.yaml <= 240` 行、`schema/lifecycle.yaml <= 120` 行、`schema/gates.yaml <= 160` 行、可选纯函数规则集 `schema/rules.star <= 300` 行（另可按需放置纯数据型行业词表 `schema/<name>.yaml`）；极简条件可用 `<= 120` 字符的单行 `expr` 表达，多条件跨字段/跨卡与伴生 JSON 校验统一写入 `schema/rules.star` 在微内核进程内安全求值（详见 [kernel-09](kernel-09-starlark-lite-rules-engine.md)），重格式解析与浏览器 DOM 检查交由共享 `packs/` 或只读 `hooks/*.py` 执行。

## 2. 主键寻址解耦、二进制分类管控与原文档切片取证

### 2.1 主键 `ID` 寻址、目录布局模式与迁移规则

1. **以唯一逻辑标识寻址与多人离线防冲突发号**（`id_mode`：`compact_hash | yymm_hash | sequential`）：
   - 内核启动时扫描 `schema/layout.yaml` 声明的分区，在内存中建立 `ID -> 当前相对路径` 索引；命令参数与 `upstream_ids` 仅引用短 `ID`，不与标题后缀或子目录位置耦合。
   - 为避免多人本地离线建卡再通过 Git 合并时发生递增序号冲突，`schema/layout.yaml` 默认启用 `id_mode: "compact_hash"`（生成 `2` 位时间序十六进制 + `6` 位随机熵短码，如 `REQ-01a9f3c2`、`DEC-01a9f410`，缺省新建实例目录同步采用 `PROD-2612-a3f1` 格式），也支持 `yymm_hash`（如 `REQ-2612a9f3c2`）或纯单机连续序号 `sequential`（如 `REQ-0001`），且寻址层对存量连续序号卡片完全向后兼容。
   - 若因人工强制指定相同 `--id` 导致 Git 合并后出现同号异卡，可执行 `ops --mode resolve-id-conflict` 自动为未冻结后合入卡片换号，并按 16 位 `upstream_snapshots` 精准重写其关联下游引用与正文双链。母机 `GewuForge` 造域卷的 `10-discussion/` 与 `20-mof/` 另在头部记录 8 位不可变 `uid`，允许自由调整文件名排序号而不断链。
2. **`mode: "slug_tree"`**（默认文档型业务域布局）：
   - 文件保存为 `<ID>-<净化短标题>.md`；开启 `strict_root_clean: true` 禁止在作用域根下私建未声明目录，同时允许在业务分区内按主题建立子目录（如 `01-账户与权限/`）；
   - 支持本地文件管理器操作：用户直接修改 `-短标题`、拖拽单张卡片或重命名业务子目录后，内核下次运行时自动识别新位置，将旧文件名记入 `aliases` 并同步修正同卷内的 `[[双链]]`；
   - 支持目录整理与空目录清理：Agent 可通过 `ops --mode move-subdir` 在同一分区内重命名或合并子目录；卡片迁走或下线归入 `_inactive/` 后，已搬空的旧子目录自动向上回溯清理。
3. **`mode: "state_bucket"`**（高频流转工单域布局）：
   - 按 `active/`（共居 `open / in_progress / in_review / returned`，热态流转不频繁移动文件路径）、`paused/`、`closed/`、`archive/` 分桶存放。

### 2.2 标准业务卡片结构样板（以需求卡 `REQ` 为例）

````markdown
---
# === 内核受管元数据（由 GewuKernel 自动维护，Agent 免填；扁平结构） ===
id: "REQ-0008"
object_type: "requirement"
scope: "PROD-0001"
status: "accepted"
body_sha256: "7c4a8d09ca3762af"
# 快照格式：<上游ID>[#<锚点或切片>]@<16位内容指纹>（支持局部锚点比对）
upstream_snapshots:
  - "SLC-0003@9f86d081884c7d65"
  - "SCN-0003@4b227777d4dd1fc6"
  - "REF-0001#sec-auth@e3b0c44298fc1c14"
frozen_by_package: ""
review_round: 1
updated_at: "2026-12-10T08:30:00Z"

# === 因果溯源、变更分诊与待决疑问通用字段 ===
title: "复核人退回申请时必须填写非空退回原因"
change_kind: "modify"
upstream_ids:
  - "SLC-0003"
  - "SCN-0003"
constraint_ids:
  - "REF-0001#sec-auth"
open_questions: []
decisions:
  - "DEC-0004 | 纯空白字符视同空值予以拦截 | by=PM_Zhang @ 2026-12-10"

# === schema/meta.yaml 白名单声明的领域字段（strict_fields 校验） ===
priority: "P0"
owner_group: "GRP-0001"
review_by_human: "PM_Zhang"
---

## 1. 业务承诺与状态流转

复核人在审批抽屉[[PG-0001#pg-0001-return-drawer]]执行退回动作时，必须填写非空退回原因；系统去除首尾空白符后校验长度在 `1..500` 字符之间（依据 [[SLC-0003]] 与 [[REF-0001#sec-auth]]）。

```mermaid
stateDiagram-v2
    [*] --> reviewing
    reviewing --> returned : 提交退回 (去除空白后长度 1..500)
    reviewing --> reviewing : 拦截并提示必填 (空白或超长)
    returned --> reviewing : 申请人修改重提
    reviewing --> approved : 复核通过
    approved --> [*]
```

## 2. 验收正反例

| case_id | role | input_reason | expected | ui_anchor |
| :--- | :--- | :--- | :--- | :--- |
| C-01 | 复核人 | 附件缺少法人公章 | 允许退回 | [[PG-0001#pg-0001-status-tag]] |
| C-02 | 复核人 | 纯空格与换行符 | 拒绝提交 | [[PG-0001#pg-0001-reason-error]] |

<!-- gewu:auto:start -->
- 关联场景：[[SCN-0003]] | 约束依据：[[REF-0001]] | 归属模块：[[GRP-0001]]
<!-- gewu:auto:end -->
````

### 2.3 二进制资产分类管控（内核不含二进制解析库）

微内核内部不集成 PDF、开放办公文档或图像内容解析代码，仅校验 16 位哈希、静态后缀白名单、`0644` 无执行位权限与文件字节上限。数据卷内的二进制文件按用途分类存放：

| 文件类别 | 存放位置 | 是否纳入数据卷 Git | 流转与管控规则 |
| :--- | :--- | :---: | :--- |
| 原始输入大文件 （长篇 PDF、DOCX、XLSX、音视频、压缩包） | 只读投递区 `00-dropzone/` | 不入 Git （`.gitignore` 排除，避免仓库膨胀） | 盒外 `./gewu.command forge tool doc2md` 或 `packs/fmt-convert` 读取原件计算 16 位 `source_sha256` 并提取草稿至 `90-system/tmp/<wb>/`；`put` 仅提交纯文本卡片与受控伴生归档。 |
| 卡片伴生轻量配图 （流程图、印章截图、线框图 `.png/.jpg/.webp/.svg`） | 内容寻址附件区 `90-system/assets/<16位哈希>.<ext>` | 过筛轻量图可入 Git （默认单文件 `<= 2 MB`，按 16 位哈希去重） | 盒外工具先将图片暂存 `tmp/<wb>/`；`put` 时由内核核验静态媒体后缀白名单（拒绝可执行文件与脚本，强制 `0644`）和大小阈值后移入 `90-system/assets/`；卡片引用图片时正文须附结构化文字图解（未识清则记入 `open_questions` 由门禁阻断）；卡片跨目录深度迁移时内核自动重算 `../` 相对路径。 |
| 下游导出交付件 （归档 `.zip`、汇报 `.pdf/.docx`） | 单向导出区 `60-exports/` | 不入 Git （派生文件，可随时重新生成） | 由盒外导出工具通过只读 `query` 或读取门禁冻结快照单向生成，仅用于对外交付，禁止反向作为正式卡片的上游依据。 |

### 2.4 原文档批量取证协议：工作台清洗、`put --batch -` 与 `slice` 锁定消纳

1. **原子切片模式**（重度循证场景：`slice` + `immutable_body: true`）：
   - Agent 在 `workbench` 草稿目录清洗原件后，切分为独立语段通过 `put --batch -` 批量写入 `slice` 对象，并开启 `immutable_body: true`——入账后锁定正文原句不可改写，后续 `put` 仅允许更新 YAML 头部的分类状态（`status`）、标签（`tags`）与待决问题（`open_questions`）；
   - 有效切片（`status: "processed"`）对照 `schema/` 受控词表补齐前缀标签（如 `#STG-`、`#SCN-`、`#REQ-`），无关噪音段落标为 `status: "excluded"` 并填写 `exclude_reason`；`G1` 门禁通过 `status_in` 与 `covered_by` 检查无遗漏未分类切片且有效切片全部被下游对象覆盖：

   ```markdown
   ---
   id: "SLC-0001"
   object_type: "slice"
   scope: "PROD-0001"
   status: "processed"
   title: "海外电子钱包回调延迟与风控占库访谈片段"
   source_ref: "00-dropzone/interview-03.pdf#P4"
   source_sha256: "4b227777d4dd1fc6"
   tags:
     - "#STG-支付结算"
     - "#SCN-跨境支付回调延迟"
     - "#REQ-0001"
   open_questions: []
   ---

   海外客户用本地电子钱包付款经常要等 1 个多小时才收到回调，现有系统 30 分钟自动关单导致大量已扣款订单被误关；但财务和风控要求未支付订单锁定库存最长绝对不能超过 2 小时。
   ```

2. **整篇章节锚点模式**（轻量文档场景：`PRD-0001#S0001`）：
   - 将整篇文档按 `## S0001 ...` 标准小节标题写入单张卡片，下游通过 `[[PRD-0001#S0003]]` 引用具体小节；原件局部修订时仅按 `#S0003` 子锚点的 16 位哈希标记受影响的下游卡片。

### 2.5 分级疑问（`H / D->Gx`）与序列化规则

- **当门必清**（`H`）与带假设延期（`[D->Gx]`）：原件残缺、配图模糊或业务口径分歧统一写入 `open_questions`；人类确认后调用 `put --id <OID> --resolve-question 0 --answer "..." --by <决定者>` 消疑并自动归档至 `90-system/decisions/DEC-xxxx.md`。
- **确定性双引号序列化**：所有 YAML 字符串值统一通过 `json.dumps(val, ensure_ascii=False)` 双引号包裹输出，确保 `#STG-` 等前缀不会被 YAML 解析器误判为 `#` 注释。

## 3. Markdown 正文结构化语法约定

1. **双链与子锚点**（`[[...]]`）：支持整卡引用 `[[SCN-0003]]`、切片或小节引用 `[[PRD-0001#S0003]]`、页面区块引用 `[[PG-0001#pg-0001-return-drawer|退回抽屉]]`；解析时自动跳过代码块与行内反引号，正文裸双链指向的目标卡或子锚点不存在时直接报错拦截；文末自动导航区仅写卷内逻辑双链，不写宿主机 `file://` 路径。
2. **GFM 管道表**（`| col_a | col_b |`）：内核按表头字段名自动解析为只读列表 `card.tables`，供单行布尔断言检查正反例完整性。
3. **Mermaid 图**（`flowchart` / `stateDiagram-v2` / `sequenceDiagram`）：当对象声明 `require_mermaid: true` 时，内核静态检查代码块闭合、含括号标签的双引号包裹、无裸 HTML 标签、无孤立节点，以及状态图除 `[*]` 外无死胡同节点。

## 4. `DOMAIN.md` 总纲、开放式 `schema/*.yaml` 词典与单行布尔断言

### 4.1 `DOMAIN.md` 与 `AGENTS.md` 的职责切分

| 文件 | 主要受众 | 内容定位与结构要求 |
| :--- | :--- | :--- |
| `<Domain>/DOMAIN.md` | 业务专家、Agent、根网关 | 说明领域背景与方法论（What & Why）：顶部扁平 YAML 头声明域身份（`schema_version` / `domain_id` / `cli_alias` / `title` / `workflow_topology`），供根网关 `./gewu` 快速路由；正文说明领域核心方法论、对象因果关系图（Mermaid）、门禁验收原则与 `schema/` 文件索引。 |
| `<Domain>/AGENTS.md` （`<= 8,000` 字节） | 执行任务的业务 Agent | 规定操作边界与技能路由（How & Guardrails）：不重复抄写字段清单，只写安全边界、冷启动接班命令（先调 `status` 查看缺口、`devlog` 与 `active_workbenches`）以及“业务意图/门禁缺口 → `skills/*/SKILL.md`”路由表。 |

### 4.2 开放式 `schema/*.yaml` 词典目录

`schema/` 目录不限制为固定文件数——除内核消费的 `layout / meta / gates` 基础契约外，各业务域可按需添加 `1..N` 个纯数据型行业词典文件：

| 词典文件 | 行数上限 | 职责说明 |
| :--- | :---: | :--- |
| `schema/layout.yaml` | `<= 80` 行 | 定义数据卷目录边界与主键发号策略：声明 `mode`（`slug_tree \| state_bucket`）、`id_mode`（`compact_hash \| yymm_hash \| sequential`）、`scope_mode`、`scope_prefix`、`strict_root_clean: true`、系统固定目录 `fixed_dirs` 与业务分区目录映射 `partitions`。 |
| `schema/meta.yaml` | `<= 150` 行 | 定义文档 YAML 字段与单卡状态转移表：开启 `strict_fields: true` 拦截未知字段；声明各对象 `prefix`、`partition`、`required / optional / types / enums / defaults`、`immutable_body`、`transitions` 有向边白名单、`transition_guards` 边守卫断言与单卡 `invariants`（状态机较复杂时也可拆出 `schema/lifecycle.yaml`）。 |
| `schema/gates.yaml` | `<= 120` 行 | 定义阶段门禁 DAG：声明 `depends_on`、`gate_scope`（`instance \| package`）、`required_objects`、`status_in`、`covered_by`、`enforce_upstream_freshness`、`question_policy`（`H \| D->Gx`）、跨卡 `asserts`、过门 `hooks`、`rubric` 与签批冻结策略。 |
| `schema/<name>.yaml` *(按需扩展)* | 纯数据词表 （无执行逻辑） | 存放行业分类与受控词表（如 `methodology.yaml`、`taxonomy.yaml`）：内核启动时自动只读挂载到 `dicts.<name>` 命名空间，供 `meta/gates` 布尔断言、Agent 与盒外 `tools/*.py` 共用。 |

### 4.3 单行布尔断言（Safe Boolean Assert）规格

| 约束项 | 具体要求 |
| :--- | :--- |
| 求值实现 | 禁止调用 Python `eval()` / `exec()`；由 `ast.parse(expr, mode='eval')` 配合约 80 行 `ast.NodeVisitor` 白名单求值，禁止换行与语句块。 |
| 只读上下文 | 单卡断言与状态边守卫注入 `{card, old, actor, dicts}`；门禁跨卡断言注入 `{cards, pkg, actor, dicts}`（`dicts` 为 `schema/<name>.yaml` 自动挂载的只读词表）。 |
| 允许的 AST 节点 | `Expression`、`BoolOp`（`and/or`）、`UnaryOp`（`not/-`）、`Compare`、`BinOp`（`+, -`）、`IfExp`、`Constant`、`List`、`Tuple`、`Subscript`、`Attribute`（禁止访问 `_` 开头属性）、`GeneratorExp` / `ListComp`、`Call`。 |
| 允许的内置函数 | `all(iter)`、`any(iter)`、`len(seq)`、`count(iter)`、`sum(iter)`、`matches(text, regex)`（注：现网 `expr_eval.py` 暂额外保留 `str`，阶段重构时统一核准）。 |
| 复杂度与步数上限 | 单条表达式 `<= 120` 字符、AST 节点 `<= 64`、推导嵌套 `<= 2` 层、单次求值 `<= 5,000` 步（`< 1 ms`）。 |
| `Auto-Blame` 定位 | 顶层形如 `all(pred(x) for x in cards.<type>)` 求值为假时，错误胶囊自动返回未通过项主键 `blame_ids: ["SLC-0004", ...]`。 |

## 5. `DOMAIN.md` + `schema/*.yaml` 完整样板（以 `GewuProduct` 为例）

以下文件展示将单一 `domain.yaml` 拆分为领域总纲与分册词典后的完整写法，所有单行断言均控制在 120 字符以内。

### 5.1 `GewuProduct/DOMAIN.md`

````markdown
---
schema_version: "gewu.kernel/v2"
domain_id: "GewuProduct"
cli_alias: "product"
title: "格物产品设计与研发交接域"
workflow_topology: "stage_gate"
---

# GewuProduct · 格物产品设计与研发交接域总纲

## 1. 领域目标与循证准则

本域面向复杂业务软件的需求梳理、交互规则设计与研发冻结交接，执行以下工作准则：
1. **原文切片锁定与全量消纳**：来自 `00-dropzone/` 的访谈记录、旧 PRD 与合规制度均须先拆解为正文不可改写的 `slice`（`SLC`）或常驻约束 `ref`（`REF`），不得脱离原始证据编写需求。
2. **局部锚点溯源与正反例配套**：数据与规则卡（`DAT`）必须包含异常或拒绝反例表格；上游修订时按 `OID#anchor` 16 位局部快照标记受波及卡片。
3. **原型与直交按需选用**（`prototype` vs `direct`）：以界面交互为主的交付包（`SPEC`）通过探针检查原型 DOM 锚点；纯后台规则包可选用 `direct` 模式，但必须按受控词表写明免画原型的合规理由。

## 2. 业务对象与门禁关系图

```mermaid
flowchart LR
    SLC["slice (SLC · 锁定原文切片)"] & REF["ref (REF · 常驻约束)"] -->|"G1 打标 -> G4 覆盖核验"| SCN["scenario (SCN · 业务场景)"]
    SCN & SLC & REF -->|"G5 需求评审与疑问清零"| REQ["requirement (REQ · 需求承诺)"]
    REQ --> PG["page (PG · 页面区块)"] & DAT["data_rule (DAT · 数据与规则)"]
    PG --> PT["prototype (PT · 交互原型)"]
    PG & DAT & PT -->|"G7 规格核验 -> G8 签批冻结"| SPEC["spec (SPEC · 研发交接包)"]
```

## 3. `schema/` 词典索引

| 词典文件 | 作用 | 约束摘要 |
| :--- | :--- | :--- |
| `schema/layout.yaml` | 数据卷目录拓扑 | `slug_tree` 布局，`PROD` 实例前缀，`strict_root_clean` 限定系统目录与业务分区 |
| `schema/meta.yaml` | 字段白名单与状态机 | `strict_fields` 拦截未知字段，定义对象字段契约、`REQ` 状态转移守卫与单卡断言 |
| `schema/gates.yaml` | 门禁 DAG 条件 | `G1 -> G4 -> G5 -> G7 -> G8` 覆盖率、`hooks` 原型探针与签批冻结规则 |
| `schema/methodology.yaml` | 产品受控词表 | 挂载为 `dicts.methodology`：定义有效切片必选标签前缀、反例关键词与免画原型理由格式 |
````

### 5.2 `GewuProduct/schema/layout.yaml`

```yaml
mode: "slug_tree"
scope_mode: "scoped_instance"
scope_prefix: "PROD"
strict_root_clean: true

fixed_dirs:
  index_dir: "00-index"
  inbox_readonly_dir: "00-dropzone"
  exports_dir: "60-exports"
  system_dir: "90-system"

partitions:
  slices: "10-discovery/sources/slices"
  refs: "10-discovery/sources/doc-ref"
  scenarios: "10-discovery/scenarios"
  requirements: "10-discovery/requirements"
  pages: "20-pages"
  data_rules: "30-elements/data"
  prototypes: "40-prototypes"
  specs: "50-specs"
```

### 5.3 `GewuProduct/schema/methodology.yaml`

```yaml
# 产品域分类标签与交付校验词表（内核挂载为 dicts.methodology，同时供 Agent 与 tools/ 读取）
slice_tags:
  - "^#STG-"
  - "^#SCN-"
neg_words:
  - "拒绝"
  - "拦截"
  - "异常"
  - "reject"
direct_reason_regex: "^(画不出来|用户明确不用画)：.{6,}"
```

### 5.4 `GewuProduct/schema/meta.yaml`

```yaml
strict_fields: true

objects:
  slice:
    prefix: "SLC"
    partition: "slices"
    allow_delete: false
    immutable_body: true
    statuses: [untagged, processed, excluded, offline, retired]
    required: [title, source_ref, tags]
    optional: [source_sha256, exclude_reason]
    types:
      tags: "list[str]"
    invariants:
      - expr: 'card.status != "processed" or all(any(matches(t, p) for t in card.tags) for p in dicts.methodology.slice_tags)'
        msg: "已处理切片必须按 methodology.yaml 打齐必选分类前缀标签"

  ref:
    prefix: "REF"
    role: "constraint"
    partition: "refs"
    required: [title]
    optional: [source_ref, source_sha256]

  scenario:
    prefix: "SCN"
    partition: "scenarios"
    statuses: [pending, confirmed, offline, retired]
    upstream_types: [slice, ref]
    require_mermaid: true
    required: [title, upstream_ids]
    optional: [owner_group]

  requirement:
    prefix: "REQ"
    partition: "requirements"
    statuses: [open, evaluating, deferred, accepted, designed, completed, declined, offline, retired]
    upstream_types: [slice, scenario, ref]
    lifecycle_protection: "offline_before_delete"
    require_mermaid: true
    required: [title, change_kind, priority, owner_group, upstream_ids, constraint_ids]
    optional: [review_by_human]
    enums:
      change_kind: [new, modify, deprecate]
      priority: [P0, P1, P2]
    transitions:
      open: [evaluating, deferred, declined, offline]
      evaluating: [accepted, deferred, declined, offline]
      deferred: [evaluating, declined, offline]
      accepted: [evaluating, designed, offline]
      designed: [accepted, completed, offline]
      completed: [offline]
      declined: [open, offline]
      offline: [open, evaluating, retired]
    transition_guards:
      "evaluating->accepted":
        - expr: 'len(card.open_questions) == 0 and len(card.review_by_human) > 0'
          msg: "需求进入 accepted 前须清零待决疑问并填写人类评审确认人 review_by_human"

  page:
    prefix: "PG"
    partition: "pages"
    statuses: [draft, in_review, approved, frozen, offline, retired]
    upstream_types: [requirement, scenario, ref]
    unique_anchors: true
    required: [title, owner_group, upstream_ids, anchors]
    types:
      anchors: "list[str]"

  data_rule:
    prefix: "DAT"
    partition: "data_rules"
    statuses: [draft, in_review, approved, frozen, offline, retired]
    upstream_types: [requirement, scenario, ref]
    required: [title, upstream_ids]
    optional: [owner_group]
    invariants:
      - expr: 'len(card.tables) >= 1 and any(any(k in r.expected for k in dicts.methodology.neg_words) for r in card.tables[-1])'
        msg: "DAT 规则卡正文验收表 expected 列须至少包含 1 条拒绝或拦截反例"

  prototype:
    prefix: "PT"
    partition: "prototypes"
    companion_dir: true
    permanent_retirement: true
    upstream_types: [spec, page]
    required: [title, upstream_ids]

  spec:
    prefix: "SPEC"
    role: "package"
    partition: "specs"
    companion_dir: true
    permanent_retirement: true
    freezes_member_types: [page, data_rule, prototype]
    freezes_requirement_status: "designed"
    required: [title, owner_group, delivery_mode, delivery_reason, member_ids]
    types:
      member_ids: "list[str]"
    enums:
      delivery_mode: [prototype, direct]
    invariants:
      - expr: 'card.delivery_mode != "direct" or matches(card.delivery_reason, dicts.methodology.direct_reason_regex)'
        msg: "选用免画原型（direct）时，delivery_reason 须符合 methodology.yaml 规定的前缀格式"
```

### 5.5 `GewuProduct/schema/gates.yaml`

```yaml
gates:
  - id: "G1"
    name: "原文切片打标与消纳核验"
    required_objects: [slice]
    status_in:
      slice: [processed, excluded, offline, retired]
    question_policy: "H"
    rubric: "rubrics/g1-intake.md"

  - id: "G4"
    name: "业务场景还原与确认"
    depends_on: ["G1"]
    required_objects: [scenario]
    status_in:
      scenario: [confirmed, offline, retired]
    covered_by:
      - every: "slice[status=processed]"
        by: "scenario[status=confirmed]"
    enforce_upstream_freshness: true
    question_policy: "D->G5"
    rubric: "rubrics/g4-scenarios.md"

  - id: "G5"
    name: "需求评审与待决疑问清零"
    depends_on: ["G4"]
    required_objects: [requirement]
    status_in:
      requirement: [accepted, deferred, declined, designed, completed, offline, retired]
    covered_by:
      - every: "scenario[status=confirmed]"
        by: "requirement[status=accepted|designed|completed]"
    enforce_upstream_freshness: true
    question_policy: "H"
    human_signoff_required: true
    rubric: "rubrics/g5-requirements.md"

  - id: "G7"
    name: "规格骨架与原型/直交核验"
    gate_scope: "package"
    depends_on: ["G5"]
    enforce_upstream_freshness: true
    question_policy: "H"
    asserts:
      - expr: 'all(any(r.id in m.upstream_ids for m in pkg.members) for r in pkg.requirements)'
        msg: "当前 SPEC 纳入的每条需求（REQ）都须至少由一张包内页面（PG）或数据规则（DAT）承接"
    conditional_checks:
      - when: 'pkg.delivery_mode == "prototype"'
        required_objects: [page, prototype]
        hooks: ["hooks/check_proto_dom.py"]
        rubric: "rubrics/g7-prototype-verify.md"
      - when: 'pkg.delivery_mode == "direct"'
        required_objects: [data_rule]
        rubric: "rubrics/g7-direct-challenge.md"

  - id: "G8"
    name: "签批冻结与研发交接出包"
    gate_scope: "package"
    depends_on: ["G7"]
    enforce_upstream_freshness: true
    question_policy: "H"
    human_signoff_required: true
    freeze_on_signoff: true
    rubric: "rubrics/g8-freeze-handoff.md"
```
