#!/usr/bin/env python3
"""Declarative gateway/identity dispatch tables, flag parser, model-family & hidden-slot guards."""
from __future__ import annotations

import posixpath
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

VALID_MODES: Tuple[str, ...] = ("enforce", "remind", "auto")
DEFAULT_MODE = "auto"
DEFAULT_FALLBACK_ACTOR = "Agent"
VALID_ROLES: Tuple[str, ...] = ("main", "reviewer", "worker", "planner")
VALID_ACL_MODES: Tuple[str, ...] = ("off", "isolate", "strict")
VALID_HUMAN_CONTROL_LEVELS: Tuple[str, ...] = ("delegated", "human_only")
DEFAULT_HUMAN_CONTROL_LEVEL = "delegated"
VALID_PERMS: Tuple[str, ...] = ("rw", "ro", "none")
HUMAN_ACTORS = frozenset({"user", "admin", "superadmin", "human"})

MODE_RANK: Dict[str, int] = {"auto": 0, "remind": 1, "enforce": 2}
ACL_RANK: Dict[str, int] = {"off": 0, "isolate": 1, "strict": 2}
HUMAN_CONTROL_RANK: Dict[str, int] = {"delegated": 0, "human_only": 1}
ROLE_RANK: Dict[str, int] = {"planner": 0, "reviewer": 1, "worker": 2, "main": 3}
PERM_STRICTNESS: Dict[str, int] = {"none": 3, "ro": 2, "rw": 1}

MODE_DESCRIPTIONS: Dict[str, str] = {
    "enforce": "强制校验：未签到或未传有效 --actor 时拦截写操作（返回 GUARD: PARAM_FIX 选择题），只读命令附带签到提醒",
    "remind": "只提醒：放行全部命令，未签到时默认以 Agent 入账并在返回 JSON 附加 identity_notice 提醒",
    "auto": "系统填写：静默放行，未传 --actor 且未签到时默认由系统填写 Agent",
}
ACL_MODE_DESCRIPTIONS: Dict[str, str] = {
    "off": "未启用卷级隔离（按网关身份模式通行）",
    "isolate": "实例隔离：普通 Agent 可新建与读写自身绑定 scope，跨实例与母机卷 GewuForge 默认只读（ro），reviewer 仅允许只读与盲审回填",
    "strict": "白名单授权：除超级管理员外，所有写操作均须匹配显式 acl grant 写授权",
}
HUMAN_CONTROL_DESCRIPTIONS: Dict[str, str] = {
    "delegated": "人类显式授权代执行（默认）：未初始化超管口令且 ACL=off 时，Agent 接受人类显式指令后可代为执行人类受控操作（如 --actor/--by User、签批、发布），并记入 admin-audit.jsonl 的 delegated_by 审计轨迹",
    "human_only": "必须由人类亲自执行：禁止已识别 Agent 会话借 --actor/--by User/Admin 代执行人类受控操作，须由人类在本地非 Agent 终端亲自执行或经 admin elevate 提权",
}

