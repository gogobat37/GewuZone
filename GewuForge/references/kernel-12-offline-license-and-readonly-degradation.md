# GewuKernel 架构规范（12）：纯标准库非对称离线授权（License）、试用期控制与只读告警降级协议

本篇定义微内核内置的离线商业授权与试用期管控协议：依托 `kernel-11` Nuitka 原生机器码闭源底座，在不引入任何第三方密码学扩展包（保持微内核 `100%` Python 标准库）的前提下，采用 **RSA-3072 非对称离线公钥验签**与**账本单调高水位防时钟回拨**机制，以统一的「带时限证书」覆盖产品试用与商业订阅，并确立「**未授权或授权到期统一降级只读**（锁死 `ro`）+ **胶囊结构化告警提示** + **写操作 `INPUT_REQUIRED` 停手汇报** + **自动激活 `Tier-3` 防拖库限流**」的温和而严密的管控闭环。

相关文档：
- [kernel-02-technical-architecture-and-spec.md](kernel-02-technical-architecture-and-spec.md)：窄腰命令集、返回胶囊（Capsule）协议与三类守卫状态标签
- [kernel-05-decoupling-and-isolation-architecture.md](kernel-05-decoupling-and-isolation-architecture.md)：`ro / rw / shadow-rw` 挂载隔离与 `Tier-3` `AntiExfiltrationGuard` 防拖库限流
- [kernel-07-payload-spill-and-threshold-alerts.md](kernel-07-payload-spill-and-threshold-alerts.md)：胶囊 `capsule.alerts` 结构化阈值预警通道与显影舞台联动
- [kernel-11-nuitka-binary-kernel-and-packaging.md](kernel-11-nuitka-binary-kernel-and-packaging.md)：微内核 Nuitka 原生编译、编译期公钥固化与空间级单二进制底座

> [!IMPORTANT]
> 架构核心不变量：微内核验签模块 `runtime/kernel/license.py` 严格控制在 `<= 160` 物理行、纯 Python 标准库零外部依赖；签发私钥仅存于母机离线签发环境，绝不进入代码仓或任何发行包，微内核仅在 Nuitka 编译期固化验签公钥模数；无论未配置证书、试用期结束还是订阅到期，客户本地历史业务账本**永远可读可查、绝不锁死用户数据资产**，同时一切新建、修改、模板套取与门禁推进写入口在内核底层强制熔断，并每次向 Agent 与人类输出清晰一致的授权提示。

## 1. 设计背景与商业授权策略总纲

### 1.1 离线 Agent 工作区的授权设计诉求

格物工作区（`GewuSpace`）运行于用户本地机器或内网隔离环境，核心用户交互由 AI Agent 调用 `./gewu.command` JSON 网关并结合显影舞台 `cockpit.html` 完成。其授权体系必须同时满足四项刚性诉求：

1. **纯离线免联网核验**：政企内网与本地研究环境无法连接外部授权服务器，授权核验必须在单进程微秒级离线完成，零网络请求。
2. **用统一有效期机制自然覆盖试用与正式订阅**：无需开发维护一套复杂的“免证体验版代码分支”。无论是 `7 / 14 / 30` 天短期试用授权，还是按年商业订阅或长期买断授权，本质都是母机私钥签发的一张带 `expires_at` 截止时间与 `allowed_domains` 范围的 `GewuSpace/license.json` 证书——通过授权时间即可精准控制试用周期。
3. **零数据绑架（Zero Data Hostage）与强续费抓手兼顾**：客户在 `volumes/` 沉淀的卡片、决策记录与交付包属于客户自身资产。当未配置证书或试用/订阅到期时，允许只读查阅既有账本能彻底消除企业采购的“停服锁库”顾虑；而冻结一切建卡、改卡、盲审与签批写操作，则精准卡住了持续业务生产与多主体演进的核心价值点。
4. **胶囊级显式提示，杜绝被 Agent 静默吞没或打崩 JSON**：在 Agent 驱动架构中，往标准错误流打印纯文本会破坏网关 JSON 解析，而把提示藏在冷门字段又会被大模型自动忽略。必须复用微内核标准 `capsule.alerts`、`capsule.summary` 与 `GUARD: INPUT_REQUIRED` 停手机制，使人类与 Agent 双方对授权状态一目了然。

