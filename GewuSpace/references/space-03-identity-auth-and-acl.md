# GewuSpace 架构规范（03）：多主体执勤身份、超管鉴权与数据卷 ACL

本篇阐述 `GewuSpace/tools/agent_identity.py` 实现的多主体执勤身份体系、防冒名工牌机制、零明文超管口令认证、数据卷细粒度 ACL 隔离，以及空间控制面写操作守卫机制。

---

## 1. 执勤身份模型与三挡守卫模式

在多 Agent 并行协作的工作区中，每次业务变更都需要清晰可追溯的责任主体（`actor`）。身份运行态集中存于 `.runtime/identity/`（`0700` 目录、`0600` 文件，不入 Git），受 `GewuSpace/policies/governance.yaml` 单调基线约束。

### 三挡守卫模式（`identity_mode`）

| 模式 | 严格度 | 未签到读取 | 未签到写入 | 泛指代号（`Agent`）写入 | 典型场景 |
| :--- | :---: | :--- | :--- | :--- | :--- |
| `auto` | 1 | 放行 | 放行 | 放行 | 本地单人快速试验 |
| `remind` | 2 | 放行 + 附签到提示 | 放行 + 附签到提示 | 允许但提示 | 渐进式接入阶段 |
| `enforce` | 3 | 放行 + 附签到提示 | **阻断**（`E_IDENTITY_REQUIRED`） | **阻断**（`E_IDENTITY_REQUIRED`） | 生产/多 Agent 默认基线 |

### 防撞名代号签发与多宿主会话绑定

1. **宿主会话自动识别**：`detect_session(env)` 与 `detect_host_hint(env)` 识别 `GEWU_SESSION_ID`、`OPENCODE_SESSION_ID`、`CLAUDE_SESSION_ID`、`CODEX_THREAD_ID`、`CURSOR_TRACE_ID`、`ANTIGRAVITY_SESSION_ID`、`WINDSURF_SESSION_ID`、`TRAE_SESSION_ID`、`CLINE_TASK_ID`/`ROO_CODE_TASK_ID`、`GEMINI_CLI_SESSION_ID`、`COPILOT_AGENT_SESSION_ID`、`AIDER_SESSION_ID`/`OPENHANDS_SESSION_ID` 以及国内主流编码 Agent 会话变量（`QODER_SESSION_ID`/`LINGMA_SESSION_ID`、`QWEN_CODE_SESSION_ID`、`CODEBUDDY_SESSION_ID`、`COMATE_SESSION_ID`、`KIMI_CLI_SESSION_ID`/`KIMI_CODE_SESSION_ID`、`DEEPSEEK_CLI_SESSION_ID`、`CODEGEEX_SESSION_ID`/`AUTOGLM_SESSION_ID`、`CODEARTS_SESSION_ID`、`CATPAW_SESSION_ID`、`IFLYCODE_SESSION_ID`）。
2. **代号命名规则**：执行 `./gewu.command checkin --client <1-22|client> --model <模型> --role <main|reviewer|worker>` 时，系统支持 21 个内置国内外主流编码 Agent 标识（`opencode`、`claude-code`、`codex`、`cursor`、`antigravity`、`windsurf`、`trae`、`cline`、`gemini-cli`、`copilot`、`aider`、`qoder`、`qwen-code`、`codebuddy`、`comate`、`kimi`、`deepseek`、`codegeex`、`codearts`、`catpaw`、`iflycode`，同时兼容 `lingma`、`qwen`、`kimi-cli`、`autoglm`、`marscode`、`roo-code` 等常用别名）及 `22`/`custom` 自定义客户端，从内置英文代号池自动分配不冲突的 `<Codename>-<client>` 代号，并在 `sessions.json` 中同时记录 `sessions[session_key]` 与全局花名册 `roster[actor]`。
3. **无损接班**（`--resume`）：跨窗口续接支持 `checkin --resume <代号> [--badge <工牌>]`。当原代号已绑定其他活跃会话或开启强工牌校验时，必须提供匹配的工牌令牌；若存储写入失败（如磁盘只读或权限异常），严禁伪造成功，直接抛出 `E_IDENTITY_STORE_UNWRITABLE`。

