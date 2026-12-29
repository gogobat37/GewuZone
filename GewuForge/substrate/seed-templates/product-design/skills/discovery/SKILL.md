---
name: {{CLI_ALIAS}}-discovery
description: 产品来源入库、存量分诊、G4 业务场景还原与 G5 需求评审技能。
---
# 需求分诊、场景与 G5 评审

1. 首调 `status` 与 `query --brief "<需求>"` 判定 `new/modify/deprecate` 并核对活跃 `REF`。
2. 用 `put` 入库 `PRD/REF` 过 `G1`；再用 `put --batch -`（支持 `"$alias"`）拆解 `SCN` 过 `G4`。
3. 拆解 `REQ` 覆盖全部确认场景，经 `--resolve-question` 清零全产品疑问后完成 `G5` 盲审与人类签批。