### 1.2 全链路授权状态与请求分流拓扑

```mermaid
flowchart TD
    REQ["CLI / Tier-2 Socket 请求进入 gewu-kernel"] --> LOAD["读取 GewuSpace/license.json 与编译内置公钥"]
    LOAD --> VER["纯标准库 RSA-3072 公钥验签 + 机器指纹与域名核对"]
    VER -->|"无证书 / 签名不匹配 / 域名未授权"| DEG_U["降级态：UNLICENSED_READONLY"]
    VER -->|"签名与域名合法"| CLK["核对账本高水位时间戳 (防系统时钟回拨)"]
    CLK -->|"当前时间 < max_seen_ts - 24h"| DEG_C["降级态：CLOCK_ROLLBACK_READONLY"]
    CLK -->|"时钟正常"| EXP{"当前时间 <= expires_at (+ grace_days)?"}
    EXP -->|"已过期"| DEG_E["降级态：EXPIRED_READONLY (试用或订阅到期)"]
    EXP -->|"有效期内"| VAL["正常态：VALID (开放 rw / shadow-rw / ro，核对规模配额)"]

    DEG_U & DEG_C & DEG_E --> LOCK["强制覆写 mount_mode = ro + 自动挂载 Tier-3 防拖库限流"]
    LOCK --> CMD{"请求命令类型判定"}
    CMD -->|"status / query (仅限读既有账本) / capabilities / license"| ALLOW_RO["放行只读执行 + summary 加只读前缀 + capsule.alerts 注入授权提示"]
    CMD -->|"put (含 --template) / trash / gate 写模式 / ops 写模式"| BLOCK_W["阻断写入：返回 GUARD: INPUT_REQUIRED (terminal=true, E_LICENSE_READONLY) + 本机申请码"]
```

### 1.3 授权状态行为对照表

| 授权判定状态 | 触发条件 | 微内核挂载与限流策略 | 只读查询表现（`status / query`） | 写操作与模板套取表现（`put / trash / gate`） |
| :--- | :--- | :--- | :--- | :--- |
| **`VALID`**（正常有效） | 签名合法、域名与机器匹配、未超期且时钟正常 | 允许 `rw / shadow-rw / ro`，按证书配额运行 | 正常返回；若距到期 `<= 14` 天，在 `capsule.alerts` 附 `info` 级续期提醒 | 正常开放全部建卡、修订、盲审与冻结能力 |
| **`EXPIRED_READONLY`**（试用或订阅到期） | 持有合法签名证书，但当前时间已超过 `expires_at`（及宽限期） | **强制锁死 `ro`** + 自动启用 `AntiExfiltrationGuard` | 放行既有账本读取；`summary` 冠以 `[只读·试用已到期]` 或 `[只读·授权已到期]`，并注入 `warn` 告警 | 立即返回 `GUARD: INPUT_REQUIRED`（`E_LICENSE_EXPIRED_READONLY`），Agent 停手并向用户展示续期指引 |
| **`UNLICENSED_READONLY`**（未授权或越权域） | 未放置 `license.json`、签名校验失败、机器指纹不符或当前业务域不在 `allowed_domains` 内 | **强制锁死 `ro`** + 自动启用 `AntiExfiltrationGuard` | 放行本地已有卡片只读查阅（不锁用户磁盘数据）；`summary` 冠以 `[只读·未授权]` 并注入含本机申请码的 `warn` 告警 | 立即返回 `GUARD: INPUT_REQUIRED`（`E_LICENSE_UNLICENSED_READONLY`），同时**拦截零写盘的 `put --template`** 防止套取未购行业域模板 |
| **`CLOCK_ROLLBACK_READONLY`**（时钟回拨异常） | 系统当前时间早于数据卷历史高水位时间戳超过 `24` 小时 | **强制锁死 `ro`** + 自动启用 `AntiExfiltrationGuard` | 放行只读查阅；注入 `LICENSE_CLOCK_ROLLBACK` 告警提示校准系统时间 | 返回 `GUARD: INPUT_REQUIRED`（`E_LICENSE_CLOCK_ROLLBACK`），封死“调慢系统时间无限白嫖试用期”漏洞 |

