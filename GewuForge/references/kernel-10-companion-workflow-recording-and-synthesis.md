# GewuKernel 架构规范（10）：伴游实操录制、多集反过拟合泛化与声明式业务域凝结协议

本篇定义造域母机 `GewuForge` 在新域创建（`0 -> 1`）与存量域新增业务支线（`1 -> 2`）阶段的伴游实操录制与自动编译协议（`forge companion`）：确立以「**实物即契约**」（Artifact-as-Spec）替代长篇抽象文字设计稿的交互模型，规范母机工程卷 `90-system/companion/` 的冷热分层账本、语义事件折叠去噪、多集交差集反过拟合推断、`A..E` 消歧单选题以及向声明式业务域（`uses_packs` + `schema/*.yaml` + `schema/rules.star` + 黄金重放试车集）的确定性编译流水线。

相关文档：
- [kernel-01-product.md](kernel-01-product.md)：问题复盘、窄腰命令集设计依据与整体分工
- [kernel-03-data-and-orchestration-protocol.md](kernel-03-data-and-orchestration-protocol.md)：文本载体分工、`16` 位哈希、`DOMAIN.md` 与 `schema/*.yaml` 词典及伴生槽位契约
- [kernel-04-ecosystem-and-migration-roadmap.md](kernel-04-ecosystem-and-migration-roadmap.md)：造域工程卷、共享技能包 `packs/`、双档脚本配额与 `gewu_pkg` 生命周期
- [kernel-08-diagnostic-mode-and-auto-optimization.md](kernel-08-diagnostic-mode-and-auto-optimization.md)：业务域标准诊断模式、显影舞台逐项选择题走查与 `forge optimize` 归因闭环
- [kernel-09-starlark-lite-rules-engine.md](kernel-09-starlark-lite-rules-engine.md)：微内核进程内 `starlark_lite`（`schema/rules.star`）纯函数规则引擎与能力边界指南
- [forge-declarative-slimming-plan.md](forge-declarative-slimming-plan.md)：五阶段瘦域归核实装档案与双域脚本裁撤映射表

> [!IMPORTANT]
> 架构核心不变量：盒内封存微内核保持 `8` 个标准库文件、窄腰 `5` 标准命令且总行数严守 `<= 16,500` 行标准 PEP 8 预算上限，仅在 `WORKSHOP_COMMANDS` 为母机登记 `"companion"` 路由词；伴游录制、多集泛化与契约编译全部驻留于母机专属 `GewuForge/workshop/`，严禁下发至业务域；录制期热态事件流与实物快照统一落盘于 `volumes/GewuForge-data/<Target>/90-system/companion/`（严守 `strict_root_clean`、路径脱敏与 `0644` 无执行位）；编译产物默认优先收敛为 `0` 私有脚本的 `domain_tier: "declarative"` 域，并与手工 `forge draft` 执行完全一致的静态契约门禁与 `forge trial` 量化出厂认证。

## 1. 设计背景与 7 项母机能力全景协同

### 1.1 新域冷启动阶段的「抽象翻译鸿沟」复盘

`kernel-08` 通过 `diag_drive.py`、`cockpit.html` 与 `forge optimize` 解决了业务域初版成型后的 **`1 -> 2` 诊断调优问题**。然而在 **`0 -> 1` 创建新域**阶段，若仅提供静态种子模板（`seed-templates`）与契约草拟（`forge draft`），领域专家仍面临显著的表达断层：