_CLIENT_SPECS: Tuple[Tuple[int, str, str, Tuple[str, ...], Tuple[str, ...]], ...] = (
    (1, "opencode", "OpenCode", (), ("OPENCODE", "OPENCODE_SESSION_ID")),
    (2, "claude-code", "Claude Code", ("claude",), ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_SESSION_ID")),
    (3, "codex", "OpenAI Codex", ("openai-codex",), ("CODEX_CI", "CODEX_THREAD_ID")),
    (4, "cursor", "Cursor", (), ("CURSOR_AGENT", "CURSOR_TRACE_ID")),
    (5, "antigravity", "Antigravity", ("agy",), ("ANTIGRAVITY_SESSION_ID", "ANTIGRAVITY_AGENT")),
    (6, "windsurf", "Windsurf", ("codeium",), ("WINDSURF_SESSION_ID", "WINDSURF_AGENT")),
    (7, "trae", "Trae / MarsCode（字节跳动）", ("marscode", "doubao"), ("TRAE_SESSION_ID", "TRAE_AGENT")),
    (8, "cline", "Cline / Roo Code", ("roo-code", "roo", "kilo-code", "kilo"), ("CLINE_TASK_ID", "ROO_CODE_TASK_ID")),
    (9, "gemini-cli", "Gemini CLI", ("gemini",), ("GEMINI_CLI_SESSION_ID", "GEMINI_CLI")),
    (10, "copilot", "GitHub Copilot", ("github-copilot", "gh-copilot", "vscode-copilot"), ("COPILOT_AGENT_SESSION_ID", "GH_COPILOT_AGENT")),
    (11, "aider", "Aider / OpenHands", ("openhands", "continue", "goose"), ("AIDER_SESSION_ID", "OPENHANDS_SESSION_ID")),
    (12, "qoder", "Qoder / 通义灵码（阿里）", ("lingma", "tongyi", "tongyi-lingma"), ("QODER_SESSION_ID", "QODER_AGENT", "LINGMA_SESSION_ID")),
    (13, "qwen-code", "Qwen Code（阿里千问 CLI）", ("qwen", "qwen-cli"), ("QWEN_CODE_SESSION_ID", "QWEN_CODE_AGENT")),
    (14, "codebuddy", "CodeBuddy（腾讯代码助手）", ("tencent-codebuddy", "cloudstudio"), ("CODEBUDDY_SESSION_ID", "CODEBUDDY_AGENT")),
    (15, "comate", "Baidu Comate（百度文心快码）", ("baidu-comate", "wenxin", "zulu"), ("COMATE_SESSION_ID", "COMATE_AGENT")),
    (16, "kimi", "Kimi Code / Kimi CLI（月之暗面）", ("kimi-cli", "kimi-code", "moonshot"), ("KIMI_CLI_SESSION_ID", "KIMI_CODE_SESSION_ID", "KIMI_AGENT")),
    (17, "deepseek", "DeepSeek CLI / Harness（深度求索）", ("deepseek-cli", "deepseek-coder", "deepseek-harness", "dsh"), ("DEEPSEEK_CLI_SESSION_ID", "DEEPSEEK_HARNESS_SESSION_ID", "DEEPSEEK_AGENT")),
    (18, "codegeex", "CodeGeeX / AutoGLM（智谱）", ("autoglm", "glm-code", "glm", "zhipu"), ("CODEGEEX_SESSION_ID", "AUTOGLM_SESSION_ID")),
    (19, "codearts", "CodeArts Snap（华为研发助手）", ("codearts-snap", "huawei", "pangu"), ("CODEARTS_SESSION_ID", "CODEARTS_AGENT")),
    (20, "catpaw", "CatPaw（美团 AI IDE）", ("meituan-catpaw", "noface"), ("CATPAW_SESSION_ID", "CATPAW_AGENT")),
    (21, "iflycode", "iFlyCode（科大讯飞星火代码助手）", ("spark-code", "xinghuo"), ("IFLYCODE_SESSION_ID", "IFLYCODE_AGENT")),
    (22, "custom", "自定义客户端（配合 --custom-client <名称>）", (), ()),
)
CLIENT_CHOICES: Tuple[Dict[str, Any], ...] = tuple(
    {"num": n, "id": cid, "label": lbl, **({"aliases": list(als)} if als else {})}
    for n, cid, lbl, als, _ in _CLIENT_SPECS
)
CLIENT_BY_ID: Dict[str, Dict[str, Any]] = {c["id"]: c for c in CLIENT_CHOICES}
CLIENT_BY_NUM: Dict[str, Dict[str, Any]] = {str(c["num"]): c for c in CLIENT_CHOICES}
CLIENT_ALIASES: Dict[str, str] = {al: cid for _, cid, _, als, _ in _CLIENT_SPECS for al in als}
CLIENT_RANGE_HINT = f"<1-{len(CLIENT_CHOICES)}|client>"

CODENAME_POOL: Tuple[str, ...] = (
    "Nova", "Atlas", "Orion", "Lyra", "Cyrus", "Iris", "Milo", "Clara",
    "Felix", "Nora", "Theo", "Maya", "Leo", "Vera", "Hugo", "Luna",
    "Owen", "Zara", "Ezra", "Ada", "Eli", "Cora", "Jude", "Elena",
    "Soren", "Freya", "Rowan", "Chloe", "Miles", "Hazel", "Silas", "Ruby",
    "Arthur", "Naomi", "Jasper", "Aria", "Victor", "Stella", "Oscar", "Ivy",
)

SESSION_ENV_VARS: Tuple[Tuple[str, str], ...] = (
    ("OPENCODE_SESSION_ID", "opencode"), ("CLAUDE_SESSION_ID", "claude-code"), ("CODEX_THREAD_ID", "codex"),
    ("CURSOR_TRACE_ID", "cursor"), ("ANTIGRAVITY_SESSION_ID", "antigravity"), ("WINDSURF_SESSION_ID", "windsurf"),
    ("TRAE_SESSION_ID", "trae"), ("CLINE_TASK_ID", "cline"), ("ROO_CODE_TASK_ID", "cline"),
    ("GEMINI_CLI_SESSION_ID", "gemini-cli"), ("COPILOT_AGENT_SESSION_ID", "copilot"), ("AIDER_SESSION_ID", "aider"),
    ("OPENHANDS_SESSION_ID", "aider"), ("QODER_SESSION_ID", "qoder"), ("LINGMA_SESSION_ID", "qoder"),
    ("QWEN_CODE_SESSION_ID", "qwen-code"), ("CODEBUDDY_SESSION_ID", "codebuddy"), ("COMATE_SESSION_ID", "comate"),
    ("KIMI_CLI_SESSION_ID", "kimi"), ("KIMI_CODE_SESSION_ID", "kimi"), ("DEEPSEEK_CLI_SESSION_ID", "deepseek"), ("DEEPSEEK_HARNESS_SESSION_ID", "deepseek"),
    ("CODEGEEX_SESSION_ID", "codegeex"), ("AUTOGLM_SESSION_ID", "codegeex"), ("CODEARTS_SESSION_ID", "codearts"),
    ("CATPAW_SESSION_ID", "catpaw"), ("IFLYCODE_SESSION_ID", "iflycode"), ("OPENCLAW_SESSION_ID", "custom"), ("GEWU_SESSION_ID", "custom"),
)

STRIP_ENV_EXACT = frozenset({
    "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONUSERBASE", "PYTHONINSPECT", "PYTHONWARNINGS",
    "LD_PRELOAD", "LD_LIBRARY_PATH", "GEWU_CARTRIDGE_PATH", "GEWU_ADMIN_DISPATCH_NONCE", "GEWU_VOLUME_MAP",
    "GEWU_ACTOR_ROLE", "GEWU_LINEAGE_HAS_WRITER",
})
NON_SHADOWABLE_ALIASES = frozenset({
    "forge", "audit", "space", "pkg", "pack", "peer", "volumes", "whoami", "checkin", "admin", "acl", "identity-mode",
    "mcp", "web", "list-domains", "peer-call", "status", "put", "query", "search", "trash", "gate",
    "ops", "capabilities", "describe", "tool", "compile", "check", "migrate", "benchmark", "help",
})
SKIP_SCAN_DIRS = frozenset({
    "GewuSpace", "GewuWeb", "GewuTrack", "wstools", "ObPack", "volumes", "packages", "packs",
    "vendor", "instances", "build", "dist", "logs", "backups", "deploy",
})

READONLY_OPS_MODES = frozenset({"list-scopes", "verify-firmware", "verify-chain", "validate-commit", "shadow-diff"})
STREAMING_OPS_MODES = frozenset({"cockpit", "serve-socket"})
WORKSHOP_MUTATING_CMDS = frozenset({"companion", "draft", "trial", "certify", "optimize", "publish", "upgrade-substrate", "promote-pack"})
READONLY_TOOL_NAMES = frozenset({"mermaid_lint", "sys_git_verify", "tool_sdk"})
READONLY_TOOL_SUBCMDS = frozenset({"list", "show", "status", "plan", "check", "list-templates", "render-config", "match", "tags", "check-canvas"})

KNOWN_BOOL_FLAGS = frozenset({
    "--template", "--touch-fresh", "--keep-draft", "--stale-only", "--with-graph", "--focused",
    "--compact", "--domain-wide", "--clear", "--admin-override", "--pack-only",
    "--diagnose", "--run-trial", "--run-certify", "--overwrite", "--overwrite-content", "--sync-catalog-tools",
    "--keep-domain-skill", "--signoff", "--accepted", "--evolve", "--allow-pending",
    "--prepare-questions", "--from-online", "--reset-data", "--purge-trial-data", "--all", "--allow-shadow",
    "--self", "--space", "--require-sealed", "--dev-unsealed",
    "--adopt-online", "--use-release", "--check-drift",
    "--no-report", "--strict", "--force", "--include-archived", "--subagent", "--partial", "--include-drafts", "--include-source",
    "--list", "--check", "--fix", "--write", "--allow-dirty", "--with-zones", "--restore", "--allow-step",
    "--fast", "--dry-run", "--all-domains", "--rules", "--tools", "--views", "--actions",
    "--include-admin-audit", "--include-devlog", "--init", "--validate", "--drop-unknown",
    "--quick", "--full", "--json", "--live-llm",
    "--probe-help", "--lock", "--preserve-ids", "--allow-boundary-shift",
    "--include-obsolete", "--include-candidates", "--no-expand", "--verbose",
    "--outline", "--list-workbench", "--force-new", "--sync-gates", "--no-peer",
    "--async", "--list-models", "--list-engines",
    "--strict-release", "--sync-preset",
    "-h", "--help",
})
SPACE_VALUE_FLAGS = frozenset({
    "--name", "--space-id", "--default-mount-mode", "--spill-ttl-hours",
    "--identity-mode", "--require-badge", "--acl-mode", "--require-sealed",
    "--human-control-level", "--domain", "--scope", "--title", "--short-title", "--summary", "--tags", "--tag",
    "--max-cards", "--max-lines", "--max-egress-bytes", "--tier3-roles", "--by", "--admin-token",
    "--port", "--lines",
    "--engine", "--model", "--thinking", "--permission", "--session-id", "--parent-session",
    "--prompt", "--spawn-source", "--max-depth",
})

_MODEL_FAMILY_RULES: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("anthropic", ("claude", "sonnet", "opus", "haiku", "anthropic")),
    ("openai", ("gpt-", "gpt4", "gpt5", "o1-", "o1_", "o3-", "o3_", "o4-", "codex", "chatgpt", "openai")),
    ("google", ("gemini", "gemma", "palm", "google")),
    ("deepseek", ("deepseek",)),
    ("qwen", ("qwen", "qwq", "tongyi", "lingma")),
    ("moonshot", ("kimi", "moonshot")),
    ("zhipu", ("glm", "chatglm", "autoglm", "codegeex", "zhipu")),
    ("bytedance", ("doubao", "seed-", "skylark")),
    ("baidu", ("ernie", "wenxin")),
    ("meta", ("llama",)),
    ("mistral", ("mistral", "mixtral", "codestral")),
    ("xai", ("grok",)),
    ("minimax", ("minimax", "abab")),
    ("hunyuan", ("hunyuan",)),
    ("baichuan", ("baichuan",)),
    ("internlm", ("internlm",)),
    ("step", ("step-", "step_", "step1", "step2", "step3", "stepfun")),
    ("yi", ("yi-", "yi_", "yi1", "yi2", "yi3", "lingyi")),
)
_CLIENT_DEFAULT_FAMILY: Dict[str, str] = {
    "claude-code": "anthropic",
    "codex": "openai",
    "gemini-cli": "google",
    "deepseek": "deepseek",
    "qwen-code": "qwen",
    "qoder": "qwen",
    "kimi": "moonshot",
    "codegeex": "zhipu",
    "comate": "baidu",
}