## 2. 纯标准库非对称公钥验签架构（零外部依赖）

### 2.1 为什么严禁对称密钥 `HMAC`，又无需引入第三方 C 密码库

1. **对称密钥在离线客户端等同于裸奔**：若使用 `hmac.new(SECRET_KEY, ...)`，校验所需的 `SECRET_KEY` 必须存在于客户端二进制内。一旦攻击者通过内存转储或逆向提取出该对称密钥，即可自行签发任意永久企业版证书（Keygen）。因此**必须采用非对称密码学**：客户端二进制内仅存公钥（Public Key），即使公钥被完全公开提取，任何人在没有母机私钥（Private Key）的情况下也无法伪造哪怕一张合法的试用证书。
2. **利用 Python 原生大整数算术实现 `60` 行纯标准库 RSA-3072 验签**：若为验签引入 `cryptography` 等第三方库，不仅打破微内核纯标准库铁律，还会在 Nuitka 三端打包时引入复杂的动态库兼容问题。而 RSA 非对称公钥验签的数学本质极其纯粹——仅需一次大整数模幂运算：
   $$m = s^e \bmod n$$
   Python 内置 `int` 原生支持任意精度大整数，且内置三参数函数 `pow(sig_int, 65537, modulus_n)` 采用底层 C 语言快速模幂实现（单次 RSA-3072 验签耗时 **`< 0.4 ms`**）。配合标准库 `hashlib.sha256`、`hmac.compare_digest` 与定长 **RSASSA-PKCS1-v1_5**（严格 ASN.1 DER SHA-256 DigestInfo 前缀定长比对，杜绝 Bleichenbacher 低指数攻击，固定公钥指数 $e = 65537$）或 **RSASSA-PSS** 填充核验，`60` 行以内纯标准库代码即可达到工业级密码学安全强度。

### 2.2 密钥体系、多钥轮换与开发态免打扰

- **母机离线私钥保管**：RSA-3072 私钥仅存放于发版负责人受控的离线密钥库（通过环境变量 `GEWU_LICENSE_SIGNING_KEY_FILE` 喂给母机签发工具 `forge issue-license`），严禁出现在 Git 仓库、构建缓存或任何 `.zip` 包中。
- **双公钥槽位平滑轮换**（`TRUSTED_PUBLIC_KEYS`）：编译期注入的 `_build_consts.py` 支持以 `{key_id: modulus_hex}` 字典形式同时内置主用公钥与备用轮换公钥（如 `"gwk-2026-main"` 与 `"gwk-2027-next"`），证书头声明 `key_id`，便于未来平滑轮换签发密钥而不影响存量有效证书。
- **母机源码开发态与试车沙盘兼容**：
  - 当运行于未开启闭源锁（`COMPILED_BINARY == False`）的母机明文研发仓库，且未显式设置 `GEWU_ENFORCE_LICENSE=1` 时，默认赋予 `DEV_SOURCE_MODE` 研发通行态，保证母机日常单元测试与造域开发零摩擦；
  - 设置 `GEWU_ENFORCE_LICENSE=1`（或运行 Nuitka 编译出的生产二进制底座）时，强制启用完整离线公钥验签闭环。

## 3. 离线证书（`license.json`）格式与多维度管控规格

### 3.1 证书加载路径与规范化签名信封

微内核按以下顺序查找授权证书：
1. 环境变量 `GEWU_LICENSE_FILE` 指定的路径（便于容器编排挂载 Secret）；
2. 空间标准路径 `GewuSpace/license.json`；
3. 工作区运行时路径 `.runtime/license.json`。