1. **领域实操直觉与元模型抽象错位**：法务、审计、临床、教研、运营等领域的业务专家非常清楚「如何把一单具体业务做对」（投喂什么原件、先拆哪张清单、哪一步必须人工过目、什么样的终稿合格），但并不习惯直接用 `partitions`、`strict_fields`、有向状态边或布尔不变量去定义元模型。
2. **修改长篇文字设计方案极易产生理解偏差**：传统方式让用户与 Agent 反复讨论修改一份数百行的文字设计方案。文字描述天然具有模糊性——用户阅读文字方案时以为双方达成一致，待真正投喂首单业务原件时才发现拆卡颗粒度、必填约束或终稿结构与实际工作习惯脱节。
3. **声明式瘦域使「实操轨迹编译为业务域」具备确定性基础**：在完成微内核 5 项声明式原语、共享无状态 `packs/*` 与进程内 `starlark_lite`（`schema/rules.star`）归核后，绝大多数新业务域不再需要编写自定义命令式 Python 脚本。造域目标收敛为确定性的结构声明、纯函数断言与评分手册，使「录制真实业务带跑 -> 自动编译声明式业务域 + 黄金试车基准」成为可静态校验的确定性工程过程。

### 1.2 补齐伴游后的 `GewuForge` 7 项核心能力矩阵

```mermaid
flowchart LR
    C0["1. 伴游录制 companion / 真实业务带跑 · 实物即契约"] --> D1["2. 创建域 draft / 声明式契约与沙盘编译"]
    T0["起步模板 seed-templates"] --> D1
    D1 --> TR["3. 域试车 trial / 黄金样本重放 · 显影舞台走查"]
    TR --> OP["4. 优化域 optimize / 轨迹 + 盲审 + 选择题自动归因"]
    OP --> TR
    C0 -. "存量域录新支线 (--evolve)" .-> OP
    TR --> PB["5. 发布域 publish / 16 位指纹签批 · 净室打包上线"]
    SUB["7. 维护母本库 substrate / kernel + packs + tools + skills"] --> D1
    SUB --> UP["6. 升级域 upgrade-substrate / 固件原子换代 · 保留域自有资产"]
    D1 -. "通用算子晋升 promote-pack" .-> SUB
```

| 能力序号 | 母机能力 | 工坊命令入口 | 适用阶段与方法论定位 |
| :---: | :--- | :--- | :--- |
| `1` | **伴游录制造域** | `forge companion` | **`0 -> 1` 实例归纳**（Bottom-Up）与 **`1 -> 2` 新支线录制**：用户带 Agent 实操 `1~2` 单真实业务，静默录制输入、拍板点、纠偏与签收实物，免改抽象方案直接合成域沙盘 |
| `2` | **模板契约造域** | `forge draft` | **`0 -> 1` 契约演绎**（Top-Down）：面向明确知晓对象拓扑的架构师，从 `seed-templates` 快速实例化并裁剪 |
| `3` | **隔离沙盘试车** | `forge trial` | **`1 -> 1.5` 量化认证与分段走查**：执行三项标准工况、伴游黄金样本正反例重放（Golden Replay）及 `--mode diagnose` 显影舞台评估 |
| `4` | **轨迹反馈优化** | `forge optimize` | **`1.5 -> 2` 摩擦归因演进**：聚合 `trace-debug.jsonl`、盲审打回评语与 `diag-feedback.jsonl` 自动演进下一轮 `30-sandbox/XX` |
| `5` | **签批净室发布** | `forge publish` | **`2 -> N` 定版分发**：核对 `16` 位试车候选指纹签批，封存 `40-releases/vX/` 并产出随包携带 `_bundled_packs/` 的净室 `.zip` |
| `6` | **固件原子升级** | `forge upgrade-substrate` | **存量域底座换代**：整块原子替换 `runtime/` 封存微内核并干跑校验存量数据卷兼容性，原样保留域自有契约、脚本与 `usecases/` |
| `7` | **母本资产维护** | `substrate/` + `forge promote-pack` | **全域能力沉淀**：维护单层微内核、通用工具与技能目录，并将单域实战孵化的无状态算子经 AST 沙箱审计晋升为全域共享 `packs/` |

### 1.3 5 条核心协议不变量

