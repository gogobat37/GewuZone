---
doc_type: "usecase"
uc_id: "UC-01-cold-start"
title: "三级语义编译分流、CSP 根因局部回溯与十秒拍板黄金流水线"
scenarios: "新编译作业立项、有源与无源模式分流、O2 分片探针两轮熔断及增量局部重编"
tags: ["冷启动", "Lite-SAP", "分片探针", "增量重编"]
updated: "2026-12-31"
updated_by: "Silas-gemini-cli"
---
# UC-01：三级语义编译分流、CSP 根因局部回溯与十秒拍板黄金流水线

## 触发信号
接手技术方案、深度观点随笔、深研成果一源多投或活文档局部数据更新时启用。

## 高频损耗与直通对策
| 易踩误区 | 标准直通对策 |
| :--- | :--- |
| 一步直出高熵长文后反复盲审改坏正确段落 | 先在 `C03-claims` 锁死低熵推理 DAG 与 `C04-ir` 骨架，最后单次渲染 `C05-emits` |
| 单卡探针打回第 3 轮引发死磕震荡 | 第 2 轮末仍未决立即降级为 `ASSUMPTION` 并挂 `[D->G04]` 明文 `A/B/C` 选择题交人类拍板 |
| 下游派生报错导致上下游一锅乱改 | 严格只修 `dag_grounding_check.py` 返回的 CSP 最小根因前沿 `blame_ids` |

## 黄金流水线
1. `./gewu.command semc status` 查态 → `put --batch -` 建 `JOB`、`PRF` 与切片 `SRC` 过 `G01`；
2. 自由思考后经 `tools/ir_ingest.py ingest-ir` 转批事务单写入 `C03-claims`，过 `G02` 与 `G03` 锁定 `IR-*`；
3. 主理人回复 `1A 2B` 核销 `open_questions` → 一对多发射 `EMT-*` 过 `G04` 并纯净导出至 `M03-exports/`。
