# GewuProduct 统一来源入口、信息缺口驱动 STG 与六态/七态同构状态机原位共创规程

> [!abstract] 彻底统一「提供文档」与「对话交互」两条入口：所有原始输入（不论是详尽文档、极简文档配大量历史参考规范，还是简短对话、完整产品逻辑对话）均先在 `G01`–`G04` 归拢为可切片引用的 `PRD`/`REF` 来源卡片，随后统一走 `G03/G04 -> G05 (STG) -> G06 (SCN) -> G07 (REQ)` 主干道。核心差异不在输入媒介，而在**信息量与信息缺口谱系**决定了 `STG` 阶段的表述方向与维度；且发现层三卡（`STG`/`SCN`/`REQ`）统一采用 6 态状态机 `[pending, in_review, confirmed, revising, offline, retired]`，建模与原型四卡（`CMP`/`PG`/`DAT`/`PT`）统一采用 7 态状态机 `[pending, in_review, confirmed, revising, frozen, offline, retired]`，直接写入正式目录原位修正、提审 `in_review` 单次盲审无损切 `confirmed`（改前必进 `revising`），**无需在 `wb-` 临时或工作台目录中转搬运**。

## 1. 核心架构原则：媒介无关统一入口与零中转同构状态机

### 1.1 为什么统一文档入口与对话入口

在实际产品设计中，「输入媒介（文件 vs 对话）」与「需求成熟度（完备 vs 缺口大）」是正交的两个维度：

- 用户可能投递了一份需求文档，但正文只有几句话，同时在 `G01-dropzone/doc-ref/` 投递了十余份过往产品设计、接口契约与行业规范；
- 用户也可能没有投递任何文件，却在对话中一次性清晰给出了完整的业务背景、角色权限、状态流转与异常处理逻辑。

因此，`GewuProduct` 不按「有文档 vs 纯对话」切分不同工作流，而是在 `G01`–`G04` 统一将一切原始材料固化为带行定位的切片证据，再在 `G05`（`STG`）**根据真实信息量与缺口谱系动态调整策略表述维度**，统一沿 `G03 -> G05 -> G06 -> G07` 正序推进。

### 1.2 废除 `wb-` 目录草稿搬运：正式目录 + 六态/七态同构状态机原位共创

发现层与建模层业务卡片已在 `schema/lifecycle.yaml`、`schema/gates.yaml` 与 `schema/rules.star` 中统一对齐为同构状态机，因此**严禁先在 `S10-system/tmp/wb-*` 或 `M02-workbench/wb-*` 目录讨论草稿再复制投递到正式目录**：

| 业务对象 | 正式落盘目录（首次创建即落位） | 草拟与返修状态 | 提审与定稿/冻结状态 | 原位讨论、盲审定案与改前写保护规程 |
| :--- | :--- | :--- | :--- | :--- |
| `PRD` / `REF` | `G02-source/<ID>-<slug>.md`（切片 `G03-slices/`、图解 `G04-figures/`） | `active` | `active`（`G01`–`G04` 算子核验） | 文件走 `intake_dropzone.py ingest`；对话诉求走 `put --type prd --set source_kind=interactive`，后续对话补料直接原位更新 + `slice_build.py --preserve-ids` 保号重切 |
| `STG`（设计策略） | `G05-strategy/` | `pending` / `revising` | `in_review` → `confirmed`（`G05` 单次盲审） | 默认 `pending` 原位修订，提审置 `in_review` 送 `G05` 盲审，`pass` 后无损置 `confirmed`；**已定案卡改文前必须先置 `status=revising`** |
| `SCN`（业务场景） | `G06-scenario/` | `pending` / `revising` | `in_review` → `confirmed`（`G06` 单次盲审） | 上游 `STG == confirmed` 后建 `pending` 卡原位修订，置 `in_review` 送 `G06` 盲审，`pass` 后置 `confirmed`（改文必先切 `revising`） |
| `REQ`（产品需求） | `G07-requirement/` | `pending` / `revising` | `in_review` → `confirmed`（`G07` 盲审 + 人类签批） | 上游 `SCN == confirmed` 后建 `pending` 卡，消疑 `--resolve-question` 沉淀 `DEC-*.md`，置 `in_review` 送 `G07` 盲审后置 `confirmed`（排期取舍记入 `decision: accepted\|deferred\|declined`） |
| `CMP` / `PG` / `DAT` / `PT` | `G09-components/`、`G10-pages/`、`G11-data-rule/`、`G12-prototype/` | `pending` / `revising` | `in_review` → `confirmed` → `frozen`（`G12` 盲审 + `G13` 冻结） | 与发现层完全同构（`pending/revising -> in_review` 过 `G12` 盲审 `-> confirmed`，改文必先切 `revising`）；`G13` 签批自动置 `frozen` 锁定，`reopen-revision` 自动恢复 `confirmed` |

