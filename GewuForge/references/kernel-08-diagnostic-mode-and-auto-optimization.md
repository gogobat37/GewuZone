# GewuKernel 架构规范（08）：业务域标准诊断模式、显影舞台逐项选择题走查与母机自动归因优化闭环

本篇定义格物在新域打造与存量域迭代试车阶段的人机协同交互试车与自动演进协议：确立盒外母本交互试车驱动 `./gewu.command forge tool trial_drive` 的多分支自动推进、门禁快照分段重放与中途及终点评估点队列提炼规则，规范默认自动刷新的单文件显影舞台 `cockpit.html` 上游因果溯源高亮与 `A..E` 逐项选择题走查回写安全契约，并定义母机沙盘试车 `forge trial`（`./gewu.command forge trial start | record | status | teardown --target <Domain>`）与 `forge optimize` / `forge certify` 联合机器轨迹、盲审扣分与用户指令反馈自动派生沙盘并出厂认证的工程闭环。

相关文档：
- [kernel-01-product.md](kernel-01-product.md)：问题复盘、窄腰命令集设计依据与整体分工
- [kernel-02-technical-architecture-and-spec.md](kernel-02-technical-architecture-and-spec.md)：单层微内核拓扑、原子落盘、状态流转、门禁校验与盒外工具协议
- [kernel-03-data-and-orchestration-protocol.md](kernel-03-data-and-orchestration-protocol.md)：文本载体分工、`16` 位哈希、`DOMAIN.md` 与 `schema/*.yaml` 词典及切片取证协议
- [kernel-04-ecosystem-and-migration-roadmap.md](kernel-04-ecosystem-and-migration-roadmap.md)：母机造域工程卷、待分发工具库、打包发布与 `gewu_pkg` 运维
- [kernel-05-decoupling-and-isolation-architecture.md](kernel-05-decoupling-and-isolation-architecture.md)：解耦边界与渐进式安全隔离部署拓扑
- [kernel-06-space-topology-and-communication.md](kernel-06-space-topology-and-communication.md)：单一同构 `GewuSpace` 薄控制面、跨平台宿主适配边界、单调治理与多域星型协同
- [kernel-07-payload-spill-and-threshold-alerts.md](kernel-07-payload-spill-and-threshold-alerts.md)：大输出自动溢写草稿台与临界态精确配额预警协议
- [kernel-09-starlark-lite-rules-engine.md](kernel-09-starlark-lite-rules-engine.md)：微内核进程内 `starlark_lite` 纯函数规则引擎与能力边界指南
- [kernel-10-companion-workflow-recording-and-synthesis.md](kernel-10-companion-workflow-recording-and-synthesis.md)：伴游实操录制、多集反过拟合泛化与声明式业务域凝结协议

> [!IMPORTANT]
> 架构核心不变量：盒内单层封存微内核保持 `8` 个标准库文件、窄腰 `5` 标准命令不变且总行数严守 `<= 16,500` 行标准 PEP 8 预算上限（写操作仅落盘纯 JSON `stage-delta.json`，严禁进程内导入未签名域脚本）；域级交互试车驱动 `trial_drive.py` 与显影舞台 `cockpit_stage.py` 均作为盒外无状态母本工具分发，各自严守 `<= 150` 物理行与有效代码行；`cockpit.html` 由 ``./gewu.command forge tool cockpit_stage` render`（`trial_drive.py queue` 进程外联动）或 `serve` 渲染落盘于 `90-system/tmp/`（`< 60 KB`、零外部 CDN、兼容离线直看）；沙盘实境试车（`./gewu.command forge trial`）与机器出厂量化认证（`./gewu.command forge certify`）物理隔离，绝不混用或伪造正式认证 `trial-report.json`；全程严守 `--mount-mode ro` 零字节写盘、数据卷 Git 净空与宿主机绝对路径零泄露。

## 1. 设计背景与边界取舍

### 1.1 人类试车阶段的验收断层复盘

`GewuForge` 完成业务域初版沙盘装配或契约升级后，真实业务输入往往会暴露颗粒度失衡、门禁把关松紧失当或分支漏覆盖等方法论摩擦。传统人类验收试车面临显著的体验矛盾：

1. **只看终点交付物难以定位上游病根**：人类最省力的验收方式是直接检视终点门禁产出的规格包、审查意见书或原型导览；然而终点产物若存在内容空泛或边界缺失，根源通常隐藏在上游某道门禁漏采了关键字段、或中游盲审放过了单薄卡片。脱离任务流转脉络仅看终稿，用户难以判断应修改 `schema/meta.yaml`、哪道门禁的 `rubrics/*.md` 还是对应的创作 `SKILL.md`。
2. **逐道门禁人工陪跑体感冗长**：若要求用户从 `G1` 起逐道门禁跟进审阅，虽然相比纯自由对话更为可控，但大量常规合规卡片消耗了人类注意力，导致试车过程体感拖沓。
3. **机器摩擦日志与人类主观体感脱节**：业务域实例运行期间产生的 `90-system/logs/trace-debug.jsonl`（记录 `GUARD: PARAM_FIX` 参数错配、门禁断言拦截与重试恢复链）及 `90-system/state/reviews/*.json`（记录盲审 `revise` 打回评语）蕴含高频机器损耗信号，但此前缺少与人类走查反馈联合归因并自动反哺下一轮沙盘的工坊通道。

