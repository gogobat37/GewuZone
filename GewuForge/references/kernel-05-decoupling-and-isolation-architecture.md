# GewuKernel 架构规范（05）：正交解耦与渐进式安全隔离部署架构

本篇说明单层纯文件 `GewuKernel` 与 Agent 宿主、大模型及外部解析依赖、对话会话线程、业务数据卷之间的解耦边界，明确 `GewuForge` 配发的盒外工具 `tools/*.py`（`workbench` / `doc2md` / `volume_git`）与过门探针 `hooks/*.py` 在不同隔离环境下的部署位置，并定义从本地单目录共置平滑过渡到只读挂载隔离、操作系统用户（UID）隔离与物理网闸隔离的部署方案。

相关文档：
- [kernel-01-product.md](kernel-01-product.md)：问题复盘、窄腰命令集设计依据与整体分工
- [kernel-02-technical-architecture-and-spec.md](kernel-02-technical-architecture-and-spec.md)：单层微内核拓扑、原子落盘与目录迁移、状态流转、冷启动接班、门禁校验与盒外工具协议
- [kernel-03-data-and-orchestration-protocol.md](kernel-03-data-and-orchestration-protocol.md)：文本载体分工、16 位哈希、`DOMAIN.md` 与 `schema/*.yaml` 词典、二进制分类管控与切片取证协议
- [kernel-04-ecosystem-and-migration-roadmap.md](kernel-04-ecosystem-and-migration-roadmap.md)：母机造域工程卷、MOF 议案、待分发工具库、打包发布与 `gewu_pkg` 运维
- [kernel-06-space-topology-and-communication.md](kernel-06-space-topology-and-communication.md)：单一同构 `GewuSpace` 薄控制面、跨平台宿主适配边界、单调治理与多域星型协同

## 1. 微内核解耦边界

为兼顾本地笔记本开箱调试与高敏生产环境下对提示词注入（Prompt Injection）、进程越权、会话中断和模型切换的防护，`GewuKernel` 在系统边界上保持以下正交解耦：

```mermaid
flowchart LR
    subgraph CALLERS["外侧：调用端与盒外工作台 (可随时替换)"]
        A1["Agent 宿主 (IDE / CLI / Desktop / CI)"]
        L1["LLM / VLM 或人工操作"]
        T1["短生命周期会话 + 盒外 tools/*.py (workbench 临时目录自由试错)"]
    end

    ABI["窄腰命令协议帧 (status | put | query | trash | gate · JSON 请求 ↔ 脱敏胶囊响应)"]

    subgraph CORE["内侧：单层纯文件 GewuKernel 无状态进程"]
        ENG["账本导航与门禁校验引擎 (< 50ms 高频命令 · 无外部进程依赖 · 16 位哈希)"]
        HBOX["降权只读 Hook 沙箱 (仅配置了 hooks 的门禁在 gate 时单次运行)"]
    end

    subgraph SPLIT["可物理分离的目录根"]
        PKG["只读契约与封存固件 (runtime/ + DOMAIN.md + schema/ + rubrics/ + hooks/)"]
        VOL["受控业务数据卷 (VOLUME_ROOT · 业务卡片 + 90-system/assets/ & logs/)"]
    end

    A1 & L1 & T1 <--> ABI
    ABI <--> ENG
    ENG -.->|"只读快照 + 输出流限额与超时"| HBOX
    PKG -.->|"只读加载词典与 dicts.*"| ENG & HBOX
    ENG <-->|"原子读写 (put --batch & 0644 配图收编 & 自动写 devlog)"| VOL
```

### 1.1 与 Agent 宿主解耦（Agent-Host Agnostic）
- **不依赖宿主专有拦截钩子**：`GewuKernel` 不绑定特定 Agent 框架、MCP 运行时、外部笔记软件或宿主侧 `PreToolUse` 钩子。目录净空检查（`strict_root_clean`）、字段白名单（`strict_fields`）、状态转移表、单行布尔断言、`immutable_body` 原文锁定、16 位哈希防重放、配图 `0644` 后缀安检、冻结锁与物理路径擦除全部在微内核内部闭环完成；即便调用方只是普通 Shell 脚本，校验约束也不会失效。
- **固定窄腰通信接口**：调用契约收敛为 `{domain, scope, command, args, stdin_payload, actor}` 到 `{exit_code, sanitized_json_capsule}` 的请求响应映射，单帧载荷受 `2 MB` 上限约束，大体积二进制原件不进入命令管道。
- **操作主体归因与盲审降级策略**：调用方通过 `--actor <id>` 显式传入身份；当宿主支持独立只读 Subagent 时，`gate --mode record-review` 要求审阅人与作者分离（`reviewer != author`）；在无 Subagent 的环境下，需显式声明 `review_mode: self_checklist | human_direct`。

