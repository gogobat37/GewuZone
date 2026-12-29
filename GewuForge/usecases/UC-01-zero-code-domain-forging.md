---
doc_type: "usecase"
uc_id: "UC-01-zero-code-domain-forging"
title: "声明式造域、净室打包与存量域微内核升级路书"
status: "verified"
bound_firmware_sha16: "cb339501b40dec2e"
bound_substrate_version: "3.0.0"
last_verified_at: "2026-12-26"
scenarios: "新业务域契约草拟、沙盘试车、净室 ZIP 打包与存量域微内核升级"
tags: ["造域", "沙盘试车", "gewu_pkg", "微内核升级"]
updated: "2026-12-10"
updated_by: "Agent"
---
# UC-01：声明式造域、净室打包与存量域微内核升级路书

## 适用场景

需要为新业务领域（如法务合同审查、产品需求设计、临床质控、协同工单）构建独立格物域并产出 `.zip` 发行包，或为存量业务域原子升级封存 `runtime/` 微内核时使用。

## 常见误区与处理对策

| 常见误区 | 推荐做法 |
| :--- | :--- |
| 让业务专家反复审改数百行抽象文字设计稿导致实操脱节 | 开启伴游录制（`forge companion start / record`）带跑 `1~2` 单真实业务，以签收实物与纠偏信号自动合成声明式新域与黄金试车基准（`forge companion synthesize --trial full`） |
| 在业务域内直接修改 `runtime/` 代码导致升级冲突 | 保持 `runtime/` 只读封存；通用能力合入 `GewuForge/substrate/` 后运行 `upgrade-substrate` 或 `gewu_pkg update` 原子更新 |
| 在说明文档中重复抄写 `schema/*.yaml` 的字段列表，或在 YAML 字符串里硬拼超长转义正则 | 静态结构只写进 `schema/{layout,meta,gates}.yaml`，多条件/跨卡/伴生 JSON 规则写入 `schema/rules.star`（`starlark_lite` 进程内纯函数求值）；`DOMAIN.md` 写方法论总纲 |
| 重复手写格式转换、切片或图谱检索脚本，或直写正式数据卷 | 在 `DOMAIN.md` 声明 `uses_packs` 复用 `packs/{fmt-convert,url-harvest,source-slice,graph-search,bundle-export}`；盒外算子仅写 `90-system/tmp/wb-*` 草稿台后经 `put --attach` 入账（纯文档域保持 `domain_tier: "declarative"` 0 私有工具） |

## 常用命令序列

1. `./gewu.command forge draft --target GewuContract --alias contract --title "法务合同审查域" --template contract-review`
2. `./gewu.command forge trial --target GewuContract`
3. `./gewu.command forge publish --target GewuContract --expected-sha <trial返回的candidate_sha16> --by <签批人> --note "签批定版发布" --pack-only`
4. `./gewu.command pkg verify volumes/GewuForge-data/GewuContract/50-publish/GewuContract-v1.zip`
5. `./gewu.command pkg online volumes/GewuForge-data/GewuContract/50-publish/GewuContract-v1.zip`