---

## 2. 工牌防冒签（Badge）与读操作反欺骗

每个签发代号均生成高熵随机工牌令牌，磁盘仅持久化其 SHA-256 摘要（零明文落盘），比对全部使用 `hmac.compare_digest` 防时序侧信道。

- **跨会话防冒签**：只要花名册中的代号 `A` 已绑定到活跃会话 `S1`，其他会话 `S2` 未携带 `A` 的有效 `--badge` / `GEWU_BADGE` 即尝试以 `--actor A` 操作，立即触发 `E_ACTOR_SPOOF_BLOCKED`。
- **同会话切换防冒签**：当前活跃会话 `S1` 已绑定代号 `A` 时，传入 `--actor B`（无 `B` 的有效工牌）立即阻断。
- **读操作全覆盖**：当空间开启卷级 ACL（`acl_mode != "off"`）时，不仅是写操作，所有受控读操作（`status` / `query` / `gate check` 等）同样执行完整的**身份与工牌防冒充校验**——受限 Agent（例如被授予 `perm: none`）无法通过伪造 `--actor User` 或切换到其他代号来绕过读取封禁。

---

## 3. 零明文超管口令（PBKDF2）与一次性提权防重放

面向高危操作（人类签批 `human-signoff`、发布 `publish`、固件/空间升级 `upgrade-substrate`、治理降级 `space governance`、包管理 `pkg` 写操作、数据卷重指向 `volumes set/reset`、应急 `--admin-override`），提供零明文口令超管体系：

```mermaid
sequenceDiagram
    participant H as 人类管理员
    participant GW as 根网关 / agent_identity
    participant ST as .runtime/identity/{admin,sessions}.json
    participant Tool as 下游工具 / 内核

    H->>GW: admin init --passphrase-stdin
    GW->>ST: PBKDF2-HMAC-SHA256(salt, 200k rounds) 写 admin.json，吊销全部历史 grants
    H->>GW: admin elevate --passphrase-stdin [--ttl-min N | --once]
    GW->>ST: 校验口令（连续失败触发指数冷却）-> 签发高熵 admin_token（仅存 SHA-256）
    H->>GW: 执行特权命令 --admin-token &lt;tok&gt;
    GW->>ST: _identity_lock 内验证并原子核销 --once 令牌，签发短时 dispatch_nonce
    GW->>Tool: 传递一次性 GEWU_ADMIN_DISPATCH_NONCE
    Tool->>ST: 校验并原子消费 dispatch_nonce 后立即从 os.environ 剥离
```

### 关键防绕过设计

1. **口令轮换即刻失效旧授权**：重复执行 `admin init` 更换超管口令时，强制将 `sessions.json` 中所有历史 `admin_grants` 标记为 `revoked: true`，避免旧令牌在 TTL 内继续有效。
2. **一次性令牌（`--once`）原子核销与在途保护**：
   - 核销动作全部在 `_identity_lock` 排他锁内执行，彻底消除并发重放（TOCTOU）。
   - 当网关核销 `--once` 令牌后，签发 30 秒有效的一次性 `dispatch_nonce` 供下游空间工具或微内核二次核验；`_prune_sessions` 专门保留已撤销但 `dispatch_nonce_expires_at > now` 的在途记录，防止并发 GC 误删在途票据；下游校验函数 `_has_valid_dispatch_nonce(..., consume=True)` 在锁内原子验证并弹出 `dispatch_nonce`，校验完成后立即从 `os.environ` 清除，杜绝泄露给更下层子进程。
