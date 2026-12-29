---
name: product-brief
description: 统一入口下的对话/极简输入原位共创协议（G01-G07）：将对话诉求或极简文档与参考规范统一归拢切片过 G01–G04，按信息量与缺口谱系裁剪 STG 维度，直接在 G05-strategy..G07-requirement/ 正式目录依托 STG/SCN/REQ 统一六态状态机逐轮对话原位修订定稿（无需绕行 wb- 目录中转）。
---
# 统一入口、信息缺口驱动 STG 与正式目录六态状态机原位共创（`product-brief`）

> [!important] 统一主干与零 `wb-` 中转铁律：不论用户提供详尽文档、极简文档配大量 `REF` 参考规范、简短口述还是完整对话逻辑，**全部统一走 `G01/G02 -> G03/G04 -> G05 (STG) -> G06 (SCN) -> G07 (REQ)` 主干**。`STG`、`SCN`、`REQ` 统一采用 `[pending, in_review, confirmed, revising, offline, retired]` 六态状态机，**一律直接落入 `G05-strategy..G07-requirement/` 正式目录原位讨论修正**，提审 `in_review` 单次盲审通过后置 `confirmed` 定案（**定案后改文必先切 `revising`**），严禁先在 `S10-system/tmp/wb-*` 或 `M02-workbench/wb-*` 讨论草稿再搬运。**任何流程中凡涉及修改 `kernel` 源码，必须停手由人类亲自批签**。详规见 [interactive-co-design-workflow.md](../../references/interactive-co-design-workflow.md)。

1. **Step 1 统一来源归拢与第一阶段循证诊断**（`G01 -> G04`，严禁自由脑补或重复询问既有 `REF`/存量事实）：
   - 先查 `product status` 与 `query --brief --mount-mode ro`（若 `G05-strategy..G07-requirement/` 已有 `pending`/`revising`/`in_review` 在途卡，直接在原卡续接）；
   - `G01-dropzone/{doc-prd,doc-ref}/` 有文件时先跑 `intake_dropzone.py ingest`（自动补齐 `01-`、`02-` 标题前缀，含 `figures` 读图）；对话原始诉求直接 `put --type prd --set title="01-<主题需求记录>" --set source_kind=interactive --set request_key="intake-<主题>"` 入账并用 `slice_build.py build --render-md` 挂载 `G03-slices/`，执行 `gate --id G01|G02|G03 --mode check` 过门；
   - **循证诊断定谱系**：精读 `G03-slices/` 与 `G04-figures/`，仅抽取既定事实、暴露冲突（准备 2–3 项明文 `A`/`B`/`C` 选项，禁弹窗）与不可逆硬缺口，判定当前输入属于「**信息完备/低缺口型**」「**需求极简+富 `REF` 参考规范型**」或「**目标初探/高缺口型**」。
2. **Step 2 直接在 `G05-strategy..G07-requirement/` 按统一六态状态机逐级原位讨论、盲审与定稿**（`G05 -> G07`）：
   - **`STG` 原位共创**（`G05-strategy/`，`status: pending/revising -> in_review -> confirmed`）：
     - 按诊断谱系动态裁剪 `STG` 表述方向——完备型聚焦边界防呆与术语；极简需求+富 `REF` 型重点写清**既有 `REF#Sxxxx` 继承映射、新旧冲突 A/B/C 选项与差量缺口**；探索高缺口型重点框定问题域、核心角色主闭环与分期边界；
     - 每轮用户对话回复后：若有新原始需求事实，先原位更新 `PRD` 并跑 `slice_build.py build --render-md --preserve-ids` 保号重切；在 `pending`/`revising` 态直接 `put --id <STG-ID>` 修正（消疑调 `--resolve-question` 自动沉淀 `S10-system/decisions/DEC-*.md`）；收敛后 `put --id <STG-ID> --set status=in_review` 送 `G05` 独立聚焦盲审，通过后置 `status=confirmed`（定案后若要修改必须先置 `status=revising`）；
   - **`SCN` 原位共创**（`G06-scenario/`，`status: pending/revising -> in_review -> confirmed`）：上游 `STG == confirmed` 后直接建 `status=pending` 的 `SCN` 卡，逐轮对话原位修正角色、主路径与异常恢复，收敛后置 `status=in_review` 送 `G06` 独立聚焦盲审，通过后置 `status=confirmed`；
   - **`REQ` 原位共创**（`G07-requirement/`，`status: pending/revising -> in_review -> confirmed`）：上游 `SCN == confirmed` 后直接建 `status=pending` 的单职责 `REQ` 卡（硬约束缺口标 `[待定：Q号]` 阻塞追问，可逆体验默认标 `[推断：依据与默认假设]`，段末附切片双链 `[[PRD-xxxx-S0001#L12-L24]]`）；对话消疑 `put --resolve-question` 100% 清零 `open_questions` 后置 `status=in_review` 送 `G07` 独立聚焦盲审，通过后无损置 `status=confirmed`（通过 `decision: accepted|deferred|declined` 标记本期纳期或暂缓，放弃项可 `trash --mode offline`）并经人类 `human-signoff` 进入 `G08–G11`（草稿期残留的可逆 `[推断]` 在 `G13` 冻结前全面清零）。
