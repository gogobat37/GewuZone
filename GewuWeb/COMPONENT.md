---
schema_version: "gewu.component/v1"
component_id: "GewuWeb"
component_version: "1.1.0"
kind: "optional_web_shell"
depends_on:
  - "GewuSpace/tools"
  - "GewuSpace/services"
---

# GewuWeb · 格物 WebOS 可选交互壳层组件

`GewuWeb/` 是独立于 `GewuSpace/` 控制面 TCB 的顶层可选桌面/浏览器交互组件包（纯标准库无状态 BFF + 零构建离线前端 `webos-ui/`）：

- **职责边界**：静态 UI 资源托管、浏览器会话与 CSRF 防护、任务/业务域/交付物/审批台视图聚合，以及向 `GewuSpace/services/` 常驻层转发流式对话与生命周期指令。
- **可剥离性**：无头（Headless）服务器工作区可不安装 `GewuWeb/`，仅通过 `./gewu.command` 与 `./gewu.command space service` 运行全部业务域门禁、周期定时调度与跨域工单接力。
- **零微内核耦合**：不携带 `runtime/kernel/`，不直连改写受控卡片账本，所有状态变更均经统一网关与受管服务层落盘。
