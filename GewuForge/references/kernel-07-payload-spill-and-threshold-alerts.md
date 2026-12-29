# GewuKernel 架构规范（07）：大输出自动溢写草稿台与临界态精确配额预警协议

本篇定义格物在宿主对话流锁定（Transcript-Immutable Host）条件下的上下文减负与运行态护栏协议：明确为何剔除无状态子进程中的 LLM Token 与成本估算，确立大输出自动溢写 `.runtime/workbenches/<alias>/<scope>/_spills/` 的触发阈值、截断预览规则与环形回收机制，并规范 4 类 `100%` 精确计量的临界态业务配额预警及 JSON 胶囊字段契约。

相关文档：
- [kernel-01-product.md](kernel-01-product.md)：问题复盘、窄腰命令集设计依据与整体分工
- [kernel-02-technical-architecture-and-spec.md](kernel-02-technical-architecture-and-spec.md)：单层微内核拓扑、原子落盘、状态流转、门禁校验与盒外工具协议
- [kernel-03-data-and-orchestration-protocol.md](kernel-03-data-and-orchestration-protocol.md)：文本载体分工、`16` 位哈希、`DOMAIN.md` 与 `schema/*.yaml` 词典及切片取证协议
- [kernel-04-ecosystem-and-migration-roadmap.md](kernel-04-ecosystem-and-migration-roadmap.md)：母机造域工程卷、待分发工具库、打包发布与 `gewu_pkg` 运维
- [kernel-05-decoupling-and-isolation-architecture.md](kernel-05-decoupling-and-isolation-architecture.md)：解耦边界与渐进式安全隔离部署拓扑
- [kernel-06-space-topology-and-communication.md](kernel-06-space-topology-and-communication.md)：单一同构 `GewuSpace` 薄控制面、跨平台宿主适配边界、单调治理与多域星型协同

> [!IMPORTANT]
> 架构核心不变量：常态未超阈值时零噪音（不注入空 `spill` 或 `alerts` 键，保持原 `3` 键胶囊结构 `100%` 向后兼容）；一切溢写文件统一落入工作区易失运行态 `.runtime/workbenches/<cli_alias>/<scope>/_spills/`，对 `volumes/` 数据卷保持零字节写入（完全兼容 `--mount-mode ro` 与跨空间只读挂载）；溢写落盘前强制经 `sanitize_paths` 擦除宿主机物理路径，且严禁在窄腰 CLI 新增专用开关参数。

## 1. 设计背景与边界取舍

### 1.1 宿主锁定对话流下的能力边界

格物作为宿主无关的领域账本与门禁底座，同时服务于各类主流终端与桌面编程 Agent 客户端。与具备自建推理循环、可自主改写历史消息列表（Self-Editing Context）的专用自治运行时不同，通用宿主客户端的对话历史由宿主进程单向追加管理，被调用的格物 CLI 子进程既无法读取宿主的系统提示词、工具挂载列表与历史推理块，也无法替宿主裁剪已进入上下文窗口的旧消息。

在这一运行边界下，必须在**进入标准输出之前**完成大载荷拦截，并仅透出 Agent 能够通过下一次格物命令立即采取纠正动作的确定性信号：

| 机制维度 | 剔除项（不纳入格物内核） | 保留并落地项（纳入格物微内核与盒外工具） | 取舍依据 |
| :--- | :--- | :--- | :--- |
| 上下文体积控制 | 事后建议 Agent 自行压缩历史对话 | 超阈值响应在写回 `stdout` 前自动溢写至 `.runtime/workbenches/.../_spills/`，终端仅回传结构化骨架、首尾切片与分段读取指令 | 一旦超大 JSON 打印至 `stdout`，即被宿主永久钉入历史上下文；唯有出站前落盘截断对所有宿主通用有效 |
| 资源与配额计量 | 估算当前会话累计 LLM Token、剩余上下文窗口百分比或 API 美元开销 | 仅在逼近格物自身确定性硬门禁或限流红线时注入 `capsule.alerts` 临界预警 | 单次无状态 CLI 子进程无法获知宿主分词器、Prompt Cache 命中率与商业计费倍率，近似估算既失真又制造常规噪音；格物自管的轮次、草稿台体积与出站字节则 `100%` 精确且可执行 |
| 窄腰参数面板 | 新增 `--spill`、`--meter`、`--max-bytes` 等额外 CLI 标志 | 零新增 CLI 参数，复用既有 `--compact`、`query --lines M:N`、`query --limit K` 与盒外 `window` 工具 | 严守窄腰命令集稳定性，避免增加中端模型的参数记忆与拼写出错率 |