证书文件采用人类易读且无编码歧义的扁平信封 JSON 结构，签名前对 `payload` 对象按 `json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")` 生成唯一确定性字节序列：

```json
{
  "schema": "gewu.license/v1",
  "key_id": "gwk-2026-main",
  "algorithm": "RS3072-SHA256-PSS",
  "payload": {
    "license_id": "LIC-2612-8f3a9c12",
    "customer": "示例科技研发中心",
    "edition": "trial",
    "issued_at": "2026-12-15T00:00:00Z",
    "not_before": "2026-12-15T00:00:00Z",
    "expires_at": "2026-12-29T23:59:59Z",
    "grace_days": 0,
    "binding_mode": "machine",
    "machine_code": "MCH-9a4f2c81e0b37d56",
    "allowed_domains": ["*"],
    "quotas": {
      "max_scopes_per_domain": 5,
      "max_active_cards_per_scope": 500,
      "allow_tier2_daemon": true
    }
  },
  "signature": "b64url_encoded_384_byte_rsa3072_pss_signature..."
}
```

### 3.2 证书载荷字段与管控语义字典

| 字段路径 | 类型 | 必填 | 校验逻辑与业务管控作用 |
| :--- | :--- | :---: | :--- |
| `license_id` | `str` | 是 | 全局唯一证书编号（如 `LIC-yymm-<hex8>`），写入审计日志与状态自检输出 |
| `customer` | `str` | 是 | 被授权组织或个人显示名称，在 `space license` 与显影舞台页头展示归属感 |
| `edition` | `str` | 是 | 枚举：`trial`（限时试用版）\| `standard`（标准版）\| `enterprise`（企业版）；决定到期提示文案与默认特性集 |
| `not_before` / `expires_at` | `str` | 是 | UTC ISO-8601 起止时间；**试用控制核心开关**：签发 `14` 天 `trial` 证即赋予 `14` 天完整读写体验，到期自动平滑转只读 |
| `grace_days` | `int` | 否 | 商业版续费宽限天数（默认 `0`，正式年付版可设 `7` 天宽限期：宽限期内仍可写但每次强告警，超宽限期锁死 `ro`） |
| `binding_mode` | `str` | 是 | 枚举：`machine`（绑定单机申请码）\| `workspace`（绑定工作区实例指纹，适合固定团队目录）\| `unbound`（不绑硬件，适合短期公开试用码或容器弹性节点） |
| `machine_code` | `str` | 条件 | 当 `binding_mode == "machine"` 时必填，须与本机实时计算的 `MCH-<hex16>` 完全一致 |
| `allowed_domains` | `list[str]` | 是 | `["*"]` 代表全业务域通用；指定列表（如 `["GewuTicket", "GewuContract"]`）时，未在列表内的域自动进入 `UNLICENSED_READONLY` 只读态 |
| `quotas.max_scopes_per_domain` | `int` | 否 | 单域允许初始化的最大业务作用域数（在 `ops --mode init-scope` 与新建作用域 `put` 时核验，超限报 `E_LICENSE_QUOTA_EXCEEDED`） |
| `quotas.max_active_cards_per_scope` | `int` | 否 | 单作用域最大在线非冷态卡片数（在 `put` 新建卡片时核验；已有超额老库仍允许只读查询） |
| `quotas.allow_tier2_daemon` | `bool` | 否 | 是否允许启动 `ops --mode serve-socket` 高速常驻守护通道 |

### 3.3 隐私安全的跨平台机器申请码（`MCH-<hex16>`）

为支持单机绑定且绝不侵犯用户隐私或泄露宿主机敏感信息，微内核提供零特权、不可逆的 `16` 位机器申请码提取函数 `compute_machine_code()`：

