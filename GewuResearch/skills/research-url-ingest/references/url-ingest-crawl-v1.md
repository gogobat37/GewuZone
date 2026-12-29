# 契约：下载文档与网页四态分流、插图本地化与有限深爬规范（`gewu.url-ingest-crawl/2`）

规范 `packs/url-harvest/scripts/web_harvest.py fetch|resume` 与 `packs/fmt-convert/scripts/fmt_convert.py convert` 抓取或转译外部网页与文档时的四态分流、1 至 3 层有限深爬及插图归档纪律。

## 1. 算子四态检查顺序（`classify_downloaded_content`）

算子依次计算去链接净正文字数（`prose_chars`）、非锚文本净字数（`non_link_prose_chars`）、链接行占比与有效链接列表（`extracted_links`，上限 `30` 条）：

1. **目录导航页拦截**（`status = "nav_index"`）：有效链接 `>= 4` 且满足链接行占比 `>= 0.45`、非锚文本净字数 `< max(min_chars, link_count * 30)` 或 `prose_chars < link_count * 40` 时暂不入库，返回 `agent_decision_required: true` 与 `extracted_links` 交 Agent 决策是否下钻。
2. **`300` 字净正文阈值**（`min_chars = 300`）：
   - `prose_chars < 300` 且 `link_count > 0` 返回 `thin_with_links` 与 `extracted_links` 交 Agent 判断；
   - `prose_chars < 300` 且 `link_count == 0` 返回 `discarded_invalid` 直接舍弃。
3. **实质正文与附件本地化**（`status = "ok"`）：非导航页且 `prose_chars >= 300` 时，在 `90-system/tmp/<wb-id>/` 生成规范化 `body.md`、`origin_file` 与本地化附件目录 `assets/`（重写指向 `90-system/assets/{{id}}-{slug}/<文件名>`，落盘后 `20-library/` 仅保留 `.md` 纯文本），供主 Agent 入账并挂载 `slices_dir`；默认不视觉读图，仅按用户显式指令读图补写图解。

## 2. 1 至 3 层受控深爬纪律（`--depth 1..3`）

`web_harvest.py fetch|resume` 强制限制 `--depth 1..3`；返回 `[INGEST_GATE: AGENT_DECIDE_NEXT_LEVEL (depth=d/3)]` 时仅挑选与当前课题直接相关的链接发起 `--depth d+1` 摄取，抵达第 3 层（`DEPTH_CAP_REACHED`）即停止下钻。