### 1.2 3 条核心协议不变量

1. **常态零噪音不变量**（Zero-Noise Normalcy）：当单次输出未触及溢写阈值且无任何配额逼近临界值时，返回 JSON 不增加 `spill` 或 `alerts` 字段，`capsule` 严格维持 `{tag, summary, orbit_next}` 原有 `3` 键结构，确保 `90%` 以上常规调用零额外 Token 开销、存量测试与解析器 `100%` 无感兼容。
2. **只读卷兼容与易失落盘不变量**（Runtime-Only Spill）：溢写文件一律写入 `<workspace_root>/.runtime/workbenches/<cli_alias>/<scope>/_spills/`（目录权限 `0700`，文件权限 `0600`），严禁写入 `volumes/<Domain>-data/90-system/tmp/`。即使数据卷处于 `--mount-mode ro`、`acl mode isolate` 或远端跨空间只读挂载状态，溢写机制依然可靠工作且不污染卷 Git 状态。
3. **落盘即脱敏与防符号链接逃逸不变量**（Sanitized & Symlink-Safe）：写入 `_spills/*.json` 的完整载荷必须先经过 `sanitize_paths()` 清洗宿主机绝对路径；返回胶囊中的 `spill.path` 固定使用工作区相对路径（`.runtime/workbenches/...`），避免被出站脱敏器误擦除为 `<redacted-path>`；若溢写路径链上任意层级存在符号链接则立即拒绝溢写，防止软链越界覆盖。

## 2. 大输出自动溢写（Payload Spill）阈值与截断规范

### 2.1 全链路触发阈值矩阵

| 调用面与命令模式 | 触发阈值（满足任一条件即触发） | 溢写目标文件命名 | 终端内联保留内容 | 注入的下一步分段指令（`orbit_next` / `read_hint`） |
| :--- | :--- | :--- | :--- | :--- |
| `query --id A,B...`（未显式传 `--lines`） | 任一卡片正文 `> 160` 行，或单卡正文 UTF-8 字节 `> 8192`（`8 KiB`），或多卡正文总字节 `> 24576`（`24 KiB`） | `query-<sha16>.json` | 完整保留每张卡的 `meta`、`anchors`、`total_lines`、`freshness`、`body_sha256`、`approval_sha256`、`uri`；未超限卡保留全文，超限卡正文截断为「前 `30` 行 + 省略提示行 + 后 `15` 行」，并标记 `body_spilled: true` 与 `spilled_line_range` | 追加 `./gewu.command <alias> query --scope <S> --id <ID> --lines 31:150` |
| `query --id X --lines M:N`（已显式传行号切片） | **永不触发二次溢写**（仅受 `AntiExfiltrationGuard` 单窗行数上限约束） | 不生成溢写文件 | 精确返回所请求的 `[M, N]` 行号窗口正文、`line_range` 与 `total_lines` | 按需提示下一连续窗口或回退 `status` |
| `query` 列表检索（`--q` / `--type` / `--stale-only`） | 序列化后的 `data` UTF-8 字节 `> 32768`（`32 KiB`） | `search-<sha16>.json` | 保留 `count`、`total_matches`、`truncated` 及前 `10` 条命中的轻量索引字段 `{id, object_type, status, title, upstream_ids, uri}`，标记 `hits_spilled: true` | 追加带 `--type` 或 `--limit 20` 的收敛检索建议及单卡 `query --id` 示例 |
| `gate --mode review-pack` | 未结转待审卡 `len(uncarried_card_ids) > 5` 且序列化 `data > 12288` 字节（`12 KiB`），或序列化 `data > 24576` 字节（`24 KiB`） | `review-pack-<gate>-<pack_digest>.json` | 完整保留 `pack_digest`、`gate_id`、`gate_name`、`rubric`（若 `rubric` 超 `120` 行则保留前 `60` 行并标 `rubric_spilled: true`）、`carried_card_ids`、`uncarried_card_ids`、`command_template`，**且 `data.cards` 完整保留全部卡片元数据条目**（仅剥离未结转长卡的内联 `body`，标记 `body_spilled: true` 与 `cards_spilled: true`） | 保留盲审落盘命令模板，并追加首张待审卡 `query --scope <S> --id <FirstUncarriedID> --lines 1:120` |
| 盒外文档提取（`doc2md.py` / `fmt_convert.py convert`） | 原文原本即落盘于草稿台；当 `total_lines > 200` 或 `total_bytes > 16384`（`16 KiB`）时附加分段读取指引 | 原有草稿台提取文件（如 `.runtime/workbenches/.../extracted.md`） | JSON 回执恒定小体积，新增 `total_bytes`、`total_lines`、`headings`（前 `25` 条跳过代码围栏的标题行号索引）与 `preview_head`（前 `20` 行预览） | 超阈值时注入 `read_hint`（`fmt_convert.py` 指向 `window <md> --offset 0 --budget 3000`，`doc2md.py` 指向按章节行号分段读取） |

