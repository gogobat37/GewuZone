# 统一来源入口、信息缺口驱动策略与抗雪崩切片规则（G01–G05）

本规则面向 `G01`–`G05` 阶段，与 `schema/*.yaml` 微内核声明互补，确立文档与对话统一入口、按信息量与缺口谱系裁剪 `STG` 维度、依托原生六态状态机直接在正式目录原位迭代、以及保号切片防雪崩规范。

## 1. 文档与对话统一来源入账及原地保号演进（G01–G02）

1. **统一入口：媒介无关，先归拢原始来源再统一走 `G03`–`G07`**：
   - 不论需求信息来自用户投递文档、多轮对话口述，还是「极简需求文档/一句话口述 + 大量历史产品设计与规范参考文档（`REF`）」，**后续流程完全统一为 `G01/G02 -> G03/G04 -> G05 (STG) -> G06 (SCN) -> G07 (REQ)`**；两者的本质差异不在输入媒介，而在**信息量与信息缺口分布**（由 `G05` `STG` 阶段承接消化）。
   - 冷启动先经 `./gewu.command product status` 或 `ops --mode init-scope` 读取 `staging_zones`（`G01-dropzone` 的 `uri`、`subdirs`、`files`、`on_ingest: "move"`）、`staging_files_count` 与 `awaiting_staging_input`（**严禁用 `Glob`、`ls` 或 `find` 猜测物理数据卷路径**）。新产品若 `G01-dropzone/` 为空（`awaiting_staging_input: true`）且用户尚未口述需求，**必须停手**：告知投递路径 `vol://GewuProduct/<产品名>/G01-dropzone/{doc-prd,doc-ref}/` 并仅询问 1 个问题（放入原件入库还是直接在对话提供需求），严禁擅自展开多轮追问。
   - **投递文档入账与防边界偏移更新**：`G01-dropzone/{doc-prd,doc-ref}/` 有新文件时，**默认推荐直接新增独立 `PRD`/`REF`**（零切片边界漂移、零历史卡片标脏）：运行 `python3 GewuProduct/tools/intake_dropzone.py ingest --scope "<产品>" --actor <Agent>` 自动补齐 2 位递增序号前缀并完成原件移入 `S10-system/archives/`、转译 `.md` 至 `G02-source/` 与配图至 `S10-system/assets/`、切片至 `G03-slices/`；仅当确属已有文件卡**独立章节内局部修订**时，才使用 `--file <投递相对路径> --update-id <PRD/REF-ID>` 原位更新并自动执行 `--preserve-ids` 预检（若重切引发无标题长文或短节合并片的边界连锁漂移，`slice_build.py` 将在改卡前以 `E_SLICE_BOUNDARY_SHIFT` 熔断拦回，应改为新增伴生 `PRD`/`REF`，严禁盲目强传 `--allow-boundary-shift`）；若有 `pending_figures`，逐图阅读后调 `intake_dropzone.py figures` 挂载 `G04-figures/`。
   - **对话输入入账与伴生追加优先**：用户在对话中直接提供需求或中途补充新信息时，忠实记录用户原意（严禁掺入 Agent 脑补）：
     - 若作用域已有 `source_kind=interactive` 的 `PRD`，**优先在文末追加新章节**（`--append-body`）并传 `slice_build.py build --render-md --preserve-ids`（尾部追加不偏移前序切片；若中部大改触发 `E_SLICE_BOUNDARY_SHIFT`，改建新的增量伴生 `PRD`）；
     - 若作用域尚无 `interactive` `PRD`（例如首版仅投递了 `source_kind=file` 文件原件），**严禁改写文件原件 `PRD` 正文**，应新建伴生对话来源卡 `put --type prd --set title="<NN>-<对话补充与变更记录>" --set source_kind=interactive --set request_key="intake-<主题>"` 并切片。
2. **新增伴生卡优先防边界雪崩、枢纽 `STG` 防扇出，以及 G01–G04 独立算子过门**：
   - **防边界偏移雪崩原则**：新增需求、无标题长文修订或大幅改稿，一律优先**新建独立 `PRD`/`REF` 伴生来源卡**（0% 切片边界偏移）；仅对具备独立 `> 800` 字章节的既有卡做局部修正时才原位 `--preserve-ids` 重切。完成入账/切片/读图后直接运行 `gate --id G01|G02|G03|G04 --mode check`（`G01`–`G04` 不受下游过期态阻塞），随即运行 `slice_query.py reassess` 重新评估 `STG`/`SCN`/`REQ`（增删改）与下游影响。
   - **整篇推翻换版**：仅在业务方向彻底重构、旧文档整体作废时，才新建带 `--set derived_from="<旧ID>"` 的新卡，自底向上解绑下游引用后将旧卡 `trash --id <旧ID> --mode offline` 下线。
   - `G01`–`G04` 仅执行微内核与 `rules.star` 确定性算子校验（直接 `gate --id G01|G02|G03|G04 --mode check` 过门，**无需派发 Subagent 盲审**）。

## 2. 自适应语义切片、抗雪崩保号与下游专读铁律（G03–G04）

