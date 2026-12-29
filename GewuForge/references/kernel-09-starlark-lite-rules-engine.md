# GewuKernel 架构规范（09）：微内核进程内 `starlark_lite`（`schema/rules.star`）纯函数规则引擎、应用范式与能力边界指南

本篇定义封存微内核 `runtime/kernel/` 内置的 `starlark_lite`（`schema/rules.star`）纯函数规则引擎规格，涵盖三层职责分工哲学、Python AST 受限语法子集、内置纯函数与精确归责原语（Auto-Blame）、约定式与显式双模挂载协议、上下文数据模型、生产实战应用范式，以及明确的能力短板与顺应 Agent 编程习惯的协同边界。

相关文档：
- [kernel-02-technical-architecture-and-spec.md](kernel-02-technical-architecture-and-spec.md)：单层纯文件微内核拓扑、`put` 原子落盘、门禁校验与盒外无状态工具协议
- [kernel-03-data-and-orchestration-protocol.md](kernel-03-data-and-orchestration-protocol.md)：文本载体分工、16 位哈希、`DOMAIN.md` 与 `schema/` 词典及伴生槽位契约
- [kernel-04-ecosystem-and-migration-roadmap.md](kernel-04-ecosystem-and-migration-roadmap.md)：造域工程卷、共享技能包 `packs/`、双档脚本配额与 `gewu_pkg` 生命周期
- [forge-declarative-slimming-plan.md](forge-declarative-slimming-plan.md)：五阶段瘦域归核实装档案与双域脚本裁撤映射表
- [kernel-10-companion-workflow-recording-and-synthesis.md](kernel-10-companion-workflow-recording-and-synthesis.md)：伴游实操录制、多集反过拟合泛化与声明式业务域凝结协议

## 1. 设计背景与三层职责分工原则

### 1.1 为什么既不满足于「YAML 嵌单行代码」，也不放开「微内核进程内完整 Python」

在业务域演进过程中，规则层面临双向张力：

1. **YAML 内嵌单行表达式（`expr: '...'`）的工程摩擦**：
   - YAML 天然擅长描述静态目录、字段白名单、伴生槽位路径与状态枚举；但当业务规则涉及跨卡片覆盖核对、多分支条件或深层伴生 JSON 校验时，把代码塞进 YAML 单行字符串（`<= 120` 字符）会引发严重的单双引号嵌套与正则反斜杠双重转义问题，且无法定义局部变量与复用辅助函数，导致人类与大模型的一次写对率显著下降。
2. **微内核进程内直接执行完整 Python（`exec / import`）的安全与确定性风险**：
   - CPython 的 `exec() / eval()` 无法在语言层彻底封死对象内省逃逸；若允许 `.zip` 业务域包在微内核进程内 `import` 任意 Python 代码，安装外部或自动生成的域包即等价于授予宿主机任意代码执行与隐式写盘权限。
   - 完整 Python 允许 `while` 循环、无界递归、读取系统时钟/环境变量及文件网络 I/O，极易破坏账本只读查询的幂等确定性，还会诱使 Agent 再次在盒外堆砌有状态胶水脚本。

### 1.2 顺应 Agent 习惯的三层各归其位分工

格物造域体系拒绝为了“工程洁癖”去违背大模型的原生编程习惯（例如强迫 Agent 用晦涩的受限 DSL 去解析复杂 HTML DOM 或处理二进制文档）。系统按任务本质划分为清晰的三层：

```mermaid
flowchart LR
    subgraph L1["第一层：静态结构层 schema/*.yaml"]
        YML["layout / meta / lifecycle / gates / 行业词表 (纯静态数据声明，零转义负担)"]
    end

    subgraph L2["第二层：进程内纯函数规则层 schema/rules.star"]
        STAR["starlark_lite (标准 Python 语法子集 · AST 白名单求值 · 零 I/O · 必然停机 · < 5ms)"]
    end

    subgraph L3["第三层：盒外完整 Python 无状态算子层"]
        PACKS["共享技能包 packs/* + assisted 域工作台探针 + 极简只读 hooks/*.py"]
    end

    YML -->|"提供字段、伴生槽位与门禁骨架"| STAR
    STAR -->|"覆盖约 85%-90% 卡片、跨卡与伴生 JSON 规则"| KRN["封存微内核 put / gate 进程内直跑"]
    PACKS -->|"承担重格式解析、无头浏览器仿真与细粒度文本扫描"| WB["只写 90-system/tmp/wb-* 或 60-exports/"]
    WB -->|"put --attach / --ingest-from 入账"| KRN
```