1. **只读读取操作系统原生平台标识**：
   - **macOS**：读取系统平台 UUID（优先解析 IOKit / `ioreg -rd1 -c IOPlatformExpertDevice` 中的 `IOPlatformUUID`）；
   - **Linux**：按序读取 `/etc/machine-id` 或 `/var/lib/dbus/machine-id`（容器环境叠加挂载根设备号标识）；
   - **Windows**：通过标准库 `winreg` 只读读取 `HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Cryptography\MachineGuid`。
2. **单向加盐哈希脱敏**：将原始硬件标识拼接固定域分隔盐值 `"gewu.machine.v1:"` 后计算 `SHA-256` 前 `16` 位十六进制，输出格式为 `MCH-9a4f2c81e0b37d56`。原始硬件 UUID 从不落盘、从不进入胶囊输出。
3. **短期公开试用码免绑机器**：发版方若希望在社群或官网发放一张无需用户先发申请码的“7 天公开体验卡”，只需签发 `edition: "trial", binding_mode: "unbound", expires_at: "<7天后>"` 的通用 `license.json`，新用户开箱即获 `7` 天全功能体验，到期自动转只读并提示凭本机 `MCH-<hex16>` 申请正式授权。

## 4. 防系统时钟回拨与抗机器码篡改加固

### 4.1 账本高水位单调时钟核验（防改系统时间续命）

针对离线限时试用最常见的“回调操作系统日期”绕过手段，微内核利用格物账本自带的丰富时间戳构建**双向单调时间锁**：

1. **多源历史最大时间戳采样**（`max_seen_utc`）：
   每次内核初始化时，快速采样以下四个来源的最大合法 UTC 时间戳（过滤未来异常噪点，即仅采纳曾被合法运行记录过的水位）：
   - `.runtime/identity/.clock-hwm.json`（工作区级签名/校验单调高水位记录，每次正常运行时当 `now > hwm` 自动前推更新）；
   - 当前作用域 `90-system/logs/devlog.jsonl` 尾部最近 `20` 条操作记录的 `ts`；
   - 当前作用域 `90-system/state/gates.json` 中各门禁记录的 `updated_at / signoff_at`；
   - 当前作用域已扫描卡片集合中 `meta["updated_at"]` 的最大值。
2. **回拨容忍窗口与熔断判定**：
   - 允许 **`24` 小时**以内的轻微偏差（彻底避免跨时区差旅、虚拟机休眠唤醒或 NTP 秒级校准造成误伤）；
   - 一旦检测到 `now_utc < max_seen_utc - 24h`，立即判定为系统时钟异常回拨，强制进入 `CLOCK_ROLLBACK_READONLY` 只读态，直至用户将系统时钟恢复至正常当前时间（`>= max_seen_utc`）。

### 4.2 上下文强耦合防单点二进制 Patch

为抬高针对 Nuitka 二进制指令层的单点跳转修改（`NOP / JMP` Patch）成本，授权核验严格遵守两条编码铁律：

1. **禁止布尔返回值设计**：`verify_runtime_license(...)` 不返回 `True / False`，而是构造并返回携带运行策略的不可变对象 `LicenseGrant(state, effective_mount_mode, max_scopes, max_cards, anti_exfil_guard, alert_item, deny_error_code, deny_message)`。
2. **多组件消费授权凭证**：
   - `KernelRuntime.execute_request` 直接从 `LicenseGrant.effective_mount_mode` 派生挂载模式（当 `state != "VALID"` 时无条件锁死 `"ro"`，且优先于 CLI `--mount-mode` 参数与环境变量）；
   - `KernelRuntime` 在 `state != "VALID"` 时从 `LicenseGrant.anti_exfil_guard` 自动激活 `AntiExfiltrationGuard(max_cards=15, max_lines=250, max_bytes_per_min=262144)`；
   - `IDStore.assert_writable()`、`IDStore.generate_template()`、`GateEngine` 写方法与 `workshop` 工坊入口同时独立校验 `self.license_grant.allows_write()`——攻击者即便在入口篡改一处分支，后续写盘与门禁仍会因缺少有效 `VALID` 凭证对象而触发异常中止。

## 5. 只读降级行为矩阵与胶囊提示协议

