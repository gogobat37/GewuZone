# G06 门禁审阅标准单：存量分诊、业务场景原位收敛、独立复核与确认（G06a / G06b / G06）

1. **存量分诊、上游定案与场景原位状态收敛**：上游活跃 `STG` 均已置为 `status=confirmed`，已通过微内核 `query --brief` 完成绿地/棕地分诊，活跃 `SCN` 已在 `G06-scenario/` 原位从 `pending`/`revising` 推进至 `in_review` 提审（盲审通过后置 `confirmed` 定案，定案后改文须先切 `revising`）；每张 `SCN` 写清触发角色、前置条件、正常路径、异常恢复与可观察终态，`steps` 采用跨页锚点扁平格式（含多分支状态机时配闭合 Mermaid 图，禁 `<br/>` / `<script>`）。
2. **声明式切片行定位、三层认识论与冲突缺口挑战**：关键边界通过 `upstream_ids` 与 `source_citations`（如 `PRD-xxxx#S0001:L10-L18`）挂载精确原文切片，正文双链采用 `[[PRD-xxxx-S0001]]` 或 `[[PRD-xxxx-S0001#L10-L18]]` 并统一置于每个自然段末尾（保持叙事连贯流畅、无拼凑感，严禁回链完整来源原件）；确认 `SCN` 按角色前提、分步主路径/异常恢复与可观察终态结构化排版且叙述顺畅易懂；独立审阅 Subagent（支持 `--shards N` + `record-review --partial` 并行分片）仅通过 `product search` 对照切片、图解与已确认 `STG` 排查矛盾冲突（禁读原文档 `.md`）、无依据私自设定的不可逆角色/状态跃迁、信息缺口与可证伪反例（`counterexample`）。
3. **聚焦盲审与争议外置**：第 2–3 轮采用 `gate --mode review-pack --focused` 锁定未变已过卡（`carried_pass`）；未决冲突或不可逆信息缺口已写入 `open_questions`（可标 `[D->G07]` 并关联 `DEC` 裁决记录），可逆体验默认项若存在须显式标 `[推断：依据与默认假设]`。