- **`DEC-` 决策档案双层机制**：
  1. **产品域内消疑归档**（默认主路径）：当任意卡片存在 `open_questions`、用户拍板答复后，执行 `./gewu.command product put --scope "<产品名>" --id <卡号> --resolve-question <索引> --answer "<裁决结论>" --by User`，微内核自动在只读受保护目录 **`vol://GewuProduct/<产品名>/S10-system/decisions/DEC-xxxx.md`** 生成独立决策归档文件（`object_type: decision`，`status: resolved`），并在原卡 `decisions` 列表回写摘要记录；
  2. **跨主体协同裁决工单**（按需升级）：仅当涉及多 Agent 或跨角色异步架构争议时，在 `GewuTicket` 开立 `dec_ticket`（落盘于 `vol://GewuTicket/<工单作用域>/DEC/{active,closed}/DEC-xxxx-<slug>.md`），并将单号填入业务卡 `decision_tickets` 字段。
- **`S10-system/tmp/wb-*` 的唯一职责**：仅作为 `slice_build.py`（切片构建）、`proto_replay.py`（离线 HTML 原型构建复测）与 `fixture_check.py`（`DAT` 双套 JSON 样例校验与验收回执生成）的无状态机器构建沙箱，`put --attach` 挂载完成后即 `workbench close` 销毁。
- **`M02-workbench/` 的职责**：保留给人类自由存放非结构化随手笔记（`kind: unmanaged`），Agent 不再将其作为 `STG`/`SCN`/`REQ` 的中转草稿区。
- **修改 `kernel` 源码强制人类批签硬红线**：任何流程中凡涉及修改 `kernel` / `runtime` 微内核源码，必须停手由人类亲自批签，严禁 Agent 自行绕过。

## 2. 信息量与信息缺口谱系：决定 `STG`（`G05`）的方向、维度与内容

完成 `G01`–`G04` 切片与读图后，Agent 先对全部 `PRD`/`REF` 切片与 `query --brief` 存量执行**第一阶段循证诊断**（只抽取事实、列冲突、标缺口，禁用自由脑补），根据诊断出的信息谱系决定 `STG` 卡的表述方向与维度：

| 输入信息与缺口谱系 | 典型真实场景举例 | `STG`（`status=pending`）的核心表述方向、维度与内容 | 与用户的互动收敛重点 |
| :--- | :--- | :--- | :--- |
| **谱系 A · 信息完备 / 低缺口型** | 投递了详尽 `PRD`；或用户在对话中直接讲清了完整需求、角色权限、业务规则与异常流 | **收敛定界 + 术语字典 + 高风险防呆 + 分批路线图**：提炼系统边界与不做清单（`product_brief`）、核心术语正反判定（`glossary`）、并发/权限/计费坏实现陷阱（`must_hold` / `reject_if`）及长文 `route_map` | 无需冗余追问，重点核验是否存在隐含边界冲突，提审 `in_review` 过 `G05` 盲审后快速置 `confirmed` 推进 `SCN`/`REQ` |
| **谱系 B · 需求极简 + 富参考规范型** | 投递的需求文档只有几行字（或对话仅提一句改造诉求），但同时提供了大量过往产品设计、架构规范、老版本说明等 `REF` | **存量规范继承映射 + 新旧差异冲突裁决 + 差量缺口清单**：系统梳理各 `REF#Sxxxx` 基线，明确划分 ① 本次原样继承的既有设计与规范条款；② 新诉求与旧规范发生冲突的决策点（列 2–3 个明文 A/B/C 选项）；③ 旧规范未覆盖的差量不可逆缺口 | 聚焦确认「继承范围是否正确」与「新旧冲突选哪项」，避免重复询问 `REF` 中已写明的既有事实 |
| **谱系 C · 目标初探 / 高缺口型** | 文档与对话均只给出高层业务目标或痛点，且无现成 `REF` 可继承 | **问题域框定 + 核心角色与主闭环假设 + 方案方向取舍 + 分期边界**：拆解目标角色、最小可行闭环（MVP）与暂不纳入范围，将关键方向分叉列为明文 A/B/C 选项 | 逐轮对话收敛业务大方向与不可逆边界，每轮原位更新 `STG`（同步补录对话事实至 `PRD` 保号重切），收敛后再下钻 `SCN` |