def detect_host_hint(env: Mapping[str, str]) -> str:
    ai_agent = str(env.get("AI_AGENT") or "").strip().lower()
    if ai_agent in CLIENT_ALIASES:
        ai_agent = CLIENT_ALIASES[ai_agent]
    if ai_agent in CLIENT_BY_ID and ai_agent != "custom":
        return ai_agent
    for _, cid, _, _, env_keys in _CLIENT_SPECS:
        if any(env.get(k) for k in env_keys):
            return cid
    return ""


def infer_model_family(model: str, client: str = "") -> str:
    raw = str(model or "").strip().lower()
    if raw:
        leaf = raw.strip("/").rsplit("/", 1)[-1].strip() or raw
        if leaf in ("o1", "o3", "o4"):
            return "openai"
        if leaf in ("yi", "step"):
            return leaf
        for fam, needles in _MODEL_FAMILY_RULES:
            if any(nd in leaf for nd in needles):
                return fam
        head = re.split(r"[^a-z0-9]+", leaf)[0]
        return f"other:{head}" if head else "unknown"
    c_fam = _CLIENT_DEFAULT_FAMILY.get(str(client or "").strip().lower(), "")
    return c_fam or "unknown"


def compare_model_families(author_family: str, reviewer_family: str) -> str:
    af = str(author_family or "").strip().lower()
    rf = str(reviewer_family or "").strip().lower()
    if not af or not rf or af == "unknown" or rf == "unknown":
        return "unknown"
    return "same_family" if af == rf else "cross_family"