### 2.2 `gate --mode review-pack` 向后兼容契约

母机试车引擎（`workshop/engine.py`）与回归套件均依赖遍历 `review-pack` 返回的 `data.cards` 数组读取 `{id, object_type, title, carried_pass}` 构造逐卡盲审意见。因此当 `review-pack` 触发溢写时：
1. **禁止清空或删减 `data.cards` 数组长度**：每张目标卡仍在 `data.cards` 中保留完整结构化摘要 `{id, object_type, title, status, review_round, carried_pass, locked, upstream_ids, constraint_ids, total_lines, body_sha256}`；
2. **仅剥离大体积正文字符串**：对未结转卡移除内联 `body` 字段（或置 `body_spilled: true`），完整带 `body` 的盲审包原文保存在 `.runtime/workbenches/<alias>/<scope>/_spills/review-pack-<gate>-<pack_digest>.json`，既将终端 JSON 压缩至 `3~5 KiB`，又保持所有消费 `data.cards` 元数据的调用方 `100%` 兼容。

### 2.3 溢写目录生命周期与环形垃圾回收（Ring-Buffer GC）

```text
<WorkspaceRoot>/.runtime/workbenches/<cli_alias>/<scope>/
├── _spills/                                      # 自动溢写缓存区（0700 目录，不计入在途 wb-* 草稿台数量）
│   ├── query-8f1c2e904a7b31d2.json               # 0600 权限，已脱敏完整 data 载荷
│   └── review-pack-G5-7c4a8d09ca3762af.json      # 0600 权限，绑定 16 位 pack_digest
└── wb-20261212-103000-a1b2c3/                    # 显式开启的清洗草稿台（计入 active_workbenches）
```

1. **命名去重与原子替换**：`review-pack` 以 `<gate>-<pack_digest>` 命名，`query` 以完整 `data` 的 `sha256[:16]` 命名；相同内容重复查询时通过临时文件 `os.replace` 幂等覆盖，不产生重复垃圾文件。
2. **单作用域 `16` 文件环形上限**：每次写入新溢写文件后，按 `mtime` 对当前 `<scope>/_spills/*.json` 排序，仅保留最近 `16` 个溢写快照，超出部分静默清理。
3. **与显式草稿台计数隔离**：`_spills` 以底划线前缀命名，`status` 与 `workbench.py list` 扫描 `wb-*` 在途草稿台时自动跳过 `_spills/`，不会虚增 `active_workbenches_count`；但其磁盘占用字节纳入草稿区总空间积压监测。

## 3. 临界态精确配额预警（Threshold Alerts）规范

格物不在每次响应中附带常态仪表盘，仅当以下 `4` 类可 `100%` 精确计量的硬配额逼近熔断或死锁临界点时，在 `capsule.alerts` 中注入结构化预警项：

