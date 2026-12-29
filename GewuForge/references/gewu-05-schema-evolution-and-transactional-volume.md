# 格物地面治理架构方案（05）：元秩序契约分离、读时升版演进与纯文本数据卷可逆时间线

本篇定义格物守护内核中「纯文本认知与业务元秩序契约」及「可逆时间线」在 5 至 10 年跨度下的软件工程落地：通过「空间薄控制面 — 域封存求值引擎 — 写手/审核分离契约 — 纯文本信息卷」四权解耦解决多业务扩展难题，补齐**读时默认升版**（Read-time Upcasting）契约演进语义，并依托 `100%` 纯文本零二进制数据卷构建无状态脑裂的受控快照时间线。

相关文档：
- [gewu-01-ground-sovereignty-and-architecture-boundary.md](gewu-01-ground-sovereignty-and-architecture-boundary.md)：格物守护内核定义、纯信息主权边界与三环同心圆解耦
- [gewu-02-static-compiler-and-blind-review-pipeline.md](gewu-02-static-compiler-and-blind-review-pipeline.md)：三段式检疫漏斗、批次双链事务与双独立主体盲审分权架构
- [gewu-03-progressive-isolation-and-anti-bypass-security.md](gewu-03-progressive-isolation-and-anti-bypass-security.md)：渐进式物理隔离、三权沙箱与纯文本窄口防穿刺安全设计
- [gewu-06-engineering-roadmap-and-zero-refactor-seams.md](gewu-06-engineering-roadmap-and-zero-refactor-seams.md)：零重构预留切口、校准基线的三阶段演进路线与分级验收清单

## 1. 求值引擎、写手契约、封存审核仓与纯文本数据卷的物理分离

写入时的静态类型与图谱约束越严密，长期运行后的模式演进（Schema Evolution）与权限边界管理就越关键。若把不同领域的目录结构、YAML 字段枚举与门禁规则硬编码进微内核源码，或将评分底表、业务程序与业务信息混放一处，系统会在业务扩张中迅速腐化。

格物确立「**域封存通用微内核 + 写手公开契约 + 审核封存裁决仓 + 独立纯文本信息卷**」的四层物理分离结构（外层由零微内核的 `GewuSpace/` 薄控制面统一编排包生命周期与卷路由）：

| 资产解耦层 | 核心组成内容 | 演进与权限特征 | 生命周期隔离不变量 |
| :--- | :--- | :--- | :--- |
| **域封存通用求值微内核** | `<Domain>/runtime/kernel`（纯标准库单层微内核） | 与 `GewuSpace/packages/registry.json` 做 `16` 位固件哈希双检只读锁定；零业务硬编码、零外部进程依赖 | 各业务域微内核版本独立解耦，支持 `upgrade-substrate` 整目录原子替换且不锁死空间救砖工具 |
| **写手公开元秩序契约** | 人机共读总纲 `DOMAIN.md`、结构词典 `schema/{layout,meta}.yaml`、纯函数规则 `rules.star` 与技能说明 | 随业务域版本化演进；向写手智能体透明声明合法目录分区、字段类型、状态转移边与纯文本卡片骨架 | 契约升级前强制对存量信息卷执行只读兼容性干跑（Dry-Run），严禁静默破坏存量卡片求值 |
| **审核封存裁决资产仓** | 门禁评分底表 `rubrics/`、门禁深度只读验收算子 `hooks/*.py` 与评审原始回执台账 | 高阶隔离下独立分仓并对写手设为物理不可读（`EACCES`），仅向独立审核 Agent 与降权探针沙箱授权 | 评分细则调整自动触发 `rubric_sha` 变更重审核验；写手仅能只读获取脱敏合规缺陷报告 |
| **内环纯文本真相源数据卷** | 逻辑卷 `vol://<Domain>/<Scope>`（映射至免软链独立目录） | `100%` 纯文本承载 Markdown 信息卡、门禁状态印章 `gates.json`、冻结发行包与 `devlog.jsonl` 因果流水 | 与程序包彻底分离（`pkg delete` 物理禁触碰数据卷）；严禁任何原始文档、图片、音视频等二进制实体入卷 |

