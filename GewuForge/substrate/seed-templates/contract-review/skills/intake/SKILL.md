---
name: {{CLI_ALIAS}}-intake
description: 合同原件与常驻法规约束入库、分诊及 G1 核验技能。
---
# 合同与法规入库

1. **冷启动核查**：调用 `./gewu {{CLI_ALIAS}} status --scope <Case>` 与 `query --brief "<合同名称与对方主体>"`，核对在库 `LAW` 法规红线。
2. **入库切片**：在草稿台调用 `./gewu.command {{CLI_ALIAS}} tool doc2md` 提取 `00-dropzone/` 原件与配图，再通过 `put --type contract_doc --asset <草稿配图> --body-file -` 落盘合同切片，并用 `put --type legal_rule` 登记适用合规准则。
3. **G1 审阅**：确认配图图解已全部核销且无遗漏条款后，执行 `gate --id G1 --mode review-pack --focused` 与 `record-review`。
