---
name: forge-draft
description: GewuForge 新业务域 DOMAIN.md + schema/*.yaml 契约草拟、存量在线域受管导入（--from-online）、工具技能物化及静态 AST 与 style 核验技能。
---
# 新域契约与受管沙盘草案生成（draft）

1. **查询既有模板与路书**：调用 `./gewu.command forge query --usecase "造域"` 核对可用模板（`general-stage-gate` / `contract-review` / `product-design` / `ticket-collab`）与实战路书（[UC-01](../../usecases/UC-01-zero-code-domain-forging.md) · [UC-02 工作舱健壮性与上下文节俭路书](../../usecases/UC-02-workpod-design-and-optimization-playbook.md)）。
2. **新域生成、伴游交接或存量在线域受管导入**：
   - 模板造新域：执行 `./gewu.command forge draft --target <GewuDomain> --alias <alias> --title "<域名称>" --template <模板名> [--scope <YYMM>-<8hex>] [--tools ...] [--hooks ...]`（未传 `--scope` 时自动复用或分配 `<YYMM>-<8hex>` 工程对象）。
   - 承接沙盘试车归档包：执行 `./gewu.command forge draft --from-trial <YYMM>-<8hex> [--target <GewuDomain>] [--alias <alias>]`，校对 `60-exports/trial-bundle/trial-manifest.json` 16 位哈希并挂接黄金试车基准。
   - 存量演化域重认证导入：日常迭代可直接修改线上域非 `runtime/` 资产；需手工入沙盘调优时执行 `./gewu.command forge draft --target <GewuDomain> --from-online [--sync-catalog-tools]` 将在线域净室导入 `G03-sandbox/XX/domain_pkg`，注入最新 `substrate` 微内核固件并签发沙盘装配防伪令牌（也可在最终发布/打包时直接由 `forge publish --adopt-online` 自动串联导入与认证，严禁手写 `.sandbox-state.json` 或手工拼装 `G03-sandbox/`）。
   - 空间控制面草案装配：执行 `./gewu.command forge draft --target GewuSpace [--space-version <X.Y.Z>]`，在 `vol://GewuForge/<YYMM>-<8hex>/G03-sandbox/XX/space_pkg` 净室装配空间控制面并核验语法、行尾、零路径泄露、布尔开关对齐与运行时独立性。
3. **遵守分册体积、三层规则边界、命名防混淆与双档工具沙箱预算**：
   - 单源蓝图零重复计费：含 `blueprint.yaml` 的业务域修改蓝图后执行 `./gewu.command forge compile --target <GewuDomain>` 编译生成 `schema/*`（活跃已批签 `SYS` 工单覆盖该域时自动刷新 `seals/<Domain>.json`；编译产物自动豁免受控体积重复计费）。
   - 三层规则分工：重型文本扫描与格式净化归入入库前 `packs/`；单卡 `O(1)` 字段与状态守卫写在 `blueprint.yaml` 的 `starlark`；跨卡图谱与文件系统物理核查写在只读 `hooks/*.py`。
   - 命名与行数预算：自动校验 `naming_linter`；遵守 `layout <= 80 / meta <= 240 / lifecycle <= 120 / gates <= 160 / rules.star <= 300` 行、`Rubric <= 40` 行、`SKILL.md <= 50` 行；盒外脚本严禁直写正式数据卷，`declarative` 档保持 `0` 私有工具 + `<= 2` 只读 `hooks/*.py`，`assisted` 档自有脚本 `<= 6` 个且合计 `<= 800` 有效行，并用 `./gewu.command forge tool md_style check <file>` 核验排版。
