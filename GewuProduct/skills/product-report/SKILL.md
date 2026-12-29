---
name: product-report
description: GewuProduct 问题反馈与改进诉求归口协同技能：统一通过工作区标准 GewuTicket（MSG / PROC 工单）跨主体登记、跟进与核销，不维护域内私有工单台账。
---
# 产品问题反馈与改进诉求协同（归口 `GewuTicket`）

1. **适用边界**：记录工具链异常、门禁规则反馈或跨阶段协作改进诉求时启用（正常业务产品需求请走 `product-intake` 或 `product-brief`）。本域不设私有报告存储，统一归口至标准协同域 `GewuTicket`。
2. **标准提报与查询命令**（传入稳定 `request_key` 自动防重幂等复用）：
   ```sh
   # 发起讨论或问题反馈通知（MSG 工单）
   ./gewu.command ticket put --scope "<产品名>" --actor <Agent或User> --type msg_ticket \
     --set title="<问题或改进简明标题>" --set request_key="rpt-<稳定键>" --body-file -

   # 开立需认领跟进的改进任务（PROC 工单）
   ./gewu.command ticket put --scope "<产品名>" --actor <Agent或User> --type proc_ticket \
     --set title="<改进任务标题>" --set request_key="proc-<稳定键>" --set to_agent="all" --body-file -

   # 查询当前产品作用域下的在途反馈单
   ./gewu.command ticket query --scope "<产品名>" --status open,in_progress,in_review,returned
   ```
3. **正文要素**：写清问题现象、复现命令、预期与实际行为或验收口径，严禁暴露宿主机绝对物理路径。
