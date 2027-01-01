#!/usr/bin/env python3
"""Single-file Domain Blueprint compiler & anti-drift lock (`./gewu forge compile`).

Compiles `<Domain>/blueprint.yaml` (single declarative source of truth with Trait macros)
into sealed-kernel compatible `schema/{layout,meta,lifecycle,gates,views,<dict>}.yaml`
and `schema/rules.star` strictly within sealed `kernel/schema.py` line budgets, while
leaving `runtime/kernel/*` 100% untouched.
"""
from __future__ import annotations

import argparse
import ast
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import sys as _sys
_FG_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_FG_ROOT / 'runtime'), str(_FG_ROOT)):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
import re
import sys
import tempfile
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

COMPILED_HEADER_PREFIX = "# gewu-compiled-from: blueprint.yaml"
COMPILED_HEADER_RE = re.compile(
    r"^# gewu-compiled-from: blueprint\.yaml \| bp_sha16=([0-9a-f]{16}) \| content_sha16=([0-9a-f]{16})\s*$"
)

MAX_LINES_BY_SCHEMA_FILE: Dict[str, int] = {
    "layout.yaml": 120,
    "meta.yaml": 340,
    "lifecycle.yaml": 140,
    "gates.yaml": 160,
    "views.yaml": 140,
}

LAYOUT_SYSTEM_PRESETS: Dict[str, Dict[str, Any]] = {
    "standard": {
        "system_dir": "90-system",
        "cold_dir": "_inactive",
        "system_subdirs": ["assets", "decisions", "history/retired", "logs", "state", "tmp"],
        "snapshot_ignore_dirs": ["archives", "tmp"],
        "decision_archive": {"subdir": "decisions", "prefix": "DEC", "doc_type": "decision"},
    },
    "minimal": {
        "system_dir": "90-system",
        "cold_dir": "_inactive",
        "system_subdirs": ["decisions", "history/retired", "logs", "state", "tmp"],
        "snapshot_ignore_dirs": ["archives", "tmp"],
        "decision_archive": {"subdir": "decisions", "prefix": "DEC", "doc_type": "decision"},
    },
}

LIFECYCLE_ONLY_KEYS_ORDER: Tuple[str, ...] = (
    "transitions", "transition_guards", "invariants",
    "append_only_statuses", "append_section", "immutable_fields", "managed_fields",
    "admin_gated_values", "trash_forbidden_statuses", "trash_forbidden_error",
    "trash_protected_field_values", "delete_allowed_statuses", "allow_delete",
    "immutable_body", "lifecycle_protection", "permanent_retirement",
)
LIFECYCLE_ONLY_KEYS = frozenset(LIFECYCLE_ONLY_KEYS_ORDER)
BLUEPRINT_OBJECT_META_SKIP = frozenset({"traits", "trait_options"}) | LIFECYCLE_ONLY_KEYS
SUPPORTED_TRAITS = frozenset({
    "no_placeholder",
    "settled_guard",
    "title_seq_prefix",
    "sliced_source",
    "slice_cited",
    "package_closure",
    "ticket_bucketed",
})


