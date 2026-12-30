---
name: space-playbook
description: GewuSpace 空间控制面总控操作手册。执行 Agent 执勤签到、身份与权限模式治理、零明文超管提权与收回、卷级 ACL、防重放人类签批（门禁/SYS 前置审阅/母机发布）、空间体检、包上下线与数据卷运维时启用。
---
# GewuSpace 空间治理、鉴权、超管提权与签发全流程手册

> 跨平台网关入口：macOS / Linux 使用 `./gewu.command`，Windows PowerShell / CMD 使用 `.\gewu.cmd`；统一使用内置解释器（macOS/Linux `python3`，Windows `python`）。严禁在 `GewuSpace/` 或输出回执中写入宿主机绝对物理路径。

---

## 1. Agent 执勤签到与身份模式（Authentication & Identity）

1. **进场查态与签到**：新会话先查当前执勤身份，未签到时领取防撞名英文代号（含 1–22 号客户端）与防冒签工牌（`--badge`）：
   ```sh
   ./gewu.command whoami
   ./gewu.command checkin --client antigravity --model <模型短名> --role main
   ```
   - 盲审/并行子代理必须独立签到并绑定父代号（主会话严禁代签盲审）：
     ```sh
     ./gewu.command checkin --client antigravity --role reviewer --subagent --parent-actor <父代号>
     ```
   - 接续既有执勤身份：`./gewu.command checkin --resume <代号> [--badge <工牌>]`。
   - 无持久会话 ID 的终端：每次调用显式携带 `--actor <代号> [--badge <工牌>]`，或导出环境变量 `GEWU_ACTOR`（及 `GEWU_BADGE`）。
2. **查看与切换身份守卫模式**（单调只收紧，禁止 Agent 自行降级）：
   ```sh
   ./gewu.command identity-mode
   ./gewu.command identity-mode --set enforce|remind|auto \
     [--require-badge on|off] \
     [--human-control-level delegated|human_only|inherit [--domain <域>]] \
     --by User
   ```
   - `enforce`：写操作强制校验已签到代号与工牌；`remind`：放行但附带签到提醒；`auto`：静默填 `Agent`。
   - `human_control_level`：`delegated` 允许 Agent 在人类显式指令下代执行普通受控动作并记入 `admin-audit.jsonl`；`human_only` 强制人类在本地终端亲自执行（**微内核源码修改在任何模式下均强制人类亲自批签**）。

---

## 2. 零明文超管防护：初始化、提权、查态与收回（Super-Admin）

凡遇到 `E_ADMIN_AUTH_REQUIRED`（人类专属签批、`SYS` 预审批准、`forge publish`、`space governance`、`--actor/--by User`），须由人类在本地终端完成零明文提权：

1. **首次初始化超管口令**（仅需执行一次，口令经 `--passphrase-stdin` 传入，绝不进命令行参数与历史）：
   - macOS / Linux（zsh / bash）：
     ```sh
     read -s "PW?设置超管口令: " && echo "" && printf '%s\n' "$PW" | ./gewu.command admin init --passphrase-stdin --enforce-badge on && unset PW
     ```
   - Windows PowerShell：
     ```powershell
     $pw = Read-Host "设置超管口令" -AsSecureString
     $plain = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($pw))
     $plain | .\gewu.cmd admin init --passphrase-stdin --enforce-badge on
     Remove-Variable pw, plain
     ```
2. **临时提权并导出会话令牌**（参数为 `--ttl-min <分钟>`，不是 `--ttl`；单次动作可加 `--once`）：
   - macOS / Linux：
     ```sh
     read -s "PW?超管口令: " && echo "" && printf '%s\n' "$PW" | ./gewu.command admin elevate --passphrase-stdin --ttl-min 30 && unset PW
     ```
   - 将输出 JSON 中的 `admin_token`（`gwa_...`）导出到当前终端（同终端后续多条 `--actor/--by User` 命令自动复用）：
     ```sh
     export GEWU_ADMIN_TOKEN="gwa_..."        # macOS / Linux
     $env:GEWU_ADMIN_TOKEN = "gwa_..."        # Windows PowerShell
     ```
3. **查看提权与守卫状态**：
   ```sh
   ./gewu.command admin status
   ```
4. **用完立即收回超管**（操作名是 `revoke`，不是 `invoke`）：
   ```sh
   ./gewu.command admin revoke --all && unset GEWU_ADMIN_TOKEN
   ```

---

## 3. 单调治理基线、受控资产封存与卷级 ACL