### 1.2 职责分层与机制取舍矩阵

为消除上述断层且不破坏单层封存微内核的极简确定性，诊断走查与自动优化严格拆分为「**域内盒外母本套件**」与「**母机工坊归因引擎**」两层协同：

| 层次与载体 | 归属位置 | 核心职责 | 严禁越界项 |
| :--- | :--- | :--- | :--- |
| 盒内封存微内核 | `substrate/kernel/*.py`（封存为各域 `runtime/kernel/`） | 维持窄腰标准命令，写操作后自动触发 `_project_cockpit_stage` 落盘纯 JSON `stage-delta.json`（不跨 TCB 边界导入域脚本），在 `WORKSHOP_COMMANDS` 为母机登记 `"optimize"` 路由词 | 禁止在微内核内置业务域造域、进程内 `importlib` 执行域脚本或改写 `schema/rubrics/skills` 的特权逻辑 |
| 域内盒外诊断驱动 | `substrate/tool-catalog/diag_drive.py`（物化至 `<Domain>/`./gewu.command forge tool diag_drive``） | 自动开启实例级 `debug-trace`，规划多分支与门禁路段，存取过门快照 `savepoints/<Gate>`，按风险信号排序生成 `diag-queue.json`（含 `A..E` 选择题），提供终端 `answer` 回写 | 严守 `<= 150` 行预算，禁止 `import runtime/kernel`，禁止直接写入业务卡片分区，禁止在 `ro` 挂载下写盘 |
| 域内显影舞台与微桥 | `substrate/tool-catalog/cockpit_stage.py`（物化至 `<Domain>/`./gewu.command forge tool cockpit_stage``） | 默认静态生成内联 `stage-delta.json` 与 `diag-queue.json` 的单文件 `cockpit.html`；按需启动 `127.0.0.1` 回环微桥提供 SSE 推送与带滚动令牌校验的 `POST /act` 选择题落盘 | 单文件 HTML 严守 `< 60 KB` 与零外部 CDN，禁止内联暴露会话令牌，禁止接受跨源或无 `X-Gewu-Stage-Token` 请求 |
| 域内标准诊断技能 | `substrate/skill-catalog/diagnose/SKILL.md`（物化为 `<alias>-diagnose`） | 指导 Agent 自动跑通指定路径或路段，在评估点暂停并以「一次一项 + `A..E` 选择题」引导用户在 `cockpit.html` 或对话端完成走查 | 严守 `<= 50` 行预算，禁止一次性倾倒全部卡片长文令用户自由填空 |
| 母机工坊演进引擎 | `GewuForge/workshop/engine.py`（`forge trial --mode diagnose` 与 `forge optimize`） | 驱动沙盘多路径与跨轮次快照重放；聚合 `trace-debug.jsonl`、盲审评语与 `diag-feedback.jsonl` 交叉归因，修订 `rubrics/`、`skills/` 与 `UC-90` 路书，记录 `10-discussion` / `20-mof` 并派生新 `30-sandbox/XX` | 禁止以母机 `GewuForge` 自身为 `optimize` 目标；禁止跳过正式全量 `forge trial` 直接拿诊断报告定版发布 |

### 1.3 5 条核心协议不变量

