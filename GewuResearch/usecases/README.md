# GewuResearch 实战路书索引

> [!abstract] 沉淀本域真实任务中的高频踩坑对策与最短命令序列（免 `SYS` 工单持续维护，域升级时自动保留）。

## 1. 路书清单

<!-- forge:usecase-index -->
| 路书编号 | 标题 | 状态 | 绑定固件 | 适用触发信号 | 标签 | 最近更新 |
| :--- | :--- | :---: | :---: | :--- | :--- | :--- |
| `UC-01-wave-harvest-and-resume` | [冷启动课题拆解、波次采集与四态分流伴生入账闭环](UC-01-wave-harvest-and-resume.md) | `verified` | `cb339501b40dec2e` | 在 90-system/tmp/wb-* 中拆解课题与波次检索，通过 packs/fmt-convert 与 packs/url-harvest 四态分流转译并本地化图片与文档附件，经 research put 入账并挂载 assets_dir 与 slices_dir | `冷启动`, `课题调研`, `波次采集`, `断点接班`, `url-harvest`, `文档入库` | 2026-12-15 |
| `UC-02-methodology-self-bootstrapping` | [以通用深研母方法自举演化新专业报告方法论](UC-02-methodology-self-bootstrapping.md) | `verified` | `cb339501b40dec2e` | 在 GewuResearch 中用 general_research 母框架深研并去仪式化提纯新方法论，按 ART- 交付包独立闭环过 G4 并导出报告 | `方法论自举`, `新增研报框架`, `去仪式化剪枝`, `autonomous_deliberation`, `general_research` | 2026-12-15 |
| `UC-03-atomic-metabolism-and-vfs-links` | [原子卡片更新代谢、_inactive 冷冻隔离、双链自愈更名与课题重漫游](UC-03-atomic-metabolism-and-vfs-links.md) | `verified` | `cb339501b40dec2e` | 新实证修正旧原子卡、假说转正或证伪、trash --mode offline 冷冻旧卡、graph_search unlinked 重漫游生成含 Mermaid 的新 MOC | `代谢`, `冷冻隔离`, `双链自愈`, `moc`, `mermaid`, `unlinked` | 2026-12-15 |
| `UC-04-workbench-patrol-and-proc-lifecycle` | [60-workbench 草稿一键收编、==@书签== 原子回写与两档图谱循证问答](UC-04-workbench-patrol-and-proc-lifecycle.md) | `verified` | `cb339501b40dec2e` | put --ingest-from 收编 60-workbench 草稿、put --replace-span 整理 ==@书签== 生成 SLP- 并原地回写、packs/graph-search 两档问答 | `workbench`, `slip`, `bookmark`, `replace_span`, `qa`, `proc` | 2026-12-15 |
| `UC-05-card-status-transition-and-ops-boundary` | [卡片状态迁移（put --id --set status）、ops 运维边界与 enforce 身份报到速查](UC-05-card-status-transition-and-ops-boundary.md) | `verified` | `cb339501b40dec2e` | 修改 INQ/PRJ/ART/ATM/MOC 卡片状态（awaiting_feedback、confirmed、in_review、completed）、区分 put --id 与 ops --mode、避开 ops --id 触发 GUARD: PARAM_FIX、identity_mode enforce 冷启动 checkin | `状态迁移`, `put`, `ops`, `PARAM_FIX`, `awaiting_feedback`, `checkin`, `identity`, `避坑` | 2026-12-20 |
| `UC-06-epistemic-distillation-and-lenses` | [认识论原子萃取方法论、6 域 28 思维模型周期表与双轨评审实战路书](UC-06-epistemic-distillation-and-lenses.md) | `verified` | `cb339501b40dec2e` | 原子卡自由论证写作、OBJ/SUB/SYN/HYP 认识论四分法、思维模型周期表与运行时动态化合、先建证据映射再萃取、精选高密度命题、跨多源 SYN 精确切片溯源、MOC 围绕问题成文与自评反证法 | `萃取`, `原子卡`, `思维模型`, `周期表`, `图尔敏`, `认识论`, `MOC`, `盲审`, `自评反证` | 2026-12-20 |
| `UC-07-moc-weaving-and-roaming` | [MOC 自主漫游发现、确定性编织（moc-weave）与无损刷新路书](UC-07-moc-weaving-and-roaming.md) | `verified` | `cb339501b40dec2e` | 从活跃原子卡群自主漫游发现成熟簇与雏形簇、用交叉标签策划多张 MOC、通过 graph_search.py moc-weave 预演与合成 L1-L3 分层和 L4 安全 Mermaid 折叠索引、撰写综述与闭环建议、刷新已有 MOC 无损保留人类与 Agent 散文 | `MOC`, `织网`, `漫游`, `moc-weave`, `unlinked`, `mermaid`, `逻辑闭环`, `单向图谱` | 2026-12-20 |
| `UC-08-parallel-series-whitepaper` | [多篇系列白皮书并发 Subagent 撰写、紧凑切片对标与七模块门禁一次过检路书](UC-08-parallel-series-whitepaper.md) | `verified` | `cb339501b40dec2e` | 撰写或改版 3 篇及以上系列白皮书/分册研报（60-workbench 或 30-artifacts）、避免主会话单线程串行耗时、抑制百片级课题 project-toc 超长回吐、逐节对齐七模块 CHK-01..24 与 md_style 零返修 | `白皮书`, `多篇并行`, `Subagent`, `project-toc`, `draft_pack`, `60-workbench`, `七模块`, `避坑` | 2026-12-22 |
| `UC-09-whitepaper-fast-track` | [多源白皮书采集切片与万字长文 G4 极速闭环路书](UC-09-whitepaper-fast-track.md) | `verified` | `cb339501b40dec2e` | 并发轻量采集 10+ 篇外部权威白皮书入库切片、导出课题合法切片锚点总表、draft_pack 静态预检与万字长文 G4 速通闭环 | `白皮书`, `并发采集`, `切片锚点`, `draft_pack`, `G4`, `速通` | 2026-12-25 |
| `UC-90-diag-remediation` | [诊断试车高频摩擦与走查避坑路书](UC-90-diag-remediation.md) | `verified` | `cb339501b40dec2e` | 诊断试车避坑与门禁返修收敛 | `诊断`, `避坑`, `门禁` | 2026-12-16 |
<!-- /forge:usecase-index -->
