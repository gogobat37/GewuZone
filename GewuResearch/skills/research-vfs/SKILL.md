---
name: research-vfs
description: GewuResearch 微内核完整性校验（research status/gate G01-G06 + G04F）、双链自愈安全更名、_inactive 冷冻恢复与原子卡片更新代谢技能。
---
# 完整性校验、双链自愈更名与冷冻隔离代谢（`research-vfs`）

## 1. 微内核完整性校验、安全更名与冷冻恢复

1. **知识库完整性与死链/标脏巡检**：
   ```bash
   ./gewu.command research status --scope <任务目录> [--package <ART-ID>]
   ./gewu.command research gate --scope <任务目录> --id <G01|G02|G03|G04|G04F|G05|G06> [--package <ART-ID>] --mode check
   ./gewu.command research query --scope <任务目录> --stale-only
   ./gewu.command research tool assets_tidy audit --scope <任务目录> [--min-image-px 120] [--min-image-bytes 2048]
   ./gewu.command research tool assets_tidy apply --scope <任务目录> [--min-image-px 120] [--min-image-bytes 2048] [--dry-run]
   ```
   微内核自动豁免 `unmanaged_dirs`（`M01-decision`、`M02-workbench`）与冷冻区（`_inactive`），实时校验 YAML 字段白名单、伴生附件与切片目录指纹（`assets_dir`、`slices_dir`）、切片引文存在性（`source_citations`）与局部 `STALE`；`assets_tidy` 一键迁移业务分区二进制附件至 `S10-system/assets/{id}-{slug}/`、整理不合规附件目录、删除低于尺寸门限的小图及正文中对应的图片链接/双链，并清理孤儿附件。
2. **卡片状态迁移、`trash` 冷冻与 `ops` 运维边界**（严禁对卡片调用 `ops --id`）：
   - **状态迁移与原地改字段**（唯一入口）：先用 `./gewu.command research describe --object <type>` 查允许枚举，再执行 `./gewu.command research put --scope <任务目录> --id <ID> --set status=<状态>`（如 `INQ` 切 `awaiting_feedback`/`confirmed`、`ART` 切 `in_review`、`PRJ` 切 `completed`）。
   - **运维命令 `ops` 边界**：`research ops --mode <...>` 仅用于固件校验（默认 `verify-firmware`）、`resolve-id-conflict`、`move-subdir`、`dispatch-sync`、`debug-trace` 等作用域级维护，**不接受 `--id`**；其 `--status`/`--kind`/`--target` 仅作用于作用域 `scope.json`，与卡片状态流转无关（避坑速查见 `usecases/UC-05-card-status-transition-and-ops-boundary.md`）。
3. **碰撞预检与微内核双链自愈更名**（严禁手工 `mv`）：
   - 碰撞与关联探查：`./gewu.command research query --scope <任务目录> --q "<候选标题>"`；`./gewu.command research query --scope <任务目录> --id <ID> --with-graph`
   - 安全更名：`./gewu.command research put --scope <任务目录> --id <ID> --set "title=<新标题>"`（微内核自动重命名卡片文件、收编历史标题至 `aliases`，并保留 `#锚点` 与 `|自然短语` 自愈全库双链）。
4. **冷冻隔离（`_inactive/`）与无损解冻恢复**：
   - 冷冻下线：`./gewu.command research trash --scope <任务目录> --id <ID> --mode offline --note "<冷冻原因>"`（冷冻后自动退出常规检索，在线卡片若仍引用会被 `check_card_style.py` 拦截）；
   - 解冻恢复：`./gewu.command research trash --scope <任务目录> --id <ID> --mode restore --note "<恢复原因>"`。
5. **人类更删改保护、存量长卡防截断回写与 Git 洁净**：`research status` 识别 `human_changes`；手改卡先 `query --id` 融合保留手写再传 `--expected-sha`（内核 `E_HUMAN_EDIT_CONFLICT` 防覆写并保留手改 `.base`）；修改已有长卡时**优先使用 `put --replace-span` / `--replace-section` / `--append-body` 做局部原子修改**，若 `query` 返回 `body_spilled: true`（仅输出 `body_preview`），严禁将预览内容当完整正文回写，全量改写前须按 `--lines` 分段读全或读取 `capsule.spill.path` 原始快照；人类删档**严禁追查或恢复**，清引用断链后执行 `research ops --scope <任务目录> --mode sync-human-changes`，若卷启用 Git 则执行 `research tool volume_git checkpoint-human --scope <任务目录>` 保持 Git 洁净。

## 2. 原子卡片更新代谢标准事务（`research put --batch` + `trash`）

- **迭代替代**（`supersede`）：在同一 `research put --scope <任务目录> --batch -` 事务中新建修正后 `ATM`（设置 `supersedes: "<旧ATM-ID>"`）并同步更新关联 `MOC` 双链，随后对旧卡执行 `research trash --scope <任务目录> --id <旧ATM-ID> --mode offline`。
- **合流归并**（`merge`）：将互补论据合入存活 `ATM` 正文并更新入站引用，将被吸收卡执行 `research trash --scope <任务目录> --mode offline`。
- **认识论晋升与假说证伪**（`promote` / `falsify`）：将高价值 `SLP` 提炼新建 `ATM`（原卡填 `promoted_to` 或下线），或将获实证支撑的 `HYP` 用 `research put --scope <任务目录> --id <ID> --set epistemic_type=OBJ` 原地转正；被反例推翻的 `HYP` 清理在线引用后执行 `research trash --scope <任务目录> --mode offline`。
