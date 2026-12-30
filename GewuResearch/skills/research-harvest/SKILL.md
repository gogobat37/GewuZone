---
name: research-harvest
description: GewuResearch 多源资料收集、自带网络与论文搜索工具协同及 packs/url-harvest 波次断点续采技能。
---
# 波次权威检索与宿主工具协同（`research-harvest`）

## 1. 主 Agent 直接收集与证据止损

1. **自带网络与学术工具协同**：宿主联网搜索、网页抓取或论文下载工具可与 `packs/url-harvest` 互补；权威链接可传入 `fetch` 分流（自动同步下载正文图片与文档附件），下载的 PDF 或技术文档放 `00-dropzone/<课题>/` 后转译入账。
2. **按 INQ 问题止损**：主 Agent 直接筛选和采集，默认不调用 Subagent、不做并行交接。核心问题已有足够证据即停止扩展搜索；实际用于结论与核查的资料全部入库、归档原件与附件并挂载 `slices_dir` 完整切片，弃用低信噪比候选无需堆入文库。
3. **抓取受阻换路（保原文完整度）**：内置采集器遇到 `E_SSL_CERT_VERIFY_FAILED`、`E_TLS_OR_PROXY_RESET`、403 或正文失败时，可改用宿主网页阅读能力（如 `web_fetch`）取得**公开完整原文**，先落盘到 `M02-workbench/`（附来源 URL 与采集日期）再走 `fmt_convert` 归档入库与切片，**严禁只落要点摘录充当 `S10-system/archives` 原件**；不得绕过 Research 入库和切片门禁。若同一平台工具连续 2 次报 `E_KERNEL_INTERNAL` 等内部错误，应立即停手向人类汇报根因，避免继续盲试耗尽上下文。

## 2. 零 LLM 波次检索与 `S10-system/tmp/wb-*` 检查点

`packs/url-harvest/scripts/web_harvest.py` 仅在 `S10-system/tmp/wb-*/` 工作台内执行搜索 I/O、SSRF 安全抓取（含图片与文档附件下载）与本地标准库 BM25 粗筛：

1. **开启工作台并发起波次检索**：
   ```bash
   ./gewu.command research tool workbench open --scope default --title "<课题>-harvest"
   python3 packs/url-harvest/scripts/web_harvest.py harvest --domain-dir GewuResearch --scope default --workbench <wb-id> --query "<核心检索式>" --top-k 8
   ```
2. **中断接班与按波次续采**：
   ```bash
   python3 packs/url-harvest/scripts/web_harvest.py status --domain-dir GewuResearch --scope default --workbench <wb-id>
   python3 packs/url-harvest/scripts/web_harvest.py resume --domain-dir GewuResearch --scope default --workbench <wb-id>
   ```

## 3. 语义精筛与微内核 `research put` 正式入账

1. 主 Agent 按信源权威性、内容相关性与适用边界筛选 `harvest` 候选片段；只有用户明确要求额外复核时才调用 Subagent。
2. 对精选 URL 执行 `web_harvest.py fetch --domain-dir GewuResearch --scope default --workbench <wb-id> --urls "<精选URL>"`，对返回 `staged_ok` 的草稿执行 `./gewu.command research put --scope default --type source --set project_id=<课题id> --set source_kind=url [--set asset_count=<N>] --body-file <body_file> --attach origin_file=<origin_file> [--attach assets_dir=<assets_dir>]` 正式入账，再通过 `slice_build.py build --render-md` 与 `--attach slices_dir=...` 挂载完整切片目录。
