# GewuForge「瘦域归核」详细架构与演进实施方案

> [!IMPORTANT]
> **架构总纲**（五阶段已全量实装验收）：造域母机 `GewuForge` 统一承担「账本入账原语供给」、「进程内 `starlark_lite` 纯函数规则求值」与「盒外无状态沙箱强约束」。微内核封存**唯一正式数据卷写入口**（不塞任何格式或行业工具）；确定性跨卡/伴生 JSON 业务规则由 `schema/rules.star` 在进程内毫秒级求值（详见 [kernel-09](kernel-09-starlark-lite-rules-engine.md)）；格式转换、网页抓取、图谱检索与未来新业务专属能力全部定义为**开放式无状态技能包**（输入只读 → 草稿写 `workbench` 或派生写 `60-exports` → 正式入账必经微内核 `put`），使业务域回归「纯声明式契约 + 按需插拔无状态技能」的极简形态。

## 1. 已确认锁定的核心架构决策

1. **决策一**：窄内核与开放共享技能包（`packs/`）分层及一键晋升机制
   - `fmt-convert`、`source-slice`、`url-harvest`、`graph-search`、`bundle-export` 不塞入封存微内核 `runtime/kernel/`，而是提取为工作区开放共享技能包 `packs/<pack-id>/`（母机源库位于 `GewuForge/substrate/pack-catalog/<pack-id>/`）。
   - 业务域在 `DOMAIN.md` 声明 `uses_packs: [...]` 引用共享包（独立域 `.zip` 打包时自动随包封装 `_bundled_packs/`，由 `gewu_pkg online | update` 验签解包至目标工作区 `packs/`，保持零符号链接与离线自包含）。
   - **新业务需要新技能时**：直接在业务域 `<Domain>/skills/<skill>/scripts/` 下编写（或调用外部 MCP / CLI），**零修改 `GewuForge` 母机**；待其他业务域需要复用时，执行 `./gewu.command forge promote-pack` 晋升至共享 `packs/`。
2. **决策二**：废除盒外过程打标状态机，回归声明式切片引文与只读覆盖率软导航
   - `GewuProduct` 新项目彻底裁撤 `window / submit / tags-state.json / EVD-*.md` 逐句打标数据库，统一改为「正式卡片声明 `source_citations`（或 `upstream_ids: ["PRD-xxxx#S0002"]`）由微内核硬校验真实性与版次新鲜度 + 只读 `source-slice coverage` 软导航提示漏引切片段落」。
   - 存量已含 `EVD-*.md` 的历史产品数据卷保留双链只读兼容，不破坏既有归档。
3. **决策三**：盒外脚本「正式数据卷零直写」铁律与双档私有配额收紧
   - `GewuForge` 通过 `workshop/tool_linter.py`（静态 AST）与 `forge trial`（运行期文件写监控）强制执行：一切盒外脚本（含共享 `packs/` 与域内 `tools/skills`）严禁直接写正式数据卷，仅允许读快照并写 `90-system/tmp/wb-*` 临时工作台（或单向写 `60-exports/` 派生目录），所有正式落盘必须调用微内核 `put` 网关。
   - 共享 `packs/` 与 `tool-catalog` 标准工具不计入域私有配额；单域私有脚本分为两档：
     - `domain_tier: "declarative"`（默认档，覆盖绝大多数业务域）：`0` 个私有写草稿脚本，最多允许 `2` 个纯只读门禁 `hooks/*.py`（每个 `<= 150` 有效行）；
     - `domain_tier: "assisted"`（重探针辅助档，须在 `20-mof` 议案说明理由）：单域私有脚本（`tools/` + `skills/*/scripts/` + `hooks/`）上限由 `25 个 / 3000 行` 收紧为 `<= 6 个 / <= 800 有效代码行`。

## 2. 历史成因与演进前后拓扑对照

早期 `kernel-01` 与 `kernel-03` 原本已确立「正式卡片不附带 Sidecar `.json` 状态文件、切片用 `immutable_body` 卡片或 `#S0001` 子锚点」的纯声明式设计；但在从旧版 `forge-09` 迁移 `GewuProduct` 与 `GewuAtlas` 时，将 `forge-09` 时代的 20 余个有状态盒外脚本（`tags-state.json`、`30-slices/index.json`、`vfs_ops`、`patrol_ops`、`workbench_ops`）整包拷入域内，并将 `tool_linter` 配额放宽至 `25 个 / 3000 行`，导致盒外脚本绕过微内核重建了「旁路存储层」。