1. **母本同源零配额占用不变量**：`diag_drive.py` 与 `cockpit_stage.py` 登记于 `tool_linter.py` 的 `DEFAULT_CATALOG_TOOLS`，各在线域与新造域字节级同源物化（SHA-256 前 `16` 位与母本库完全一致），不消耗业务域自有 `25` 个脚本与 `3,000` 有效行配额。
2. **静态显影与双通道同源不变量**：每次写操作由微内核刷新纯 JSON `90-system/tmp/stage-delta.json`，随后由 ``./gewu.command forge tool cockpit_stage` render`（`trial_drive.py queue` 进程外联动）或 ``./gewu.command forge tool cockpit_stage` serve` 渲染 `<scope>/90-system/tmp/cockpit.html`；网页端 `POST /act` 与对话端 `trial_drive.py answer` 共享同一份 `90-system/logs/diag-feedback.jsonl` 追加账本，任一端答题后另一端状态即时对齐。
3. **末项固定「其他建议」结构化提问不变量**：所有中途与终点评估项均提供 `A..E` 共 `5` 个互斥单选按钮，`A` 固定为合格放行，`B..D` 对应高频结构化归因方向，最后一项 `E` 固定为「**其他建议**」（`is_other: true`）；选择 `E` 时服务端与 CLI 均强制校验非空 `note`，拒绝空泛勾选。
4. **数据卷 Git 净空隔离不变量**：诊断计划、门禁快照存档点与核查队列统一存放于 `90-system/tmp/`，调试轨迹与用户走查反馈存放于 `90-system/logs/`，均处于 `volume_git.py` 默认忽略范围，不污染正式业务卡片的版本历史。
5. **沙盘隔离暴露与自动加指令双轨记录不变量**：经 `./gewu.command forge trial start --target <Domain>` 发起沙盘试车时，母机在 `vol://GewuForge/<YYMM>-<8hex>/30-sandbox/<SB>/trial_data/<TargetDomain>-data/` 建立零污染隔离测试数据卷并自动开启 `debug-trace`，同时将沙盘 `AGENTS.md` 与 `skills/*` 动态暴露至工作区供空间内 Agent 直接测试；测试期间自动捕获 `GUARD: PARAM_FIX`、门禁拦截与盲审打回，并支持 `forge trial record` 指令式记录问题和建议（双写至 `90-system/companion/` 与 `diag-feedback.jsonl`），测试完成后由 `forge trial teardown` 干净拆除工作区暴露环境并移交 `forge optimize` 归因演进。
6. **诊断试车与定版认证物理隔离不变量**：`forge trial --mode diagnose` 仅写入 `trial_data/diag-trial-report.json`，不更新 `20-mof` 为 `certified`；目标域优化收敛后仍须通过标准全量 `forge trial` 四项量化门槛（零死锁 `100%`、`PARAM_FIX < 10%`、零路径泄露 `100%`、盲审收敛 `<= 2` 轮）并经人类核对 `16` 位候选指纹签批，方可 `forge publish`。

## 2. 业务域标准诊断驱动（`diag_drive.py`）协议

### 2.1 多路径自动探测与门禁路段规划（`plan` & `start`）

`diag_drive.py` 通过只读解析业务域契约三件套（`DOMAIN.md`、`schema/layout.yaml`、`schema/gates.yaml`）构建诊断执行计划 `90-system/tmp/diag-plan.json`：

1. **多分支路径自动识别**（`--paths`）：若调用方未显式传入 `--paths`，驱动自动扫描 `schema/gates.yaml` 中 `conditional_checks` 的枚举分支常量（例如产品设计域的 `prototype` 原型交付分支与 `direct` 直接交接分支）；当识别到 `>= 2` 条互斥条件分支时自动按分支列表并发或顺序规划独立试车作用域，单分支域则默认运行 `["default"]`。
2. **指定门禁路段切片**（`--segment`）：支持 `G_from..G_to`、`G_from:G_to` 或 `G_from->G_to` 语法（如 `G5..G8` 或 `G2..G3`）。驱动自动校验起止门禁在拓扑序列中的合法先后顺序，并计算出紧邻的前置存档门禁 `upstream_savepoint`（如路段 `G2..G3` 的前置存档门禁为 `G1`）。
3. **中途与终点评估点**（`--checkpoints`）：若未显式指定 `--checkpoints`，驱动默认选取当前路段内声明了 `human_signoff_required: true` 或包含 `conditional_checks` 的关键中途分水岭门禁，并强制将路段终点门禁纳入评估点列表。
4. **启动联动**（`start`）：执行 `diag_drive.py start --scope <S>` 时，自动调用微内核 `ops --scope <S> --mode debug-trace --level debug --max-entries 5000` 开启实例级高精度轨迹采样；若当前路段存在 `upstream_savepoint` 且本作用域或 `--restore-from-scope` 指定作用域下存在对应门禁存档点，则自动恢复前置门禁卡片与门禁状态，直接从 `G_from` 起步测试。

### 2.2 门禁快照存档点（`savepoint`）机制

为避免局部调优后每次都从 `G1` 重新制卡陪跑，`diag_drive.py savepoint` 在 `90-system/tmp/savepoints/<GateID>/` 下提供轻量级作用域快照存取：

- **保存快照**（`savepoint --scope <S> --gate G1`）：在某道门禁核验通过后，将当前作用域下的受控业务卡片分区目录以及 `90-system/state/`、`90-system/decisions/`、`90-system/assets/` 完整镜像至 `90-system/tmp/savepoints/G1/`（自动跳过 `.git`、`.obsidian`、`00-dropzone`、`60-exports` 与 `_shadows`）。
- **原地或跨实例恢复**（`savepoint --scope <S_new> --gate G1 --restore [--from-scope <S_base>]`）：清理目标作用域当前业务分区与 `state/decisions` 后拷入存档点快照，保持既有 `G1` 处于 `PASS` 状态而 `G2..Gn` 待跑，使局部返修试车耗时缩短至单一路段。

### 2.3 高信息量待查队列排序与选择题映射（`queue` & `answer`）

到达任一评估点时，`diag_drive.py queue --scope <S> --checkpoint <Gate>` 联合扫描 `stage-delta.json`、`trace-debug.jsonl`、`90-system/state/reviews/*.json` 与已答 `diag-feedback.jsonl`，按以下优先级提炼最多 `6` 张高信息量代表卡写入 `90-system/tmp/diag-queue.json`（避免全量卡片轰炸用户）：