1. **母机工坊专属与微内核零膨胀不变量**：`substrate/kernel/cli.py` 仅在 `WORKSHOP_COMMANDS` 增加 `"companion"` 路由词；伴游状态管理、多集泛化与契约生成器全部封装于 `GewuForge/workshop/companion.py`，绝不注入任何业务域 `runtime/`。
2. **冷热分离与根目录净空不变量**：录制期一切事件账本、消歧问卷与交付物实物快照统一存放于 `volumes/GewuForge-data/<Scope>/90-system/companion/`，草稿试做存放于 `90-system/tmp/wb-companion-<EP>/`，单文件时间轴看板落盘于 `90-system/tmp/companion-timeline.html`（`< 60 KB`、零外部 CDN），天然满足 `strict_root_clean: true` 与 `volume_git.py` 忽略边界；仅在 `synthesize` 凝结时向 `10-discussion/`、`20-mof/` 与 `30-sandbox/XX/` 写入正式受控资产。
3. **语义折叠去噪与反单样本过拟合不变量**：同一伴游集内对同一阶段产物的中间试错改稿自动折叠为最新签收态，同时无损保留全部 `correction` 纠偏负约束；单集样本中未经纠偏强化的扩展字段一律保守降级为 `optional`，跨多集共现结构晋升为 `required`，差集映射为条件分支。
4. **零代码声明式优先与算子缺口显式降级不变量**：合成器默认输出 `domain_tier: "declarative"`（`0` 私有脚本），优先组合 `uses_packs` 与 `schema/rules.star`；仅当伴游流显式登记 `capability_gap` 且经确认时，才切换为 `domain_tier: "assisted"` 并生成遵守 `tool_sdk` 围墙的无状态草稿台探针模板（`<= 150` 有效行）。
5. **全链路路径脱敏与黄金重放同标认证不变量**：伴游落盘与合成全程执行宿主机绝对路径脱敏（`<redacted-path>`）、防符号链接校验与 `--mount-mode ro` 写拦截；合成沙盘产出的 `trial_data/golden_replay/golden-manifest.json` 在 `forge trial` 中同时执行**正例重放过门**与**反例纠偏拦截**双重实测。

## 2. 语义轨迹信号模型与冷热数据卷拓扑

### 2.1 摆脱机械宏：6 类结构化伴游录制事件

伴游模式不依赖宿主客户端导出冗长杂乱的自由聊天记录，亦不机械录制无效的试错按键，而是由 `forge-companion` 技能引导 Agent 在帮用户完成真实业务的同时，调用 `forge companion record` 原子记录 `6` 类结构化语义事件：

| 事件类型（`kind`） | 角色分类 | 触发时机 | 关键结构化字段 | 编译映射落点 |
| :--- | :---: | :--- | :--- | :--- |
| `input` | 核心信号 | 用户投喂原件、链接或口述业务背景时 | `modalities`（如 `pdf,xlsx,url,brief`）、`summary`、`source_sha16` | 自动匹配 `DOMAIN.md` `uses_packs`、根来源对象 `source_doc` 与 `sidecar_slots.slices_index` |
| `step` | 过程锚点 | 完成某个中间拆解或分析动作时 | `stage`、`object_hint`、`fields`、`summary` | 聚类收敛中间业务对象分区（`10-.. / 20-..`）与上下游 `upstream_types` 拓扑 |
| `checkpoint` | 核心信号 | 用户要求「先停下给我确认」或做出路径分流拍板时 | `stage`、`signoff`（布尔）、`branch_key`、`summary` | 切分 `schema/gates.yaml` 门禁边界，设置 `human_signoff_required: true` 与分支条件 |
| `correction` | **核心负约束** | 用户指出错误、补充硬性底线或要求返工修改时 | `stage`、`object_hint`、`rule_kind`、`fields`、`must_contain`、`forbid_words`、`before`、`after`、`summary` | 编译为 `schema/rules.star` 纯函数 `check()` 断言、`citation_field` / `source_citations` 引用要求、门禁 `rubrics/*.md` 红线与 `UC-01` 避坑条目 |
| `artifact` | **核心黄金实物** | 用户对某份阶段清单或终稿交付物点头签收时 | `stage`、`object_hint`、`title`、`role`（`primary / package / constraint`）、`accepted`、`headings`、`fields`、`has_citations`、`has_mermaid`、`artifact_sha16` | 逆向提取对象 `required / optional` 字段、章节骨架、`role: "package"` 冻结包配置及 `golden_replay` 黄金试车样本 |
| `capability_gap` | 算子缺口 | 实操中遇到现有共享 `packs` 与 `rules.star` 无法覆盖的专用计算或外部格式探针时 | `tool_hint`、`io_mode`（`workbench_transform / read_only`）、`summary` | 将目标域标记为候选 `domain_tier: "assisted"`，在沙盘 `tools/<tool_hint>.py` 生成合规无状态工作台探针骨架 |

