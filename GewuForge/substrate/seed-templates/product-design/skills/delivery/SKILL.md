---
name: {{CLI_ALIAS}}-delivery
description: 页面唯一锚点、DAT 反例规则、离线 HTML 原型 G7 核验与 G8 冻结交接技能。
---
# 规格建模、原型核验与 G8 冻结

1. 建立 `PG`（声明全局唯一 `anchors`）与 `DAT`（末尾表格含拒绝反例），在 `PT` 中编写含对应 DOM `id` 的离线 HTML 原型。
2. 建立 `SPEC` 包纳入 `REQ` 与 `PG/DAT/PT`，执行 `gate --id G7 --package SPEC-xxxx --mode check` 自动触发原型锚点只读实测。
3. 盲审通过后执行 `gate --id G8 --package SPEC-xxxx --mode human-signoff` 完成基线冻结出包。
