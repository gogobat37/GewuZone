---
doc_type: "usecase"
uc_id: "UC-04-image-recognition"
title: "多格式文档入库、配图识别与图文争议处理路书"
status: "verified"
bound_firmware_sha16: "cb339501b40dec2e"
bound_substrate_version: "3.0.0"
last_verified_at: "2026-12-28"
scenarios: "多格式原件转译提取图片、put --asset 0644 收编、撰写独立图解、处理图文冲突挂疑"
tags: ["入库", "fmt_convert", "配图", "图解", "G01", "G04"]
updated: "2026-12-28"
updated_by: "Agent"
---
# UC-04：多格式文档入库、配图识别与图文争议处理路书

## 1. 适用场景与触发信号

- `G01-dropzone/` 收到含多张流程图、架构图或界面截图的 `DOCX` / `PPTX` / `XLSX` / `HTML` / `PDF` 原件或外部 URL。
- 需要将原件提取为带 `## S0001` 锚点的结构化 Markdown，并对配图补充独立文字图解与 `0644` 16 位哈希收编。

## 2. 高频损耗与直通对策

| 损耗点 | 常见误区 | 直通做法 |
| :--- | :--- | :--- |
| 在正式分区直接解压原件污染根目录 | 绕过草稿台落盘临时文件触发异常 | 统一调用 `python3 GewuProduct/tools/intake_dropzone.py ingest --scope "<产品名>" --actor <Agent>`，在工作台提取正文与配图后经微内核原子挂载至 `S10-system/archives/`、`S10-system/assets/` 与 `G03-slices/` |
| 原图未收编或跳过读图落盘 | 正文写本机绝对路径或仅抽取 `S10-system/assets/` 未写 `G04-figures/` | 抽取配图由微内核经媒体消毒（`0644`）挂载至 `S10-system/assets/<ID>-<slug>/`，并逐图阅读后调 `intake_dropzone.py figures` 落盘 `G04-figures/<ID>/FIG-<ID>-<stem>.md` 与 `index.json`（缺失将被 `G04` 算子拦截） |
| 图解敷衍导致下游看不懂条件 | 只写“见流程图”而未复述分支与异常 | 图解写清图型、角色、起点、分支条件与终态（关系清晰时配安全 Mermaid，禁 `<br/>`），遮住原图也能复述 |
| 发现图文冲突擅自拍板 | 在正文中自行二选一或残留辩论段落 | 确认非误读后将冲突写入 `open_questions`（标 `[D->G07]`），待人类裁决后用 `--resolve-question` 归档 `DEC` 并仅保留生效结论 |

## 3. 最短执行流水线与验收锚点

1. 执行一键入库：`python3 GewuProduct/tools/intake_dropzone.py ingest --scope "<产品名>" --actor <Agent>`（自动完成原件移入 `S10-system/archives/` → 转译 `.md` 至 `G02-source/` 并抽图至 `S10-system/assets/` → 切片至 `G03-slices/`）。
2. 若回执返回 `pending_figures`，多模态 Agent 逐图阅读 `S10-system/assets/` 配图，调用 `python3 GewuProduct/tools/intake_dropzone.py figures --scope "<产品名>" --id <PRD/REF> --payload - --actor <Agent>` 写入 `G04-figures/`。
3. 依次运行 `./gewu.command product gate --scope "<产品名>" --id G01|G02|G03|G04 --mode check` 完成纯算子过门；后续所有任务仅读取 `G03-slices/` 与 `G04-figures/`。