本次架构收敛将该双轨裂缝彻底闭合：

```mermaid
flowchart LR
    subgraph EXT["开放无状态技能层 (零正式卷写权限)"]
        SH["共享技能包 packs/* (fmt-convert / url-harvest / source-slice / graph-search / bundle-export)"]
        DM["域专有探针或外部 MCP (proto-replay / fixture-check / 新业务专属解析器)"]
    end

    subgraph TMP["隔离沙箱与派生区"]
        WB["90-system/tmp/wb-* (workbench 草稿桌)"]
        EXP["60-exports/* (单向交付导出区)"]
    end

    subgraph KRN["封存微内核 runtime/kernel/ (~4850 行 · 唯一正式写入口)"]
        PUT["put (--attach / --ingest-from / --replace-span) · 排他锁 · 围墙 · 16位哈希 · 冻结锁"]
        QRY["query / status (--package 多轴状态) / gate (断言 + 只读 hooks + 多包冻结)"]
    end

    subgraph VOL["正式受控数据卷 volumes/{Domain}-data/{Scope}/"]
        CARDS["10..50 正式卡片 (*.md) + 受管伴生槽位 (HTML / JSON 样例 / 回执 / 原件)"]
        UNM["unmanaged_dirs 自由手写区 (如 10-journal / 50-workbench)"]
    end

    SH & DM -->|"1. 只读查询快照"| QRY
    SH & DM -->|"2. 转换/实测产物仅写入草稿台"| WB
    SH -->|"或单向导出交付件"| EXP
    WB -->|"3. 统一经网关校验入账"| PUT
    UNM -->|"put --ingest-from 收编转正"| PUT
    PUT -->|"原子落盘 + devlog"| CARDS
    QRY <--> CARDS
```

## 3. 微内核（`GewuForge/substrate/kernel/`）5 项原语精确规格

当前微内核共 `4,433` 物理行；以下 5 项原语纯用 Python 标准库实现，预计净增约 `400` 行，总规模控制在 `~4,850` 行（严格处于 `5,000 ± 10%` 红线内，且高频 `put / query / status` 维持零外部子进程、`< 50 ms`）。

### 3.1 声明式伴生制品槽位与受控挂载（`sidecar_slots` + `put --attach`）

- **`schema/meta.yaml` 契约语法**（替换并向后兼容过渡期的只读 `artifact_paths`）：
  ```yaml
  objects:
    source:
      sidecar_slots:
        origin_file:  {path: "90-system/archives/{id}-{source_name}", format: "raw"}
        slices_index: {path: "90-system/slices/{id}/index.json", format: "json"}
    theme:
      sidecar_slots:
        tokens_css:   {path: "30-elements/themes/{id}/tokens.css", format: "text"}
        preview_html: {path: "30-elements/themes/{id}/preview.html", format: "text"}
    data_rule:
      sidecar_slots:
        dev_fixture:  {path: "90-system/fixtures/{id}/development.json", format: "json", sha_field: "fixture_revision"}
        acc_fixture:  {path: "90-system/fixtures/{id}/acceptance.json", format: "json", hidden_from_export: true}
    prototype:
      sidecar_slots:
        entry_html:   {path: "40-prototypes/{id}/prototype.html", format: "text", sha_field: "latest_revision"}
        scenarios:    {path: "40-prototypes/{id}/scenarios.json", format: "json"}
    requirement:
      sidecar_slots:
        acceptance_receipt: {path: "90-system/state/acceptance/{id}-receipt.json", format: "json", sha_field: "acceptance_sha256", allow_on_frozen_pkg: true}
  ```
- **CLI 与 `--batch` 接口**：
  - 单卡挂载：`./gewu.command <alias> put --scope <S> --id <ID> --attach dev_fixture=90-system/tmp/wb-01/dev.json --attach acc_fixture=90-system/tmp/wb-01/acc.json`
  - 批处理挂载：`{"alias": "$pt1", "type": "prototype", "title": "...", "attach": {"entry_html": "90-system/tmp/wb-02/prototype.html", "scenarios": "90-system/tmp/wb-02/scenarios.json"}}`
