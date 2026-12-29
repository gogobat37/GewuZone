# GewuProduct 实战路书索引

> [!abstract] 沉淀本域真实任务中的高频踩坑对策与最短命令序列（免 `SYS` 工单持续维护，域升级时自动保留）。

## 1. 路书清单

<!-- forge:usecase-index -->
| 路书编号 | 标题 | 状态 | 绑定固件 | 适用触发信号 | 标签 | 最近更新 |
| :--- | :--- | :---: | :---: | :--- | :--- | :--- |
| `UC-01-cold-start` | [冷启动接手与存量增量分诊避坑路书](UC-01-cold-start.md) | `verified` | `cb339501b40dec2e` | 新对话接手产品、PM 口述或丢入文档提出新增/修改/删减需求、避免误建平行模块或漏核活跃 REF | `冷启动`, `存量分诊`, `Brownfield`, `REF`, `工作台` | 2026-12-28 |
| `UC-02-revision-and-recovery` | [退回返修、冻结解冻改版与断点恢复路书](UC-02-revision-and-recovery.md) | `verified` | `cb339501b40dec2e` | 评审被退回、修改已冻结 PG/DAT、上游局部修订触发 STALE、中途换 Agent 接班 | `返修`, `解冻改版`, `STALE`, `断点恢复`, `冻结` | 2026-12-28 |
| `UC-03-prototype-tours-and-views` | [交互原型复测、离线导览导出与双链视图避坑路书](UC-03-prototype-tours-and-views.md) | `verified` | `cb339501b40dec2e` | 编写 PG 锚点与离线 HTML 原型、通过 check_proto_dom 校验、编译离线导览、处理失焦校验与低视口布局 | `原型`, `锚点`, `导览`, `低视口`, `线框`, `双链视图` | 2026-12-28 |
| `UC-04-image-recognition` | [多格式文档入库、配图识别与图文争议处理路书](UC-04-image-recognition.md) | `verified` | `cb339501b40dec2e` | 多格式原件转译提取图片、put --asset 0644 收编、撰写独立图解、处理图文冲突挂疑 | `入库`, `fmt_convert`, `配图`, `图解`, `G01`, `G04` | 2026-12-28 |
| `UC-05-batch-and-focused-review` | [原子批量建卡、聚焦盲审收口与规格门禁直通路书](UC-05-batch-and-focused-review.md) | `verified` | `cb339501b40dec2e` | 批量创建 SCN/REQ/PG/DAT 卡片、使用 $alias 互引、多轮聚焦盲审防球门漂移、G08-G13 规格一次过门 | `批处理`, `聚焦盲审`, `carried_pass`, `G08`, `G12`, `G13` | 2026-12-28 |
| `UC-06-scene-req-cross-stage-evidence` | [跨阶段取证、DAT 双套盲测与研发交接闭环路书](UC-06-scene-req-cross-stage-evidence.md) | `verified` | `cb339501b40dec2e` | SCN/REQ 引用策略级共享条款、演练卷隔离实验、DAT 双套模拟数据盲测与自包含研发交接包 | `跨阶段取证`, `演练隔离`, `双套样例`, `研发交接`, `盲测` | 2026-12-28 |
<!-- /forge:usecase-index -->