_TRIAL_VAL_FLAGS = frozenset({"--note", "--summary", "--answer", "--rollback", "--to", "--segment", "--paths", "--checkpoints"})
_KNOWN_VALUE_FLAGS = frozenset({
    "--actor", "--by", "--scope", "--target", "--title", "--trace", "--mount-mode", "--package",
    "--badge", "--admin-token", "--mode", "--output", "-o", "--report-out", "--level", "--max-entries",
    "--set", "--id", "--type", "--status", "--expected-sha", "--body", "--body-file", "--batch",
    "--payload", "--q", "--limit", "--usecase", "--domain", "--object", "--gate", "--subdir",
    "--sop", "--alias", "--append-body", "--replace-span", "--replace-section", "--section-content",
    "--attach", "--where", "--lines", "--resolve-question", "--until", "--shadow-dir", "--rehearsal",
    "--socket", "--from", "--partition", "--profile", "--kind", "--sandbox", "--suite", "--model",
    "--client", "--live-models", "--live-timeout", "--eval-mode", "--workbench", "--spec", "--html",
    "--observed", "--development", "--acceptance", "--source", "--tag", "--message", "--finish",
    "--ticket", "--repo", "--domain-dir", "--project", "--project-id", "--topic", "--query", "--ids",
    "--slice", "--urls", "--name", "--file", "--patch", "--bucket", "--item-id", "--parent-actor",
    "--scope-allowlist", "--role", "--resume", "--custom-client",
    *_TRIAL_VAL_FLAGS,
})
_SECURITY_SENSITIVE_FLAGS = frozenset({
    "--scope", "--actor", "--by", "--mount-mode", "--package", "--badge", "--admin-token", "--mode",
})


