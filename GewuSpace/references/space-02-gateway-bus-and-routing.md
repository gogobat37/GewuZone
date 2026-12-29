# GewuSpace 架构规范（02）：统一网关总线、路由分发与跨进程传输

本篇定义工作区根目录统一网关（`gewu` + `gewu.command` / `gewu.cmd`）的总线架构、命令路由表、执行前安全校验管线、子进程隔离模型、多域星型协同（`peer-call`）与 Tier-2 Unix Socket 传输通道契约。

---

## 1. 总线定位与极简启动壳

工作区根目录仅保留极简入口，所有宿主环境探测与隔离 Python 注入由薄启动壳完成：

| 入口文件 | 平台与换行契约 | 职责 |
| :--- | :--- | :--- |
| `gewu` | Python 3 脚本（纯 `LF`，`0755`） | 空间唯一可信总线（TCB），承载命令路由、固件执行前校验、身份与 ACL 守卫、环境变量净化、子进程执行、链路追踪与路径脱敏。 |
| `gewu.command` | POSIX `sh` 薄壳（纯 `LF`，`set -eu`，`0755`） | 优先调用 `.runtime/install-env/venv/bin/python -I -X utf8 -B`，缺省回退系统 `python3`。 |
| `gewu.cmd` | Windows Batch 薄壳（纯 `CRLF`） | 优先注入便携 `.runtime\install-env\git\cmd` 至 `PATH` 并调用隔离 `venv\Scripts\python.exe -I -X utf8 -B`。 |

---

## 2. 命令空间与路由分层

根网关将所有 CLI 请求按首词划分为三类命名空间，禁止任何业务域别名占用网关保留字（`RESERVED_CLI_ALIASES`）：

```mermaid
flowchart LR
    CLI["./gewu.command &lt;cmd&gt; [args...]"] --> GW["根网关 gewu"]
    GW -->|"list-domains / help"| META["元信息自省（零写盘）"]
    GW -->|"whoami / checkin / identity-mode / admin / acl"| ID["agent_identity.py（身份与治理）"]
    GW -->|"space / pkg / volumes"| CTL["GewuSpace/tools 控制面工具"]
    GW -->|"peer-call --to &lt;域&gt; -- &lt;cmd&gt;"| PEER["单跳白名单校验 -> 目标域路由"]
    GW -->|"&lt;domain_alias&gt; &lt;subcmd&gt;"| DOM["业务域路由分发器"]

    DOM -->|"status / put / query / trash / gate / ops / capabilities"| KERN["&lt;Domain&gt;/runtime/kernel/cli.py"]
    DOM -->|"forge companion/draft/trial/optimize/publish/upgrade-substrate/promote-pack"| WS["GewuForge/runtime/kernel/cli.py -> workshop/engine.py"]
    DOM -->|"forge audit"| AUD["GewuForge/workshop/space_audit.py"]
    DOM -->|"forge test"| TST["GewuForge/tests/run_forge_tests.py"]
```

### 控制面与业务域保留命令集

- **总线内置控制命令**：`list-domains`、`peer-call`、`space`、`pkg`、`volumes`、`whoami`、`checkin`、`identity-mode`、`admin`、`acl`。
- **业务域标准窄腰命令**：`status`、`put`、`query`、`trash`、`gate`、`ops`、`capabilities`。
- **母机工坊专属命令**（仅 `GewuForge` 持有 `workshop/engine.py` / `workshop/space_audit.py` / `tests/run_forge_tests.py` 时暴露）：`companion`、`draft`、`trial`、`optimize`、`publish`、`upgrade-substrate`、`promote-pack`、`audit`、`test`。

---

## 3. 业务域请求执行管线（10 步安全流水线）

每次经根网关向业务域派发命令（`test` 回归运行器除外），严格按序通过以下关卡，任一关卡失败立即 Fail-Closed 终止并输出脱敏 JSON：

```mermaid
sequenceDiagram
    participant Caller as 调用方（人类/Agent）
    participant GW as 根网关 gewu
    participant ID as agent_identity
    participant FW as 固件双检校验器
    participant Dom as 业务域子进程 (python -I)

    Caller->>GW: ./gewu.command &lt;alias&gt; &lt;cmd&gt; [args]
    GW->>GW: 1. 解析域清单与路由（拒绝符号链接域）
    GW->>FW: 2. 校验 registry.json + substrate-manifest.json + 逐文件 SHA-256[:16]
    FW-->>GW: 通过或抛出 E_FIRMWARE_TAMPERED
    GW->>GW: 3. 单调解析有效挂载模式（SPACE.md ro / GEWU_MOUNT_MODE=ro 不可降级）
    GW->>ID: 4. inspect_domain_dispatch（参数解析/身份/工牌/超管/ACL）
    ID-->>GW: allow + cleaned_rest + inject_env + inject_argv
    GW->>GW: 5. 净化子进程环境变量（剥离 PYTHON*/DYLD_*/LD_*/遗留令牌，注入 GEWU_VOLUME_MAP）
    GW->>Dom: 6. python -I -X utf8 -X pycache_prefix=... cli.py（或 Tier-2 Unix Socket IPC）
    Dom-->>GW: JSON 回执
    GW->>GW: 7. 附加未签到提醒 + 路径脱敏 + 网关 debug trace 记录
    GW-->>Caller: 脱敏后的标准 JSON 输出
```