3. **多标志原子治理提交**：`space governance` 在单次调用中对所有传入参数（`--identity-mode`、`--require-badge`、`--acl-mode`、`--require-sealed`、`--max-cards` 等）先做全量合法性预检，再统一执行一次超管鉴权，最后一次性落盘，确保 `--once` 令牌可完整提交多标志变更且绝不产生半提交脏状态。

---

## 4. 数据卷细粒度 ACL（`off` / `isolate` / `strict`）

ACL 配置持久化于 `.runtime/identity/acl.json`（损坏或为符号链接时 Fail-Closed 抛出 `E_ACL_CORRUPT`），按三档模式逐级收紧：

| ACL 模式 | 母机域 `GewuForge` | 业务域默认读 | 业务域默认写 | `reviewer` 审阅角色 |
| :--- | :--- | :--- | :--- | :--- |
| `off` | 不限 | 允许 | 允许 | 不限 |
| `isolate` | 普通 Agent 仅 `ro`（禁止写母机与空间配置） | 允许（按 `scope_bindings` 过滤枚举） | 仅允许写入已绑定或首次创建的自身作用域；跨作用域与 `--domain-wide` 拒绝 | 允许只读 + 非母机域 `gate --mode record-review` |
| `strict` | 需显式授权 | 默认 `ro`（显式 `perm: none` 则拒绝读取） | **白名单拒绝**：必须存在匹配的 `perm: rw` 显式授权 | **受白名单约束**：未经显式 `rw` 授权亦不可执行 `record-review` |

### 作用域绑定与吊销一致性

- **规范域名归一化**：`acl grant`、`acl revoke` 与 `acl bind-scope` 通过 `_resolve_canonical_domain_id` 将传入的 `cli_alias`（如 `product`）自动解析为规范 `domain_id`（如 `GewuProduct`），同时匹配阶段对 `domain_id` 与 `cli_alias` 大小写不敏感兼容，避免授权与校验键名错位。
- **吊销级联清理**：执行 `acl revoke --actor <A> --domain <D>` 时，除移除显式权限条目外，同步清理 `acl.json` 的 `scope_bindings` 以及 `sessions.json` 中 `roster[A].bound_scopes` 和匹配会话的 `bound_scopes`，防止残留绑定继续授予写权限。

---

## 5. 空间控制面写操作守卫（`inspect_space_tool_dispatch`）

`space`（`init` / `sync-catalog` / `gc` / `governance`）、`pkg`（`init` / `online` / `offline` / `update` / `delete`）与 `volumes`（`set` / `reset`）无论经由根网关 `./gewu.command` 还是直接执行 `./GewuSpace/tools/*.command`，均经过同一套 `inspect_space_tool_dispatch` 守卫：

1. **防帮助短路走私**：扫描参数时在 `--` 终止符处立刻停止，并严格跳过 `_SPACE_VALUE_FLAGS` 对应的参数值，彻底堵住 `space init --name --help`、`pkg offline X -- --help` 等伪装查询绕过。
2. **只读挂载硬拦截**：空间处于有效 `ro` 挂载时拒绝一切控制面写操作；仅当环境变量 `GEWU_MOUNT_MODE != ro` 且明确执行 `space init --default-mount-mode rw` 并通过人类（`--by User`）或超管令牌授权时，允许受控解锁。
3. **超管与 ACL 双重门禁**：启用 `admin.json` 时强制要求有效超管提权；开启卷 ACL 且未获超管提权时，已签到的普通 Agent 会话禁止直接修改空间配置、包生命周期或数据卷指向。
4. **控制面与目标域协同判严**：执行 `pkg offline/delete/update <Domain>` 时，控制面同时解析 `GewuSpace` 与目标业务域 `<Domain>` 的人类权限管控等级并取二者严格度上界，避免借空间工具绕过单域锁定。

---

## 6. 业务域级人类权限管控等级（`human_control_level`）

