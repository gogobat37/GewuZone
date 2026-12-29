---
doc_type: "usecase"
uc_id: "UC-04-workbench-patrol-and-proc-lifecycle"
title: "60-workbench 草稿一键收编、==@书签== 原子回写与两档图谱循证问答"
status: "verified"
bound_firmware_sha16: "cb339501b40dec2e"
bound_substrate_version: "3.0.0"
last_verified_at: "2026-12-26"
scenarios: "put --ingest-from 收编 60-workbench 草稿、put --replace-span 整理 ==@书签== 生成 SLP- 并原地回写、packs/graph-search 两档问答"
tags: ["workbench", "slip", "bookmark", "replace_span", "qa", "proc"]
updated: "2026-12-15"
updated_by: "Agent"
---
# UC-04 · 草稿一键收编、`==@书签==` 原子回写与两档图谱循证问答

> [!abstract] 串联 `unmanaged_dirs` 下的 `60-workbench` 人类自由草稿收编、文档 `==@书签==` 单事务建 `SLP-` 并原地回写 `==[[SLP卡片全名|alias]]==`、两档标准 Markdown 问答及按包独立闭环。

## 1. 标准执行路径

1. **整理文档中的 `==@书签==`**（库内检索 + 外网查证 -> 单事务建 `SLP-` + `replace_span` 原地回写）：
   - 定位书签：`python3 packs/graph-search/scripts/graph_search.py grep --domain-dir GewuResearch --scope default --pattern "==@" --include-source --include-workbench`
   - 读取目标卡片上下文与 `approval_sha256`：`./gewu.command research query --scope default --id <SRC-ID>`
   - 先跑 `graph_search.py search --query "<书签>"` 搜库内再联网查证成文，经 `./gewu.command research put --scope default --batch -` 原子落盘并回写：
     ```json
     [
       {"alias": "$slp1", "type": "slip", "topic": "<课题>", "title": "<解答标题>", "source_citations": ["`<SRC-ID>`#S0001"], "body": "# <解答标题>\n\n 完整解答正文。\n"},
       {"id": "`<SRC-ID>`", "expected_sha": "`<approval_sha256>`", "replace_span": [{"old": "==@书签==", "new": "==[[$slp1|alias]]==", "occurrence": 1}]}
     ]
     ```
2. **收编 `60-workbench` 人类草稿入库**：
   ```bash
   ./gewu.command research put --scope default --type artifact --set "topic=<课题>" --set report_framework=adopted_note --ingest-from "60-workbench/<草稿名.md>"
   ```
3. **两档图谱检索并在客户端输出标准 Markdown**（禁堆砌索引、客户端禁输出 `[[...]]` 双链）：
   - 默认一档：`python3 packs/graph-search/scripts/graph_search.py search --domain-dir GewuResearch --scope default --query "<问题>"`
   - 深度二档：`python3 packs/graph-search/scripts/graph_search.py search --domain-dir GewuResearch --scope default --mode deep --query "<问题>"`
4. **按交付包独立核验与长任务 Git 提交闭环**：
   - 核验状态：`./gewu.command research status --scope default [--package <ART-ID>]`
   - 长任务（`>= 3` 门禁或 `> 30` 文件）在 `GewuTicket` `PROC` 认领后与结单前各执行一次 `./gewu.command research tool volume_git commit`。