| 分层 | 载体形态 | 语法与执行引擎 | 最顺手的职责范围 |
| :--- | :--- | :--- | :--- |
| **静态结构层** | `schema/{layout,meta,lifecycle,gates}.yaml` | 受控扁平 YAML 子集 | 目录拓扑、字段类型、枚举、伴生槽位路径模板、状态有向边与门禁依赖 DAG |
| **纯函数规则层** | `schema/rules.star`（可选，`<= 300` 行） | **标准 Python 纯函数语法**，由 `runtime/kernel/expr.py` 遍历白名单 AST 节点进程内求值（不调 `exec/eval`） | 单卡多条件不变量、伴生 JSON 结构校验、状态迁移前置条件、跨卡关系核对与精确归责（Auto-Blame） |
| **无状态算子层** | `packs/*/scripts/*.py`、`<Domain>/tools/*.py`、`<Domain>/hooks/*.py` | **完整标准 Python**（独立子进程，受 `tool_linter` 静态 AST 与运行期沙箱围墙约束） | PDF/开放办公文档几何转译、网页抓取、BM25 图谱检索、HTML DOM 解析、无头浏览器双视口原型回放、逐行 Markdown 排版探针 |

## 2. `starlark_lite` 语言规格与安全沙箱契约

`schema/rules.star` 采用 **100% 标准 Python 3 语法子集**——任何编辑器、Linter 及大模型均可直接按普通 Python 纯函数阅读和生成，无需学习新语法。

### 2.1 允许的语法结构

1. **模块顶层**（Top-Level）：
   - 模块文档字符串（Docstring）与 `#` 注释；
   - **顶层不可变常量赋值**：`NAME = <字面量 / 元组 / 列表 / 字典 / 纯表达式>`（特别适合集中声明 `r"^REF-..."` 原始正则字符串与枚举元组，求值后自动冻结为不可变结构）；
   - **顶层纯函数定义**：`def func_name(p1, p2="default"): ...`（仅支持标准位置参数与字面量默认值，禁止装饰器与 `*args / **kwargs`）。
2. **函数体内部**（Function Body）：
   - 局部变量赋值与元组解包：`x = expr`、`a, b = expr`、数值/序列增量赋值 `x += expr` / `x -= expr`（严禁覆盖顶层常量或内置函数名）；
   - 条件分支：`if / elif / else:` 与三元表达式 `a if cond else b`；
   - **有界循环**：`for item in seq:`（支持 `break` 与 `continue`；循环目标须为列表、元组或字典序列，禁止直接按字符遍历字符串以防误写隐式大循环）；
   - 列表推导与聚合生成器：`[x.id for x in cards.req if x.status == "accepted"]`、`all(...)`、`any(...)`、`sum(...)`、`count(...)`（推导嵌套深度 `<= 2`）；
   - 函数返回：`return expr` 或无返回值（执行完所有 `check()` 未触发失败即视为通过）。

### 2.2 内置纯函数与精确归责原语

为彻底封死通过对象方法调用（`obj.method()`）逃逸沙箱的路径，`starlark_lite` 禁止调用任意对象方法，统一提供 19 个零副作用内置纯函数与 2 个断言归责原语：