### 5.1 全命令放行与阻断精确矩阵

当处于任一只读降级态（`UNLICENSED_READONLY` / `EXPIRED_READONLY` / `CLOCK_ROLLBACK_READONLY`）时，各命令行为严格定义如下：

| 命令与子模式 | 降级态是否放行 | 详细行为说明 |
| :--- | :---: | :--- |
| `capabilities` / `--help` | **放行** | 正常输出域能力声明，并在顶层附加 `license_status` 摘要字段 |
| `space license` / `ops --mode license-status` | **放行** | 输出本机 `MCH-<hex16>` 申请码、证书详情、当前状态与激活步骤 |
| `ops --mode list-scopes \| verify-firmware \| debug-trace`（只读查询） | **放行** | 允许查看已有作用域列表、验证固件完整性与读取历史诊断轨迹（禁 `--level / --clear` 写参数） |
| `status [--scope <S>] [--package <P>]` | **放行 + 告警** | 完整返回既有账本门禁进度与待办罗盘，`mount_mode` 显示为 `"ro"`，`capsule.alerts` 注入授权提示 |
| `query`（`--id / --q / --stale-only / --brief`） | **受限放行 + 告警** | 允许查阅本地既有卡片与因果关系，但**自动受 Tier-3 限流约束**（单次 `limit <= 15`、单分钟流量上限），且在 `UNLICENSED_READONLY` 下屏蔽未购域内置 `--usecase` 全文导出 |
| `put --template` | **阻断** | 虽然零写盘，但为防止未授权状态套取高价值行业域建卡样板，统一按授权不足拦截 |
| `put`（一切建卡、改卡、`--attach`、`--ingest-from`、`--replace-span`、`--batch`） | **阻断** | 返回 `exit_code=2`、`guard="GUARD: INPUT_REQUIRED"`、`terminal=true` |
| `trash`（`offline / delete / restore`） | **阻断** | 返回 `GUARD: INPUT_REQUIRED`，禁止变更既有卡片生命周期 |
| `gate --mode check` | **放行 + 告警** | 允许只读验算既有卡片是否满足第一阶段硬规则（不写 `gates.json` 状态） |
| `gate --mode review-pack \| record-review \| human-signoff \| reset-review \| reopen-revision \| mandate` | **阻断** | 禁止导出盲审包推进新审阅、记录审阅结论或执行冻结/解冻写操作 |
| `ops --mode init-scope \| move-subdir \| resolve-id-conflict \| shadow-* \| archive-sweep` | **阻断** | 一切改动磁盘目录或卡片的运维子模式全部阻断 |

### 5.2 只读放行时的胶囊告警（`capsule.alerts`）规范

在降级只读态下执行 `status` 或 `query` 成功返回（`ok: true`）时，保持 `data` 原有业务结构 `100%` 不变，仅在 `capsule` 内注入两处标准提示：

1. **`capsule.summary` 状态前缀**：自动冠以 `[只读·未授权] `、`[只读·试用已到期] ` 或 `[只读·授权已到期] `，确保即使只看单行摘要也能立即感知当前处于只读保护模式。
2. **`capsule.alerts` 结构化告警项**（与 `kernel-07` 告警协议完全同构）：
   ```json
   {
     "code": "LICENSE_EXPIRED_READONLY",
     "level": "warn",
     "metric": {
       "license_state": "EXPIRED_READONLY",
       "edition": "trial",
       "expired_at": "2026-12-29T23:59:59Z",
       "machine_code": "MCH-9a4f2c81e0b37d56"
     },
     "message": "当前试用授权已于 2026-12-29 到期，工作区已自动转为只读保护模式（历史账本可正常查阅，新建与修改已锁定）",
     "action": "请凭本机申请码 MCH-9a4f2c81e0b37d56 获取正式授权证书并保存至 GewuSpace/license.json"
   }
   ```
3. **显影舞台 `cockpit.html` 常驻横幅联动**：`store._project_cockpit_stage`（以及只读状态快照）在 `stage-delta.json` 中透传 `license_banner` 字段，前端舞台检测到降级只读态时在顶部展示醒目琥珀色提示条与申请码一键复制按钮。