- **`store.py` 与 `gates.py` 执行语义**：
  1. 在 `scope_write_lock` 排他锁内校验挂载模式非 `ro`、目标槽位名已在 `sidecar_slots` 白名单声明、展开后的目标路径通过 `assert_within_fence` 且无符号链接、文件大小 `<= max_bytes`（默认 `10 MB`，`raw` 原件默认 `50 MB`）；
  2. 若卡片携带非空 `frozen_by_package` 且槽位未声明 `allow_on_frozen_pkg: true`，直接抛出 `E_CARD_FROZEN`（从根源封死覆写已冻结原型、主题与样例）；
  3. 若 `format: "json"`，预解析校验合法 UTF-8 JSON；计算内容 16 位哈希 `sha256[:16]`，自动写入卡片元数据 `sidecar_shas`（若配置了 `sha_field` 则同步自动回填该字段，禁止人工手填伪造哈希）；
  4. 在 `transition_guards` 只读 `hook` 预演时，将待挂载的伴生文件一并投射进临时只读快照供探针核验；预演全部通过后，以 `0644` 权限原子替换写盘；
  5. `gates.py` 自动将全部非 `allow_on_frozen_pkg` 槽位的 16 位哈希纳入 `_card_fp` 与 `_pack_digest`，并在 `G8` 冻结时归档至 `release/<pack>/artifacts/`（带 `hidden_from_export: true` 标记记录进 `manifest.json`，供导出包自动剔除隐藏验收集）。

### 3.2 声明式来源切片引文与局部新鲜度核验（`source_citations`）

- **`schema/meta.yaml` 契约语法**：
  ```yaml
  scenario:
    citation_field: "source_citations"
    optional: [source_citations, ...]
  ```
- **引文寻址语法与核验逻辑**（`store.py` + `graph.py`）：
  - 支持两种等价切片载体：① 单卡章节子锚点 `PRD-01a9#S0002`；② 挂载了 `slices_index` 伴生槽位的来源包切片 `PRD-01a9#S0002`（可选行段后缀 `:L12-L24`）。
  - `put` 写卡时，微内核核验被引用的 `<SOURCE_ID>` 存在且 `#S<NNNN>` 存在于该卡的 `anchor_hashes` 或 `slices_index` 的 `slices[].id` 中（不存在则报 `E_BROKEN_CITATION`），并将 `<SOURCE_ID>#S0002@<slice_sha16>` 自动记入 `upstream_snapshots`。
  - 当上游来源文档局部修订换版时，`CausalGraph` 仅将引用了摘要发生变化的那个 `#S<NNNN>` 切片的下游卡片标为 `STALE`（其余未变章节关联的下游卡片保持 `fresh`）。

### 3.3 非受管人类自由草稿区与一键转正收编（`unmanaged_dirs` + `put --ingest-from`）

- **`schema/layout.yaml` 契约语法**：
  ```yaml
  unmanaged_dirs:
    - "10-journal"
    - "50-workbench"
  ```
- **微内核行为**（解决 `GewuAtlas` 人类手写无 YAML 草稿与收编问题）：
  1. `allowed_root_entries()` 将 `unmanaged_dirs` 视为合法顶层目录（不触发 `strict_root_clean` 报警），同时 `scan_cards()` 跳过扫描 `unmanaged_dirs`（允许人类在本地知识库中自由撰写无 YAML 头、含临时草稿双链的笔记而不阻塞任何门禁）；
  2. 新增收编标志 `./gewu.command <alias> put --scope <S> --type <T> --ingest-from 50-workbench/my-note.md [--keep-draft] [--set ...]`：在排他锁内读取草稿文件（校验路径位于当前实例 `unmanaged_dirs` 或只读投递区 `00-dropzone` 围墙内），剥离或合并已有头部字段、分配正式编号、执行正式卡片全部字段/双链/排版校验；从 `unmanaged_dirs` 收编时原子落盘后自动清理原草稿文件（除非传 `--keep-draft`），从只读投递区 `00-dropzone` 收编时只读保留投递原件并自动按原始字节归档至 `sidecar_slots.origin_file` 及校验 `source_sha256`。

### 3.4 受控局部片段原子替换（`put --replace-span`）