1. **空间治理策略**（写入 `GewuSpace/policies/governance.yaml`，单调收紧）：
   ```sh
   ./gewu.command space governance \
     [--identity-mode enforce|remind|auto] \
     [--require-badge on|off] \
     [--acl-mode off|isolate|strict] \
     [--human-control-level delegated|human_only|inherit [--domain <域>]] \
     [--require-sealed on|off] \
     [--domain-files-guard strict] \
     --by User
   ```
2. **受控域资产哈希封存**（防业务执行期私改域文件，检出篡改以 `E_DOMAIN_ASSETS_TAMPERED` 熔断）：
   ```sh
   ./gewu.command space seal-domain <Domain|all> [--lock] --by User
   ```
3. **卷级 ACL 隔离与授权**：
   ```sh
   ./gewu.command acl status
   ./gewu.command acl mode --set off|isolate|strict
   ./gewu.command acl grant --actor <代号> --domain <域|*> [--scope <实例|*>] --perm rw|ro|none
   ./gewu.command acl bind-scope --actor <代号> --domain <域> --scope <实例>
   ./gewu.command acl revoke --actor <代号> [--domain <域|*>] [--scope <实例|*>]
   ```

---

## 4. 人类防重放签批与发布签发全流程（Signoff & Issuance）

所有人类签批操作均强制防重放校验（`--expected-sha`），须先读取最新 16 位指纹再签批：

### 4.1 业务门禁人工拍板（`human-signoff`）与疑问裁决

1. 查看待签门禁获取 16 位 `pack_digest`：`./gewu.command <alias> gate --scope <Scope> --id <Gate> --mode check`
2. 人类提权后签批放行：
   ```sh
   ./gewu.command <alias> gate --scope <Scope> --id <Gate> \
     --mode human-signoff --expected-sha <pack_digest> \
     --by User --note "<签批依据>" --actor User
   ```
3. 卡片必清疑问裁决：先 `query --id <CardID>` 取 `approval_sha256`，再执行 `put --id <CardID> --expected-sha <approval_sha256> --resolve-question <idx> --answer "<裁决>" --by User --actor User`。

### 4.2 系统变更 `SYS` 工单与微内核签发闭环

> **不可绕过红线**：凡修改 `GewuForge/substrate/kernel/`、`GewuForge/runtime/kernel/` 或任意域 `runtime/kernel/`，必须在**前置审阅**与**母机发布**两处均由人类亲自提权批签，严禁 Agent 代签或互批。

1. **确认干净 Git 基线并建单**（Agent 执行）：
   ```sh
   START_SHA=$(git rev-parse HEAD)
   ./gewu.command ticket put --scope WS-0001 --actor <Agent> --badge <工牌> \
     --type sys_ticket \
     --set title="<变更摘要>" \
     --set request_key="<稳定幂等键>" \
     --set write_scope="[GewuForge/substrate,GewuForge/runtime,...]" \
     --set start_commit="$START_SHA" \
     --body-file -
   ```
   记录返回的 `SYS-<8hex>` 与 16 位 `approval_sha256`。
2. **人类前置审阅批签**（人类终端提权后执行）：
   ```sh
   ./gewu.command ticket put --scope WS-0001 --id <SYS-ID> --actor User \
     --expected-sha <approval_sha256> \
     --set pre_review_status=approved \
     --append-body "批准 <SYS-ID> 前置审阅，授权按 write_scope 实施变更"
   ```
3. **实施修改与出厂量化认证**（Agent 执行）：
   - 业务域改动：`./gewu.command forge certify --target <Domain>`
   - 母机 / 微内核改动（核验固件镜像、微内核行数 ≤ 15800 与全量 L3 回归）：
     ```sh
     ./gewu.command forge certify --self --self-scenario release --actor <Agent> --badge <工牌>
     ```
   记录认证输出的 `scope` 与 16 位 `candidate_sha16`。
4. **人类签批定版发布**（人类终端复用 `GEWU_ADMIN_TOKEN` 执行）：
   - 母机自发布并原子升级重封全部在线域：
     ```sh
     ./gewu.command forge publish --self --all \
       --scope <工程卷Scope> --expected-sha <candidate_sha16> \
       --by User --note "<发布说明>"
     ```
   - 单业务域发布：`./gewu.command forge publish --target <Domain> --expected-sha <candidate_sha16> --by User --note "<发布说明>"`
   - 空间控制面发布：`./gewu.command forge publish --target GewuSpace --expected-sha <candidate_sha16> --by User --note "<发布说明>"`
