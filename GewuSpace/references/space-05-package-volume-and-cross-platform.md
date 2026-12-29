# GewuSpace 架构规范（05）：包供应链、数据卷路由与跨平台宿主适配

本篇定义 `GewuSpace` 的业务域包供应链管理协议（`gewu_pkg`）、免符号链接的数据卷路由与运行态维护（`set_volumes` / `space check-volumes` / `space gc`），以及收口至 `GewuSpace/tools/` 的 macOS / Linux / Windows 跨平台宿主适配层。

---

## 1. 业务域包供应链生命周期（`gewu_pkg`）

所有业务域程序包的上线、下线、升级与清理统一通过 `./gewu.command pkg <subcmd>`（底层 `GewuSpace/tools/gewu_pkg`，受 `.runtime/.pkg.lock` 排他锁保护）执行，对应台账位于 `GewuSpace/packages/`。

```mermaid
stateDiagram-v2
    [*] --> Archived: "forge publish 产出带 RELEASE-MANIFEST.json 的 .zip"
    Archived --> Active: "pkg verify + pkg online (安装 _bundled_packs/技能/AGENTS.md/冒烟)"
    Active --> Active: "pkg update (兼容干跑 + 保留 .local 与 usecases + 原子切换/回滚)"
    Active --> Offline: "pkg offline (移入 disabled/ + 清理技能与锚点 + 可选裁剪 venv)"
    Offline --> Active: "pkg online &lt;Domain&gt; (对照归档清单防篡改验真后恢复)"
    Offline --> [*]: "pkg delete (仅删 disabled/&lt;Domain&gt;，物理禁触碰数据卷)"
```

### 关键供应链安全机制

1. **压缩包安全解压**（`_safe_extract_zip`）：流式限制单文件与总解压大小上限、拦截压缩炸弹膨胀比、禁止路径穿越（`..` / 绝对路径 / 盘符）、禁止符号链接与 FIFO/设备特殊文件条目、拦截大小写折叠重名条目（防范 macOS/Windows 文件系统覆盖劫持）。
2. **双清单 16 位哈希校验（清单完整性与来源签名边界）**：
   - `RELEASE-MANIFEST.json` 覆盖业务域全树及随包 `_bundled_packs/`（逐文件 16 位 SHA-256，禁止未登记文件与隐藏脚本）；
   - `runtime/substrate-manifest.json` 覆盖封存微内核全树，并将其排序映射摘要锁定至 `GewuSpace/packages/registry.json` 的 `firmware_files_sha16`；
   - **安全边界声明**：`pkg verify` 与 `space verify-bundle` 当前提供的是零第三方依赖的**清单完整性校验**（`verification_mode: "manifest_sha256_16"`、`manifest_integrity: true`，防止传输损毁与目录内未登记文件注入），尚不含离线非对称密钥密码学来源签名（输出明确标注 `provenance_signed: false`），不可将 `sealed_release` 等价于不可伪造的密码学发布者验签。
3. **随包共享技能包 SemVer 防降级与原子回滚**：上线或升级解包 `_bundled_packs/<pack-id>/` 时，读取 `PACK.yaml` 的语义化版本；若工作区现有 `packs/<pack-id>/` 版本高于来包版本则跳过覆写以防功能降级；替换过程先暂存旧副本，若后续冒烟或注册表写入失败则自动完整回滚 `packs/` 与 `.agents/skills/` 链接。
4. **热升级零数据损坏保证**（`pkg update`）：
   - 保留原域 `.local/` 与运行期沉淀的 `usecases/*.md`（同名冲突自动另存为 `*-local-preserved.md` 并刷新路书索引）；
   - 先用新版微内核与 `schema/*.yaml` 对存量 `volumes/<Domain>-data/` 执行纯只读 `scan_cards()` 兼容性干跑，存在任一字段/状态/类型冲突立即中止且不生成垃圾备份包；
   - 通过干跑且确认无遗留 `.old-<Domain>-swap*` 恢复现场后，才落盘备份归档、同步隔离 `venv`、原子切换目录并执行 `capabilities` 冒烟，任一异常自动回滚旧目录、注册表、技能链接与 `AGENTS.md`。
5. **物理数据卷隔离删除**（`pkg delete`）：仅允许删除已处于 `offline` 状态的 `disabled/<Domain>/`，删除前强制校验待删目录及其内部路径与默认卷、外置卷及符号链接目标零重叠，从代码层面确保绝不误删业务数据卷。

