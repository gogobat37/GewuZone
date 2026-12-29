---
name: product-system
description: 基于 9 节 DESIGN.md 视觉设计规范的设计系统与候选主题（THM）管理、外部 DESIGN.md 与代码级 tokens.css/tokens.json 挂载及自动派生、跨页公共组件（CMP）与生效主题声明绑定技能。
---
# 9 节 `DESIGN.md` 设计主题、Design Tokens 与公共组件管理（`G09-components/`）

本域淘汰传统零散 `.css` 脚手架与 `active-theme.json` 旁路状态，全面采用 **9 节 `DESIGN.md` 纯文本设计规范**定义原型主题（`THM`），并支持挂载或由导出器从语义色表与字阶表自动派生 `design/tokens.css` 与 `tokens.json`。

1. **方式 A · 基于内置 `DESIGN.md` 母本创建原生 `THM` 卡片**（自动派生 `tokens.css`）：
   - 参考 `GewuProduct/templates/design-md/` 下的 `wireframe-standard.md`（黑白结构线框）、`enterprise-light.md`（企业浅色）或 `dark-ops.md`（深色高密运维台），在正文完整包含 9 节规范（视觉氛围、语义色板 `#RRGGBB` 表、字阶排版表、组件状态、8 px 布局栅格、层次与描边、正向与反向准则、`1440×900`/`1280×600` 响应式规则与生成提示词）；导出交接包时自动提取 `:root` CSS 变量与 `tokens.json`：
   ```sh
   ./gewu.command product put --scope "<产品名>" --type theme \
     --set title="01-黑白结构线框标准方案" --set style_family=wireframe_standard \
     --set upstream_ids='["STG-xxxx"]' --body-file GewuProduct/templates/design-md/wireframe-standard.md
   ```
2. **方式 B · 挂载外部 `DESIGN.md` 原件与自定义 `tokens.css` / `tokens.json`**：
   - 将外部提供的 `DESIGN.md` 及可选 `tokens.css`（自动写入 `tokens_file` 与 16 位 `tokens_sha256`）、`tokens.json`、`preview.html` 放入 `workbench`，经 `--attach` 原样锁定：
   ```sh
   ./gewu.command product put --scope "<产品名>" --type theme \
     --set title="02-定制视觉主题" --set style_family=custom_brand --set upstream_ids='["STG-xxxx"]' \
     --attach design_md=S10-system/tmp/<wb-id>/DESIGN.md [--attach tokens_css=S10-system/tmp/<wb-id>/tokens.css] \
     [--attach tokens_json=S10-system/tmp/<wb-id>/tokens.json] [--attach preview_html=S10-system/tmp/<wb-id>/preview.html] \
     --body "# 02-定制视觉主题\n\n挂载外部 9 节 DESIGN.md 规范与代码级 Design Tokens 作为视觉基准。\n"
   ```
3. **沉淀跨页公共组件（`CMP`）与声明式锁定主题**：
   - 跨多页复用的 `toolbar`、`data_table`、`form_overlay`、`confirm_dialog`、`status_feedback`、`filter_tabs` 创建 `component` 卡；
   - 人类确认主题后，执行 `put --id <THM-ID> --set status=active` 并在规格包填写 `--set theme_id=<THM-ID>` 声明绑定。