1. 当前评估点门禁 `required_objects` / `target_types` 直接考核的核心交付对象优先；
2. 在 `trace-debug.jsonl` 中曾被 `blame_ids` 命中或在盲审回执中曾被打回 `revise` 的高摩擦卡片优先；
3. 含有未决疑问（`open_questions > 0`）或上游标脏（`stale == true`）的卡片优先；
4. 其余活跃卡片按主键字典序稳定抽样，并为每张入列卡片预计算完整上游祖先链 `ancestors`、曾发生摩擦的上游节点 `friction_ancestors`、正文摘要切片 `excerpt`（`<= 220` 字符，已脱敏）以及关注原因标签 `signals`。

每项评估卡按所处位置自动挂载中途评估选项（`_MID_OPTS`）或终点评估选项（`_TERM_OPTS`），每个选项绑定确定的母机归因目标 `target`：

| 评估阶段 | 选项键 | 展示文案（`label`） | 归因目标标识（`target`） | `forge optimize` 自动归因落点 |
| :--- | :---: | :--- | :--- | :--- |
| **终点评估点** | `A` | 满意通过：内容深度、结构与交付质量符合预期 | `none` | 记录通过，不触发返修变更 |
| **终点评估点** | `B` | 终稿表达或排版欠佳：上游素材够用，但合成写法或格式不对 | `skills_and_rubric_terminal` | 收紧终点门禁 `rubric` 交付口径，并在主业务 `SKILL.md` 补充终稿合成表达规范 |
| **终点评估点** | `C` | 上游根基缺失：源头漏采字段或中游门禁放过了单薄卡片 | `upstream_schema_and_gate` | 沿因果链向上游回溯一道门禁，收紧上游门禁 `rubric` 准入标准并补强源头采集指引 |
| **终点评估点** | `D` | 分支或边界漏覆盖：缺少反例、异常流或特定场景分支 | `gates_and_dicts` | 在对应门禁 `rubric` 强化异常分支与反例证据核查条款 |
| **终点评估点** | `E` | 其他建议（补充具体修改方向） | `custom_mof` | 强制要求非空 `note`，经脱敏后同步写入专项评分细则、创作技能与 `10-discussion` 议案 |
| **中途评估点** | `A` | 合格放行：拆卡粒度与准确性达标 | `none` | 记录通过，继续推进后续路段 |
| **中途评估点** | `B` | 颗粒度或字段偏差：拆得太碎或太粗，或缺少关键属性 | `schema_meta_and_skill` | 校准当前阶段门禁 `rubric` 结构颗粒度与主业务 `SKILL.md` 拆卡规则 |
| **中途评估点** | `C` | 把关过松：存在臆造、缺证据或未达标内容混过盲审 | `rubric_and_hook` | 在当前阶段门禁 `rubric` 增补反臆造与正反例证据严审红线 |
| **中途评估点** | `D` | 流程过重：当前步骤冗余凑格式，需简化约束提速 | `simplify_transitions_and_gates` | 在主业务 `SKILL.md` 注入 `put --batch` 批量合并写卡与精简流转提示 |
| **中途评估点** | `E` | 其他建议（补充具体修改方向） | `custom_mof` | 强制要求非空 `note`，沉淀为专项优化要求与避坑路书条目 |

### 2.4 实例运行态目录布局

```text
volumes/<Domain>-data/<Scope>/
├── 10-../ 20-../ 30-../                   # 正式受控业务卡片分区（纳入 volume_git.py 版本管理）
└── 90-system/
    ├── state/reviews/*.json               # 各门禁逐轮盲审回执（含 revise 扣分评语）
    ├── logs/
    │   ├── devlog.jsonl                   # 正式写操作审计流水
    │   ├── trace-config.json              # 实例级 debug-trace 采样配置
    │   ├── trace-debug.jsonl              # 机器摩擦轨迹（PARAM_FIX / 错误码 / 恢复链，Git 忽略）
    │   └── diag-feedback.jsonl            # 人类逐项选择题与自由建议账本（网页与终端同源，Git 忽略）
    └── tmp/
        ├── diag-plan.json                 # 当前诊断路径、路段与评估点计划（Git 忽略）
        ├── diag-queue.json                # 当前评估点高信息量待查队列与上游摩擦投影（Git 忽略）
        ├── stage-delta.json               # 显影舞台全量拓扑与 diag 叠加状态（Git 忽略）
        ├── cockpit.html                   # 默认自动刷新的零 CDN 单文件显影舞台（< 60 KB，Git 忽略）
        └── savepoints/<GateID>/           # 过门快照存档点（供跨轮次或指定路段秒级恢复，Git 忽略）
```

## 3. 显影舞台（`cockpit.html`）因果高亮与同源走查协议

### 3.1 默认自动生成与诊断图层叠加

