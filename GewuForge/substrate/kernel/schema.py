"""Pure generic v3 contract loader & static linter: DOMAIN.md + schema/*.yaml + optional rules.star."""
from __future__ import annotations

import ast
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from . import COMPAT_SCHEMA_VERSIONS, KERNEL_SCHEMA_VERSION
from .codec import COMMON_TRACE_ORDER, KERNEL_MANAGED_ORDER, AttrDict, CodecError, parse_card_markdown
from .expr import ExprError, StarProgram, compile_and_check_expr, compile_and_check_starlark

MAX_LAYOUT_LINES = 120
MAX_META_LINES = 340
MAX_LIFECYCLE_LINES = 140
MAX_GATES_LINES = 160
MAX_VIEWS_LINES = 140
MAX_RUBRIC_LINES = 40
MAX_SKILL_LINES = 50
MAX_RULE_LINES = 120
MAX_AGENTS_BYTES = 12000

_ALLOWED_LAYOUT_DOC_KEYS = frozenset({
    "id_mode", "scope_mode", "scope_id_mode", "scope_prefix", "default_scope", "default_scope_status",
    "strict_root_clean", "require_expected_sha_on_question", "system_dir", "cold_dir", "system_subdirs",
    "snapshot_ignore_dirs", "decision_archive", "scope_protection", "scan_skip_dirs", "archive_policy",
    "root_files", "init_dirs", "zones", "partitions", "log_level", "trace_max_entries",
})
_ALLOWED_ZONE_KEYS = frozenset({"kind", "subdirs", "on_ingest", "report_in_status", "empty_hint", "nonempty_hint", "path_glob"})
_SUPPORTED_ZONE_KINDS = frozenset({"staging", "unmanaged", "output", "projection", "external_mount"})
_ALLOWED_ARCHIVE_POLICY_KEYS = frozenset({
    "archive_after_days", "purge_after_days", "hold_field_values",
    "source_bucket", "target_bucket", "receipts_key", "legacy_receipts_key",
})
_ALLOWED_DECISION_ARCHIVE_KEYS = frozenset({"subdir", "prefix", "doc_type", "title_suffix"})
_ALLOWED_SCOPE_PROTECTION_KEYS = frozenset({"lock_files_glob", "lock_target_on_files", "protected_statuses", "protected_positive_int_fields"})
_ALLOWED_VIEW_SIBLING_KEYS = frozenset({"volume_suffix", "report_key", "projection_dir", "system_dir"})
_ALLOWED_VIEWS_DOC_KEYS = frozenset({"bases", "root_index"})
_ALLOWED_META_DOC_KEYS = frozenset({"strict_fields", "governance", "objects"})
_ALLOWED_LIFECYCLE_DOC_KEYS = frozenset({"objects"})
_ALLOWED_OBJ_KEYS = frozenset({
    "prefix", "partition", "dir", "role", "addressing", "id_mode", "id_prefix_field",
    "idempotency_ignore_fields", "forbidden_initial_statuses", "settled_statuses", "body_template", "statuses",
    "required", "required_fields", "optional", "optional_fields", "allow_empty", "transient_fields",
    "managed_fields", "admin_gated_values", "fingerprint_ignore_fields", "path_wikilink_prefixes",
    "index_columns", "index_view_name", "before_put_rule", "trash_forbidden_statuses",
    "trash_forbidden_error", "trash_protected_field_values", "delete_allowed_statuses", "types", "enums",
    "defaults", "upstream_types", "allow_delete", "immutable_body", "append_only_statuses",
    "append_section", "immutable_fields", "lifecycle_protection", "permanent_retirement",
    "require_mermaid", "allow_mermaid_exempt", "unique_anchors", "path_template", "when_path_templates",
    "cold_path_template", "when_cold_path_templates", "status_buckets", "init_subdirs", "scan_dirs",
    "artifact_paths", "attachments", "subitem_index", "package_policy", "prefer_subitem_links",
    "citation_field", "transitions", "transition_guards", "invariants", "description",
})
_ALLOWED_ATTACHMENT_KEYS = frozenset({
    "path", "when_paths", "kind", "format", "allowed_exts", "sanitize", "max_bytes", "max_file_bytes",
    "sha_field", "path_field", "name_field", "set_fields", "consume_source", "ingest_attach",
    "hidden_from_export", "allow_on_frozen", "required", "verify_on_gate", "json_index_file", "search_zone",
})
_SUPPORTED_ATTACHMENT_KINDS = frozenset({"file", "dir"})
_SUPPORTED_ATTACHMENT_FORMATS = frozenset({"raw", "text", "json", "markdown"})
_SUPPORTED_ATTACHMENT_SANITIZE = frozenset({"none", "utf8", "media"})
_ALLOWED_SUBITEM_INDEX_KEYS = frozenset({"slot", "index_file", "items_key", "id_key", "sha_key", "text_key", "title_key", "summary_key", "search_zone", "target_stem_template"})
_ALLOWED_PACKAGE_POLICY_KEYS = frozenset({"member_fields", "freeze_rules"})
_ALLOWED_FREEZE_RULE_KEYS = frozenset({"types", "lock", "transition_to"})
_OBJ_LIST_STR_KEYS = (
    "required", "required_fields", "optional", "optional_fields", "allow_empty", "transient_fields",
    "managed_fields", "fingerprint_ignore_fields", "idempotency_ignore_fields", "forbidden_initial_statuses",
    "path_wikilink_prefixes", "trash_forbidden_statuses", "delete_allowed_statuses", "settled_statuses", "statuses",
    "upstream_types", "append_only_statuses", "immutable_fields", "init_subdirs", "scan_dirs", "artifact_paths",
)
_SUPPORTED_FIELD_TYPES = frozenset({"str", "int", "float", "bool", "list[str]", "non_empty_list[str]"})
_OBJ_DICT_KEYS = ("enums", "types", "defaults", "status_buckets", "attachments", "subitem_index", "package_policy",
    "transitions", "transition_guards", "admin_gated_values", "index_columns", "trash_protected_field_values")
_OBJ_BOOL_KEYS = ("allow_delete", "immutable_body", "permanent_retirement",
    "require_mermaid", "allow_mermaid_exempt", "unique_anchors", "prefer_subitem_links")
_OBJ_STR_KEYS = (
    "prefix", "partition", "dir", "role", "addressing", "id_mode", "id_prefix_field", "body_template",
    "append_section", "lifecycle_protection", "path_template", "cold_path_template", "citation_field",
    "index_view_name", "before_put_rule", "trash_forbidden_error", "description",
)
_SUPPORTED_AUTONOMY_LEVELS = frozenset({"A1", "A2", "A3", "A4"})
_SUPPORTED_GATE_ENFORCEMENTS = frozenset({"enforce", "warn_only"})
_ALLOWED_GATES_DOC_KEYS = frozenset({
    "autonomy_level", "default_authority", "enable_carried_pass", "max_rounds_before_escalate",
    "forbid_self_review", "allow_degraded_self_review", "require_verdict_note", "require_reviewer_ref", "gates",
})
_REV_BOOL_KEYS = ("enable_carried_pass", "forbid_self_review", "allow_degraded_self_review", "require_verdict_note", "require_reviewer_ref")
_ALLOWED_GATE_KEYS = frozenset({
    "id", "name", "description", "gate_scope", "enforcement", "depends_on", "required_objects", "target_types",
    "inherit_pass_from", "status_in", "covered_by", "enforce_upstream_freshness", "question_policy",
    "human_signoff_required", "freeze_on_signoff", "review_mode", "forbid_self_review",
    "require_verdict_note", "require_reviewer_ref", "rubric", "hooks", "asserts", "conditional_checks",
})
_GATE_BOOL_KEYS = ("enforce_upstream_freshness", "human_signoff_required",
    "freeze_on_signoff", "forbid_self_review", "require_verdict_note", "require_reviewer_ref")
_GATE_LIST_STR_KEYS = ("depends_on", "required_objects", "target_types", "inherit_pass_from")
_GATE_STR_KEYS = ("name", "description", "gate_scope", "enforcement", "question_policy", "review_mode", "rubric")
_ALLOWED_COND_KEYS = frozenset({"when", "required_objects", "rubric", "hooks", "asserts"})
_CORE_SCHEMA_FILES = frozenset({"layout.yaml", "meta.yaml", "lifecycle.yaml", "gates.yaml", "views.yaml"})


def _is_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_ne_str(val: Any) -> bool:
    return isinstance(val, str) and bool(val.strip())


def _strip_dot_slash(raw: str) -> str:
    text = raw.strip()
    while text.startswith("./"):
        text = text[2:]
    return text


