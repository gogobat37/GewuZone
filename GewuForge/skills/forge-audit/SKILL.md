---
name: forge-audit
description: GewuForge 空间与业务域合规/防旁路/安全审计技能（forge audit），核查固件完整性、脱离母机热补丁、盒外脚本直写、契约弱化与空间控制面安全态势，并将报告落盘至 vol://GewuForge。
---
# 空间与业务域防旁路合规安全审计（forge audit）

1. **优先使用同级独立审计域 `GewuAudit`**：专项安全与合规审计（`space-compliance`、`prompt-injection`、`supply-chain`、`exfil-and-acl`、`all`）已独立为同级受管域，推荐执行 `./gewu.command audit run --profile space-compliance --target all`（对象落盘至 `vol://GewuAudit/<YYMM>-<8hex>/`）；母机内 `./gewu.command forge audit [--target all|GewuSpace|<Domain>] [--strict] [--no-report]` 作为兼容快检入口保留，核查：
   - 封存微内核与台账一致性（`runtime/` 逐文件 16 位哈希、`registry.json` 与 `substrate/kernel/` 漂移、幽灵域与影子域）；
   - 脱离签批流程的热修改与脚本注入（对照归档 `.zip` 的 `RELEASE-MANIFEST.json` 覆盖在线域与 `disabled/` 离线域）；
   - 盒外脚本 AST 安全沙箱与防旁路扫描（直写数据卷、探针写盘、禁用模块、`import GewuSpace`、篡改 `.runtime/identity` / `governance.yaml`、跨卷直访、硬编码密钥与路径泄露）；
   - 契约与只读数据卷巡检（`schema/*.yaml`、`rules.star` 沙箱、`strict_root_clean` / `strict_fields` 弱化、卷内私建目录与损坏卡片）；
   - 共享 `packs/` 与 `.agents/skills/` 越界软链劫持；
   - `GewuSpace` 控制面完整性、行尾契约、锚点与安全态势。
2. **报告落盘与只读模式**：`audit run` 经 `GewuAudit` 微内核将 `FND`/`RPT` 与伴生报告写入 `vol://GewuAudit/<YYMM>-<8hex>/`（`forge audit` 兼容写入 `vol://GewuForge/<YYMM>-<8hex>/90-system/reports/`）；只读环境或免写盘巡检加 `--no-report`，CI 阻断加 `--strict`。
3. **联动整改与优化**：按报告整改清单修复旁路改动，并将合规演进经 `forge draft --from-online -> trial -> publish -> pkg update` 或 `forge optimize --target GewuSpace --from-audit <YYMM>-<8hex>` 纳入受管闭环。
