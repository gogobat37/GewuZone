---
doc_type: "usecase"
uc_id: "UC-01-cold-start"
title: "冷启动接手与存量增量分诊避坑路书"
status: "verified"
bound_firmware_sha16: "cb339501b40dec2e"
bound_substrate_version: "3.0.0"
last_verified_at: "2026-12-28"
scenarios: "新对话接手产品、PM 口述或丢入文档提出新增/修改/删减需求、避免误建平行模块或漏核活跃 REF"
tags: ["冷启动", "存量分诊", "Brownfield", "REF", "工作台"]
updated: "2026-12-28"
updated_by: "Agent"
---
# UC-01：冷启动接手与存量增量分诊避坑路书

## 1. 适用场景与触发信号

- 新对话刚接手一个已有产品作用域（如 `GewuProduct-2612-xxxx`），需要确认当前门禁、在途草稿台、活跃约束与待复核项。
- 人类在对话中口述想法或提交新文档，需区分全新需求（`new`）、修改存量（`modify`）还是下线删减（`deprecate`）。

## 2. 高频损耗与直通对策

| 损耗点 | 常见误区 | 直通做法 |
| :--- | :--- | :--- |
| 新建产品见投递区为空就猜路径并擅自进入交互提问 | `init-scope` 后用 `Glob`/`ls` 猜物理路径，见 `G01-dropzone/` 为空便误判无原件并直接抛出多轮需求提问 | `init-scope` 与 `status` 原生返回 `staging_zones`（含 `G01-dropzone` 的 `uri`/`subdirs`/`files`）、`staging_files_count` 与 `awaiting_staging_input`，严禁 `Glob` 猜路径；空投递区且用户未口述需求时须先停手告知 `G01-dropzone/{doc-prd,doc-ref}/` 路径，仅询问 1 个分流问题（投放文档原件还是口述需求走 `source_kind=interactive`） |
| 盲目扫目录或误把增量改动建成平行模块 | 跳过存量检查直接新建平行 `GRP`/`REQ` | 首轮执行 `status --scope <Scope>` 与 `query --scope <Scope> --brief "<原话>"`，10 秒掌握门禁缺口、投递区文件清单、最近 `devlog`、`active_workbenches` 与存量候选 |
| 漏核活跃 `REF` 常驻约束 | 只读 `PRD` 拆卡导致 `G07` 审阅漏挂合规/接口红线 | 拆卡前调用 `query --type ref` 与 `slice_query.py toc/read` 核对全部活跃 `REF` 切片，适用项挂载至 `constraint_ids`（精确到 `REF-xxxx#S0001`），不适用项在 `skip_refs` 写明理由 |
| 切片后仍读取或回链来源完整原件 | 切片后直接读 `<ID>-<slug>.md` 全文或在正文写 `[[PRD-xxxx-标题]]` | 入库切片后所有下游任务一律只读 `G03-slices/<ID>/<ID>-TOC.md`、`G03-slices/<ID>/<ID>-Sxxxx.md` 与 `G04-figures/<ID>/FIG-*.md`；所有上游/引用/双链统一精确到切片 `[[PRD-xxxx-S0001]]`（`PRD-xxxx#S0001`） |
| 把对话简报确认当成 `G07` 采纳拍板 | 确认口述需求后绕过 `PRD` 直建 `REQ` | 澄清收敛后统一用 `put --type prd --set source_kind=interactive --set request_key=...` 固化为不可变 `PRD`，再切片走 `G03..G07` |
| 无 PRD 共创只留聊天窗口导致中断丢进度，或未先吃透 `REF`/存量就审讯提问 | 不建正式状态机卡片多轮空聊、向人类重复追问既有 `REF` 或存量设计事实 | 先消化 `REF` 切片与 `query --brief` 存量差量，直接在 `G05-strategy..G07-requirement/` 正式目录依托六态状态机原位迭代（`pending/revising -> in_review -> confirmed`），每轮用明文 `A`/`B`/`C` 选项收敛（详见 `references/interactive-co-design-workflow.md`） |
| 卡片正文残留模板注释 | 复制草稿留下 `<!-- ... -->` 引导注释 | 正文严禁残留模板注释；落盘前可用 `./gewu.command product tool md_style check` 核验 |
| 手动删搬投递区或伪建归档副本 | 手工 `mv`/`rm` `G01-dropzone/` 原件或按卡片正文重建 `origin_file` | 统一通过 `tools/intake_dropzone.py ingest` 驱动微内核在提交成功后自动将原件从 `G01-dropzone/` 移入 `S10-system/archives/` 并校验 `source_sha256`（失败回滚自动保留原件） |

## 3. 最短执行流水线与验收锚点

1. 创建新产品或查存量：`./gewu.command product ops --mode list-scopes`；新建产品单命令 `./gewu.command product ops --mode init-scope --title "<产品全名>" --actor <Agent>`（自动创建 `GewuProduct-YYMM-8hex/` 与 `G01-dropzone/{doc-prd,doc-ref}/`）。若 `awaiting_staging_input: true` 且用户未口述需求，先停手告知投递路径并请用户确认投放文档或口述需求。
2. 入库 `G01-dropzone/` 文档（一键移入 `S10-system/archives/` → 转译 `.md` 至 `G02-source/` 与配图至 `S10-system/assets/` → 切片至 `G03-slices/` → 有图则读图至 `G04-figures/`，纯算子过 `G01`–`G04`）：先从 `status` 的 `staging_zones` 确认待入账原件，执行 `python3 GewuProduct/tools/intake_dropzone.py ingest --scope "<产品名>" --actor <Agent>`；若返回 `pending_figures` 非空，逐图读取 `S10-system/assets/` 配图后运行 `python3 GewuProduct/tools/intake_dropzone.py figures --scope "<产品名>" --id <PRD/REF> --payload - --actor <Agent>`；随后依次运行 `./gewu.command product gate --scope "<产品名>" --id G01|G02|G03|G04 --mode check`（均纯算子过门，无需 Subagent）。
3. 接手存量产品：`./gewu.command product status --scope "<产品名>"` + `./gewu.command product query --scope "<产品名>" --brief "<需求原话>"`；查阅来源一律走 `slice_query.py toc/read/search` 与 `G04-figures/`；增量改动命中已冻结对象时先 `query --id <ID> --with-graph`，再经 `gate --id G13 --mode reopen-revision` 解冻或新建 `change_kind=modify` 需求。
4. 验收锚点：无未关闭孤儿 `active_workbenches`，活跃 `REF` 全部落位，`G01-dropzone/` 已清空且原件均已归档至 `S10-system/archives/` 且三方哈希一致、`G03-slices/` 完整无截断。
