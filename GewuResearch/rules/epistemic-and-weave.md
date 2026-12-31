# 认识论原子萃取、`==@书签==` 解答、冷冻代谢与知识织网规范

## 1. 思维模型周期表与原子卡（`ATM`）写作原则

每个任务下的 `G04-atoms/` 与 `G05-moc/` 遵循 **元素周期表定律**（`schema/methodology.yaml` 收录 6 域 28 个正交单体模型并兼容存量 ID，完整定义见 [UC-06](../usecases/UC-06-epistemic-distillation-and-lenses.md)）：萃取与织网按需动态化合 `1–2` 个模型组织视角，禁造伪模型或借视角扭曲事实。

1. **一卡一主张与自由论证**：标题与摘要点明可独立引用的判断（消解代词，禁照搬切片标题或纯编号）；正文给依据、推理与适用边界，**按内容自选自然段或小标题**（禁固定三段模板），证据不足标明止步边界。
2. **认识论四分法**（`epistemic_type`）：`OBJ` 写条款/实测及条件（区分规范与实测）；`SUB` 写谁在何目标约束下取舍及反转条件；`SYN` 对照多源区分事实、推论与共同前提；`HYP` 提待证解释、预测、对照方法及 `falsification_cond`。
3. **切片封口与单向溯源**：来源切完 `G03-slices/` 即封口只读，开放萃取仅围绕切片展开；先建「事实 → 切片锚点」映射，精选高密度命题（禁复制切片或按目录拆段）；YAML 用 `source_citations: ["SRC-xxxx#S0001"]`，文末 `## 参考来源与知识库索引` 采写法 A 列表式切片双链，禁读引 `G02-source/` 原文 `SRC-` 卡。

## 2. 多 Subagent 并行萃取与 `_inactive/` 冷冻代谢

1. **并行萃取与集中消重**（Map-Reduce）：多源或多批（`slice_query.py route-plan`）场景下，主 Agent 拉取活跃 `ATM` 快照后并发派发只读 Subagent 读互不重叠切片并输出候选 JSON（禁直接写盘）；主 Agent 跨批消重后经单次 `research put --scope <任务目录> --batch -` 提交至 `G04-atoms/`。
2. **冷冻隔离代谢**：替代（`supersedes: "<旧ATM>"`）、合流或证伪时更新在线引用，对旧卡执行 `./gewu.command research trash --scope <任务目录> --id <旧ID> --mode offline --note "<原因>"` 移入 `_inactive/`（恢复用 `--mode restore`）。

## 3. 文档 `==@书签==` 查证与 `put --replace-span` 回写

1. 用 `python3 packs/graph-search/scripts/graph_search.py grep --domain-dir GewuResearch --scope <任务目录> --pattern "==@" --include-source --include-workbench` 定位书签并用 `research query --scope <任务目录> --id <ID>` 取 `approval_sha256`。
2. 并发派发只读 Subagent 先搜库内再联网查证；主 Agent 经 `research put --scope <任务目录> --batch -` 同事务建 `slip` 并回写 `replace_span`（已切片 `SRC` 随后跑 `slice_build.py build --preserve-ids --render-md` 重挂 `slices_dir`）。

## 4. 双链自愈、`MOC` 宏观叙事与 `ART` 按包闭环

1. **双链自愈更名**：执行 `./gewu.command research put --scope <任务目录> --id <ID> --set "title=<新标题>"`，微内核自动重命名并自愈全库入站双链。
2. **`MOC` 宏观叙事与确定性编织**：**综述优先于索引**（见 [UC-07](../usecases/UC-07-moc-weaving-and-roaming.md)）。用 `graph_search.py unlinked` 查成熟簇（`>= 3` 张）与雏形簇（2 张先补交叉标签），策划交叉标签精选 3–5 张 `ATM`；经 `graph_search.py moc-weave --dry-run` 预演并合成受管折叠块 `<!-- research:moc-index:start --> ... <!-- research:moc-index:end -->`（L1–L3 分层 + L4 安全 `mermaid` + `closure_signals`）。多簇并行派发只读 Subagent 实读 `ATM` 与切片，在折叠块前选 1–2 个模型成文（`[[目标全名|句中自然短语]]`），末章 `## 逻辑闭环评估与扩展研究建议` 结合 `closure_signals` 交代已证、缺口与 2–4 条扩展建议；刷新传 `--moc-id` 仅换受管块保外部散文，不回写原子卡 YAML。
3. **快慢双轨与 `ART` 按包闭环**：`status` 与 `gate --id G01..G06|G04F` 均可传 `--package <PRJ-ID|课题id|ART-ID>` 仅校验本交付包因果闭包；`interactive_focus` 经快轨 `G03 -> G04F -> G06` 由切片与 `INQ` 直出 `ART`，`autonomous_deliberation` 与 `general_research` 经慢轨 `G03 -> G04 -> G05 -> G06` 完成 `ATM` 与 `MOC` 后按 `--package <ART-ID>` 过 `G06`。
