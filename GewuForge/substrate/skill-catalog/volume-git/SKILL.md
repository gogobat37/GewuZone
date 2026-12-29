---
name: volume-git
description: 管理本业务域专属数据卷（volumes/<Domain>-data/）的独立 Git 仓库初始化、干净度体检与按实例作用域隔离快照提交。
---
# 本域数据卷 Git 自治管理

代码与技能包仓（工作区根 `.git`）由 `GewuTicket` 的 `SYS` 工单同频治理；业务数据卷采用**一域一仓、本域自治**策略，由本域 `tools/volume_git.py` 独立管理 `volumes/{{DOMAIN_ID}}-data/.git`，不与其他业务域耦合。

## 1. 边界与安全规则

- **一域一仓隔离**：本工具仅读写 `volumes/{{DOMAIN_ID}}-data/`，自动排除 `00-dropzone/`、`60-exports/`、`50-publish/`、`90-system/tmp/`、`90-system/logs/`、`_rehearsals/`、`_shadows/` 及 `.key/.pem` 等敏感文件。
- **按实例并发提交**：传入 `--scope <Scope>`（通过 `status` 或 `ops --mode list-scopes` 获取；单例域传 `default` 或省略）时，算子通过排他锁与临时 `GIT_INDEX_FILE` 仅提交该作用域变更，不触碰同域下其他正在编辑的实例或人工暂存区。

## 2. 常用命令

```sh
# 1) 初始化本域独立数据卷 Git 仓库与 .gitignore
python3 {{DOMAIN_DIR}}/tools/volume_git.py init

# 2) 查看本域全卷或指定实例作用域（<Scope> 如 {{SCOPE_PREFIX}}-YYMM-xxxx）的 Git 干净度
python3 {{DOMAIN_DIR}}/tools/volume_git.py status
python3 {{DOMAIN_DIR}}/tools/volume_git.py status --scope <Scope>

# 3) 按实例作用域（或全卷）打原子快照提交与可选里程碑标签
python3 {{DOMAIN_DIR}}/tools/volume_git.py commit --scope <Scope> -m "chore({{CLI_ALIAS}}): 阶段门禁快照" --tag G1-pass
```