### 5.3 写操作拦截时的 `GUARD: INPUT_REQUIRED` 停手契约

当 Agent 在未授权或到期状态下尝试执行 `put / trash / gate` 写操作时，微内核**严禁返回 `GUARD: PARAM_FIX`**（避免诱导 Agent 反复调整命令参数做无效重试），必须返回 `terminal: true` 的 `GUARD: INPUT_REQUIRED` 胶囊：

```json
{
  "ok": false,
  "guard": "GUARD: INPUT_REQUIRED",
  "status": "GUARD: INPUT_REQUIRED",
  "terminal": true,
  "domain": "GewuProduct",
  "scope": "PROD-0001",
  "error_code": "E_LICENSE_EXPIRED_READONLY",
  "failed_rule": "当前授权（LIC-2612-8f3a9c12，trial）已于 2026-12-29T23:59:59Z 到期，写操作已锁定；历史数据可继续通过 status / query 只读查阅",
  "message": "当前授权（LIC-2612-8f3a9c12，trial）已于 2026-12-29T23:59:59Z 到期，写操作已锁定；历史数据可继续通过 status / query 只读查阅",
  "blame_ids": [],
  "license": {
    "state": "EXPIRED_READONLY",
    "edition": "trial",
    "machine_code": "MCH-9a4f2c81e0b37d56",
    "license_path": "GewuSpace/license.json"
  },
  "capsule": {
    "tag": "[GUARD: INPUT_REQUIRED]",
    "summary": "[只读·试用已到期] 写操作需有效授权：请向用户汇报本机申请码 MCH-9a4f2c81e0b37d56 以放置或更新 GewuSpace/license.json",
    "orbit_next": [
      "./gewu.command space license",
      "./gewu.command product status --scope PROD-0001"
    ]
  }
}
```

按照全工作区 `AGENTS.md` 铁律，任何客户端 Agent 收到 `GUARD: INPUT_REQUIRED`（`terminal: true`）均会立即停止写操作，将申请码 `MCH-9a4f2c81e0b37d56` 与激活路径清晰转达给人类用户。

## 6. 母机签发工具链、空间自检命令与实施路线

### 6.1 母机端密钥生成与证书签发命令（`GewuForge` 专属）

签发工具仅存在于造域母机 `GewuForge/workshop/license_issuer.py`（绝不下发给客户端），提供两条工坊子命令：

1. **离线生成 RSA-3072 根密钥对**（仅首次初始化时在离线安全目录运行一次）：
   ```sh
   ./gewu.command forge keygen-license \
     --key-id gwk-2026-main \
     --private-out <离线安全目录>/gewu-license-root.pem \
     --public-out GewuForge/substrate/license-pubkeys.json
   ```
2. **按天数或截止日期签发试用证 / 商业证**：
   ```sh
   # 签发 14 天免绑机器的公开体验试用证
   GEWU_LICENSE_SIGNING_KEY_FILE=<离线安全目录>/gewu-license-root.pem \
   ./gewu.command forge issue-license \
     --customer "公开评估试用" \
     --edition trial \
     --days 14 \
     --binding unbound \
     --domains "*" \
     --out trial-14d-license.json

   # 凭客户机器申请码签发 365 天指定业务域正式商业证
   GEWU_LICENSE_SIGNING_KEY_FILE=<离线安全目录>/gewu-license-root.pem \
   ./gewu.command forge issue-license \
     --customer "某企业架构部" \
     --edition enterprise \
     --days 365 \
     --grace-days 7 \
     --binding machine \
     --machine-code MCH-9a4f2c81e0b37d56 \
     --domains "GewuTicket,GewuProduct,GewuAtlas" \
     --out customer-license.json
   ```

### 6.2 客户端空间授权自检与安装命令（`GewuSpace`）

终端用户通过 `./gewu.command space license` 管理本地证书：