### 关键安全不变量

1. **执行前全量固件校验**（Pre-Execution Firmware Verification）：根网关在 `subprocess.run` 启动 `<Domain>/runtime/kernel/cli.py` 之前，先遍历 `runtime/substrate-manifest.json` 逐文件计算 `runtime/` 目录下所有实际文件的 16 位 SHA-256，同时扫描 `runtime/` 拦截任何未登记文件或符号链接，并与 `GewuSpace/packages/registry.json` 的 `firmware_files_sha16` 双重比对。即使攻击者仅篡改 `cli.py` 而未修改清单，也在进程启动前被拦截。
2. **隔离解释器与字节码外置**：子进程统一以 `-I -X utf8` 启动，禁止加载用户 `site-packages` 与当前目录隐式模块；字节码统一写入 `.runtime/pycache`（`-X pycache_prefix=...`，不可写时降级 `-B`），保证封存 `runtime/` 与源码树不产生 `__pycache__` 污染。
3. **环境变量净化与最小注入**：
   - 剥离 `PYTHON*`、`DYLD_*`、`LD_*` 防止动态库或模块劫持。
   - 仅当 `inspect_domain_dispatch` 显式授权时才注入 `GEWU_MOUNT_MODE`、`GEWU_ACTOR`、`GEWU_TRACE`、`GEWU_ADMIN_TOKEN` 与 `GEWU_ADMIN_DISPATCH_NONCE`（一次性 nonce 仅用于同次派发验真，空间工具校验完成后立即从环境变量清除）。
   - 自动注入 `GEWU_WORKSPACE_ROOT`、`GEWU_CARTRIDGE_PATH` 与 `GEWU_VOLUME_MAP`（映射每个域的数据卷根路径，供只读工具与内核统一寻址）。
4. **超时与容错边界**：`capabilities` 与 `pkg` 均设有显式超时控制并捕获 `TimeoutExpired`，防止失控子进程挂起总线并泄露裸堆栈。

---

## 4. 多域星型协同（`peer-call`）与零网状互调

格物禁止业务域之间代码级 `import` 或直读写彼此数据卷，多域协同严格保持以 Agent 为中心、网关为唯一中介的**单跳星型拓扑**：

- **白名单门禁**：调用 `./gewu.command peer-call --from <源域> --to <目标域> -- <cmd...>` 时，网关校验源域 `DOMAIN.md` 的 `peer_domains` 是否显式声明了目标域（或别名）。空声明拒绝一切 `peer-call`。
- **单跳上限**（`hop_limit = 1`）：网关向下游注入 `GEWU_PEER_DEPTH=1` 与 `GEWU_PEER_CALLER=<源域>`；当进程已处于 `GEWU_PEER_DEPTH >= 1` 时再次发起 `peer-call` 将立即被拦截，从拓扑上彻底消灭循环调用与跨卷死锁。
- **权限不自动提权**：`peer-call` 沿用当前调用方的执勤身份、工牌与目标域 ACL 约束，不存在通过源域身份借道越权访问目标域的代理人混淆问题。

---

## 5. Tier-2 Unix Socket 传输通道与出站护栏

当工作区存在 `.runtime/gewu-mounts.json` 且为目标域配置了 `unix_socket` 传输驱动时，根网关自动切换为跨进程 IPC 分发（适配跨 OS 用户隔离部署）：

1. **挂载表匹配**：同时支持按 `cli_alias` 与规范 `domain_id` 检索配置条目。
2. **端点路径安全校验**：拒绝相对路径、拒绝符号链接、强制 `.sock` 后缀，且端点必须位于 `.runtime/`（排除 `.runtime/identity/` 敏感区）或系统临时目录之内，防止恶意配置诱导连接系统特权套接字。
3. **帧大小上限**：IPC 响应流强制上限 `8 MiB`（`_MAX_IPC_RESP_BYTES`），超限立即断开并返回错误，防止恶意或故障服务端耗尽网关内存。
4. **全链路路径脱敏**：无论来自内核、工坊、空间工具还是异常报错，输出前均经 `redact_host_paths` 按工作区路径、用户主目录、`GEWU_VOLUME_MAP` 全部外置卷路径（含 Windows 正反斜杠变体）及双平台绝对路径正则彻底替换为逻辑路径或 `<redacted-path>`。
