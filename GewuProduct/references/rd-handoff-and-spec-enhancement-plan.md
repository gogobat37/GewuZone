# GewuProduct 研发交接完备性补强与认知分治治理完整方案

> [!abstract] 面向人类研发团队与 AI Coding Agent 双重消费场景，在不改动封存微内核（`runtime/kernel/`）的前提下，将「三层认知权限分治、受控门禁单层回跳、精准影响锥增量重审、三道防雪崩隔离坝与跨门防死循环熔断」嵌入 `G01` 至 `G13` 生命周期，并系统补齐自包含交接归档包、可执行数据契约、前端工程映射矩阵、双域 `DLV` 结构化协同协议与 `G13b` 脱敏盲测验收闭环。

## 1. 现状诊断、核心矛盾与演进边界

### 1.1 现行体系基线与三类核心短板

`GewuProduct` 现行架构通过 `G01` 至 `G13` 门禁、`G03-slices/` 切片行定位溯源、`release/<pack>/manifest.json` 同版冻结锁、`hidden_from_export: true` 隐藏验收集隔离以及 `GewuTicket` `DLV` 派单机制，已经解决了「产品意图留痕」与「防篡改审计基线」问题。但在复杂需求迭代、「跨团队零追问研发交付」与「AI Coding Agent 直接消费 `SPEC` 写代码」场景下，暴露出三类结构性短板：

1. **认知状态与执行权限未隔离**：现行 `schema/rules.star` 仅通过 `placeholder_regex` 拦截「待补充」类显式占位词，无法识别 Agent 为了让文档通顺过门而将「无原文依据的不可逆猜测」包装成既定事实写入 `REQ`、`PG` 或 `DAT` 正文，导致草稿期猜测静默流入研发冻结基线。
2. **门禁回修易触发切片移位雪崩与多跳死循环**：当推进至 `G08–G11`–`G13`（建模、原型走查或研发反馈）获得新信息需修正上游文档时，现行规范倾向于新建 `PRD` 下线旧卡，且 `packs/source-slice/scripts/slice_build.py` 采用顺序重排 `S0001..SN` 赋号，前部局部增删会导致后部未改动切片编号集体顺延错位、引发全盘重审雪崩；同时缺少「单层回跳锁」与「跨门回跳预算」，多层嵌套跳转极易在回到主干时因上下游审阅口径拉扯陷入乒乓死循环。
3. **交付包工程完备性与验收闭环不足**：
   - **物理未自包含**：`packs/bundle-export/scripts/bundle_export.py` 导出的 `handoff-bundle.json` 仅记录伴生文件相对路径与哈希指针，扫描时跳过了 `G03-slices/` 与 `G04-figures/`，而卡片正文按铁律仅保留切片双链（如 `PRD-xxxx#S0001`），脱离原数据卷后研发看不到需求原文切片、配图图解、交互原型与 `DESIGN.md`。
   - **缺少机器可执行契约与工程边界**：`DAT.contract_schema_sha256`、`THM.tokens_file` 等预留字段尚未激活挂载，缺少 JSON Schema / OpenAPI 片段、全局路由权限锚点矩阵、非功能工程约束与基于 `SPEC.baseline_pack` 的增量 Diff。
   - **交接状态流转与盲测链路断层**：`cmd_bundle` 未拦截未冻结规格包裸导；`G13a` 缺少冻结 `SPEC` 基线防篡改保护下 `confirmed` `REQ`（绑定 `ticket_id`）与 `GewuTicket` `dlv_ticket` 的结构化指纹绑定及退回解冻联动；`G13b` 整份隐藏 `acceptance.json` 后缺少脱敏盲测输入卷与容错断言机制。

### 1.2 演进架构红线（零微内核改动原则）

本方案全部改造均收敛在业务域开放资产与共享无状态技能包层，**严禁触碰任何封存的 `runtime/kernel/` 微内核源码**：

- **规则与量规层**：`GewuProduct/rules/*.md`、`GewuProduct/rubrics/*.md`、`GewuProduct/references/*.md`。
- **词典与算子层**：`GewuProduct/schema/{meta.yaml,lifecycle.yaml,rules.star}`、`GewuTicket/schema/meta.yaml`。
- **无状态工具与共享技能包层**：`packs/source-slice/scripts/{slice_build.py,slice_query.py}`、`packs/bundle-export/scripts/{bundle_export.py,tour_player.py}`、`GewuProduct/tools/fixture_check.py`、`GewuProduct/hooks/check_acceptance_receipt.py`、`GewuProduct/skills/{product-playbook,product-handoff}/SKILL.md`。

## 2. 统一入口、原位状态机共创与三层认知权限分治（G01–G13 全链路防脑补）

### 2.1 文档与对话统一入口、信息缺口驱动 `STG` 与零 `wb-` 中转原位迭代

1. **媒介无关统一入口**（`G01 -> G03 -> G07`）：不论用户投递文档、对话口述需求，还是「极简需求文档/口述 + 大量过往产品设计与规范 `REF`」，还是「对话直接给出完整需求与产品逻辑」，一律先在 `G01`–`G03` 将原始材料归拢至 `G02-source/` 完成语义切片，随后**统一沿 `G03 -> G05 (STG) -> G06 (SCN) -> G07 (REQ)` 主干推进**。真正的差异不在输入媒介，而在**信息量与信息缺口谱系**决定了 `STG` 阶段的表述方向、维度与内容（完备低缺口型聚焦边界防呆与术语；极简需求+富 `REF` 型聚焦存量规范继承映射、新旧冲突 A/B/C 裁决与差量缺口；目标初探高缺口型聚焦问题域框定与分期边界）。
2. **直接落入正式目录依托六态/七态同构状态机原位迭代**：发现层三卡 `STG`/`SCN`/`REQ` 统一具备 `[pending, in_review, confirmed, revising, offline, retired]` 六态状态机（`REQ` 排期分诊由 `decision` 承载），建模层四卡 `CMP`/`PG`/`DAT`/`PT` 统一具备 `[pending, in_review, confirmed, revising, frozen, offline, retired]` 七态状态机，因此**无需在 `wb-` 临时或工作台目录讨论后再搬运**——一律直接通过 `put` 落入正式目录，在 `pending`/`revising` 态随每轮对话原位修正，提审置 `in_review` 单次盲审通过后无损切 `confirmed`（定案后改文必先切 `revising`）。

