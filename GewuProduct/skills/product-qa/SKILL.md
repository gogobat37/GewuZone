---
name: product-qa
description: 产品查库与循证问答技能：零写盘联合检索 PRD/REF 语义切片（packs/source-slice）与 12 类正式设计卡片（query）、按行核对引文与追踪切片级 STALE 因果子图（兼容 ro 只读挂载）。
---
# 产品查库、语义切片联合检索与影响分析

1. **切片与正式卡片零写盘联合检索**（只读 `packs/source-slice` + 微内核 `query --mount-mode ro`；对已切片来源**一律通过 `G03-slices/<ID>-TOC.md`、`G03-slices/<ID>-Sxxxx.md`、`slice_query.py` 与 `G04-figures/FIG-*.md` 检索精读**，无用户明确指令**禁止读取 `<ID>-<slug>.md` 完整全文**）：
   ```sh
   ./gewu.command product search --scope "<产品名>" --q "超时 库存" [--zone slices|figures|cards] [--mode default|locate|deep|grep]
   ./gewu.command product search --scope "<产品名>" --mode get --id <PRD-xxxx#S0001>
   python3 packs/source-slice/scripts/slice_query.py search --domain-dir GewuProduct --scope "<产品名>" --query "超时 库存" --match-mode all
   python3 packs/source-slice/scripts/slice_query.py search --domain-dir GewuProduct --scope "<产品名>" --source-prefix REF --query "清结算|合规" --regex
   ./gewu.command product query --scope "<产品名>" --type requirement --status confirmed --mount-mode ro
   ./gewu.command product query --scope "<产品名>" --id REQ-0001,SCN-0001 --lines 1:80 --mount-mode ro
   ```
2. **回读原文切片段落与检查覆盖率软导航**：
   ```sh
   python3 packs/source-slice/scripts/slice_query.py toc --domain-dir GewuProduct --scope "<产品名>" --id <PRD/REF>
   python3 packs/source-slice/scripts/slice_query.py read --domain-dir GewuProduct --scope "<产品名>" --id <PRD/REF> --slice S0002
   python3 packs/source-slice/scripts/slice_query.py coverage --domain-dir GewuProduct --scope "<产品名>"
   ```
3. **微内核图谱溯源与切片级变更影响评估**：
   - 单卡上下游因果关系与 `source_citations` 引用链：`./gewu.command product query --scope "<产品名>" --id <ID> --with-graph --mount-mode ro`；
   - 上游特定 `#S0002` 切片变更触发的待复核卡片：`./gewu.command product query --scope "<产品名>" --stale-only --mount-mode ro`；
   - 新需求存量分诊与常驻 `REF` 盘点：`./gewu.command product query --scope "<产品名>" --brief "<原话>" --mount-mode ro`。
4. **循证回答口径**：给出明确结论、适用条件与未决项，准确引用 `PRD-xxxx#S0002:L18-L20`、`REF-xxxx#S0001` 及对应 `REQ`/`PG`/`SPEC` 状态；零命中如实说明已查范围。
