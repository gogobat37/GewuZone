# G02 高危整改复核与结项冻结检查清单

1. 所有 `FND` 发现卡片均已复测修复（`fixed`）或经人类书面批准豁免（`waived`）。
2. `RPT` 审计报告与脱敏伴生件（`G02-reports/audit-report.json`、`G02-reports/remediation.md`）保持 `0644` 无执行位与零宿主路径泄露，经人类签批进入 `verified` / `closed` 并冻结证据基线。