### 2.2 三层权限隔离模型

将产品规格生成中的「严格循证」与「空白补全」按风险层级拆入独立权限笼子，禁止在同一写作动作中混同处理：

| 权限层级 | 覆盖业务对象与章节范围 | 允许的 Agent 行为准则 | 缺依据或冲突时的强制动作 |
| :--- | :--- | :--- | :--- |
| **硬约束层**（零容忍脑补） | 安全与合规红线、角色鉴权与数据隔离（RBAC）、计费与账务精度、核心状态机不变量、已上线接口兼容契约、活跃 `REF` 约束 | 仅允许严格转译 `PRD` / `REF` 切片（`#Sxxxx:Lxx-Lyy`）或已归档的 `DEC-*.md` 拍板记录 | 立即标记 `[待定：Q号]` 并写入正式卡片 `open_questions` 阻塞，严禁为行文通顺自行编造规则 |
| **冲突裁决层**（禁静默覆盖） | 多份来源文档口径打架、新诉求冲击存量冻结 `SPEC` 或既有 `REF`、同义业务术语或字段类型定义不一致、需求优先级边界模糊 | 提取冲突双方切片证据、评估受影响卡片范围，向人类列出 2 至 3 个明文 `A` / `B` / `C` 备选项与后果（禁弹窗） | 禁止主 Agent 私自二选一写死正文；须经人类确认并调用 `put --resolve-question` 落盘后方可收口 |
| **缺口补全层**（受控显式推演） | 空态与加载态交互细节、常规表单校验提示文案、非阻塞列表默认排序与分页参数、演示样例与补充边界验收用例 | 允许基于设计系统规范（9 节 `DESIGN.md`）与行业常规实践先行补齐，但必须与已确认事实强隔离 | 在补全句末显式标注 `[推断：依据与默认假设]`，允许带标推进草稿，但须在 `G13` 冻结前完成转正或去噪 |

### 2.3 三态认知标记与「可逆补全 vs 不可逆假设」二分法

在处于 `pending` / `revising` / `in_review` 讨论与提审态的正式业务卡片中，统一采用三态标记区分事实成熟度：

1. **`[已确认]`**：具备明确 `PRD` / `REF` 切片行定位双链或人类裁决依据的确定性需求与规格；定稿后可保留纯净确定性陈述与段末切片双链。
2. **`[推断：<默认假设与理由>]`**：仅限用于**可逆补全项**（改动成本局限于前端文案、局部 UI 反馈或 Mock 样例，不引发数据库表结构重构、外部接口破坏或权限越界）。
3. **`[待定：<阻塞问题编号>]`**：专用于缺失依据的**不可逆假设项**（一旦猜错将导致权限漏洞、资损、存量数据污染、跨服务契约返工或状态机死锁）。

各核心卡片的字段级策略划分如下：

| 卡片类型 | 零脑补引证区（无依据必标 `[待定]` 阻塞） | 受控可逆补全区（草稿期可标 `[推断]` 先填） |
| :--- | :--- | :--- |
| `STG` / `SCN` | 业务目标边界、触发角色权限、主路径状态跃迁、外部系统依赖 | 常规异常恢复提示语、非核心分支引导交互 |
| `REQ` | 业务验收硬口径、`priority`、`change_kind`、`constraint_ids` 与 `skip_refs` 豁免理由 | 辅助体验细节建议、建议性交互动效 |
| `PG` | `route_path`、`roles` 访问控制、核心业务操作锚点（`anchors`）、关联写操作契约 | 骨架屏/空态/错误态默认文案、常规筛选栏折叠态与默认列宽 |
| `DAT` | 实体主键与外键关系、必填与唯一性约束、金额/时间精度、状态迁移守卫、鉴权与幂等规则 | `development.json` 演示数据值、非关键描述性字段示例 |
| `SPEC` | 交付范围与不做边界、`delivery_mode`、跨包依赖基线（`baseline_pack`）、存量迁移与回滚预案 | 导览演示剧本顺序、内部联调建议排期 |

### 2.4 两段式执行节奏与 G13 冻结前去噪清零

1. **阶段一**（循证诊断与原位状态机收敛，`G01`–`G07`）：
   - `G01`–`G03` 完成文档/对话统一来源入账、配图图解与语义切片；
   - Agent 先输出事实抽取、冲突清单与不可逆缺口，按信息量与缺口谱系直接在正式目录推进 `STG`/`SCN`/`REQ`（`pending/revising -> in_review` 单次盲审 `-> confirmed`）原位迭代，禁止在关键冲突未裁决前无据脑补下游规格；
   - `G07` 独立只读 Subagent 盲审量规（`rubrics/g5-requirements.md`）新增专项核查：逐条比对 `REQ` 承诺与所引切片原文，凡发现**无切片支撑且未打标的不可逆规则**（如私自设定的超时阈值、审批角色、扣费与退费口径），一律判 `revise`。
2. **阶段二**（受控建模与交接前去噪清零，`G08–G11`–`G13`）：
   - `G08–G11`–`G12` 允许在可逆区带 `[推断：...]` 构建页面骨架与原型，便于人类在离线原型导览中直观感知并拍板；
   - **进入 `G13` 冻结与导出研发交接包前执行强制去噪**：所有 `[待定]` 必须 100% 消解清零；所有 `[推断：...]` 必须经人类确认转正（移除推断标签、固化为显式规格条款，必要时沉淀 `DEC-*.md`）或明确剔除。
   - 在 `GewuProduct/schema/rules.star` 增加 `gate_g13` 确定性去噪算子，硬拦截任何残留未决认知标签的卡片进入冻结态：