- **解决场景**：`GewuAtlas` 将正文中 `==@书签==` 替换为 `==[[SLP-xxxx|alias]]==`，无需盒外脚本直改正式文件。
- **CLI 与 `--batch` 接口**：
  - 在 `put --batch -` 中支持同一事务跨卡原子联动：
    ```json
    [
      {"alias": "$slp1", "type": "slip", "title": "零知识证明释义", "topic": "2612-密码学", "body": "# 零知识证明释义\n\n..."},
      {"id": "SRC-c812ab34", "expected_sha": "9f86d081884c7d65", "replace_span": {"old": "==@零知识证明==", "new": "==[[$slp1|零知识证明]]==", "occurrence": 1}}
    ]
    ```
  - 微内核在内存批处理中先分配 `$slp1` 的正式文件名 stem 并展开 `new` 中的 `$slp1` 占位符，校验 `expected_sha` 一致且目标 `old` 片段精确命中（未命中报 `E_SPAN_NOT_FOUND`，未指定 `occurrence` 且命中多处报 `E_AMBIGUOUS_SPAN`），替换后重算 `body_sha256` 并一次性原子落盘。

### 3.5 包级 / 课题级多轴正交状态（`status --package <ID>` 增强）

- 对任何 `role: "package"` 对象（如 `GewuProduct` 的 `SPEC`、`GewuAtlas` 的交付报告 `ART`），`./gewu.command <alias> status --scope <S> --package <PKG_ID>` 原生返回：
  - `closure_card_counts`：当前包因果闭包内各类型卡片数；
  - `gates`：按当前包上游因果闭包隔离计算的各门禁 `PASS / PENDING` 状态；
  - `lifecycle_axes`：`{"gates": "current|pending", "freeze": "unfrozen|current|stale", "sidecars": "complete|missing", "member_progress": {"total": N, "terminal": M}}`；
  - `missing_sidecars`：包内成员尚未挂载的必填伴生槽位清单；
  - `unscoped_active_ids`：同作用域内不属于当前包闭包的并行在途草稿 ID 列表（软导航提示，不阻塞本包过门）。

## 4. 开放式无状态技能包体系（`packs/` + 域内 `skills/`）

### 4.1 工作区拓扑与清单规格

```text
Workspace/
├── gewu / gewu.command / gewu.cmd        # 统一网关（_SKIP_SCAN_DIRS 排除 GewuSpace/ 与 packs/）
├── GewuSpace/                            # 空间控制面（tools/gewu_pkg 支持 _bundled_packs 验签解包与升级）
├── packs/                                # 开放共享无状态技能包（单份维护，多域共用）
│   ├── fmt-convert/                      #   PACK.yaml + SKILL.md + scripts/{fmt_convert.py, ...}
│   ├── url-harvest/                      #   PACK.yaml + SKILL.md + scripts/{web_harvest.py, ...}
│   ├── source-slice/                     #   PACK.yaml + SKILL.md + scripts/{slice_build.py, ...}
│   ├── graph-search/                     #   PACK.yaml + SKILL.md + scripts/{graph_search.py, ...}
│   └── bundle-export/                    #   PACK.yaml + SKILL.md + scripts/{bundle_export.py}
├── GewuForge/
│   └── substrate/
│       ├── kernel/                       #   封存纯标准库微内核（~4,850 行）
│       ├── tool-catalog/                 #   通用运维底座（workbench / volume_git / usecase_store / cockpit_stage / diag_drive / md_style / mermaid_lint / obsidian_sync / tool_sdk）
│       └── pack-catalog/                 #   母机官方共享技能包母本（同步至根 packs/）
├── GewuProduct/                          # 声明 uses_packs: [fmt-convert, source-slice, bundle-export]
└── GewuAtlas/                            # 声明 uses_packs: [fmt-convert, url-harvest, source-slice, graph-search, bundle-export]
```

每个共享包目录包含 `PACK.yaml`：
```yaml
pack_id: "fmt-convert"
version: "1.0.0"
io_mode: "workbench_transform"   # read_only | workbench_transform | export_only
python_packages: ["pymupdf>=1.24.0"]
entrypoints:
  convert: "scripts/fmt_convert.py"
```

### 4.2 独立域 `.zip` 离线分发与 `gewu_pkg` 自包含协同

- **零符号链接原则**：业务域目录 `<Domain>/` 内部不建指向 `../packs/` 的符号链接（保持 `_assert_no_symlinks_in_tree` 净室校验 100% 通过）。
- **打包自包含**：执行 `./gewu.command forge publish --target <Domain>` 生成独立域发行包 `<Domain>-vX.zip` 时，母机自动按 `DOMAIN.md` 的 `uses_packs` 将对应共享包打入压缩包内 `_bundled_packs/<pack-id>/`，并计入 `RELEASE-MANIFEST.json` 16 位哈希锁。
- **部署自动配齐**：目标工作区执行 `./gewu.command pkg online | update <Domain>-vX.zip` 时，`GewuSpace/tools/gewu_pkg` 验签后将 `_bundled_packs/<pack-id>/` 安装或按版本升级至目标工作区根 `packs/<pack-id>/`（并把 `PACK.yaml` 声明的 `python_packages` 合入虚拟环境依赖检查），同时在 `.agents/skills/` 注册技能入口。即使目标生产空间不部署 `GewuForge` 母机，独立 `.zip` 包依然 100% 离线可运行。

