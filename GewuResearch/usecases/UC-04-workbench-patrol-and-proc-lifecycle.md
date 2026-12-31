---
doc_type: "usecase"
uc_id: "UC-04-workbench-patrol-and-proc-lifecycle"
title: "M02-workbench 草稿一键收编与两档图谱循证问答"
status: "verified"
bound_firmware_sha16: "cb339501b40dec2e"
bound_substrate_version: "3.0.0"
last_verified_at: "2026-12-31"
scenarios: "put --ingest-from 收编 M02-workbench 草稿、packs/graph-search 两档循证问答与按交付包独立闭环"
tags: ["workbench", "qa", "proc"]
updated: "2026-12-31"
updated_by: "Lyra-antigravity"
---
# UC-04 · 草稿一键收编与两档图谱循证问答

> [!abstract] 串联 `M02-workbench` 人类自由草稿收编、两档标准 Markdown 问答及按交付包独立闭环。

## 1. 标准执行路径

1. **收编 `M02-workbench` 人类草稿入库**：
   ```bash
   ./gewu.command research put --scope <任务目录> --type artifact --set "topic=<课题>" --set report_framework=adopted_note --ingest-from "M02-workbench/<草稿名.md>"
   ```
2. **两档图谱检索并在客户端输出标准 Markdown**（禁堆砌索引、客户端禁输出 `[[...]]` 双链）：
   - 默认一档：`python3 packs/graph-search/scripts/graph_search.py search --domain-dir GewuResearch --scope <任务目录> --query "<问题>"`
   - 深度二档：`python3 packs/graph-search/scripts/graph_search.py search --domain-dir GewuResearch --scope <任务目录> --mode deep --query "<问题>"`
3. **按交付包独立核验与长任务 Git 提交闭环**：
   - 核验状态：`./gewu.command research status --scope <任务目录> [--package <ART-ID>]`
   - 长任务（`>= 3` 门禁或 `> 30` 文件）在 `GewuTicket` `PROC` 认领后与结单前各执行一次 `./gewu.command research tool volume_git commit`。