```python
EPISTEMIC_NOISE_RE = r"\[(?:推断|待定|假设|待确认)(?:[:：][^\]]*)?\]"

def gate_g13(cards, pkg, dicts):
    targets = [pkg] + list(pkg.members) + list(pkg.by_type.requirement)
    for c in targets:
        check(
            not matches(c.body, EPISTEMIC_NOISE_RE),
            "G13 冻结去噪拦截：卡片 " + c.id + " 正文仍残留未收口的 [推断]/[待定]/[待确认] 标签，须在交接研发前转正或清零",
            blame=[c.id],
        )
```

## 3. 受控门禁回跳、精准影响锥重审、防雪崩与防死循环机制

### 3.1 主干书签锚定与「一次触底、顺流拉链归位」回跳协议

为兼顾「主干道 `G01 -> G13` 清晰顺畅」与「允许 Agent 携带下游新发现的信息回修前序文档」，采用**主干锚定与单层有界回修事务**（Bounded Backjump）机制：

```mermaid
flowchart TD
    TRUNK["主干推进驻留点 G_origin (如 G12 原型复测或 G13 交接预检)"] -->|"发现新业务信息或边界冲突"| TRIAGE["Step 1 只读影响锥预演：定位最上游根卡片与唯一最低目标门 G_target"]
    TRIAGE -->|"波及率超 30% 或跨冻结 SPEC"| HALT_ASK["在 shadow-rw 预演并写入共创文档请人类确认爆炸半径"]
    HALT_ASK --> BOOKMARK
    TRIAGE -->|"波及可控且回跳预算未超限"| BOOKMARK["Step 2 登记主干书签 (锁定 G_origin、G_target、影响锥写围栏与回跳计数)"]
    BOOKMARK --> PATCH["Step 3 一步触底局部修订根卡 (put --replace-section + 切片号稳定继承)"]
    PATCH --> CONE["Step 4 提取直接脏下游 (query --stale-only) 执行语义二分分流"]
    CONE -->|"本卡业务语义需同步调整"| EDIT_DOWN["局部修订下游正文并纳入 focused 增量盲审队列"]
    CONE -->|"仅上游哈希变化但本卡承诺不变"| DAMP["执行 put --touch-fresh 刷新快照阻尼截断 (本卡正文哈希不变，下游零传染)"]
    CONE -->|"未引用改动锚点的无关卡片"| SKIP["微内核自动保持 FRESH 与 carried_pass (零修改、零重审)"]
    EDIT_DOWN & DAMP & SKIP --> ZIPPER["Step 5 按 G_target 至 G_origin 单向顺流增量过门 (禁止途中嵌套二跳)"]
    ZIPPER -->|"单卡跨门往返满 2 次或回跳超 2 次"| BREAKER["触发防死循环熔断：挂入正式卡片 open_questions 或 DEC 工单交人类裁决"]
    ZIPPER -->|"stale 清零且顺流通过 G_origin"| RESUME["注销回修书签，无缝恢复主干向下一门禁推进"]
```

核心执行规程如下：

1. **主干唯一与书签留痕**：产品主干始终保持 `G01 -> G02 -> G03 -> G04 -> G05 -> G06 -> G07 -> G08 -> G09 -> G10 -> G11 -> G12 -> G13` 单向主线。当在 `G_origin`（例如 `G12` 原型实测发现缺失某个异常退回状态，需同步补入 `SCN`、`REQ` 与 `DAT`）触发回修时，通过 `put --trace "backjump[1/2]: G12->G06 | roots=SCN-xxxx"` 在 `devlog.jsonl` 登记主干回归书签 `origin_gate=G12` 与唯一目标起点 `target_gate=G06`。
2. **一步触底、顺流拉链归位**：回跳前一次性算出本次新信息波及的**最上游门禁 `G_target`**，一步跳到位完成根卡片局部修订，随后严格沿着 `G_target -> G_{target+1} -> ... -> G_origin` 拓扑正序像拉拉链一样逐门做增量收敛，抵达 `G_origin` 后立即闭合本次旁路回修，主干继续向前。

### 3.2 精准确定受影响下游：受影响项聚焦重审、无关项零打扰

依托微内核现有 16 位局部快照原语与共享技能包只读图谱能力，实现毫秒级精准定界：

1. **只读影响锥预演**（`slice_query.py impact`）：在 `packs/source-slice/scripts/slice_query.py` 新增纯只读 `impact --ids <CardOrSliceIDs>` 子命令，结合 `query --with-graph` 反向遍历 `upstream_ids`、`constraint_ids` 与 `source_citations`，在真正动刀前精确输出三张清单：
   - **一阶直接命中集**：直接引用了拟修改切片（如 `PRD-xxxx#S0008`）或根卡片的下游卡片；
   - **传递潜在波及锥**：一阶卡片若发生正文变更可能传导到的 `PG`、`DAT`、`PT`、`SPEC` 闭包；
   - **绝对隔离免审集**：未落入影响锥的全部其余卡片（保证 0 触碰、0 重审）。
2. **聚焦盲审与 `carried_pass` 免审继承**：回修顺流过门时，一律调用 `./gewu.command product gate --scope "<产品名>" --id <Gx> [--package <SPEC>] --mode review-pack --focused`。微内核开启 `enable_carried_pass: true`，所有未修改且上游快照匹配的卡片自动标记为历史通过继承（`carried_pass`），**独立只读 Subagent 仅审阅本次发生实质变更或仍处 `STALE_UPSTREAM` 的少量卡片**，彻底避免无关下游陪审与审阅标准漂移。