| 类别 | 内置函数签名 | 行为说明 |
| :--- | :--- | :--- |
| **断言与精确归责** | `check(cond, msg="...", blame=[...])` | 当 `bool(cond)` 为假时立即中止当前规则，返回失败原因 `msg` 与责任卡片列表 `blame`（支持传入卡片 ID 字符串、卡片对象或列表）；为真时返回 `True` |
| **直接失败** | `fail(msg="...", blame=[...])` | 无条件中止当前规则并返回失败原因 `msg` 与责任卡片列表 `blame` |
| **逻辑与正则** | `all(iter)` / `any(iter)` / `count(iter)` / `matches(text, pattern)` | 布尔聚合、真值计数与安全正则匹配（`text` 为列表或字典时自动按行拼接匹配；空正则抛 `E_EXPR_EMPTY_REGEX`） |
| **集合与数值** | `len(x)` / `sum(iter)` / `min(...)` / `max(...)` / `sorted(iter)` | 长度、求和、极值与排序（对缺失字段 `_MissingAttr` 安全返回 `0` 或空序列） |
| **类型转换** | `bool(x)` / `int(x)` / `str(x)` / `list(iter)` / `tuple(iter)` | 纯类型转换（缺失属性转 `str` 自动返回 `""`，转 `list` 返回 `[]`） |
| **纯字符串处理** | `strip(s)` / `lower(s)` / `upper(s)` / `starts_with(s, pfx)` / `ends_with(s, sfx)` / `lines(s)` | 替代字符串对象方法，安全处理 `None` 或未填写的可选字段 |
| **字典与表格安全访问** | `dict_keys(d)` / `dict_values(d)` / `get_field(d, key, default=None)` / `table_by_heading(tables, kw)` | 替代字典或表格对象方法，安全读取动态键、伴生 JSON 映射与按标题检索表格 |

### 2.3 编译期与运行期硬拦截红线

`compile_and_check_starlark()` 在 `forge draft`、`forge trial`、`gewu_pkg verify` 及每次加载域配置时执行静态 AST 全量扫描，配合运行期计步器构成双保险：

| 拦截类别 | 触发条件示例 | 错误码 | 安全目的 |
| :--- | :--- | :--- | :--- |
| **禁止外部模块** | `import os`、`from pathlib import Path` | `E_STAR_IMPORT_FORBIDDEN` | 物理级隔绝文件系统、网络、系统时钟与子进程 |
| **禁止无界循环** | `while cond:` | `E_STAR_WHILE_FORBIDDEN` | 从语法层消除无界死循环 |
| **禁止递归调用** | `f -> f` 直接递归或 `a -> b -> a` 互递归 | `E_STAR_RECURSION` | 静态构建函数调用图执行三色 DFS 环检测，保证调用栈有界 |
| **禁止原地篡改** | `card.title = "x"`、`card["k"] = 1`、重绑顶层常量 | `E_STAR_MUTATION_FORBIDDEN` | 保证规则求值对微内核内存卡片快照 100% 零副作用 |
| **禁止私有内省** | `card.__class__`、`_secret = 1` | `E_EXPR_PRIVATE_ATTR` / `E_EXPR_PRIVATE_NAME` | 封死 Python 双下划线对象链内省 |
| **禁止对象方法** | `card.body.split()`、`eval("1")` | `E_EXPR_FORBIDDEN_CALL` | 仅允许调用白名单内置纯函数与本文件已声明的 `def` 函数 |
| **禁止复杂语法** | `class`、`lambda`、嵌套 `def`、`try/except`、`with`、`yield` | `E_STAR_FORBIDDEN_NODE` | 保持规则层扁平透明、可静态分析 |
| **防内存与大数炸弹** | `"abcd" * 999999`、`2 ** 10000`、`join`/`replace`/`re_sub` 超长展开、DAG 共享嵌套 `canon_json` | `E_EXPR_TYPE` / `E_STAR_STEP_LIMIT` | `*` 拒绝序列倍增；整数位宽（`4096 bit`）、字典项数（`4096`）、字符串输出上限与 JSON 节点/深度上限全量兜底；`rules.star` 源码上限 `360` 行 |
| **运行期步数熔断** | 多层大集合嵌套循环总 AST 求值步数 `> 25,000` | `E_STAR_STEP_LIMIT` | 计步器（Gas Meter）跨函数累计计步，数学保证单次规则在毫秒级停机 |

## 3. 双模挂载协议与上下文数据模型

### 3.1 零配置约定式绑定（推荐首选）