class SchemaLintError(ValueError):
    """Structured contract schema parse/lint error."""

    def __init__(self, code: str, message: str, *, details: Optional[List[str]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or []


@dataclass
class LintReport:
    ok: bool
    domain_id: str
    cli_alias: str
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    metrics: Dict[str, Any] = field(default_factory=dict)
    gate_order: List[str] = field(default_factory=list)


def _strip_comment(line: str) -> str:
    in_s = False
    in_d = False
    esc = False
    for idx, ch in enumerate(line):
        if esc:
            esc = False
            continue
        if ch == "\\" and in_d:
            esc = True
            continue
        if ch == "'" and not in_d:
            in_s = not in_s
        elif ch == '"' and not in_s:
            in_d = not in_d
        elif ch == "#" and not in_s and not in_d and (idx == 0 or line[idx - 1].isspace()):
            return line[:idx].rstrip()
    return line.rstrip()


def _split_kv(text: str, lno: int) -> Tuple[str, str]:
    in_s = False
    in_d = False
    esc = False
    dep_b = 0
    dep_m = 0
    for idx, ch in enumerate(text):
        if esc:
            esc = False
            continue
        if ch == "\\" and in_d:
            esc = True
            continue
        if ch == "'" and not in_d:
            in_s = not in_s
        elif ch == '"' and not in_s:
            in_d = not in_d
        elif not in_s and not in_d:
            if ch == "[":
                dep_b += 1
            elif ch == "]":
                dep_b -= 1
            elif ch == "{":
                dep_m += 1
            elif ch == "}":
                dep_m -= 1
            elif ch == ":" and dep_b == 0 and dep_m == 0 and (idx + 1 == len(text) or text[idx + 1].isspace()):
                key = text[:idx].strip()
                if len(key) >= 2 and key[0] == key[-1] and key[0] in ('"', "'"):
                    key = key[1:-1]
                return key, text[idx + 1 :].strip()
    raise SchemaLintError("E_YAML_SYNTAX", f"YAML 第 {lno} 行缺少 'key: value'：{text}")


def _split_flow_items(inner: str, lno: int) -> List[str]:
    out: List[str] = []
    cur: List[str] = []
    in_s = False
    in_d = False
    esc = False
    dep_b = 0
    dep_m = 0
    for ch in inner:
        if esc:
            cur.append(ch)
            esc = False
            continue
        if ch == "\\" and in_d:
            cur.append(ch)
            esc = True
            continue
        if ch == "'" and not in_d:
            in_s = not in_s
            cur.append(ch)
        elif ch == '"' and not in_s:
            in_d = not in_d
            cur.append(ch)
        elif not in_s and not in_d:
            if ch == "[":
                dep_b += 1
                cur.append(ch)
            elif ch == "]":
                dep_b -= 1
                cur.append(ch)
            elif ch == "{":
                dep_m += 1
                cur.append(ch)
            elif ch == "}":
                dep_m -= 1
                cur.append(ch)
            elif ch == "," and dep_b == 0 and dep_m == 0:
                part = "".join(cur).strip()
                if part:
                    out.append(part)
                cur = []
            else:
                cur.append(ch)
        else:
            cur.append(ch)
    if in_s or in_d or dep_b != 0 or dep_m != 0:
        raise SchemaLintError("E_YAML_FLOW_MAP", f"第 {lno} 行内联集合括号或引号未闭合")
    tail = "".join(cur).strip()
    if tail:
        out.append(tail)
    return out


def _parse_scalar(raw: str, lno: int) -> Any:
    tok = raw.strip()
    if tok == "":
        return ""
    if tok.startswith("["):
        if not tok.endswith("]"):
            raise SchemaLintError("E_YAML_FLOW_MAP", f"第 {lno} 行内联方括号列表未闭合")
        inner = tok[1:-1].strip()
        return [_parse_scalar(p, lno) for p in _split_flow_items(inner, lno)] if inner else []
    if tok.startswith("{"):
        if not tok.endswith("}"):
            raise SchemaLintError("E_YAML_FLOW_MAP", f"第 {lno} 行内联花括号字典未闭合")
        inner = tok[1:-1].strip()
        if not inner:
            return {}
        mp: Dict[str, Any] = {}
        for item in _split_flow_items(inner, lno):
            k, vs = _split_kv(item, lno)
            if not k:
                raise SchemaLintError("E_YAML_SYNTAX", f"第 {lno} 行内联字典键名不能为空")
            if k in mp:
                raise SchemaLintError("E_YAML_DUPLICATE_KEY", f"YAML 第 {lno} 行存在重复键 '{k}'")
            mp[k] = _parse_scalar(vs, lno)
        return mp
    if tok.startswith('"'):
        if not (tok.endswith('"') and len(tok) >= 2):
            raise SchemaLintError("E_YAML_QUOTE", f"第 {lno} 行双引号未闭合")
        try:
            return json.loads(tok)
        except json.JSONDecodeError as exc:
            raise SchemaLintError("E_YAML_QUOTE", f"第 {lno} 行双引号转义非法") from exc
    if tok.startswith("'"):
        if not (tok.endswith("'") and len(tok) >= 2) or "'" in tok[1:-1].replace("''", ""):
            raise SchemaLintError("E_YAML_QUOTE", f"第 {lno} 行单引号未闭合或转义非法")
        return tok[1:-1].replace("''", "'")
    low = tok.lower()
    if low in ("true", "false"):
        return low == "true"
    if low in ("null", "~"):
        return None
    if re.fullmatch(r"-?(?:0|[1-9]\d*)", tok):
        return int(tok)
    if re.fullmatch(r"-?(?:0|[1-9]\d*)\.\d+", tok):
        return float(tok)
    return tok


def parse_yaml_text(text: str) -> Dict[str, Any]:
    """Parse a clean YAML subset (mappings, sequences, flow collections, scalars) without PyYAML."""
    if "\x00" in text:
        raise SchemaLintError("E_YAML_SYNTAX", "YAML 文件禁止包含 NUL 空字节")
    tokens: List[Tuple[int, int, str]] = []
    for lno, raw in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        cleaned = _strip_comment(raw)
        if not cleaned.strip() or cleaned.strip() == "---":
            continue
        ws_len = len(cleaned) - len(cleaned.lstrip(" \t"))
        if "\t" in cleaned[:ws_len]:
            raise SchemaLintError("E_YAML_TAB", f"第 {lno} 行禁止 Tab 缩进")
        tokens.append((lno, ws_len, cleaned.strip()))
    if not tokens:
        return {}

    def p_blk(i: int, min_ind: int) -> Tuple[Any, int]:
        if tokens[i][1] < min_ind:
            return {}, i
        if tokens[i][2].startswith("- ") or tokens[i][2] == "-":
            return p_lst(i, tokens[i][1])
        return p_map(i, tokens[i][1])

    def p_map(i: int, min_ind: int) -> Tuple[Dict[str, Any], int]:
        mp: Dict[str, Any] = {}
        while i < len(tokens):
            lno, ind, cnt = tokens[i]
            if ind < min_ind:
                break
            if ind > min_ind:
                raise SchemaLintError("E_YAML_INDENT", f"第 {lno} 行缩进异常")
            if cnt.startswith("- ") or cnt == "-":
                break
            k, vs = _split_kv(cnt, lno)
            i += 1
            if k in mp:
                raise SchemaLintError("E_YAML_DUPLICATE_KEY", f"YAML 第 {lno} 行存在重复键 '{k}'")
            has_child = i < len(tokens) and (
                tokens[i][1] > min_ind
                or (tokens[i][1] == min_ind and (tokens[i][2].startswith("- ") or tokens[i][2] == "-"))
            )
            if vs == "":
                mp[k], i = p_blk(i, tokens[i][1]) if has_child else ({}, i)
            else:
                mp[k] = _parse_scalar(vs, lno)
        return mp, i

    def p_lst(i: int, list_ind: int) -> Tuple[List[Any], int]:
        arr: List[Any] = []
        while i < len(tokens):
            lno, ind, cnt = tokens[i]
            if ind < list_ind:
                break
            if ind > list_ind:
                raise SchemaLintError("E_YAML_INDENT", f"第 {lno} 行列表缩进异常")
            if not (cnt.startswith("- ") or cnt == "-"):
                break
            after_dash = cnt[1:]
            key_col = ind + 1 + (len(after_dash) - len(after_dash.lstrip(" ")))
            rest = after_dash.strip() if cnt.startswith("- ") else ""
            i += 1
            if rest == "":
                if i < len(tokens) and tokens[i][1] > list_ind:
                    ch, i = p_blk(i, list_ind + 1)
                else:
                    ch = None
                arr.append(ch)
                continue
            is_kv = False
            if not rest.startswith(('"', "'", "[", "{")):
                try:
                    is_kv = bool(_split_kv(rest, lno)[0])
                except SchemaLintError:
                    is_kv = False
            if is_kv:
                k, v = _split_kv(rest, lno)
                d: Dict[str, Any] = {}
                if v == "":
                    if i < len(tokens) and tokens[i][1] > key_col:
                        d[k], i = p_blk(i, tokens[i][1])
                    elif i < len(tokens) and tokens[i][1] > list_ind and (tokens[i][2].startswith("- ") or tokens[i][2] == "-"):
                        d[k], i = p_blk(i, tokens[i][1])
                    else:
                        d[k] = {}
                else:
                    d[k] = _parse_scalar(v, lno)
                if i < len(tokens) and tokens[i][1] > list_ind:
                    extra, i = p_map(i, tokens[i][1])
                    dups = [ek for ek in extra if ek in d]
                    if dups:
                        raise SchemaLintError("E_YAML_DUPLICATE_KEY", f"YAML 第 {lno} 行列表对象存在重复键 '{dups[0]}'")
                    d.update(extra)
                arr.append(d)
            else:
                arr.append(_parse_scalar(rest, lno))
        return arr, i

    parsed, nxt = p_map(0, tokens[0][1])
    if nxt < len(tokens):
        raise SchemaLintError("E_YAML_TRAILING", f"第 {tokens[nxt][0]} 行存在未解析尾部内容")
    return parsed


def _to_attr(obj: Any) -> Any:
    if isinstance(obj, dict):
        return AttrDict({k: _to_attr(v) for k, v in obj.items()})
    if isinstance(obj, list):
        return [_to_attr(x) for x in obj]
    return obj


def topological_gate_order(gates: List[Dict[str, Any]], errors: List[str]) -> List[str]:
    """Compute deterministic topological gate order and detect cycles/missing predecessors."""
    gids: List[str] = []
    dmap: Dict[str, List[str]] = {}
    for g in gates:
        raw_id = g.get("id")
        gid = raw_id.strip() if isinstance(raw_id, str) else ""
        if not gid:
            errors.append("gates[] 存在缺少或非字符串 id 的门禁项")
            continue
        if gid in dmap:
            errors.append(f"重复的门禁编号：{gid}")
            continue
        raw_deps = g.get("depends_on")
        if raw_deps is not None and (not isinstance(raw_deps, list) or any(not _is_ne_str(d) for d in raw_deps)):
            errors.append(f"门禁 {gid} 字段 'depends_on' 须为非空字符串列表")
            deps_l = [d.strip() for d in raw_deps if isinstance(d, str) and d.strip()] if isinstance(raw_deps, list) else []
        else:
            deps_l = [d.strip() for d in (raw_deps or [])]
        gids.append(gid)
        dmap[gid] = deps_l

    for gid, deps in dmap.items():
        for dep in deps:
            if dep not in dmap:
                errors.append(f"门禁 {gid} depends_on 引用未声明门禁 '{dep}'")

    state = {g: 0 for g in gids}
    order: List[str] = []

    def dfs(node: str) -> None:
        state[node] = 1
        for dep in dmap.get(node, []):
            if dep in state:
                if state[dep] == 1:
                    errors.append(f"门禁依赖图存在环：{node} -> {dep}")
                    return
                if state[dep] == 0:
                    dfs(dep)
        state[node] = 2
        order.append(node)

    for gid in gids:
        if state[gid] == 0:
            dfs(gid)
    return order


def _obj_fields(sp: Dict[str, Any]) -> Set[str]:
    def _ls(k: str) -> Set[str]:
        return {str(x) for x in sp[k]} if isinstance(sp.get(k), list) else set()

    def _dk(k: str) -> Set[str]:
        return set(sp[k].keys()) if isinstance(sp.get(k), dict) else set()

    att_flds: Set[str] = set()
    if isinstance(sp.get("attachments"), dict):
        for sc in sp["attachments"].values():
            if not isinstance(sc, dict):
                continue
            for ak in ("sha_field", "path_field", "name_field"):
                if _is_ne_str(sc.get(ak)):
                    att_flds.add(str(sc[ak]).strip())
            if isinstance(sc.get("set_fields"), dict):
                for sfk in sc["set_fields"].keys():
                    if _is_ne_str(sfk) and str(sfk).strip() not in KERNEL_MANAGED_ORDER:
                        att_flds.add(str(sfk).strip())
    pkg_mfs: Set[str] = set()
    if isinstance(sp.get("package_policy"), dict) and isinstance(sp["package_policy"].get("member_fields"), list):
        pkg_mfs = {str(x).strip() for x in sp["package_policy"]["member_fields"] if _is_ne_str(x)}
    cf_set = {str(sp["citation_field"]).strip()} if _is_ne_str(sp.get("citation_field")) else set()
    return (
        set(KERNEL_MANAGED_ORDER)
        | set(COMMON_TRACE_ORDER)
        | {"body", "tables", "anchors", "attachments", "wikilink_targets", "upstream_card_ids"}
        | _ls("required")
        | _ls("required_fields")
        | _ls("optional")
        | _ls("optional_fields")
        | _ls("allow_empty")
        | _ls("transient_fields")
        | _ls("managed_fields")
        | _dk("enums")
        | _dk("types")
        | att_flds
        | pkg_mfs
        | cf_set
    )


def _is_safe_rel_glob(raw: str) -> bool:
    if not isinstance(raw, str):
        return False
    s = raw.strip()
    if not s or s.startswith(("/", "\\", "~")) or s.endswith("/") or ":" in s or "\\" in s or "\x00" in s:
        return False
    parts = s.split("/")
    return bool(parts) and all(p and p not in (".", "..") and not p.startswith(".") and not any(ord(c) < 32 for c in p) for p in parts)


def _is_safe_rel_path(raw: str) -> bool:
    if not isinstance(raw, str):
        return False
    s = raw.strip()
    if not s or s.startswith(("/", "\\", "~")) or s.endswith("/") or ":" in s or "\\" in s or "\x00" in s:
        return False
    parts = s.split("/")
    return bool(parts) and all(p and p not in (".", "..") and not p.startswith(".") and not any(ord(c) < 32 for c in p) for p in parts)


def _rel_paths_overlap(a: str, b: str) -> bool:
    pa, pb = tuple(a.split("/")), tuple(b.split("/"))
    n = min(len(pa), len(pb))
    return pa[:n] == pb[:n]


def _lint_expr_refs(
    tree: ast.AST,
    objects: Dict[str, Any],
    dicts_ns: Dict[str, Any],
    strict: bool,
    ctx_lbl: str,
    errors: List[str],
    *,
    card_ot: str = "",
    pkg_fields: Optional[Set[str]] = None,
) -> None:
    """Recursively lint cards/dicts/object-field references with proper comprehension variable scoping."""
    base_var_ot: Dict[str, str] = {"card": card_ot, "old": card_ot} if card_ot else {}

    def _visit(node: ast.AST, var_ot: Dict[str, str]) -> None:
        if isinstance(node, (ast.ListComp, ast.GeneratorExp)):
            scoped = dict(var_ot)
            for gen in node.generators:
                _visit(gen.iter, scoped)
                if (
                    isinstance(gen.target, ast.Name)
                    and isinstance(gen.iter, ast.Attribute)
                    and isinstance(gen.iter.value, ast.Name)
                    and gen.iter.value.id == "cards"
                    and gen.iter.attr in objects
                ):
                    scoped[gen.target.id] = gen.iter.attr
                elif isinstance(gen.target, ast.Name):
                    scoped.pop(gen.target.id, None)
                for cond in gen.ifs:
                    _visit(cond, scoped)
            _visit(node.elt, scoped)
            return

        if isinstance(node, ast.Attribute):
            if (isinstance(node.value, ast.Attribute) and isinstance(node.value.value, ast.Name) and node.value.value.id == "dicts"):
                dn, dk = node.value.attr, node.attr
                if dn not in dicts_ns:
                    errors.append(f"{ctx_lbl} 引用未声明词表 'dicts.{dn}'")
                elif isinstance(dicts_ns[dn], dict) and dk not in dicts_ns[dn]:
                    errors.append(f"{ctx_lbl} 引用词表 '{dn}' 未声明键 'dicts.{dn}.{dk}'")
                return
            if isinstance(node.value, ast.Name):
                base_name, attr_name = node.value.id, node.attr
                if base_name == "cards" and attr_name not in objects:
                    errors.append(f"{ctx_lbl} 引用未声明对象 'cards.{attr_name}'")
                elif base_name == "dicts" and attr_name not in dicts_ns:
                    errors.append(f"{ctx_lbl} 引用未声明词表 'dicts.{attr_name}'")
                elif (strict and base_name in var_ot and var_ot[base_name] in objects and attr_name not in _obj_fields(objects[var_ot[base_name]])):
                    errors.append(f"{ctx_lbl} 引用对象 '{var_ot[base_name]}' 未声明字段 '{base_name}.{attr_name}'")
                elif strict and base_name == "pkg" and pkg_fields is not None and attr_name not in pkg_fields:
                    errors.append(f"{ctx_lbl} 引用交付包未声明字段 'pkg.{attr_name}'")
                return

        for child in ast.iter_child_nodes(node):
            _visit(child, var_ot)

    _visit(tree, base_var_ot)


def _check_cov(sel: Any, objects: Dict[str, Any], errors: List[str], ctx: str) -> None:
    if not isinstance(sel, str) or not sel.strip():
        errors.append(f"{ctx} 选择器语法非法：{sel!r}")
        return
    match = re.fullmatch(r"([a-z][a-z0-9_]*)(?:\[status=([a-z0-9_|]+)\])?", sel.strip())
    if not match:
        errors.append(f"{ctx} 选择器语法非法：{sel!r}")
        return
    ot, sts = match.group(1), match.group(2)
    if ot not in objects:
        errors.append(f"{ctx} 引用未声明对象 '{ot}'")
        return
    if sts and isinstance(objects[ot].get("statuses"), list) and objects[ot]["statuses"]:
        decl = {str(s) for s in objects[ot]["statuses"]}
        for st in sts.split("|"):
            if st not in decl:
                errors.append(f"{ctx} 引用 '{ot}' 未声明状态 '{st}'")


def _assemble_v3(domain_dir: Path, errors: List[str], metrics: Dict[str, Any]) -> Dict[str, Any]:
    try:
        hdr, dbody, _ = parse_card_markdown((domain_dir / "DOMAIN.md").read_text("utf-8-sig"))
    except CodecError as exc:
        raise SchemaLintError(exc.code, f"DOMAIN.md 解析失败：{exc.message}") from exc
    if not dbody.strip():
        errors.append("DOMAIN.md 正文不能为空")
    for hk in (
        "schema_version", "domain_id", "cli_alias", "title", "workflow_topology",
        "governance", "default_authority", "domain_tier", "autonomy_level",
    ):
        if hk in hdr and not isinstance(hdr[hk], str):
            errors.append(f"DOMAIN.md 字段 '{hk}' 须为字符串")
    if "domain_tier" in hdr and isinstance(hdr["domain_tier"], str) and hdr["domain_tier"].strip() not in ("declarative", "assisted"):
        errors.append(f"DOMAIN.md 字段 'domain_tier' 取值非法：{hdr['domain_tier']!r}（可选：declarative | assisted）")
    if "autonomy_level" in hdr and isinstance(hdr["autonomy_level"], str) and hdr["autonomy_level"].strip() not in _SUPPORTED_AUTONOMY_LEVELS:
        errors.append(f"DOMAIN.md 字段 'autonomy_level' 取值非法：{hdr['autonomy_level']!r}（可选：A1 | A2 | A3 | A4）")
    if "uses_packs" in hdr and (not isinstance(hdr["uses_packs"], list) or any(not _is_ne_str(x) for x in hdr["uses_packs"])):
        errors.append("DOMAIN.md 字段 'uses_packs' 须为非空字符串列表")
    if "legacy_budget" in hdr:
        errors.append("DOMAIN.md 字段 'legacy_budget' 已废止")
    if "title" in hdr and isinstance(hdr["title"], str) and not hdr["title"].strip():
        errors.append("DOMAIN.md 字段 'title' 不能为空")
    if "workflow_topology" in hdr and isinstance(hdr["workflow_topology"], str) and not hdr["workflow_topology"].strip():
        errors.append("DOMAIN.md 字段 'workflow_topology' 不能为空")

    sdir = domain_dir / "schema"
    if not sdir.is_dir() or sdir.is_symlink():
        raise SchemaLintError("E_SCHEMA_DIR_MISSING", "缺少 schema/ 开放词典目录或含非法符号链接")

    def _rd(fn: str, cap: int, mk: str, req: bool = True) -> Dict[str, Any]:
        p = sdir / fn
        if p.is_symlink():
            errors.append(f"schema/{fn} 禁止使用符号链接")
            return {}
        if not p.is_file():
            if req:
                errors.append(f"缺少必选词典文件 schema/{fn}")
            return {}
        raw = p.read_text("utf-8-sig")
        lns = len(raw.replace("\r\n", "\n").splitlines())
        metrics[mk] = lns
        if lns > cap:
            errors.append(f"schema/{fn} 行数超限（{lns} > {cap}）")
        return parse_yaml_text(raw)

    lay = _rd("layout.yaml", MAX_LAYOUT_LINES, "layout_yaml_lines")
    meta = _rd("meta.yaml", MAX_META_LINES, "meta_yaml_lines")
    lc = _rd("lifecycle.yaml", MAX_LIFECYCLE_LINES, "lifecycle_yaml_lines", False)
    gdoc = _rd("gates.yaml", MAX_GATES_LINES, "gates_yaml_lines")
    vdoc = _rd("views.yaml", MAX_VIEWS_LINES, "views_yaml_lines", False)

    if set(lay.keys()) - _ALLOWED_LAYOUT_DOC_KEYS:
        errors.append(f"schema/layout.yaml 存在未知顶层键：{sorted(set(lay.keys()) - _ALLOWED_LAYOUT_DOC_KEYS)}")
    for sk in ("id_mode", "scope_mode", "scope_id_mode", "scope_prefix", "default_scope_status", "system_dir", "cold_dir", "log_level"):
        if sk in lay and not _is_ne_str(lay[sk]):
            errors.append(f"schema/layout.yaml {sk} 须为非空字符串")
    if "system_dir" not in lay or not _is_ne_str(lay.get("system_dir")):
        errors.append("schema/layout.yaml 缺少必选字段 system_dir")
    if "default_scope" in lay and not isinstance(lay["default_scope"], str):
        errors.append("schema/layout.yaml default_scope 须为字符串")
    if (
        "log_level" in lay
        and isinstance(lay["log_level"], str)
        and lay["log_level"].strip().lower() not in ("info", "debug", "warn", "warning", "error")
    ):
        errors.append(f"schema/layout.yaml log_level '{lay['log_level']}' 非法")
    for lbk in ("strict_root_clean", "require_expected_sha_on_question"):
        if lbk in lay and not isinstance(lay[lbk], bool):
            errors.append(f"schema/layout.yaml {lbk} 须为布尔值")
    if "trace_max_entries" in lay and (not _is_int(lay["trace_max_entries"]) or lay["trace_max_entries"] < 1):
        errors.append("schema/layout.yaml trace_max_entries 须为正整数")
    for lk in ("root_files", "init_dirs", "scan_skip_dirs", "system_subdirs", "snapshot_ignore_dirs"):
        if lk in lay and (not isinstance(lay[lk], list) or any(not _is_ne_str(x) for x in lay[lk])):
            errors.append(f"schema/layout.yaml {lk} 须为非空字符串列表")
    for ldk in ("archive_policy", "zones", "decision_archive", "scope_protection"):
        if ldk in lay and not isinstance(lay[ldk], dict):
            errors.append(f"schema/layout.yaml {ldk} 须为映射字典")
    if vdoc and (set(vdoc.keys()) - _ALLOWED_VIEWS_DOC_KEYS):
        errors.append(f"schema/views.yaml 存在未知顶层键：{sorted(set(vdoc.keys()) - _ALLOWED_VIEWS_DOC_KEYS)}")
    if "partitions" in lay and (
        not isinstance(lay["partitions"], dict)
        or any(not _is_ne_str(pk) or not _is_ne_str(pv) or not _is_safe_rel_path(pv) for pk, pv in lay["partitions"].items())
    ):
        errors.append("schema/layout.yaml partitions 须为安全相对路径映射字典")

    if set(meta.keys()) - _ALLOWED_META_DOC_KEYS:
        errors.append(f"schema/meta.yaml 存在未知顶层键：{sorted(set(meta.keys()) - _ALLOWED_META_DOC_KEYS)}")
    if "strict_fields" in meta and not isinstance(meta["strict_fields"], bool):
        errors.append("schema/meta.yaml strict_fields 须为布尔值")
    if "governance" in meta and not isinstance(meta["governance"], str):
        errors.append("schema/meta.yaml governance 须为字符串")
    if "objects" in meta and not isinstance(meta["objects"], dict):
        errors.append("schema/meta.yaml objects 须为映射字典")
    if lc and (set(lc.keys()) - _ALLOWED_LIFECYCLE_DOC_KEYS):
        errors.append(f"schema/lifecycle.yaml 存在未知顶层键：{sorted(set(lc.keys()) - _ALLOWED_LIFECYCLE_DOC_KEYS)}")
    if lc and "objects" in lc and not isinstance(lc["objects"], dict):
        errors.append("schema/lifecycle.yaml objects 须为映射字典")
    if set(gdoc.keys()) - _ALLOWED_GATES_DOC_KEYS:
        errors.append(f"schema/gates.yaml 存在未知顶层键：{sorted(set(gdoc.keys()) - _ALLOWED_GATES_DOC_KEYS)}")
    if "autonomy_level" in gdoc and (not _is_ne_str(gdoc["autonomy_level"]) or gdoc["autonomy_level"].strip() not in _SUPPORTED_AUTONOMY_LEVELS):
        errors.append(f"schema/gates.yaml autonomy_level 取值非法：{gdoc['autonomy_level']!r}（可选：A1 | A2 | A3 | A4）")
    if "default_authority" in gdoc and not _is_ne_str(gdoc["default_authority"]):
        errors.append("schema/gates.yaml default_authority 须为非空字符串")
    for bk in _REV_BOOL_KEYS:
        if bk in gdoc and not isinstance(gdoc[bk], bool):
            errors.append(f"schema/gates.yaml {bk} 须为布尔值")
    if "max_rounds_before_escalate" in gdoc and (not _is_int(gdoc["max_rounds_before_escalate"]) or gdoc["max_rounds_before_escalate"] < 1):
        errors.append("schema/gates.yaml max_rounds_before_escalate 须为 >= 1 的整数")
    if "gates" in gdoc and not isinstance(gdoc["gates"], list):
        errors.append("schema/gates.yaml gates 须为列表")

    # Load methodology dictionaries with symlink refusal & hyphen-to-underscore alias mounting.
    dicts_ns = AttrDict()
    dict_stems: List[str] = []
    for ep in sorted(sdir.glob("*.yaml")):
        if ep.name in _CORE_SCHEMA_FILES:
            continue
        if ep.is_symlink():
            errors.append(f"schema/{ep.name} 禁止使用符号链接")
            continue
        parsed_dict = _to_attr(parse_yaml_text(ep.read_text("utf-8-sig")))
        dicts_ns[ep.stem] = parsed_dict
        dict_stems.append(ep.stem)
        if "-" in ep.stem:
            alias_key = ep.stem.replace("-", "_")
            if alias_key not in dicts_ns:
                dicts_ns[alias_key] = parsed_dict
    metrics["methodology_dicts"] = sorted(dict_stems)

    star_p = sdir / "rules.star"
    if star_p.is_symlink():
        errors.append("schema/rules.star 禁止使用符号链接")
        star_src = ""
    else:
        star_src = star_p.read_text("utf-8-sig") if star_p.is_file() else ""
    if star_src:
        metrics["rules_star_lines"] = len(star_src.replace("\r\n", "\n").splitlines())

    parts = (
        {k: v for k, v in lay["partitions"].items() if isinstance(k, str) and isinstance(v, str)}
        if isinstance(lay.get("partitions"), dict)
        else {}
    )
    zones = dict(lay["zones"]) if isinstance(lay.get("zones"), dict) else {}
    lc_o = dict(lc["objects"]) if isinstance(lc.get("objects"), dict) else {}
    meta_o = dict(meta["objects"]) if isinstance(meta.get("objects"), dict) else {}
    nobjs: Dict[str, Any] = {}
    if lc and lc_o:
        for lcon in sorted(set(lc_o.keys()) - set(meta_o.keys())):
            errors.append(f"schema/lifecycle.yaml 声明了未在 meta.yaml 定义的对象 '{lcon}'")
        for lcon, lcsp in lc_o.items():
            if not isinstance(lcsp, dict):
                errors.append(f"schema/lifecycle.yaml 对象 '{lcon}' 结构非法（须为映射字典）")

    for on, osp in meta_o.items():
        if not isinstance(osp, dict):
            errors.append(f"对象 '{on}' 结构非法（须为映射字典）")
            continue
        mg = {**osp, **(lc_o[on] if isinstance(lc_o.get(on), dict) else {})}
        pk = mg.get("partition") if isinstance(mg.get("partition"), str) else ""
        if pk and pk in parts and not mg.get("dir"):
            mg["dir"] = str(parts[pk])
        elif pk and pk not in parts and not mg.get("dir"):
            errors.append(f"对象 '{on}' partition '{pk}' 未在 layout.yaml 声明")
        if (
            ("required" in mg or "required_fields" in mg)
            and isinstance(mg.get("required", []), list)
            and isinstance(mg.get("required_fields", []), list)
        ):
            rm = list(dict.fromkeys([*(mg.get("required") or []), *(mg.get("required_fields") or [])]))
            mg["required"], mg["required_fields"] = list(rm), list(rm)
        if (
            ("optional" in mg or "optional_fields" in mg)
            and isinstance(mg.get("optional", []), list)
            and isinstance(mg.get("optional_fields", []), list)
        ):
            om = list(dict.fromkeys([*(mg.get("optional") or []), *(mg.get("optional_fields") or [])]))
            mg["optional"], mg["optional_fields"] = list(om), list(om)
        nobjs[on] = mg

    def _lay_slist(key: str) -> Any:
        v = lay.get(key)
        return [x.strip() for x in v if isinstance(x, str) and x.strip()] if isinstance(v, list) else (lay[key] if key in lay else [])

    def _lay_dict(key: str) -> Any:
        v = lay.get(key)
        return dict(v) if isinstance(v, dict) else (lay[key] if key in lay else {})

    fsr = gdoc.get("forbid_self_review") if isinstance(gdoc.get("forbid_self_review"), bool) else False
    raw_al = hdr["autonomy_level"] if "autonomy_level" in hdr else gdoc.get("autonomy_level", "")
    autonomy_lvl = raw_al.strip() if isinstance(raw_al, str) else raw_al
    return {
        "schema_version": hdr.get("schema_version", ""),
        "contract_format": "v3",
        "domain_id": hdr.get("domain_id", ""),
        "cli_alias": hdr.get("cli_alias", ""),
        "title": hdr.get("title", ""),
        "workflow_topology": hdr.get("workflow_topology", "stage_gate"),
        "domain_tier": str(hdr.get("domain_tier") or "declarative").strip() if isinstance(hdr.get("domain_tier"), str) else "declarative",
        "autonomy_level": autonomy_lvl,
        "uses_packs": [str(x).strip() for x in hdr["uses_packs"] if isinstance(x, str) and x.strip()] if isinstance(hdr.get("uses_packs"), list) else [],
        "layout": {
            "id_mode": lay["id_mode"].strip() if isinstance(lay.get("id_mode"), str) else lay.get("id_mode", "compact_hash"),
            "strict_root_clean": lay.get("strict_root_clean", True),
            "default_scope_status": str(lay["default_scope_status"]).strip() if isinstance(lay.get("default_scope_status"), str) else "",
            "require_expected_sha_on_question": bool(lay["require_expected_sha_on_question"]) if isinstance(lay.get("require_expected_sha_on_question"), bool) else False,
            "scan_skip_dirs": [x.strip() for x in lay["scan_skip_dirs"] if isinstance(x, str) and x.strip()] if isinstance(lay.get("scan_skip_dirs"), list) else [],
            "archive_policy": dict(lay["archive_policy"]) if isinstance(lay.get("archive_policy"), dict) else {},
            "partitions": lay["partitions"] if "partitions" in lay else parts,
            "root_files": list(lay["root_files"]) if isinstance(lay.get("root_files"), list) else lay.get("root_files", []),
            "init_dirs": _lay_slist("init_dirs"),
            "cold_dir": lay["cold_dir"].strip() if isinstance(lay.get("cold_dir"), str) else lay.get("cold_dir", ""),
            "system_subdirs": _lay_slist("system_subdirs"),
            "snapshot_ignore_dirs": _lay_slist("snapshot_ignore_dirs"),
            "decision_archive": _lay_dict("decision_archive"),
            "scope_protection": _lay_dict("scope_protection"),
            "zones": zones,
        },
        "storage": {
            "scope_mode": lay.get("scope_mode", "scoped_instance"),
            "scope_id_mode": lay["scope_id_mode"].strip() if isinstance(lay.get("scope_id_mode"), str) and lay["scope_id_mode"].strip() else "default",
            "scope_prefix": lay["scope_prefix"] if isinstance(lay.get("scope_prefix"), str) and lay["scope_prefix"] else "SCOPE",
            "default_scope": lay["default_scope"] if isinstance(lay.get("default_scope"), str) else "",
            "system_dir": lay["system_dir"].strip() if isinstance(lay.get("system_dir"), str) and lay["system_dir"].strip() else "",
        },
        "strict_fields": meta.get("strict_fields", True),
        "governance": meta["governance"] if isinstance(meta.get("governance"), str) and meta["governance"] else (hdr["governance"] if isinstance(hdr.get("governance"), str) else ""),
        "review_policy": {
            "autonomy_level": autonomy_lvl,
            "default_authority": hdr["default_authority"] if "default_authority" in hdr else gdoc.get("default_authority", "interactive"),
            "enable_carried_pass": gdoc.get("enable_carried_pass", True),
            "max_rounds_before_escalate": gdoc.get("max_rounds_before_escalate", 3),
            "forbid_self_review": gdoc.get("forbid_self_review", False),
            "allow_degraded_self_review": gdoc["allow_degraded_self_review"] if "allow_degraded_self_review" in gdoc else (not fsr),
            "require_verdict_note": gdoc.get("require_verdict_note", False),
            "require_reviewer_ref": gdoc.get("require_reviewer_ref", False),
        },
        "objects": nobjs,
        "gates": list(gdoc["gates"]) if isinstance(gdoc.get("gates"), list) else gdoc.get("gates", []),
        "views": vdoc,
        "dicts": dicts_ns,
        "star_rules_src": star_src,
    }


def _lint_hook_list(raw_hooks: Any, ctx_lbl: str, errors: List[str], hrefs: List[str]) -> None:
    if not isinstance(raw_hooks, list):
        errors.append(f"{ctx_lbl} hooks 须为列表")
        return
    for hk in raw_hooks:
        if isinstance(hk, str):
            hs = hk
        elif isinstance(hk, dict):
            if not _is_ne_str(hk.get("script")):
                errors.append(f"{ctx_lbl} hook 缺少非空字符串 script")
                continue
            if "timeout_sec" in hk and (not _is_int(hk["timeout_sec"]) or hk["timeout_sec"] < 1):
                errors.append(f"{ctx_lbl} hook timeout_sec 须为正整数")
            hs = hk["script"]
        else:
            errors.append(f"{ctx_lbl} hook 元素须为字符串或映射字典")
            continue
        if not _is_safe_rel_path(hs):
            errors.append(f"{ctx_lbl} hook 路径 '{hs}' 非法")
        else:
            hrefs.append(hs)


def _lint_layout_and_storage(cfg: Dict[str, Any], errors: List[str]) -> Tuple[str, Dict[str, Dict[str, Any]]]:
    if "layout" in cfg and not isinstance(cfg["layout"], dict):
        errors.append("layout 须为映射字典")
    if "storage" in cfg and not isinstance(cfg["storage"], dict):
        errors.append("storage 须为映射字典")
    lay_cfg = cfg["layout"] if isinstance(cfg.get("layout"), dict) else {}
    st_cfg = cfg["storage"] if isinstance(cfg.get("storage"), dict) else {}

    raw_idm = lay_cfg.get("id_mode", "compact_hash")
    if not isinstance(raw_idm, str) or raw_idm not in ("compact_hash", "yymm_hash", "sequential"):
        errors.append("layout.id_mode 非法（可选：compact_hash | yymm_hash | sequential）")
    if "strict_root_clean" in lay_cfg and not isinstance(lay_cfg["strict_root_clean"], bool):
        errors.append("layout.strict_root_clean 须为布尔值")
    if "partitions" in lay_cfg:
        if not isinstance(lay_cfg["partitions"], dict):
            errors.append("layout.partitions 须为映射字典")
        else:
            for pk, pv in lay_cfg["partitions"].items():
                if not _is_ne_str(pk) or not _is_safe_rel_path(pv):
                    errors.append(f"layout.partitions.{pk} 须为安全相对路径")

    if "scope_mode" in st_cfg and (not isinstance(st_cfg["scope_mode"], str) or st_cfg["scope_mode"] not in ("scoped_instance", "singleton")):
        errors.append("storage.scope_mode 非法（可选：scoped_instance | singleton）")
    if "scope_id_mode" in st_cfg and (
        not isinstance(st_cfg["scope_id_mode"], str)
        or st_cfg["scope_id_mode"] not in ("default", "yymm_time_hash")
    ):
        errors.append("storage.scope_id_mode 非法（可选：default | yymm_time_hash）")

    raw_sys = st_cfg.get("system_dir")
    if not isinstance(raw_sys, str) or not _is_safe_rel_path(raw_sys.strip()):
        errors.append(f"system_dir 路径 '{raw_sys}' 非法或缺失（须在 schema/layout.yaml 显式声明安全相对路径）")
        sys_dir = ""
    else:
        sys_dir = raw_sys.strip()

    zones_valid: Dict[str, Dict[str, Any]] = {}
    zones_raw = lay_cfg.get("zones")
    if zones_raw is not None:
        if not isinstance(zones_raw, dict):
            errors.append("layout.zones 须为映射字典")
        else:
            proj_cnt = 0
            concrete_zpaths: List[Tuple[str, str]] = []
            for zkey, zcfg in zones_raw.items():
                if not isinstance(zkey, str) or not zkey.strip() or not isinstance(zcfg, dict):
                    errors.append(f"zones.{zkey} 命名或结构非法")
                    continue
                zks = zkey.strip()
                if set(zcfg.keys()) - _ALLOWED_ZONE_KEYS:
                    errors.append(f"zones.{zks} 存在未知配置键：{sorted(set(zcfg.keys()) - _ALLOWED_ZONE_KEYS)}")
                zk = str(zcfg.get("kind") or "").strip()
                if zk not in _SUPPORTED_ZONE_KINDS:
                    errors.append(f"zones.{zks}.kind '{zcfg.get('kind')}' 非法（可选：{sorted(_SUPPORTED_ZONE_KINDS)}）")
                    continue
                if zk == "projection":
                    proj_cnt += 1
                    if proj_cnt > 1:
                        errors.append("layout.zones 最多声明 1 个 kind='projection' 投影目录")
                has_glob = "path_glob" in zcfg and zcfg["path_glob"] is not None
                if has_glob:
                    if not isinstance(zcfg["path_glob"], str) or not _is_safe_rel_glob(zcfg["path_glob"]):
                        errors.append(f"zones.{zks}.path_glob '{zcfg.get('path_glob')}' 非法")
                else:
                    if not _is_safe_rel_path(zks):
                        errors.append(f"zones.{zks} 路径非法（须为安全相对路径或声明 path_glob）")
                        continue
                    if sys_dir and _rel_paths_overlap(zks, sys_dir):
                        errors.append(f"zones.{zks} 与 system_dir ('{sys_dir}') 路径重叠")
                    for pz, ppath in concrete_zpaths:
                        if _rel_paths_overlap(zks, ppath):
                            errors.append(f"zones.{zks} 与 zones.{pz} 路径重叠")
                    concrete_zpaths.append((zks, zks))
                if "subdirs" in zcfg:
                    if not isinstance(zcfg["subdirs"], list) or any(not isinstance(sd, str) or not _is_safe_rel_path(sd.strip()) for sd in zcfg["subdirs"]):
                        errors.append(f"zones.{zks}.subdirs 须为安全相对路径列表")
                if "on_ingest" in zcfg and (not isinstance(zcfg["on_ingest"], str) or zcfg["on_ingest"].strip() not in ("keep", "move")):
                    errors.append(f"zones.{zks}.on_ingest 须为 'keep' 或 'move'")
                if "report_in_status" in zcfg and not isinstance(zcfg["report_in_status"], bool):
                    errors.append(f"zones.{zks}.report_in_status 须为布尔值")
                for hk in ("empty_hint", "nonempty_hint"):
                    if hk in zcfg and zcfg[hk] is not None and not isinstance(zcfg[hk], str):
                        errors.append(f"zones.{zks}.{hk} 须为字符串")
                zones_valid[zks] = dict(zcfg)

    if "root_files" in lay_cfg and not isinstance(lay_cfg["root_files"], list):
        errors.append("root_files 须为非空字符串列表")
    for rf in lay_cfg["root_files"] if isinstance(lay_cfg.get("root_files"), list) else []:
        rfs = rf.strip() if isinstance(rf, str) else ""
        if not isinstance(rf, str) or not _is_safe_rel_path(rfs) or "/" in rfs:
            errors.append(f"root_files 文件名 '{rf}' 非法（须为作用域根单文件名）")

    for idir in lay_cfg["init_dirs"] if isinstance(lay_cfg.get("init_dirs"), list) else []:
        ids = idir.strip() if isinstance(idir, str) else ""
        if not isinstance(idir, str) or not _is_safe_rel_path(ids):
            errors.append(f"init_dirs 路径 '{idir}' 非法（须为安全相对路径）")
    if "cold_dir" in lay_cfg and lay_cfg["cold_dir"] != "":
        if not isinstance(lay_cfg["cold_dir"], str) or not _is_safe_rel_path(lay_cfg["cold_dir"].strip()):
            errors.append(f"cold_dir 路径 '{lay_cfg.get('cold_dir')}' 非法（须为安全相对路径）")
    for sub_k in ("system_subdirs", "snapshot_ignore_dirs"):
        if sub_k in lay_cfg:
            if not isinstance(lay_cfg[sub_k], list):
                errors.append(f"{sub_k} 须为字符串列表")
            else:
                for sd_v in lay_cfg[sub_k]:
                    if not isinstance(sd_v, str) or not _is_safe_rel_path(sd_v.strip()):
                        errors.append(f"{sub_k} 路径 '{sd_v}' 非法（须为安全相对路径）")
    if "decision_archive" in lay_cfg and lay_cfg["decision_archive"]:
        da_c = lay_cfg["decision_archive"]
        if not isinstance(da_c, dict):
            errors.append("decision_archive 须为映射字典")
        else:
            if set(da_c.keys()) - _ALLOWED_DECISION_ARCHIVE_KEYS:
                errors.append(f"decision_archive 存在未知键：{sorted(set(da_c.keys()) - _ALLOWED_DECISION_ARCHIVE_KEYS)}")
            if not _is_ne_str(da_c.get("subdir")) or not _is_safe_rel_path(str(da_c["subdir"]).strip()):
                errors.append("decision_archive.subdir 须为非空安全相对路径")
            if not _is_ne_str(da_c.get("prefix")) or not re.fullmatch(r"[A-Z][A-Z0-9]{1,7}", str(da_c["prefix"]).strip()):
                errors.append("decision_archive.prefix 须匹配 ^[A-Z][A-Z0-9]{1,7}$")
            if not _is_ne_str(da_c.get("doc_type")) or not re.fullmatch(r"[a-z][a-z0-9_]{1,47}", str(da_c["doc_type"]).strip()):
                errors.append("decision_archive.doc_type 须匹配 ^[a-z][a-z0-9_]{1,47}$")
            if "title_suffix" in da_c and not _is_ne_str(da_c["title_suffix"]):
                errors.append("decision_archive.title_suffix 须为非空字符串")
    if "scope_protection" in lay_cfg and lay_cfg["scope_protection"]:
        sp_c = lay_cfg["scope_protection"]
        if not isinstance(sp_c, dict):
            errors.append("scope_protection 须为映射字典")
        else:
            if set(sp_c.keys()) - _ALLOWED_SCOPE_PROTECTION_KEYS:
                errors.append(f"scope_protection 存在未知键：{sorted(set(sp_c.keys()) - _ALLOWED_SCOPE_PROTECTION_KEYS)}")
            for gl_k in ("lock_files_glob", "protected_statuses", "protected_positive_int_fields"):
                if gl_k in sp_c and (not isinstance(sp_c[gl_k], list) or any(not _is_ne_str(x) for x in sp_c[gl_k])):
                    errors.append(f"scope_protection.{gl_k} 须为非空字符串列表")
            if "lock_target_on_files" in sp_c and not isinstance(sp_c["lock_target_on_files"], bool):
                errors.append("scope_protection.lock_target_on_files 须为布尔值")
    for skd in lay_cfg["scan_skip_dirs"] if isinstance(lay_cfg.get("scan_skip_dirs"), list) else []:
        sks = skd.strip() if isinstance(skd, str) else ""
        if not sks or "/" in sks or "\\" in sks or sks in (".", ".."):
            errors.append(f"scan_skip_dirs 目录名 '{skd}' 非法（须为单段目录名）")

    if isinstance(lay_cfg.get("archive_policy"), dict) and lay_cfg["archive_policy"]:
        ap_c = lay_cfg["archive_policy"]
        if set(ap_c.keys()) - _ALLOWED_ARCHIVE_POLICY_KEYS:
            errors.append(f"archive_policy 存在未知键：{sorted(set(ap_c.keys()) - _ALLOWED_ARCHIVE_POLICY_KEYS)}")
        if "archive_after_days" in ap_c and (not _is_int(ap_c["archive_after_days"]) or ap_c["archive_after_days"] < 0):
            errors.append("archive_policy.archive_after_days 须为非负整数")
        if "purge_after_days" in ap_c and (not _is_int(ap_c["purge_after_days"]) or ap_c["purge_after_days"] < 0):
            errors.append("archive_policy.purge_after_days 须为非负整数")
        for bkt_k in ("source_bucket", "target_bucket"):
            if bkt_k in ap_c and (not _is_ne_str(ap_c[bkt_k]) or not _is_safe_rel_path(str(ap_c[bkt_k]).strip())):
                errors.append(f"archive_policy.{bkt_k} 须为安全相对子目录名")
        for rk_k in ("receipts_key", "legacy_receipts_key"):
            if rk_k in ap_c and (not _is_ne_str(ap_c[rk_k]) or not re.fullmatch(r"[a-z][a-z0-9_]*", str(ap_c[rk_k]).strip())):
                errors.append(f"archive_policy.{rk_k} 须为合法键名")
        if "hold_field_values" in ap_c and (
            not isinstance(ap_c["hold_field_values"], dict)
            or any(not _is_ne_str(hk) or not isinstance(hv, list) or not hv for hk, hv in ap_c["hold_field_values"].items())
        ):
            errors.append("archive_policy.hold_field_values 须为字段到非空值列表的映射字典")

    if "autonomy_level" in cfg and cfg["autonomy_level"] not in (None, ""):
        if not isinstance(cfg["autonomy_level"], str) or cfg["autonomy_level"].strip() not in _SUPPORTED_AUTONOMY_LEVELS:
            errors.append("autonomy_level 非法（可选：A1 | A2 | A3 | A4）")
    if "review_policy" in cfg:
        if not isinstance(cfg["review_policy"], dict):
            errors.append("review_policy 须为映射字典")
        else:
            rp = cfg["review_policy"]
            if "autonomy_level" in rp and rp["autonomy_level"] not in (None, ""):
                if not isinstance(rp["autonomy_level"], str) or rp["autonomy_level"].strip() not in _SUPPORTED_AUTONOMY_LEVELS:
                    errors.append("review_policy.autonomy_level 非法（可选：A1 | A2 | A3 | A4）")
            if "default_authority" in rp and (not isinstance(rp["default_authority"], str) or rp["default_authority"] not in ("interactive", "mandate")):
                errors.append("review_policy.default_authority 非法（可选：interactive | mandate）")
            for bk in _REV_BOOL_KEYS:
                if bk in rp and not isinstance(rp[bk], bool):
                    errors.append(f"review_policy.{bk} 须为布尔值")
            if "max_rounds_before_escalate" in rp and (not _is_int(rp["max_rounds_before_escalate"]) or rp["max_rounds_before_escalate"] < 1):
                errors.append("review_policy.max_rounds_before_escalate 须为 >= 1 的整数")

    return sys_dir, zones_valid


def _lint_rel_tmpl(raw: Any, lbl: str, errors: List[str], *, require_md: bool = False) -> None:
    if not isinstance(raw, str) or not raw.strip():
        errors.append(f"{lbl} 须为非空路径模板")
        return
    norm = _strip_dot_slash(re.sub(r"\{[A-Za-z_][A-Za-z0-9_]*\}", "x", raw.strip()))
    if not _is_safe_rel_path(norm):
        errors.append(f"{lbl} '{raw}' 非法（须为作用域内安全相对路径模板）")
    elif require_md and not raw.strip().endswith(".md"):
        errors.append(f"{lbl} '{raw}' 须以 .md 结尾")


def _lint_object_spec(
    on: str,
    sp: Any,
    *,
    objects: Dict[str, Any],
    d_ns: Dict[str, Any],
    strict_f: bool,
    sys_dir: str,
    zones: Dict[str, Dict[str, Any]],
    prefs: Dict[str, Tuple[str, str]],
    chk_star_fn: Any,
    errors: List[str],
    warnings: List[str],
    hrefs: List[str],
) -> int:
    ecnt = 0
    if not isinstance(on, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", on) or not isinstance(sp, dict):
        errors.append(f"对象 '{on}' 命名或结构非法")
        return 0
    if set(sp.keys()) - _ALLOWED_OBJ_KEYS:
        errors.append(f"对象 '{on}' 存在未知配置键：{sorted(set(sp.keys()) - _ALLOWED_OBJ_KEYS)}")
    for sk in _OBJ_STR_KEYS:
        if sk in sp and sp[sk] is not None and not isinstance(sp[sk], str):
            errors.append(f"对象 '{on}' 字段 '{sk}' 须为字符串")
    for lk in _OBJ_LIST_STR_KEYS:
        if lk in sp and (not isinstance(sp[lk], list) or any(not _is_ne_str(x) for x in sp[lk])):
            errors.append(f"对象 '{on}' 字段 '{lk}' 须为非空字符串列表")
    for dk in _OBJ_DICT_KEYS:
        if dk in sp and not isinstance(sp[dk], dict):
            errors.append(f"对象 '{on}' 字段 '{dk}' 须为映射字典")
    for bk in _OBJ_BOOL_KEYS:
        if bk in sp and not isinstance(sp[bk], bool):
            errors.append(f"对象 '{on}' 字段 '{bk}' 须为布尔值")
    if "statuses" in sp and isinstance(sp["statuses"], list) and not sp["statuses"]:
        errors.append(f"对象 '{on}' statuses 不能为空列表")
    if "required" in sp and isinstance(sp["required"], list) and not sp["required"]:
        warnings.append(f"对象 '{on}' required 列表为空")
    if "enums" in sp and isinstance(sp["enums"], dict):
        for ek, ev in sp["enums"].items():
            if not _is_ne_str(ek) or not isinstance(ev, list) or not ev:
                errors.append(f"对象 '{on}' enums.{ek} 须为非空列表")
    if "types" in sp and isinstance(sp["types"], dict):
        for tk, tv in sp["types"].items():
            if not _is_ne_str(tk) or not isinstance(tv, str) or tv.strip() not in _SUPPORTED_FIELD_TYPES:
                errors.append(f"对象 '{on}' types.{tk} 类型 '{tv}' 非法（可选：{sorted(_SUPPORTED_FIELD_TYPES)}）")
    if "invariants" in sp and not isinstance(sp["invariants"], list):
        errors.append(f"对象 '{on}' invariants 须为列表")
    if "id_mode" in sp and sp["id_mode"] is not None and (
        not isinstance(sp["id_mode"], str) or sp["id_mode"] not in ("compact_hash", "yymm_hash", "sequential")
    ):
        errors.append(f"对象 '{on}' id_mode 非法")

    raw_pf = sp.get("prefix")
    pf = raw_pf.strip() if isinstance(raw_pf, str) else ""
    addr_mode = str(sp.get("addressing") or "").strip()
    if not isinstance(raw_pf, str) or not pf or not re.fullmatch(r"[A-Z][A-Za-z0-9]{1,11}", pf):
        errors.append(f"对象 '{on}' prefix '{raw_pf}' 非法")
    elif pf in prefs:
        _, prev_addr = prefs[pf]
        if not (addr_mode == "uid_ordered" and prev_addr == "uid_ordered"):
            errors.append(f"前缀 '{pf}' 重复")
    else:
        prefs[pf] = (on, addr_mode)

    raw_odir = sp.get("dir")
    odir = raw_odir.strip() if isinstance(raw_odir, str) else ""
    if not isinstance(raw_odir, str) or not odir:
        errors.append(f"对象 '{on}' 缺少分区目录")
    elif not _is_safe_rel_path(odir):
        errors.append(f"对象 '{on}' 分区目录 '{odir}' 非法（禁止绝对路径或 '..' 穿越）")
    else:
        if sys_dir and _rel_paths_overlap(odir, sys_dir):
            errors.append(f"对象 '{on}' 分区目录 '{odir}' 与 system_dir ('{sys_dir}') 重叠")
        for zk, zcfg in zones.items():
            if not zcfg.get("path_glob") and _rel_paths_overlap(odir, zk):
                errors.append(f"对象 '{on}' 分区目录 '{odir}' 与 zones.{zk} 重叠")

    if "path_template" in sp and sp["path_template"] is not None:
        _lint_rel_tmpl(sp["path_template"], f"对象 '{on}' path_template", errors, require_md=True)
    if "cold_path_template" in sp and sp["cold_path_template"] is not None:
        _lint_rel_tmpl(sp["cold_path_template"], f"对象 '{on}' cold_path_template", errors, require_md=True)
    for wkey in ("when_path_templates", "when_cold_path_templates"):
        if wkey in sp:
            if not isinstance(sp[wkey], list):
                errors.append(f"对象 '{on}' {wkey} 须为列表")
            else:
                for wi in sp[wkey]:
                    if not isinstance(wi, dict) or not _is_ne_str(wi.get("when")) or not _is_ne_str(wi.get("path")):
                        errors.append(f"对象 '{on}' {wkey} 每项须含非空 when 与 path")
                        continue
                    _lint_rel_tmpl(wi["path"], f"对象 '{on}' {wkey}.path", errors, require_md=True)
                    ecnt += 1
                    try:
                        _lint_expr_refs(compile_and_check_expr(wi["when"]), objects, d_ns, strict_f, f"对象 '{on}' {wkey}.when", errors, card_ot=on)
                    except ExprError as exc:
                        errors.append(f"对象 '{on}' {wkey}.when 表达式非法（{exc.code}）：{exc.message}")
    if "status_buckets" in sp and isinstance(sp["status_buckets"], dict):
        for sbk, sbv in sp["status_buckets"].items():
            if not _is_ne_str(sbk) or not _is_ne_str(sbv) or not _is_safe_rel_path(str(sbv).strip()):
                errors.append(f"对象 '{on}' status_buckets.{sbk} 须为安全相对子目录名")
    if "init_subdirs" in sp and isinstance(sp["init_subdirs"], list):
        for isd in sp["init_subdirs"]:
            if not isinstance(isd, str) or not _is_safe_rel_path(isd.strip()):
                errors.append(f"对象 '{on}' init_subdirs '{isd}' 须为安全相对路径")
    if "scan_dirs" in sp and isinstance(sp["scan_dirs"], list):
        for sd in sp["scan_dirs"]:
            if not isinstance(sd, str) or not _is_safe_rel_path(sd.strip()):
                errors.append(f"对象 '{on}' scan_dirs '{sd}' 须为安全相对路径")
    if "citation_field" in sp and sp["citation_field"] is not None:
        cfv = str(sp["citation_field"]).strip() if isinstance(sp["citation_field"], str) else ""
        if not cfv or not re.fullmatch(r"[a-z][a-z0-9_]*", cfv):
            errors.append(f"对象 '{on}' citation_field '{sp.get('citation_field')}' 非法")

    att_slots = sp.get("attachments") if isinstance(sp.get("attachments"), dict) else {}
    for sname, scfg in att_slots.items():
        if not isinstance(sname, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", sname) or not isinstance(scfg, dict):
            errors.append(f"对象 '{on}' attachments.{sname} 命名或结构非法")
            continue
        if set(scfg.keys()) - _ALLOWED_ATTACHMENT_KEYS:
            errors.append(f"对象 '{on}' attachments.{sname} 存在未知配置键：{sorted(set(scfg.keys()) - _ALLOWED_ATTACHMENT_KEYS)}")
        _lint_rel_tmpl(scfg.get("path"), f"对象 '{on}' attachments.{sname}.path", errors)
        if "when_paths" in scfg:
            if not isinstance(scfg["when_paths"], list):
                errors.append(f"对象 '{on}' attachments.{sname}.when_paths 须为列表")
            else:
                for wp in scfg["when_paths"]:
                    if not isinstance(wp, dict) or not _is_ne_str(wp.get("when")) or not _is_ne_str(wp.get("path")):
                        errors.append(f"对象 '{on}' attachments.{sname}.when_paths 每项须含非空 when 与 path")
                        continue
                    _lint_rel_tmpl(wp["path"], f"对象 '{on}' attachments.{sname}.when_paths.path", errors)
                    ecnt += 1
                    try:
                        _lint_expr_refs(compile_and_check_expr(wp["when"]), objects, d_ns, strict_f,
                            f"对象 '{on}' attachments.{sname}.when_paths.when", errors, card_ot=on)
                    except ExprError as exc:
                        errors.append(f"对象 '{on}' attachments.{sname}.when_paths.when 非法：{exc.message}")
        if "kind" in scfg and (not isinstance(scfg["kind"], str) or scfg["kind"].strip() not in _SUPPORTED_ATTACHMENT_KINDS):
            errors.append(f"对象 '{on}' attachments.{sname}.kind 非法（可选：file | dir）")
        if "format" in scfg and (not isinstance(scfg["format"], str) or scfg["format"].strip() not in _SUPPORTED_ATTACHMENT_FORMATS):
            errors.append(f"对象 '{on}' attachments.{sname}.format 非法（可选：raw | text | json | markdown）")
        if "sanitize" in scfg and (not isinstance(scfg["sanitize"], str) or scfg["sanitize"].strip() not in _SUPPORTED_ATTACHMENT_SANITIZE):
            errors.append(f"对象 '{on}' attachments.{sname}.sanitize 非法（可选：none | utf8 | media）")
        if "set_fields" in scfg:
            if not isinstance(scfg["set_fields"], dict):
                errors.append(f"对象 '{on}' attachments.{sname}.set_fields 须为键值映射")
            else:
                obj_enums = sp.get("enums") if isinstance(sp.get("enums"), dict) else {}
                obj_types = sp.get("types") if isinstance(sp.get("types"), dict) else {}
                for sfk, sfv in scfg["set_fields"].items():
                    if not isinstance(sfk, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", sfk.strip()) or sfk.strip() in KERNEL_MANAGED_ORDER:
                        errors.append(f"对象 '{on}' attachments.{sname}.set_fields 键 '{sfk}' 非法或与内核保留字段冲突")
                        continue
                    sfk_s = sfk.strip()
                    if sfk_s in obj_enums and isinstance(obj_enums[sfk_s], list) and sfv not in obj_enums[sfk_s]:
                        errors.append(f"对象 '{on}' attachments.{sname}.set_fields.{sfk_s} 值 {sfv!r} 不在枚举 {obj_enums[sfk_s]} 内")
                    t_exp = str(obj_types.get(sfk_s) or "").strip()
                    if (
                        (t_exp == "bool" and not isinstance(sfv, bool))
                        or (t_exp == "int" and not _is_int(sfv))
                        or (t_exp == "float" and (isinstance(sfv, bool) or not isinstance(sfv, (int, float))))
                        or (t_exp == "str" and not isinstance(sfv, str))
                        or (t_exp in ("list[str]", "non_empty_list[str]") and (not isinstance(sfv, list) or any(not isinstance(x, str) for x in sfv) or (t_exp == "non_empty_list[str]" and not sfv)))
                    ):
                        errors.append(f"对象 '{on}' attachments.{sname}.set_fields.{sfk_s} 值类型与 types.{sfk_s} ({t_exp}) 不匹配")
        if "allowed_exts" in scfg:
            if not isinstance(scfg["allowed_exts"], list) or not scfg["allowed_exts"] or any(
                not isinstance(e, str) or not re.fullmatch(r"\.[A-Za-z0-9]{1,12}", e.strip())
                for e in scfg["allowed_exts"]
            ):
                errors.append(f"对象 '{on}' attachments.{sname}.allowed_exts 须为非空 '.ext' 后缀列表")
        for fk_m in ("sha_field", "path_field", "name_field"):
            if fk_m in scfg:
                sfv = scfg[fk_m]
                if (not isinstance(sfv, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", sfv.strip()) or sfv.strip() in KERNEL_MANAGED_ORDER):
                    errors.append(f"对象 '{on}' attachments.{sname}.{fk_m} '{sfv}' 非法或与内核保留字段冲突")
        for sbk in ("consume_source", "ingest_attach", "hidden_from_export", "allow_on_frozen", "required", "verify_on_gate"):
            if sbk in scfg and not isinstance(scfg[sbk], bool):
                errors.append(f"对象 '{on}' attachments.{sname}.{sbk} 须为布尔值")
        for cap_k in ("max_bytes", "max_file_bytes"):
            if cap_k in scfg and (not _is_int(scfg[cap_k]) or scfg[cap_k] < 1):
                errors.append(f"对象 '{on}' attachments.{sname}.{cap_k} 须为正整数")
        if "search_zone" in scfg and scfg["search_zone"] is not None and not _is_ne_str(scfg["search_zone"]):
            errors.append(f"对象 '{on}' attachments.{sname}.search_zone 须为非空字符串")
        if "json_index_file" in scfg and (not isinstance(scfg["json_index_file"], str) or not _is_safe_rel_path(scfg["json_index_file"].strip())):
            errors.append(f"对象 '{on}' attachments.{sname}.json_index_file 非法")

    if "subitem_index" in sp and isinstance(sp["subitem_index"], dict):
        si = sp["subitem_index"]
        if set(si.keys()) - _ALLOWED_SUBITEM_INDEX_KEYS:
            errors.append(f"对象 '{on}' subitem_index 存在未知配置键：{sorted(set(si.keys()) - _ALLOWED_SUBITEM_INDEX_KEYS)}")
        sl_ref = str(si.get("slot") or "").strip()
        if not sl_ref or sl_ref not in att_slots:
            errors.append(f"对象 '{on}' subitem_index.slot '{sl_ref}' 未在 attachments 中声明")
        elif str((att_slots[sl_ref] or {}).get("kind") or "file") == "dir" and not _is_ne_str(si.get("index_file")):
            errors.append(f"对象 '{on}' subitem_index 指向目录槽位 '{sl_ref}' 时须声明 index_file")
        if "index_file" in si and (not isinstance(si["index_file"], str) or not _is_safe_rel_path(si["index_file"].strip())):
            errors.append(f"对象 '{on}' subitem_index.index_file 非法")
        for sk_i in ("items_key", "id_key", "sha_key", "text_key", "title_key", "summary_key", "search_zone", "target_stem_template"):
            if sk_i in si and si[sk_i] is not None and not isinstance(si[sk_i], str):
                errors.append(f"对象 '{on}' subitem_index.{sk_i} 须为字符串")

    pkg_ref_types: List[str] = []
    if "package_policy" in sp and isinstance(sp["package_policy"], dict):
        pp = sp["package_policy"]
        if set(pp.keys()) - _ALLOWED_PACKAGE_POLICY_KEYS:
            errors.append(f"对象 '{on}' package_policy 存在未知配置键：{sorted(set(pp.keys()) - _ALLOWED_PACKAGE_POLICY_KEYS)}")
        if "member_fields" in pp:
            if not isinstance(pp["member_fields"], list) or any(
                not isinstance(mf, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", mf.strip()) for mf in pp["member_fields"]
            ):
                errors.append(f"对象 '{on}' package_policy.member_fields 须为合法字段名列表")
        if "freeze_rules" in pp:
            if not isinstance(pp["freeze_rules"], list):
                errors.append(f"对象 '{on}' package_policy.freeze_rules 须为列表")
            else:
                for fr in pp["freeze_rules"]:
                    if not isinstance(fr, dict):
                        errors.append(f"对象 '{on}' package_policy.freeze_rules 元素须为映射字典")
                        continue
                    if set(fr.keys()) - _ALLOWED_FREEZE_RULE_KEYS:
                        errors.append(f"对象 '{on}' package_policy.freeze_rules 存在未知键：{sorted(set(fr.keys()) - _ALLOWED_FREEZE_RULE_KEYS)}")
                    ftypes = fr.get("types")
                    if not isinstance(ftypes, list) or not ftypes or any(not _is_ne_str(t) for t in ftypes):
                        errors.append(f"对象 '{on}' package_policy.freeze_rules.types 须为非空对象类型列表")
                    else:
                        pkg_ref_types.extend(str(t) for t in ftypes)
                    if "lock" in fr and not isinstance(fr["lock"], bool):
                        errors.append(f"对象 '{on}' package_policy.freeze_rules.lock 须为布尔值")
                    if "transition_to" in fr and not _is_ne_str(fr["transition_to"]):
                        errors.append(f"对象 '{on}' package_policy.freeze_rules.transition_to 须为非空状态字符串")

    ref_types = [*(sp["upstream_types"] if isinstance(sp.get("upstream_types"), list) else []), *pkg_ref_types]
    for ut in ref_types:
        if isinstance(ut, str) and ut not in objects:
            errors.append(f"对象 '{on}' 引用未声明对象 '{ut}'")

    sdecl = {s for s in (sp["statuses"] if isinstance(sp.get("statuses"), list) else []) if isinstance(s, str)}
    if "append_only_statuses" in sp and isinstance(sp["append_only_statuses"], list):
        if not sdecl:
            errors.append(f"对象 '{on}' 声明了 append_only_statuses 但缺少 statuses")
        elif any(st not in sdecl for st in sp["append_only_statuses"]):
            errors.append(f"对象 '{on}' append_only_statuses 引用未声明状态")
    if "append_section" in sp and sp["append_section"] is not None and isinstance(sp["append_section"], str):
        if not re.match(r"^#{1,6}\s+\S", sp["append_section"].strip()):
            errors.append(f"对象 '{on}' append_section '{sp['append_section']}' 须为非空 Markdown 标题")
    if "immutable_fields" in sp and isinstance(sp["immutable_fields"], list) and strict_f:
        oflds = _obj_fields(sp)
        if any(fk not in oflds for fk in sp["immutable_fields"]):
            errors.append(f"对象 '{on}' immutable_fields 引用未声明字段")
    if "path_wikilink_prefixes" in sp and isinstance(sp["path_wikilink_prefixes"], list):
        for pwp in sp["path_wikilink_prefixes"]:
            if not isinstance(pwp, str) or not _is_safe_rel_path(pwp.strip().rstrip("/")):
                errors.append(f"对象 '{on}' path_wikilink_prefixes '{pwp}' 非法")
    for mg_dk in ("admin_gated_values", "trash_protected_field_values"):
        if mg_dk in sp and isinstance(sp[mg_dk], dict):
            for mk_g, mv_g in sp[mg_dk].items():
                if not _is_ne_str(mk_g) or not isinstance(mv_g, list) or not mv_g or any(not _is_ne_str(x) for x in mv_g):
                    errors.append(f"对象 '{on}' {mg_dk}.{mk_g} 须为非空字符串列表")
    if "index_columns" in sp and isinstance(sp["index_columns"], dict):
        if any(not _is_ne_str(ck) or not _is_ne_str(cv) for ck, cv in sp["index_columns"].items()):
            errors.append(f"对象 '{on}' index_columns 须为字段名到非空显示名的映射")
    for st_lk in ("trash_forbidden_statuses", "delete_allowed_statuses", "forbidden_initial_statuses", "settled_statuses"):
        if st_lk in sp and isinstance(sp[st_lk], list) and sdecl and any(st not in sdecl for st in sp[st_lk]):
            errors.append(f"对象 '{on}' {st_lk} 引用未声明状态")
    if "id_prefix_field" in sp and sp["id_prefix_field"] is not None:
        ipf = str(sp["id_prefix_field"]).strip()
        if not re.fullmatch(r"[a-z][a-z0-9_]*", ipf) or (strict_f and ipf not in _obj_fields(sp)):
            errors.append(f"对象 '{on}' id_prefix_field '{sp['id_prefix_field']}' 非法或未声明")
    if "trash_forbidden_error" in sp and sp["trash_forbidden_error"] is not None:
        if not re.fullmatch(r"E_[A-Z0-9_]{2,48}", str(sp["trash_forbidden_error"]).strip()):
            errors.append(f"对象 '{on}' trash_forbidden_error 须匹配 ^E_[A-Z0-9_]{{2,48}}$")
    if _is_ne_str(sp.get("before_put_rule")):
        chk_star_fn(sp["before_put_rule"], {"old", "card", "actor", "op", "dicts"}, f"对象 '{on}' before_put_rule")
        ecnt += 1

    trans = sp["transitions"] if isinstance(sp.get("transitions"), dict) else {}
    if trans and not sdecl:
        errors.append(f"对象 '{on}' 声明了 transitions 但缺少 statuses")
    for sf, stos in trans.items():
        if not _is_ne_str(sf) or not isinstance(stos, list) or any(not _is_ne_str(st) for st in stos):
            errors.append(f"对象 '{on}' transitions.{sf} 须为非空状态字符串列表")
            continue
        if sdecl and (sf not in sdecl or any(st not in sdecl for st in stos)):
            errors.append(f"对象 '{on}' transitions 引用未声明状态")

    if "artifact_paths" in sp and isinstance(sp["artifact_paths"], list):
        for ap_t in sp["artifact_paths"]:
            ap_norm = (_strip_dot_slash(re.sub(r"\{[A-Za-z_][A-Za-z0-9_]*\}", "x", ap_t.strip())) if isinstance(ap_t, str) else "")
            if not isinstance(ap_t, str) or not _is_safe_rel_path(ap_norm):
                errors.append(f"对象 '{on}' artifact_paths 模板 '{ap_t}' 非法（须为作用域内安全相对路径模板）")

    tguards = sp["transition_guards"] if isinstance(sp.get("transition_guards"), dict) else {}
    if tguards and not sdecl:
        errors.append(f"对象 '{on}' 声明了 transition_guards 但缺少 statuses")
    for ek, gitems in tguards.items():
        if not isinstance(gitems, list):
            errors.append(f"对象 '{on}' transition_guards.{ek} 须为断言列表")
        if not isinstance(ek, str) or "->" not in ek:
            errors.append(f"对象 '{on}' transition_guards 键 '{ek}' 须为 'from->to' 格式")
        elif sdecl:
            ef, et = (x.strip() for x in ek.split("->", 1))
            if (ef != "*" and ef not in sdecl) or (et != "*" and et not in sdecl):
                errors.append(f"对象 '{on}' transition_guards '{ek}' 引用未声明状态")

    guard_groups = [("guard", [x for gs in tguards.values() if isinstance(gs, list) for x in gs]),
        ("inv", sp["invariants"] if isinstance(sp.get("invariants"), list) else [])]
    for fk_t, gitems in guard_groups:
        alw_ctx = {"old", "card", "actor", "dicts"} if fk_t == "guard" else {"card", "actor", "dicts"}
        for gi in gitems:
            if not isinstance(gi, dict) or (not _is_ne_str(gi.get("expr")) and not _is_ne_str(gi.get("rule"))):
                errors.append(f"对象 '{on}' 断言须声明字符串 expr 或 rule")
                continue
            if "msg" in gi and not isinstance(gi["msg"], str):
                errors.append(f"对象 '{on}' 断言 msg 须为字符串")
            if "hook" in gi:
                if not _is_ne_str(gi["hook"]) or not _is_safe_rel_path(str(gi["hook"]).strip()):
                    errors.append(f"对象 '{on}' 转移守卫 hook 路径 '{gi.get('hook')}' 非法")
                else:
                    hrefs.append(str(gi["hook"]).strip())
            ecnt += 1
            if _is_ne_str(gi.get("rule")):
                chk_star_fn(gi["rule"], alw_ctx, f"对象 '{on}' 断言")
            if _is_ne_str(gi.get("expr")):
                try:
                    _lint_expr_refs(compile_and_check_expr(gi["expr"]), objects, d_ns, strict_f, f"对象 '{on}' 断言", errors, card_ot=on)
                except ExprError as exc:
                    errors.append(f"对象 '{on}' 断言非法（{exc.code}）：{exc.message}")
    return ecnt


def _lint_gate_assert_list(
    container: Dict[str, Any],
    ctx_prefix: str,
    assert_lbl: str,
    *,
    objects: Dict[str, Any],
    d_ns: Dict[str, Any],
    strict_f: bool,
    pkg_flds: Optional[Set[str]],
    chk_star_fn: Any,
    errors: List[str],
) -> int:
    if "asserts" in container and not isinstance(container["asserts"], list):
        errors.append(f"{ctx_prefix} asserts 须为列表")
    cnt = 0
    for asrt in container["asserts"] if isinstance(container.get("asserts"), list) else []:
        if not isinstance(asrt, dict) or (not _is_ne_str(asrt.get("expr")) and not _is_ne_str(asrt.get("rule"))):
            errors.append(f"{assert_lbl}须声明字符串 expr 或 rule")
            continue
        if "msg" in asrt and not isinstance(asrt["msg"], str):
            errors.append(f"{assert_lbl} msg 须为字符串")
        cnt += 1
        if _is_ne_str(asrt.get("rule")):
            chk_star_fn(asrt["rule"], {"cards", "pkg", "dicts"}, assert_lbl)
        if _is_ne_str(asrt.get("expr")):
            try:
                _lint_expr_refs(compile_and_check_expr(asrt["expr"]), objects, d_ns, strict_f, assert_lbl, errors, pkg_fields=pkg_flds)
            except ExprError as exc:
                errors.append(f"{assert_lbl}非法（{exc.code}）：{exc.message}")
    return cnt


def _lint_gate_spec(
    g: Any, *, objects: Dict[str, Any], d_ns: Dict[str, Any], strict_f: bool, pkg_flds: Optional[Set[str]],
    gidx: Dict[str, int], chk_star_fn: Any, errors: List[str], rrefs: List[str], hrefs: List[str],
) -> int:
    ecnt = 0
    if not isinstance(g, dict):
        errors.append("gates[] 元素须为映射字典")
        return 0
    raw_gid = g.get("id")
    gid = raw_gid.strip() if isinstance(raw_gid, str) else ""
    if not isinstance(raw_gid, str) or not gid or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,31}", gid):
        errors.append(f"门禁编号 '{raw_gid}' 非法（须为匹配 ^[A-Za-z][A-Za-z0-9_-]{{0,31}}$ 的字符串）")
    lbl_gid = gid or "?"
    if set(g.keys()) - _ALLOWED_GATE_KEYS:
        errors.append(f"门禁 {lbl_gid} 存在未知配置键：{sorted(set(g.keys()) - _ALLOWED_GATE_KEYS)}")
    for sk in _GATE_STR_KEYS:
        if sk in g and (not isinstance(g[sk], str) or (sk != "description" and not g[sk].strip())):
            errors.append(f"门禁 {lbl_gid} 字段 '{sk}' 须为非空字符串")
    for bk in _GATE_BOOL_KEYS:
        if bk in g and not isinstance(g[bk], bool):
            errors.append(f"门禁 {lbl_gid} 字段 '{bk}' 须为布尔值")
    for lk in _GATE_LIST_STR_KEYS:
        if lk in g and (not isinstance(g[lk], list) or any(not _is_ne_str(x) for x in g[lk])):
            errors.append(f"门禁 {lbl_gid} 字段 '{lk}' 须为非空字符串列表")
    if "gate_scope" in g and isinstance(g["gate_scope"], str) and g["gate_scope"] not in ("instance", "package"):
        errors.append(f"门禁 {lbl_gid} gate_scope '{g['gate_scope']}' 非法（可选：instance | package）")
    if "enforcement" in g and isinstance(g["enforcement"], str) and g["enforcement"].strip() not in _SUPPORTED_GATE_ENFORCEMENTS:
        errors.append(f"门禁 {lbl_gid} enforcement '{g['enforcement']}' 非法（可选：enforce | warn_only）")
    if isinstance(g.get("enforcement"), str) and g["enforcement"].strip() == "warn_only" and (g.get("freeze_on_signoff") is True or g.get("human_signoff_required") is True):
        errors.append(f"门禁 {lbl_gid} 开启 freeze_on_signoff 或 human_signoff_required 时禁止设置 enforcement='warn_only'")
    if "review_mode" in g and isinstance(g["review_mode"], str) and g["review_mode"] not in ("subagent_blind", "self_checklist", "human_direct"):
        errors.append(f"门禁 {lbl_gid} review_mode '{g['review_mode']}' 非法")

    for ro in [*(g["required_objects"] if isinstance(g.get("required_objects"), list) else []), *(g["target_types"] if isinstance(g.get("target_types"), list) else [])]:
        if isinstance(ro, str) and ro not in objects:
            errors.append(f"门禁 {lbl_gid} 引用未声明对象 '{ro}'")
    for ig in g["inherit_pass_from"] if isinstance(g.get("inherit_pass_from"), list) else []:
        if isinstance(ig, str) and (ig not in gidx or ig == gid):
            errors.append(f"门禁 {lbl_gid} inherit_pass_from 引用非法门禁 '{ig}'")

    if "status_in" in g:
        if not isinstance(g["status_in"], dict):
            errors.append(f"门禁 {lbl_gid} status_in 须为映射字典")
        else:
            for ot, asts in g["status_in"].items():
                if not _is_ne_str(ot) or not isinstance(asts, list) or not asts or any(not _is_ne_str(s) for s in asts):
                    errors.append(f"门禁 {lbl_gid} status_in.{ot} 须为非空状态字符串列表")
                elif ot not in objects:
                    errors.append(f"门禁 {lbl_gid} status_in 引用未声明对象 '{ot}'")
                elif isinstance(objects[ot].get("statuses"), list) and objects[ot]["statuses"]:
                    decl_sts = {str(x) for x in objects[ot]["statuses"]}
                    if any(s not in decl_sts for s in asts):
                        errors.append(f"门禁 {lbl_gid} status_in 引用 '{ot}' 未声明状态")

    if "covered_by" in g:
        if not isinstance(g["covered_by"], list):
            errors.append(f"门禁 {lbl_gid} covered_by 须为列表")
        else:
            for cb in g["covered_by"]:
                if not isinstance(cb, dict):
                    errors.append(f"门禁 {lbl_gid} covered_by 元素须为映射字典")
                    continue
                _check_cov(cb.get("every"), objects, errors, f"{lbl_gid}.every")
                _check_cov(cb.get("by"), objects, errors, f"{lbl_gid}.by")

    raw_qp = g.get("question_policy", "H")
    if isinstance(raw_qp, str) and raw_qp != "H":
        match = re.fullmatch(r"D->([A-Za-z0-9_-]+)", raw_qp)
        if not match or match.group(1) not in gidx or (gid in gidx and gidx[match.group(1)] <= gidx[gid]):
            errors.append(f"门禁 {lbl_gid} question_policy '{raw_qp}' 非法")

    if "rubric" in g and isinstance(g["rubric"], str) and g["rubric"].strip():
        if not _is_safe_rel_path(g["rubric"]):
            errors.append(f"门禁 {lbl_gid} rubric 路径 '{g['rubric']}' 非法")
        else:
            rrefs.append(g["rubric"])
    if "hooks" in g:
        _lint_hook_list(g["hooks"], f"门禁 {lbl_gid}", errors, hrefs)
    ecnt += _lint_gate_assert_list(
        g, f"门禁 {lbl_gid}", f"门禁 {lbl_gid} 断言", objects=objects, d_ns=d_ns,
        strict_f=strict_f, pkg_flds=pkg_flds, chk_star_fn=chk_star_fn, errors=errors,
    )
    if "conditional_checks" in g and not isinstance(g["conditional_checks"], list):
        errors.append(f"门禁 {lbl_gid} conditional_checks 须为列表")
    for cd in g["conditional_checks"] if isinstance(g.get("conditional_checks"), list) else []:
        if not isinstance(cd, dict) or not _is_ne_str(cd.get("when")):
            errors.append(f"门禁 {lbl_gid} conditional_checks 缺少字符串 when")
            continue
        if set(cd.keys()) - _ALLOWED_COND_KEYS:
            errors.append(f"门禁 {lbl_gid} conditional_checks 存在未知配置键：{sorted(set(cd.keys()) - _ALLOWED_COND_KEYS)}")
        ecnt += 1
        try:
            _lint_expr_refs(compile_and_check_expr(cd["when"]), objects, d_ns, strict_f, f"门禁 {lbl_gid} when", errors, pkg_fields=pkg_flds)
        except ExprError as exc:
            errors.append(f"门禁 {lbl_gid} when 非法：{exc.message}")
        if "required_objects" in cd:
            if not isinstance(cd["required_objects"], list) or any(not _is_ne_str(x) for x in cd["required_objects"]):
                errors.append(f"门禁 {lbl_gid} 条件 required_objects 须为非空字符串列表")
            else:
                for ro in cd["required_objects"]:
                    if ro not in objects:
                        errors.append(f"门禁 {lbl_gid} 引用未声明对象 '{ro}'")
        if "rubric" in cd:
            if not _is_ne_str(cd["rubric"]) or not _is_safe_rel_path(cd["rubric"]):
                errors.append(f"门禁 {lbl_gid} 条件 rubric 路径 '{cd.get('rubric')}' 非法")
            else:
                rrefs.append(cd["rubric"])
        if "hooks" in cd:
            _lint_hook_list(cd["hooks"], f"门禁 {lbl_gid} 条件", errors, hrefs)
        ecnt += _lint_gate_assert_list(
            cd, f"门禁 {lbl_gid} 条件", f"门禁 {lbl_gid} 条件断言", objects=objects, d_ns=d_ns,
            strict_f=strict_f, pkg_flds=pkg_flds, chk_star_fn=chk_star_fn, errors=errors,
        )
    return ecnt


def _lint_views(vcfg: Dict[str, Any], errors: List[str]) -> int:
    ecnt = 0
    if "bases" in vcfg:
        if not isinstance(vcfg["bases"], list):
            errors.append("views.bases 须为列表")
        else:
            for b_it in vcfg["bases"]:
                if (
                    not isinstance(b_it, dict)
                    or not _is_ne_str(b_it.get("file"))
                    or "/" in str(b_it["file"])
                    or not str(b_it["file"]).endswith(".base")
                    or not isinstance(b_it.get("spec"), dict)
                ):
                    errors.append("views.bases 元素须含单文件名 file (*.base) 与 spec 字典")
                elif "sync_to_sibling_volumes" in b_it:
                    if not isinstance(b_it["sync_to_sibling_volumes"], list):
                        errors.append("views.bases.sync_to_sibling_volumes 须为列表")
                    else:
                        for s in b_it["sync_to_sibling_volumes"]:
                            if not isinstance(s, dict) or not _is_ne_str(s.get("volume_suffix")):
                                errors.append("views.bases.sync_to_sibling_volumes 元素须含非空 volume_suffix")
                            elif set(s.keys()) - _ALLOWED_VIEW_SIBLING_KEYS:
                                errors.append(f"views.bases.sync_to_sibling_volumes 存在未知键：{sorted(set(s.keys()) - _ALLOWED_VIEW_SIBLING_KEYS)}")
                            else:
                                for dir_k in ("projection_dir", "system_dir"):
                                    if dir_k in s and (not _is_ne_str(s[dir_k]) or not _is_safe_rel_path(str(s[dir_k]).strip())):
                                        errors.append(f"views.bases.sync_to_sibling_volumes.{dir_k} 须为安全相对路径")
    if "root_index" in vcfg:
        ri = vcfg["root_index"]
        if (not isinstance(ri, dict) or not _is_ne_str(ri.get("title")) or not isinstance(ri.get("sections"), list) or not ri["sections"]):
            errors.append("views.root_index 须含非空 title 与 sections 列表")
        else:
            if "file" in ri and (not _is_ne_str(ri["file"]) or "/" in str(ri["file"]) or not _is_safe_rel_path(str(ri["file"]))):
                errors.append("views.root_index.file 须为安全根单文件名")
            for sec in ri["sections"]:
                if (
                    not isinstance(sec, dict)
                    or not _is_ne_str(sec.get("heading"))
                    or not isinstance(sec.get("columns"), list)
                    or not sec["columns"]
                    or not isinstance(sec.get("rows"), list)
                    or not sec["rows"]
                ):
                    errors.append("views.root_index.sections 元素须含非空 heading、columns 与 rows")
                    continue
                for rw in sec["rows"]:
                    if (
                        not isinstance(rw, dict)
                        or not _is_ne_str(rw.get("when"))
                        or not isinstance(rw.get("cells"), list)
                        or len(rw["cells"]) != len(sec["columns"])
                    ):
                        errors.append(f"views.root_index 章节 '{sec.get('heading')}' 行规则须含 when 且 cells 列数匹配 columns")
                        continue
                    ecnt += 1
                    try:
                        compile_and_check_expr(str(rw["when"]))
                    except ExprError as exc:
                        errors.append(f"views.root_index 表达式非法（{exc.code}）：{exc.message}")
    return ecnt


def _lint_cartridge_files(
    domain_dir: Path,
    *,
    require_full_cartridge: bool,
    rrefs: List[str],
    hrefs: List[str],
    errors: List[str],
    warnings: List[str],
    metrics: Dict[str, Any],
) -> None:
    ag = domain_dir / "AGENTS.md"
    if ag.is_symlink():
        errors.append("AGENTS.md 禁止使用符号链接")
    elif ag.is_file():
        bsz = len(ag.read_bytes())
        metrics["agents_md_bytes"] = bsz
        if bsz > MAX_AGENTS_BYTES:
            errors.append(f"AGENTS.md 字节超限（{bsz} > {MAX_AGENTS_BYTES}）")
    elif require_full_cartridge:
        errors.append("缺少 AGENTS.md")

    for rb in sorted(set(rrefs)):
        rp = domain_dir / rb
        if rp.is_symlink():
            errors.append(f"评分表 {rb} 禁止使用符号链接")
        elif not rp.is_file():
            (errors if require_full_cartridge else warnings).append(f"门禁评分表缺失：{rb}")
        elif len(rp.read_text("utf-8").splitlines()) > MAX_RUBRIC_LINES:
            errors.append(f"评分表 {rb} 超过 {MAX_RUBRIC_LINES} 行")

    if (domain_dir / "rubrics").is_dir():
        for rp in sorted((domain_dir / "rubrics").glob("*.md")):
            if rp.is_symlink():
                errors.append(f"评分表 rubrics/{rp.name} 禁止使用符号链接")
            elif len(rp.read_text("utf-8").splitlines()) > MAX_RUBRIC_LINES:
                msg = f"评分表 rubrics/{rp.name} 超过 {MAX_RUBRIC_LINES} 行"
                if msg not in errors:
                    errors.append(msg)

    for hk in sorted(set(hrefs)):
        hp = domain_dir / hk
        if hp.is_symlink():
            errors.append(f"门禁只读探针 {hk} 禁止使用符号链接")
        elif require_full_cartridge and not hp.is_file():
            errors.append(f"门禁只读探针缺失：{hk}")

    sfs = sorted((domain_dir / "skills").glob("*/SKILL.md")) if (domain_dir / "skills").is_dir() else []
    metrics["skill_count"] = len(sfs)
    if require_full_cartridge and not sfs:
        errors.append("至少需 1 张 skills/*/SKILL.md")
    for sk in sfs:
        if sk.is_symlink():
            errors.append(f"技能卡 {sk.parent.name}/SKILL.md 禁止使用符号链接")
        elif len(sk.read_text("utf-8").splitlines()) > MAX_SKILL_LINES:
            errors.append(f"技能卡 {sk.parent.name}/SKILL.md 超过 {MAX_SKILL_LINES} 行")

    for sub_d, pat in (("schema", "*.yaml"), ("rubrics", "*.md"), ("usecases", "*.md"), ("rules", "*.md")):
        sub_path = domain_dir / sub_d
        if sub_path.is_dir():
            for fp in sorted(sub_path.glob(pat)):
                if "_" in fp.stem:
                    errors.append(f"{sub_d}/{fp.name} 文档连接符须使用 '-'，禁止使用 '_'")
    for sk in sfs:
        if "_" in sk.parent.name:
            errors.append(f"skills/{sk.parent.name} 目录连接符须使用 '-'，禁止使用 '_'")

    if (domain_dir / "rules").is_dir():
        rfs = sorted((domain_dir / "rules").glob("*.md"))
        metrics["rule_count"] = len(rfs)
        for rf in rfs:
            if rf.is_symlink():
                errors.append(f"rules/{rf.name} 禁止使用符号链接")
            elif len(rf.read_text("utf-8").splitlines()) > MAX_RULE_LINES:
                errors.append(f"rules/{rf.name} 超过 {MAX_RULE_LINES} 行")


def lint_domain_config(
    cfg: Dict[str, Any],
    *,
    domain_dir: Optional[Path] = None,
    require_full_cartridge: bool = False,
    pre_errors: Optional[List[str]] = None,
    pre_metrics: Optional[Dict[str, Any]] = None,
) -> LintReport:
    """Validate an assembled domain contract configuration and optional cartridge files."""
    errors: List[str] = list(pre_errors or [])
    warnings: List[str] = []
    metrics: Dict[str, Any] = dict(pre_metrics or {})

    if not isinstance(cfg.get("schema_version"), str) or cfg.get("schema_version") not in COMPAT_SCHEMA_VERSIONS:
        errors.append(f"schema_version 非法：{cfg.get('schema_version')!r}")
    raw_did, raw_alias = cfg.get("domain_id"), cfg.get("cli_alias")
    did = raw_did.strip() if isinstance(raw_did, str) else ""
    alias = raw_alias.strip() if isinstance(raw_alias, str) else ""
    if not isinstance(raw_did, str) or not did or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", did):
        errors.append(f"domain_id 非法：{raw_did!r}")
    if not isinstance(raw_alias, str) or not alias or not re.fullmatch(r"[a-z][a-z0-9_-]*", alias):
        errors.append(f"cli_alias 非法：{raw_alias!r}")
    if "title" in cfg and cfg["title"] is not None and not isinstance(cfg["title"], str):
        errors.append("title 须为字符串")
    if "workflow_topology" in cfg and not _is_ne_str(cfg["workflow_topology"]):
        errors.append("workflow_topology 须为非空字符串")
    if "strict_fields" in cfg and not isinstance(cfg["strict_fields"], bool):
        errors.append("strict_fields 须为布尔值")

    sys_dir, zones = _lint_layout_and_storage(cfg, errors)

    objects = cfg.get("objects") if isinstance(cfg.get("objects"), dict) and cfg.get("objects") else {}
    if not objects:
        errors.append("契约须声明非空 objects 字典")
    strict_f = cfg.get("strict_fields") if isinstance(cfg.get("strict_fields"), bool) else False
    d_ns = cfg.get("dicts") if isinstance(cfg.get("dicts"), dict) else {}
    has_pkg = any(isinstance(sp, dict) and sp.get("role") == "package" for sp in objects.values())
    pkg_flds: Optional[Set[str]] = (
        set().union(*(_obj_fields(sp) for sp in objects.values() if isinstance(sp, dict) and sp.get("role") == "package"))
        | {"members", "all_members", "by_type", "by_field"}
        if has_pkg
        else None
    )

    prefs: Dict[str, Tuple[str, str]] = {}
    ecnt = 0
    rrefs: List[str] = []
    hrefs: List[str] = []
    star_prog = StarProgram(constants={}, functions={})
    if _is_ne_str(cfg.get("star_rules_src")):
        try:
            star_prog = compile_and_check_starlark(str(cfg["star_rules_src"]))
        except ExprError as exc:
            errors.append(f"schema/rules.star 校验失败（{exc.code}）：{exc.message}")

    def _chk_star_fn(rname: Any, alw_p: Set[str], lbl: str) -> None:
        if not _is_ne_str(rname):
            errors.append(f"{lbl} rule 须为非空函数名字符串")
            return
        fn_s = str(rname).strip()
        if fn_s not in star_prog.functions:
            errors.append(f"{lbl} 引用了 schema/rules.star 中不存在的函数 '{fn_s}'")
            return
        fdef = star_prog.functions[fn_s]
        bad_p = [p for p in fdef.params if p not in fdef.defaults and p not in alw_p]
        if bad_p:
            errors.append(f"{lbl} 规则函数 '{fn_s}' 参数 {bad_p} 不在允许上下文 {sorted(alw_p)} 内")

    for on, sp in objects.items():
        ecnt += _lint_object_spec(
            on, sp, objects=objects, d_ns=d_ns, strict_f=strict_f, sys_dir=sys_dir,
            zones=zones, prefs=prefs, chk_star_fn=_chk_star_fn, errors=errors, warnings=warnings, hrefs=hrefs,
        )

    da_check = (cfg.get("layout") or {}).get("decision_archive") if isinstance(cfg.get("layout"), dict) else None
    if isinstance(da_check, dict) and da_check:
        da_pfx_c = str(da_check.get("prefix") or "").strip().upper()
        da_dt_c = str(da_check.get("doc_type") or "").strip()
        if da_pfx_c and da_pfx_c in prefs:
            errors.append(f"decision_archive.prefix '{da_pfx_c}' 与业务对象 '{prefs[da_pfx_c][0]}' 的 prefix 冲突")
        if da_dt_c and da_dt_c in objects:
            errors.append(f"decision_archive.doc_type '{da_dt_c}' 与业务对象 '{da_dt_c}' 类型名冲突")

    raw_gates = cfg.get("gates")
    if not isinstance(raw_gates, list) or not raw_gates:
        errors.append("契约须至少声明 1 道门禁")
        gates: List[Any] = []
    else:
        gates = raw_gates
    gorder = topological_gate_order([g for g in gates if isinstance(g, dict)], errors)
    gidx = {g: i for i, g in enumerate(gorder)}
    for g in gates:
        ecnt += _lint_gate_spec(
            g, objects=objects, d_ns=d_ns, strict_f=strict_f, pkg_flds=pkg_flds,
            gidx=gidx, chk_star_fn=_chk_star_fn, errors=errors, rrefs=rrefs, hrefs=hrefs,
        )
    if gorder:
        g_map_s = {str(g.get("id") or "").strip(): g for g in gates if isinstance(g, dict)}
        dep_t = {str(d) for g in g_map_s.values() for d in (g.get("depends_on") or []) if str(d).strip()}
        sink_ids = [gid for gid in gorder if gid not in dep_t] or [gorder[-1]]
        for sid_g in sink_ids:
            gs_s = g_map_s.get(sid_g) or {}
            if str(gs_s.get("enforcement") or "").strip() == "warn_only":
                errors.append(f"出口汇点门禁 '{sid_g}' 禁止设置为 enforcement='warn_only'（每条交付链路须至少保留 1 道硬门禁）")

    gate_lows = {gk.lower() for gk in gidx}
    for sfn in sorted(star_prog.functions):
        if sfn == "before_put":
            _chk_star_fn(sfn, {"old", "card", "actor", "op", "dicts"}, "rules.star 'before_put'")
            ecnt += 1
        elif sfn.startswith("before_put_"):
            sot_b = sfn[11:]
            if sot_b not in objects:
                errors.append(f"schema/rules.star 约定函数 '{sfn}' 引用未声明对象 '{sot_b}'")
            else:
                _chk_star_fn(sfn, {"old", "card", "actor", "op", "dicts"}, f"rules.star '{sfn}'")
            ecnt += 1
        elif sfn.startswith("invariant_"):
            sot = sfn[10:]
            if sot not in objects:
                errors.append(f"schema/rules.star 约定函数 '{sfn}' 引用未声明对象 '{sot}'")
            else:
                _chk_star_fn(sfn, {"card", "actor", "dicts"}, f"rules.star '{sfn}'")
            ecnt += 1
        elif sfn.startswith("guard_"):
            matched_ot = next((ot for ot in sorted(objects, key=len, reverse=True) if sfn.startswith(f"guard_{ot}_to_")), "")
            if not matched_ot:
                errors.append(f"schema/rules.star 约定守卫 '{sfn}' 未匹配任何已声明对象的 'guard_<object>_to_<status>' 格式")
            else:
                tst = sfn[len(f"guard_{matched_ot}_to_") :]
                ost = [str(x) for x in ((objects[matched_ot] or {}).get("statuses") or ["active"])]
                if tst not in ost:
                    errors.append(f"schema/rules.star 约定守卫 '{sfn}' 引用对象 '{matched_ot}' 未声明状态 '{tst}'")
                _chk_star_fn(sfn, {"old", "card", "actor", "dicts"}, f"rules.star '{sfn}'")
            ecnt += 1
        elif sfn.startswith("gate_"):
            if sfn[5:].lower() not in gate_lows:
                errors.append(f"schema/rules.star 约定门禁函数 '{sfn}' 未匹配已声明门禁编号")
            else:
                _chk_star_fn(sfn, {"cards", "pkg", "dicts"}, f"rules.star '{sfn}'")
            ecnt += 1

    vcfg = cfg.get("views") if isinstance(cfg.get("views"), dict) else {}
    if vcfg:
        ecnt += _lint_views(vcfg, errors)

    metrics.update({"expr_count": ecnt, "star_func_count": len(star_prog.functions), "object_count": len(objects), "gate_count": len(gates)})
    if domain_dir is not None and domain_dir.is_dir():
        _lint_cartridge_files(domain_dir, require_full_cartridge=require_full_cartridge,
            rrefs=rrefs, hrefs=hrefs, errors=errors, warnings=warnings, metrics=metrics)
    errors = list(dict.fromkeys(errors))
    return LintReport(ok=not errors, domain_id=did, cli_alias=alias, errors=errors, warnings=warnings, metrics=metrics, gate_order=gorder)


def load_and_lint_domain(domain_dir: Path, *, require_full_cartridge: bool = False) -> Tuple[Dict[str, Any], LintReport]:
    """Load and lint pure v3 DOMAIN.md + schema/*.yaml contract."""
    dmd = domain_dir / "DOMAIN.md"
    if dmd.is_symlink():
        raise SchemaLintError("E_CONTRACT_SYMLINK", "契约入口 DOMAIN.md 禁止使用符号链接")
    if dmd.is_file():
        errs: List[str] = []
        mets: Dict[str, Any] = {"contract_format": "v3"}
        cfg = _assemble_v3(domain_dir, errs, mets)
        rep = lint_domain_config(cfg, domain_dir=domain_dir, require_full_cartridge=require_full_cartridge, pre_errors=errs, pre_metrics=mets)
        cfg["_domain_root"] = str(domain_dir.resolve())
        return cfg, rep
    raise SchemaLintError("E_CONTRACT_MISSING", f"未找到 {KERNEL_SCHEMA_VERSION} 契约入口 DOMAIN.md + schema/")