### 3.3 3 道防雪崩隔离坝（阻断牵一发而动全身）

针对引发大面积连锁变动的 3 个工程根源，设置硬隔离坝：

| 雪崩诱因 | 传统做法导致的连锁后果 | 防雪崩隔离坝机制 |
| :--- | :--- | :--- |
| **整卡换版与切片顺序重排** | 局部补充需求时若新建 `PRD-new` 下线 `PRD-old`，或重跑 `slice_build.py` 导致插入点之后的未改章节从 `S0003..S0050` 顺延变为 `S0004..S0051`，全库所有下游卡片快照瞬间集体失效 | **隔离坝 1：原地局部修订 + 切片号稳定继承**。局部补充信息一律对原卡用 `put --replace-section` / `--replace-span` 原地更新（仅整篇推翻重构才换新 `PRD` 卡）；在 `slice_build.py build` 增加 `--preserve-ids` 模式，读取旧 `G03-slices/<ID>/index.json` 按段落 `sha16` 与标题路径保持未改切片的原 `Sxxxx` 编号与指纹 100% 不变，新增章节从历史最大号之后追加分配新号，已删切片留墓碑号不复用；正文段末优先采用稳定切片双链 `[[PRD-xxxx-S0008]]`，避免行号微调牵连下游正文哈希 |
| **无感变更的哈希级联传染** | 上游 `SCN-0003` 仅补充了分支 B，只负责分支 A 的下游 `REQ-0001` 虽被标为 `STALE_UPSTREAM` 但业务正文根本无需改动；若 Agent 机械改写 `REQ-0001` 正文，会继续把脏状态传染给 `PG`、`DAT`、`PT`、`SPEC` | **隔离坝 2：`--touch-fresh` 语义阻尼截断**。对 `query --stale-only` 检出的直接下游先做语义核对：若本卡契约与承诺无需任何文字修改，**严禁改写本卡正文**，直接执行 `./gewu.command product put --id <ID> --touch-fresh --trace "核实上游局部修订不影响本卡契约"` 仅刷新 `upstream_snapshots`。因本卡 `body_sha256` 纹丝不动，传导链在此节点当场归零截断，更下游的 `PG`、`DAT`、`PT`、`SPEC` 保持全绿免审 |
| **过度扇出引用与大爆炸直写** | 建卡时习惯把全局策略或整组场景全塞进每张下游卡的 `upstream_ids`，导致一处微调扇出命中几十张卡 | **隔离坝 3：最小因果扇出 + `shadow-rw` 爆炸阈值熔断**。每张卡的 `upstream_ids` 仅允许绑定直接承接的最小切片或单卡（`SPEC` 正文禁手写动态成员清单）；若 `impact` 预演显示单次回修波及活跃卡片超过 `30%` 或触及其他已冻结 `SPEC` 包，强制先在 `--mount-mode shadow-rw` 影子沙箱预演并在共创文档向人类确认后再合入主卷 |

### 3.4 4 条防多层跳转与防死循环硬铁律

为彻底杜绝 Agent 在多个门禁之间反复横跳、回到主干时引发无限死循环，执行以下 4 条硬约束：

1. **单层回跳锁**（最大嵌套深度 `= 1`，严禁跳中跳）：同一时刻全作用域最多只允许存在 **1 个活跃回修事务**。回跳前必须一次性合并定位最上游目标门 `G_target`（例如需同改 `STG` 与 `REQ` 时直接一步跳至 `G05`，禁止 `G12 -> G07 -> G05` 阶梯倒退）；在顺流拉链回到 `G_origin` 注销本次回修前，**硬性禁止在回修途中再次向更上游门禁发起嵌套跳转**。若途中确实暴露出更早期的未知矛盾，先记入当前工作台问题单，待本轮收敛或直接触发人类裁决。
2. **影响锥写围栏**（Impact-Cone Write Fence，严禁搭便车改卡）：处于回修态时，Agent 的 `put` 写范围严格锁定在本次预演确定的「触发根卡片 + 拓扑可达影响锥闭包」之内，**严禁顺手润色无关卡片措辞、顺手扩写计划外新功能或重构未受影响页面**，切断“修 A 改脏 B、回主干审 B 又跳回去修 C”的自激振荡源。
3. **跨门回跳预算与同卡乒乓熔断**（Cross-Gate Budget `<= 2`）：在微内核单门内 `max_rounds_before_escalate: 3` 的基础上，增加**跨门禁循环熔断阈值**：
   - 同一主干驻留门（如同一 `SPEC` 在 `G12` 或 `G13`）累计发起跨门回跳不得超过 **`2` 次**；
   - 同一张业务卡片在跨门回跳中被累计修订达到 **`2` 次**（典型征兆为下游 `G12` 审阅要求按口径 X 修改，跳回上游改完过 `G07` 后回到 `G12` 又被要求改回口径 Y）。
   - 一旦触及上述任一阈值，**禁止发起第 3 次回跳**，Agent 必须立即停手熔断，将上下游冲突写入目标正式卡片 `open_questions` 并向人类输出明文 `A` / `B` / `C` 选择题（或开立 `GewuTicket` `DEC` 裁决单），由人类一锤定音（沉淀 `DEC-*.md`）打破循环。
4. **单调归位准入校验**（Monotonic Return Check）：顺流回到主干锚点 `G_origin` 时，必须核验当前范围 `query --stale-only` 返回 `0` 张脏卡且无新增未决 `open_questions`（`G07`–`G13` 均为 `question_policy: "H"` 当门必清），禁止带着悬空脏卡或延期假设假装回到主干。

## 4. 面向研发与 Coding Agent 的 `SPEC` 交付包完备性升级

### 4.1 升级一：物理自包含离线交接归档（`handoff-archive`）

改造 `packs/bundle-export/scripts/bundle_export.py` 的 `cmd_bundle`，消除跨目录指针悬空与未冻结裸导隐患：

