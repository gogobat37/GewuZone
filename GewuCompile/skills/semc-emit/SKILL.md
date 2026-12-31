---
name: semc-emit
description: GewuCompile 人类十秒前提拍板、一对多文风投影渲染、双语节奏清洗与 M03-exports 纯净导出（G04）技能。
---
# 人类前提拍板、多目标文风发射与纯净导出（G04）

1. **前置十秒拍板消疑**：检查 `status --scope <Scope>` 是否存在挂有 `open_questions` 的 `ASSUMPTION` 或 `IR-*` 卡；若有，在对话正文中以结构化明文 Markdown 呈现 1 至 3 道 `A / B / C` 选择题（严禁使用客户端弹窗控件）。收到主理人回复（如 `1A 2B`）后，执行 `./gewu.command semc put --scope <Scope> --id <ID> --resolve-question 0 --answer "..." --by User` 自动归档 `S10-system/decisions/DEC-*.md`。
2. **一对多文风投影渲染**：
   - 读取已锁定的 `C04-ir/IR-*.md`（`O0` 档直接读 `JOB-*`）与目标 `C01-specs/PRF-*.md`，在严格忠实于已锁定 `CLM-*` 论断集合与 `COUNTER` 边界的前提下渲染正文（严禁夹带骨架外的新增统计数字）。
   - 将一个或多个语种/体裁成品包 `EMT-*`（`status=in_review`，`member_ids` 绑定 `JOB`、`PRF`、`IR` 及引用 `CLM`）通过 `put --batch -` 写入 `C05-emits/`。
3. **G04 双语清洗与反向事实终审**：
   - 执行 `./gewu.command semc gate --scope <Scope> --package <EMT_ID> --id G04 --mode check` 运行 `hooks/prose_style_check.py`（核验中英套话黑名单与散文句长/词数标准差）。
   - `O2` 档导出 `review-pack --focused` 交独立只读探针按 `rubrics/g4-reverse-fact-diff.md` 执行反向事实比对并 `record-review`。
4. **定版与 `M03-exports` 纯净导出**：过门后将 `EMT-*` 更新为 `status=approved`，调用共享 `bundle-export` 将脱敏成品与配图导出至 `M03-exports/`（自动剔除 `hidden_from_export` 系统伴生件）。
