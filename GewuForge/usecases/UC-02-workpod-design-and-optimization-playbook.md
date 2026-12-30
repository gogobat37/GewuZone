---
doc_type: "usecase"
uc_id: "UC-02-workpod-design-and-optimization-playbook"
title: "工作舱跨平台健壮性、上下文节俭与调优演进路书"
status: "verified"
bound_firmware_sha16: "ad0169fa7647c06d"
bound_substrate_version: "3.0.0"
last_verified_at: "2026-12-30"
scenarios: "新建工作舱（forge draft / companion）与存量工作舱调优（forge optimize / check）的跨平台防雷、上下文预算、轻量沉淀与错误分级核查"
tags: ["造域", "工作舱优化", "跨平台", "上下文预算", "轻量沉淀", "安全边界"]
updated: "2026-12-30"
updated_by: "Hazel-antigravity"
---
# UC-02：工作舱跨平台健壮性、上下文节俭与调优演进路书

## 适用场景

使用 `forge draft` / `forge companion` 铸造新工作舱（业务域），或使用 `forge optimize` / `forge check` 对既有工作舱做生产级调优与体检时使用，用于提前避开 Windows/macOS 跨平台沙箱、上下文膨胀与元数据污染等高频实战坑。

## 七条核心设计准则（新建舱与优化舱必核）

| 维度 | 常见陷阱 | 标准做法（Forge 强制 / 推荐） |
| :--- | :--- | :--- |
| **1. 临时目录与 Windows 沙箱** | 工具/脚本直接调用 `tempfile.TemporaryDirectory()`，在 Windows 受限 ACL 沙箱退出清理触发 `_resetperms -> PermissionError`（CPython 3.12 即使传 `ignore_cleanup_errors=True` 仍会崩溃） | 一律改用 `tool_sdk.safe_temp_dir()`（`mkdtemp` + 最佳努力恢复非软链权限 + `shutil.rmtree(..., ignore_errors=True)`）；`tool_linter` 已以 `E_UNSAFE_TEMPDIR_FORBIDDEN` 静态拦截裸 `TemporaryDirectory` |
| **2. 跨平台入口与解释器** | 域 `AGENTS.md`、技能或锚定提示硬编码 `./gewu.command` 与 `python3`，Windows 下 `.command` 不可执行且 `python3` 命中 Microsoft Store 假别名 | 新舱 `AGENTS.md` 与技能首节须同时标明：`macOS/Linux 用 ./gewu.command + python3，Windows 用 .\gewu.cmd + python`；运行态宿主注入须按 `os.name == "nt"` 自动切换 |
| **3. 上下文预算与零残缺 JSON** | 每轮对话全量注入 `schema/objects/gates` 并按字符硬截断（如 `[:6000]`），吐出语法损坏的残缺 JSON；检索工具默认每条吐 1200–2000 字长段 | 严禁对 JSON 字符串做字符切片截断；非蓝图编辑态仅首轮注入合法摘要 JSON（对象前缀 + 一行式门禁 DAG），未变更轮次不重复注入；检索工具提供 `--mode locate` 两段式索引并在默认档收紧 `passage` 上限（建议 500 字） |
| **4. 重门禁与轻量沉淀双轨** | 仅设计重型阶段门禁（如 `G01–G07`），导致自由对话补采的外部证据与可复用检索路径无法沉淀、跨会话蒸发 | 知识/研究/设计类工作舱建议在 `blueprint.yaml` 中配套 1 类轻量书签对象（如 `slip` / `SLP-*`，`captured` 态），在技能中开放“经用户明确确认后单步沉淀 1 张书签卡（不走完整门禁）”，同时严守禁止静默写盘红线 |
| **5. 形式门禁 vs 知识缺口解耦** | 门禁全 `PASS` 掩盖了论证缺口（如缺反例卡或待核验机制），或者强行用开放缺口卡死门禁通关 | 保持门禁度量程序与结构完备；在汇总/概念地图类对象（如 `moc` / `spec`）声明结构化 `gap_notes` 字段，在 `brief` / 概览视图中与门禁态并列展示 `open_gaps`，让“过门完备”与“已知前沿缺口”同时透明 |
| **6. 元数据洁净与原件保真** | 闲聊消息被自动分词写入 `MANIFEST` `tags`；外网抓包受阻时直接把要点摘录当原文塞入归档区 | `MANIFEST` 自动富化仅接受显式 `#标签` 或首传文件标题，普通聊天消息严禁污染 `tags`；网页抓取遇 TLS/403 改用宿主 `web_fetch` 兜底时，技能须要求先落**完整原文**至 `M02-workbench/` 再经 `fmt_convert` 归档，禁止摘录冒充原件 |
| **7. 工具前置校验与错误分级** | 批处理工具不校验 `--source-type` 等到 `put --batch` 才报错；网络工具把证书失败、代理重置、403 与域名不可达混成一团 | 批处理工具在建工作台目录前先对照目标域 `schema/meta.yaml` 白名单校验对象类型（fail-fast）；网络工具保持强 TLS 校验（依次尝试 `GEWU_SSL_CERT_FILE` / `SSL_CERT_FILE` → `truststore` → `certifi` → 默认 CA），并按 `E_SSL_CERT_VERIFY_FAILED` / `E_TLS_OR_PROXY_RESET` / `E_HTTP_*` / `E_TARGET_UNREACHABLE` 返回可操作 `hint` |

## 不可妥协的红线（优化时禁止放宽）

- **禁止为降本放松独立盲审**：不得把“文案级改稿”降级为作者 `self_checklist` 绕过强制盲审门禁；重审成本由内核 `carried_pass` 自动锁定未改动卡片来控制。
- **禁止关闭 TLS 证书校验或弱化 SSRF 防护**：遇证书失败应配 CA 链或切换宿主工具取全文，严禁 `verify=False`。
- **禁止连撞内部错误盲试**：工作舱 `AGENTS.md` 与核心技能须写明“同一工具/门禁连续 2 次报 `E_KERNEL_INTERNAL` 即停手向人类汇报”。

## 调优验收清单

1. `./gewu.command forge compile --target <Domain>`（蓝图编译与锁头刷新）
2. `./gewu.command forge check --target <Domain>`（含 `E_UNSAFE_TEMPDIR_FORBIDDEN`、预算与命名检查）
3. `./gewu.command space doctor --compact`（7/7 空间健康与固件一致性）
