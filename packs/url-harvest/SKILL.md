---
name: url-harvest
description: SSRF 防护并发网页下载、可选图片与限流附件本地化、四态内容分类、批量入库单生成与 BM25 波次断点续采无状态技能包。
---
# 受控并发网页抓取、轻量附件限流与批量入账（`packs/url-harvest`）

本技能包严格限定在 `90-system/tmp/wb-*` 临时工作台内完成网页并发下载、相对路径补全、可选正文图片与限流文档附件本地化、四态分类、`batch-url-put.json` 批量入库单生成与断点记录，**零正式数据卷直写**。

## 1. 标准调用流水线

1. **波次检索与 BM25 预筛**（自动读取 `.local/harvest-providers.json` 或环境变量中的 `Tavily` / `Firecrawl` / `SearXNG` 配置）：
   - 先用 `./gewu.command <alias> tool workbench open --scope <Scope> --title "harvest"` 获取 `<wb-id>`；
   - 执行 `python3 packs/url-harvest/scripts/web_harvest.py harvest --domain-dir <Domain> --scope <Scope> --workbench <wb-id> --query "<检索词>" [--seed-urls "<url1,url2>"]`。
2. **并发轻量抓取、四态分类与批量入库单直出**：
   - 执行 `python3 packs/url-harvest/scripts/web_harvest.py fetch --domain-dir <Domain> --scope <Scope> --workbench <wb-id> --urls "<url1,url2>" [--workers 4] [--no-attachments] [--max-attachment-mb 5] [--no-images] [--min-image-px 120] [--min-image-bytes 2048] [--project-id <课题id>] [--authority-tier A_authoritative_practice]`；
   - **轻量抓取与小图过滤**：低于尺寸门限（默认 `120px` / `2048B`）的小图标与追踪像素自动跳过落盘并从正文中剔除图片引用；仅需正文时可加 `--no-attachments`（或 `--max-attachment-mb 5`），子进程自动复用隔离 `venv` 的 `PyMuPDF` 转译 PDF；
   - 自动全库单次预载去重（`duplicates` / `reused_ids`），并对所有 `staged_ok` 条目生成 `batch-url-put.json` 与 `batch-url-manifest.json`。
3. **单事务批量入账与断点恢复**：
   - 执行返回中的 `next_batch_put_command`（`./gewu.command <alias> put --scope "<Scope>" --batch 90-system/tmp/<wb-id>/batch-url-put.json`）一次入库全部来源卡；
   - 中断恢复执行 `web_harvest.py status | resume --domain-dir <Domain> --scope <Scope> --workbench <wb-id>`。