其中 `correction.rule_kind` 支持 `5` 种确定性规则语义（未显式传入时由合成器依据参数自动推断）：
1. `citation`：强制卡片绑定上游切片或卡片锚点引用（配置 `citation_field: "source_citations"` 或在 `rules.star` 校验引用锚点非空）；
2. `required_field`：将指定业务属性锁定为非空必填，并在 `rules.star` 生成非空与枚举合法性断言；
3. `section_must`：强制交付卡片正文包含指定二级标题或结构化表格（如 `## 整改底线` 或验收对照表），编译入 `rules.star` 的 `invariant_<type>(card)`；
4. `forbid_pattern`：禁止正文残留待定占位符或违规措辞（如 `待定`、`TBD`、`略`），编译入 `rules.star` 反模式检查；
5. `style_rubric`：主观深度、语气或跨段综合判断要求，写入对应阶段门禁 `rubrics/g*.md` 与主创作 `SKILL.md`。

### 2.2 造域工程卷伴游冷热双层目录拓扑

```text
volumes/GewuForge-data/<TargetDomain>/
├── 00-index/INDEX.md                          # 造域工程总索引
├── 10-discussion/DSC-xxxx-*.md                # [冷态受控] 凝结产出的伴游归纳讨论卡（纳入 volume_git）
├── 20-mof/MOF-xxxx-*.md                       # [冷态受控] 绑定阶段门禁拓扑与沙盘轮次的特性议案
├── 30-sandbox/<XX>/
│   ├── README.md                              # 沙盘契约摘要与试车量化认证报告
│   ├── domain_pkg/                            # [冷态受控] 编译生成的完整业务域包（含 schema/rules.star）
│   └── trial_data/
│       └── golden_replay/
│           └── golden-manifest.json           # [黄金基准] 伴游签收实物映射的正例卡片批次与反例断言集
└── 90-system/
    ├── companion/                             # [热态录制区] 归属 system_dir，Git 忽略，严守 0644 围栏
    │   ├── session.json                       # 目标域名、标题、别名、活跃集与录制计数
    │   ├── questions.json                     # 待拍板的 A..E 消歧选择题队列（<= 5 题）
    │   ├── answers.jsonl                      # 用户消歧答题追加账本
    │   └── episodes/
    │       ├── EP-01/
    │       │   ├── meta.json                  # 本集编号、分支标识（如 standard）、业务单标题与状态
    │       │   ├── events.jsonl               # 追加式结构化语义事件流（已路径脱敏）
    │       │   └── artifacts/                 # 16 位哈希命名的签收实物快照（ART-<sha16>.md）
    │       └── EP-02/
    │           └── ...
    └── tmp/
        ├── wb-companion-EP-01/                # 伴游期供 Agent 自由试做与改稿的隔离工作台
        └── companion-timeline.html            # 自动刷新的零外部 CDN 单文件伴游时间轴看板（< 60 KB）
```

## 3. 多集反过拟合泛化与 `A..E` 消歧选择题协议

### 3.1 语义折叠与单集 / 多集字段泛化矩阵

为防止把首单业务的偶然细节误编译为阻塞后续业务的死锁规则，合成器在扫描 `episodes/EP-*/` 时执行两级泛化：

1. **集内试错折叠**（Intra-Episode Folding）：
   - 同一 `EP-xx` 内具有相同 `(object_hint, title)` 或相同 `stage` 的多次 `artifact` 草稿快照，仅以最后一次 `accepted: true`（若无显式标记则取同阶段末次快照）提取章节与字段骨架；
   - 中间发生的所有 `correction` 事件全部保留并去重合并，因为用户否决过的错误形态正是新域最核心的护栏边界。
