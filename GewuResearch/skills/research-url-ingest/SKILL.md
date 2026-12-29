---
name: research-url-ingest
description: GewuResearch 受控 URL 并发轻量抓取（packs/url-harvest SSRF 防护、附件体积限流、四态分流）、批量入库与并行切片入账技能。
---
# 受控 URL 并发抓取、轻量限流与批量切片入账（`research-url-ingest`）

## 1. 并发轻量抓取与批量入账流水线

- **批量或单条 URL 并发抓取至工作台**（默认复用当前环境 `python3` 的 `PyMuPDF` 转译直链 PDF；仅需正文时加 `--no-attachments` 或 `--max-attachment-mb 5` 避免顺带下载百兆外链附件）：
  ```bash
  ./gewu.command research tool workbench open --scope <任务目录> --title "url-ingest"
  python3 packs/url-harvest/scripts/web_harvest.py fetch --domain-dir GewuResearch --scope <任务目录> --workbench <wb-id> --urls "<URL1>,<URL2>" --workers 4 --max-attachment-mb 5 [--no-attachments] [--project-id <任务目录>] [--authority-tier A_authoritative_practice]
  ```
- **批量抓取 `G01-dropzone/` 内的 URL 清单文件**（支持 `.url` / `.urls` / `.txt` / `.md` 清单）：
  ```bash
  python3 packs/url-harvest/scripts/web_harvest.py fetch --domain-dir GewuResearch --scope <任务目录> --workbench <wb-id> --dropzone --workers 4 --max-attachment-mb 5
  ```
- **单事务批量入账与并行语义切片挂载**（将多篇 `SRC` 串行往返压缩为 2 次批量提交）：
  ```bash
  ./gewu.command research put --scope <任务目录> --batch S10-system/tmp/<wb-id>/batch-url-put.json
  python3 packs/source-slice/scripts/slice_build.py build-batch --domain-dir GewuResearch --scope <任务目录> --workbench <wb-id> --ids <SRC-1,SRC-2,...> --batch-manifest S10-system/tmp/<wb-id>/batch-url-manifest.json --render-md
  ./gewu.command research put --scope <任务目录> --batch S10-system/tmp/<wb-id>/batch-slices-put.json
  ```

## 2. 四态分流与 Agent 下一级爬取决策

1. **`nav_index`**（目录导航页）：暂不入库，返回 `extracted_links` 交 Agent 精选目标白皮书/文档链接后再调用 `fetch`。
2. **`thin_with_links`**（`< 300` 字但含链接）：暂不入库，返回 `extracted_links` 交 Agent 判断是否按 `--depth 2..3` 下钻。
3. **`discarded_invalid`**（`< 300` 字且无链接）：直接舍弃，不混入 `G02-source/`。
4. **`ok`**（实质正文）：自动生成 `body.md`、`origin_file`、可选 `assets_dir` 并汇总写入 `batch-url-put.json` 供批量入账。