def extract_cli_flags(rest: Sequence[str], bool_flags: frozenset[str] = KNOWN_BOOL_FLAGS) -> Tuple[Dict[str, Any], List[str]]:
    out: Dict[str, Any] = {
        "actor": None, "by": None, "badge": "", "admin_token": "", "admin_override": False,
        "scope": None, "package": None, "project_id": None, "target": None, "sandbox": None, "space": False,
        "title": None, "trace": None, "mount_mode": None, "mode": "", "first_pos": "", "second_pos": "",
        "list_only": False, "check_only": False, "has_tool_write_flag": False, "help": False,
        "template": False, "domain_wide": False, "clear": False, "no_report": False,
        "check_drift": False, "force": False, "has_level_or_max": False, "has_trace_mut": False,
        "has_human_pre_review": False, "has_trial_write_hint": False, "has_output": False,
        "invalid_bool_flag": None,
    }
    bool_map = {
        "-h": "help", "--help": "help", "--template": "template", "--domain-wide": "domain_wide",
        "--admin-override": "admin_override", "--clear": "clear", "--no-report": "no_report",
        "--check-drift": "check_drift", "--force": "force", "--space": "space", "--list": "list_only",
        "--check": "check_only", "--dry-run": "check_only",
    }
    val_direct = {
        "--actor": "actor", "--by": "by", "--scope": "scope", "--package": "package",
        "--target": "target", "--sandbox": "sandbox", "--title": "title", "--trace": "trace", "--mount-mode": "mount_mode",
    }
    cleaned_rest: List[str] = []
    i = 0
    while i < len(rest):
        tok = str(rest[i])
        if tok == "--":
            cleaned_rest.extend(str(x) for x in rest[i:])
            break
        eq = ("=" in tok and tok.startswith("--"))
        fname, ival = (tok.split("=", 1)[0], tok.split("=", 1)[1]) if eq else (tok, "")
        if fname in bool_flags:
            if not eq:
                bval = True
            else:
                bv = ival.strip().lower()
                if bv in ("true", "1", "yes", "on"):
                    bval = True
                elif bv in ("false", "0", "no", "off"):
                    bval = False
                else:
                    bval = False
                    out["invalid_bool_flag"] = (fname, ival)
            if fname in bool_map:
                out[bool_map[fname]] = bval
            elif fname in ("--fix", "--write") and bval:
                out["has_tool_write_flag"] = True
            elif fname in ("--all", "--reset-data", "--purge-trial-data", "--diagnose") and bval:
                out["has_trial_write_hint"] = True
            cleaned_rest.append(tok)
            i += 1
            continue
        if tok.startswith("--") or tok == "-o":
            nxt_s = str(rest[i + 1]) if (not eq and i + 1 < len(rest)) else ""
            nxt_k = nxt_s.split("=", 1)[0] if ("=" in nxt_s and nxt_s.startswith("--")) else nxt_s
            if not eq and fname not in _KNOWN_VALUE_FLAGS and nxt_k in _SECURITY_SENSITIVE_FLAGS:
                cleaned_rest.append(tok)
                i += 1
                continue
            k, v = (fname, ival) if eq else (tok, nxt_s)
            has_val = eq or (i + 1 < len(rest))
            if k in ("--badge", "--admin-token") and has_val:
                out["badge" if k == "--badge" else "admin_token"] = v
                i += 1 if eq else 2
                continue
            if has_val:
                if k in val_direct:
                    out[val_direct[k]] = v
                elif k == "--mode":
                    out["mode"] = v.strip().lower()
                elif k in ("--output", "-o", "--report-out"):
                    out["has_output"] = bool(v.strip())
                elif k in ("--level", "--max-entries"):
                    out["has_level_or_max"] = True
                elif k in _TRIAL_VAL_FLAGS:
                    out["has_trial_write_hint"] = True
                elif k == "--set" and "=" in v:
                    sk, sv = v.split("=", 1)
                    sk_s, sv_s = sk.strip(), sv.strip()
                    if sk_s == "pre_review_status" and sv_s in ("approved", "rejected"):
                        out["has_human_pre_review"] = True
                    elif sk_s == "project_id":
                        pv = sv_s.strip("\"'")
                        if pv:
                            out["project_id"] = pv
            if eq or i + 1 >= len(rest):
                cleaned_rest.append(tok)
                i += 1
            else:
                cleaned_rest.extend([tok, str(rest[i + 1])])
                i += 2
            continue
        if not tok.startswith("-"):
            if not out["first_pos"]:
                out["first_pos"] = tok.strip().lower()
            elif not out["second_pos"]:
                out["second_pos"] = tok.strip().lower()
        cleaned_rest.append(tok)
        i += 1
    out["has_trace_mut"] = bool(out["has_level_or_max"] or out["clear"])
    return out, cleaned_rest