无需在 YAML 中写任何胶水引用，只需在 `schema/rules.star` 中按以下三种标准命名的纯函数编写，微内核即自动识别并在 `schema_linter` 阶段校验目标对象名、状态名、门禁编号及参数合法性（拼写错误如 `invariant_bogus_type` 会在静态检查期直接报错拦截，杜绝死规则静默失效）：

1. **单卡不变量**：`def invariant_<object_type>(card, actor, dicts):`
   - 参数可按需精简（如 `def invariant_theme(card, dicts):` 或 `def invariant_page(card):`）；
   - 在每次 `put` 落盘预演及 `gate` 阶段一核验时自动对每张活跃 `<object_type>` 卡片执行。
2. **状态迁移守卫**：`def guard_<object_type>_to_<target_status>(old, card, actor, dicts):`
   - 支持带下划线的对象名（如 `guard_data_rule_to_frozen`），按最长匹配对象名自动解析；
   - 在新建卡片直达非初始态或 `old.status -> <target_status>` 状态跃迁时自动执行，未通过时抛 `E_TRANSITION_GUARD_FAILED`。
3. **阶段门禁断言**：`def gate_<gate_id_lower>(cards, pkg, dicts):`
   - 大小写不敏感匹配 `schema/gates.yaml` 中的门禁 ID（如 `def gate_g5(cards):` 对应 `G5`，`def gate_g6(pkg, dicts):` 对应 package 级门禁 `G6`）；
   - 在 `status`、`gate --mode check | review-pack | human-signoff` 时自动执行，未通过时抛 `E_GATE_ASSERT_FAILED` 并携带精确 `blame_ids`。

### 3.2 YAML 显式 `{rule: "<func_name>"}` 绑定（按需复用同一函数）

当同一条校验函数需要在多道条件分支或多个对象间复用（例如 `GewuAtlas` 在 `G4` 的 `general_research` 与 `enterprise_4a` 两个 `conditional_checks` 分支复用同一个表格检查函数）时，可在 `meta.yaml`、`lifecycle.yaml` 或 `gates.yaml` 中用 `rule:` 替代 `expr:`：

```yaml
conditional_checks:
  - when: 'pkg.report_framework == "general_research"'
    required_objects: [moc]
    asserts:
      - rule: "require_pkg_evidence_table"
        msg: "通用深研交付物须包含至少 1 张证据对比或反证边界核查表"
    rubric: "rubrics/g4-general-research.md"
```

### 3.3 上下文代理对象属性速查

- **`card` / `old`**（单卡只读代理 `AttrDict`）：
  - 基础与头部字段：`card.id`、`card.object_type`、`card.status`、`card.title`、`card.body`、`card.body_sha256`、`card.created_by`、`card.updated_by` 及 `schema/meta.yaml` 声明的全部自定义字段（未填可选字段返回安全空代理 `_MissingAttr`，布尔值为 `False`、`len()` 为 `0`）；
  - 派生结构字段：`card.tables`（正文全部 GFM 表格行列表，`card.tables[-1]` 为末张表）、`card.upstream_card_ids`（剥离 `#锚点` 后的上游卡号列表）、`card.sidecar_shas`（已挂载伴生槽位的 `{slot: sha16}` 映射）；
  - **伴生 JSON 投影 `card.sidecars.<slot>`**：凡在 `meta.yaml` 声明为 `format: "json"` 的伴生槽位（如 `dev_fixture`、`acc_fixture`、`slices_index`、`acceptance_receipt`），微内核自动将其实时 JSON 内容解析挂载到 `card.sidecars.<slot>`，供 `rules.star` 直接点号访问内部数组与字段。
- **`cards`**（全作用域活跃卡片按类型分组字典）：`cards.<object_type>` 返回所有非冷态（排除 `offline / retired / superseded / declined`）的该类型卡片代理列表（如 `cards.ref`、`cards.requirement`）。
- **`pkg`**（`gate_scope: "package"` 门禁专属的当前交付包代理）：除包含该包卡片自身全部属性外，额外注入 `pkg.requirements`（包纳入的全部活跃需求卡代理列表）、`pkg.members`（非需求成员卡代理列表）与 `pkg.all_members`（全量成员列表）。
- **`dicts`**：自动挂载 `schema/<name>.yaml` 自定义行业词表（如 `dicts.methodology.placeholder_regex`）。

