# G02 门禁审阅标准单：域契约草拟、无状态技能选配与静态防膨胀核验

1. **分册体积与规则合规**：`DOMAIN.md` 扁平头部完整，`schema/layout.yaml <= 80` 行、`schema/meta.yaml <= 240` 行、`schema/lifecycle.yaml <= 120` 行、`schema/gates.yaml <= 160` 行、可选纯函数规则 `schema/rules.star <= 300` 行、`AGENTS.md <= 12,000` 字节、每份 `Rubric <= 40` 行、每张 `SKILL.md <= 50` 行（可选 `rules/*.md <= 120` 行）均未超限。
2. **无状态沙箱铁律与双档脚本配额合规**：盒外脚本严禁直写正式数据卷（仅写 `S10-system/tmp/` 或 `M02-workbench/` / `60-exports/`）；`declarative` 默认档保持 `0` 个私有工具 + `<= 2` 个只读 `hooks/*.py`，`assisted` 档自有脚本 `<= 6` 个且总有效行 `<= 800` 行；全部 Markdown 文档通过 `md_style.py` 去套话与排版核验。
3. **拓扑与轻重门禁清晰**：阶段目录与门禁节点对齐，中间过渡门尽量保持无盲审确定性轻门，仅在关键不可逆拐点设盲审或人类签批，不堆砌多余机械锁。
