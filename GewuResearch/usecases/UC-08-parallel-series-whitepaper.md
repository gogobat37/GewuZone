---
doc_type: "usecase"
uc_id: "UC-08-parallel-series-whitepaper"
title: "多篇系列白皮书并发 Subagent 撰写、紧凑切片对标与七模块门禁一次过检路书"
status: "verified"
bound_firmware_sha16: "cb339501b40dec2e"
bound_substrate_version: "3.0.0"
last_verified_at: "2026-12-26"
scenarios: "撰写或改版 3 篇及以上系列白皮书/分册研报（60-workbench 或 30-artifacts）、避免主会话单线程串行耗时、抑制百片级课题 project-toc 超长回吐、逐节对齐七模块 CHK-01..24 与 md_style 零返修"
tags: ["白皮书", "多篇并行", "Subagent", "project-toc", "draft_pack", "60-workbench", "七模块", "避坑"]
updated: "2026-12-22"
updated_by: "Oscar-antigravity"
---
# UC-08 · 多篇系列白皮书并发 Subagent 撰写、紧凑切片对标与七模块门禁一次过检路书

面向 3–10 篇系列技术白皮书或多分册深度研报（总篇幅 5–10 万字级）的高速循证成文路径，将原本单会话串行 20+ 分钟的墙钟耗时压缩至 5 分钟级并实现零排版返修。

## 1. 两步零膨胀摸底：免 `ls` 列草稿与紧凑切片锚点提取

1. **纯只读列出 `60-workbench/` 既有草稿清单与行数**（无需绕过网关跑宿主 `ls/find`）：
   ```bash
   .runtime/install-env/venv/bin/python packs/graph-search/scripts/graph_search.py brief \
     --domain-dir GewuResearch --scope default --topic <课题id> --list-workbench
   ```
2. **百片级大课题用 `--compact` 或 `--filter` 获取切片锚点**（避免默认全表回吐 200+ KB 触发客户端截断与多轮分段重读）：
   ```bash
   # 先取每篇来源 1 行的切片范围总览（< 10 KB）
   .runtime/install-env/venv/bin/python packs/source-slice/scripts/slice_query.py project-toc \
     --domain-dir GewuResearch --scope default --project-id <课题id> --compact
   # 按分册主题定向提取精确切片锚点与实证基准
   .runtime/install-env/venv/bin/python packs/source-slice/scripts/slice_query.py project-toc \
     --domain-dir GewuResearch --scope default --project-id <课题id> --filter "<分册关键词>"
   ```

## 2. `1 -> N` 并发 Subagent 分篇撰写架构（严禁主会话串行硬写）

当待写或待改版分册数 `>= 3` 时，主 Agent 只承担“契约分发 + 终验汇总”，绝不在主上下文逐篇串行吐字：

1. **主 Agent 组装统一的分册写作任务包**（耗时 `1–2` 分钟）：
   - 锁定统一七模块骨架约束：主标题 `<= 18` 字符、副标题 `<= 35` 字符、版本与修订元数据、含 3–5 条量化结论的执行摘要、三角色阅读路径、第 1 章前 15% 零推销剪刀差破题、第 2 章专名框架 + 全景 Mermaid 图 + `Non-goals` 边界表、**第 3 章每个 `3.x` 平行小节均须配齐“核心判断 -> 运作步骤 -> 编号图表与导读 -> 异常防呆”四拍**、第 4 章带基线对比表 + 2 个实证场景、第 5 章三阶段路线 + 分角色动词清单、第 6 章方法论与 AI 协作透明声明 + 已知局限性 + 引用锚点。
   - 为每篇分册分配互不冲突的目标路径与专属 `SRC-xxxx#Sxxxx` 证据子集。
2. **同一回合并发启动 `N` 个独立 Subagent**（`1` 篇 `1` 个 Worker）：
   - 若落盘 `90-system/tmp/<wb-id>/` 准备入账 `30-artifacts/`：各 Subagent 只读生成正文与候选元数据返回主 Agent，由主 Agent 统一调 `draft_pack.py` 与单次 `research put --batch` 排他锁入账。
   - 若直接修订 `60-workbench/` 免检系列稿：各 Subagent 按独占文件名并行完稿并各自跑完预检。

## 3. 起笔即避开的 4 类高频排版与引文返修陷阱

1. **图题与表题加粗仅包编号**：统一写作 `**图 2-1**：全景分层架构图`、`**表 2-1**：职责与明确不做事项（Non-goals）矩阵`；**严禁整行图题加粗** `**图 2-1：...（Non-goals）...**`（一旦跨度内含超过 2 个全角标点即触发 `md_style` 报错）。
2. **括号与引号一律置出加粗外侧**：写作 `**清零**（-100%）`、`**宿主权限边界**（Tier 0 局限）：`；禁止 `**清零（-100%）**` 或理念长句整句加粗 `围绕“**A、B、C**”`。
3. **彻底避开 `数词 + 大 / 维` 定语与二元套话**：将 `两大业务域`、`五大共享包`、`六维专题`、`三维正交` 统一写为 `两个核心业务域`、`五套共享包`、`六类专题`、`三轴正交`；禁用 `不是…而是…`、`底层逻辑`、`深度赋能`、`综上所述`。
4. **交稿前单命令联跑免检草稿引文与排版图法三合一核验**（`md_style` 与 `mermaid_lint` 原生支持卷内相对路径与 `vol://` 句柄，外部数据卷免拼物理路径）：
   ```bash
   # 0) 一步直写课题 60-workbench 并同步外置加粗全角标点（可选）
   python3 packs/fmt-convert/scripts/draft_pack.py write \
     --domain-dir GewuResearch --scope default --to-project-workbench <课题id> --name <分册文件名.md> --fix
   # 1) 核验免检白皮书正文中全部 SRC-xxxx#Sxxxx 切片锚点真实性及排版红线
   python3 packs/fmt-convert/scripts/draft_pack.py lint \
     --domain-dir GewuResearch --scope default --mode workbench --fix \
     --file 50-projects/<课题id>/60-workbench/<分册文件名.md>
   # 2) 批量核验 md_style 与 Mermaid 闭合语法（支持卷内相对路径与 --actor）
   ./gewu.command research tool md_style check 50-projects/<课题id>/60-workbench/<分册文件名.md> --actor <代号>
   ./gewu.command research tool mermaid_lint --require 50-projects/<课题id>/60-workbench/<分册文件名.md> --actor <代号>
   ```