## 4. 生产实战应用范式（源自现网业务域）

### 4.1 范式一：Markdown 正文表格 + 伴生 JSON 双层结构联动校验（`GewuProduct` `DAT`）

```python
NEG_CASE_KINDS = ("negative", "reject", "error")

def invariant_data_rule(card, dicts):
    check(not matches(card.body, dicts.methodology.placeholder_regex), "DAT 正文禁止残留待补充占位文本")
    has_tbl_neg = len(card.tables) >= 1 and any(matches(row, dicts.methodology.neg_regex) for row in card.tables[-1])
    check(has_tbl_neg, "DAT 正文表格须至少包含 1 条拒绝或异常反例用例")

    dev_fx = card.sidecars.dev_fixture
    if dev_fx:
        check(len(dev_fx.cases) >= 1, "DAT 挂载的开发样例集 cases 数组不能为空")

    acc_fx = card.sidecars.acc_fixture
    if acc_fx:
        check(len(acc_fx.cases) >= 1, "DAT 挂载的隐藏验收集 cases 数组不能为空")
        check(any(c.kind in NEG_CASE_KINDS for c in acc_fx.cases), "DAT 隐藏验收集须至少包含 1 条 negative/reject 反例")
```

### 4.2 范式二：内联规范正文与外部伴生文件二选一校验（9 节 `DESIGN.md` `THM`）

```python
HEX_COLOR_RE = r"#[0-9A-Fa-f]{6}"

def has_design_md_body(body, tables):
    return matches(body, HEX_COLOR_RE) and len(tables) >= 1

def invariant_theme(card, dicts):
    check(not matches(card.body, dicts.methodology.placeholder_regex), "THM 主题正文禁止残留占位文本")
    ok = len(card.sidecar_shas) >= 1 or has_design_md_body(card.body, card.tables)
    check(ok, "THM 须按 9 节 DESIGN.md 规范在正文声明语义色值与字阶排版表，或通过 --attach design_md=... 挂载外部 DESIGN.md")
```

### 4.3 范式三：跨卡覆盖核验与精确到单卡的 Auto-Blame（`G5` 约束落位 & `G6` 防自审挑战）

```python
GENERIC_CHALLENGERS = ("", "Agent", "agent")

def ref_declared_on_req(ref_id, req):
    pat = r"(?m)^" + ref_id + r"\b"
    return matches(req.constraint_ids, pat) or matches(req.skip_refs, pat)

def gate_g5(cards):
    for ref in cards.ref:
        covered = any(ref_declared_on_req(ref.id, req) for req in cards.requirement)
        check(covered, "G5 活跃参考约束（" + ref.id + "）未在 REQ.constraint_ids 或 skip_refs 落位", blame=[ref.id])

def gate_g6(pkg, dicts):
    check(len(pkg.requirements) >= 1, "G6 纳入 SPEC 的需求列表不可为空", blame=[pkg.id])
    if pkg.delivery_mode == "direct":
        check(
            pkg.direct_challenge_by not in GENERIC_CHALLENGERS and pkg.direct_challenge_by != pkg.created_by,
            "G6 免画原型 SPEC 须由独立于创建人的具名挑战人填写 direct_challenge_by",
            blame=[pkg.id],
        )
        check(pkg.direct_challenge_sha256 == pkg.body_sha256, "G6 直交挑战指纹须绑定当前 SPEC body_sha256", blame=[pkg.id])
```

## 5. 明确短板、能力边界与符合 Agent 习惯的协同方案

工程实践表明：**强迫受限规则语言去干它不擅长的重解析或复杂文本/计算活，既违背大模型在预训练中形成的标准工具使用习惯，也会让规则文件迅速腐化为难以调试的泥潭**。造域时必须清醒遵守以下边界与标准替代路径：