## 3. 两段式节奏与三层认知权限分治（贯穿 G05–G13）

无论处于上述哪类谱系，正式卡片从草稿态（`pending` / `revising`）经提审（`in_review`）与定案（`confirmed`）演进至冻结态（`frozen`）全程遵守三层认知隔离：

1. **硬约束层**（零容忍脑补）：安全合规、RBAC 权限隔离、计费账务精度、核心状态机不变量、外部接口契约与数据迁移规则，必须有明确 `PRD#Sxxxx` / `REF#Sxxxx` 切片或 `DEC-*.md` 裁决支撑；缺依据时必须在卡片正文标注 `[待定：Q号]` 并登记 `open_questions` 阻塞等待确认，**严禁为把文档写顺而私自编造规则**。
2. **冲突裁决层**（禁静默覆盖）：需求来源打架、新诉求与旧 `REF`/存量 `SPEC` 冲突或同义字段不一致时，优先输出冲突双方切片、影响范围及 **2 至 3 个明文 `A` / `B` / `C` 备选项**（禁止调用弹窗工具），拍板后经 `put --id <ID> --resolve-question` 沉淀 `S10-system/decisions/DEC-*.md` 并写入确定性正文。
3. **缺口补全层**（可逆补全显式打标）：空态/加载态/异常提示默认文案、常规列表默认排序与分页参数、演示 Mock 样例等**可逆补全项**，允许在草稿期基于 9 节 `DESIGN.md` 与行业常规先行填补，但句末必须显式标注 `[推断：依据与默认假设]` 与既定事实强隔离；**进入 `G13` 冻结前必须 100% 转正或清零**（由 `schema/rules.star` 的 `gate_g13` 算子硬拦截一切残留 `[推断]` / `[待定]` / `[待确认]` 标签）。

## 4. 端到端统一推进拓扑与标准操作流（G01–G13）

```mermaid
flowchart TD
    IN["原始输入：投递 PRD/REF 文档、对话口述需求或两者混合"] --> G14["G01-G04 统一来源归拢、语义切片与配图读图 (ingest 或 interactive PRD + slice_build)"]
    G14 --> DIAG["第一阶段循证诊断：盘点 PRD/REF 切片与存量，识别信息量与缺口谱系"]
    DIAG --> STG_P["G05 直接在 G05-strategy 建 STG (status=pending)"]
    STG_P -->|"对话讨论与明文 A/B/C 拍板"| STG_U["pending/revising 态原位 put 修正 (新原始事实同步保号重切 PRD)"]
    STG_U --> STG_C["STG 置 in_review 过 G05 单次盲审后无损置 confirmed"]
    STG_C --> SCN_P["G06 直接在 G06-scenario 建 SCN (status=pending)"]
    SCN_P -->|"对话修正后置 in_review 过 G06 盲审"| SCN_C["SCN 无损置 status=confirmed"]
    SCN_C --> REQ_O["G07 直接在 G07-requirement 建 REQ (status=pending)"]
    REQ_O -->|"resolve-question 沉淀 DEC-*.md，置 in_review 过 G07 盲审"| REQ_A["REQ 无损置 confirmed (标注 decision) 并完成人类签批"]
    REQ_A --> G813["G08-G13 GRP/THM/CMP/PG/DAT/PT 经 in_review 盲审置 confirmed，G13 签批自动 frozen 并派发 DLV"]
    G813 -->|"发现新信息触发单层回跳 (受影响卡先置 revising)"| STG_U
```

### 4.1 Step 1 · 统一来源入账与切片（`G01 -> G04`）

1. **有投递文件时**（含仅投递 `doc-ref/` 参考规范或极简 `doc-prd/` 文档）：
   ```sh
   python3 GewuProduct/tools/intake_dropzone.py ingest --scope "<产品名>" --actor <Agent>
   ```
   若有配图（`pending_figures` 非空），逐图阅读后执行 `intake_dropzone.py figures` 落盘 `G04-figures/`。
