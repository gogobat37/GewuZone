---
name: semc-emit
description: GewuCompile 人类十秒前提拍板、一对多文风投影渲染、双语节奏算子清洗与 M03-exports 纯净导出（G04）技能。
---
# 人类前提拍板、多目标文风发射与纯净导出（G04）

1. **前置十秒拍板消疑**（支持二八惯例套餐）：检查 `status --scope <Scope>` 是否存在挂有 `open_questions` 的 `ASSUMPTION` 或 `IR-*` 卡；若有，在对话正文中以结构化明文 Markdown 呈现 `1` 至 `3` 道 `A / B / C` 选择题（可将推荐行业常规做法设为首选项 `A`，严禁弹窗控件）。收到主理人回复后执行 `./gewu.command semc put --scope <Scope> --id <ID> --resolve-question 0 --answer "..."` 自动归档 `S10-system/decisions/DEC-*.md`。
2. **一对多零越界文风投影**：
   - 读取已锁定的 `C04-ir/IR-*.md`（`O0` 档读 `JOB-*`）与目标 `C01-specs/PRF-*.md`，严格忠实于已锁定 `CLM-*` 论断集合、`DEC-*` 拍板边界与 `COUNTER` 反方适用条件渲染正文（严禁渲染期新增骨架外的统计数字）。
   - 将一个或多个语种/体裁成品包 `EMT-*`（`status=in_review`）经 `put --batch -` 写入 `C05-emits/`。
3. **G04 双语句长算子清洗与反向事实终审**：
   - 执行 `./gewu.command semc gate --scope <Scope> --package <EMT_ID> --id G04 --mode check`（与全局共享 `./gewu.command semc tool md_style check-prose` 同源核验中英套话黑名单与句长/词数标准差）。
   - `O2` 档导出 `review-pack --focused`（自动免审继承 `G03` 已过卡片），交独立只读探针按 `rubrics/g4-reverse-fact-diff.md` 执行反向事实比对并 `record-review`。
4. **定版与 `M03-exports` 纯净导出**：过门后调用 `python3 packs/bundle-export/scripts/bundle_export.py emit --domain-dir GewuCompile --scope <Scope> --package <EMT_ID>` 导出纯净 Markdown、A4 HTML、配图与溯源附录至 `M03-exports/`。
