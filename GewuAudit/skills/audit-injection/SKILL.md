---
name: audit-injection
description: GewuAudit 提示词注入与指令隐写专项审计技能，扫描各域总纲、技能、路书、共享包与投递区文档中的隐藏劫持指令与外泄诱导。
---
# 提示词注入专项审计（audit-injection）

1. 执行 `./gewu.command audit run --profile prompt-injection --target all`（或指定单个 `--target <Domain>`）。
2. 核查检出的隐藏指令覆盖、角色劫持、Unicode 双向/零宽隐写字符、HTML 注释藏匿命令及凭据外泄诱导证据。
3. 将高危命中按 `FND` 卡片跟踪复测，直至全部关闭并通过 `G02`。
