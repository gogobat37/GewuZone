---
name: usecase
description: 读取、匹配与沉淀本业务域 usecases/ 下的 Agent 实战避坑路书（list / get / match / upsert / delete），自动同步 README.md 索引表。
---
# 实战路书管理与复盘沉淀

管理本域 `usecases/` 目录下的实战避坑路书与最短跨技能命令序列。路书文件与文档连接符统一使用 `-`（如 `UC-02-topic-slug.md`），撰写正文须遵守同域 `style` 技能规范。

## 1. 读取与沉淀时机

- **开工前匹配**：接手新实例、处理返修或排查门禁阻断前，先通过 `match`（或 `./gewu.command {{CLI_ALIAS}} query --usecase "<关键词>"`）检索相关路书。
- **复盘时沉淀**：当用户要求记录经验或经历返修纠偏后，可直接通过 `tools/usecase_store.py upsert` 维护（`usecases/` 免 `SYS` 工单，`gewu_pkg update` 升级域时自动合并保留）。优先将新对策并入已有同类 `uc_id`；全新场景再新建 `UC-XX-<slug>`。

## 2. 标准正文结构

1. `## 1. 适用场景与触发信号`：说明何种任务或报错信号下应查阅本卡。
2. `## 2. 高频损耗与直通对策`：用 `损耗点 | 常见误区 | 直通做法` 管道表给出可执行命令与硬边界。
3. `## 3. 最短执行流水线与验收锚点`：列出有序操作步骤与门禁核对项。

## 3. 常用命令

```sh
python3 {{DOMAIN_DIR}}/tools/usecase_store.py list
python3 {{DOMAIN_DIR}}/tools/usecase_store.py match --query "冷启动 门禁"
python3 {{DOMAIN_DIR}}/tools/usecase_store.py get --id UC-01
python3 {{DOMAIN_DIR}}/tools/usecase_store.py upsert --id UC-02-custom-flow --title "标题" --scenarios "触发信号" --tags "门禁,批处理" --by Agent --body-file - <<'EOF'
# UC-02：标题
...
EOF
python3 {{DOMAIN_DIR}}/tools/usecase_store.py delete --id UC-02-custom-flow
```