1. **默认强制核验冻结基线**：`cmd_bundle` 必须校验 `G13-spec/<SPEC>/release/<pack>/manifest.json` 存在且 `SPEC.status in ("frozen", "handed_off")`，逐一复核包内卡片与伴生制品的 16 位哈希；若未冻结，默认抛 `E_PACKAGE_NOT_FROZEN` 拒绝导出（仅在显式传入 `--allow-unfrozen-preview` 时生成带 `DRAFT-PREVIEW` 水印的预览包，且禁止用于 `DLV` 派单）。
2. **输出真正自包含的离线交接目录与 `.zip` 归档**：在 `60-exports/<SPEC>-handoff-<pack_digest>/`（及同名 `.zip`）中打包完整物理实体，保证研发或 Coding Agent 拿到单个压缩包即可离线拥有全部上下文：

```text
60-exports/<SPEC-ID>-handoff-<pack_digest>/
├── handoff-manifest.json          # 含 pack_digest、bundle_sha16、全量文件哈希表与成员拓扑
├── README-HANDOFF.md              # 研发开工总览：范围、变更 Diff、路由锚点矩阵、工程检查单
├── spec-full.md                   # 完整串联版研发规格书（含 SPEC + THM + CMP + PG + DAT + REQ/SCN）
├── spec-full.html                 # 支持表格与离线图表的可打印 A4 规格书
├── acceptance-inputs.json         # G13b 脱敏盲测输入卷（仅含 case.id 与 input，严格剥离 expected）
├── contracts/
│   ├── route-role-anchor-matrix.json  # 路由 × 角色 × 页面锚点 × 组件 × 数据契约机器映射表
│   ├── error-codes.json               # 汇总错误码、触发条件与前端提示文案字典
│   └── schemas/
│       └── <DAT-ID>.schema.json       # 可执行 JSON Schema / OpenAPI 数据与接口契约
├── fixtures/
│   └── <DAT-ID>.development.json      # 开发与联调正向/反向样例集（绝不含 acceptance.json）
├── design/
│   ├── <THM-ID>-DESIGN.md             # 9 节视觉设计规范原件
│   └── tokens.css                     # 自动派生或挂载的 CSS Variables 主题变量文件
├── prototypes/
│   ├── <PT-ID>-prototype.html         # 通过双视口 CSP 复测的离线交互原型
│   ├── <PT-ID>-scenarios.json         # Playwright 交互操作与断言剧本
│   └── <SPEC-ID>-tour.html            # 内嵌离线卡片正文抽屉的四视角聚光灯导览
└── evidence-slices/
    ├── <PRD-or-REF>-Sxxxx.md          # 仅抽取本包卡片实际引用的原文切片（最小完备证据集）
    └── FIG-xxxx.md                    # 本包关联的配图结构化图解（含对应 S10-system/assets 图片副本）
```

### 4.2 升级二：可执行数据与接口契约（激活 `DAT.contract_schema`）

仅靠 Markdown 字段表格和几条 `development.json` 样例，不足以支撑前后端零歧义联调与 Coding Agent 自动生成 DTO / 表结构 / 校验器。在 `GewuProduct/schema/meta.yaml` 的 `data_rule` 对象下激活已预留的 `contract_schema_sha256` 字段，新增 `contract_schema` 伴生槽位：

```yaml
  data_rule:
    attachments:
      contract_schema:
        path: "S10-system/fixtures/{id}/schema.json"
        kind: "file"
        format: "json"
        allowed_exts: [".json"]
        sha_field: "contract_schema_sha256"
      dev_fixture:
        path: "S10-system/fixtures/{id}/development.json"
        kind: "file"
        format: "json"
        allowed_exts: [".json"]
        sha_field: "fixture_revision"
      acc_fixture:
        path: "S10-system/fixtures/{id}/acceptance.json"
        kind: "file"
        format: "json"
        allowed_exts: [".json"]
        hidden_from_export: true
```

配套增强 `GewuProduct/tools/fixture_check.py` 与 `DAT` 正文规范：

- **结构与样例一致性硬校验**：当 `DAT`（尤其是 `contract`、`entity`、`rule` 类型）提供 `schema.json` 时，`fixture_check.py validate` 自动校验 `development.json` 与 `acceptance.json` 中每条 `case.input` 和 `case.expected` 均符合 `schema.json` 定义的字段类型、必填项、枚举值集与数值区间。
- **接口与状态契约四要素**：每张接口/规则类 `DAT` 明确声明请求入参 Schema、响应出参 Schema（含分页/排序标准信封）、状态迁移前置条件与副作用、以及结构化错误码映射（`error_code`、HTTP/业务状态码、用户可见提示文案、是否允许客户端自动重试）。

### 4.3 升级三：前端工程映射矩阵与 Design Tokens 派生

1. **激活 `THM` 代码级 Token 产物**：在 `THM` 支持挂载或由脚本从 9 节 `DESIGN.md` 的 `#RRGGBB` 语义色表与字阶排版表中自动提取 `tokens.css`（CSS Custom Properties）与 `tokens.json`，随交接包落入 `design/` 目录，免去前端手抄色号与间距。
2. **自动编译「路由 × 角色 × DOM 锚点 × 组件 × 数据契约」全景矩阵**：由 `bundle_export.py` 解析包内所有 `PG`（`surface_kind`、`route_path`、`roles`、`anchors`、`slots`、`uses_components`、`uses_data`）、`CMP` 与 `DAT`，自动在 `README-HANDOFF.md` 与 `contracts/route-role-anchor-matrix.json` 生成全景映射表，让前端路由守卫、自动化测试选择器（`#anchor`）与后端接口权限一一对齐。

### 4.4 升级四：工程非功能边界章节与基于 `baseline_pack` 的增量 Diff