### 1.2 与大模型及外部二进制环境解耦（Zero-LLM & Zero-Subprocess Core）
- **内核不含模型 SDK 与外部程序调用**：单层 `runtime/` 不引入大模型 SDK、不安装第三方 pip 包、不调用外部 `git` 或文档解析子进程、不读取 `API_KEY`、不发起网络连接。相同的磁盘状态与命令输入在断网或极简容器环境中始终给出一致的确定性结果。
- **剥离解析器与数据卷 Git 带来的部署收益**：
  - 文档 OCR、视觉识图与 PDF 解析均由外侧 Agent 在 `workbench` 草稿目录调用 `./gewu.command forge tool doc2md` 完成，仅将清洗后的纯文本切片和过筛轻量配图经 `put --batch -` 提交给内核；
  - 存放 `GewuKernel` 与业务数据卷的内侧服务器无需连接外网，也无需安装庞大的 PDF、开放办公文档或图像识别第三方依赖库，受信任计算基（TCB）保持精简。
- **控制反转（IoC）盲审**：`gate --mode review-pack [--focused]` 导出待审内容与 16 位 `pack_digest` 后即刻退出进程；外部模型或人类审阅完成后，通过 `record-review` 提交结论，内核核对 `pack_digest`、`carried_pass` 未改卡锁定与满 3 轮熔断条件后更新门禁状态。

### 1.3 与对话会话线程解耦（Zero Conversation-Thread Affinity）
- **无常驻会话内存态**：每次命令调用均为“启动 -> 获取文件锁 -> 内存全量校验与原子写盘（同步追加 `devlog.jsonl`）-> 释放锁 -> 退出”的短进程，不维护绑定 `conversation_id` 的内存上下文或会话令牌。
- **新线程 `10 ms` 无上下文接班**：切换窗口或压缩上下文后，新 Agent 在没有任何历史对话记录的情况下调用 `./gewu.command <alias> status [--scope <id>]`（零写盘），即可取回门禁位置与缺口原因、`recent_devlog` 最近 10 条写动作流水、`STALE_UPSTREAM` 待复核卡片、待决 `open_questions`、`mandate` 授权终点、`active_workbenches` 未关闭草稿台及下一步 `orbit_next`。
- **异常终止不留死锁**：写入锁采用操作系统文件描述符锁（POSIX `fcntl.flock` / Windows `msvcrt.locking`），进程即使被 `SIGKILL` 终止也由操作系统自动释放锁；配合同目录 `.tmp + fsync + 0644 + os.replace` 原子替换机制，避免产生半截损坏文件。

### 1.4 公开工具层、封存裁判层与业务数据卷的物理可分离性
独立业务域的内部资产按信任边界划分为可分置在不同目录或主机的部分（这也是 `gewu_pkg delete` 仅删程序包、不触碰 `volumes/` 数据卷的底层依据）：
1. **外侧公开总纲、技能与工具层**（`PUBLIC_SKILLS_DIR`）：含 `DOMAIN.md`、`schema/<methodology>.yaml` 只读词表副本、`AGENTS.md`、`skills/`、`usecases/` 及无状态 `tools/*.py`（如 `workbench.py`、`doc2md.py`），供业务 Agent 在外侧算力节点读取和调用，不赋予正式数据卷直接写权限；
2. **内侧封存裁判层**（`SEALED_RUNTIME_DIR`）：含 16 位哈希锁定的只读 `runtime/`、`DOMAIN.md`、`schema/*.yaml`、`rubrics/`、过门探针 `hooks/*.py`（及在 Tier 2/3 内侧负责数据卷提交的 `volume_git.py`），对业务 Agent 设为只读或跨用户/跨主机隔离，防止被注入的 Agent 篡改门禁词典、替换 `hooks` 或读取评分表针对性绕过检查；
3. **内侧受控数据卷层**（`VOLUME_ROOT`）：存放正式业务卡片、`90-system/assets/` 受控配图与 `logs/devlog.jsonl`，对外仅暴露 `--scope` 与 `vol://` 逻辑句柄。

## 2. 渐进式安全隔离部署拓扑

在不修改 `DOMAIN.md`、`schema/*.yaml`、`SKILL.md` 及 CLI 调用命令的前提下，工作区可按数据敏感度部署在以下隔离级别：

### 2.1 隔离级别与防护边界对照