微内核在每次写操作落盘（`IDStore._project_cockpit_stage`）及 `ops --mode cockpit --port -1` 刷新时仅写入纯数据 `90-system/tmp/stage-delta.json`；随后由 ``./gewu.command forge tool cockpit_stage` render`（`trial_drive.py queue` 进程外联动）或 `serve` 调用 `write_cockpit_artifacts()`。该函数通过 `_sync_diag_overlay()` 自动检测同作用域下是否存在 `90-system/tmp/diag-queue.json`：

- **常态模式**（无 `diag-queue.json`）：生成单栏多泳道拓扑看板与 SVG 贝塞尔因果连线，隐藏右侧诊断抽屉（`#diag-drawer` 置 `hidden`），零界面干扰。
- **诊断走查模式**（存在 `diag-queue.json`）：自动合并 `90-system/logs/diag-feedback.jsonl` 中的最新已答记录（实时更新 `answered_count` 与每项 `answered` 状态），将完整 `diag` 对象安全转义（`<` 转义为 `\u003c` 杜绝 `</script>` 注入）后内联进 `cockpit.html` 的 `INLINE_DELTA` 常量。

### 3.2 因果溯源高亮与逐项走查交互

打开 `cockpit.html` 后，前端无需任何外部脚本或网络请求即可呈现完整诊断上下文：

1. **门禁轨道评估点徽标**：顶部门禁胶囊条自动为命中 `checkpoints` 的门禁附加蓝色聚焦边框与 `[评估点]` 标识。
2. **上游因果链高亮与非关联降噪**：右侧走查抽屉切换当前核查项（或用户在左侧点击任意卡片）时，前端通过 `ancSet(FOCUS_ID, edges)` 反向遍历全量上游祖先集合：
   - 当前聚焦卡渲染高亮蓝框（`.is-focus`）；
   - 其直接与间接上游卡片全部渲染青色溯源光晕（`.is-anc`），连接聚焦卡与上游祖先链的 SVG 曲线加粗高亮（`stroke-width: 2.6`），其余无关泳道卡片与连线自动半透明降噪（`.is-dim`），让用户一眼看清终稿问题源自上游哪几张卡；
   - 曾触发 `PARAM_FIX` 或盲审打回的卡片直接展示红色 `摩擦 N` 徽标（`.badge.fric`），已答卡片展示 `已评 A..E` 徽标（`.badge.done`）。
3. **逐项步进选择题抽屉**：右侧粘性抽屉按 `1.<CardID> .. N.<CardID>` 步进圆点逐项展示当前卡片的正文摘要、上游溯源链、机器关注原因与 `A..E` 单选框；点击「提交反馈并看下一项」后自动跳至下一张待评卡并切换左侧因果高亮焦点。

### 3.3 本地回环微桥安全回写与双端协同

```mermaid
sequenceDiagram
    participant U as 人类试车员
    participant AG as 业务域 Agent
    participant DD as `./gewu.command forge tool diag_drive`
    participant CK as `./gewu.command forge tool cockpit_stage`
    participant FG as 母机 forge optimize

    AG->>DD: 1. start --scope S --checkpoints G2,G3
    DD->>DD: 开启实例 debug-trace 并按需恢复前置 savepoint
    AG->>DD: 2. 推进制卡过门后执行 savepoint 与 queue --checkpoint G3
    DD->>CK: 3. 写入 diag-queue.json 并刷新静态 cockpit.html
    alt 浏览器网页直接点选走查
        AG->>CK: 4a. ops --scope S --mode cockpit --port 8765
        U->>CK: 5a. 访问 127.0.0.1:8765/?token=<一次性令牌>
        U->>CK: 6a. POST /act (携带 X-Gewu-Stage-Token 提交 A..E 与建议)
        CK->>CK: 校验 Host/Origin/Token，路径脱敏落盘 diag-feedback.jsonl 并轮换新 Token
    else 离线查看 HTML + 对话端逐项回答
        U->>AG: 4b. 打开离线 cockpit.html 查看高亮，在对话中回复选项 C/E 及意见
        AG->>DD: 5b. answer --scope S --item-id <ID> --choice E --note "..."
        DD->>CK: 6b. 路径脱敏落盘 diag-feedback.jsonl 并同步刷新 cockpit.html
    end
    U->>FG: 7. ./gewu.command forge optimize --target <Domain> --source-scope S
    FG->>FG: 联合 trace-debug + 盲审评语 + diag-feedback 归因派生 30-sandbox/XX
```

微桥 HTTP 服务严格执行以下 `5` 重本地安全防护：