2. **跨集交差集推断**（Cross-Episode Generalization）：

| 伴游样本规模 | 字段与章节出现特征 | 是否被 `correction` 点名强化 | 合成器默认推断结果 | 是否生成 `A..E` 消歧题 |
| :--- | :--- | :---: | :--- | :---: |
| **单集**（`1` 个 Episode） | 核心主干字段（`title`、`upstream_ids`、`member_ids`） | 任意 | `required`（全局必填） | 否 |
| **单集**（`1` 个 Episode） | 业务扩展字段或特定二级标题 | **是**（`required_field` / `section_must`） | `required` + `rules.star` 硬断言 | 否 |
| **单集**（`1` 个 Episode） | 仅在单份交付物实物中提取到的扩展属性 | **否** | **保守置为 `optional`**（防单样本过拟合） | **是**（询问是否升级为全局必填） |
| **多集**（`>= 2` 个 Episode） | 在**全部**伴游集中均共现的对象与字段（**交集**） | 任意 | `required`（晋升为主干契约） | 否 |
| **多集**（`>= 2` 个 Episode） | 仅在部分 `branch_key` 伴游集中出现的对象、字段或门禁点（**差集**） | 任意 | 字段置 `optional`；对象注入 `branch_mode` 枚举，并在 `gates.yaml` 生成 `conditional_checks` | **是**（确认条件分支门禁策略） |

### 3.2 `A..E` 结构化消歧选择题契约

当合成器检测到单集扩展字段归属、多分支路径开关、终稿冻结包角色或 `assisted` 算子缺口等建模分歧时，绝不要求用户阅读和修改 YAML 或长篇文字方案，而是按与 `kernel-08` 一致的五选一契约生成最多 `5` 道消歧题写入 `90-system/companion/questions.json`：

- 选项 `A` 固定为**稳健推荐默认策略**（即使调用方传入 `--allow-pending` 免答直编，系统亦确定性采用 `A` 策略，保证零阻塞）；
- 选项 `B..D` 对应明确的替代契约编译策略（如「升级为全局必填」「仅在指定分支必填」「拆分为独立前置门禁」）；
- 末项 `E` 固定为「**其他建议**」（`is_other: true`），选择 `E` 时强制要求非空 `--note`，脱敏后注入 `10-discussion`、对应门禁 `rubric` 与主创作技能。

## 4. 声明式业务域编译流水线与存量域增量演进

### 4.1 输入模态到共享 `packs/` 与 `domain_tier` 的确定性映射

| 伴游捕获信号 | 自动装配的 `DOMAIN.md` `uses_packs` | 根对象伴生槽位与分区联动 |
| :--- | :--- | :--- |
| `input.modalities` 含 `pdf / docx / pptx / xlsx / csv / html / rtf / image` | `"fmt-convert"`, `"source-slice"` | 自动声明根来源对象 `source_doc`（分区 `10-sources`）并挂载 `sidecar_slots.slices_index` |
| `input.modalities` 含 `url / web / paper` | `"url-harvest"`, `"source-slice"` | `source_doc` 补充 `source_url` 可选字段与 `slices_index` JSON 伴生槽位 |
| 存在跨卡检索需求或多阶段知识图谱沉淀（对象数 `>= 3` 且含引用链） | `"graph-search"` | 在创作与问答技能中接入零写盘 BM25 + 双链权威检索指引 |
| 存在终稿 `artifact`（`role: "package"` 或多章节报告导出） | `"bundle-export"` | 开启 `60-exports/` 单向派生报告与冻结交接包导出指引 |
| 无确认的 `capability_gap` 事件 | 维持 `domain_tier: "declarative"` | **`0` 个域私有脚本**，仅从 `substrate/tool-catalog/` 物化标准底座工具 |
| 存在已确认的 `capability_gap` 事件 | 切换 `domain_tier: "assisted"` | 在 `domain_pkg/tools/<tool_hint>.py` 生成调用 `tool_sdk.resolve_workbench_dir` 的无状态草稿台探针骨架（`<= 150` 行） |