| 隔离级别 | 部署方式 | 盒外 `workbench / doc2md` 运行位置 | 内核/`schema`/`hooks` 与数据卷权限 | 可拦截的风险 | 适用场景 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Tier 0 · 本地共置 （默认开发态） | 微内核、`DOMAIN.md + schema/`、手册、`tools/hooks` 与 `./volumes/` 位于同一工作区 | 同目录运行，草稿台建在 `90-system/tmp/<wb>/` | 同一系统用户读写（依靠 `SYS` 工单、`tool_linter` 静态 AST 防误写规则、`gewu_pkg verify` 与 16 位固件哈希自检约束） | 日常误操作、受信任域代码误写盘与越界引用、未知目录与未知字段、并发草稿混写、升级误删数据卷（不防恶意构造代码绕过同 UID 权限） | 新域原型开发、受信任域代码、非涉密个人工作区 |
| Tier 1 · 目录与只读挂载隔离 （同机 · 同 UID · 代码 `ro`） | 裁判层与词典放入 `ro` 只读挂载点；数据卷放入独立加密分区 | 同一系统用户运行，草稿台建在 `tmp/<wb>/` | `runtime/`、`DOMAIN.md`、`schema/` 与 `hooks/` 以 `ro` 只读挂载（`0555/0444`）；数据卷支持 `rw / ro / shadow-rw` | 篡改门禁词典、微内核源码或 `hooks` 探针；`ro` 审计态下阻止任何落盘写入 | 个人知识库、带容器 `ro` 卷挂载的研发环境 |
| Tier 2 · 系统用户隔离 （同机 · 跨 UID 套接字通信） | 拆分为无特权 `gewu-agent` 账户、金库守护 `gewu-vault` 账户与探针沙箱 `gewu-nobody` 账户 | `gewu-agent` 仅读取公开层与 `tools/`，草稿台建在私有 `TMPDIR` | `volumes/` 与裁判层归属 `gewu-vault`（`0700`）；`hooks` 降权至 `gewu-nobody` 读取临时快照 | 同机 Shell 越权读取或删除数据卷（Agent 执行 `cat/rm` 访问 `volumes/` 时直接被系统返回 `EACCES`） | 企业办公终端、处理外部不可信文档的生产环境 |
| Tier 3 · 物理与网闸隔离 （跨主机 / 独立 VM / 离线摆渡） | 联网 Agent 算力主机与断网内网数据主机物理分离 | 外侧算力机仅部署转发客户端与公开 `DOMAIN/skills/tools`（本地不留业务卷） | 内侧断网主机驻留微内核、`schema/`、`hooks/`、`volume_git` 与 `volumes/`（启用 mTLS 与防拖库限流） | 宿主机提权、内存转储与批量拖库外传；在利用外侧多模态算力的同时保持内侧数据断网 | 核心商业规划、高敏法务合同、医疗与金融合规场景 |

### 2.2 Tier 1：目录分离、代码只读挂载与卷挂载模式（`rw / ro / shadow-rw`）
1. **路径寻址配置化**：内核通过根挂载描述文件或环境变量（`GEWU_CARTRIDGE_PATH` / `GEWU_VOLUME_MAP`）定位域目录与数据卷；未配置时默认回退至工作区 `./volumes/`。
2. **裁判代码与词典物理只读**：通过操作系统或容器将 `runtime/`、`schema/*.yaml` 与 `hooks/*.py` 所在目录挂载为只读（`ro`），任何改写企图均由内核态直接拒绝（`EROFS` / `EACCES`）。
3. **数据卷挂载模式**：
   - `rw`：常规业务读写；
   - `ro`：只读审计与检索，`status / query` 零写盘，其余写命令直接拒绝；
   - `shadow-rw`：高风险批处理先写入隔离影子目录，经人工核对 `shadow-diff` 无误且底卷无并发漂移后，再执行 `shadow-apply` 合并回正式卷（或 `shadow-drop` 丢弃）。

### 2.3 Tier 2：操作系统用户隔离与降权 `Hooks` 沙箱

```mermaid
sequenceDiagram
    participant AG as 业务 Agent + 盒外 tools/*.py (UID: gewu-agent)
    participant STUB as ./gewu 轻量转发入口 (无特权客户端)
    participant SOCK as 本地 Unix Socket (kernel.sock)
    participant KRN as 单层 GewuKernel 守护进程 (UID: gewu-vault)
    participant HOOK as 降权只读探针沙箱 (UID: gewu-nobody)
    participant DISK as 受控数据卷 volumes/ (0700 · owner: gewu-vault)

    Note over AG,DISK: gewu-agent 在私有 TMPDIR 运行 doc2md.py；直接访问 volumes/ 会被 OS 拒绝 (EACCES)
    AG->>STUB: cat slices.json | ./gewu contract put --scope CASE-01 --batch - --trace "ingest"
    STUB->>SOCK: 发送命令 JSON 请求帧 (<= 2MB · 清理宿主注入环境变量)
    SOCK->>KRN: 通过 SO_PEERCRED / LOCAL_PEERCRED 核验调用方 UID 与授权范围
    KRN->>DISK: 校验 schema/ 白名单与状态机 + 批量原子写盘 + 0644 收编配图 + 追加 devlog
    opt 调用 gate --mode check 且该门禁在 schema/gates.yaml 配置了 hooks/*.py
        KRN->>HOOK: 导出只读临时快照，降权至 gewu-nobody 启动子进程 (1MiB 输出流限额 + 超时回收)
        HOOK-->>KRN: 返回实测 JSON 结果与退出码 (无权访问主数据卷)
    end
    KRN-->>STUB: 返回擦除宿主机物理路径后的胶囊 JSON
    STUB-->>AG: 输出标准胶囊与 ORBIT 指引
```

