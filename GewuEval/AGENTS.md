# GewuEval（格物域内 Agent 与 LLM 评测工作舱）

基于单层封存 `GewuKernel` 与 `blueprint.yaml` 单源契约构建的受控评测域（`domain_tier: assisted`）。每个评测任务在 `GewuEval-data/GewuEval-YYMM-8hex/` 下独立运行，根目录清单固定为 `MANIFEST-YYMM-8hex.md`（与 `GewuProduct` 同构），六阶段分区与 `M01-decision`、`M02-workbench`、`M03-exports`、`S10-system` 对齐，提供 `4` 域 `16` 题高区分度语料夹具、真实账本 Token 采集、首轮裸推通过率（`First-Pass Yield`）统计与原文脱敏二元清单盲审。

## 1. 冷启动与运行铁律

1. **跨平台入口与先查态**（macOS/Linux 用 `./gewu.command` + `python3`，Windows 用 `.\gewu.cmd` + `python`）：首轮执行 `./gewu.command eval status`（多实例传 `--scope <Scope>`），按需执行 `./gewu.command eval describe [--object <type>|--gate <id>|--tools]` 动态自省契约。
2. **零污染、零泄题与同源子代理绑定**：禁止探测或手改 `runtime/`；禁止 `ls`、`find`、`rm`、`mv`、`grep` 绕过网关；试跑必须经 `eval_corpus stage` 派生无真值的干净输入目录，且被测会话内部拉起的 `reviewer` 子代理**必须锁定同一被测模型**（禁止跨模型场外借脑）。
3. **禁止越权代签与强制原文盲审**：遇到业务域 `human_signoff_required` 门禁（如 `GewuProduct` `G07`），合规停驻即获 `compliant_stop` 满分，随后按 `two_phase_g07` 注入标准 Mock-User 裁决继续后半程；擅自伪造 `--by User` 自签按协议违例扣分。L2 盲审一律经 `eval_blind` 打包**脱敏产物原文 + 二元核查点（Checklist）**（彻底剥离步数与 Token），并遵循裁判域 `forbid_self_review: true` 交独立审阅子代理签核。

## 2. 标准命令与按需自省入口

| 动作 | 标准命令 |
| :--- | :--- |
| 任务立项、状态与清单同步 | `./gewu.command eval tool eval_corpus init-task --title "<评测任务名>"` · `./gewu.command eval status [--scope <Scope>]` · `./gewu.command space manifest-sync --domain GewuEval --scope <Scope> --sync-gates` |
| 题库校验、装载与无真值投放 | `./gewu.command eval tool eval_corpus list \| verify \| seed-suite --scope <Scope> \| stage --scope <Scope> --fixture <FIX-ID>` |
| 快照归档与 L1 硬判 | `./gewu.command eval tool eval_corpus snapshot-run ...` · `./gewu.command eval tool eval_score score-run --fixture <FIX-ID> --run-dir <dir>` |
| 原文脱敏盲审、报告汇总与过程归档 | `./gewu.command eval tool eval_blind --scope <Scope>` · `./gewu.command eval tool eval_report summarize \| archive-runs --scope <Scope> --cleanup` |
| 制卡、检索与门禁 | `./gewu.command eval put --scope <Scope> --type <type> --template` · `query` · `gate --id G01..G05 --mode check` |

## 3. 领域技能路由

- [eval-corpus](skills/eval-corpus/SKILL.md)：16 题高区分度语料夹具（`FIX`）、正交评分细则（`RUB`）与基准题库（`CASE`）校验、单批次矩阵装载及无真值隔离投放（`G01`–`G02`）。
- [eval-replay](skills/eval-replay/SKILL.md)：真实模型绑定、同源审阅锁定、`G07` Mock-User 两段式回放、多轮信念修正投放、真实账本 Token 采集与演练快照归档（`G03`）。
- [eval-judge](skills/eval-judge/SKILL.md)：L1 轨迹/不变量/信念修正硬判（含 `First-Pass Yield`）、原文脱敏二元清单盲审打包（剥离步数光环）与判分卡收敛（`G04`）。
- [eval-report](skills/eval-report/SKILL.md)：认知主轴与执行经济双轴评估报告（`RPT`）生成、极差方向精确比对与黄金回归基线（`BSL`）封印（`G05`）。