---

## 2. 免符号链接数据卷路由与运行态维护

### 2.1 免符号链接外置数据卷（`set_volumes`）

- 执行 `./gewu.command volumes set <target_dir>` 将本工作区的数据卷根目录指向外部真实目录，配置以相对路径写入 `.runtime/volumes-config.json`（不入 Git，不建符号链接）。
- **边界防护**：禁止指向工作区内部除默认 `./volumes/` 以外的任何目录（防业务数据落入外层代码仓）；禁止目标路径链含符号链接/目录联接；配置文件损坏或非法 `GEWU_VOLUME_MAP` 时 Fail-Closed 抛出 `E_VOLUMES_CONFIG_CORRUPT`，绝不静默回退默认卷造成脑裂写错库。

### 2.2 零实例名逻辑台账（`catalog/volumes-registry.json`）

`GewuSpace/catalog/volumes-registry.json` 仅持久化域级逻辑映射（`domain_id`、`cli_alias`、`volume_name`、`logical_uri: vol://<Domain>`、`scope_mode`、`status`），**不持久化私密业务实例名，也不写入时间戳抖动**。运行态实例列表由 `space status / sync-catalog / check-volumes` 动态枚举，并受 `schema/layout.yaml` 的 `scope_mode` 约束与卷级 ACL 读权限过滤。

### 2.3 分域数据卷巡检与运行态 GC

- **`space check-volumes`**：优先使用工作区隔离 `venv` Python 逐域调用 `<Domain>/tools/volume_git.py status`（带超时保护），将未初始化、解析失败或超时域计入 `error_domains` 并准确反映在 `all_volumes_clean` 中，同时盘点共享 `packs/` 引用情况。
- **`space gc [--spill-ttl-hours N]`**：校验 TTL 为有限非负浮点数，在 `_identity_lock` 下安全清理过期会话（保留在途有效 `dispatch_nonce`），并清扫 `.runtime/_spills/`、`.runtime/workbenches/<alias>/<scope>/_spills/` 及卷内超期溢写缓存，绝不触碰正式业务卡片。

---

## 3. 跨平台宿主适配层（macOS / Linux / Windows）

宿主级操作系统差异统一收口于 `GewuSpace/tools/`，业务域与共享 `packs/` 零感知宿主差异：

| 适配模块 | 核心职责 | 跨平台关键处理 |
| :--- | :--- | :--- |
| `_common.py` | 空间公共底座 | `is_link_or_junction` / `create_dir_link`（Windows 自动降级 `mklink /J`）/ `remove_link_or_junction`；Windows 6 次退避 `msvcrt.locking` 与 POSIX `fcntl.flock`；带 `PermissionError` 重试的 `atomic_write_text`；双正则 + `GEWU_VOLUME_MAP` 路径盲化；严格 YAML/治理读写。 |
| `_init_core.py` | 三端共享初始化核心 | 统一承载域发现（支持零在线域空工作区底座自举、读取 `uses_packs` 对应 `packs/*/PACK.yaml` 依赖）、隔离 `venv` 架构校验（`arch-mismatch` 检测与 NTFS 目录联接安全卸载）、`pip check` 与模块导入核验、域技能与共享包技能同步、启动器校准、便携 `MinGit` 校验解压、`INSTALL_RECEIPT.json` 写入与只读挂载尊重。 |
| `init_mac.sh` / `init_linux.sh` / `init_win.cmd` | OS 专属引导壳 | 各自仅负责检测/下载带 SHA-256 校验的独立 CPython 3.12（国内多镜像自动切换）并委托 `_init_core.py` 执行全部初始化逻辑；`init_win.cmd` 支持 `--opt=val` 语法并保持纯 `CRLF`。 |
| `workspace_tools.py` | 工作区配套与边界 | 幂等维护根 `.gitignore`（原子写防重复注释），强制 `GEWU_NODE_MIRROR` / `GEWU_NPM_REGISTRY` 仅允许 `https://`，带超时与解压上限安全装配隔离 Node/Playwright，并按域委托 `volume_git.py`（遵守 `ro` 挂载与超管保护）。 |
| 根 `.gitattributes` & `GewuSpace/tools/.gitattributes` | 跨平台换行契约 | 强制 `gewu`、`*.sh`、`*.command`、`*.py`、`*.md`、`*.yaml`、`*.json` 为纯 `LF`，强制 `*.cmd` / `*.bat` 为纯 `CRLF`。 |