1. **`SPEC` 与 `PG`/`DAT` 固化工程交接必选核对表**（不适用项须显式写 `N/A：原因`，禁止留空）：
   - **权限与数据隔离**：页面级准入角色、按钮/动作级权限点、多租户或组织行级数据过滤条件；
   - **并发、幂等与事务边界**：重复提交防重键（Idempotency Key）、并发写冲突策略（乐观锁版本号或状态条件更新）、外部调用超时重试与失败补偿；
   - **性能、可观测性与上线控制**：核心查询/接口响应阈值与数据量级预估、关键业务埋点事件名与属性、特性灰度开关（Feature Flag）、存量历史数据迁移脚本要求及回滚预案。
2. **基于 `SPEC.baseline_pack` 的自动化版本 Diff**：当 `SPEC` 填写了上一版冻结摘要 `baseline_pack`（或包含 `change_kind` 为 `modify` / `deprecate` 的 `REQ`）时，`bundle_export.py` 自动对比新旧两版 `manifest.json` 及卡片快照，在交接包头部输出 `CHANGELOG`：
   - 新增、修改、下线或废弃的 `REQ`、`PG`、`DAT`、`CMP` 清单；
   - `PG.anchors` 新增/移除的 DOM 锚点及 `PG.roles` 权限变更；
   - `DAT` 的 `schema.json` 字段增删改与 `fixture_revision` 变更明细。

### 4.5 升级五：`spec-doc` 三视角完整串联与导览离线抽屉修复

1. **修复 `cmd_spec_doc` 单层截断问题**：
   - `scenario` 视角按 `SPEC 范围总览 -> THM/CMP 公共基线 -> 每个 SCN -> 关联 REQ -> 承接 PG/DAT（含开发样例摘要）` 树状展开；
   - `requirement` 视角按 `SPEC 范围总览 -> 每条 REQ -> 上游 SCN 背景 -> 承接 PG 锚点规格与 DAT 字段/反例表` 展开；
   - `page` 视角按 `SPEC 范围总览 -> THM 设计 Token -> 每张 PG -> 复用 CMP 与绑定 DAT -> 覆盖的 REQ/SCN 验收点` 展开。
2. **修复 `_md_to_html` 表格与图表塌缩**：在 `bundle_export.py` 的 `_md_to_html` 中补齐 GFM Markdown 表格（`<table><thead><tbody>`）、行内代码/加粗/列表嵌套以及代码块样式解析，确保 `DAT` 字段定义表与拒绝反例表在可打印 A4 HTML 中清晰成表。
3. **移除 `tour_player.py` 对宿主机 Obsidian 的硬依赖**：在离线导览单文件 HTML 的 `__DOCS_JSON__` / `__CARDS_JSON__` 中一并内嵌关联 `REQ`、`SCN`、`PG`、`DAT` 的脱敏卡片正文，点击步骤浮卡上的卡片徽标时默认在导览页右侧滑出**内置离线规格抽屉**，将 `obsidian://open?...` 降级为抽屉右上角的可选辅助按钮。

## 5. 双域交接协同（G13a）与黑盒盲测验收（G13b）闭环流程

### 5.1 端到端冻结、派单、退回改版与盲测结单拓扑

```mermaid
flowchart TD
    G12["G12 原型双视口复测与 DAT 双套样例校验通过"] --> DENOISE["G13 前置去噪核验：零推断标签、零未决疑问、零过期上游"]
    DENOISE --> G8REV["G13 独立只读 Subagent 聚焦盲审与人类签批冻结"]
    G8REV --> BUNDLE["bundle_export.py 校验冻结锁并导出自包含交接包与脱敏盲测输入卷"]
    BUNDLE --> DLV["GewuTicket 开立结构化 DLV 工单并锁定 pack_digest 与 archive_sha16"]
    DLV --> HANDOFF["保持已冻结 SPEC 基线零篡改与 REQ confirmed 态，包内 REQ 绑定 ticket_id"]
    HANDOFF --> RD["研发团队或 Coding Agent 消费自包含交接包编码与自测"]
    RD -->|"发现需求口径冲突或规格缺漏"| RET["DLV 置为 returned 并写明冲突条款"]
    RET --> REOPEN["人类授权 G13 reopen-revision 解冻恢复 confirmed，改文切 revising 开启单层回修"]
    REOPEN --> G12
    RD -->|"研发交付并运行脱敏盲测输入卷提交实测输出"| VERIFY["G13b fixture_check.py 弹性断言比对隐藏 acceptance.json 并核验原型剧本"]
    VERIFY -->|"存在用例失败或哈希漂移"| RD
    VERIFY -->|"全部通过产出签名回执"| CLOSE["REQ 挂载 acceptance_receipt 回执且 DLV 审阅结单"]
```

### 5.2 G13a 双域结构化交接协议（`GewuProduct` × `GewuTicket`）

1. **扩展 `GewuTicket` `dlv_ticket` 跨域交接字段**：在 `GewuTicket/schema/meta.yaml` 的 `dlv_ticket` 白名单中增补跨域溯源与防篡改字段（保持同域交付单非空 `member_ids` 不变式，同时允许声明 `source_domain` 的跨域研发交接包传 `member_ids=[]`）：
   - `source_domain`（如 `"GewuProduct"`）、`source_scope`（如 `"PROD-xxxx"`）；
   - `package_id`（如 `"SPEC-xxxx"`）、`pack_digest`（16 位 G13 冻结摘要）、`bundle_sha16`（16 位交接清单摘要）、`archive_sha16`（16 位自包含 `.zip` 归档摘要）、`bundle_path`（导出归档逻辑路径）。