## 2. 跨越 5 至 10 年的长周期契约演进与密码学指纹分层

为确保沉淀数年的数万张纯文本信息卡在业务词典升级时既不发生集体编译崩溃，也不会在跨卡图谱求值时触发字段缺失异常，元秩序契约层确立四项长周期保障规范：

1. **显式契约版本锚定与读时默认升版**（Read-time Upcasting）：`DOMAIN.md` 与卡片元数据显式记录 `schema_version`。当新版本词典新增必填字段或收敛枚举集合时，严禁让存量活跃卡以缺失字段的裸形态直接暴露给新版门禁或 `rules.star` 跨卡断言（否则会引发求值属性异常）；词典须同步声明确定性的**读时默认映射值**，使求值引擎在内存扫描时将旧版活跃卡无损投影为符合新契约的统一类型视图，并在该卡片下次被 `put` 编辑时执行**写时升版落盘**。
2. **包升级前的存量卷只读兼容性干跑**（Dry-Run Gate）：通过 `gewu_pkg update` 更新在线业务域程序包前，控制面强制以只读模式（`ro`）加载新版词典与 `rules.star`，对当前存量纯文本信息卷执行零写盘全图扫描与门禁求值预演。一旦检出无法由 Upcasting 消解的破坏性契约冲突，系统立即中止升级并自动回退至归档旧包。
3. **影子卷确定性迁移与历史冷区豁免**：针对跨代重构字段拓扑的大版本演进，由母机配发确定性文本迁移脚本在 `shadow-rw` 影子卷中完成字段重写与双链重算，经全量静态编译及 `shadow-diff` 人工核验无并发漂移后原子合入；已沉入历史冷归档区（`archive/` 或 `_inactive/`）的完结卡片享受静态封存豁免，保留历史原貌供只读检索。
4. **截断内容指纹与供应链密码学签名的严格分层**：架构上明确界定不同安全域的哈希与签名强度边界——在**单作用域内部**，卡片 `body_sha256`、`upstream_snapshots` 与 `pack_digest` 统一采用 `16` 位十六进制截断哈希（`sha256[:16]`，`64-bit` 空间，生日碰撞界约 $2^{32}$），在万卡级纯文本图谱中兼具极短双链可读性与充足的防并发重放能力；而在**跨空间包供应链验签、签名信箱摆渡与离线商业授权证书**层面，强制采用全长 `SHA-256` 校验清单配合纯标准库 **RSA-3072 非对称公钥验签**，杜绝将局域内容寻址短码误用于抗恶意伪造的密码学信任根边界。

## 3. 纯文本零二进制信息卷、外部证据指纹与无脑裂可逆时间线

### 3.1 纯文本自包含设计与「零字节外部证据溯源」
格物核心数据卷拒绝托管任何 PDF、Office、图片或音视频文件本身（亦不在卷内维护二进制图片内容寻址目录）。这一架构取舍在 10 年跨度上消除了两类深层存储隐患：
- **分卷 Git 十年零二进制体积膨胀与免孤儿媒体 GC**：由于卷内 `100%` 为 UTF-8 纯文本 Markdown 与小型 JSON 状态文件，分卷 Git 天然享受极高行级差量压缩率，无需引入 Git LFS，更不存在卡片多次换图或删卡后二进制孤儿资产泄漏磁盘与历史快照垃圾回收（GC）冲突的难题；
- **零字节外部证据指针**（Zero-Byte Provenance）：外环工具在暂存区提取外部文件信息时，将核心事实文本与结构化图解写入不可变纯文本源切片卡（`immutable_body: true`），仅在元数据中登记外部原件的逻辑名、内容哈希与切片区间（如 `source_ref: "arch_v3.pdf#sha256:8f3a...#p04-06"`）。内部盲审与双链推导完全依托纯文本源切片卡闭环运行，外部文件迁移不伤及格物图谱分毫。