### 4.2 `schema/rules.star` 纯函数与门禁契约自动编译

`forge companion synthesize` 按以下确定性规则生成目标域核心契约分册：

1. **`schema/layout.yaml`**（`<= 80` 行）：默认采用 `mode: "slug_tree"`、`id_mode: "compact_hash"`、`strict_root_clean: true`，按聚类后的阶段顺序生成 `10-.. / 20-.. / 30-..` 受控分区目录。
2. **`schema/meta.yaml`**（`<= 240` 行）：开启 `strict_fields: true`；为每个推断对象生成 `prefix`、`partition`、`statuses`、`transitions`、`upstream_types`、`required`、`optional`、`enums` 以及按需开启的 `citation_field: "source_citations"`、`require_mermaid: true`、`role: "package"` 与 `sidecar_slots`。
3. **`schema/gates.yaml`**（`<= 160` 行）：开启 `enable_carried_pass: true`；按 `checkpoint` 事件与对象拓扑生成 `G1..Gn` 门禁序列（无显式 `checkpoint` 时默认按「源头入库与拆解 `G1` -> 核心分析核验 `G2` -> 终稿签批冻结 `G3`」构建），将用户拍板点映射为 `human_signoff_required: true`，终门默认开启 `freeze_on_signoff: true`。
4. **`schema/rules.star`**（`<= 300` 行）：将全部结构化 `correction` 事件编译为标准 `starlark_lite` 约定式钩子函数 `invariant_<object_type>(card)` 与 `gate_<gid>(cards, pkg)`：
   - 对 `section_must` 生成 `check("<标题>" in card.body, msg="...", blame=[card.id])`；
   - 对 `forbid_pattern` 生成 `check(not matches(card.body, FORBID_RE), msg="...", blame=[card.id])`；
   - 对 `required_field` 与条件必填生成字段非空及长度下限断言；
   - 编译完成后立即调用微内核 `compile_and_check_starlark` 执行 AST 白名单与三色 DFS 无环静态验证。
5. **手册与路书生成**：自动渲染 `DOMAIN.md`、`AGENTS.md`、各门禁 `rubrics/g*.md`（`<= 40` 行）、主业务创作 `skills/<alias>-playbook/SKILL.md`（`<= 50` 行）及沉淀全部伴游纠偏对照表的 `usecases/UC-01-companion-playbook.md`，逐一经 `md_style.py` 归一化与 Tier 1 校验后注入 `runtime/` 封存微内核。

### 4.3 存量域增量支线伴游演进（`synthesize --evolve`）

当目标域已存在就绪沙盘 `30-sandbox/XX` 或已在工作区上线时，用户可开启新一集伴游（如 `--episode EP-02 --branch fast_track`）带跑新增业务变体，随后执行 `forge companion synthesize --target <Domain> --evolve`：

1. **保留存量契约兼容基线**：以最新就绪沙盘（无沙盘时读取工作区在线域目录）为基准拷贝至新沙盘 `30-sandbox/<Next>/domain_pkg`，不破坏存量对象名、分区路径与既有必填字段（保障存量数据卷 `100%` 向前兼容）。
2. **增量合并新支线能力**：
   - 将新伴游集出现的输入模态合并入 `DOMAIN.md` `uses_packs`；
   - 将新增业务属性作为 `optional` 字段合入对应对象白名单；
   - 将新捕获的 `correction` 断言函数或检查项追加合并入 `schema/rules.star`（守住 `<= 300` 行上限）、对应门禁 `rubrics/*.md`（守住 `<= 40` 行上限）与 `usecases/UC-91-companion-branch.md`；
   - 在造域工程卷新增收敛讨论卡并更新 `20-mof` 的 `active_sandbox` 指向新沙盘。

## 5. 黄金样本契约重放（Golden Replay）与 CLI 调用契约

