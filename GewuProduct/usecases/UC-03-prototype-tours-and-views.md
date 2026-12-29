---
doc_type: "usecase"
uc_id: "UC-03-prototype-tours-and-views"
title: "交互原型复测、离线导览导出与双链视图避坑路书"
status: "verified"
bound_firmware_sha16: "cb339501b40dec2e"
bound_substrate_version: "3.0.0"
last_verified_at: "2026-12-28"
scenarios: "编写 PG 锚点与离线 HTML 原型、通过 check_proto_dom 校验、编译离线导览、处理失焦校验与低视口布局"
tags: ["原型", "锚点", "导览", "低视口", "线框", "双链视图"]
updated: "2026-12-28"
updated_by: "Agent"
---
# UC-03：交互原型复测、离线导览导出与双链视图避坑路书

## 1. 适用场景与触发信号

- 为 `SPEC` 编写 `PG` 锚点规格与离线可交互 HTML 原型，需要一次通过 `G12` `hooks/check_proto_dom.py` 校验。
- 需要通过 `packs/bundle-export/scripts/bundle_export.py tour` 编译离线演示导览至 `M03-exports/tours/`。
- 涉及抽屉表单失焦校验、列表重绘焦点回归与 `1280 × 600` 低高度视口布局。

## 2. 高频损耗与直通对策

| 损耗点 | 常见误区 | 直通做法 |
| :--- | :--- | :--- |
| 只生成 `PT-xxxx.md` 或先建空 `PT` 卡 | 跑完 `workbench` 未挂载就直接 `close` 删掉 HTML，只用 `put` 建了 `.md`；或先建空 `PT-` 卡占位导致 `check_proto_dom.py` 拦截 | 严格按「`workbench` 编写 → `proto_replay.py check --workbench <wb-id>` 校验并产出工作台草稿 → `put --type prototype --attach entry_html=... --attach scenarios=...` 入账并挂入 `SPEC.member_ids` → `workbench close`」顺序执行 |
| 先画原型后补卡导致锚点漂移 | HTML 随手起 `#box1`，与 `PG.anchors` 对不上被 `check_proto_dom.py` 拦截 | 先在 `PG` 声明全产品唯一 `#pg-xxxx-<区块>`，再在原型 HTML 绑定同名 `id` 或 `data-anchor` |
| 离线安全违规或固定超宽布局 | 引入外链 CDN/字体或写死 `width: 1600px` 触发探针失败 | 单文件内联 `<style>`/`<script>`，严禁 `http(s)://` 外链，适配 `1440 × 900` 与 `1280 × 600` 无横滚 |
| 失焦校验挤开下一点击目标或重绘丢焦点 | 空输入框失焦插入错误行把按钮顶偏；列表重绘后焦点跳回页头 | 为校验提示预留等高占位；把浮层挂在稳定外层容器；弹层关闭按记录 ID 归还焦点 |
| 审批与演示导览混入未过审草稿或退化为空壳 | 手工拷草稿到导出区，或未核验导览页是否真正内嵌原型与指纹 | 始终用 `packs/bundle-export/scripts/bundle_export.py tour` 按包编译离线自包含导览至 `M03-exports/tours/`，核对返回 `tour_bytes`、`prototype_sha16` 与 `scenarios_sha16` 与原型卡一致 |

## 3. 最短执行流水线与验收锚点

1. 基于 9 节 `DESIGN.md` 视觉设计规范入账主题：`./gewu.command product put --scope "<产品名>" --type theme --set title="01-标准线框主题" --set style_family=wireframe_standard --body-file GewuProduct/templates/design-md/wireframe-standard.md`（或 `--attach design_md=...`）。
2. 建模 `PG.anchors` 后开启 `workbench` 编写 HTML，执行 `python3 GewuProduct/tools/proto_replay.py check --scope "<产品名>" --workbench <wb-id> --spec <SPEC>` 校验双视口与离线安全。
3. 执行 `./gewu.command product put --scope "<产品名>" --type prototype --set title="01-..." --set upstream_ids='["<SPEC>","<PG>"]' --attach entry_html=S10-system/tmp/<wb-id>/<SPEC>/prototype.html --attach scenarios=S10-system/tmp/<wb-id>/<SPEC>/scenarios.json --body "..."` 入账 `PT` 卡，并运行 `python3 GewuProduct/hooks/check_proto_dom.py --snapshot-root <产品卷> --package <SPEC>`。
4. 运行 `python3 packs/bundle-export/scripts/bundle_export.py tour --domain-dir GewuProduct --scope "<产品名>" --package <SPEC>`，确认导出导览页可离线打开。