1. **纯回环绑定与防 DNS Rebinding**：仅绑定 `127.0.0.1`，每次请求强制核对 `Host == 127.0.0.1:<port>` 且 `Origin`（若存在）严格等于 `http://127.0.0.1:<port>`，不匹配立即返回 `403`。
2. **零明文内联与严格 CSP**：响应头强制下发 `Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'` 与 `X-Frame-Options: DENY`；生成的 HTML 源码内绝不硬编码写入 `STAGE_TOKEN`。
3. **首屏鉴权与防 CSRF 滚动令牌**：未携带有效 `?token=` 或 `HttpOnly; SameSite=Strict` Cookie 的 `GET /` 与 `GET /events` 一律返回 `403`；写接口 `POST /act` **拒绝仅凭 Cookie 放行**，强制要求请求头 `X-Gewu-Stage-Token` 常量时间比对通过，且每次成功提交后立即生成全新 `256-bit` 随机令牌通过响应体 `next_token` 与 `X-Gewu-Stage-Token` 头轮换生效。
4. **只读保护与落盘即脱敏**：当 `GEWU_MOUNT_MODE=ro` 或目标日志路径存在符号链接时直接返回 `403`；用户输入的 `note` 与 `by` 字段在落盘前统一经正则清洗擦除宿主机绝对路径。
5. **空闲自动退出**：微桥内置空闲计时守护线程（默认 `1800` 秒无请求自动关闭套接字退出），防止后台僵尸进程驻留。

## 4. 母机工坊 `forge trial --mode diagnose` 与 `forge optimize` 协议

### 4.1 沙盘多路径与跨轮次分段诊断试车

在母机工坊侧，`./gewu.command forge trial --target <Domain> --mode diagnose` 支持对尚未上线的沙盘草案 `30-sandbox/XX/domain_pkg` 执行自动化诊断试车：

- **多分支并行实例合成**：按 `diag_drive.plan_diag()` 识别出的路径列表（如 `prototype` 与 `direct`），在 `30-sandbox/XX/trial_data/<Domain>-data/` 下自动创建隔离诊断实例（如 `PROD-DIAG-PROTOTYPE` 与 `PROD-DIAG-DIRECT`），根据 `branch_hint` 自动合成满足对应分支枚举与不变量的测试卡片批次。
- **跨沙盘存档点继承**（`--restore-sandbox`）：当配合 `--segment G_from..G_to` 与 `--restore-sandbox <BaseSB>` 执行（或由 `forge optimize --trial diagnose --segment ...` 自动联动）时，引擎自动将基准沙盘 `trial_data` 中的前置门禁 `savepoints/<up_gate>` 拷入新沙盘试车目录并直接恢复运行后半程门禁，大幅缩短迭代验证周期。
- **评估点产物就绪校验**：每跑过一个门禁自动创建 `savepoint`，每到达一个 `checkpoint` 自动调用 `diag_drive.py queue` 生成待查队列与静态 `cockpit.html`，最终汇总写入 `trial_data/diag-trial-report.json`。

### 4.2 多源摩擦与人类反馈聚合规则

`./gewu.command forge optimize --target <Domain>` 按以下顺序扫描并去重聚合优化输入信号：

1. **作用域定位**：同时支持扫描基准沙盘 `30-sandbox/<from>/trial_data/<Domain>-data/` 与工作区在线业务卷 `volumes/<Domain>-data/`（可通过 `--source-scope <Scope|vol://Domain/Scope>` 精确锁定单个试车实例，单实例域自动映射 `default`）。
2. **机器轨迹聚合**（`trace-debug.jsonl`）：调用微内核同源 `_summarize_debug_traces` 统计总采样条数、`PARAM_FIX` 触发率、门禁阻断次数及高频 `error_codes` 分布（自动剔除常规过门提示 `E_REVIEW_REQUIRED` 与 `E_HUMAN_SIGNOFF_REQUIRED`）。
3. **盲审打回信号双保险提取**：首先扫描 `90-system/state/reviews/*.json` 中 `verdict == "revise"` 的逐卡扣分评语；同时回溯 `trace-debug.jsonl` 中的 `E_BLIND_REVIEW_REVISE` 与 `E_REVIEW_ESCALATED_3_ROUNDS` 事件，防止后续同摘要复审覆盖回执文件导致首轮盲审返修信号丢失。
4. **人类评估反馈合并去重**：合并实例卷内 `90-system/logs/diag-feedback.jsonl`、`--feedback-file <path|->` 外部导入以及 `--note "<补充要求>"` 命令行直传意见；按 `(scope, path_id, checkpoint, item_id)` 复合键去重（同一作用域、同一路径、同一评估点下的同一 `item_id` 多次作答时以最新一条覆盖旧记录，不同实例或不同分支路径上的同名 `item_id` 互不覆盖），再筛选出非 `A` 选项或附带具体 `note` 的有效待优化项 `actionable_feedback`。

### 4.3 自动归因路由与契约行预算守恒算法

母机归因引擎将聚合信号转化为新沙盘 `30-sandbox/<Next>/domain_pkg` 内的确定性文件修订，并严格遵守各载体的行数与排版红线：