def rewrite_scope_in_argv(rest: Sequence[str], normalized_scope: str, bool_flags: frozenset[str] = KNOWN_BOOL_FLAGS) -> List[str]:
    out: List[str] = []
    i = 0
    while i < len(rest):
        tok = str(rest[i])
        if tok == "--":
            out.extend(str(x) for x in rest[i:])
            break
        fname = tok.split("=", 1)[0] if ("=" in tok and tok.startswith("--")) else tok
        if fname in bool_flags:
            out.append(tok)
            i += 1
        elif tok == "--scope" and i + 1 < len(rest):
            out.extend(["--scope", normalized_scope])
            i += 2
        elif tok.startswith("--scope="):
            out.append(f"--scope={normalized_scope}")
            i += 1
        elif tok.startswith("--") and "=" not in tok and i + 1 < len(rest):
            nxt_s = str(rest[i + 1])
            if tok not in _KNOWN_VALUE_FLAGS and nxt_s.startswith("-") and nxt_s != "-":
                out.append(tok)
                i += 1
            else:
                out.extend([tok, nxt_s])
                i += 2
        else:
            out.append(tok)
            i += 1
    return out


rewrite_scope_arg = rewrite_scope_in_argv


def classify_command(raw_cmd: str, flags: Mapping[str, Any], env: Mapping[str, str], *, default_mm: str = "rw") -> Tuple[bool, bool]:
    _ = (env, default_mm)
    cmd = str(raw_cmd or "").strip().lower()
    if flags.get("help") or cmd in ("capabilities", "describe", "check", "help", "-h", "--help", "test"):
        return False, (cmd == "test")
    if cmd in ("compile", "sync-substrate", "migrate"):
        return (not bool(flags.get("check_only"))), False
    if cmd == "tool":
        if flags.get("list_only") or not flags.get("first_pos"):
            return False, False
        tnm = str(flags.get("first_pos") or "").strip().lower().removesuffix(".py")
        tsub = str(flags.get("second_pos") or "").strip().lower()
        if tnm == "fixture_check":
            return not (tsub == "check" and not flags.get("has_output")), False
        if tnm in READONLY_TOOL_NAMES or (tnm == "md_style" and not flags.get("has_tool_write_flag")) or tsub in READONLY_TOOL_SUBCMDS:
            return False, False
        return True, (tnm == "cockpit_stage" and tsub == "serve")
    if cmd == "companion":
        return (str(flags.get("mode") or flags.get("first_pos") or "status").strip().lower() != "status"), False
    if cmd == "trial":
        t_sub = str(flags.get("mode") or flags.get("first_pos") or "").strip().lower()
        if t_sub == "status" or (not t_sub and not flags.get("target") and not flags.get("has_trial_write_hint")):
            return False, False
        return True, False
    if cmd in ("audit", "run"):
        return (not bool(flags.get("no_report"))), False
    if cmd in ("trace-export", "benchmark"):
        return bool(flags.get("has_output")), False
    if cmd == "publish" and bool(flags.get("check_drift")):
        return False, False
    if cmd in WORKSHOP_MUTATING_CMDS:
        return True, False
    if cmd == "ops" and str(flags.get("mode") or "") == "serve-socket":
        return True, True
    if cmd in ("status", "query", "search") or (cmd == "put" and bool(flags.get("template"))):
        return False, False
    if cmd == "gate" and str(flags.get("mode") or "check") in ("check", "review-pack"):
        return False, False
    if cmd == "ops":
        om = str(flags.get("mode") or "")
        if om in STREAMING_OPS_MODES:
            return True, True
        if om in READONLY_OPS_MODES:
            return False, False
        if om == "debug-trace":
            return bool(flags.get("has_trace_mut")), False
        return True, False
    return True, False