```mermaid
stateDiagram-v2
    [*] --> DraftWorkbench
    DraftWorkbench --> BatchCompiled: put --batch 纯文本静态编译与双链闭合
    BatchCompiled --> DraftWorkbench: 静态报错或硬门禁 check 未收敛
    BatchCompiled --> StageChecked: gate --mode check 跨卡覆盖率与降权探针通过
    StageChecked --> ShadowPreview: 高风险重构启用 shadow-rw 预演
    ShadowPreview --> DraftWorkbench: shadow-drop 放弃预演差异
    ShadowPreview --> BlindReview: shadow-apply 校验底卷无漂移合入
    StageChecked --> BlindReview: 锁定 pack_digest 移交独立审核 Agent
    BlindReview --> DraftWorkbench: 审核退回只读合规报告 (单卡未满 3 轮)
    BlindReview --> HumanEscalated: 单卡连续 3 轮未过触发熔断挂起
    HumanEscalated --> DraftWorkbench: 人类裁决退回返修
    HumanEscalated --> CommittedSnapshot: 人类签批放行并生成冻结发行包
    BlindReview --> CommittedSnapshot: 独立审核通过并完成里程碑快照
    CommittedSnapshot --> SchemaUpcast: 词典跨代只读干跑与读时升版迁移
    SchemaUpcast --> CommittedSnapshot: 刷新纯文本基线快照
    CommittedSnapshot --> ControlledRollback: 检出滞后认知污染触发 ops 受控回退
    ControlledRollback --> CommittedSnapshot: 锁内同步重置门禁印章并追加补偿 devlog
    CommittedSnapshot --> [*]
```

### 3.2 崩溃自愈排他锁与跨组件锁协同
1. **作用域级 OS 文件描述符排他锁**：一切写操作统一获取作用域级内核文件锁（POSIX `fcntl.flock` / Windows `msvcrt.locking`）。即使守护进程遭遇断电或 `SIGKILL` 强杀，操作系统内核也会自动回收文件描述符并释放锁，根除手工锁文件残留死锁；单文件写入严格遵循同目录 `.tmp` 写入 → `os.fsync` 刷盘 → `0644` 无执行位标准化 → `os.replace` 原子替换流水线，并发只读 `status / query` 绝不读到半截损坏文件。
2. **分卷 Git 快照与微内核锁协同**：每个业务域数据卷维护独立于外层程序仓的本地 Git 历史（`volume_git.py` 使用独立临时索引提交纯文本卡片与门禁状态）。执行分卷快照提交前必须获取与微内核一致的作用域排他锁，杜绝在并发跨目录迁卡（先立新、后删旧、重写双链）中途拍下撕裂快照。

### 3.3 消除「回滚脑裂」的三级时间线与日志轮转规范
由于 `put` 采用原地 `os.replace` 提升高频修订性能，而 `devlog.jsonl` 审计流水排除在数据卷 Git 跟踪之外，系统明确划分三级恢复粒度并封死裸跑外部 `git reset` 引发的状态脑裂：
1. **三级时间可逆粒度**：① **单次 `put` 批次级**：保障全有或全无的崩溃原子性（中途报错零落盘），若需在两次里程碑之间对高风险批量改写做细粒度悔棋，启用 `shadow-rw` 影子层或由编排侧按批次调用受控快照；② **门禁里程碑冻结级**：`human-signoff` 冻结时在卷内固化带完整 `manifest.json` 校验和的不可变纯文本发行快照包（`releases/<Gate>/<pack_digest>/`）；③ **分卷时间线回退级**：按分卷 Git 提交点跨阶段回退。
2. **防脑裂受控回滚协议与 `devlog` 生命周期治理**：任何历史版本回退必须通过守护载体受控运维原语在排他锁内执行——在恢复目标快照卡片树的同时，同步校验并重置失配的 `90-system/state/gates.json` 门禁签批印章、刷新账本单调时钟高水位（防被误判为恶意回调系统时钟），并向 `devlog.jsonl` **只追加写入**一条 `ROLLBACK` 补偿事件记录（绝不抹除历史审计流水），确保卡片正文、门禁状态机与审计账本三者严格一致；针对跨年累积的 `devlog.jsonl` 与超期溢写缓存（`_spills/`），由空间控制面 `space gc` 按周期归档压缩冷日志、清理过期临时工作台，保障 10 年运行零存储失控。