| 信号类别 | 触发条件 | 目标载体文件 | 写入章节与守恒上限 |
| :--- | :--- | :--- | :--- |
| 母本套件对齐 | 存量域缺少或版本落后于母本库 `cockpit_stage.py`、`diag_drive.py` 或 `<alias>-diagnose/SKILL.md` | `./gewu.command forge tool cockpit_stage`、`./gewu.command forge tool diag_drive`、`skills/<alias>-diagnose/SKILL.md` | 字节级同步最新母本工具与技能，经 `md_style.py --tier 1` 校验 |
| 盲审返修扣分 | `revise_notes` 命中门禁 `G_k` | `gates[G_k].rubric`（如 `rubrics/g1-*.md`） | 幂等合并至 `## 诊断校准补充`，总行数严守 `<= 38` 行（留足 `<= 40` 行安全余量） |
| 高频 `PARAM_FIX` 错误码 | `E_UNKNOWN_FIELD`、`E_ILLEGAL_TRANSITION`、`E_ILLEGAL_INITIAL_STATUS`、`E_OPEN_QUESTIONS_BLOCKED` 等 | 域内主业务创作技能 `skills/<primary>/SKILL.md` | 幂等合并至 `## 试车反馈校准`，总行数严守 `<= 48` 行（留足 `<= 50` 行安全余量） |
| 终点选 `C`（上游根基缺失） | `target == "upstream_schema_and_gate"` | **上游前序门禁** `gates[G_{k-1}].rubric` + 主业务 `SKILL.md` | 自动向前回溯一道门禁收紧准入细则，并在创作技能补强源头字段采集要求 |
| 中途或终点选 `B / D / E` | 颗粒度偏差、把关过松、流程过重或其他建议 | 当前评估点 `gates[G_k].rubric` 及/或主业务 `SKILL.md` | 按 §2.3 映射表定向写入评分细则或批量制卡精简指引，清洗违规修辞与宿主机路径 |
| 实战避坑路书沉淀 | 存在机器报错、盲审打回或非 `A` 人类反馈且域内配发 `usecase_store.py` | `usecases/UC-90-diag-remediation.md` 与 `usecases/README.md` | 调用 `usecase_store.py upsert` 生成对照表路书并自动同步索引目录 |

**滑动窗口防膨胀守恒**：`_upsert_markdown_bullets()` 在向 `rubrics/*.md` 或 `SKILL.md` 写入校准条目时，会先解析并合并既有同名章节条目去重，随后从最多保留最近 `4` 条高优规则起逐级递减试算 `md_style.normalize_text()` 与 `check_text(..., tier=1)`，直至总行数严格低于上限且排版零告警后才原子落盘，确保历经十余轮 `forge optimize` 迭代后文件体积恒定收敛、永不撑破静态契约体检。

### 4.4 造域工程卷演进台账与闭环拓扑

```mermaid
flowchart TD
    D1["1. forge draft 初版装配"] --> T1["2. 沙盘或在线实例诊断运行"]
    T1 --> W1["3. cockpit.html / 对话端 A..E 走查"]
    W1 --> O1["4. forge optimize 联合日志归因"]
    O1 --> M1["5. 落盘 gate-XXXX 与新沙盘 30-sandbox/XX"]
    M1 --> R1{"6. 分段诊断重放满意?"}
    R1 -->|"仍需调优"| W1
    R1 -->|"局部已收敛"| F1["7. forge trial 全量四项认证"]
    F1 --> P1["8. 人类核对 16 位指纹 forge publish"]
```

每次执行 `forge optimize` 在母机工程卷 `volumes/GewuForge-data/<TargetDomain>/` 内自动完成以下治理闭环：

1. 若当前活跃 `20-mof` 议案卡此前因 `G3` 定版发布处于冻结态（`frozen_by_package`），自动调用 `GateEngine.reopen_revision("G3")` 安全解冻开启新一轮修订；
2. 按 `uid_ordered` 四位顺序号分配新的门禁讨论卡 `10-discussion/gate-XXXX-*.md`（记录本轮采样轨迹统计、人类评估点选项明细与文件变更清单），并将其追加至活跃 `20-mof` 议案的 `upstream_ids` 与双链正文（存量域首次逆向纳管时若尚无 `20-mof` 卡则自动创设 `mof-0001`）；
3. 将 `20-mof` 的 `active_sandbox` 切换至新沙盘编号 `XX`、`status` 置为 `linted`，同步将母机工程卷 `G1` 置为 `PASS`、`G2` 重置为 `REVISE_REQUIRED`（强制新沙盘重新通过试车认证后方可发布）；
4. 通过新沙盘的全量 `load_and_lint_domain`、`lint_domain_tools_and_hooks` 与 `inject_sealed_runtime` 封存最新微内核固件，并按 `--trial none|diagnose|full` 参数可选直接联动执行分段重放或全量认证试车。

## 5. JSON 契约样板与标准操作流水线

### 5.1 诊断队列（`diag-queue.json`）与反馈账本（`diag-feedback.jsonl`）契约

1. **`90-system/tmp/diag-queue.json` 核心结构**：