### 5.1 当前刻意保持克制的 2 项设计短板（不强行复杂化）

1. **`put` 写卡期的 `invariant_* / guard_*` 仅聚焦当前单卡上下文，不注入全库 `cards`**：
   - **边界说明**：`put` 要求 `< 50 ms` 极速落盘，因此单卡不变量只检查当前 `card` 及其自身 `sidecars`；涉及多卡联动的完整性校验统一放在 `gate_gX(cards, pkg, dicts)` 门禁阶段执行。
   - **符合 Agent 习惯的解法**：若极少数状态跃迁（如 `GewuProduct` 中 `REQ *->completed` 盲测结单）确需在 `put` 当下跨多张 `SPEC / DAT / PT` 卡片交叉验签，直接在 `lifecycle.yaml` 的 `transition_guards` 挂载一个百行级标准 Python 只读探针（`hook: "hooks/check_acceptance_receipt.py"`），微内核会自动将待写草稿与伴生文件投射到临时只读快照供其核验。
2. **不把逐行 Markdown 词法/排版语法树塞进 `starlark_lite`**：
   - **边界说明**：`rules.star` 适合字段、表格与正则断言，不适合维护行状态机（如跳过多层嵌套代码围栏逐行检查标题跨级跳跃 `H1 -> H3`、检查中文标点外置或解析复杂 Wikilink 别名位置）。
   - **符合 Agent 习惯的解法**：这类精细文本扫描在标准 Python 中用 `re` 与 `html.parser` 仅需百行即可写得极其清晰且易测——统一放在 `declarative` 档允许的 `<= 2` 个只读 `hooks/*.py`（如 `GewuAtlas/hooks/check_card_style.py`）或标准底座 `./gewu.command forge tool md_style` 中执行。

### 5.2 微内核 + `starlark_lite` 的四类天然外部边界与标准解法

| 场景类型 | 为什么不应塞入 `rules.star` 或微内核 | 符合 Agent 习惯的标准格物解法 |
| :--- | :--- | :--- |
| **二进制/富格式解析与浏览器仿真**（PDF 版面重流、开放办公文档解析、HTML DOM 唯一 ID 与离线 CSP 检查、双视口交互回放） | 需要 `zipfile / xml / html.parser`、可选 PDF 版面解析引擎或隔离无头浏览器驱动等完整生态与受控子进程 I/O | 通用能力调用共享无状态技能包 `packs/{fmt-convert,url-harvest,source-slice}`；域专属仿真将域声明为 `domain_tier: "assisted"`，编写 `<= 6` 个只写 `90-system/tmp/wb-*` 工作台的完整 Python 探针，产物经 `put --attach` 入账 |
| **只读复杂检索、BM25 排序与派生导出**（多跳双链权重检索、孤立卡片聚类建议、离线 A4 报告/导览 HTML 编译） | 属于只读查询导航或单向派生构建，非账本准入布尔断言 | 直接使用共享包 `packs/graph-search`（零写盘只读导航）与 `packs/bundle-export`（单向写 `60-exports/`，自动剔除 `hidden_from_export: true` 隐藏槽位） |
| **高频大规模明细账本与自动派生重算**（上万行交易流水、刷题日志、改子卡自动写回父卡汇总金额） | 纯文件 Markdown 微内核面向几十至数千张高价值知识/规格卡片设计；`rules.star` 是只读判定器而非写回触发器 | 高频明细表通过 `sidecar_slots` 挂载结构化 `.json`（或由 `assisted` 工作台算子汇总计算生成草稿后再调 `put` 更新父卡与伴生槽位），不把万级明细拆成碎 `.md` 卡片 |
| **主观语义质量、逻辑严密性与反套话评审**（需求拆分是否合理、架构反例是否切中要害、研报是否沦为资料堆砌） | 形式规则只能验证“有没有写反例”，无法判断“反例有没有深度” | 在 `rubrics/g*.md`（`<= 40` 行/门）编写高判别力评审标准，通过 `gate --mode review-pack --focused` 派发**独立只读 Subagent** 盲审挑战并出具逐卡 `verdicts` |
