---
name: forge-publish
description: GewuForge 净室定版、母机自发布（--self）、空间包独立身份与强制签批包策略（--bundle workspace / --space-name / --require-sealed / --deploy-to）及升级技能。
---
# 签批发布、空间封存自举与存量域微内核升级

1. **日常直改线上域 + 打包发布时漂移提醒与人类裁决**：
   - 日常改动业务域非 `runtime/` 自有资产（`DOMAIN.md`、`schema/`、`rules/`、`rubrics/`、`skills/`、`tools/`、`hooks/`、`AGENTS.md`）可直接修改线上域生效，无需每次小改重复打包；随时可用只读命令 `./gewu.command forge publish --check-drift [--target <Domain> | --with-domains A,B]` 核查线上与最新 `release` 差异。
   - 执行单域发布或工作区整包打包（`--bundle workspace --with-domains ...`）时，若线上域与已封存 `release` 不一致，系统自动暂停并返回 `E_ONLINE_RELEASE_DRIFT`（`GUARD: INPUT_REQUIRED`）明文列出差异文件，由人类决定：追加 `--adopt-online`（或 `--adopt-domains A,B`）采用线上版本自动执行 `draft --from-online -> certify -> publish` 认证打包新 `release`，或追加 `--use-release` 沿用已有定版。
2. **业务域与母机签批定版**：
   - 业务域：沙盘认证后执行 `./gewu.command forge publish --target <GewuDomain> --expected-sha <candidate_sha16> --by <签批人> --note "<授权指令>" [--pack-only]`，或经人类决策采用线上版本直接执行 `./gewu.command forge publish --target <GewuDomain> --adopt-online --by <签批人> --note "<授权指令>"`，产出 `G04-releases/vX/` 台账与 `G05-publish/<GewuDomain>-vX.zip`。
   - 母机自发布：在 `forge certify --self`（自动将 `std-ops/` 与 `packs/` 单真源镜像至 `substrate/*-catalog/`，正式环境须为 `release` 全量回归）达标后，执行 `./gewu.command forge publish --self --expected-sha <candidate_sha16> [--all | --pack-only] --by <签批人> --note "<授权指令>"`，产出 `G04-releases/vX/` 台账与 `G05-publish/GewuForge-vX.zip`；追加 `--all` 可一站式完成 `pkg update GewuForge`、全量在线域 `upgrade-substrate` 与受控资产重封。
   - 空间控制面独立发布：在 `forge certify --target GewuSpace` 达标后，执行 `./gewu.command forge publish --target GewuSpace --expected-sha <candidate_sha16> --by <签批人> --note "<授权指令>"`，产出 `G04-releases/vX/SPACE-RELEASE-MANIFEST.json` 与独立升级包 `G05-publish/GewuSpace-vX.zip`。
3. **发布纯净空间包**：`./gewu.command forge publish --bundle workspace [--with-domains A,B] [--adopt-online | --adopt-domains A | --use-release] [--space-name <新空间名>] [--require-sealed] [--deploy-to <目录>] --by <签批人> --note "<授权指令>"` 产出 `GewuWorkspace-bundle-vN.zip` 与 `GewuSpace/SPACE-BUNDLE-MANIFEST.json`。`--space-name` 在包内派生全新 `space_id` 与 `space_fingerprint`（零改动源工作区）；`--require-sealed` 强制全部预置域具备 `G04-releases/` 定版台账并在包内写入 `require_sealed_releases: true`，阻断未签批裸目录上线。
4. **空间包校验与部署自举**：`./gewu.command space verify-bundle <空间包.zip>` 只读校验完整性清单；`--deploy-to` 解包至工作区外空目录，自动执行 `pkg init`、`space doctor` 与各域 `capabilities` 冒烟，失败整体回滚。
5. **包管理验签与上下线**：`./gewu.command pkg verify | online | offline | update | delete` 默认强制要求带 `RELEASE-MANIFEST.json` 的正式 `.zip` 发行包（仅显式 `--dev-unsealed` 且空间未开启 `require_sealed_releases` 时允许开发态裸目录联调）。
6. **存量域与空间控制面原子升级**（`kernel` 变更强制人类批签）：所有流程中凡涉及修改 `kernel` 微内核源码（`substrate/kernel/` 或 `runtime/kernel/`），**必须先经人类亲自批签** `SYS` 工单前置审阅与母机自发布定版，严禁 Agent 凭自主授权绕过人类批签。母本 `substrate/kernel/` 经人类批签更新后，执行 `./gewu.command forge upgrade-substrate --target <GewuDomain>` 原子替换 `runtime/`；空间控制面升级执行 `./gewu.command forge upgrade-substrate --space [--from <GewuSpace-vX.zip>] [--target-workspace <dir>]`，保留目标空间身份、策略、台账与数据卷并在冒烟失败时完整回滚。