| 预警代码（`code`） | 等级（`level`） | 生效范围 | 精确触发条件 | 挂载动作面 | 标准处置建议（`action`） |
| :--- | :---: | :--- | :--- | :--- | :--- |
| `REVIEW_LAST_ROUND` | `warn` | Tier 0..3 全级别 | 当前门禁任一未结转目标卡的有效盲审轮次 `review_round == max_rounds - 1`（例如上限 `3` 轮时已处于第 `2` 轮，再退回 `1` 次即触发 `GUARD: HALTED` 锁死） | `status`（当前门禁）、`gate --mode check`、`gate --mode review-pack`、`gate --mode record-review`（退回时） | 提示剩余最后 `1` 次盲审机会，须严格逐条对照 `rubric` 修订或提请人类介入，避免盲目重提触发熔断 |
| `WORKBENCH_ACCUMULATED` | `warn` | Tier 0..3 全级别 | 合并扫描卷内遗留 `90-system/tmp/wb-*` 与 `.runtime/workbenches/<alias>/<scope>/wb-*`：在途 `wb-*` 数量 `>= 3`，或草稿台加 `_spills` 总体积 `> 10485760` 字节（`10 MiB`），或最老未清理 `wb-*` 存活时长 `>= 24` 小时 | `status`（及 `workbench.py open / list` 返回体） | 提示执行 `python3 <Domain>/`./gewu.command forge tool workbench` discard --scope <S> --id <wb_id>` 回收废弃草稿区 |
| `EGRESS_QUOTA_LOW` | `warn` | 启用有状态 `AntiExfiltrationGuard` 时（Tier 2/3 守护态或显式注入限流器） | 计入本次出站字节后，`60` 秒滑动窗口累计出站字节 `used_bytes_60s >= int(limit_bytes_60s * 0.75)`（达到 `75%` 水位且尚未超限报错） | `status`、`query`、`gate` 出站封装层 | 提示 `60` 秒窗口剩余出站字节配额不足 `25%`，改用 `--lines M:N` 精确切片或放缓批量拉取 |
| `QUERY_STREAK_HIGH` | `info` | 开启 `ops --mode debug-trace --enable` 的作用域或有状态守护进程 | 同一 `actor` 连续执行 `>= 4` 次只读 `query` 且期间无任何写操作（`put` / `trash` / `gate`），或连续 `>= 2` 次命中相同 `error_code` 的 `GUARD: PARAM_FIX` | `query` 及错误胶囊返回层 | 提示检查是否陷入只读空转或重复错误参数循环，按 `recovery_argv` 修正或收敛写入正式卡片 |

> [!NOTE]
> `QUERY_STREAK_HIGH` 在默认未开启 `debug-trace` 的普通单次 CLI 调用中保持零磁盘写入（尤其在 `--mount-mode ro` 下绝不向数据卷写计数文件）；开启 `debug-trace` 后，计数状态仅保存在 `.runtime/workbenches/<alias>/<scope>/_streak.json` 易失运行态文件中，写操作落盘即刻清零。

## 4. JSON 胶囊字段契约与跨空间（Tier 0..3）协同拓扑

### 4.1 胶囊扩展字段 JSON Schema 契约

常态响应与触发溢写、临界预警时的胶囊结构对比如图与样板所示：

1. **常态未超限响应**（保持 `3` 键极简形态，无 `spill`、无 `alerts`）：

```json
{
  "ok": true,
  "guard": "QA_GATE",
  "domain": "GewuProduct",
  "scope": "PROD-0001",
  "action": "query",
  "data": { "items": [ "..." ], "missing": [] },
  "capsule": {
    "tag": "[QA_GATE]",
    "summary": "读取 1 张卡片",
    "orbit_next": [
      "./gewu.command product status --scope PROD-0001"
    ]
  }
}
```

2. **同时触发大输出溢写与临界配额预警的响应样板**：