### 4.3 新业务扩展新技能与 `forge promote-pack` 晋升闭环

1. **单域孵化**（零母机改动）：新业务域（如 `GewuMed` 或 `GewuData`）需要全新技能时，直接在 `<Domain>/skills/<skill-name>/` 下编写 `SKILL.md` 与 `scripts/<op>.py`（或调用宿主 MCP 工具），只要遵守「输入只读 → 草稿写 `workbench` → 调 `put (--attach)` 入账」即可直接通过 `forge trial` 与 `publish`。
2. **一键晋升共享**：当其他业务域也需要该技能时，运行：
   ```sh
   ./gewu.command forge promote-pack --from GewuMed --skill dicom-extract --pack-id dicom-extract
   ```
   母机自动执行 `tool_linter` 无状态沙箱校验、生成 `PACK.yaml` 与 16 位哈希清单、迁入 `GewuForge/substrate/pack-catalog/dicom-extract/` 与工作区 `packs/dicom-extract/`，并将原域切换为 `uses_packs: [..., "dicom-extract"]`。

## 5. `GewuForge/workshop/` 造域铁律与检查器规格

### 5.1 `workshop/tool_linter.py` 静态 AST 铁律升级

| 检查维度 | 静态拦截规则 | 违规错误码 |
| :--- | :--- | :--- |
| **正式卷禁直写** | 扫描全部盒外脚本（`packs/`、`tools/`、`skills/*/scripts/`）：凡包含写文件调用（`write_text`、`write_bytes`、`open(..., "w/a/+")`、`os.replace`、`shutil.copy/move`、`unlink`），禁止出现指向 `00-index`、`10..80-*` 业务分区或 `90-system/{state,fixtures,assets,decisions,reports,archives,attachments}` 的路径字面量或无围墙拼接；写目标仅限 `workbench`（`90-system/tmp/wb-*`）与 `60-exports/` | `E_DIRECT_VOLUME_WRITE_FORBIDDEN` |
| **探针纯只读** | `hooks/*.py` 保持零文件写属性、零 `subprocess`、零网络模块 | `E_HOOK_WRITE_FORBIDDEN` |
| **禁止手搓内核解析器** | 提供标准只读 `tool-catalog/tool_sdk.py`（封装 `resolve_scope_root`、`resolve_workbench_dir`、`resolve_exports_dir`、`query_ro`、`redact_paths`）；拦截业务脚本私自硬编码 `.runtime/volumes-config.json` | `E_RAW_VOLUME_RESOLVE` |
| **双档配额红线** | 读取 `DOMAIN.md` `domain_tier`（缺省 `declarative`）：`declarative` 档要求域私有脚本（扣除 `tool-catalog`）须为 `0` 个 `tools/scripts` + `<= 2` 个 `hooks/*.py`；`assisted` 档要求域私有脚本总数 `<= 6` 个且总有效代码行 `<= 800` 行（过渡期 `legacy_budget` 已在 Phase 4 永久废止，违规声明直接报 `E_LEGACY_BUDGET_RETIRED`） | `E_DOMAIN_TIER_BUDGET_EXCEEDED` |

### 5.2 `forge trial` 运行期「影子写盘零容忍」动态沙箱审计

在 `GewuForge/workshop/engine.py` 的 `_execute_sandbox_certification` 与诊断试车循环中新增文件快照比对器：
- 在沙盘试车每一步执行盒外脚本前后，记录 `trial_data/<Scope>/` 下除 `90-system/tmp/`、`90-system/logs/`、`60-exports/` 以外所有文件的 `(rel_path, sha16)` 快照；
- 若脚本运行期间正式卷文件集合发生任何未在微内核 `devlog.jsonl` 登记对应网关事务的增删改，立即中止试车并抛出 `E_SHADOW_STORAGE_WRITE`，指出违规脚本与被私写的文件路径。

