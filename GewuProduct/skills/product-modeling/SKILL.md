---
name: product-modeling
description: Stage 6-7 业务模块（GRP）、页面主规格（PG）唯一锚点与工程非功能核对表、共享数据契约（DAT）可执行 JSON Schema（contract_schema）与无状态双套模拟数据建模技能。
---
# Stage 6–7 · 页面主规格（PG）、工程非功能边界与数据契约（DAT）可执行 Schema 建模

1. **模块与页面 `PG` 路由角色及唯一锚点建模**（`put --type page --template` 查看带非功能核对表的标准样板）：
   - 先经 `product search` 检索相关切片与已定案 `REQ`/`SCN`（禁读原文档 `.md`），按 `put --type grp|page|dat --template` 结构化撰写（`> [!abstract]` + 分条职责/字段守卫 + 核对表，文字通顺易读；所有新建 `GRP`/`CMP`/`PG`/`DAT` 卡片 `title` 均须带同类型唯一递增 2 位序号前缀 `01-<标题>`、`02-<标题>`...），先建 `GRP` 再建 `PG`；显式声明 `route_path`（供导出包生成 `route-role-anchor-matrix.json`）、`roles`（须有上游 `REQ`/`REF` 依据，零容忍无据脑补）与 `anchors`（跨页唯一 `data-gewu-anchor`）；
   - 正文写清首屏信息、主操作、空态、加载态、校验失败保留输入态，以及**工程非功能边界核对表**（动作级权限与行级过滤、防重复提交与重试兜底、性能响应目标与关键埋点；不适用项写 `N/A：原因`）；常规占位文案属可逆补全，草稿期可标 `[推断：...]` 并在 `G13` 前清零。
2. **黑白线框槽位声明**：选用 `wireframe_standard` 时，可在 `PG` 登记 `template_ref`（`list@1` / `detail@1` / `edit@1`）与 `slots`（`G12` `hooks/check_proto_dom.py` 自动核验）。
3. **数据与规则 `DAT` 可执行 JSON Schema 与业务边界反例双套样例**（`contract_schema`）：
   - 正文明确入参/出参结构、幂等并发、存量迁移回滚与末表拒绝反例；计费精度、状态机不变量与鉴权规则属**不可逆硬约束**，严禁靠 `[推断]` 猜值填表；编写 `acceptance.json` 反例时须逐项核对四类适用边界（不适用项写 `N/A：原因`）：① 数值精度/分账尾差/0 与超限极值；② 并发竞态/唯一启停/重复提交幂等；③ 非法状态跃迁/生效态删改/引用保护；④ 角色越权/直达 URL/停用与过期可见性；
   - `acc_fixture` 支持可选 `match` 弹性策略（`mode: "exact" | "subset"`、`ignore_keys`、`unordered_arrays`、`numeric_tolerance`、`schema_check: true`）；提供 `--schema <schema.json>` 时，`fixture_check.py validate` 自动硬校验双套样例与 Schema 的字段类型、必填项、枚举及数值区间一致，并经 `put --attach` 锁定 16 位 `contract_schema_sha256` 与 `fixture_revision`：
   ```sh
   python3 GewuProduct/tools/fixture_check.py template
   python3 GewuProduct/tools/fixture_check.py validate --scope "<产品名>" --workbench <wb-id> --id <DAT-ID> [--schema <schema.json>] --development <dev.json> --acceptance <acc.json>
   ./gewu.command product put --scope "<产品名>" --id <DAT-ID> \
     [--attach contract_schema=S10-system/tmp/<wb-id>/<DAT-ID>/schema.json] \
     --attach dev_fixture=S10-system/tmp/<wb-id>/<DAT-ID>/development.json \
     --attach acc_fixture=S10-system/tmp/<wb-id>/<DAT-ID>/acceptance.json
   ```
4. **建模四卡统一七态状态机、影响锥评估与语义阻尼**：
   - `CMP`、`PG`、`DAT`（及 `PT`）统一遵循 `[pending, in_review, confirmed, revising, frozen, offline, retired]` 七态状态机：建卡与修订在 `pending`/`revising` 态完成，提审 `G12` 前置 `--set status=in_review`，独立 Subagent 盲审通过后置 `--set status=confirmed`（`confirmed` 态受 `before_put` 写保护，改文必先切回 `revising`；`G13` 签批自动置 `frozen`，解冻恢复 `confirmed`）；
   - 修改上游前先跑 `slice_query.py impact` 与 `query --stale-only --mount-mode ro`；若上游微调未改变某张 `PG`/`DAT` 实质契约，执行 `put --id <PG/DAT-ID> --touch-fresh --trace "..."` 原地消警防雪崩。