2. **标准化原子交接四步动作**（写入 `GewuProduct/skills/product-handoff/SKILL.md`）：
   - 第一步：确认 `G13` 已完成 `human-signoff` 且 `SPEC.status == "frozen"`（冻结 `SPEC` 基线锁定不可变）；
   - 第二步：运行 `bundle_export.py bundle --require-frozen`，获取 `release_pack_digest`、`bundle_sha16` 与 `archive_sha16`；
   - 第三步：在 `GewuTicket` 开立对应 `DLV` 工单（写入上述指纹字段与含全部 `REQ` 的交付验收明细表）；
   - 第四步：保持已冻结 `SPEC` 零篡改与 `REQ` `status=confirmed`，在 `GewuProduct` 批量为包内未锁定的 `REQ` 登记 `ticket_id="DLV-xxxx"`（若退回解冻返修，则在 `SPEC` 登记 `change_ticket` 与 `dev_tasks`）。
3. **差异退回与受控解冻双向守卫**（`returned` 与 `reopen-revision`）：
   - 研发在实现中发现规格冲突或不可逆缺口时，将 `DLV` 置为 `status=returned` 并填写 `return_reason`；
   - 若仅属研发理解偏差，产品侧引用切片与交接包条款在 `DLV` 回复澄清后重新流转；若确属规格缺陷需改卡，人类执行 `gate --id G13 --package <SPEC> --mode reopen-revision --by User --note "<改版原因>"`，在 `SPEC.change_ticket` 记录关联单号，按第 3 章「一次触底、顺流拉链归位」机制做最小影响锥增量重审与 `G13` 重签，产出新 `pack_digest` 后刷新 `DLV` 指纹供研发重新签收（禁止研发基于旧 `bundle_sha16` 强行结单）。

### 5.3 G13b 脱敏盲测输入卷、弹性断言与实装回归

为彻底打通「既不泄露隐藏答案、又能让研发跑出实测结果做自动化核验」的盲测闭环，对 `GewuProduct/tools/fixture_check.py` 与 `hooks/check_acceptance_receipt.py` 做三项升级：

1. **导出脱敏盲测输入卷**（`acceptance-inputs.json`）：
   - 在 `G13` 导出交接包时，由 `fixture_check.py export-inputs`（或 `bundle_export.py` 内置调用）读取 `S10-system/fixtures/<DAT>/acceptance.json`，仅提取每条用例的 `id`、`kind`（可选脱敏为统一待测项）与 `input` 入参，彻底剥离 `expected`、`assertion` 及**任何答案提示字段**，生成 `acceptance-inputs.json` 随交接包发给研发。
   - 研发交付时，用真实业务代码或被测服务跑完 `acceptance-inputs.json` 中的输入，输出 `{ "<case_id>": <actual_output> }` 格式的 `obs.json` 提交验收。
2. **引入分层弹性断言**（替代脆弱的字符串全等匹配）：在 `acceptance.json` 的单条用例中支持可选 `match` 策略（未声明时默认向后兼容精确匹配，但支持全局或单条配置容错）：
   - `mode: "subset"`：仅断言研发输出包含 `expected` 声明的关键业务字段与值，自动忽略研发额外返回的追踪字段；
   - `ignore_keys`：例如 `["timestamp", "created_at", "request_id", "trace_id"]`，比对前递归剔除动态键；
   - `unordered_arrays`：对指定列表路径按集合（忽略元素顺序）比对；
   - `numeric_tolerance`：对金额汇率或统计指标支持例如 `1e-6` 的浮点容差；
   - `schema_check: true`：同时用 `DAT` 的 `schema.json` 校验研发实测返回结构零越界。
3. **支持实装 GUI 锚点与交互剧本回归**（可选增强）：对于 `delivery_mode: prototype` 且研发已提供本地静态构建产物或测试入口的场景，支持复用 `PT` 的 `scenarios.json` 校验核心 `PG.anchors` 在实装界面中未被漏改或破坏，并将剧本复测摘要一并记入 `acceptance_receipt`。

## 6. 分阶段实施路线、涉及文件清单与验收标准

改造按 `P0 -> P1 -> P2` 分三批推进，每批均遵循 `GewuTicket` `SYS` 工单同频纪律（前置登记 `start_commit` 与精确 `write_scope`，人工或授权预审 `pre_review_status=approved` 后施工，跑通回归测试后结单）。

### 6.1 P0 · 防雪崩切片锚点稳定化、自包含导出与盲测闭环（最高优先级）

- **改造范围**（`write_scope`）：
  - `packs/source-slice/scripts/slice_build.py`
  - `packs/source-slice/scripts/slice_query.py`
  - `packs/source-slice/SKILL.md`
  - `packs/bundle-export/scripts/bundle_export.py`
  - `packs/bundle-export/scripts/tour_player.py`
  - `packs/bundle-export/templates/tour-player.html`
  - `packs/bundle-export/SKILL.md`
  - `GewuProduct/tools/fixture_check.py`
  - `GewuProduct/schema/rules.star`
- **核心交付内容**：
  1. `slice_build.py build` 新增 `--preserve-ids` 稳定切片号继承（局部修订原文档时未改章节保留原 `Sxxxx` 编号与 `sha16`，新增节追加发号、已删节留墓碑号，根除顺序移位雪崩）；`slice_query.py` 新增只读 `impact` 影响锥分析子命令；
  2. `bundle_export.py bundle` 默认强制校验 `G13` 冻结 `manifest.json`，支持生成含被引用 `G03-slices/`、`G04-figures/`、`DESIGN.md`、`prototype.html`、`scenarios.json`、`development.json` 与 `route-role-anchor-matrix.json` 的自包含交接目录及 `.zip` 包；
  3. `bundle_export.py spec-doc` 补齐三视角跨层正文串联，修复 `_md_to_html` 对 Markdown 表格与代码块的渲染，`tour_player.py` 内置离线卡片正文抽屉；
  4. `fixture_check.py` 新增 `export-inputs` 脱敏盲测输入卷导出及 `subset` / `ignore_keys` / `unordered_arrays` 弹性断言；
  5. `schema/rules.star` 补充 `G13` 认知标签去噪拦截（禁止残留 `[推断]` / `[待定]` / `[待确认]`）。

