# GewuSpace · 格物统一空间管理中枢

`GewuSpace/` 是工作空间（`Workspace`）唯一的空间级治理与运维中枢（不区分域空间与数据空间，空间内 `100%` 零宿主机绝对物理路径、零明文密钥），收拢原工作空间根部的 `wstools/` 与 `packages/`。命名遵守统一连接符规范：脚本使用 `_`，文件夹与文档使用 `-`。

## 1. 目录结构与职责边界

| 路径 | 职责说明 |
| :--- | :--- |
| `GewuSpace/SPACE.md` | 空间身份总纲（扁平 YAML 头记录 `space_version`、`space_id`、`space_name`、`space_fingerprint` 与生效 `default_mount_mode`，不设域/数据角色分化）。 |
| `GewuSpace/release-note.md` | `GewuSpace` 空间控制面版本发布日志与安全演进记录（当前版本 `1.0.2`）。 |
| `GewuSpace/references/` | 空间架构技术文档集（[space-01](references/space-01-architecture-and-governance-boundary.md) 总体架构 · [space-02](references/space-02-gateway-bus-and-routing.md) 网关总线 · [space-03](references/space-03-identity-auth-and-acl.md) 身份与 ACL · [space-04](references/space-04-security-and-monotonic-governance.md) 单调治理与安全 · [space-05](references/space-05-package-volume-and-cross-platform.md) 包/卷与跨平台 · [space-06](references/space-06-forge-lifecycle-and-compliance-audit.md) 母机受管与合规审计）。 |
| `GewuSpace/SPACE-BUNDLE-MANIFEST.json` | 工作空间整包发行与部署来源的 16 位 SHA-256 完整性清单（由 `forge publish --bundle workspace` 封存，供 `space verify-bundle` 验真）。 |
| `GewuSpace/obpack.zip` | Obsidian 配置包（Border 主题、侧栏布局、`realclaudian` / `surfing` / `dataview` / `obsidian-style-settings` 插件与配置）。随工作空间包发行，空间初始化（三端初始化器与 `pkg init`）先检测 `.obsidian/` 是否为空：为空时自动部署，非空时询问是否用 `obpack.zip` 覆盖（默认保留已有非空配置，仅部署空目录）；首次部署时另把 Claudian 的启动工作目录预置为工作空间根目录，已有设置不覆盖。 |
| `GewuSpace/policies/governance.yaml` | 可入 Git 的空间治理基线（`identity_mode`、`require_badge`、`acl_mode`、`human_control_level`、`domain_human_control_levels`、`require_sealed_releases` 与 `anti_exfiltration` 出站限流基线，运行期遵守只收紧不降级原则）。 |
| `GewuSpace/packages/` | 已安装业务域包生命周期目录（`registry.json` 安装与 16 位固件哈希台账、`archive/` 归档包、`disabled/` 离线暂存域）。 |
| `GewuSpace/catalog/` | 本空间托管数据卷逻辑台账 `volumes-registry.json`（仅记录域级逻辑卷映射，不落盘业务实例名）与外部受控数据源声明 `sources.yaml`。 |
| `GewuSpace/tools/` | 空间级跨平台运维工具集（`gewu_space.py`、`gewu_pkg`、`set_volumes`、`init_mac.sh`、`init_linux.sh`、`init_win.cmd`、`_init_core.py`、`agent_identity.py`、`workspace_tools.py`、`_common.py`）。 |

## 2. 常用空间级命令

```sh
# 空间状态、目录台账同步、治理策略与全量健康体检
./gewu.command space status
./gewu.command space governance
./gewu.command space governance --domain GewuProduct --human-control-level human_only
./gewu.command space governance --domain GewuProduct --human-control-level inherit --by User
./gewu.command space sync-catalog
./gewu.command space doctor
./gewu.command space check-volumes
./gewu.command space gc

# 空间包完整性只读校验（forge publish --bundle workspace 产物）
./gewu.command space verify-bundle GewuWorkspace-bundle-v1.zip

# 业务域包生命周期管理（也可调用 ./GewuSpace/tools/gewu_pkg.command ...）
./gewu.command pkg init
./gewu.command pkg list
./gewu.command pkg verify GewuContract-v1.zip
./gewu.command pkg online GewuContract-v1.zip
./gewu.command pkg update GewuContract GewuContract-v2.zip
./gewu.command pkg offline GewuContract
./gewu.command pkg delete GewuContract

# 免符号链接数据卷目录配置（也可调用 ./GewuSpace/tools/set_volumes.command ...）
./gewu.command volumes status
./gewu.command volumes set ../ws-data
./gewu.command volumes reset

# 跨平台环境初始化与体检
sh GewuSpace/tools/init_mac.sh --check-only --skip-browser --json

# 由 GewuForge 管理的 GewuSpace 全生命周期与空间/域防旁路合规审计
./gewu.command forge draft --target GewuSpace
./gewu.command forge certify --target GewuSpace
./gewu.command forge publish --target GewuSpace --expected-sha <sha16> --by User --note "签批发布"
./gewu.command forge upgrade-substrate --space --from vol://GewuForge/<scope>/50-publish/GewuSpace-v2.zip
./gewu.command audit run --profile all --target all --strict
```