## 6. `GewuProduct` 全量 24 个自定义脚本逐一瘦身映射表（实装收口）

瘦身后 `GewuProduct` 声明 `domain_tier: "assisted"`、`uses_packs: ["fmt-convert", "source-slice", "bundle-export"]` 并配备 `schema/rules.star`，原型主题体系升级为 9 节 `DESIGN.md` 声明式视觉规范（连同 `theme_scaffold.py` 一并退役），自定义脚本从 `24` 个（`2,975` 有效行）降至 **`4` 个**（`2` 个无状态草稿探针 + `2` 个只读门禁 Hook，合计 **`516` 有效行**，下降 `83%`）：

| 序号 | 现有自定义脚本 | 有效行 | 处置动作 | 目标归宿与运行机制变化 |
| :---: | :--- | :---: | :---: | :--- |
| 1 | `tools/fmt_convert.py` | 136 | **迁入共享包** | 归入 `packs/fmt-convert`，仅向 `workbench` 输出干净 `.md` 与提取配图 |
| 2 | `tools/fmt_figures.py` | 115 | **迁入共享包** | 归入 `packs/fmt-convert`（提取配图清单到 `workbench`，图解走 `put` 标准建卡/小节） |
| 3 | `tools/md_blocks.py` | 126 | **迁入共享包** | 作为 `packs/fmt-convert` 内部纯函数模块 |
| 4 | `tools/intake_dropzone.py` | 130 | **迁入共享包 + 内核** | 转换由 `packs/fmt-convert` 输出至 `workbench`，入账与 `brief_key` 幂等复用走微内核 `put --ingest-from / --attach` |
| 5 | `tools/source_ops.py` | 114 | **内核替代退役** | 外部微调与换版直接走微内核 `put` 快照核验、`derived_from` 与 `trash --mode offline` |
| 6 | `tools/slice_engine.py` | 123 | **迁入共享包** | 归入 `packs/source-slice`：在 `workbench` 生成 `slices.json` 后经 `put --attach slices_index=...` 入账，并提供只读 `toc / read` |
| 7 | `tools/slice_planner.py` | 125 | **迁入共享包** | 作为 `packs/source-slice` 内部标题树切分模块 |
| 8 | `tools/slice_render.py` | 121 | **迁入共享包** | 作为 `packs/source-slice` 内部摘要与目录渲染模块 |
| 9 | `tools/slice_search.py` | 120 | **迁入共享包** | 合并入 `packs/source-slice` 只读检索与**未引用切片段落覆盖率软导航** `coverage` |
| 10 | `tools/slice_tags.py` | 139 | **彻底退役** | 废除 `window/submit/tags-state.json` 状态机，卡片直填 `source_citations` 由微内核硬核验 |
| 11 | `tools/obsidian_tags.py` | 107 | **彻底退役** | 随逐句打标状态机一并退役 |
| 12 | `tools/slice_tag_views.py` | 145 | **彻底退役** | 废除 `EVD-*.md` 中间投递层与 `bind` 双链重写（存量 `EVD-*.md` 仅做静态只读兼容） |
| 13 | `tools/spec_ops.py` | 134 | **内核替代退役** | 由微内核增强版 `./gewu.command product status --package <SPEC>` 原生输出多轴进度 |
| 14 | `tools/report_store.py` | 104 | **归口退役** | Bug 与需求反馈直接走工作区标准 `GewuTicket`（`MSG / PROC` 工单），不再维护域内私有工单 |
| 15 | `tools/product_guard.py` | 96 | **母本替代退役** | 由 `substrate/tool-catalog/tool_sdk.py` + 微内核 `put` 围墙统一接管 |
| 16 | `tools/dev_bundle.py` | 131 | **迁入共享包** | 归入 `packs/bundle-export`（只读冻结 `manifest.json`，自动过滤 `hidden_from_export: true` 槽位，输出至 `60-exports/`） |
| 17 | `tools/export_doc.py` | 116 | **迁入共享包** | 归入 `packs/bundle-export` 多视角离线规格书导出（单向写 `60-exports/`） |
| 18 | `tools/tour_build.py` | 143 | **合并简化或导出** | 改为纯只读读取原型槽位，单向编译导览 HTML 至派生区 `60-exports/tours/`（与 `proto_replay` 合为一体或保留为只读导出算子） |
| 19 | `tools/theme_scaffold.py` | 118 | **声明式替代退役** | 原型主题升级为 9 节 `DESIGN.md` 规范（内置 `templates/design-md/*.md` 或经 `put --attach design_md=...` 挂载外部设计规范），由 `SPEC.theme_id` 声明绑定 |
| 20 | `tools/fixture_check.py` | 145 | **保留**（改无状态） | **域私有脚本 #1**：在 `workbench` 校验双套样例反例与去重，或盲测比对输出回执草稿至 `workbench`，经 `put --attach` 入账（结构断言由 `card.sidecars` + `rules.star` 原生校验） |
| 21 | `tools/proto_replay.py` | 100 | **保留**（合并 runner） | **域私有脚本 #2**：合并 `proto_runner` 核心逻辑，在 `workbench` 跑离线 CSP 双视口无头浏览器/静态 DOM 校验，通过后由 `put --attach` 落盘 |
| 22 | `tools/proto_runner.py` | 132 | **合并退役** | 核心离线 CSP 回放与静态 DOM 检查逻辑已并入 `proto_replay.py` |
| 23 | `hooks/check_proto_dom.py` | 138 | **保留**（只读 Hook） | **域私有脚本 #3**：`G7` 只读快照探针，校验 DOM 锚点、离线 CSP 与 `entry_html` 槽位哈希 |
| 24 | `hooks/check_acceptance_receipt.py` | 100 | **保留**（只读 Hook） | **域私有脚本 #4**：`REQ *->completed` 与 `G8` 只读快照探针，核验 `acceptance_receipt` 槽位真伪与版次一致性 |

