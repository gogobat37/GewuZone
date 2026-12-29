# Stage 3 设计策略、高风险陷阱与分批路线图指南（GewuKernel v3 · G05a / G05b / G05）

本指南定义 `GewuProduct` 在单层纯文件微内核 `GewuKernel`（v3）下的 Stage 3（`G05a` / `G05b` / `G05`）标准作业协议。所有策略对象（`object_type: strategy`，卡号前缀 `STG-`）统一通过 `./gewu.command product put` 落盘于 `G05-strategy/`，通过 `./gewu.command product gate --id G05` 完成硬规则核验与独立只读 Subagent 盲审。

## 1. 进入 G05 的前置条件与查证路径（G05a / G05b）

1. **前置基线与切片专读铁律**：`G01`（`S10-system/archives/` 原件移入归档、`S10-system/assets/` 配图与 `G04-figures/` 读图算子核验）与 `G03`（`slice_build.py build --render-md` 生成并经 `put --attach slices_dir=...` 挂载 `G03-slices/` 语义切片算子核验）均已直接通过 `gate --mode check` 过门（`G01`–`G04` 均为纯算子门禁，无需 Subagent 盲审）。此后本阶段**一律只读 `G03-slices/<ID>-TOC.md`、`G03-slices/<ID>-Sxxxx.md` 与 `G04-figures/FIG-*.md`**，无用户明确指令**禁止读取 `<ID>-<slug>.md` 完整全文**；所有引用与正文双链均指向切片（`PRD-xxxx#S0001` / `[[PRD-xxxx-S0001]]`），**严禁回链完整来源原件**。
2. **只读路线规划与切片检索**：
   - 长文档先运行 `python3 packs/source-slice/scripts/slice_query.py route-plan --domain-dir GewuProduct --scope "<产品名>" --batch-size 8` 生成 `Batch-01..NN` 深读批次草案；
   - 按批次范围调阅对应原文切片（`python3 packs/source-slice/scripts/slice_query.py read --domain-dir GewuProduct --scope "<产品名>" --id <PRD> --slice S0001`）。
3. **内外权威查证**（G05a / G05b）：
   - **G05a**（内部常驻规范）：用 `./gewu.command product query --scope "<产品名>" --type ref` 与 `slice_query.py` 调阅活跃 `REF` 切片，在策略 `constraint_ids` / `source_citations` 与正文精确标注 `REF-xxxx#Sxxxx` / `[[REF-xxxx-Sxxxx]]`；
   - **G05b**（外部权威资料）：需要补充外部标准时，通过 `intake_dropzone.py ingest` 或工作台转译后经 `./gewu.command product put --type ref` 固化为正式 `REF` 卡并挂载 `slices_dir` 后引用切片。
4. **争议外置与 `DEC-` 归档**：凡原文存在冲突、阈值缺口或多方案业务取舍，严禁在策略正文自行脑补默认结论，一律写入该 `STG` 卡的 `open_questions`（可加 `[D->G07] 问题描述 | 暂行推进假设` 延期至 `G07` 前裁决，用户拍板后执行 `put --resolve-question` 自动沉淀只读决策档案 `S10-system/decisions/DEC-*.md`；跨主体同步仲裁在 `GewuTicket` 开 `dec_ticket` 并登记至 `decision_tickets`）。

## 2. 五类策略卡职责与 Tier-2 写作规范

通过 `./gewu.command product put --scope "<产品名>" --actor <作者> --batch -` 批量创建或更新 `strategy` 卡。**注意**：微内核在写盘时自动分配 `STG-xxxxxxxx` 短码并写入 YAML Frontmatter，因此**正文首行直接写 `# <策略标题>`**（严禁在正文写 `# {{id}} · {{title}}` 或残留 `待补充`）。