5. **提交核验、工单结单与收回超管**：
   ```sh
   git commit -m "<变更说明> (<SYS-ID>)"
   FINISH_SHA=$(git rev-parse HEAD)
   ./gewu.command ticket tool sys_git_verify --ticket <SYS-ID> --scope WS-0001 --finish "$FINISH_SHA"
   ./gewu.command ticket put --scope WS-0001 --id <SYS-ID> --actor <Agent> --badge <工牌> --set status=in_progress --set picked_by=<Agent>
   ./gewu.command ticket put --scope WS-0001 --id <SYS-ID> --actor <Agent> --badge <工牌> \
     --set status=done --set complete_l1=true --set finish_commit="$FINISH_SHA" \
     --append-body "完成反馈：start_commit=$START_SHA; finish_commit=$FINISH_SHA; tests=<实测摘要>"
   ```
   最后提醒人类在终端执行 `./gewu.command admin revoke --all && unset GEWU_ADMIN_TOKEN`。

### 4.3 跨工作舱 `DLV` 自动交接协议（授权后拉起独立对话，严禁接手即关单）

1. **配置监听与授权**：在「实时任务」选中目标工作舱值守任务，开启「自动接收工单触发」，按需勾选 `DLV` / `PROC`、上游来源域白名单、`max_hops`（`1..2`），并将「触发对话隔离策略」设为 **`fresh_per_ticket`**（每张工单新开独立对话；`SYS` 票永不自动放行）。
2. **接手即锚定 `in_progress`**（绝不提前 `done`）：上游派发 `DLV` 后，调度器自动在下游工作舱拉起一条全新独立对话，并将 `DLV` 认领置为 `status=in_progress`，在工单正文及 `active_handoffs` 台账写入双向锚点（`downstream_domain` / `downstream_scope` / `session_id` / `trace_root` / `hop`）。
3. **只读输入与异常退回**：下游对话只读消费上游冻结包或交付物，全部新产出严格写入下游自己的 `<Domain>-data/<Scope>/`；如发现上游输入缺漏，将 `DLV` 置为 `returned` 退回上游补料；如执行异常或触发熔断，自动回写异常回执并保持 `in_progress` 防静默丢单。
4. **完工验收结单**：下游按目标工作舱门禁推进完成后，将产出物 URI 与验收摘要回填至该 `DLV` 并流转至 `in_review` / `done` 完成真正闭环。

---

## 5. 空间运维、包管理、数据卷与预置工作舱恢复

- **体检与巡检**：`./gewu.command space status` · `./gewu.command space doctor [--fix]` · `./gewu.command forge check --compact` · `./gewu.command space gc`
- **业务域程序包上下线**（保留本地 `usecases/` 与数据卷）：
  `./gewu.command pkg list | verify <zip> | online <zip> | update <Domain> <zip> | offline <Domain> | delete <Domain>`
- **数据卷根切换**（免符号链接）：`./gewu.command volumes status | set <target_dir> | reset`
- **预置 5 个工作舱归档与副驾恢复**：出厂包存放于 `GewuSpace/packages/presets/`（含 `presets-manifest.json` 16 位哈希校验）；删除或修改预置工作舱后，在 WebOS 右侧副驾输入 `/restore-pod <名称|all>` 或「恢复预置工作舱」即可一键还原（原 `<Domain>-data/` 数据卷完整保留）。

---

## 6. 常见错误码速查与恢复指引

| 错误码 | 根因 | 标准恢复动作 |
|---|---|---|
| `E_ADMIN_AUTH_REQUIRED` | 未提权或未导出 `GEWU_ADMIN_TOKEN` | 先执行 `admin elevate --passphrase-stdin --ttl-min 30`，再 `export GEWU_ADMIN_TOKEN="gwa_..."` |
| `E_UNKNOWN_FLAG` / `E_UNKNOWN_ADMIN_OP` | 常见误拼 `--ttl` 或 `admin invoke` | 使用 `--ttl-min 30`、`--passphrase-stdin`；收回用 `admin revoke --all` |
| `E_EXPECTED_SHA_REQUIRED` / `E_CONFLICT` | 未带 `--expected-sha` 或卡片/门禁指纹已变更 | 重跑 `query --id` 或 `gate --mode check` 读取最新 16 位指纹重试 |
| `E_ACTOR_SPOOF_BLOCKED` / `E_SELF_REVIEW_FORBIDDEN` | 盲审未独立签到或主代理自审 | 子代理先执行 `checkin --role reviewer --subagent --parent-actor <父>` |
| `E_DOMAIN_ASSETS_TAMPERED` | 业务执行期私改受控域文件 | 恢复原文件或经人类授权维护后重封 `space seal-domain <Domain> --by User` |
| `E_TICKET_STATE`（须先认领） | `open` 态 `SYS` 工单直接置 `done` | 先 `put --set status=in_progress --set picked_by=<Agent>`，再置 `done` |