- `./gewu.command space license`：显示本机 `MCH-<hex16>` 申请码、当前证书状态（`VALID / EXPIRED_READONLY / UNLICENSED_READONLY`）、授权客户名、版本档位、授权业务域列表、到期时间与剩余天数；
- `./gewu.command space license --install <证书文件路径>`：在安装前先调用内核验签逻辑干跑核验签名、机器码与有效期，核验通过后以 `0644` 权限原子写入 `GewuSpace/license.json`（若证书文件损坏或机器码不匹配则直接报错拒绝覆盖旧证书）。

### 6.3 错误码、告警码与分阶段实施清单

| 代码标识 | 类别 | 触发场景 |
| :--- | :--- | :--- |
| `LICENSE_EXPIRING_SOON` | `capsule.alerts` (`info`) | 证书有效但剩余有效期 `<= 14` 天 |
| `LICENSE_GRACE_PERIOD` | `capsule.alerts` (`warn`) | 已过 `expires_at` 但仍处于商业宽限期 `grace_days` 内（暂未锁死写入） |
| `LICENSE_UNLICENSED_READONLY` | `capsule.alerts` (`warn`) | 未配置证书、签名无效、机器码不符或当前域未授权，只读放行提示 |
| `LICENSE_EXPIRED_READONLY` | `capsule.alerts` (`warn`) | 试用或正式订阅已到期，只读放行提示 |
| `LICENSE_CLOCK_ROLLBACK` | `capsule.alerts` (`warn`) | 检出系统时钟早于账本历史高水位超 `24` 小时，只读放行提示 |
| `E_LICENSE_UNLICENSED_READONLY` | 错误码 (`INPUT_REQUIRED`) | 未授权状态下执行 `put`（含 `--template`）、`trash`、`gate` 写模式或 `ops` 写模式 |
| `E_LICENSE_EXPIRED_READONLY` | 错误码 (`INPUT_REQUIRED`) | 试用或正式授权到期后执行任何写操作或模板套取 |
| `E_LICENSE_CLOCK_ROLLBACK` | 错误码 (`INPUT_REQUIRED`) | 时钟回拨保护生效期间执行任何写操作 |
| `E_LICENSE_QUOTA_EXCEEDED` | 错误码 (`INPUT_REQUIRED`) | 有效授权下新建作用域或卡片数达到 `quotas` 档位上限 |

**分阶段落地与回归验证要求**：
1. **微内核验签与降级核心**（`SYS` 单 #1）：新增纯标准库 `GewuForge/substrate/kernel/license.py`（`<= 160` 行），实现 RSA-3072 PSS 公钥验签、`compute_machine_code`、账本四源单调时钟核验与 `LicenseGrant` 上下文，并在 `cli.py`、`store.py`、`gates.py` 完成只读锁死、告警注入、`put --template` 拦截与 `Tier-3` 自动限流挂载。
2. **母机签发器与空间自检命令**（`SYS` 单 #2）：实现 `GewuForge/workshop/license_issuer.py`（纯标准库大素数生成或调用宿主机 `openssl` 生成 RSA-3072 密钥对与 PSS 签名）及 `GewuSpace` `space license [--install]` 子命令，与 `kernel-11` `forge build-kernel` 编译期公钥注入打通。
3. **专项正反例安全单测**：在 `run_forge_tests.py` 覆盖：① 有效试用证全读写通行与临期提醒；② 试用证到期后 `status/query` 正常可读且携带 `LICENSE_EXPIRED_READONLY` 告警、`put/trash/gate/put --template` 全部返回 `GUARD: INPUT_REQUIRED`；③ 篡改 `license.json` 任意 `1` 字节（如延长 `expires_at` 或篡改 `allowed_domains`）立即验签失败降级只读；④ 伪造系统时钟倒退 `48` 小时触发 `E_LICENSE_CLOCK_ROLLBACK`；⑤ 未授权降级态自动触发 `Tier-3` `E_ANTI_EXFIL_CARD_CAP` 防批量拖库。