_HIDDEN_SLOT_INLINE_RE = re.compile(
    r'path\s*:\s*["\']([^"\']+)["\'][^\r\n{}]*hidden_from_export\s*:\s*true'
    r'|hidden_from_export\s*:\s*true[^\r\n{}]*path\s*:\s*["\']([^"\']+)["\']'
)


def collect_hidden_slot_patterns(dom_dir: Path) -> List[Tuple[str, re.Pattern[str]]]:
    out: List[Tuple[str, re.Pattern[str]]] = []
    seen: set[str] = set()
    for rel in ("schema/meta.yaml", "blueprint.yaml"):
        fp = dom_dir / rel
        if not fp.is_file() or fp.is_symlink():
            continue
        try:
            txt = fp.read_text("utf-8", errors="ignore")
        except OSError:
            continue
        for m in _HIDDEN_SLOT_INLINE_RE.finditer(txt):
            raw_p = (m.group(1) or m.group(2) or "").strip().strip("/")
            if raw_p and raw_p not in seen:
                seen.add(raw_p)
        lines = txt.splitlines()
        cur_path = ""
        cur_indent = -1
        for ln in lines:
            st = ln.strip()
            if not st or st.startswith("#"):
                continue
            ind = len(ln) - len(ln.lstrip(" "))
            if cur_indent >= 0 and ind <= cur_indent and not st.startswith(("path:", "hidden_from_export:")):
                cur_path, cur_indent = "", -1
            mp = re.match(r'^path\s*:\s*["\']?([^"\'#]+)["\']?\s*$', st)
            if mp:
                cur_path, cur_indent = mp.group(1).strip().strip("/"), ind
            elif cur_path and re.match(r"^hidden_from_export\s*:\s*true\b", st):
                if cur_path not in seen:
                    seen.add(cur_path)
    for pat_s in sorted(seen):
        esc = re.escape(pat_s)
        rx_s = re.sub(
            r"\\\{([A-Za-z0-9_]+)\\\}",
            lambda m: r"(?:[^/\\\s\"']+/)*[^/\\\s\"']+" if m.group(1) in ("card_dir", "partition") else r"[^/\\\s\"']+",
            esc,
        )
        out.append((pat_s, re.compile(r"(?:^|[/\\:])" + rx_s + r"(?:$|[/\\\s\"'])")))
    return out


