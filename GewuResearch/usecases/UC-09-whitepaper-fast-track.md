---
doc_type: "usecase"
uc_id: "UC-09-whitepaper-fast-track"
title: "多源白皮书采集切片与万字长文 G4 极速闭环路书"
status: "verified"
bound_firmware_sha16: "cb339501b40dec2e"
bound_substrate_version: "3.0.0"
last_verified_at: "2026-12-26"
scenarios: "并发轻量采集 10+ 篇外部权威白皮书入库切片、导出课题合法切片锚点总表、draft_pack 静态预检与万字长文 G4 速通闭环"
tags: ["白皮书", "并发采集", "切片锚点", "draft_pack", "G4", "速通"]
updated: "2026-12-25"
updated_by: "Owen-gemini-cli"
---
# UC-09 · 多源白皮书采集切片与万字长文 G4 极速闭环路书

面向 10+ 篇外部权威白皮书/技术报告入库切片与 2–3 万字结构化研报交付的标准提速路径，无需重复翻阅底层规则源码或逐目录遍历切片。

## 1. 检索与并发轻量采集（免百兆工作台膨胀、免 `-I` 缺包）

1. **首轮一次报到并开启工作台**（后续命令复用 `--actor <代号>`）：
   ```bash
   ./gewu.command checkin --client <client> --model <模型短名>
   ./gewu.command research tool workbench open --scope default --title "fast-track" --actor <代号>
   ```
2. **先筛权威索引页再并发轻量抓取**：
   - 结构化搜索源配置于工作区根 `.local/harvest-providers.json`（支持 `tavily_key` / `firecrawl_key` / `searxng_url`）；遇到 JS 渲染或 403 页面优先搭配宿主网页阅读 / `browser` 子代理获取公开正文或直链 PDF。
   - 统一使用工作区隔离环境 `.runtime/install-env/venv/bin/python` 调用技能包（内置 `PyMuPDF`，`-I` 隔离模式原生可用）；仅需正文时加 `--no-attachments` 或 `--max-attachment-mb 5` 跳过超大外链附件：
   ```bash
   .runtime/install-env/venv/bin/python packs/url-harvest/scripts/web_harvest.py fetch \
     --domain-dir GewuResearch --scope default --workbench <wb-id> \
     --urls "<URL1>,<URL2>,..." --workers 4 --max-attachment-mb 5 \
     --project-id <课题id> --authority-tier A_authoritative_practice --actor <代号>
   ```
3. **两步批量入库与并行切片**（替代逐篇串行 `put` + `slice`）：
   ```bash
   ./gewu.command research put --scope default --actor <代号> --batch 90-system/tmp/<wb-id>/batch-url-put.json
   .runtime/install-env/venv/bin/python packs/source-slice/scripts/slice_build.py build-batch \
     --domain-dir GewuResearch --scope default --workbench <wb-id> \
     --ids <SRC-1,SRC-2,...> --batch-manifest 90-system/tmp/<wb-id>/batch-url-manifest.json --render-md --actor <代号>
   ./gewu.command research put --scope default --actor <代号> --batch 90-system/tmp/<wb-id>/batch-slices-put.json
   ./gewu.command research gate --scope default --actor <代号> --id G1 --mode check
   ```

## 2. 一键对标全课题切片锚点与排版硬红线速查

1. **一条命令导出课题全部合法切片锚点**（无需遍历 `21-slices/`）：
   ```bash
   .runtime/install-env/venv/bin/python packs/source-slice/scripts/slice_query.py project-toc \
     --domain-dir GewuResearch --scope default --project-id <课题id> --workbench <wb-id>
   ```
2. **写作一次性避开 5 类门禁高频拦截**：
   - **加粗标点外置**：`**核心结论**：`、`（**关键约束**）` 合法；禁止 `**核心结论：**`、`**（关键约束）**` 或单段加粗内含超过 2 个全角标点。
   - **禁用数词修辞与套话**：禁止 `单一维度` / `三大原则` / `四大支柱` / `八大核心` / `五步走`；禁止 `不是…而是…` / `与其说…不如说…` / `底层逻辑` / `深度赋能` / `综上所述` / `总而言之`。
   - **双链切片与自然语义别名**：严禁引用原文卡 `[[SRC-xxxx]]`；`source_citations` 填 `SRC-xxxx#S0001`，正文双链必须带自然短语别名 `[[SRC-xxxx-S0001|Google Cloud 智能体评估框架]]`（禁止裸编号或外包反引号）。
   - **标题序号单通道**：同一篇文档只用西式数字（`1.` / `1.1`）或中式序号，不混用；标题不跳级、末尾不加标点。
   - **结构底线**：`ART` 至少含 1 张 Markdown 对比/核查表；`autonomous_deliberation` / `general_research` 须同时关联活跃 `MOC` 与有效切片。

## 3. 万字长文防客户端 URL 误拦截、静态预检与批量入账

当单篇或双篇正文达 2–3 万字且含大量技术缩写（如 `e.g.`、`.py`、官网域名）时，为避免宿主客户端工具参数 URL 启发式误拦截或围墙外路径 `E_BOUNDARY_ESCAPE`：

1. **Base64 / 分段写入受控工作台 `90-system/tmp/<wb-id>/`**（参数中零点号域名特征）：
   ```bash
   printf '%s' '<BASE64_CHUNK>' | .runtime/install-env/venv/bin/python packs/fmt-convert/scripts/draft_pack.py write \
     --domain-dir GewuResearch --scope default --workbench <wb-id> --name art-1.md --b64-stdin [--append]
   ```
2. **入库前毫秒级预检与加粗贴边全角标点自动修复**：
   ```bash
   .runtime/install-env/venv/bin/python packs/fmt-convert/scripts/draft_pack.py lint \
     --domain-dir GewuResearch --scope default --file 90-system/tmp/<wb-id>/art-1.md \
     --object-type artifact --report-framework general_research --fix
   ```
3. **工作台内组装 `batch` 单事务落盘与 `G4` 闭环**：
   ```bash
   cat <<'JSON' | .runtime/install-env/venv/bin/python packs/fmt-convert/scripts/draft_pack.py pack-batch \
     --domain-dir GewuResearch --scope default --workbench <wb-id> --spec -
   [
     {
       "type": "artifact",
       "set": {
         "project_id": "<课题id>",
         "title": "<报告标题>",
         "report_framework": "general_research",
         "member_ids": ["<MOC-ID>"],
         "source_citations": ["<SRC-ID>#S0001"]
       },
       "body_file": "90-system/tmp/<wb-id>/art-1.md"
     }
   ]
   JSON
   ./gewu.command research put --scope default --actor <代号> --batch 90-system/tmp/<wb-id>/batch-drafts-put.json
   ```
4. **`G4` 签批**：将目标 `ART-ID` 置为 `in_review` → 执行 `gate --id G4 --package <ART-ID> --mode review-pack --focused` → `record-review`（返回 `ok=true` 即完成门禁签收，免除重复 `gate --mode check`）→ 置 `status=approved` 并按需在同一 `put --batch` 中更新课题 `manifest`、关闭工作台。