| `strategy_kind` | 必答核心内容 | 格式与微内核硬断言约束 |
| :--- | :--- | :--- |
| `product_brief` | 系统解决谁的什么问题、目标角色与权限边界、本轮纳入/排除范围；必须内嵌 `## 高风险边界与坏实现陷阱` 章节（逐条列明触发情境、必守底线 `must_hold`、坏实现拒绝条件 `reject_if`，并声明本批是否需要独立 `DAT` 规则卡） | Tier-2 纯叙事与列表，**严禁包含 Markdown 表格**（微内核单卡断言硬拦截），文末列出策略 `EVD` 与来源切片引用 |
| `glossary` | 在 `## 术语、定义与正反判定` 下以三级标题逐项定义核心业务名词：业务含义、适用前提、可判定正例、越界反例与来源切片号 | Tier-2 纯叙事与列表，**严禁包含 Markdown 表格** |
| `card_rules` | 在 `## SCN、REQ 与 DAT 建卡边界` 下明确本产品何时拆独立场景 `SCN`、单职责需求 `REQ` 与共享数据/状态机规则 `DAT`，约定必备章节与验收口径（无需粘贴含双花括号占位符的伪模板） | Tier-2 纯叙事与列表，**严禁包含 Markdown 表格** |
| `feature_map` | 模块、角色与核心能力归属映射，随 `G06` 已确认 `SCN` 持续同步 | 允许使用结构化列表或对照表，锚定上游 `PRD#Sxxxx` |
| `route_map` | 长文 `Batch-01..NN` 阅读与拆解批次状态（`done` / `pending` / `in_progress` / `needs_rework`）及 `route_status` | 微内核 `G05` 断言硬检：`route_status == "locked"` 前正文不得残留未完成批次状态 |

## 3. 提审态 `in_review`、单次独立只读 Subagent 盲审与定案保护闭环（G05）

1. **草拟打磨与 `in_review` 提审态**：`STG` 采用 `[pending, in_review, confirmed, revising, offline, retired]` 六态状态机。草拟与对话打磨期间保持 `status: pending`（或返修态 `revising`）；作者完成自检后将本批 `STG` 置为 `status: in_review`，运行 `./gewu.command product gate --scope "<产品名>" --id G05 --mode check` 确认硬规则通过。
2. **派发独立只读 Subagent 挑战**（硬红线）：
   - 运行 `./gewu.command product gate --scope "<产品名>" --id G05 --mode review-pack --focused` 导出带 16 位 `pack_digest` 的盲审包；
   - **必须派发独立只读 Subagent**（漏洞猎手）独立读取盲审包中的 `rubric_markdown`、待审 `STG` 全文以及对应的 `PRD`/`REF` 切片与 `G04-figures/` 图解，逐卡寻找与原文冲突、漏掉的高风险陷阱或空泛套话；**严禁主 Agent 自行编造 `reviewer` 名称调 `record-review` 自审**。
3. **逐卡结构化 `verdicts` 回填与无损切换 `confirmed`**：
   - 将独立 Subagent 的逐卡结论通过 `gate --id G05 --mode record-review --actor <独立审阅者> --payload -` 提交（`verdicts` 必须覆盖全部非 `carried_pass` 待审卡，且每张卡的 `note` 不少于 8 个字，微内核自动归档至 `S10-system/state/reviews/G05-<pack_digest>.json`）：
   ```json
   {
     "pack_digest": "<review-pack返回的16位指纹>",
     "reviewer": "subagent-vuln-hunter-g3",
     "reviewer_ref": "<独立子代理会话或报告标识>",
     "author": "<建卡作者actor>",
     "review_mode": "subagent_blind",
     "verdicts": {
       "STG-c4ba6376": {
         "verdict": "pass",
         "note": "核对 PRD#S0001-S0004 角色边界与 4 条高风险 reject_if 反例均已闭合"
       },
       "STG-c4ea25b7": {
         "verdict": "revise",
         "note": "反例：‘开放门户匿名态’术语缺少缓存失效窗口下的负向判定条件（见 S0003:L18）"
       }
     }
   }
   ```
   - 全部待审 `STG` 获 `pass` 后，执行 `put --id <STG-ID> --set status=confirmed` 定案（`in_review -> confirmed` 保持门禁指纹 100% 不变，无需二次重审；下游 `G06` 硬检上游 `STG == confirmed`）。
4. **改前必进 `revising` 聚焦返修与误锁重置**：
   - 被判 `revise` 的卡片（或任何已处于 `confirmed` 定案态需重修正文/标题的 `STG`）**必须先置 `status=revising`**（`rules.star` `before_put_strategy` 硬拦截 `confirmed` 态直接改文），在 `revising` 态修订完后再置 `status=in_review` 送审，次轮 `review-pack --focused` 会自动将已过未改卡锁定为 `carried_pass: true`（防球门漂移），单卡连续 3 轮未过自动触发 `E_REVIEW_ESCALATED_3_ROUNDS` 交人类裁决；
   - 若因误操作需要清空当门已锁定的 `carried_pass` 指纹重新全量盲审，执行 `./gewu.command product gate --scope "<产品名>" --id G05 --mode reset-review --note "<重审原因>"`（自动保留历史 `card_rounds` 计数）。