def check_hidden_slot_access(
    dom_dir: Path,
    *,
    actor: str,
    actor_role: str,
    raw_cmd: str,
    args: Sequence[str],
    is_super_admin: bool = False,
    lineage_has_writer: bool = False,
) -> Optional[Tuple[str, str]]:
    act_cf = str(actor or "").strip().casefold()
    role_cf = str(actor_role or "main").strip().lower()
    if is_super_admin or act_cf in HUMAN_ACTORS or act_cf == "qa-verifier" or (role_cf == "reviewer" and not lineage_has_writer):
        return None
    if raw_cmd == "gate" and any(t in ("check", "--mode=check") for t in args):
        return None
    pats = collect_hidden_slot_patterns(dom_dir)
    if not pats:
        return None
    for tok in args:
        raw_s = str(tok or "")
        cands = [raw_s]
        if any(ch in raw_s for ch in ("=", '"', "'", ",")):
            cands.extend(p for p in re.split(r'[=\s"\',]+', raw_s) if p)
        for cand in cands:
            if "/" in cand or "\\" in cand:
                norm_p = posixpath.normpath(cand.replace("\\", "/").lstrip("/"))
                probe = "/" + norm_p
            else:
                probe = "/" + cand
            for pat_s, rx in pats:
                if rx.search(probe):
                    return (
                        "E_HIDDEN_SLOT_READ_FORBIDDEN",
                        f"写手/规划及写手派生角色 '{role_cf}'（代号 '{actor or 'Agent'}'）禁止直接读取或引用隐藏验收槽位（hidden_from_export: true，契约模板 '{pat_s}'）",
                    )
    return None