2. **有对话需求输入时**（无投递 `PRD` 文件，或对话在文件之外补充了核心原始诉求）：
   ```sh
   ./gewu.command product put --scope "<产品名>" --type prd \
     --set title="01-<主题原始需求记录>" --set source_kind=interactive --set request_key="intake-<主题>" \
     --body-file -
   ./gewu.command product tool workbench open --scope "<产品名>" --title "slice-prd" --actor <Agent>
   python3 packs/source-slice/scripts/slice_build.py build --domain-dir GewuProduct --scope "<产品名>" --id <PRD-ID> --workbench <wb-id> --render-md
   ./gewu.command product put --scope "<产品名>" --id <PRD-ID> --set slice_count=<N> --attach slices_dir=S10-system/tmp/<wb-id>/<PRD-ID>-slices
   ./gewu.command product tool workbench close --scope "<产品名>" --id <wb-id>
   ```
3. **算子过门**：依次运行 `./gewu.command product gate --scope "<产品名>" --id G01|G02|G03|G04 --mode check` 直接过门（无需 Subagent 盲审）。此后一律只读 `G03-slices/` 与 `G04-figures/`，段末采用切片双链 `[[PRD-xxxx-S0001]]` 或 `[[PRD-xxxx-S0001#L12-L24]]`。

### 4.2 Step 2 · 原位迭代 `STG`、`SCN`、`REQ` 并逐级单次盲审定案（`G05 -> G07`）

1. **`G05` 策略原位收敛**（`STG` `pending / revising -> in_review -> confirmed`）：按第 2 节诊断谱系直接在 `G05-strategy/` 创建 `status=pending` 的 `STG` 卡（全局 `STG` 仅绑定总览/术语切片以防扇出雪崩）。用户每轮回复后：
   - 若用户补充了新的原始业务要求，先原位追加/更新 `PRD` 并运行 `slice_build.py build --render-md --preserve-ids` 保号重切；
   - 在 `pending`/`revising` 态直接 `put --id <STG-ID>` 原位修正 `STG` 正文（消解疑问调 `--resolve-question`）；
   - 讨论完成后执行 `put --id <STG-ID> --set status=in_review`，运行 `gate --id G05 --mode review-pack --focused` 交独立只读 Subagent 盲审，通过后无损执行 `put --id <STG-ID> --set status=confirmed`（定案后改文必先切 `revising`）。
2. **`G06` 场景原位收敛**（`SCN` `pending / revising -> in_review -> confirmed`）：直接在 `G06-scenario/` 创建 `status=pending` 的 `SCN` 卡；每轮讨论原位 `put --id <SCN-ID>` 修正，确认后置 `--set status=in_review` 完成 `G06` 独立聚焦盲审，通过后置 `status=confirmed`。
3. **`G07` 需求原位收敛**（`REQ` `pending / revising -> in_review -> confirmed`）：直接在 `G07-requirement/` 创建 `status=pending` 的 `REQ` 卡（完整声明 `source_citations` 与 `constraint_ids` / `skip_refs`）；逐轮对话原位修正并通过 `put --resolve-question` 将全产品 `open_questions` 100% 清零归档至 `S10-system/decisions/DEC-*.md`，提审置 `--set status=in_review` 通过 `G07` 独立聚焦盲审后置 `--set status=confirmed`（同步标记 `decision: accepted|deferred|declined`），经人类 `human-signoff` 后进入 `G08`。

### 4.3 Step 3 · 下游门禁单层抗雪崩回跳（`G08`–`G13` 回修上游）

推进至下游门禁（如 `G08`–`G13`）获得新信息需修正上游 `PRD`、`STG`、`SCN`、`REQ` 或建模卡时：

1. 先运行 `slice_query.py impact` 预检影响锥与唯一目标门 `recommended_target_gate`（单层回跳 `max_backjump_depth = 1`，严禁多层嵌套跳转；同一门禁跨门回跳 `<= 2` 次、同卡跨门改写 `<= 2` 次防死循环）；
2. 对原 `PRD` 原地局部更新并加 `slice_build.py build --render-md --preserve-ids` 保号重切；对需改文的已定案业务卡**先置 `status=revising`**，原位修改后置 `in_review` 过门再置回 `confirmed`；
3. 对业务契约未受实质波及的直接脏下游执行 `put --id <ID> --touch-fresh --trace "..."` 语义阻尼截断级联，顺流执行 `review-pack --focused`（未受影响下游直接复用 `carried_pass` 免改免重审）快速回到主干驻留门禁。