在未初始化超管口令（`admin.json` 不存在）且未启用数据卷 ACL（`acl_mode: off`）的 Tier-0 工作区中，空间通过**两档权限管控等级**平衡人机协作效率与高危操作隔离，并支持按**业务域粒度**差异化配置：

| 管控等级 | 严格度 | 生效行为 | 审计留痕 |
| :--- | :---: | :--- | :--- |
| `delegated`（默认） | 1 | Agent 接受人类显式指令后，可携带 `--actor User` / `--by User` 代替人类执行受控指令（如工单预审批准、门禁签批、包发布、空间包升级与高危包/卷变更） | 每次代执行自动写入 `.runtime/identity/admin-audit.jsonl`，记录 `actor`、`domain`、`control_level=delegated` 与实际执行主体 `delegated_by` |
| `human_only` | 2 | 必须由人类在本地非 Agent 终端亲自执行（或初始化超管后经 `admin elevate` 提权）；任何已识别 Agent 会话传入 `--actor/--by User/Admin` 均触发 `E_ACTOR_SPOOF_BLOCKED` | 每次拦截写入 `admin-audit.jsonl`，记录被拒主体、目标域与 `control_level=human_only` |

### 粒度解析、归一化与不降级边界

1. **全局默认 + 业务域覆盖**：`GewuSpace/policies/governance.yaml` 与 `.runtime/identity/config.json` 共同维护全局 `human_control_level`（默认 `delegated`）及域级映射 `domain_human_control_levels`（支持 `GewuSpace` 与全部受管业务域，别名如 `product`、`space` 自动归一化为 `GewuProduct`、`GewuSpace`；传 `--human-control-level inherit --domain <域>` 可清除域级覆盖并恢复继承全局）。
2. **跨域联防取严**：调用 `./gewu.command forge publish --target <域>` / `forge upgrade-substrate --space` 或 `./gewu.command pkg offline|delete|update <域>` 时，网关对调用域与目标域分别求解等级并取较严者；例如仅将 `GewuProduct` 锁定为 `human_only` 时，Agent 无法代执行 `product` 门禁签批、`forge publish --target GewuProduct` 或 `pkg offline GewuProduct`，而其他处于 `delegated` 的业务域（如 `GewuTicket`）不受影响。
3. **优先级与安全底线不可削弱**：
   - `admin.json` 超管口令与 `acl_mode != off` 优先级恒高于 `human_control_level`，二者启用后 `delegated` 绝不绕过超管或卷级 ACL；
   - `delegated` 仅作用于显式声明人类受控参数（`--actor User` / `--by User`）的场景，**绝不放宽**跨 Agent 冒名（A 冒充 B）、`enforce` 模式无身份写入以及缺少 `--by User` 的高危控制面命令；
   - **禁止 Agent 自行降级**：任何导致生效等级由 `human_only` 变宽为 `delegated` 的变更（包括全局降级、域级由 `human_only` 改为 `delegated` 或 `inherit`，以及全局 `human_only` 下新增域级 `delegated` 例外），以及单调安全基线降级（`ro -> rw`、`identity_mode` / `acl_mode` 降级、关闭 `require_badge` / `require_sealed_releases`、放宽 `anti_exfiltration` 上限、首次 `admin init`），一律禁止由 Agent 会话执行，须由人类在本地非 Agent 终端显式传入 `--by User` 或经超管提权完成。

```sh
# 查看当前全局与各业务域生效的管控等级
./gewu.command space status
./gewu.command whoami

# 将单个业务域收紧为「必须由人类亲自执行」（支持域名或别名）
./gewu.command space governance --domain GewuProduct --human-control-level human_only
./gewu.command space governance --domain space --human-control-level human_only

# 在本地人类终端将指定业务域恢复继承全局或调整全局等级（Agent 会话调用会被拒绝）
./gewu.command space governance --domain GewuProduct --human-control-level inherit --by User
./gewu.command space governance --human-control-level delegated --by User
```