1. **构建切片、局部修订必传 `--preserve-ids` 与 G03 纯算子过门**：首次切片运行 `packs/source-slice/scripts/slice_build.py build --render-md`；**对已存在下游引用的 `PRD`/`REF` 原位修订重切时，必须追加 `--preserve-ids`**（未改章节保留原 `Sxxxx` 与 `sha16`，已改章节保留原 `Sxxxx` 并刷新 `sha16` 精准触发对应下游复核，新增章节从历史最大号后单调发号，已删章节记入 `tombstones` 不复用），经 `put --id <PRD/REF> --set slice_count=<N> --attach slices_dir=S10-system/tmp/<wb>/<ID>-slices` 入账后运行 `gate --id G03 --mode check`（及有图时 `gate --id G04 --mode check`）纯算子过门（**无需派发 Subagent 盲审**）。
2. **下游切片专读、双链行定位与段末收口铁律**：切片完成后，后续 `G05`–`G13`、查库问答与独立盲审一律使用 `./gewu.command product search --scope "<产品>" --q "..." [--zone slices|figures|cards]`（或 `--mode get --id <ID>#Sxxxx` / `slice_query.py`）检索切片、图解与已确认成卡；微内核 `search` 已在切片后自动屏蔽原始 `<ID>-<slug>.md`，**后续全流程严禁回读原文档 `.md` 全文**。所有下游卡片的 `upstream_ids`、`constraint_ids`、`source_citations` 精确指向切片锚点（如 `PRD-xxxx#S0001:L12-L24`、`REF-xxxx#S0002`），正文双链采用 `[[PRD-xxxx-S0001]]` 或 `[[PRD-xxxx-S0001#L12-L24]]` 并**统一置于每个自然段末尾**（严禁回链完整原件）。

## 3. 信息缺口驱动的 `STG` 策略维度与正式目录状态机原位迭代（G05）

1. **循证诊断与缺口驱动的 `STG` 维度裁剪**：
   - 进入 `G05` 时，Agent 先精读全部 `PRD`/`REF` 切片与 `query --brief` 存量，抽取既定事实、暴露冲突并识别缺口，按实际信息密度裁剪 `STG` 表述重点（详见 [interactive-co-design-workflow.md](../references/interactive-co-design-workflow.md)）：
     - **需求完备 / 低缺口型**（无论来自详尽 `PRD` 文档，还是对话一次性给出了完整需求与产品逻辑）：`STG` 聚焦**系统边界收敛**、核心术语正反判定（`glossary`）、高风险坏实现陷阱（`must_hold` / `reject_if`）与分批路线图（`route_map`），不提冗余反问，快速定稿推进；
     - **需求极简 + 富参考规范型**（例如虽提供了需求文档或简短口述但信息量极少，同时提供了大量以往产品设计、既有架构/视觉规范等 `REF`）：`STG` 重点转向**存量规范继承映射、新旧差异冲突对齐与差量硬缺口识别**——明确哪些 `REF#Sxxxx` 规则原样继承、哪些与新诉求冲突（附 2–3 个明文 `A`/`B`/`C` 选项）、哪些不可逆硬约束缺失需拍板；
     - **目标初探 / 高缺口型**（需求与参考信息均少）：`STG` 重点转向**问题域框定、核心角色与业务主闭环、多方向方案取舍与分期边界**，区分不可逆缺口（`[待定：Q号]` 阻塞确认）与可逆默认假设（`[推断：依据与默认假设]`）。
2. **禁止 `wb-` 目录中转搬运：直接在 `G05-strategy/` 依托 `STG` 六态状态机原位讨论定稿**：
   - `STG` 原生具备 `[pending, in_review, confirmed, revising, offline, retired]` 六态状态机（`S10-system/tmp/wb-*` 仅留给切片/原型/样例脚本做机器构建中转，**严禁先在 `wb-` 临时或工作台目录讨论 `STG`/`SCN`/`REQ` 草稿再搬运入正式目录**）。
   - 直接用 `./gewu.command product put --scope "<产品>" --type stg` 将 `STG` 创建在 `G05-strategy/` 并保持初始态 `status=pending`（已定案 `confirmed` 策略需重议时，**修改正文或标题前必须先置 `status=revising`**，微内核 `before_put_strategy` 硬拦截对 `confirmed` 卡片的直接文本改写）；待裁决分歧记入 `open_questions` 并在对话中向用户展示极简明文 `A`/`B`/`C` 选择题（禁止调用弹窗工具，拍板后经 `put --resolve-question` 自动归档至 `S10-system/decisions/DEC-xxxx.md`）。
   - 每轮对话反馈后在 `pending`/`revising` 态直接执行 `put --id <STG-ID>` 原位修订；讨论收敛后执行 `put --id <STG-ID> --set status=in_review` 提审。
3. **最小因果扇出防枢纽雪崩与 `G05` 单次独立盲审定案**：
   - **最小扇出纪律**：`product_brief` 与 `glossary` 类全局 `STG` 仅绑定总览与术语对应切片，**严禁把整篇 `PRD` 所有业务明细切片全塞进单张全局 `STG`**（防止局部章节微调经全局 `STG` 扇出污染全部 `SCN`）；长文档用 `slice_query.py route-plan` 生成 `route_map`。
   - 全批活跃 `STG` 置为 `status=in_review` 后，导出 `gate --id G05 --mode review-pack --focused` 交**独立只读 Subagent** 逐卡出具不少于 8 字的核验依据回填 `record-review`：若判 `revise` 则置 `status=revising` 返修重审；全部 `pass` 后执行 `put --id <STG-ID> --set status=confirmed` 定案（`in_review -> confirmed` 保持门禁指纹 100% 不变，无需二次重审；下游 `G06` 硬检上游 `STG == confirmed`）。