class BlueprintError(ValueError):
    def __init__(self, code: str, message: str, *, details: Optional[List[str]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or []


def _sha16(data: bytes | str) -> str:
    raw = data if isinstance(data, bytes) else data.encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _atomic_write_text(path: Path, text: str) -> None:
    if path.is_symlink() or (path.parent.exists() and path.parent.is_symlink()):
        raise BlueprintError("E_SYMLINK_REFUSED", f"拒绝写入符号链接路径：{path.name}")
    target_mode = 0o644
    if path.exists() and not path.is_symlink() and path.is_file():
        try:
            old_mode = path.stat().st_mode & 0o777
            if old_mode & 0o111:
                target_mode = old_mode
        except OSError:
            target_mode = 0o644
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".gw-bp-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(text.replace("\r\n", "\n").encode("utf-8"))
            fp.flush()
            os.fsync(fp.fileno())
        os.chmod(tmp, target_mode)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


# === PURE STDLIB YAML PARSER (WITH BLOCK SCALARS `|` / `|-`) ===


def _strip_comment(line: str) -> str:
    in_s = in_d = esc = False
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
    in_s = in_d = esc = False
    dep_b = dep_m = 0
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
    raise BlueprintError("E_BLUEPRINT_YAML_SYNTAX", f"blueprint.yaml 第 {lno} 行缺少 'key: value'：{text}")


def _split_flow_items(inner: str, lno: int) -> List[str]:
    out: List[str] = []
    cur: List[str] = []
    in_s = in_d = esc = False
    dep_b = dep_m = 0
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
                pt = "".join(cur).strip()
                if pt:
                    out.append(pt)
                cur = []
            else:
                cur.append(ch)
        else:
            cur.append(ch)
    if in_s or in_d or dep_b != 0 or dep_m != 0:
        raise BlueprintError("E_BLUEPRINT_YAML_SYNTAX", f"blueprint.yaml 第 {lno} 行内联集合括号或引号未闭合")
    tl = "".join(cur).strip()
    if tl:
        out.append(tl)
    return out


def _parse_scalar(raw: str, lno: int) -> Any:
    tok = raw.strip()
    if tok == "":
        return ""
    if tok.startswith("["):
        if not tok.endswith("]"):
            raise BlueprintError("E_BLUEPRINT_YAML_SYNTAX", f"第 {lno} 行方括号未闭合")
        inner = tok[1:-1].strip()
        return [_parse_scalar(p, lno) for p in _split_flow_items(inner, lno)] if inner else []
    if tok.startswith("{"):
        if not tok.endswith("}"):
            raise BlueprintError("E_BLUEPRINT_YAML_SYNTAX", f"第 {lno} 行花括号未闭合")
        inner = tok[1:-1].strip()
        if not inner:
            return {}
        mp: Dict[str, Any] = {}
        for item in _split_flow_items(inner, lno):
            k, vs = _split_kv(item, lno)
            mp[k] = _parse_scalar(vs, lno)
        return mp
    if tok.startswith('"'):
        if not (tok.endswith('"') and len(tok) >= 2):
            raise BlueprintError("E_BLUEPRINT_YAML_SYNTAX", f"第 {lno} 行双引号未闭合")
        try:
            return json.loads(tok)
        except json.JSONDecodeError as exc:
            raise BlueprintError("E_BLUEPRINT_YAML_SYNTAX", f"第 {lno} 行双引号转义非法") from exc
    if tok.startswith("'"):
        if not (tok.endswith("'") and len(tok) >= 2):
            raise BlueprintError("E_BLUEPRINT_YAML_SYNTAX", f"第 {lno} 行单引号未闭合")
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


def parse_blueprint_yaml(text: str) -> Dict[str, Any]:
    """Parse blueprint.yaml supporting nested maps, lists, flow collections, and `|`/`|-` block scalars."""
    if "\x00" in text:
        raise BlueprintError("E_BLUEPRINT_YAML_SYNTAX", "YAML 禁止包含 NUL 空字节")
    lines = text.replace("\r\n", "\n").split("\n")
    n = len(lines)
    tokens: List[Tuple[int, int, str]] = []
    idx = 0
    while idx < n:
        lno = idx + 1
        raw = lines[idx]
        cleaned = _strip_comment(raw)
        if not cleaned.strip() or cleaned.strip() == "---":
            idx += 1
            continue
        ws_len = len(cleaned) - len(cleaned.lstrip(" \t"))
        if "\t" in cleaned[:ws_len]:
            raise BlueprintError("E_BLUEPRINT_YAML_SYNTAX", f"第 {lno} 行禁止 Tab 缩进")
        st = cleaned.strip()
        probe = st[2:].strip() if st.startswith("- ") else st
        kv_block: Optional[Tuple[str, str]] = None
        if not probe.startswith(('"', "'", "[", "{")):
            try:
                cand_k, cand_v = _split_kv(probe, lno)
                if cand_v in ("|", "|-", "|+", ">", ">-"):
                    kv_block = (cand_k, cand_v)
            except BlueprintError:
                kv_block = None
        if kv_block is not None:
            bkey, bmode = kv_block
            idx += 1
            blk_lines: List[str] = []
            blk_ind: Optional[int] = None
            while idx < n:
                bl = lines[idx]
                if not bl.strip():
                    blk_lines.append("")
                    idx += 1
                    continue
                bind = len(bl) - len(bl.lstrip(" "))
                if bind <= ws_len:
                    break
                if blk_ind is None:
                    blk_ind = bind
                blk_lines.append(bl[min(bind, blk_ind) :])
                idx += 1
            joined = ("\n" if bmode.startswith("|") else " ").join(blk_lines)
            if bmode.endswith("-"):
                joined = joined.rstrip("\n")
            else:
                joined = joined.rstrip("\n") + ("\n" if joined.strip() else "")
            pfx = "- " if st.startswith("- ") else ""
            tokens.append((lno, ws_len, f"{pfx}{json.dumps(bkey, ensure_ascii=False)}: {json.dumps(joined, ensure_ascii=False)}"))
            continue
        tokens.append((lno, ws_len, st))
        idx += 1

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
                raise BlueprintError("E_BLUEPRINT_YAML_SYNTAX", f"第 {lno} 行缩进异常")
            if cnt.startswith("- ") or cnt == "-":
                break
            k, vs = _split_kv(cnt, lno)
            i += 1
            if k in mp:
                raise BlueprintError("E_BLUEPRINT_YAML_SYNTAX", f"第 {lno} 行存在重复键 '{k}'")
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
                raise BlueprintError("E_BLUEPRINT_YAML_SYNTAX", f"第 {lno} 行列表缩进异常")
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
                except BlueprintError:
                    is_kv = False
            if is_kv:
                k, v = _split_kv(rest, lno)
                d: Dict[str, Any] = {}
                if v == "":
                    if i < len(tokens) and tokens[i][1] > key_col:
                        d[k], i = p_blk(i, tokens[i][1])
                    elif i < len(tokens) and tokens[i][1] > list_ind and (
                        tokens[i][2].startswith("- ") or tokens[i][2] == "-"
                    ):
                        d[k], i = p_blk(i, tokens[i][1])
                    else:
                        d[k] = {}
                else:
                    d[k] = _parse_scalar(v, lno)
                if i < len(tokens) and tokens[i][1] > list_ind:
                    extra, i = p_map(i, tokens[i][1])
                    d.update(extra)
                arr.append(d)
            else:
                arr.append(_parse_scalar(rest, lno))
        return arr, i

    parsed, nxt = p_map(0, tokens[0][1])
    if nxt < len(tokens):
        raise BlueprintError("E_BLUEPRINT_YAML_SYNTAX", f"第 {tokens[nxt][0]} 行存在未解析尾部内容")
    return parsed


# === COMPACT DETERMINISTIC YAML EMITTER (STRICTLY WITHIN KERNEL LINE BUDGETS) ===


def _is_scalar(v: Any) -> bool:
    return v is None or isinstance(v, (bool, int, float, str))


def _fmt_scalar(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    return json.dumps(str(v), ensure_ascii=False)


def _fmt_key(k: str) -> str:
    s = str(k)
    if re.fullmatch(r"[A-Za-z0-9_./-]+", s) and s.lower() not in ("true", "false", "null"):
        return s
    return json.dumps(s, ensure_ascii=False)


def _can_inline(val: Any, *, max_chars: int = 160) -> Optional[str]:
    if _is_scalar(val):
        return _fmt_scalar(val)
    if isinstance(val, list):
        if not val:
            return "[]"
        subs: List[str] = []
        for x in val:
            sx = _can_inline(x, max_chars=max(80, max_chars - 16))
            if sx is None:
                return None
            subs.append(sx)
        s = "[" + ", ".join(subs) + "]"
        return s if len(s) <= max_chars else None
    if isinstance(val, dict):
        if not val:
            return "{}"
        parts: List[str] = []
        for k, v in val.items():
            sub = _can_inline(v, max_chars=max(80, max_chars - 16))
            if sub is None:
                return None
            parts.append(f"{_fmt_key(str(k))}: {sub}")
        s = "{" + ", ".join(parts) + "}"
        return s if len(s) <= max_chars else None
    return None


def emit_compact_yaml(doc: Mapping[str, Any], *, inline_max_chars: int = 160) -> str:
    """Emit clean, deterministic YAML parseable by sealed kernel/schema.py:parse_yaml_text."""
    lines: List[str] = []

    def _emit_map(mp: Mapping[str, Any], ind: int) -> None:
        pad = " " * ind
        for k, v in mp.items():
            ks = _fmt_key(str(k))
            inl = _can_inline(v, max_chars=inline_max_chars)
            if inl is not None and not (ind == 0 and k in ("objects", "gates", "bases", "zones", "partitions") and isinstance(v, (dict, list)) and len(v) > 0):
                lines.append(f"{pad}{ks}: {inl}")
            elif isinstance(v, dict):
                lines.append(f"{pad}{ks}:")
                _emit_map(v, ind + 2)
            elif isinstance(v, list):
                lines.append(f"{pad}{ks}:")
                _emit_list(v, ind + 2)
            else:
                lines.append(f"{pad}{ks}: {_fmt_scalar(v)}")

    def _emit_list(arr: Sequence[Any], ind: int) -> None:
        pad = " " * ind
        for item in arr:
            inl = _can_inline(item, max_chars=inline_max_chars)
            if inl is not None and not (isinstance(item, dict) and "id" in item and "name" in item):
                lines.append(f"{pad}- {inl}")
            elif isinstance(item, dict) and item:
                items_kv = list(item.items())
                k0, v0 = items_kv[0]
                k0s = _fmt_key(str(k0))
                inl0 = _can_inline(v0, max_chars=inline_max_chars)
                if inl0 is not None:
                    lines.append(f"{pad}- {k0s}: {inl0}")
                elif isinstance(v0, dict):
                    lines.append(f"{pad}- {k0s}:")
                    _emit_map(v0, ind + 4)
                elif isinstance(v0, list):
                    lines.append(f"{pad}- {k0s}:")
                    _emit_list(v0, ind + 4)
                else:
                    lines.append(f"{pad}- {k0s}: {_fmt_scalar(v0)}")
                if len(items_kv) > 1:
                    _emit_map(dict(items_kv[1:]), ind + 2)
            elif isinstance(item, list):
                lines.append(f"{pad}-")
                _emit_list(item, ind + 2)
            else:
                lines.append(f"{pad}- {_fmt_scalar(item)}")

    _emit_map(doc, 0)
    return "\n".join(lines) + "\n"


def _attach_compiled_header(body: str, bp_sha16: str) -> str:
    norm = body.replace("\r\n", "\n")
    if not norm.endswith("\n"):
        norm += "\n"
    csha = _sha16(norm)
    return f"{COMPILED_HEADER_PREFIX} | bp_sha16={bp_sha16} | content_sha16={csha}\n{norm}"


# === DECLARATIVE TRAIT MACRO EXPANSION ===


def _dedup_list(items: Sequence[str]) -> List[str]:
    return list(dict.fromkeys(str(x) for x in items if str(x).strip()))


def _expand_traits_and_starlark(
    bp: Mapping[str, Any],
    objects_raw: Mapping[str, Any],
) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    """Expand domain/object traits into schema defaults & Starlark rule hooks."""
    dom_traits = [str(t).strip() for t in (bp.get("traits") or []) if str(t).strip()]
    for t in dom_traits:
        if t not in SUPPORTED_TRAITS:
            raise BlueprintError("E_UNKNOWN_TRAIT", f"未知的域级 Trait '{t}'（支持：{sorted(SUPPORTED_TRAITS)}）")

    expanded_objs: Dict[str, Dict[str, Any]] = {}
    trait_checks_by_hook: Dict[str, List[str]] = {}

    for ot, raw_sp in objects_raw.items():
        if not isinstance(raw_sp, Mapping):
            raise BlueprintError("E_INVALID_OBJECT_SPEC", f"blueprint.yaml 对象 '{ot}' 须为字典")
        sp = copy.deepcopy(dict(raw_sp))
        obj_traits = _dedup_list([*dom_traits, *(sp.get("traits") or [])])
        topts = dict(sp.get("trait_options") or {}) if isinstance(sp.get("trait_options"), Mapping) else {}
        for t in obj_traits:
            if t not in SUPPORTED_TRAITS:
                raise BlueprintError("E_UNKNOWN_TRAIT", f"对象 '{ot}' 声明了未知 Trait '{t}'（支持：{sorted(SUPPORTED_TRAITS)}）")

        sts = [str(s) for s in (sp.get("statuses") or ["active"])]
        settled = [str(s) for s in (sp.get("settled_statuses") or (sts[-1:] if len(sts) > 1 else sts))]

        if "ticket_bucketed" in obj_traits:
            sp.setdefault("status_buckets", {
                s: ("closed" if s in ("done", "closed", "resolved", "rejected", "cancelled") else ("paused" if s in ("paused", "blocked", "on_hold") else "active"))
                for s in sts if s not in ("offline", "retired")
            })
            sp.setdefault("path_template", "{prefix}/{status_bucket}/{id}-{slug}.md")

        if "sliced_source" in obj_traits:
            atts = dict(sp.get("attachments") or {})
            atts.setdefault("slices", {
                "path": "30-slices/{id}",
                "kind": "dir",
                "format": "markdown",
                "allowed_exts": [".md", ".json"],
                "json_index_file": "manifest.json",
                "search_zone": "slices",
            })
            atts.setdefault("figures", {
                "path": "40-figures/{id}",
                "kind": "dir",
                "format": "raw",
                "allowed_exts": [".png", ".jpg", ".jpeg", ".webp", ".svg", ".json"],
                "json_index_file": "figure-index.json",
                "search_zone": "figures",
            })
            sp["attachments"] = atts
            sp.setdefault("subitem_index", {
                "slot": "slices",
                "index_file": "manifest.json",
                "items_key": "slices",
                "id_key": "slice_id",
                "sha_key": "sha256_16",
                "title_key": "heading",
                "summary_key": "summary",
                "search_zone": "slices",
            })

        if "slice_cited" in obj_traits:
            opt_f = _dedup_list([*(sp.get("optional") or []), *(sp.get("optional_fields") or []), "source_citations"])
            if "optional_fields" in sp:
                sp["optional_fields"] = opt_f
            else:
                sp["optional"] = opt_f
            if topts.get("enforce_slice_anchor", False):
                trait_checks_by_hook.setdefault(f"invariant_{ot}", []).append(
                    f'    if card.status in {json.dumps(settled)} and len(card.source_citations) > 0 and not any([matches(c, "(SL-|#^)") for c in card.source_citations]):\n'
                    f'        return "{ot} 定案卡 source_citations 须引用有效切片编号（SL-*）或段落锚点（#^）"'
                )

        if "package_closure" in obj_traits:
            sp.setdefault("role", "package")
            pp = dict(sp.get("package_policy") or {})
            mfs = list(pp.get("member_fields") or ["member_ids"])
            pp["member_fields"] = mfs
            sp["package_policy"] = pp
            if topts.get("enforce_nonempty_on_settled", False) and mfs:
                cond_or = " + ".join(f"len(card.{mf})" for mf in mfs)
                trait_checks_by_hook.setdefault(f"invariant_{ot}", []).append(
                    f'    if card.status in {json.dumps(settled)} and ({cond_or}) == 0:\n'
                    f'        return "交付包 {ot} 进入定案态前至少须挂载 1 张成员卡片"'
                )

        if "no_placeholder" in obj_traits and topts.get("enforce", True):
            bad_toks = list(topts.get("tokens") or ["TBD", "TODO", "待补充"])
            pat = "|".join(re.escape(x) for x in bad_toks)
            trait_checks_by_hook.setdefault(f"invariant_{ot}", []).append(
                f'    if matches(card.title, "({pat})"):\n'
                f'        return "对象 {ot} 标题禁止遗留占位词（{"/".join(bad_toks)}）"'
            )

        if "title_seq_prefix" in obj_traits:
            seq_pat = str(topts.get("title_pattern") or r"^[0-9]{2,3}-\S+")
            trait_checks_by_hook.setdefault(f"invariant_{ot}", []).append(
                f'    if not matches(card.title, {json.dumps(seq_pat)}):\n'
                f'        return "对象 {ot} 标题须满足序号前缀规范（{seq_pat}）"'
            )

        if "settled_guard" in obj_traits:
            min_len = int(topts.get("settled_min_body_len") or 0)
            if min_len > 0:
                trait_checks_by_hook.setdefault(f"invariant_{ot}", []).append(
                    f'    if card.status in {json.dumps(settled)} and len(card.body.strip()) < {min_len}:\n'
                    f'        return "对象 {ot} 定案态正文长度不足 {min_len} 字符"'
                )

        expanded_objs[ot] = sp

    raw_star = str(bp.get("starlark") or bp.get("rules_star") or "").replace("\r\n", "\n").strip()
    if not trait_checks_by_hook:
        return expanded_objs, ([raw_star + "\n"] if raw_star else [])

    # Compose trait-generated checks with any user-defined Starlark hook of the same name
    user_funcs: Set[str] = set()
    if raw_star:
        try:
            st_tree = ast.parse(raw_star)
            user_funcs = {n.name for n in st_tree.body if isinstance(n, ast.FunctionDef)}
        except SyntaxError as exc:
            raise BlueprintError("E_STARLARK_SYNTAX", f"blueprint.yaml starlark 语法错误（L{exc.lineno}）：{exc.msg}") from exc

    rewritten_star = raw_star
    wrappers: List[str] = []
    for hook_name, checks in sorted(trait_checks_by_hook.items()):
        chk_body = "\n".join(checks)
        if hook_name in user_funcs:
            user_alias = f"_bp_user_{hook_name}"
            m_def = re.search(rf"^def\s+{re.escape(hook_name)}\s*\(([^)]*)\)\s*:", rewritten_star, re.M)
            params_str = m_def.group(1).strip() if m_def else "card, dicts"
            call_args = ", ".join(p.split("=", 1)[0].strip() for p in params_str.split(",") if p.strip())
            rewritten_star = re.sub(
                rf"^def\s+{re.escape(hook_name)}\s*\(",
                f"def {user_alias}(",
                rewritten_star,
                count=1,
                flags=re.M,
            )
            wrappers.append(
                f"def {hook_name}({params_str}):\n"
                f"{chk_body}\n"
                f"    return {user_alias}({call_args})\n"
            )
        else:
            wrappers.append(
                f"def {hook_name}(card, dicts):\n"
                f"{chk_body}\n"
                f"    return True\n"
            )

    parts_star = [p for p in (rewritten_star, "\n".join(wrappers).strip()) if p.strip()]
    return expanded_objs, (["\n\n".join(parts_star) + "\n"] if parts_star else [])


def _synthesize_auto_views(
    bp: Mapping[str, Any],
    layout_doc: Mapping[str, Any],
    expanded_objs: Mapping[str, Mapping[str, Any]],
) -> Dict[str, Any]:
    parts = layout_doc.get("partitions") if isinstance(layout_doc.get("partitions"), Mapping) else {}
    bases: List[Dict[str, Any]] = []
    for idx, (ot, sp) in enumerate(expanded_objs.items(), 1):
        pk = str(sp.get("partition") or "")
        odir = str(sp.get("dir") or (parts.get(pk) if pk in parts else ot)).strip("/")
        bases.append({
            "file": f"{10 + idx:02d}-{ot}.base",
            "spec": {
                "filters": {"and": [f'object_type == "{ot}"', 'status != "retired"']},
                "views": [{
                    "type": "table",
                    "name": f"{ot} ({odir})",
                    "groupBy": {"property": "note.status", "direction": "ASC"},
                    "order": ["file.name", "note.title", "note.status", "note.updated_at"],
                }],
            },
        })
    return {"bases": bases}


def compile_blueprint_dict(bp: Mapping[str, Any], bp_raw_bytes: bytes) -> Dict[str, str]:
    """Compile parsed blueprint.yaml into {relative_schema_filename: file_text_with_header}."""
    schema_ver = str(bp.get("schema") or "gewu.blueprint/v1").strip()
    if schema_ver != "gewu.blueprint/v1":
        raise BlueprintError("E_INVALID_BLUEPRINT_SCHEMA", f"blueprint.yaml schema 须为 'gewu.blueprint/v1'（收到 {schema_ver!r}）")

    bp_sha = _sha16(bp_raw_bytes)
    raw_layout = dict(bp.get("layout") or {})
    legacy_parts = raw_layout.pop("legacy_partitions", None)
    if legacy_parts is not None:
        if not isinstance(legacy_parts, list) or not all(
            isinstance(x, str) and x.strip() and not Path(x).is_absolute() and ".." not in PurePosixPath(x).parts
            for x in legacy_parts
        ):
            raise BlueprintError("E_INVALID_LEGACY_PARTITIONS", "layout.legacy_partitions 须为安全相对目录名列表")
    preset_nm = str(raw_layout.pop("system_preset", "") or "").strip()
    if preset_nm:
        if preset_nm not in LAYOUT_SYSTEM_PRESETS:
            raise BlueprintError("E_UNKNOWN_LAYOUT_PRESET", f"未知 layout.system_preset={preset_nm!r}")
        merged_lay = copy.deepcopy(LAYOUT_SYSTEM_PRESETS[preset_nm])
        merged_lay.update(raw_layout)
        layout_doc = merged_lay
    else:
        layout_doc = raw_layout
    layout_doc.setdefault("system_dir", "90-system")

    objects_in = bp.get("objects")
    if not isinstance(objects_in, Mapping) or not objects_in:
        raise BlueprintError("E_EMPTY_OBJECTS", "blueprint.yaml 必须声明至少 1 个业务对象（objects）")

    expanded_objs, star_chunks = _expand_traits_and_starlark(bp, objects_in)

    meta_objs: Dict[str, Dict[str, Any]] = {}
    lc_objs: Dict[str, Dict[str, Any]] = {}
    for ot, sp in expanded_objs.items():
        m_ent = {k: v for k, v in sp.items() if k not in BLUEPRINT_OBJECT_META_SKIP}
        meta_objs[ot] = m_ent
        l_ent = {k: sp[k] for k in LIFECYCLE_ONLY_KEYS_ORDER if k in sp and sp[k] is not None and sp[k] != [] and sp[k] != {}}
        if l_ent:
            lc_objs[ot] = l_ent

    meta_doc: Dict[str, Any] = {}
    if "strict_fields" in bp:
        meta_doc["strict_fields"] = bool(bp["strict_fields"])
    else:
        meta_doc["strict_fields"] = True
    if bp.get("governance"):
        meta_doc["governance"] = str(bp["governance"])
    meta_doc["objects"] = meta_objs

    raw_rp = dict(bp.get("review_policy") or {}) if isinstance(bp.get("review_policy"), Mapping) else {}
    raw_gates = list(bp.get("gates") or [])
    if not raw_gates:
        raise BlueprintError("E_EMPTY_GATES", "blueprint.yaml 必须声明至少 1 道门禁（gates）")
    auto_chain = bool(bp.get("auto_chain_gates", False))
    gates_list: List[Dict[str, Any]] = []
    prev_gid = ""
    for g in raw_gates:
        if not isinstance(g, Mapping):
            raise BlueprintError("E_INVALID_GATE", "gates 列表元素须为字典")
        gd = copy.deepcopy(dict(g))
        if "active_when" in gd:
            aw_expr = str(gd.pop("active_when") or "").strip()
            if aw_expr:
                try:
                    ast.parse(aw_expr, mode="eval")
                except SyntaxError as exc:
                    raise BlueprintError(
                        "E_GATE_ACTIVE_WHEN_SYNTAX",
                        f"门禁 '{gd.get('id', '')}' active_when 表达式语法错误：{exc.msg}",
                    ) from exc
                cond_ent: Dict[str, Any] = {"when": aw_expr}
                for ck in ("required_objects", "rubric", "asserts"):
                    cv = gd.pop(ck, None)
                    if cv:
                        cond_ent[ck] = cv
                existing_cc = list(gd.get("conditional_checks") or [])
                gd["conditional_checks"] = [cond_ent, *existing_cc]
        if auto_chain and prev_gid and "depends_on" not in gd:
            gd["depends_on"] = [prev_gid]
        prev_gid = str(gd.get("id") or prev_gid)
        gates_list.append(gd)

    gates_doc: Dict[str, Any] = {}
    bp_al = str(bp.get("autonomy_level") or raw_rp.get("autonomy_level") or "").strip()
    if bp_al:
        if bp_al not in ("A1", "A2", "A3", "A4"):
            raise BlueprintError("E_INVALID_AUTONOMY_LEVEL", f"autonomy_level 取值非法：{bp_al!r}（可选：A1 | A2 | A3 | A4）")
        gates_doc["autonomy_level"] = bp_al
    for rk in (
        "default_authority", "enable_carried_pass", "max_rounds_before_escalate",
        "forbid_self_review", "allow_degraded_self_review", "require_verdict_note", "require_reviewer_ref",
    ):
        if rk in raw_rp:
            gates_doc[rk] = raw_rp[rk]
    gates_doc["gates"] = gates_list

    outputs: Dict[str, str] = {}

    def _emit_checked(fname: str, doc_obj: Mapping[str, Any]) -> None:
        max_lns = MAX_LINES_BY_SCHEMA_FILE.get(fname, 500)
        for max_ch in (150, 320, 800, 2400):
            yml = emit_compact_yaml(doc_obj, inline_max_chars=max_ch)
            wrapped = _attach_compiled_header(yml, bp_sha)
            if len(wrapped.splitlines()) <= max_lns:
                outputs[fname] = wrapped
                return
        lns_f = len(wrapped.splitlines())
        raise BlueprintError("E_SCHEMA_LINE_BUDGET_EXCEEDED", f"编译产物 schema/{fname} 超出微内核行数上限（{lns_f} > {max_lns}）")

    _emit_checked("layout.yaml", layout_doc)
    if lc_objs:
        merged_meta_doc = copy.deepcopy(meta_doc)
        for _ot, _lcv in lc_objs.items():
            merged_meta_doc["objects"].setdefault(_ot, {}).update(copy.deepcopy(_lcv))
        _inline_yml = _attach_compiled_header(emit_compact_yaml(merged_meta_doc, inline_max_chars=150), bp_sha)
        if len(_inline_yml.splitlines()) <= 160:
            outputs["meta.yaml"] = _inline_yml
            lc_objs = {}
        else:
            _emit_checked("meta.yaml", meta_doc)
            _emit_checked("lifecycle.yaml", {"objects": lc_objs})
    else:
        _emit_checked("meta.yaml", meta_doc)
    _emit_checked("gates.yaml", gates_doc)

    raw_views = bp.get("views")
    if raw_views == "auto" or (isinstance(raw_views, Mapping) and raw_views.get("mode") == "auto"):
        _emit_checked("views.yaml", _synthesize_auto_views(bp, layout_doc, expanded_objs))
    elif isinstance(raw_views, Mapping) and raw_views:
        _emit_checked("views.yaml", raw_views)

    raw_dicts = bp.get("dicts")
    if isinstance(raw_dicts, Mapping):
        for dname, dval in sorted(raw_dicts.items()):
            dn = str(dname).strip()
            if not re.fullmatch(r"[a-z][a-z0-9-]{0,47}", dn) or "_" in dn or f"{dn}.yaml" in MAX_LINES_BY_SCHEMA_FILE:
                raise BlueprintError("E_INVALID_DICT_NAME", f"dicts 词表名 '{dn}' 非法（须使用小写连字符，禁止 '_' 或与核心 schema 文件重名）")
            if not isinstance(dval, Mapping):
                raise BlueprintError("E_INVALID_DICT_VALUE", f"dicts.{dn} 须为映射字典")
            outputs[f"{dn}.yaml"] = _attach_compiled_header(emit_compact_yaml(dval, inline_max_chars=160), bp_sha)

    if "actions" in bp and bp["actions"] is not None:
        validate_blueprint_actions(bp["actions"], objects=expanded_objs, gates=gates_list)
    if "migrations" in bp and bp["migrations"] is not None:
        validate_blueprint_migrations(bp["migrations"], objects=expanded_objs)

    if star_chunks:
        outputs["rules.star"] = _attach_compiled_header(star_chunks[0], bp_sha)

    return outputs


_FORBIDDEN_ACTION_KEYS = frozenset({"script", "python", "exec", "eval", "shell", "command_line", "callback", "code"})
_ALLOWED_ACTION_TOP_KEYS = frozenset({"summary", "object_type", "params", "preconditions", "steps"})
_ALLOWED_ACTION_OPS = frozenset({"put", "gate", "query", "status", "trash"})
_ALLOWED_ACTION_STEP_KEYS = frozenset({"op", "type", "id", "status", "expected_sha", "set", "body", "gate", "mode", "q", "scope", "package", "payload", "by"})
_ALLOWED_ACTION_PRECOND_KEYS = frozenset({"id_param", "status_in", "object_type", "gate_passed", "field_equals", "summary"})
_ALLOWED_ACTION_PARAM_TYPES = frozenset({"string", "integer", "number", "boolean", "array", "object"})
_ACTION_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _extract_action_placeholders(val: Any) -> List[str]:
    found: List[str] = []
    if isinstance(val, str):
        found.extend(_ACTION_PLACEHOLDER_RE.findall(val))
    elif isinstance(val, Mapping):
        for mv in val.values():
            found.extend(_extract_action_placeholders(mv))
    elif isinstance(val, list):
        for iv in val:
            found.extend(_extract_action_placeholders(iv))
    return found


def _scan_forbidden_action_keys(node: Any, path_lbl: str) -> None:
    if isinstance(node, Mapping):
        for k, v in node.items():
            ks = str(k).strip().lower()
            if ks in _FORBIDDEN_ACTION_KEYS:
                raise BlueprintError(
                    "E_ACTION_SCRIPT_FORBIDDEN",
                    f"{path_lbl} 含禁止键 '{k}'：blueprint.yaml actions 仅允许纯声明式动作契约（put/gate/query/status/trash），严禁嵌入脚本或回调",
                )
            _scan_forbidden_action_keys(v, f"{path_lbl}.{k}")
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            _scan_forbidden_action_keys(item, f"{path_lbl}[{idx}]")


def validate_blueprint_actions(
    raw_actions: Any,
    *,
    objects: Optional[Mapping[str, Any]] = None,
    gates: Optional[Sequence[Mapping[str, Any]]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Validate pure declarative `actions:` in blueprint.yaml (zero script/callback escape)."""
    if not isinstance(raw_actions, Mapping):
        raise BlueprintError("E_INVALID_ACTIONS_SPEC", "blueprint.yaml actions 顶层须为映射字典")
    _scan_forbidden_action_keys(raw_actions, "actions")
    obj_names = set(objects.keys()) if isinstance(objects, Mapping) else set()
    gate_ids = {str(g.get("id") or "") for g in (gates or []) if isinstance(g, Mapping)}
    cleaned: Dict[str, Dict[str, Any]] = {}
    for raw_aid, raw_spec in raw_actions.items():
        aid = str(raw_aid or "").strip()
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,47}", aid):
            raise BlueprintError("E_INVALID_ACTION_ID", f"actions 动作名 '{aid}' 非法（须为小写字母开头的下划线标识符）")
        if not isinstance(raw_spec, Mapping):
            raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid} 须为映射字典")
        unk = sorted(set(str(k) for k in raw_spec.keys()) - _ALLOWED_ACTION_TOP_KEYS)
        if unk:
            raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid} 存在未知键：{unk}")
        summary = str(raw_spec.get("summary") or "").strip()
        if not summary:
            raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid} 必须声明非空 summary")
        ot = str(raw_spec.get("object_type") or "").strip()
        if ot and obj_names and ot not in obj_names:
            raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid} 引用未声明对象类型 '{ot}'")
        params = raw_spec.get("params") if raw_spec.get("params") is not None else {}
        if not isinstance(params, Mapping):
            raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.params 须为参数字典")
        declared_params: Set[str] = set()
        for raw_pk, pmeta in params.items():
            pk = str(raw_pk or "").strip()
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,47}", pk):
                raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.params 参数名 '{pk}' 非法")
            if isinstance(pmeta, Mapping):
                ptype = str(pmeta.get("type") or "string").strip()
                if ptype not in _ALLOWED_ACTION_PARAM_TYPES:
                    raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.params.{pk}.type='{ptype}' 非法")
                if "required" in pmeta and not isinstance(pmeta["required"], bool):
                    raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.params.{pk}.required 须为布尔值")
            elif not isinstance(pmeta, str):
                raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.params.{pk} 须为字典或说明字符串")
            declared_params.add(pk)
        preconds = raw_spec.get("preconditions") if raw_spec.get("preconditions") is not None else []
        if not isinstance(preconds, list):
            raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.preconditions 须为列表")
        norm_preconds: List[Dict[str, Any]] = []
        for p_idx, pre in enumerate(preconds):
            if not isinstance(pre, Mapping) or not pre:
                raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.preconditions[{p_idx}] 须为非空映射字典")
            p_unk = sorted(set(str(k) for k in pre.keys()) - _ALLOWED_ACTION_PRECOND_KEYS)
            if p_unk:
                raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.preconditions[{p_idx}] 含未知键：{p_unk}")
            if "id_param" in pre:
                idp = pre.get("id_param")
                if not isinstance(idp, str) or not idp.strip() or idp.strip() not in declared_params:
                    raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.preconditions[{p_idx}].id_param='{idp}' 未在 params 中定义")
            pre_ot = ot
            if "object_type" in pre and pre["object_type"] is not None:
                if not isinstance(pre["object_type"], str) or not pre["object_type"].strip():
                    raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.preconditions[{p_idx}].object_type 须为非空字符串")
                pre_ot = pre["object_type"].strip()
                if obj_names and pre_ot not in obj_names:
                    raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.preconditions[{p_idx}] 引用未声明对象 '{pre_ot}'")
            if "status_in" in pre:
                st_in = pre.get("status_in")
                if not isinstance(st_in, list) or not st_in or any(not isinstance(x, str) or not x.strip() for x in st_in):
                    raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.preconditions[{p_idx}].status_in 须为非空状态字符串列表")
                if pre_ot and isinstance(objects, Mapping) and isinstance(objects.get(pre_ot), Mapping):
                    decl_sts = objects[pre_ot].get("statuses")
                    if isinstance(decl_sts, list) and decl_sts:
                        allow_sts = {str(s) for s in decl_sts}
                        bad_sts = [s for s in st_in if s not in allow_sts]
                        if bad_sts:
                            raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.preconditions[{p_idx}].status_in 含非法状态：{bad_sts}")
            if "gate_passed" in pre and pre["gate_passed"] is not None:
                gp = pre["gate_passed"]
                if not isinstance(gp, str) or not gp.strip() or (gate_ids and gp.strip() not in gate_ids):
                    raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.preconditions[{p_idx}].gate_passed='{gp}' 非法")
            if "field_equals" in pre and pre["field_equals"] is not None and not isinstance(pre["field_equals"], Mapping):
                raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.preconditions[{p_idx}].field_equals 须为映射字典")
            if "summary" in pre and pre["summary"] is not None and not isinstance(pre["summary"], str):
                raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.preconditions[{p_idx}].summary 须为字符串")
            for ph in _extract_action_placeholders(pre):
                if ph not in declared_params:
                    raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.preconditions[{p_idx}] 占位符 '{{{ph}}}' 未在 params 中定义")
            norm_preconds.append(dict(pre))
        steps = raw_spec.get("steps")
        if not isinstance(steps, list) or not steps:
            raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.steps 必须为非空声明式步骤列表")
        norm_steps: List[Dict[str, Any]] = []
        for idx, st in enumerate(steps):
            if not isinstance(st, Mapping):
                raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.steps[{idx}] 须为字典")
            s_unk = sorted(set(str(k) for k in st.keys()) - _ALLOWED_ACTION_STEP_KEYS)
            if s_unk:
                raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.steps[{idx}] 含未知键：{s_unk}")
            op = str(st.get("op") or "").strip().lower()
            if op not in _ALLOWED_ACTION_OPS:
                raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.steps[{idx}] op='{op}' 非法（允许：{sorted(_ALLOWED_ACTION_OPS)}）")
            if st.get("type") and obj_names and "{" not in str(st["type"]) and str(st["type"]) not in obj_names:
                raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.steps[{idx}] 引用未声明对象 '{st['type']}'")
            if st.get("gate") and gate_ids and "{" not in str(st["gate"]) and str(st["gate"]) not in gate_ids:
                raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.steps[{idx}] 引用未声明门禁 '{st['gate']}'")
            if "set" in st and st["set"] is not None and not isinstance(st["set"], Mapping):
                raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.steps[{idx}].set 须为映射字典")
            for sk_name, sk_val in st.items():
                if sk_name == "op":
                    continue
                for ph in _extract_action_placeholders(sk_val):
                    if ph not in declared_params:
                        raise BlueprintError("E_INVALID_ACTIONS_SPEC", f"actions.{aid}.steps[{idx}] 占位符 '{{{ph}}}' 未在 params 中定义")
            norm_steps.append(dict(st))
        cleaned[aid] = {
            "summary": summary,
            **({"object_type": ot} if ot else {}),
            "params": dict(params),
            "preconditions": norm_preconds,
            "steps": norm_steps,
        }
    return cleaned


_ALLOWED_MIGRATION_KEYS = frozenset({"id", "summary", "object_type", "rename_fields", "set_defaults", "map_statuses", "drop_unknown"})


def validate_blueprint_migrations(
    raw_migrations: Any,
    *,
    objects: Optional[Mapping[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Validate optional declarative `migrations:` hints in blueprint.yaml."""
    if not isinstance(raw_migrations, list):
        raise BlueprintError("E_INVALID_MIGRATIONS_SPEC", "blueprint.yaml migrations 顶层须为列表")
    _scan_forbidden_action_keys(raw_migrations, "migrations")
    obj_names = set(objects.keys()) if isinstance(objects, Mapping) else set()
    out: List[Dict[str, Any]] = []
    seen_ids: Set[str] = set()
    for idx, item in enumerate(raw_migrations):
        if not isinstance(item, Mapping):
            raise BlueprintError("E_INVALID_MIGRATIONS_SPEC", f"migrations[{idx}] 须为映射字典")
        unk = sorted(set(str(k) for k in item.keys()) - _ALLOWED_MIGRATION_KEYS)
        if unk:
            raise BlueprintError("E_INVALID_MIGRATIONS_SPEC", f"migrations[{idx}] 含未知键：{unk}")
        mid = str(item.get("id") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", mid):
            raise BlueprintError("E_INVALID_MIGRATIONS_SPEC", f"migrations[{idx}].id 非法：{mid!r}")
        if mid in seen_ids:
            raise BlueprintError("E_INVALID_MIGRATIONS_SPEC", f"migrations 存在重复 id：{mid!r}")
        seen_ids.add(mid)
        ot = str(item.get("object_type") or "").strip()
        if ot and obj_names and ot not in obj_names:
            raise BlueprintError("E_INVALID_MIGRATIONS_SPEC", f"migrations[{idx}] 引用未声明对象类型 '{ot}'")
        for map_k in ("rename_fields", "set_defaults", "map_statuses"):
            if map_k in item and item[map_k] is not None and not isinstance(item[map_k], Mapping):
                raise BlueprintError("E_INVALID_MIGRATIONS_SPEC", f"migrations[{idx}].{map_k} 须为映射字典")
        out.append(dict(item))
    return out



def compile_domain_blueprint(domain_dir: Path, *, check_only: bool = False) -> Dict[str, Any]:
    """Compile `<Domain>/blueprint.yaml` into `<Domain>/schema/*` (or check 100% drift-free sync)."""
    dom = domain_dir.resolve()
    bp_file = dom / "blueprint.yaml"
    if bp_file.is_symlink():
        raise BlueprintError("E_SYMLINK_REFUSED", f"{dom.name}/blueprint.yaml 禁止使用符号链接")
    if not bp_file.is_file():
        raise BlueprintError("E_BLUEPRINT_REQUIRED", f"{dom.name} 缺少单文件域蓝图 blueprint.yaml")

    raw_bytes = bp_file.read_bytes()
    bp_doc = parse_blueprint_yaml(raw_bytes.decode("utf-8-sig"))
    compiled = compile_blueprint_dict(bp_doc, raw_bytes)

    sdir = dom / "schema"
    if sdir.exists() and sdir.is_symlink():
        raise BlueprintError("E_SYMLINK_REFUSED", f"{dom.name}/schema 禁止使用符号链接")

    drifted: List[str] = []
    existing_files = (
        {p.name for p in sorted(sdir.iterdir()) if (p.is_file() or p.is_symlink()) and not p.name.startswith(".")}
        if sdir.is_dir()
        else set()
    )
    for fn, exp_txt in sorted(compiled.items()):
        fp = sdir / fn
        if fp.is_symlink() or not fp.is_file():
            drifted.append(f"schema/{fn} (missing)")
            continue
        act_txt = fp.read_text("utf-8").replace("\r\n", "\n")
        if act_txt != exp_txt:
            drifted.append(f"schema/{fn} (modified)")
    for extra_fn in sorted(existing_files - set(compiled.keys())):
        drifted.append(f"schema/{extra_fn} (unmanaged)")

    if check_only:
        if drifted:
            raise BlueprintError(
                "E_BLUEPRINT_SCHEMA_DRIFT",
                f"{dom.name} 检出 schema/* 与单源 blueprint.yaml 漂移（{', '.join(drifted)}）；严禁手改 schema/*，请修改 blueprint.yaml 后执行 ./gewu.command forge compile --target {dom.name}",
                details=drifted,
            )
        return {
            "domain": dom.name,
            "blueprint_sha16": _sha16(raw_bytes),
            "in_sync": True,
            "compiled_files": sorted(compiled.keys()),
            "line_counts": {fn: len(txt.splitlines()) for fn, txt in sorted(compiled.items())},
        }

    sdir.mkdir(parents=True, exist_ok=True)
    written: List[str] = []
    stale_lc = sdir / "lifecycle.yaml"
    if "lifecycle.yaml" not in compiled and stale_lc.is_file() and not stale_lc.is_symlink():
        if stale_lc.read_text("utf-8", errors="ignore").startswith(COMPILED_HEADER_PREFIX):
            stale_lc.unlink()
    for fn, exp_txt in sorted(compiled.items()):
        fp = sdir / fn
        if not fp.is_file() or fp.read_text("utf-8").replace("\r\n", "\n") != exp_txt:
            _atomic_write_text(fp, exp_txt)
            written.append(f"schema/{fn}")
    removed: List[str] = []
    for extra_fn in sorted(existing_files - set(compiled.keys())):
        ep = sdir / extra_fn
        if ep.is_symlink() or ep.is_file():
            ep.unlink()
            removed.append(f"schema/{extra_fn}")

    return {
        "domain": dom.name,
        "blueprint_sha16": _sha16(raw_bytes),
        "in_sync": True,
        "written": written,
        "removed": removed,
        "compiled_files": sorted(compiled.keys()),
        "line_counts": {fn: len(txt.splitlines()) for fn, txt in sorted(compiled.items())},
    }


def verify_blueprint_sync(domain_dir: Path) -> List[str]:
    """Return list of error strings (empty if blueprint.yaml exists and schema/* is 100% in sync)."""
    try:
        compile_domain_blueprint(domain_dir, check_only=True)
        return []
    except BlueprintError as exc:
        return [f"{exc.code}: {exc.message}"]


def bootstrap_blueprint_from_existing_schema(domain_dir: Path, *, traits: Optional[Sequence[str]] = None) -> str:
    """Losslessly reverse-compile an existing v3 domain's `schema/*` into `<Domain>/blueprint.yaml`."""
    dom = domain_dir.resolve()
    sdir = dom / "schema"
    k_schema_p = dom / "runtime/kernel/schema.py"
    if not k_schema_p.is_file():
        k_schema_p = Path(__file__).resolve().parents[1] / "substrate/kernel/schema.py"
    parse_fn = parse_blueprint_yaml
    if k_schema_p.is_file():
        spec = importlib.util.spec_from_file_location("_bp_boot_kschema", str(k_schema_p.resolve()))
        if spec and spec.loader:
            # Load codec first if needed
            k_dir = k_schema_p.resolve().parent
            if "kernel" not in sys.modules:
                pkg = type(sys)("kernel")
                pkg.__path__ = [str(k_dir)]  # type: ignore[attr-defined]
                sys.modules["kernel"] = pkg
                for sub_m in ("__init__", "codec", "expr", "schema"):
                    sp_s = importlib.util.spec_from_file_location(
                        "kernel" if sub_m == "__init__" else f"kernel.{sub_m}",
                        str(k_dir / f"{sub_m}.py"),
                    )
                    if sp_s and sp_s.loader:
                        md_s = importlib.util.module_from_spec(sp_s)
                        if sub_m == "__init__":
                            md_s.__path__ = [str(k_dir)]  # type: ignore[attr-defined]
                        sys.modules[sp_s.name] = md_s
                        sp_s.loader.exec_module(md_s)
            if "kernel.schema" in sys.modules and hasattr(sys.modules["kernel.schema"], "parse_yaml_text"):
                parse_fn = sys.modules["kernel.schema"].parse_yaml_text

    rd = lambda fn: parse_fn((sdir / fn).read_text("utf-8-sig")) if (sdir / fn).is_file() else {}
    lay = rd("layout.yaml")
    meta = rd("meta.yaml")
    lc = rd("lifecycle.yaml")
    gdoc = rd("gates.yaml")
    vdoc = rd("views.yaml")

    # Detect standard layout preset to keep blueprint.yaml ultra-compact
    lay_out = copy.deepcopy(dict(lay))
    for p_nm, p_vals in LAYOUT_SYSTEM_PRESETS.items():
        if all(lay_out.get(pk) == pv for pk, pv in p_vals.items()):
            for pk in p_vals:
                lay_out.pop(pk, None)
            lay_out = {"system_preset": p_nm, **lay_out}
            break

    meta_objs = dict(meta.get("objects") or {})
    lc_objs = dict(lc.get("objects") or {})
    unified_objs: Dict[str, Any] = {}
    for ot, osp in meta_objs.items():
        merged = copy.deepcopy(dict(osp))
        if isinstance(lc_objs.get(ot), Mapping):
            merged.update(copy.deepcopy(dict(lc_objs[ot])))
        unified_objs[ot] = merged

    rp_keys = (
        "autonomy_level", "default_authority", "enable_carried_pass", "max_rounds_before_escalate",
        "forbid_self_review", "allow_degraded_self_review", "require_verdict_note", "require_reviewer_ref",
    )
    rp_out = {k: gdoc[k] for k in rp_keys if k in gdoc}

    dicts_out: Dict[str, Any] = {}
    for ep in sorted(sdir.glob("*.yaml")):
        if ep.name not in ("layout.yaml", "meta.yaml", "lifecycle.yaml", "gates.yaml", "views.yaml"):
            dicts_out[ep.stem] = parse_fn(ep.read_text("utf-8-sig"))

    star_txt = ""
    if (sdir / "rules.star").is_file():
        raw_st = (sdir / "rules.star").read_text("utf-8-sig").replace("\r\n", "\n")
        st_lines = raw_st.splitlines()
        if st_lines and st_lines[0].startswith(COMPILED_HEADER_PREFIX):
            st_lines = st_lines[1:]
        star_txt = "\n".join(st_lines).strip()

    bp_obj: Dict[str, Any] = {"schema": "gewu.blueprint/v1"}
    if traits:
        bp_obj["traits"] = list(traits)
    bp_obj["layout"] = lay_out
    if "strict_fields" in meta and meta["strict_fields"] is not True:
        bp_obj["strict_fields"] = bool(meta["strict_fields"])
    if meta.get("governance"):
        bp_obj["governance"] = meta["governance"]
    bp_obj["objects"] = unified_objs
    if rp_out:
        bp_obj["review_policy"] = rp_out
    bp_obj["gates"] = list(gdoc.get("gates") or [])
    if vdoc:
        bp_obj["views"] = vdoc
    if dicts_out:
        bp_obj["dicts"] = dicts_out

    yml_body = emit_compact_yaml(bp_obj, inline_max_chars=140)
    if star_txt:
        indented_star = "\n".join(("  " + ln if ln else "") for ln in star_txt.splitlines())
        yml_body = yml_body.rstrip("\n") + "\nstarlark: |-\n" + indented_star + "\n"
    return yml_body


def _load_space_common(ws_root: Path) -> Any:
    cm_p = ws_root / "GewuSpace/tools/_common.py"
    if not cm_p.is_file() or cm_p.is_symlink():
        return None
    sp = importlib.util.spec_from_file_location("_bp_space_common", str(cm_p.resolve()))
    if not (sp and sp.loader):
        return None
    cm = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(cm)
    return cm


def sync_workspace_catalogs(
    ws_root: Path,
    forge_root: Optional[Path] = None,
    *,
    check_only: bool = False,
    source: str = "workspace",
) -> Dict[str, Any]:
    """Single-source-of-truth mirror across substrate/*-catalog, GewuSpace/tools/std-ops, packs/* & stock hooks."""
    ws = ws_root.resolve()
    f_root = (forge_root or (ws / "GewuForge")).resolve()
    sub_dir = f_root / "substrate"
    if not sub_dir.is_dir() or sub_dir.is_symlink():
        return {"ok": True, "changed": False, "synced_tools": [], "synced_packs": [], "synced_hooks": []}
    src_mode = (source or "workspace").strip().lower()
    if src_mode not in ("workspace", "catalog"):
        raise BlueprintError("E_INVALID_SYNC_SOURCE", f"未知镜像基准源 '{source}'（仅支持 workspace | catalog）")

    synced_tools: List[str] = []
    std_ops = ws / "GewuSpace/tools/std-ops"
    tc_dir = sub_dir / "tool-catalog"
    packs_root = ws / "packs"
    pc_root = sub_dir / "pack-catalog"
    if std_ops.is_dir() and not std_ops.is_symlink() and tc_dir.is_dir() and not tc_dir.is_symlink():
        t_from, t_to, t_lbl = (tc_dir, std_ops, "GewuSpace/tools/std-ops") if src_mode == "catalog" else (std_ops, tc_dir, "substrate/tool-catalog")
        for py_src in sorted(t_from.glob("*.py")):
            if py_src.is_symlink() or py_src.name.startswith("."):
                continue
            if src_mode == "catalog" and py_src.name.startswith("check_"):
                continue
            src_txt = py_src.read_text("utf-8").replace("\r\n", "\n")
            dst_p = t_to / py_src.name
            if dst_p.is_symlink():
                raise BlueprintError("E_SYMLINK_REFUSED", f"{t_lbl}/{py_src.name} 禁止符号链接")
            if not dst_p.is_file() or dst_p.read_text("utf-8").replace("\r\n", "\n") != src_txt:
                if not check_only:
                    _atomic_write_text(dst_p, src_txt)
                synced_tools.append(f"{t_lbl}/{py_src.name}")
        canon_sdk = (tc_dir / "tool_sdk.py") if src_mode == "catalog" else (std_ops / "tool_sdk.py")
        packs_sdk = packs_root / "tool_sdk.py"
        if canon_sdk.is_file() and not canon_sdk.is_symlink() and packs_root.is_dir() and not packs_root.is_symlink():
            if packs_sdk.is_symlink():
                raise BlueprintError("E_SYMLINK_REFUSED", "packs/tool_sdk.py 禁止符号链接")
            sdk_txt = canon_sdk.read_text("utf-8").replace("\r\n", "\n")
            if not packs_sdk.is_file() or packs_sdk.read_text("utf-8").replace("\r\n", "\n") != sdk_txt:
                if not check_only:
                    _atomic_write_text(packs_sdk, sdk_txt)
                synced_tools.append("packs/tool_sdk.py")

    synced_hooks: List[str] = []
    synced_hook_domains: List[Path] = []
    if tc_dir.is_dir() and not tc_dir.is_symlink():
        stock_shas: Dict[str, Set[str]] = {}
        try:
            from workshop import engine as _eng_mod
            stock_shas = _eng_mod._collect_stock_catalog_shas(sub_dir, ws)
        except Exception:  # noqa: BLE001
            stock_shas = {}
        skip_d = {"GewuSpace", "GewuWeb", "GewuTrack", "wstools", "ObPack", "volumes", "packages", "packs", "vendor", "instances", "build", "dist", "logs", "backups"}
        for dom_d in sorted(ws.iterdir()):
            if not dom_d.is_dir() or dom_d.is_symlink() or dom_d.name.startswith(".") or dom_d.name in skip_d or not (dom_d / "DOMAIN.md").is_file():
                continue
            h_dir = dom_d / "hooks"
            if not h_dir.is_dir() or h_dir.is_symlink():
                continue
            declared_stock_hooks: Set[str] = set()
            for cfg_rel in ("blueprint.yaml", "DOMAIN.md"):
                cfp = dom_d / cfg_rel
                if not cfp.is_file() or cfp.is_symlink():
                    continue
                try:
                    raw_c = cfp.read_text("utf-8-sig", errors="ignore").replace("\r\n", "\n")
                    if cfg_rel == "DOMAIN.md":
                        if not raw_c.startswith("---\n") or "\n---\n" not in raw_c[4:]:
                            continue
                        raw_c = raw_c[4:].split("\n---\n", 1)[0]
                    parsed_c = parse_blueprint_yaml(raw_c)
                    for hk_key in ("stock_hooks", "catalog_hooks"):
                        hk_list = parsed_c.get(hk_key)
                        if isinstance(hk_list, list):
                            for item_h in hk_list:
                                nm_h = str(item_h or "").strip()
                                if nm_h:
                                    declared_stock_hooks.add(nm_h if nm_h.endswith(".py") else f"{nm_h}.py")
                except Exception:  # noqa: BLE001
                    continue
            for hp in sorted(h_dir.glob("*.py")):
                if hp.is_symlink():
                    raise BlueprintError("E_SYMLINK_REFUSED", f"{dom_d.name}/hooks/{hp.name} 禁止符号链接")
                c_hp = tc_dir / hp.name
                if not c_hp.is_file() or c_hp.is_symlink():
                    continue
                c_txt = c_hp.read_text("utf-8").replace("\r\n", "\n")
                h_txt = hp.read_text("utf-8").replace("\r\n", "\n")
                if h_txt == c_txt:
                    continue
                head_txt = "\n".join(h_txt.splitlines()[:12]).lower()
                is_declared_stock = (
                    hp.name in declared_stock_hooks
                    or "gewu-stock-hook" in head_txt
                    or "gewu-catalog-hook" in head_txt
                    or "substrate/tool-catalog" in head_txt
                    or _sha16(hp.read_bytes()) in stock_shas.get(hp.name, set())
                )
                if is_declared_stock:
                    if src_mode == "workspace" and hp.name not in declared_stock_hooks and _sha16(hp.read_bytes()) not in stock_shas.get(hp.name, set()):
                        continue
                    src_h_txt, dst_h, lbl_h = (
                        (c_txt, hp, f"{dom_d.name}/hooks/{hp.name}")
                        if (src_mode == "catalog" or hp.name in declared_stock_hooks or _sha16(hp.read_bytes()) in stock_shas.get(hp.name, set()))
                        else (h_txt, c_hp, f"substrate/tool-catalog/{hp.name}")
                    )
                    if not check_only:
                        _atomic_write_text(dst_h, src_h_txt)
                    synced_hooks.append(lbl_h)
                    if dom_d not in synced_hook_domains and dst_h == hp:
                        synced_hook_domains.append(dom_d)

    synced_packs: List[str] = []
    if packs_root.is_dir() and not packs_root.is_symlink() and pc_root.is_dir() and not pc_root.is_symlink():
        p_from, p_to, p_lbl = (pc_root, packs_root, "packs") if src_mode == "catalog" else (packs_root, pc_root, "substrate/pack-catalog")
        for pdir in sorted(p_from.iterdir()):
            if not pdir.is_dir() or pdir.is_symlink() or pdir.name.startswith(".") or not (pdir / "PACK.yaml").is_file():
                continue
            dst_pack = p_to / pdir.name
            if dst_pack.exists() and dst_pack.is_symlink():
                raise BlueprintError("E_SYMLINK_REFUSED", f"{p_lbl}/{pdir.name} 禁止符号链接")
            src_rels: set[str] = set()
            for sfp in sorted(pdir.rglob("*")):
                if sfp.is_symlink() or not sfp.is_file():
                    continue
                r_pts = sfp.relative_to(pdir).parts
                if any(pt.startswith(".") or pt == "__pycache__" for pt in r_pts) or sfp.suffix.lower() in (".pyc", ".pyo"):
                    continue
                r_pos = sfp.relative_to(pdir).as_posix()
                src_rels.add(r_pos)
                dfp = dst_pack / r_pos
                raw_b = sfp.read_bytes()
                if not dfp.is_file() or dfp.read_bytes() != raw_b:
                    if not check_only:
                        dfp.parent.mkdir(parents=True, exist_ok=True)
                        dfp.write_bytes(raw_b)
                    synced_packs.append(f"{p_lbl}/{pdir.name}/{r_pos}")
            if dst_pack.is_dir():
                for dfp in sorted(dst_pack.rglob("*")):
                    if dfp.is_symlink() or not dfp.is_file():
                        continue
                    r_pts = dfp.relative_to(dst_pack).parts
                    if any(pt.startswith(".") or pt == "__pycache__" for pt in r_pts) or dfp.suffix.lower() in (".pyc", ".pyo"):
                        continue
                    r_pos = dfp.relative_to(dst_pack).as_posix()
                    if r_pos not in src_rels:
                        if not check_only:
                            dfp.unlink()
                        synced_packs.append(f"{p_lbl}/{pdir.name}/{r_pos} (removed)")

    changed = bool(synced_tools or synced_packs or synced_hooks)
    return {
        "ok": not (check_only and changed),
        "changed": changed,
        "source": src_mode,
        "synced_tools": synced_tools,
        "synced_packs": synced_packs,
        "synced_hooks": synced_hooks,
        "touched_domains": [d.name for d in synced_hook_domains],
    }


sync_substrate_mirrors = sync_workspace_catalogs


def has_active_approved_sys_lease(ws_root: Path, target_rel: str, *, cm: Any = None) -> bool:
    """Return True iff an active in_progress + pre_review_status=approved SYS ticket covers target_rel in write_scope."""
    ws = ws_root.resolve()
    trel = target_rel.strip().strip("/")
    if not trel:
        return False
    cm_mod = cm if cm is not None else _load_space_common(ws)
    vbase = (cm_mod.resolve_volumes_root(ws, {}, "GewuTicket") if (cm_mod is not None and hasattr(cm_mod, "resolve_volumes_root")) else (ws / "volumes"))
    tvol = Path(vbase) / "GewuTicket-data"
    if not tvol.is_dir() or tvol.is_symlink():
        return False
    cands = [*sorted(tvol.glob("*/SYS/active/SYS-*.md")), *sorted(tvol.glob("SYS/active/SYS-*.md"))]
    for tfp in cands:
        if tfp.is_symlink() or not tfp.is_file():
            continue
        try:
            raw = tfp.read_text("utf-8", errors="ignore").replace("\r\n", "\n")
            if not raw.startswith("---\n") or "\n---\n" not in raw[4:]:
                continue
            fm = parse_blueprint_yaml(raw[4:].split("\n---\n", 1)[0])
        except Exception:  # noqa: BLE001
            continue
        if str(fm.get("status") or "").strip() != "in_progress" or str(fm.get("pre_review_status") or "").strip() != "approved":
            continue
        wscope = fm.get("write_scope")
        if not isinstance(wscope, list):
            continue
        for item in wscope:
            ns = str(item or "").strip().strip("/")
            if ns in ("", ".", "*") or trel == ns or trel.startswith(ns + "/"):
                return True
    return False


def auto_reseal_if_sys_authorized(ws_root: Path, domain_dirs: Sequence[Path]) -> List[str]:
    """Refresh GewuSpace/packages/seals/<Domain>.json only when EVERY changed controlled file falls inside an approved SYS write_scope."""
    ws = ws_root.resolve()
    seals_dir = ws / "GewuSpace/packages/seals"
    if not seals_dir.is_dir() or seals_dir.is_symlink():
        return []
    cm = _load_space_common(ws)
    if (
        cm is None
        or not hasattr(cm, "write_domain_assets_seal")
        or not hasattr(cm, "verify_domain_controlled_assets")
        or not hasattr(cm, "_load_domain_assets_baseline")
        or not hasattr(cm, "scan_domain_controlled_assets")
    ):
        return []
    resealed: List[str] = []
    seen: set[str] = set()
    for d in domain_dirs:
        dr = d.resolve()
        if dr.parent != ws or dr.name in seen or not (seals_dir / f"{dr.name}.json").is_file():
            continue
        seen.add(dr.name)
        try:
            exp_map, exp_sha, _ = cm._load_domain_assets_baseline(ws, dr.name, dr.name)
            if exp_map is None:
                continue
            act_map, act_sha = cm.scan_domain_controlled_assets(dr)
            if act_sha == exp_sha and act_map == exp_map:
                continue
            changed_rels = [
                rel for rel in sorted(set(exp_map) | set(act_map))
                if exp_map.get(rel) != act_map.get(rel)
            ]
            if not changed_rels:
                continue
            if not all(has_active_approved_sys_lease(ws, f"{dr.name}/{rel}", cm=cm) for rel in changed_rels):
                continue
            cm.write_domain_assets_seal(ws, dr, dr.name)
            resealed.append(dr.name)
        except Exception:  # noqa: BLE001
            continue
    return resealed


def _resolve_targets(ws_root: Path, target: str, scope: str = "", sandbox: str = "") -> List[Path]:
    if sandbox:
        cm = _load_space_common(ws_root)
        vbase = (cm.resolve_volumes_root(ws_root, {}, "GewuForge") if (cm is not None and hasattr(cm, "resolve_volumes_root")) else (ws_root / "volumes"))
        fvol = vbase / "GewuForge-data"
        sc = scope.strip()
        if not sc and target and target != "all":
            # Resolve scope matching target_domain
            hits = []
            if fvol.is_dir():
                for p in sorted(fvol.iterdir(), reverse=True):
                    sf = (p / "S10-system/scope.json") if (p / "S10-system/scope.json").is_file() else (p / "90-system/scope.json")
                    if sf.is_file():
                        sm = json.loads(sf.read_text("utf-8"))
                        if str(sm.get("target_domain") or "").casefold() == target.casefold():
                            hits.append(p.name)
            if hits:
                sc = hits[0]
        sb_pkg = fvol / sc / "G03-sandbox" / sandbox.strip() / "domain_pkg"
        if not sb_pkg.is_dir():
            sb_pkg = fvol / sc / "30-sandbox" / sandbox.strip() / "domain_pkg"
        if not sb_pkg.is_dir():
            raise BlueprintError("E_SANDBOX_NOT_FOUND", f"未找到沙盘目录 vol://GewuForge/{sc}/G03-sandbox/{sandbox}/domain_pkg")
        return [sb_pkg]

    skip = {"GewuSpace", "GewuTrack", "wstools", "ObPack", "volumes", "packages", "packs", "vendor", "instances", "build", "dist", "logs", "backups"}
    doms: List[Path] = []
    for ch in sorted(ws_root.iterdir()):
        if ch.is_dir() and not ch.is_symlink() and not ch.name.startswith(".") and ch.name not in skip and (ch / "DOMAIN.md").is_file():
            doms.append(ch)
    if not target or target.lower() == "all":
        return doms
    t_lo = target.strip().casefold()
    for d in doms:
        head = (d / "DOMAIN.md").read_text("utf-8", errors="ignore")[:2048]
        m_al = re.search(r'^\s*cli_alias\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', head, re.M)
        if t_lo in {d.name.casefold(), (m_al.group(1).casefold() if m_al else "")}:
            return [d]
    p_cand = Path(target)
    if not p_cand.is_absolute():
        p_cand = (ws_root / p_cand).resolve()
    if p_cand.is_dir() and (p_cand / "DOMAIN.md").is_file():
        return [p_cand]
    raise BlueprintError("E_TARGET_NOT_FOUND", f"未找到目标业务域 '{target}'")


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Compile single-file blueprint.yaml or sync single-source substrate catalogs")
    ap.add_argument("subcmd", nargs="?", default="", choices=("", "compile", "sync-substrate"))
    ap.add_argument("--target", default="all", help="Target domain ID, alias, path, or 'all'")
    ap.add_argument("--scope", default="", help="GewuForge scope ID when compiling a sandbox candidate")
    ap.add_argument("--sandbox", default="", help="Sandbox ID (e.g. 01) when compiling a sandbox candidate")
    ap.add_argument("--check", "--dry-run", dest="check_only", action="store_true", help="Verify zero drift without writing")
    ap.add_argument("--sync-catalog-tools", action="store_true", help="Also sync GewuSpace/tools/std-ops & packs into GewuForge/substrate/*-catalog")
    ap.add_argument("--sync-substrate", action="store_true", help="Run single-source catalog mirror sync/check directly")
    ap.add_argument("--source", default="workspace", choices=("workspace", "catalog"), help="Authoritative mirror side: workspace (std-ops & packs) or catalog (substrate/*-catalog)")
    ap.add_argument("--actor", default="")
    ap.add_argument("--trace", default="")
    ap.add_argument("--mount-mode", default="")
    ap.add_argument("--compact", action="store_true")
    args = ap.parse_args(argv)
    is_sync_sub = bool(args.sync_substrate or args.subcmd == "sync-substrate")

    ws_root = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or Path(__file__).resolve().parents[2]).resolve()
    if not args.check_only and (
        args.mount_mode.strip().lower() == "ro"
        or os.environ.get("GEWU_MOUNT_MODE", "").strip().lower() == "ro"
        or os.environ.get("GEWU_AUDIT_READONLY", "").strip() == "1"
    ):
        pl_ro = {"ok": False, "status": "GUARD: HALTED", "error_code": "E_READONLY_MOUNT", "message": "只读挂载模式或审计只读态下禁止执行工坊写入，请改用 --check 校验漂移"}
        sys.stdout.write(json.dumps(pl_ro, ensure_ascii=False) + "\n")
        return 2

    try:
        f_root = Path(__file__).resolve().parents[1]
        if is_sync_sub:
            cat_res = sync_workspace_catalogs(ws_root, f_root, check_only=args.check_only, source=args.source)
            if args.check_only and not cat_res["ok"]:
                drifts = [*cat_res["synced_tools"], *cat_res["synced_packs"], *cat_res["synced_hooks"]]
                raise BlueprintError(
                    "E_SUBSTRATE_MIRROR_DRIFT",
                    f"检出 {len(drifts)} 处母本镜像漂移（{', '.join(drifts[:5])}）；请执行 ./gewu.command forge sync-substrate 对齐单源镜像",
                    details=drifts,
                )
            reseal_cands_s: List[Path] = []
            if not args.check_only and cat_res.get("changed"):
                if (ws_root / "GewuForge").is_dir():
                    reseal_cands_s.append(ws_root / "GewuForge")
                for dnm in (cat_res.get("touched_domains") or []):
                    if (ws_root / dnm).is_dir():
                        reseal_cands_s.append(ws_root / dnm)
                resealed_s = auto_reseal_if_sys_authorized(ws_root, reseal_cands_s)
            else:
                resealed_s = []
            pl_s = {
                "schema": "gewu.substrate-sync/v1",
                "ok": True,
                "mode": "check" if args.check_only else "sync",
                **cat_res,
                **({"auto_resealed": resealed_s} if resealed_s else {}),
                "capsule": {
                    "tag": "[QA_GATE]" if args.check_only else "[DELIVERY_GATE]",
                    "summary": (
                        "母本 tool-catalog / pack-catalog 与空间 std-ops / packs / 标准探针 100% 零漂移一致"
                        if args.check_only
                        else f"已完成单源镜像同步（source={args.source}，tools={len(cat_res['synced_tools'])}，packs={len(cat_res['synced_packs'])}，hooks={len(cat_res['synced_hooks'])}）"
                    ),
                    "orbit_next": ["./gewu.command forge check --target all"],
                },
            }
            sys.stdout.write((json.dumps(pl_s, ensure_ascii=False, separators=(",", ":")) if args.compact else json.dumps(pl_s, ensure_ascii=False, indent=2)) + "\n")
            return 0

        targets = _resolve_targets(ws_root, args.target, scope=args.scope, sandbox=args.sandbox)
        results = [compile_domain_blueprint(d, check_only=args.check_only) for d in targets]
        cat_sync: Optional[Dict[str, Any]] = None
        substrate_drifts: List[str] = []
        pending_release_sync: List[str] = []
        resealed: List[str] = []
        if not args.check_only and not args.sandbox:
            if args.sync_catalog_tools or args.target.strip().lower() in ("", "all", "gewuforge", "forge"):
                cat_sync = sync_workspace_catalogs(ws_root, f_root, check_only=False, source=args.source)
            else:
                cat_probe = sync_workspace_catalogs(ws_root, f_root, check_only=True, source=args.source)
                if cat_probe.get("changed"):
                    cm_probe = _load_space_common(ws_root)
                    if has_active_approved_sys_lease(ws_root, "GewuForge/substrate", cm=cm_probe):
                        cat_sync = sync_workspace_catalogs(ws_root, f_root, check_only=False, source=args.source)
                    else:
                        substrate_drifts = [
                            *(cat_probe.get("synced_tools") or []),
                            *(cat_probe.get("synced_packs") or []),
                            *(cat_probe.get("synced_hooks") or []),
                        ]
            reseal_cands = list(targets)
            if cat_sync and cat_sync.get("changed"):
                if (ws_root / "GewuForge").is_dir():
                    reseal_cands.append(ws_root / "GewuForge")
                for dnm in (cat_sync.get("touched_domains") or []):
                    if (ws_root / dnm).is_dir():
                        reseal_cands.append(ws_root / dnm)
            resealed = auto_reseal_if_sys_authorized(ws_root, reseal_cands)
            if resealed:
                reg_p = ws_root / "GewuSpace/packages/registry.json"
                if reg_p.is_file() and not reg_p.is_symlink():
                    try:
                        reg_doms = (json.loads(reg_p.read_text("utf-8-sig")) or {}).get("domains") or {}
                        for dnm in resealed:
                            ent = reg_doms.get(dnm) if isinstance(reg_doms, dict) else None
                            if isinstance(ent, dict) and ent.get("sealed_release"):
                                pending_release_sync.append(dnm)
                    except (OSError, json.JSONDecodeError):
                        pass
        extra_hints: List[str] = []
        if resealed:
            extra_hints.append(f"SYS 授权自动重封：{', '.join(resealed)}")
        if pending_release_sync:
            extra_hints.append(f"待正式发布同步归档/预置包：{', '.join(pending_release_sync)}（forge certify -> publish -> pkg update）")
        if substrate_drifts:
            extra_hints.append(f"检测到 {len(substrate_drifts)} 处 substrate 镜像漂移（请执行 ./gewu.command forge sync-substrate）")
        payload = {
            "schema": "gewu.blueprint-compile/v1",
            "ok": True,
            "mode": "check" if args.check_only else "compile",
            "count": len(results),
            "results": results,
            **({"catalog_sync": cat_sync} if cat_sync is not None else {}),
            **({"auto_resealed": resealed} if resealed else {}),
            **({"pending_release_sync": pending_release_sync} if pending_release_sync else {}),
            **({"substrate_mirror_drift": substrate_drifts} if substrate_drifts else {}),
            "capsule": {
                "tag": "[QA_GATE]" if args.check_only else "[DELIVERY_GATE]",
                "summary": (
                    f"已校验 {len(results)} 个域的 blueprint.yaml -> schema/* 零漂移同步"
                    if args.check_only
                    else f"已从单源 blueprint.yaml 编译生成 {len(results)} 个域的 schema/* 与 rules.star"
                    + (f"（{'；'.join(extra_hints)}）" if extra_hints else "")
                ),
                "orbit_next": [f"./gewu.command forge check --target {args.target}"],
            },
        }
        txt = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) if args.compact else json.dumps(payload, ensure_ascii=False, indent=2)
        sys.stdout.write(txt + "\n")
        return 0
    except BlueprintError as exc:
        err_pl = {
            "ok": False,
            "status": "DELIVERY_GATE",
            "error_code": exc.code,
            "message": exc.message,
            **({"details": exc.details} if exc.details else {}),
        }
        sys.stdout.write(json.dumps(err_pl, ensure_ascii=False) + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