## 7. `GewuAtlas` 全量 24 个自定义脚本逐一瘦身映射表

瘦身后 `GewuAtlas` 直接晋升为**纯声明式域**（`domain_tier: "declarative"`），声明 `uses_packs: ["fmt-convert", "url-harvest", "source-slice", "graph-search", "bundle-export"]`、开启 `unmanaged_dirs: ["10-journal", "50-workbench"]` 并将 `artifact`（`ART`）设为 `role: "package"`——域私有写盘脚本降至 `0` 个，仅保留 `2` 个只读门禁 `hooks/*.py`（从 `24` 个 / `2,999` 行降至 `2` 个 / `~220` 行，下降 `92%`）：

| 序号 | 现有自定义脚本 | 有效行 | 处置动作 | 目标归宿与运行机制变化 |
| :---: | :--- | :---: | :---: | :--- |
| 1–4 | `fmt_convert` / `fmt_pdf` / `fmt_figures` / `md_blocks` | ~500 | **迁入共享包** | 统一归入 `packs/fmt-convert`（含 PDF 几何重排与 SVG 配图草稿生成至 `workbench`，经 `put --attach` 入账） |
| 5–7 | `url_ingest` / `url_ingest_helper` / `web_harvest` | ~420 | **迁入共享包** | 统一归入 `packs/url-harvest`（SSRF 防护网页下载、四态分类与波次断点续采全部在 `workbench` 内完成，经 `put` 入账） |
| 8–10 | `slice_engine` / `slice_planner` / `slice_render` | ~365 | **迁入共享包** | 与 `GewuProduct` 共用同一份 `packs/source-slice`，消除双域重复切片代码 |
| 11–12 | `intake_dropzone` / `source_ops` | ~250 | **内核 + 共享包替代** | 投递区与课题通道扫描转译后经 `put --ingest-from / --attach` 入账，换版走微内核标准 `derived_from` 与 `superseded` |
| 13–14 | `qa_search` / `qa_helper` | ~280 | **迁入共享包** | 本身零写盘，直接晋升为共享只读包 `packs/graph-search`（BM25 + 双链权威加权 + 多跳图谱扩展检索） |
| 15 | `export_report.py` | ~120 | **迁入共享包** | 归入 `packs/bundle-export` 的报告 A4 HTML/MD 导出模式（单向写 `60-exports/`） |
| 16 | `slip_ops.py` | ~130 | **内核替代退役** | 书签扫描走 `graph-search grep`；解答建卡与原文回写直接走微内核 `put --batch`（`$slp1` + `replace_span` 原子事务） |
| 17 | `workbench_ops.py` | ~145 | **内核替代退役** | `50-workbench` 由 `unmanaged_dirs` 原生豁免、经 `put --ingest-from` 收编；`ART` 设为 `role: "package"` 按课题独立过门，彻底无需 `standby` 篡改 `gates.json`；长任务 `PROC` 协同由 Agent 按 `SKILL.md` 直调 `GewuTicket` |
| 18–19 | `vfs_ops` / `vfs_helper` | ~270 | **内核替代退役** | 微内核 `put` 改名双链自愈与 `trash --mode offline / restore`（`_inactive/` 冷冻隔离）原生覆盖，不再维护旁路 `97-attic` VFS |
| 20 | `patrol_ops.py` | ~130 | **内核替代退役** | 微内核 `status / gate` 原生覆盖 YAML 白名单与断链/冷链检查（`unmanaged_dirs` 自动豁免） |
| 21 | `moc_weaver.py` | ~120 | **合并入 `graph-search`** | 其本质是只读统计未入网孤立 `ATM` 卡与主题聚类建议（软导航），作为只读子命令 `graph-search unlinked` 提供，成文后走 `put` 写 `MOC` |
| 22 | `hooks/check_source_hygiene.py` | ~90 | **内核替代退役** | 由微内核 `sidecar_slots`（`slices_index` 存在与 16 位哈希一致性）直接原生保障 |
| 23 | `hooks/check_card_style.py` | ~115 | **保留**（只读 Hook） | **域只读探针 #1**：核验 `Atlas` 自然短语双链别名格式、`ATM` 禁直引 `SRC` 原文等认识论规范 |
| 24 | `hooks/check_report_citations.py` | ~105 | **保留**（只读 Hook） | **域只读探针 #2**：`G4` 只读核验 `ART-` 交付报告引文完整性与去官僚套话约束 |