### 5.1 黄金样本正反例双重试车核验

`companion synthesize` 在 `30-sandbox/<XX>/trial_data/golden_replay/golden-manifest.json` 落盘两类实测载荷：
1. **`positive_batch`**（黄金正例卡片集）：直接采用伴游期间用户真实签收的 `artifact` 标题、结构化字段、章节正文与上下游引用关系组装的 `$alias` 批处理卡片集；
2. **`negative_probes`**（纠偏反例探针集）：针对每条编译进 `schema/rules.star` 的 `correction` 硬约束，自动构造一条故意违反该约束的反例卡片载荷（如剥离必含章节 `## ...` 或注入禁用占位词）及期望拦截阶段。

当对该沙盘执行 `forge trial --target <Domain>` 时，除标准三项微内核工况外，试车引擎自动检测到 `golden-manifest.json` 并在独立测试作用域 `${SCOPE_PREFIX}-GOLDEN` 执行黄金重放核验：
- **正例必过**：`positive_batch` 经新域封存微内核 `put --batch` 落盘与各阶段门禁硬规则检查须 `100%` 通过（`rc == 0`）；
- **反例必拦**：每条 `negative_probes` 提交至 `put` 时须被新域微内核当场拦截拒绝（`rc != 0` 且不产生脏卡）。正反例任一失守均判定 `certified: false`，确保编译出的新域真正忠实复现了用户在伴游中的调教标准。

### 5.2 `forge companion` 标准 CLI 命令契约

`forge companion` 同时兼容位置子命令（`forge companion <subcmd> ...`）与显式标志（`forge companion --mode <subcmd> ...`）：

```sh
# 1. 开启伴游集（自动初始化 90-system/companion/episodes/EP-01 与 wb-companion-EP-01 工作台）
./gewu.command forge companion start --target GewuAudit --alias audit --title "采购合规审计域" \
  --episode EP-01 --branch standard --episode-title "大额设备采购合同合规审计"

# 2. 实操过程中记录输入模态、步骤、停顿拍板点、用户纠偏与签收黄金交付物（亦支持 --batch -）
./gewu.command forge companion record --target GewuAudit --kind input \
  --modalities pdf,xlsx --summary "投喂设备采购主合同 PDF 与分项报价表"

./gewu.command forge companion record --target GewuAudit --kind correction \
  --stage "风险条款审查" --object-hint "audit_finding" --rule-kind section_must \
  --must-contain "## 整改底线" --forbid-words "待定,TBD" \
  --fields "risk_level,mitigation_owner" \
  --summary "每张审计发现卡必须包含整改底线章节、风险等级与责任人，严禁出现待定占位词"

./gewu.command forge companion record --target GewuAudit --kind checkpoint \
  --stage "审计复核门" --signoff --summary "审计发现汇总后须经负责人复核确认再生成终稿报告"

./gewu.command forge companion record --target GewuAudit --kind artifact \
  --stage "审计终稿" --object-hint "audit_report" --role package --accepted \
  --title "设备采购合规审计报告" --fields "audit_verdict" --body-file - <<'EOF'
## 审计结论摘要

本次设备采购主合同整体合规，检出 1 项付款节点条款需补充履约保函约束，详见 [[FND-0001#S0001]]。

## 整改跟踪矩阵

| 事项编号 | 风险等级 | 整改底线与验收标准 |
| :--- | :--- | :--- |
| C-01 | high | 签约前补齐银行履约保函条款 |
EOF

# 3. 查看伴游推断状态与待拍板的 A..E 消歧选择题（兼容 --mount-mode ro 只读检视）
./gewu.command forge companion status --target GewuAudit

# 4. 按需回答 A..E 消歧单选题（无需手改任何 YAML 或长篇设计文档）
./gewu.command forge companion answer --target GewuAudit --question-id Q-01 --choice A

# 5. 一键凝结编译声明式业务域沙盘 + 黄金重放集，并可直接联动全量试车认证
./gewu.command forge companion synthesize --target GewuAudit --allow-pending --trial full
```
