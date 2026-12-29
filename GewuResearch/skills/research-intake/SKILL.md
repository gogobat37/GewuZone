---
name: research-intake
description: GewuResearch G01-G02 投递区（G01-dropzone）泛化无损净化转译入账（任意原文格式零误报入库至 G02-source 并清空 G01-dropzone）与 M02-workbench 草稿收编技能。
---
# 投递区泛化无损转译入账与 `M02-workbench` 草稿收编（`research-intake`）

## 1. 双层语义保真净化与分流转译入账（`G01` → `G02`）

1. **双层泛化净化机制**（任意外部原文免手改直入）：
   - `packs/fmt-convert`（`fmt_sanitize.py`）与 `before_put_source` 协同对任意外部原文执行**不改语义的格式规范化**：外源嵌套 YAML 头转为 ```` ```yaml ```` 块、4 空格缩进围栏对齐、Mermaid `<...>` 与裸括号自动转写或降级 `text` 围栏、外源 `dataviewjs` 围栏自动降级 `text` 防注入、单反引号双链 `` `[[...]]` `` 与裸示例 `[[...]]` / `{{变量}}` / `<!-- gewu:auto:... -->` 升级为安全行内代码、归档图片统一规范为 `![[S10-system/assets/{id}-{slug}/{file}]]` 双链嵌入、未归档相对图片与宿主机路径前缀无损转写为 `/‹Users›/`、`/‹Volumes›/`，且 `SRC` 豁免 `待补充` / `TBD` 拦截；保留 `==@书签==`，原始字节流原样归档于 `S10-system/archives/`。
2. **开启工作台、转译入账与切片挂载**（投递文件位于当前任务的 `G01-dropzone/`；`convert-batch` 默认执行幂等去重，超 `10` 篇自动启用并行转译）：
   ```bash
   ./gewu.command research tool workbench open --scope <任务目录> --title "<任务名>"
   python3 packs/fmt-convert/scripts/fmt_convert.py convert-batch --domain-dir GewuResearch --scope <任务目录> --workbench <wb-id> --dir G01-dropzone
   ./gewu.command research put --scope <任务目录> --batch S10-system/tmp/<wb-id>/batch-put-01.json
   python3 packs/source-slice/scripts/slice_build.py build-batch --domain-dir GewuResearch --scope <任务目录> --workbench <wb-id> --ids <SRC-1,SRC-2,...> --render-md
   ./gewu.command research put --scope <任务目录> --batch S10-system/tmp/<wb-id>/batch-slices-put.json
   ```
   - 单篇精修入账支持 `fmt_convert.py convert` + `research put --scope <任务目录> --type source ... --attach origin_file=...` + `slice_build.py build`。
   - 对话简报可直接 `research put --scope <任务目录> --type source --set source_kind=interactive --set request_key="<幂等键>" ...` 经 `before_put_source` 自动净化入账并挂载 `slices_dir`。

## 2. `M02-workbench` 课题草稿一键收编

当前任务的 `M02-workbench/` 免检；收编时剥离无效双链后原子迁入 `G07-artifacts/`（加 `--keep-draft` 可保留原稿）：

```bash
./gewu.command research put --scope <任务目录> --type artifact --set report_framework=adopted_note --ingest-from "M02-workbench/草稿.md"
```