### 6.2 P1 · 落地三层认知分治、单层门禁回跳防环规程与双域 `DLV` 契约

- **改造范围**（`write_scope`）：
  - `GewuProduct/rules/evidence-and-intake.md`
  - `GewuProduct/rules/modeling-and-quality.md`
  - `GewuProduct/rules/delivery-and-handoff.md`
  - `GewuProduct/references/interactive-co-design-workflow.md`
  - `GewuProduct/rubrics/{g5-requirements.md,g7-prototype-verify.md,g7-direct-challenge.md,g8-freeze-handoff.md}`
  - `GewuProduct/skills/{product-playbook,product-handoff}/SKILL.md`
  - `GewuTicket/schema/meta.yaml`
- **核心交付内容**：
  1. 将「主干书签锚定、单层回跳锁（`depth=1`）、`--touch-fresh` 语义阻尼截断、影响锥写围栏与跨门回跳 `<= 2` 次防乒乓熔断」正式写入 `product-playbook` 与三份阶段规则（替代原 `delivery-and-handoff.md` 中动辄整篇换新 `PRD` 的易雪崩做法）；
  2. 将「文档与对话统一入口、信息缺口驱动 `STG` 维度、正式目录原生状态机原位迭代（零 `wb-` 中转）、三层权限隔离、三态打标、可逆与不可逆假设二分」写入工作流、建模规则及 `G05`–`G13` 独立盲审量规；
  3. 在 `GewuTicket/schema/meta.yaml` 的 `dlv_ticket` 增补 `source_domain`、`source_scope`、`package_id`、`pack_digest`、`bundle_sha16`、`archive_sha16`、`bundle_path` 字段，固化冻结 `SPEC` 基线保护、`confirmed` `REQ` 绑定 `ticket_id` 及退回解冻联动规程。

### 6.3 P2 · 激活可执行 Schema、Design Tokens 与基线增量 Diff（已完成闭环）

- **改造范围**（`write_scope`）：
  - `GewuProduct/schema/meta.yaml`
  - `GewuProduct/tools/fixture_check.py`
  - `GewuProduct/hooks/check_acceptance_receipt.py`
  - `packs/bundle-export/scripts/{bundle_export.py,handoff_archive.py,handoff_contracts.py}`
  - `packs/bundle-export/SKILL.md`
  - `GewuProduct/{AGENTS.md,rules/modeling-and-quality.md,rules/delivery-and-handoff.md,rubrics/g7-prototype-verify.md,rubrics/g7-direct-challenge.md,rubrics/g8-freeze-handoff.md,skills/product-system/SKILL.md,skills/product-modeling/SKILL.md,skills/product-handoff/SKILL.md}`
- **核心交付内容**：
  1. 在 `GewuProduct/schema/meta.yaml` 正式挂载 `DAT.attachments.contract_schema`（绑定 `contract_schema_sha256`）与 `THM` 的 `tokens_css` / `tokens_json` 伴生槽位（绑定 `tokens_file` 与 `tokens_sha256`，未挂载时从 9 节 `DESIGN.md` 自动派生 `design/tokens.css` 与 `tokens.json`），并在 `fixture_check.py validate --schema`、`acceptance-verify` 与 `check_acceptance_receipt.py` 启用 JSON Schema 一致性校验与盲测回执契约反漂移校验；
  2. 在 `packs/bundle-export` 基于 `SPEC.baseline_pack`（支持 `<pack_digest>`、`<旧SPEC>` 或 `<旧SPEC>:<pack_digest>`）自动对比两版冻结快照（含卡片、路由权限、DOM 锚点、`schema.json` 字段增删与 `fixture_revision`），生成 `CHANGELOG.md` 与 `README-HANDOFF.md`；
  3. 在 `SPEC` / `PG` / `DAT` 原生模板（`body_template`）、规则与盲审量规固化动作级权限隔离、幂等并发、性能埋点、数据迁移与灰度回滚必填核对表。

### 6.4 回归与验收门禁清单

每批次落地后须依次通过以下校验方可结单：

```sh
./gewu.command product tool md_style check GewuProduct/references/rd-handoff-and-spec-enhancement-plan.md
./gewu.command product tool mermaid_lint GewuProduct/references/rd-handoff-and-spec-enhancement-plan.md
./gewu.command forge test --scenario space
./gewu.command space doctor
```

- **L1 工具自检**：新增或修改的 Markdown 规范文档 100% 通过 `md_style.py check` 与 `mermaid_lint.py` 零告警校验；Python 脚本满足无状态沙箱写边界与零宿主机路径泄露。
- **L2 沙盘实测**：
  1. **防雪崩与精准重审实测**：在 `G12` 模拟回跳至 `PRD` 第 2 节插入新段落并跑 `slice_build.py --preserve-ids`，核验第 3 至 N 节原切片 `Sxxxx` 编号与 `sha16` 零变化、无关 `SCN`/`REQ` 零变脏、无感下游经 `--touch-fresh` 阻尼截断后更下游 `PG`/`DAT` 免重审，`review-pack --focused` 仅包含实质改动卡；
  2. **防死循环熔断实测**：模拟同一卡跨门往返修改达 `2` 次或回跳中尝试嵌套二跳，核验守卫触发停手并转入文档明文选择题请人类裁决；
  3. **自包含交付与盲测实测**：核验未冻结导出被阻断、残留 `[推断]` 标签在 `G13` 被拦截、冻结后导出的 `.zip` 脱离原数据卷可独立阅读与运行脱敏盲测输入卷、且隐藏 `acceptance.json` 答案零泄露。
- **L3 空间体检**：`./gewu.command space doctor` 全绿通过，各受管域只读 `runtime/` 固件哈希与 `GewuSpace/packages/registry.json` 完全一致。