```json
{
  "ok": true,
  "guard": "QA_GATE",
  "domain": "GewuProduct",
  "scope": "PROD-0001",
  "action": "gate",
  "data": {
    "gate_id": "G5",
    "gate_name": "需求评审与待决疑问清零",
    "pack_digest": "7c4a8d09ca3762af",
    "cards_spilled": true,
    "carried_card_ids": ["REQ-0001"],
    "uncarried_card_ids": ["REQ-0002", "REQ-0003", "REQ-0004", "REQ-0005", "REQ-0006", "REQ-0007"],
    "cards": [
      {
        "id": "REQ-0002",
        "object_type": "requirement",
        "title": "跨境电子钱包回调超时关单保护",
        "status": "accepted",
        "review_round": 2,
        "carried_pass": false,
        "locked": false,
        "upstream_ids": ["SLC-0001", "SCN-0001"],
        "constraint_ids": ["REF-0001"],
        "total_lines": 186,
        "body_sha256": "9f86d081884c7d65",
        "body_spilled": true
      }
    ]
  },
  "capsule": {
    "tag": "[QA_GATE]",
    "summary": "已生成门禁 G5 盲审资料包（pack_digest=7c4a8d09ca3762af，本轮待审 6 张，前序已通过免重审 1 张；完整载荷已溢写至 .runtime/workbenches/product/PROD-0001/_spills/review-pack-G5-7c4a8d09ca3762af.json）",
    "orbit_next": [
      "./gewu.command product gate --scope PROD-0001 --id G5 --mode record-review --pack-digest 7c4a8d09ca3762af --verdict PASS --reviewer-Summary \"...\" --reviews-file -",
      "./gewu.command product query --scope PROD-0001 --id REQ-0002 --lines 1:120"
    ],
    "spill": {
      "spilled": true,
      "kind": "review_pack",
      "path": ".runtime/workbenches/product/PROD-0001/_spills/review-pack-G5-7c4a8d09ca3762af.json",
      "sha256_16": "7c4a8d09ca3762af",
      "original_bytes": 46820,
      "inline_bytes": 3410,
      "total_items": 7,
      "read_next": "./gewu.command product query --scope PROD-0001 --id REQ-0002 --lines 1:120"
    },
    "alerts": [
      {
        "code": "REVIEW_LAST_ROUND",
        "level": "warn",
        "gate_id": "G5",
        "blame_ids": ["REQ-0002"],
        "metric": { "current_round": 2, "max_rounds": 3, "rounds_left": 1 },
        "message": "门禁 G5 中卡片 REQ-0002 已处于第 2/3 轮盲审，若再次 REVISE_REQUIRED 将触发 HALTED 熔断停机",
        "action": "请严格逐条对照 rubric 核验 REQ-0002 后再提交盲审，或提请人类执行 mandate / human-signoff"
      }
    ]
  }
}
```

### 4.2 Tier 0..3 与跨空间（域空间 / 数据空间）执行位置划分

在 [kernel-06](kernel-06-space-topology-and-communication.md) 定义的同构空间与 Tier 0..3 隔离拓扑下，溢写落盘与配额计量的执行位置严格遵循「**谁持有配额谁出预警，谁面向 Agent 谁落溢写文件**」的分工原则：

```mermaid
flowchart LR
    subgraph CALLER["域空间 / 调用方工作区 (Agent 驻留侧)"]
        AG["宿主与业务 Agent"]
        GW["外层 gewu 总线 (本地调度或 IPC 转发)"]
        SP[".runtime/workbenches/<alias>/<scope>/_spills/"]
    end

    subgraph TARGET["执行侧微内核 (Tier 0/1 本地子进程 或 Tier 2/3 数据空间守护进程)"]
        KR["KernelRuntime + GateEngine"]
        AE["AntiExfiltrationGuard (60s 滑动窗字节限流)"]
        VOL["受控业务卷 volumes/<Domain>-data/"]
    end

    AG -->|"1. query / gate review-pack"| GW
    GW -->|"2. 本地拉起或 unix_socket / mtls_https"| KR
    KR -->|"3. 只读扫描或受控写入"| VOL
    KR -->|"4. 精确计算 REVIEW_LAST_ROUND + EGRESS_QUOTA_LOW"| AE
    AE -->|"5. 脱敏响应帧 (IPC 模式暂不在数据空间落 _spills)"| GW
    GW -->|"6. 超阈值时统一落盘域空间本地 _spills/ 并截断内联 JSON"| SP
    GW -->|"7. 返回精简胶囊 + capsule.spill + capsule.alerts"| AG
```

1. **Tier 0 / Tier 1**（本地子进程直调）：`KernelRuntime.execute_request` 直接在当前域空间的 `<workspace_root>/.runtime/workbenches/<alias>/<scope>/_spills/` 完成脱敏溢写落盘、截断内联 `data` 并组装 `capsule.spill` 与 `capsule.alerts`。
2. **Tier 2 / Tier 3**（跨用户 `unix_socket` 或跨机 `mtls_https`）：
   - 数据空间守护进程（`_ipc_mode = True`）负责精确计量 `REVIEW_LAST_ROUND` 与空间级 `EGRESS_QUOTA_LOW`（按完整出站载荷计入 `AntiExfiltrationGuard`，防止借溢写绕过防拖库字节限额），但**不在数据空间本地创建 `_spills/`**（因为域空间 Agent 无权读取数据空间磁盘）；
   - 数据空间将脱敏后的响应帧返回域空间外层 `gewu` 总线后，由域空间总线在本地 `.runtime/workbenches/<alias>/<scope>/_spills/` 统一执行溢写落盘与内联截断，再交还给宿主 Agent，保证 Tier 0 至 Tier 3 行为完全一致。