> [!important] 静态 AST 守卫与 OS 级强隔离的安全边界区分：`GewuForge/workshop/tool_linter.py` 与微内核内联只读快照用于 Tier 0/1 下的**受信任域代码防误写与主卷完整性校验**（拦截常见写盘调用、越权导入、硬编码分区写盘与快照外泄），并非对抗恶意 Python 代码的沙箱；运行外部或不可信域包时，必须启用 Tier 2 降权 `gewu-nobody` 账户隔离或 Tier 3 无 Shell 只读容器隔离作为最终强安全边界。

### 2.4 Tier 3：跨主机网络隔离与离线摆渡
1. **外侧算力节点**：连接大模型 API 并在临时工作台运行重型 PDF/OCR `tools/*.py`；本地仅保留 `./gewu` 转发客户端与公开总纲、技能卡和工具脚本，任务结束后本地不留存业务数据卷。
2. **内侧数据金库节点**：切断外网连接，仅通过 mTLS 证书互验暴露窄腰命令接口（注：现网根网关 `./gewu` 已实现 `unix_socket` 转发，`mtls_https` 传输分支随重构阶段补齐），并开启 `AntiExfiltrationGuard` 防批量拖库限流器——限制单次 `query` 返回卡片数、`--lines` 分窗行数及每分钟出站字节量，异常全卷遍历直接触发 `GUARD: HALTED`。
3. **离线网闸摆渡**（SneakerNet）：对于完全无网络连通的环境，以附带 16 位哈希清单与签名的归档包（`<Domain>-vX.zip` / `review-pack.tar`）作为跨网闸交换介质，在内侧节点通过 `gewu_pkg verify` 与 `online / update` 离线完成域上线与升级。

### 2.5 本地编辑器与显影舞台在各隔离级别下的访问方式
- **Tier 1**：用户在本地使用任意 Markdown 编辑器直接打开独立加密分区上的 `volumes/`；
- **Tier 2**：人类桌面账户与后台受限 `gewu-agent` 账户分离，Agent 无法借用人类桌面会话越权读写数据卷；
- **Tier 3**：人类通过内网终端或 VDI 登录内侧数据节点，使用本地编辑器与绑定 `127.0.0.1` 的 `cockpit.html` 完成审阅与 `human-signoff` 签批，禁止将内侧 `volumes/` 通过 SMB/NFS 反向挂载到外侧联网算力机。

## 3. 挂载与传输配置文件（业务命令无需改动）

现网单工作区基线下，根网关 `./gewu` 读取只读配置文件 `gewu-mounts.json`（Tier 0 默认无需此文件，直接访问本地工作区 `./volumes/` 或经 `./gewu.command volumes set` 免软链外置的数据卷目录；数据卷路由基线由 `GewuSpace/SPACE.md` 的 `default_mount_mode` 与 `.runtime/volumes-config.json` 承载，跨空间分级槽位 `endpoints.json` 为后续演进预留，详见 [kernel-06](kernel-06-space-topology-and-communication.md)）：

```json
{
  "schema": "gewu.mounts/v1",
  "default_isolation_tier": "tier2_user_isolated",
  "domains": {
    "product": {
      "cartridge_public_dir": "<只读公开总纲技能与工具目录>/GewuProduct/public",
      "transport": {
        "kind": "unix_socket",
        "endpoint": "<本地内核守护套接字>/kernel.sock",
        "timeout_sec": 120
      }
    },
    "contract": {
      "cartridge_public_dir": "<只读公开总纲技能与工具目录>/GewuContract/public",
      "transport": {
        "kind": "mtls_https",
        "endpoint": "https://vault-appliance.internal:8443/gewu/v1/act",
        "client_cert_ref": "keychain://gewu-agent-client-cert",
        "ca_cert": "<内网根证书路径>/vault-ca.pem",
        "timeout_sec": 60
      }
    }
  }
}
```

无论底层处于哪种隔离级别，业务 Agent 调用的命令始终保持为 `./gewu.command contract status --scope CASE-2026-001`，返回的响应始终使用 `vol://` 逻辑句柄而不暴露宿主机物理路径。