```json
{
  "enabled": true,
  "domain_id": "GewuContract",
  "scope": "CASE-2026",
  "path_id": "default",
  "segment": {
    "from_gate": "G1",
    "until_gate": "G3",
    "gates": ["G1", "G2", "G3"],
    "upstream_savepoint": "",
    "label": "G1->G3"
  },
  "checkpoints": ["G3"],
  "current_checkpoint": "G3",
  "summary_metrics": {
    "param_fix_count": 1,
    "gate_fail_count": 0,
    "blind_revise_count": 1,
    "error_codes": { "E_UNKNOWN_FIELD": 1, "E_BLIND_REVIEW_REVISE": 1 }
  },
  "friction_cards": {
    "CTR-c7d21d8e": {
      "blamed_count": 0,
      "revise_count": 1,
      "notes": ["合同原文切片漏采争议管辖法院与免责反例条款"]
    }
  },
  "answered_count": 1,
  "items": [
    {
      "item_id": "G3-OPN-c7350f1e",
      "checkpoint": "G3",
      "is_terminal": true,
      "card_id": "OPN-c7350f1e",
      "object_type": "review_opinion",
      "title": "采购主合同法务审查意见书",
      "status": "frozen",
      "ancestors": ["RSK-c7297c6b", "CTR-c7d21d8e", "LAW-c7aec921"],
      "friction_ancestors": ["CTR-c7d21d8e"],
      "signals": [
        "终点交付核心产物",
        "上游关联卡片 CTR-c7d21d8e 曾发生返修摩擦"
      ],
      "excerpt": "审查结论：关联风险 RSK-c7297c6b，违约责任补充总额百分之二十封顶...",
      "options": [
        { "key": "A", "label": "满意通过：内容深度、结构与交付质量符合预期", "target": "none", "is_other": false },
        { "key": "B", "label": "终稿表达或排版欠佳：上游素材够用，但合成写法或格式不对", "target": "skills_and_rubric_terminal", "is_other": false },
        { "key": "C", "label": "上游根基缺失：源头漏采字段或中游门禁放过了单薄卡片", "target": "upstream_schema_and_gate", "is_other": false },
        { "key": "D", "label": "分支或边界漏覆盖：缺少反例、异常流或特定场景分支", "target": "gates_and_dicts", "is_other": false },
        { "key": "E", "label": "其他建议（补充具体修改方向）", "target": "custom_mof", "is_other": true }
      ]
    }
  ]
}
```

2. **`90-system/logs/diag-feedback.jsonl` 单行记录结构**：

```json
{"ts": "2026-12-13T11:30:00Z", "item_id": "G3-OPN-c7350f1e", "card_id": "OPN-c7350f1e", "object_type": "review_opinion", "checkpoint": "G3", "path_id": "default", "ancestors": ["RSK-c7297c6b", "CTR-c7d21d8e", "LAW-c7aec921"], "choice": "C", "choice_label": "上游根基缺失：源头漏采字段或中游门禁放过了单薄卡片", "target": "upstream_schema_and_gate", "is_other": false, "note": "上游风险卡缺少违约金封顶比例计算依据", "by": "User"}
```

### 5.2 标准实操命令速查

```bash
# 1. 打造新域（默认自动物化 `./gewu.command forge tool diag_drive`、`./gewu.command forge tool cockpit_stage` 与 <alias>-diagnose 技能）
./gewu.command forge draft --target GewuContract --alias contract --template contract-review

# 2. 在隔离沙盘运行多路径或指定门禁路段的诊断试车（自动产出各评估点队列与静态 cockpit.html）
./gewu.command forge trial --target GewuContract --mode diagnose --checkpoints G2,G3

# 3. 在已上线业务域实例开启诊断、保存过门快照并生成评估点待查队列
python3 GewuContract/`./gewu.command forge tool diag_drive` start --scope CASE-2026 --checkpoints G2,G3
python3 GewuContract/`./gewu.command forge tool diag_drive` savepoint --scope CASE-2026 --gate G1
python3 GewuContract/`./gewu.command forge tool diag_drive` queue --scope CASE-2026 --checkpoint G3

# 4a. 方式一：开启本地 127.0.0.1 回环显影舞台，在浏览器网页查看因果高亮并点击提交 A..E 选择题
./gewu.command contract ops --scope CASE-2026 --mode cockpit --port 8765

# 4b. 方式二：离线打开 90-system/tmp/cockpit.html 查看高亮，在对话端逐项提交选项（E 须附 --note）
python3 GewuContract/`./gewu.command forge tool diag_drive` answer --scope CASE-2026 --item-id G3-OPN-c7350f1e --choice E --note "签批前须核对争议管辖与违约金封顶比例" --by User

# 5. 母机聚合 trace-debug.jsonl + 盲审评语 + diag-feedback.jsonl 派生新沙盘并仅重放 G2..G3 路段验证
./gewu.command forge optimize --target GewuContract --source-scope CASE-2026 --trial diagnose --segment G2..G3

# 6. 局部满意后运行标准全量认证试车并凭 16 位候选指纹签批升级上线
./gewu.command forge trial --target GewuContract
./gewu.command forge publish --target GewuContract --expected-sha <candidate_sha16> --by <签批人> --note "完成试车反馈归因优化定版"
```
