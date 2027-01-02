---
name: research-report
description: GewuResearch G06 研究交付包（G06-artifacts/ART- role:package 与 FIG- 图解卡）按模式合成、长文防拦截预检批量入账与分层 SVG 配图收编技能。
---
# G06 交付包（`ART-`）合成、长文预检打包与快速闭环（`research-report`）

多来源白皮书或万字长文交付前可先查阅 [白皮书与长文深研速通路书](../../usecases/UC-09-whitepaper-fast-track.md)；`>= 3` 篇系列白皮书或多分册研报须按 [多篇系列白皮书并行写作路书](../../usecases/UC-08-parallel-series-whitepaper.md) 并发调度多个 Subagent 分篇撰写，禁止主会话单线程串行硬写。

## 1. 一步对标切片、多篇并行编排与入库前静态预检

1. **紧凑获取任务切片锚点与草稿清单**：优先加 `--compact` 或 `--filter "<关键词>"` 执行 `python3 packs/source-slice/scripts/slice_query.py project-toc --domain-dir GewuResearch --scope <任务目录> --compact`；列举 `M02-workbench` 草稿调用 `graph_search.py brief --domain-dir GewuResearch --scope <任务目录> --list-workbench`。
2. **多篇系列（`>= 3` 篇）并行分工**：主 Agent 先提取统一模板红线与各分册切片锚点子集，**并发派发独立 Subagent** 按篇并行起草并通过 `draft_pack.py lint [--mode workbench]` 自检，再由主 Agent 汇总单次 `put --scope <任务目录> --batch` 落盘至 `G06-artifacts/`。
3. **长文防参数拦截落稿与排版/引文预检**：
   ```bash
   python3 packs/fmt-convert/scripts/draft_pack.py write --domain-dir GewuResearch --scope <任务目录> --workbench <wb-id> --name art1.md --b64-stdin
   python3 packs/fmt-convert/scripts/draft_pack.py lint --domain-dir GewuResearch --scope <任务目录> --file S10-system/tmp/<wb-id>/art1.md [--mode card|workbench] --object-type artifact --report-framework <interactive_focus|autonomous_deliberation|general_research> --fix
   python3 packs/fmt-convert/scripts/draft_pack.py pack-batch --domain-dir GewuResearch --scope <任务目录> --workbench <wb-id> --spec S10-system/tmp/<wb-id>/spec.json
   ./gewu.command research put --scope <任务目录> --batch S10-system/tmp/<wb-id>/batch-drafts-put.json
   ```
4. **共同红线**：严禁读取或双链 `G02-source/` 原文 `SRC-` 卡；双链须用自然语义别名 `[[SRC-xxxx-S0001|句中短语]]`；加粗标记内侧禁贴全角标点且单段加粗禁超 2 个全角标点；至少含 1 张对比或核查表；修订已落盘长篇 `ART-` 时优先使用 `put --replace-span` / `--replace-section`。

## 2. 可选能力：分层可编辑 SVG 配图与 `FIG-*` 图解收编

参考 [SVG 配图规范](references/svg-figure-spec.md) 与 [design-flat-vector.md](references/design-flat-vector.md)，在工作台 `assets/` 子目录校验并收编纯色分层 `.svg` 至 `S10-system/assets/{id}-{slug}/`（`G06-artifacts/FIG-*` 图解说明卡配图同理，保持 `G02`–`G06` 纯文本；带 `asset_path` 的 `FIG-*` 卡须在正文嵌入 `![[S10-system/assets/{id}/{file}|标题]]`，`put` 时缺省自动补嵌并由 `invariant_figure` 强校验）：
```bash
python3 packs/fmt-convert/scripts/fmt_convert.py validate-svg S10-system/tmp/<wb-id>/assets/arch.svg
./gewu.command research put --scope <任务目录> --id <ART-ID> --set asset_count=1 --attach assets_dir=S10-system/tmp/<wb-id>/assets
```

## 3. `G06` 门禁核验与收尾清理

置 `status=in_review` → `gate --scope <任务目录> --id G06 --package <ART-ID> --mode review-pack --focused` → `record-review`（`self_checklist` 或异源只读 Subagent `subagent_blind`）→ 置 `status=approved`；结项收尾务必执行 `./gewu.command research tool workbench close --scope <任务目录> --id <wb-id>` 关闭临时工作台，避免残留未关闭的 `S10-system/tmp/wb-*`。若同一门禁或工具连续 2 次触发 `E_KERNEL_INTERNAL` 等平台内部异常，应立即停手向人类汇报，不再重复试错。