## 8. 五阶段实装收官与 `SYS` 工单闭环台账

> [!NOTE]
> 五阶段全部遵循外层代码仓 `GewuTicket` `SYS` 工单治理纪律完成独立提交，全量发布级回归 `./gewu.command forge test --scenario release --parallel 4` **`32/32 PASS`**。

| 阶段 | 工单号与状态 | 提交哈希 | 实装交付闭环摘要 |
| :--- | :---: | :---: | :--- |
| **Phase 1**：微内核 5 项原语与 `tool_sdk` | `SYS-c80ef8e3`（`done`） | `53d90a9` | 落地 `sidecar_slots` + `put --attach`、`source_citations` 局部 `STALE`、`unmanaged_dirs` + `put --ingest-from`、`put --replace-span`、`status --package` 多轴状态与只读 `tool_sdk.py`（`28/28 PASS`） |
| **Phase 2**：共享无状态包与造域沙箱铁律 | `SYS-c8d9440e`（`done`） | `3b383a2` | 上线 `packs/{fmt-convert,url-harvest,source-slice,graph-search,bundle-export}`、`_bundled_packs/` 自包含打包、`forge promote-pack`、`tool_linter` 双档配额/禁直写 AST 校验与 `forge trial` `E_SHADOW_STORAGE_WRITE` 动态监控（`29/29 PASS`） |
| **Phase 3**：`GewuProduct` 瘦身与 `DESIGN.md` 主题 | `SYS-c8fff9bd`（`done`） | `cb3f36f` | `GewuProduct` 切换至 `domain_tier: "assisted"`（退役 20 个旧脚本，仅留 4 个无状态探针 / `516` 有效行），上线 9 节 `DESIGN.md` 主题体系与 `card.sidecars` JSON 投影，兼容历史 `EVD-*.md` 只读检索（`30/30 PASS`） |
| **Phase 4**：`GewuAtlas` 纯声明式归核 | `SYS-c8437155`（`done`） | `b2ef7ce` | `GewuAtlas` 切换至 `domain_tier: "declarative"`（挂载全部 5 套共享包，退役 22 个脚本，0 私有工具 + 2 个只读探针 / `227` 有效行，`ART` 启用 `role: "package"` 按包闭包隔离）；从 `tool_linter.py` 与 `schema.py` 永久移除 `legacy_budget`（`31/31 PASS`） |
| **Phase 5**：微内核进程内 `starlark_lite` 引擎 | `SYS-c838b713`（`done`） | `04432ea` | 在 `kernel/expr.py` 扩展零 `exec/eval`、零 I/O、无环纯函数 `def` 与确定性计步器的 `starlark_lite`（`schema/rules.star`）引擎，支持约定式自动绑定与 YAML `{rule: ...}` 显式调用，并在 `GewuProduct`、`GewuAtlas` 与 `product-design` 母本实装（`32/32 PASS`，详见 [kernel-09](kernel-09-starlark-lite-rules-engine.md)） |
