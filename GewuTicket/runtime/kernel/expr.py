"""Deterministic AST whitelist evaluator: single-line expr & multi-line starlark_lite (schema/rules.star)."""
from __future__ import annotations

import ast
from dataclasses import dataclass
import functools, json, math, re, time
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Set, Tuple

from .codec import AttrDict, sha256_16

MAX_EXPR_CHARS = 120
MAX_AST_NODES = 64
MAX_COMP_DEPTH = 2
MAX_EVAL_STEPS = 5000

MAX_STAR_LINES = 360
MAX_STAR_SRC_BYTES = 262144
MAX_STAR_AST_NODES = 7200
MAX_STAR_STEPS = 25000
MAX_STAR_GATE_STEPS = 300000
STAR_STEPS_PER_CARD = 250
MAX_STAR_WALL_MS = 1000
MAX_STAR_STR_LEN = 262144
MAX_STAR_SEQ_LEN = 16384
MAX_STAR_DICT_LEN = 4096
MAX_STAR_INT_BITS = 4096
MAX_STAR_JSON_DEPTH = 32
MAX_STAR_JSON_NODES = 16384
MAX_REGEX_LEN = 512

_ERR_CODE_RE = re.compile(r"^E_[A-Z0-9_]{2,48}$")


class ExprError(ValueError):
    """Structured expression or starlark_lite sandbox error."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class EvalResult:
    passed: bool
    blame_ids: List[str]
    steps: int


@dataclass(frozen=True)
class StarEvalResult:
    passed: bool
    message: str
    blame_ids: List[str]
    value: Any
    steps: int
    error_code: str = ""
    input_required: bool = False


@dataclass(frozen=True)
class StarFunction:
    name: str
    params: Tuple[str, ...]
    defaults: Dict[str, Any]
    body: Tuple[ast.stmt, ...]


@dataclass(frozen=True)
class StarProgram:
    constants: Dict[str, Any]
    functions: Dict[str, StarFunction]


class _MissingAttr:
    """Sentinel returned for missing optional attributes on card/proxy objects."""

    def __bool__(self) -> bool:
        return False

    def __len__(self) -> int:
        return 0

    def __iter__(self) -> Iterator[Any]:
        return iter(())

    def __contains__(self, _item: Any) -> bool:
        return False

    def __eq__(self, other: Any) -> bool:
        return (
            other is None
            or isinstance(other, _MissingAttr)
            or (isinstance(other, str) and other == "")
        )

    def __ne__(self, other: Any) -> bool:
        return not self.__eq__(other)


_MISSING = _MissingAttr()


def _as_str(val: Any) -> str:
    if val is None or isinstance(val, _MissingAttr):
        return ""
    return str(val)


def _strip_chars(chars: Any) -> Optional[str]:
    if chars is None or isinstance(chars, _MissingAttr):
        return None
    return _as_str(chars)


def _cap_val(val: Any, is_star: bool = True) -> Any:
    """Enforce bounded memory/numeric limits on produced values."""
    ec = "E_STAR_STEP_LIMIT" if is_star else "E_EXPR_STEP_LIMIT"
    if isinstance(val, str) and len(val) > MAX_STAR_STR_LEN:
        raise ExprError(ec, f"字符串长度超过 {MAX_STAR_STR_LEN} 安全上限")
    if isinstance(val, (list, tuple)) and len(val) > MAX_STAR_SEQ_LEN:
        raise ExprError(ec, f"序列长度超过 {MAX_STAR_SEQ_LEN} 安全上限")
    if isinstance(val, Mapping) and len(val) > MAX_STAR_DICT_LEN:
        raise ExprError(ec, f"字典键数超过 {MAX_STAR_DICT_LEN} 安全上限")
    if isinstance(val, int) and not isinstance(val, bool) and val.bit_length() > MAX_STAR_INT_BITS:
        raise ExprError(ec, f"整数位宽超过 {MAX_STAR_INT_BITS} 安全上限")
    if isinstance(val, float) and not math.isfinite(val):
        raise ExprError("E_EXPR_TYPE", "浮点运算产生非法 NaN/Infinity")
    return val


def _parse_quantifier_end(pat: str, pos: int) -> Tuple[int, bool, bool, bool]:
    """If pat[pos:] starts with a regex quantifier, return (next_pos, has_quant, can_repeat_gt1, is_unbounded)."""
    n = len(pat)
    if pos >= n:
        return pos, False, False, False
    ch = pat[pos]
    if ch in ("*", "+"):
        nxt = pos + 1
        if nxt < n and pat[nxt] in ("?", "+"):
            nxt += 1
        return nxt, True, True, True
    if ch == "?":
        nxt = pos + 1
        if nxt < n and pat[nxt] in ("?", "+"):
            nxt += 1
        return nxt, True, False, False
    if ch == "{":
        m = re.match(r"\{(\d+)(?:,(\d*))?\}", pat[pos:])
        if m:
            nxt = pos + m.end()
            if nxt < n and pat[nxt] in ("?", "+"):
                nxt += 1
            lo = int(m.group(1))
            hi_s = m.group(2)
            repeats = (hi_s == "") or (lo > 1) or (hi_s is not None and int(hi_s) > 1)
            unbounded = (hi_s == "") or (hi_s is not None and int(hi_s) >= 32) or (hi_s is None and lo >= 32)
            return nxt, True, repeats, unbounded
    return pos, False, False, False


_RE_DIGITS = frozenset("0123456789")
_RE_WS = frozenset(" \t\r\n\f\v")
_RE_WORD = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")
_RE_CTRL_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "f": "\f", "v": "\v", "a": "\a"}
_RE_HEX_CHARS = frozenset("0123456789abcdefABCDEF")


def _fold_charset(
    cs: Optional[Tuple[bool, Set[str]]],
    ignorecase: bool,
) -> Optional[Tuple[bool, Set[str]]]:
    """Expand character set for case-insensitive (?i) matching."""
    if not ignorecase or cs is None:
        return cs
    neg, chars = cs
    folded: Set[str] = set()
    for c in chars:
        folded.add(c)
        lo = c.lower()
        hi = c.upper()
        if len(lo) == 1:
            folded.add(lo)
        if len(hi) == 1:
            folded.add(hi)
        if not neg:
            cf = c.casefold()
            if len(cf) == 1:
                folded.add(cf)
    return (neg, folded)


def _skip_verbose_ws(pat: str, pos: int, verbose: bool) -> int:
    """Skip unescaped whitespace and #... comments when re.VERBOSE (?x) is active."""
    if not verbose:
        return pos
    n = len(pat)
    while pos < n:
        if pat[pos] in " \t\r\n\f\v":
            pos += 1
        elif pat[pos] == "#":
            nl = pat.find("\n", pos + 1)
            pos = (nl + 1) if nl != -1 else n
        else:
            break
    return pos


def _parse_escape_atom(
    pat: str,
    pos: int,
    *,
    in_class: bool,
) -> Tuple[int, Optional[str], Optional[Tuple[bool, Set[str]]], bool, bool]:
    """Parse backslash escape at pos. Return (end_pos, lit_char, charset, is_anchor, is_backref)."""
    n = len(pat)
    if pos + 1 >= n:
        return n, None, None, False, False
    nxt_c = pat[pos + 1]
    if not in_class and nxt_c in ("b", "B", "A", "Z"):
        return pos + 2, None, None, True, False
    if nxt_c == "d":
        return pos + 2, None, (False, set(_RE_DIGITS)), False, False
    if nxt_c == "D":
        return pos + 2, None, (True, set(_RE_DIGITS)), False, False
    if nxt_c == "s":
        return pos + 2, None, (False, set(_RE_WS)), False, False
    if nxt_c == "S":
        return pos + 2, None, (True, set(_RE_WS)), False, False
    if nxt_c == "w":
        return pos + 2, None, (False, set(_RE_WORD)), False, False
    if nxt_c == "W":
        return pos + 2, None, (True, set(_RE_WORD)), False, False
    if nxt_c == "x":
        if pos + 4 <= n and all(h in _RE_HEX_CHARS for h in pat[pos + 2 : pos + 4]):
            lit = chr(int(pat[pos + 2 : pos + 4], 16))
            return pos + 4, lit, (False, {lit}), False, False
        return pos + 2, None, None, False, False
    if nxt_c == "u":
        if pos + 6 <= n and all(h in _RE_HEX_CHARS for h in pat[pos + 2 : pos + 6]):
            lit = chr(int(pat[pos + 2 : pos + 6], 16))
            return pos + 6, lit, (False, {lit}), False, False
        return pos + 2, None, None, False, False
    if nxt_c == "U":
        if pos + 10 <= n and all(h in _RE_HEX_CHARS for h in pat[pos + 2 : pos + 10]):
            cp = int(pat[pos + 2 : pos + 10], 16)
            if 0 <= cp <= 0x10FFFF:
                lit = chr(cp)
                return pos + 10, lit, (False, {lit}), False, False
        return pos + 2, None, None, False, False
    if nxt_c == "N":
        if pos + 2 < n and pat[pos + 2] == "{":
            end_b = pat.find("}", pos + 3)
            return ((end_b + 1) if end_b != -1 else (pos + 2)), None, None, False, False
        return pos + 2, None, None, False, False
    if nxt_c.isdigit():
        if in_class:
            m_oct = re.match(r"[0-7]{1,3}", pat[pos + 1 :])
            if m_oct:
                val = int(m_oct.group(0), 8)
                end_p = pos + 1 + m_oct.end()
                if val <= 0xFF:
                    lit = chr(val)
                    return end_p, lit, (False, {lit}), False, False
                return end_p, None, None, False, False
            return pos + 2, None, None, False, False
        if nxt_c == "0":
            m_oct = re.match(r"[0-7]{1,3}", pat[pos + 1 :])
            if m_oct:
                lit = chr(int(m_oct.group(0), 8))
                return pos + 1 + m_oct.end(), lit, (False, {lit}), False, False
            return pos + 2, None, None, False, False
        m_oct3 = re.match(r"[0-7]{3}", pat[pos + 1 :])
        if m_oct3:
            val = int(m_oct3.group(0), 8)
            if val <= 0xFF:
                lit = chr(val)
                return pos + 4, lit, (False, {lit}), False, False
            return pos + 4, None, None, False, False
        m_br = re.match(r"\d{1,2}", pat[pos + 1 :])
        end_p = pos + 1 + (m_br.end() if m_br else 1)
        return end_p, None, None, False, True
    if in_class and nxt_c == "b":
        return pos + 2, "\b", (False, {"\b"}), False, False
    lit = _RE_CTRL_ESCAPES.get(nxt_c, nxt_c)
    return pos + 2, lit, (False, {lit}), False, False


def _charset_union(
    a: Optional[Tuple[bool, Set[str]]],
    b: Optional[Tuple[bool, Set[str]]],
) -> Optional[Tuple[bool, Set[str]]]:
    if a is None or b is None:
        return None
    na, sa = a
    nb, sb = b
    if not na and not nb:
        return (False, sa | sb)
    if na and nb:
        return (True, sa & sb)
    if na and not nb:
        return (True, sa - sb)
    return (True, sb - sa)


def _charsets_overlap(
    a: Optional[Tuple[bool, Set[str]]],
    b: Optional[Tuple[bool, Set[str]]],
) -> bool:
    if a is None or b is None:
        return True
    na, sa = a
    nb, sb = b
    if na and nb:
        return True
    if not na and not nb:
        return bool(sa & sb)
    if na and not nb:
        return bool(sb - sa)
    return bool(sa - sb)


def _parse_char_class(
    pat: str,
    pos: int,
    *,
    ignorecase: bool = False,
) -> Tuple[int, Optional[Tuple[bool, Set[str]]]]:
    """Parse regex [...] character class starting at '[' into (end_pos, charset_or_None)."""
    n = len(pat)
    i = pos + 1
    neg = False
    if i < n and pat[i] == "^":
        neg = True
        i += 1
    chars: Set[str] = set()
    wild = False
    prev_lit: Optional[str] = None
    first = True
    while i < n:
        ch = pat[i]
        if ch == "]" and not first:
            return i + 1, (None if wild else _fold_charset((neg, chars), ignorecase))
        first = False
        if ch == "\\" and i + 1 < n:
            end_p, lit, ecs, _, _ = _parse_escape_atom(pat, i, in_class=True)
            i = end_p
            if lit is not None:
                chars.add(lit)
                prev_lit = lit
            elif ecs is None or ecs[0]:
                wild = True
                prev_lit = None
            else:
                chars.update(ecs[1])
                prev_lit = None
            continue
        if ch == "-" and prev_lit is not None and i + 1 < n and pat[i + 1] != "]":
            if pat[i + 1] == "\\" and i + 2 < n:
                end_p, end_lit, _, _, _ = _parse_escape_atom(pat, i + 1, in_class=True)
                i = end_p
                if end_lit is None:
                    wild = True
                    prev_lit = None
                    continue
                end_c = end_lit
            else:
                end_c = pat[i + 1]
                i += 2
            lo_o, hi_o = ord(prev_lit), ord(end_c)
            if lo_o <= hi_o:
                if hi_o - lo_o > 256:
                    wild = True
                else:
                    chars.update(chr(c) for c in range(lo_o, hi_o + 1))
            prev_lit = None
            continue
        chars.add(ch)
        prev_lit = ch
        i += 1
    return n, None


def _split_top_level_alts(expr: str, *, verbose: bool = False) -> List[str]:
    parts: List[str] = []
    cur: List[str] = []
    depth = 0
    in_cls = False
    n = len(expr)
    i = 0
    while i < n:
        ch = expr[i]
        if ch == "\\" and i + 1 < n:
            cur.append(ch)
            cur.append(expr[i + 1])
            i += 2
            continue
        if in_cls:
            if ch == "]":
                in_cls = False
            cur.append(ch)
            i += 1
            continue
        if verbose and ch == "#" and depth == 0:
            nl = expr.find("\n", i + 1)
            end_c = (nl + 1) if nl != -1 else n
            cur.append(expr[i:end_c])
            i = end_c
            continue
        if ch == "[":
            in_cls = True
            cur.append(ch)
            i += 1
            if i < n and expr[i] == "^":
                cur.append(expr[i])
                i += 1
            if i < n and expr[i] == "]":
                cur.append(expr[i])
                i += 1
            continue
        if ch == "(":
            depth += 1
            cur.append(ch)
        elif ch == ")":
            depth = max(0, depth - 1)
            cur.append(ch)
        elif ch == "|" and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    parts.append("".join(cur))
    return parts


def _find_matching_paren(pat: str, open_pos: int, *, verbose: bool = False) -> int:
    n = len(pat)
    i = open_pos + 1
    depth = 1
    in_cls = False
    while i < n:
        ch = pat[i]
        if ch == "\\":
            i += 2
            continue
        if in_cls:
            if ch == "]":
                in_cls = False
            i += 1
            continue
        if verbose and ch == "#":
            nl = pat.find("\n", i + 1)
            i = (nl + 1) if nl != -1 else n
            continue
        if ch == "[":
            in_cls = True
            i += 1
            if i < n and pat[i] == "^":
                i += 1
            if i < n and pat[i] == "]":
                i += 1
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n - 1


def _scan_global_regex_flags(pat: str) -> Tuple[bool, bool]:
    """Scan global inline (?aiLmsux) directives outside character classes; return (ignorecase, verbose)."""
    ic = False
    vb = False
    n = len(pat)
    i = 0
    in_cls = False
    while i < n:
        ch = pat[i]
        if ch == "\\":
            i += 2
            continue
        if in_cls:
            if ch == "]":
                in_cls = False
            i += 1
            continue
        if ch == "[":
            in_cls = True
            i += 1
            if i < n and pat[i] == "^":
                i += 1
            if i < n and pat[i] == "]":
                i += 1
            continue
        if ch == "(" and i + 1 < n and pat[i + 1] == "?":
            m_cmt = re.match(r"\?#[^)]*\)", pat[i + 1 :])
            if m_cmt:
                i += 1 + m_cmt.end()
                continue
            m_g = re.match(r"\?([aiLmsux]+)\)", pat[i + 1 :])
            if m_g:
                fl = m_g.group(1)
                if "i" in fl:
                    ic = True
                if "x" in fl:
                    vb = True
                i += 1 + m_g.end()
                continue
        i += 1
    return ic, vb


def _strip_group_prefix(
    pat: str,
    open_pos: int,
    cur_ic: bool = False,
    cur_vb: bool = False,
) -> Tuple[int, bool, bool, bool, bool]:
    """Return (body_start, is_zero_width, is_backref, new_ic, new_vb) for '(' at open_pos."""
    body_start = open_pos + 1
    if body_start < len(pat) and pat[body_start] == "?":
        m_pfx = re.match(
            r"\?(?:P<[^>]+>|P=[^)]+\)|#[^)]*\)|<=|<!|[aiLmsux-]+:|[aiLmsux-]+\)|[:=!>])",
            pat[body_start:],
        )
        if m_pfx:
            tok = m_pfx.group(0)
            body_start += m_pfx.end()
            if tok.startswith("?P="):
                return body_start, False, True, cur_ic, cur_vb
            if tok.startswith("?#") or tok.endswith(")"):
                return body_start, True, False, cur_ic, cur_vb
            if tok in ("?=", "?!", "?<=", "?<!"):
                return body_start, True, False, cur_ic, cur_vb
            if tok.endswith(":") and len(tok) > 2:
                spec = tok[1:-1]
                pos_f, neg_f = spec.split("-", 1) if "-" in spec else (spec, "")
                nic = True if "i" in pos_f else (False if "i" in neg_f else cur_ic)
                nvb = True if "x" in pos_f else (False if "x" in neg_f else cur_vb)
                return body_start, False, False, nic, nvb
    return body_start, False, False, cur_ic, cur_vb


def _first_charset_of_seq(
    seq: str,
    depth: int = 0,
    *,
    ignorecase: bool = False,
    verbose: bool = False,
) -> Tuple[Optional[Tuple[bool, Set[str]]], bool]:
    """Compute (first_charset, is_nullable) for a single regex concatenation branch."""
    if depth > 8:
        return None, True
    n = len(seq)
    i = 0
    acc: Optional[Tuple[bool, Set[str]]] = (False, set())
    saw_atom = False
    while i < n:
        i = _skip_verbose_ws(seq, i, verbose)
        if i >= n:
            break
        ch = seq[i]
        if ch in ("^", "$"):
            i += 1
            continue
        if ch == "\\":
            atom_end, _, acs, is_anchor, _ = _parse_escape_atom(seq, i, in_class=False)
            if is_anchor:
                i = atom_end
                continue
            acs = _fold_charset(acs, ignorecase)
            atom_nullable = False
        elif ch == ".":
            atom_end = i + 1
            acs = None
            atom_nullable = False
        elif ch == "[":
            atom_end, acs = _parse_char_class(seq, i, ignorecase=ignorecase)
            atom_nullable = False
        elif ch == "(":
            bstart, zw, is_br, g_ic, g_vb = _strip_group_prefix(seq, i, ignorecase, verbose)
            if is_br:
                atom_end = bstart
                acs = None
                atom_nullable = True
            elif zw and bstart > i + 1 and seq[bstart - 1] == ")":
                i = bstart
                continue
            else:
                close_pos = _find_matching_paren(seq, i, verbose=g_vb)
                atom_end = close_pos + 1
                if zw:
                    i = atom_end
                    continue
                inner = seq[bstart:close_pos]
                g_acc: Optional[Tuple[bool, Set[str]]] = (False, set())
                g_null = False
                for br in _split_top_level_alts(inner, verbose=g_vb):
                    b_cs, b_null = _first_charset_of_seq(br, depth + 1, ignorecase=g_ic, verbose=g_vb)
                    g_acc = _charset_union(g_acc, b_cs)
                    if b_null:
                        g_null = True
                acs = g_acc
                atom_nullable = g_null
        else:
            atom_end = i + 1
            acs = _fold_charset((False, {ch}), ignorecase)
            atom_nullable = False

        q_start = _skip_verbose_ws(seq, atom_end, verbose)
        q_end, has_q, _, _ = _parse_quantifier_end(seq, q_start)
        q_nullable = False
        if has_q:
            q_tok = seq[q_start:q_end]
            q_nullable = q_tok.startswith(("*", "?", "{0"))
        acc = _charset_union(acc, acs)
        saw_atom = True
        i = q_end if has_q else atom_end
        if not (atom_nullable or q_nullable):
            return acc, False
    return (acc if saw_atom else (False, set())), True


def _has_overlapping_alt_branches(
    inner: str,
    *,
    ignorecase: bool = False,
    verbose: bool = False,
) -> bool:
    """Detect nullable or first-charset-overlapping alternations (e.g. a|aa, [a-z]|aa, (?i)a|AA, \\x61|aa) in a repeated group."""
    parts = _split_top_level_alts(inner, verbose=verbose)
    if len(parts) < 2:
        return False
    branch_sets: List[Optional[Tuple[bool, Set[str]]]] = []
    for b in parts:
        if not b:
            return True
        b_cs, b_null = _first_charset_of_seq(b, ignorecase=ignorecase, verbose=verbose)
        if b_null:
            return True
        for prev_cs in branch_sets:
            if _charsets_overlap(prev_cs, b_cs):
                return True
        branch_sets.append(b_cs)
    return False


def _check_polynomial_quantifier_chains(
    seq: str,
    depth: int = 0,
    *,
    ignorecase: bool = False,
    verbose: bool = False,
) -> None:
    """Reject unparenthesized polynomial ReDoS chains (e.g. ^a*a*a*a*b$, .*a.*b.*c.*) while allowing delimited quantifiers."""
    if depth > 8:
        return
    for br in _split_top_level_alts(seq, verbose=verbose):
        n = len(br)
        i = 0
        # Track active chain of unbounded quantifiers whose charsets overlap intervening separators and each other.
        chain_cs: Optional[Tuple[bool, Set[str]]] = None
        chain_len = 0
        while i < n:
            i = _skip_verbose_ws(br, i, verbose)
            if i >= n:
                break
            ch = br[i]
            if ch in ("^", "$"):
                i += 1
                continue
            if ch == "\\":
                atom_end, _, acs, is_anchor, _ = _parse_escape_atom(br, i, in_class=False)
                if is_anchor:
                    i = atom_end
                    continue
                acs = _fold_charset(acs, ignorecase)
            elif ch == ".":
                atom_end = i + 1
                acs = None
            elif ch == "[":
                atom_end, acs = _parse_char_class(br, i, ignorecase=ignorecase)
            elif ch == "(":
                bstart, zw, is_br, g_ic, g_vb = _strip_group_prefix(br, i, ignorecase, verbose)
                if is_br:
                    atom_end = bstart
                    acs = None
                elif zw and bstart > i + 1 and br[bstart - 1] == ")":
                    i = bstart
                    continue
                else:
                    close_pos = _find_matching_paren(br, i, verbose=g_vb)
                    atom_end = close_pos + 1
                    if zw:
                        _check_polynomial_quantifier_chains(br[bstart:close_pos], depth + 1, ignorecase=g_ic, verbose=g_vb)
                        i = atom_end
                        continue
                    inner = br[bstart:close_pos]
                    _check_polynomial_quantifier_chains(inner, depth + 1, ignorecase=g_ic, verbose=g_vb)
                    g_acc: Optional[Tuple[bool, Set[str]]] = (False, set())
                    for g_br in _split_top_level_alts(inner, verbose=g_vb):
                        b_cs, _ = _first_charset_of_seq(g_br, depth + 1, ignorecase=g_ic, verbose=g_vb)
                        g_acc = _charset_union(g_acc, b_cs)
                    acs = g_acc
            else:
                atom_end = i + 1
                acs = _fold_charset((False, {ch}), ignorecase)

            q_start = _skip_verbose_ws(br, atom_end, verbose)
            q_end, has_q, _, is_unbounded = _parse_quantifier_end(br, q_start)
            i = q_end if has_q else atom_end
            if is_unbounded:
                if chain_len == 0:
                    chain_cs = acs
                    chain_len = 1
                elif _charsets_overlap(chain_cs, acs):
                    chain_len += 1
                    chain_cs = _charset_union(chain_cs, acs)
                    if chain_len >= 3:
                        raise ExprError("E_EXPR_REGEX", "正则包含高危连续可重叠无界量词链（防多项式 ReDoS）")
                else:
                    chain_cs = acs
                    chain_len = 1
            elif chain_len > 0:
                # A mandatory atom that cannot match chain_cs cleanly breaks backtracking ambiguity.
                q_tok = br[q_start:q_end] if has_q else ""
                is_opt = bool(has_q and q_tok.startswith(("?", "{0")))
                if not is_opt and not _charsets_overlap(chain_cs, acs):
                    chain_cs = None
                    chain_len = 0


@functools.lru_cache(maxsize=256)
def _compile_safe_regex(pat_s: str) -> re.Pattern[str]:
    """Validate and compile regex with static ReDoS guard (nested quantifiers, overlapping alts, polynomial chains)."""
    if len(pat_s) > MAX_REGEX_LEN:
        raise ExprError("E_EXPR_REGEX", f"正则模式长度超过 {MAX_REGEX_LEN} 安全上限")
    global_ic, global_vb = _scan_global_regex_flags(pat_s)
    n = len(pat_s)
    i = 0
    in_cls = False
    stack: List[Dict[str, Any]] = []
    while i < n:
        ch = pat_s[i]
        cur_ic = stack[-1]["ignorecase"] if stack else global_ic
        cur_vb = stack[-1]["verbose"] if stack else global_vb
        if ch == "\\":
            end_p, _, _, _, is_br = _parse_escape_atom(pat_s, i, in_class=in_cls)
            if not in_cls and is_br and stack:
                stack[-1]["has_backref"] = True
            i = end_p
            continue
        if in_cls:
            if ch == "]":
                in_cls = False
            i += 1
            continue
        if cur_vb and ch == "#":
            nl = pat_s.find("\n", i + 1)
            i = (nl + 1) if nl != -1 else n
            continue
        if ch == "[":
            in_cls = True
            i += 1
            if i < n and pat_s[i] == "^":
                i += 1
            if i < n and pat_s[i] == "]":
                i += 1
            continue
        if ch == "(":
            body_start, zw, is_br, g_ic, g_vb = _strip_group_prefix(pat_s, i, cur_ic, cur_vb)
            if is_br:
                if stack:
                    stack[-1]["has_backref"] = True
                i = body_start
                continue
            if zw and body_start > i + 1 and pat_s[body_start - 1] == ")":
                i = body_start
                continue
            stack.append({
                "start": body_start,
                "has_any_quant": False,
                "has_alt": False,
                "has_backref": False,
                "ignorecase": g_ic,
                "verbose": g_vb,
            })
            i = body_start
            continue
        if ch == "|":
            if stack:
                stack[-1]["has_alt"] = True
            i += 1
            continue
        if ch == ")":
            frame = stack.pop() if stack else None
            outer_vb = stack[-1]["verbose"] if stack else global_vb
            q_start = _skip_verbose_ws(pat_s, i + 1, outer_vb)
            nxt, has_q, rep_gt1, _ = _parse_quantifier_end(pat_s, q_start)
            if frame is not None:
                if rep_gt1:
                    inner = pat_s[frame["start"] : i]
                    if (
                        frame["has_any_quant"]
                        or frame["has_backref"]
                        or (
                            frame["has_alt"]
                            and _has_overlapping_alt_branches(
                                inner,
                                ignorecase=frame["ignorecase"],
                                verbose=frame["verbose"],
                            )
                        )
                    ):
                        raise ExprError("E_EXPR_REGEX", "正则包含高危嵌套重复量词或重叠分支回溯（防 ReDoS）")
                if stack and (has_q or frame["has_any_quant"]):
                    stack[-1]["has_any_quant"] = True
                if stack and frame["has_backref"]:
                    stack[-1]["has_backref"] = True
            i = nxt if has_q else i + 1
            continue
        if ch in ("*", "+", "?", "{"):
            nxt, has_q, _, _ = _parse_quantifier_end(pat_s, i)
            if has_q and stack:
                stack[-1]["has_any_quant"] = True
            i = nxt if has_q else i + 1
            continue
        i += 1
    _check_polynomial_quantifier_chains(pat_s, ignorecase=global_ic, verbose=global_vb)
    try:
        return re.compile(pat_s)
    except re.error as exc:
        raise ExprError("E_EXPR_REGEX", f"正则语法错误：{exc}") from exc


def _safe_matches(text: Any, pat: Any) -> bool:
    if pat is None or isinstance(pat, _MissingAttr) or str(pat) == "":
        raise ExprError("E_EXPR_EMPTY_REGEX", "matches() 正则模式不能为空或未定义")
    compiled = _compile_safe_regex(str(pat))
    if text is None or isinstance(text, _MissingAttr):
        return False
    if isinstance(text, Mapping):
        src = "\n".join(str(v) for v in text.values())
    elif isinstance(text, (list, tuple)):
        src = "\n".join(str(v) for v in text)
    else:
        src = str(text)
    if len(src) > MAX_STAR_STR_LEN:
        raise ExprError("E_STAR_STEP_LIMIT", f"正则匹配文本长度超过 {MAX_STAR_STR_LEN} 安全上限")
    return bool(compiled.search(src))


def _safe_join(sep: Any, items: Any) -> str:
    if isinstance(items, _MissingAttr) or items is None:
        return ""
    if not isinstance(items, Iterable) or isinstance(items, (str, bytes)):
        raise ExprError("E_EXPR_ITER", "join() 第二个参数须为非字符串序列")
    sep_s = _as_str(sep)
    sep_len = len(sep_s)
    parts: List[str] = []
    total_len = 0
    for idx, item in enumerate(items):
        if idx >= MAX_STAR_SEQ_LEN:
            raise ExprError("E_STAR_STEP_LIMIT", f"序列长度超过 {MAX_STAR_SEQ_LEN} 安全上限")
        piece = _as_str(item)
        total_len += len(piece) + (sep_len if idx > 0 else 0)
        if total_len > MAX_STAR_STR_LEN:
            raise ExprError("E_STAR_STEP_LIMIT", f"字符串长度超过 {MAX_STAR_STR_LEN} 安全上限")
        parts.append(piece)
    return sep_s.join(parts)


def _safe_replace(s: Any, old: Any, new: Any, count: int = -1) -> str:
    src = _as_str(s)
    old_s = _as_str(old)
    new_s = _as_str(new)
    cnt = int(count)
    if len(src) > MAX_STAR_STR_LEN:
        raise ExprError("E_STAR_STEP_LIMIT", f"字符串长度超过 {MAX_STAR_STR_LEN} 安全上限")
    if len(new_s) > len(old_s):
        occurrences = (len(src) + 1) if old_s == "" else src.count(old_s)
        if cnt >= 0:
            occurrences = min(occurrences, cnt)
        projected = len(src) + occurrences * (len(new_s) - len(old_s))
        if projected > MAX_STAR_STR_LEN:
            raise ExprError("E_STAR_STEP_LIMIT", f"字符串长度超过 {MAX_STAR_STR_LEN} 安全上限")
    return _cap_val(src.replace(old_s, new_s, cnt))


def _safe_re_sub(pat: Any, repl: Any, text: Any, count: int = 0) -> str:
    if pat is None or isinstance(pat, _MissingAttr) or str(pat) == "":
        raise ExprError("E_EXPR_EMPTY_REGEX", "re_sub() 正则模式不能为空")
    compiled = _compile_safe_regex(str(pat))
    repl_s = _as_str(repl)
    txt_s = _as_str(text)
    if len(txt_s) > MAX_STAR_STR_LEN:
        raise ExprError("E_STAR_STEP_LIMIT", f"字符串长度超过 {MAX_STAR_STR_LEN} 安全上限")
    total_len = len(txt_s)
    matches_seen = 0

    def _bounded_repl(match: re.Match[str]) -> str:
        nonlocal total_len, matches_seen
        matches_seen += 1
        if matches_seen > MAX_STAR_SEQ_LEN:
            raise ExprError("E_STAR_STEP_LIMIT", f"re_sub() 匹配次数超过 {MAX_STAR_SEQ_LEN} 安全上限")
        expanded = match.expand(repl_s)
        total_len += len(expanded) - (match.end() - match.start())
        if total_len > MAX_STAR_STR_LEN:
            raise ExprError("E_STAR_STEP_LIMIT", f"字符串长度超过 {MAX_STAR_STR_LEN} 安全上限")
        return expanded

    try:
        return _cap_val(compiled.sub(_bounded_repl, txt_s, count=max(0, int(count))))
    except re.error as exc:
        raise ExprError("E_EXPR_REGEX", f"正则语法错误：{exc}") from exc


def _safe_re_findall(pat: Any, text: Any) -> List[Any]:
    if pat is None or isinstance(pat, _MissingAttr) or str(pat) == "":
        raise ExprError("E_EXPR_EMPTY_REGEX", "re_findall() 正则模式不能为空")
    compiled = _compile_safe_regex(str(pat))
    txt_s = _as_str(text)
    if len(txt_s) > MAX_STAR_STR_LEN:
        raise ExprError("E_STAR_STEP_LIMIT", f"字符串长度超过 {MAX_STAR_STR_LEN} 安全上限")
    out: List[Any] = []
    total_chars = 0
    groups = compiled.groups
    for match in compiled.finditer(txt_s):
        if len(out) >= MAX_STAR_SEQ_LEN:
            raise ExprError("E_STAR_STEP_LIMIT", f"序列长度超过 {MAX_STAR_SEQ_LEN} 安全上限")
        if groups == 0:
            item: Any = match.group(0)
            total_chars += len(item)
        elif groups == 1:
            item = match.group(1) if match.group(1) is not None else ""
            total_chars += len(item)
        else:
            item = tuple(g if g is not None else "" for g in match.groups())
            total_chars += sum(len(g) for g in item)
        if total_chars > MAX_STAR_STR_LEN:
            raise ExprError("E_STAR_STEP_LIMIT", f"字符串长度超过 {MAX_STAR_STR_LEN} 安全上限")
        out.append(item)
    return out


def _check_json_bounds(val: Any, depth: int, budget: List[int]) -> None:
    if depth > MAX_STAR_JSON_DEPTH:
        raise ExprError("E_STAR_STEP_LIMIT", f"canon_json() 嵌套深度超过 {MAX_STAR_JSON_DEPTH} 安全上限")
    budget[0] += 1
    if budget[0] > MAX_STAR_JSON_NODES:
        raise ExprError("E_STAR_STEP_LIMIT", f"canon_json() 展开节点数超过 {MAX_STAR_JSON_NODES} 安全上限")
    if isinstance(val, Mapping):
        for mk, mv in val.items():
            _check_json_bounds(mk, depth + 1, budget)
            _check_json_bounds(mv, depth + 1, budget)
    elif isinstance(val, (list, tuple)):
        for item in val:
            _check_json_bounds(item, depth + 1, budget)
    elif isinstance(val, str) and len(val) > MAX_STAR_STR_LEN:
        raise ExprError("E_STAR_STEP_LIMIT", f"字符串长度超过 {MAX_STAR_STR_LEN} 安全上限")
    elif isinstance(val, int) and not isinstance(val, bool) and val.bit_length() > MAX_STAR_INT_BITS:
        raise ExprError("E_STAR_STEP_LIMIT", f"整数位宽超过 {MAX_STAR_INT_BITS} 安全上限")


def _safe_canon_json(val: Any) -> str:
    _check_json_bounds(val, 0, [0])
    return _cap_val(json.dumps(val, ensure_ascii=False, sort_keys=True))


def _safe_merge(a: Any, b: Any) -> AttrDict:
    merged = AttrDict(
        {
            **(a if isinstance(a, Mapping) else {}),
            **(b if isinstance(b, Mapping) else {}),
        }
    )
    return _cap_val(merged)


def _safe_omit(d: Any, ks: Any) -> AttrDict:
    drop = set(ks) if isinstance(ks, Iterable) and not isinstance(ks, (str, bytes)) else set()
    return _cap_val(
        AttrDict({k: v for k, v in (d.items() if isinstance(d, Mapping) else ()) if k not in drop})
    )


def _safe_table_by_heading(tables: Any, kw: Any) -> List[Any]:
    if hasattr(tables, "by_heading") and callable(tables.by_heading):
        return _cap_val(list(tables.by_heading(_as_str(kw))))
    return []


def _safe_list(it: Any = ()) -> List[Any]:
    if isinstance(it, _MissingAttr) or it is None:
        return []
    out: List[Any] = []
    for item in it:
        if len(out) >= MAX_STAR_SEQ_LEN:
            raise ExprError("E_STAR_STEP_LIMIT", f"序列长度超过 {MAX_STAR_SEQ_LEN} 安全上限")
        out.append(item)
    return out


def _safe_tuple(it: Any = ()) -> Tuple[Any, ...]:
    return tuple(_safe_list(it))


def _safe_sum(items: Any, start: Any = 0) -> Any:
    if isinstance(items, _MissingAttr) or items is None:
        return _cap_val(start)
    if not isinstance(items, Iterable) or isinstance(items, (str, bytes)):
        raise ExprError("E_EXPR_ITER", "sum() 参数须为数值序列")
    if not isinstance(start, (int, float)) or isinstance(start, bool):
        raise ExprError("E_EXPR_TYPE", "sum() 起始值仅支持数值")
    total: Any = _cap_val(start)
    for idx, item in enumerate(items):
        if idx >= MAX_STAR_SEQ_LEN:
            raise ExprError("E_STAR_STEP_LIMIT", f"序列长度超过 {MAX_STAR_SEQ_LEN} 安全上限")
        if not isinstance(item, (int, float)):
            raise ExprError("E_EXPR_TYPE", "sum() 元素仅支持数值或布尔值")
        total = _cap_val(total + item)
    return total


ALLOWED_CALLABLES: Dict[str, Callable[..., Any]] = {
    "all": all,
    "any": any,
    "len": len,
    "sum": _safe_sum,
    "count": lambda it: sum(1 for x in it if x),
    "matches": _safe_matches,
}

STAR_BUILTINS: Dict[str, Callable[..., Any]] = {
    **ALLOWED_CALLABLES,
    "min": min,
    "max": max,
    "sorted": lambda it: _cap_val(sorted(_safe_list(it))),
    "bool": bool,
    "int": lambda v: _cap_val(int(v)),
    "str": _as_str,
    "list": _safe_list,
    "tuple": _safe_tuple,
    "strip": lambda s, c=None: _as_str(s).strip(_strip_chars(c)),
    "lstrip": lambda s, c=None: _as_str(s).lstrip(_strip_chars(c)),
    "rstrip": lambda s, c=None: _as_str(s).rstrip(_strip_chars(c)),
    "lower": lambda s: _as_str(s).lower(),
    "upper": lambda s: _as_str(s).upper(),
    "starts_with": lambda s, p: _as_str(s).startswith(_as_str(p)),
    "ends_with": lambda s, p: _as_str(s).endswith(_as_str(p)),
    "lines": lambda s: _cap_val(_as_str(s).splitlines()),
    "split": lambda s, sep=None: _cap_val(
        _as_str(s).split(_strip_chars(sep)) if _strip_chars(sep) is not None else _as_str(s).split()
    ),
    "join": _safe_join,
    "replace": _safe_replace,
    "re_sub": _safe_re_sub,
    "re_findall": _safe_re_findall,
    "sha16": lambda v: sha256_16(_as_str(v)),
    "canon_json": _safe_canon_json,
    "dict_keys": lambda d: list(d.keys()) if isinstance(d, Mapping) else [],
    "dict_values": lambda d: list(d.values()) if isinstance(d, Mapping) else [],
    "get_field": lambda d, k, default=None: d.get(k, default) if isinstance(d, Mapping) else default,
    "merge": _safe_merge,
    "omit": _safe_omit,
    "table_by_heading": _safe_table_by_heading,
}

_STAR_RESERVED = frozenset(STAR_BUILTINS) | frozenset({"fail", "check", "True", "False", "None"})

_ALLOWED_EXPR_NODES = (
    ast.Expression,
    ast.BoolOp,
    ast.And,
    ast.Or,
    ast.UnaryOp,
    ast.Not,
    ast.USub,
    ast.Compare,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.In,
    ast.NotIn,
    ast.BinOp,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.IfExp,
    ast.Constant,
    ast.List,
    ast.Tuple,
    ast.Dict,
    ast.Subscript,
    ast.Attribute,
    ast.GeneratorExp,
    ast.ListComp,
    ast.comprehension,
    ast.Call,
    ast.Name,
    ast.keyword,
    ast.Load,
    ast.Store,
    *((getattr(ast, "Index"),) if hasattr(ast, "Index") else ()),
)


def _check_comp_depth(
    node: ast.AST,
    cur: int = 0,
    parent: Any = None,
    *,
    allow_seq_wrap: bool = False,
) -> None:
    alw_fn = ("all", "any", "sum", "count", *(("list", "tuple") if allow_seq_wrap else ()))
    if isinstance(node, ast.GeneratorExp) and not (
        isinstance(parent, ast.Call)
        and isinstance(parent.func, ast.Name)
        and parent.func.id in alw_fn
        and node in parent.args
    ):
        raise ExprError(
            "E_EXPR_BARE_GENERATOR",
            "禁止裸生成器作为布尔条件，请配合 all()/any()/sum()/count() 使用",
        )
    nxt = cur + (len(node.generators) if isinstance(node, (ast.GeneratorExp, ast.ListComp)) else 0)
    if nxt > MAX_COMP_DEPTH:
        raise ExprError("E_EXPR_COMP_DEPTH", f"推导嵌套超过 {MAX_COMP_DEPTH}")
    for child in ast.iter_child_nodes(node):
        _check_comp_depth(child, nxt, node, allow_seq_wrap=allow_seq_wrap)


@functools.lru_cache(maxsize=256)
def compile_and_check_expr(expr_text: str) -> ast.Expression:
    """Parse and statically verify a single-line boolean expression (cached)."""
    if not isinstance(expr_text, str) or not expr_text.strip():
        raise ExprError("E_EXPR_EMPTY", "单行布尔断言不能为空")
    if "\n" in expr_text or "\r" in expr_text:
        raise ExprError("E_EXPR_MULTILINE", "布尔断言须为单行表达式")
    if len(expr_text) > MAX_EXPR_CHARS:
        raise ExprError("E_EXPR_TOO_LONG", f"单行布尔断言超过 {MAX_EXPR_CHARS} 字符上限")
    try:
        tree = ast.parse(expr_text, mode="eval")
    except SyntaxError as exc:
        raise ExprError("E_EXPR_SYNTAX", f"布尔断言语法错误：{exc.msg}") from exc
    nodes = list(ast.walk(tree))
    if len(nodes) > MAX_AST_NODES:
        raise ExprError("E_EXPR_COMPLEXITY", f"AST 节点数 ({len(nodes)}) > {MAX_AST_NODES}")
    for node in nodes:
        if not isinstance(node, _ALLOWED_EXPR_NODES) or isinstance(
            node, (ast.Dict, ast.Mult, ast.keyword)
        ):
            raise ExprError("E_EXPR_FORBIDDEN_NODE", f"禁用 AST 结构 '{type(node).__name__}'")
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise ExprError("E_EXPR_PRIVATE_ATTR", f"禁止访问私有属性 '{node.attr}'")
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            raise ExprError("E_EXPR_PRIVATE_NAME", f"禁止下划线标识符 '{node.id}'")
        if isinstance(node, ast.Call) and (
            not isinstance(node.func, ast.Name)
            or node.func.id not in ALLOWED_CALLABLES
            or node.keywords
        ):
            raise ExprError("E_EXPR_FORBIDDEN_CALL", "函数调用不在 6 函数只读白名单内")
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Slice):
            raise ExprError("E_EXPR_FORBIDDEN_NODE", "下标访问禁止切片区间语法")
    _check_comp_depth(tree, 0, None)
    return tree


def _freeze_const(val: Any) -> Any:
    if isinstance(val, (list, tuple)):
        return tuple(_freeze_const(x) for x in val)
    if isinstance(val, dict):
        return AttrDict({k: _freeze_const(v) for k, v in val.items()})
    return val


def _norm_blames(raw: Any) -> List[str]:
    if raw is None or isinstance(raw, _MissingAttr):
        return []
    if isinstance(raw, str):
        return [raw.strip()] if raw.strip() else []
    if isinstance(raw, Mapping):
        return [str(raw["id"]).strip()] if raw.get("id") else []
    out: List[str] = []
    for item in raw if isinstance(raw, (list, tuple)) else ():
        if isinstance(item, Mapping) and item.get("id"):
            text = str(item["id"]).strip()
        else:
            text = str(item or "").strip()
        if text and text not in out:
            out.append(text)
    return out


class _StarReturn(Exception):
    def __init__(self, val: Any) -> None: self.val = val


class _StarBreak(Exception): pass
class _StarContinue(Exception): pass


class _StarRuleFail(Exception):
    def __init__(self, msg: str, blames: List[str], code: str = "", input_required: bool = False) -> None:
        self.msg, self.blames, self.code, self.input_required = msg, blames, code, input_required


def gate_star_step_budget(card_count: int) -> int:
    """Scale gate Starlark step budget linearly with active card count within hard safety ceiling."""
    return min(MAX_STAR_GATE_STEPS, MAX_STAR_STEPS + STAR_STEPS_PER_CARD * max(0, int(card_count)))


class _Evaluator:
    """Bounded step-counting & wall-clock evaluator for single-line expr and starlark_lite."""

    def __init__(self, root_env: Mapping[str, Any], *, max_steps: int = MAX_EVAL_STEPS, max_wall_ms: int = 0, star_prog: Optional[StarProgram] = None) -> None:
        self.root_env = dict(root_env)
        self.steps = 0
        self.max_steps = max_steps
        self.max_wall_ms = max_wall_ms
        self._t0 = time.perf_counter() if max_wall_ms > 0 else 0.0
        self.star_prog = star_prog
        self._callables = STAR_BUILTINS if star_prog is not None else ALLOWED_CALLABLES
        self._in_star_fn = 0

    def _tick(self) -> None:
        self.steps += 1
        if self.steps > self.max_steps:
            code = "E_STAR_STEP_LIMIT" if self.star_prog is not None else "E_EXPR_STEP_LIMIT"
            raise ExprError(code, f"求值步数超过 {self.max_steps}")
        if self.max_wall_ms > 0 and (self.steps & 1023) == 0 and (time.perf_counter() - self._t0) * 1000.0 > self.max_wall_ms:
            code = "E_STAR_STEP_LIMIT" if self.star_prog is not None else "E_EXPR_STEP_LIMIT"
            raise ExprError(code, f"求值耗时超过 {self.max_wall_ms}ms 安全上限")

    def ev(self, node: ast.AST, loc: Dict[str, Any]) -> Any:
        self._tick()
        is_star = self.star_prog is not None
        if isinstance(node, ast.Expression):
            return self.ev(node.body, loc)
        if isinstance(node, ast.Constant):
            return _cap_val(node.value, is_star)
        if isinstance(node, ast.Name):
            if node.id in loc:
                return loc[node.id]
            if self.star_prog is not None and node.id in self.star_prog.constants:
                return self.star_prog.constants[node.id]
            # Inside a starlark_lite function body, enforce strict lexical scope (no implicit root_env leak).
            if self._in_star_fn == 0 and node.id in self.root_env:
                return self.root_env[node.id]
            if node.id in ("True", "False", "None"):
                return {"True": True, "False": False, "None": None}[node.id]
            raise ExprError("E_EXPR_UNDEFINED_VAR", f"未定义变量 '{node.id}'")
        if isinstance(node, ast.List):
            return _cap_val([self.ev(e, loc) for e in node.elts], is_star)
        if isinstance(node, ast.Tuple):
            return _cap_val(tuple(self.ev(e, loc) for e in node.elts), is_star)
        if isinstance(node, ast.Dict):
            res_dict = AttrDict()
            for k_node, v_node in zip(node.keys, node.values):
                if k_node is None:
                    raise ExprError("E_STAR_FORBIDDEN_NODE", "禁止字典 ** 展开语法")
                res_dict[self.ev(k_node, loc)] = self.ev(v_node, loc)
            return _cap_val(res_dict, is_star)
        if isinstance(node, ast.UnaryOp):
            val = self.ev(node.operand, loc)
            if isinstance(node.op, ast.Not):
                return not bool(val)
            if isinstance(node.op, ast.USub) and isinstance(val, (int, float)) and not isinstance(val, bool):
                return _cap_val(-val, is_star)
            raise ExprError("E_EXPR_TYPE", "非法一元运算")
        if isinstance(node, ast.BinOp):
            left = self.ev(node.left, loc)
            right = self.ev(node.right, loc)
            if isinstance(node.op, ast.Mult):
                if (
                    isinstance(left, (int, float))
                    and not isinstance(left, bool)
                    and isinstance(right, (int, float))
                    and not isinstance(right, bool)
                ):
                    if isinstance(left, int) and isinstance(right, int):
                        if left.bit_length() + right.bit_length() > MAX_STAR_INT_BITS + 2:
                            ec = "E_STAR_STEP_LIMIT" if is_star else "E_EXPR_STEP_LIMIT"
                            raise ExprError(ec, f"整数位宽超过 {MAX_STAR_INT_BITS} 安全上限")
                    return _cap_val(left * right, is_star)
                raise ExprError("E_EXPR_TYPE", "乘法仅支持数值运算，禁止字符串或序列倍增")
            if isinstance(node.op, ast.Add):
                return _cap_val(left + right, is_star)
            if isinstance(node.op, ast.Sub):
                return _cap_val(left - right, is_star)
            raise ExprError("E_EXPR_FORBIDDEN_NODE", f"禁用二元运算符 '{type(node.op).__name__}'")
        if isinstance(node, ast.BoolOp):
            is_and = isinstance(node.op, ast.And)
            val: Any = is_and
            for child in node.values:
                val = self.ev(child, loc)
                if bool(val) != is_and:
                    return val
            return val
        if isinstance(node, ast.IfExp):
            return self.ev(node.body if self.ev(node.test, loc) else node.orelse, loc)
        if isinstance(node, ast.Compare):
            left = self.ev(node.left, loc)
            for op, comp in zip(node.ops, node.comparators):
                right = self.ev(comp, loc)
                if isinstance(op, (ast.In, ast.NotIn)) and (
                    right is None
                    or isinstance(right, _MissingAttr)
                    or ((left is None or isinstance(left, _MissingAttr)) and isinstance(right, str))
                ):
                    ok = isinstance(op, ast.NotIn)
                elif isinstance(op, ast.Eq):
                    ok = left == right
                elif isinstance(op, ast.NotEq):
                    ok = left != right
                elif isinstance(op, ast.Lt):
                    ok = left < right
                elif isinstance(op, ast.LtE):
                    ok = left <= right
                elif isinstance(op, ast.Gt):
                    ok = left > right
                elif isinstance(op, ast.GtE):
                    ok = left >= right
                elif isinstance(op, ast.In):
                    ok = left in right
                elif isinstance(op, ast.NotIn):
                    ok = left not in right
                else:
                    raise ExprError("E_EXPR_FORBIDDEN_NODE", f"禁用比较运算符 '{type(op).__name__}'")
                if not ok:
                    return False
                left = right
            return True
        if isinstance(node, ast.Attribute):
            target = self.ev(node.value, loc)
            root_id = self._root_name(node.value)
            if isinstance(target, Mapping) and node.attr in target:
                return target[node.attr]
            if not isinstance(target, (Mapping, _MissingAttr)) and target is not None and hasattr(target, node.attr):
                val = getattr(target, node.attr)
                if callable(val):
                    raise ExprError("E_EXPR_FORBIDDEN_CALL", f"禁止调用对象方法 '{node.attr}'")
                return val
            if root_id == "dicts":
                raise ExprError("E_EXPR_UNKNOWN_DICT", f"引用了未定义的词表键 '{node.attr}'")
            return _MISSING
        if isinstance(node, ast.Subscript):
            target = self.ev(node.value, loc)
            sl_node = (
                node.slice.value
                if (hasattr(ast, "Index") and isinstance(node.slice, getattr(ast, "Index")))
                else node.slice
            )
            key = self.ev(sl_node, loc)
            try:
                return target[key]
            except (KeyError, IndexError, TypeError) as exc:
                raise ExprError("E_EXPR_SUBSCRIPT", f"非法下标访问 [{key!r}]") from exc
        if isinstance(node, ast.ListComp):
            return _cap_val(list(self._comp(node.elt, node.generators, 0, loc)), is_star)
        if isinstance(node, ast.GeneratorExp):
            return self._comp(node.elt, node.generators, 0, loc)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            fn = node.func.id
            pargs = [self.ev(a, loc) for a in node.args]
            kwargs = {kw.arg: self.ev(kw.value, loc) for kw in node.keywords if kw.arg}
            if self.star_prog is not None and fn in ("fail", "check"):
                if fn == "check" and bool(pargs[0] if pargs else kwargs.get("cond", False)):
                    return True
                off = 0 if fn == "fail" else 1
                raw_code = _as_str(pargs[off + 2] if len(pargs) > off + 2 else kwargs.get("code", "")).strip()
                if raw_code and not _ERR_CODE_RE.fullmatch(raw_code):
                    raise ExprError("E_STAR_INVALID_CODE", f"非法错误码 '{raw_code}'")
                ireq = bool(pargs[off + 3] if len(pargs) > off + 3 else kwargs.get("input_required", False))
                msg = (
                    _as_str(pargs[off] if len(pargs) > off else kwargs.get("msg", "规则校验未通过"))
                    or "规则校验未通过"
                )
                blames = _norm_blames(pargs[off + 1] if len(pargs) > off + 1 else kwargs.get("blame"))
                raise _StarRuleFail(msg, blames, raw_code, ireq)
            if self.star_prog is not None and fn in self.star_prog.functions:
                return self.call_star_fn(self.star_prog.functions[fn], pargs, kwargs)
            return self._callables[fn](*pargs, **kwargs)
        raise ExprError("E_EXPR_FORBIDDEN_NODE", f"不支持的节点 {type(node).__name__}")

    def call_star_fn(
        self,
        fdef: StarFunction,
        pargs: Sequence[Any],
        kwargs: Mapping[str, Any],
    ) -> Any:
        if len(pargs) > len(fdef.params):
            raise ExprError("E_STAR_ARITY", f"函数 '{fdef.name}' 参数过多（期望 <= {len(fdef.params)}）")
        floc: Dict[str, Any] = {fdef.params[i]: pv for i, pv in enumerate(pargs)}
        for k, kv in kwargs.items():
            if k not in fdef.params or k in floc:
                raise ExprError("E_STAR_ARITY", f"函数 '{fdef.name}' 参数 '{k}' 非法或重复")
            floc[k] = kv
        for pn in fdef.params:
            if pn not in floc:
                if pn in fdef.defaults:
                    floc[pn] = fdef.defaults[pn]
                else:
                    raise ExprError("E_STAR_ARITY", f"函数 '{fdef.name}' 缺少必填参数 '{pn}'")
        self._in_star_fn += 1
        try:
            self._exec_block(fdef.body, floc)
        except _StarReturn as ret:
            return ret.val
        finally:
            self._in_star_fn -= 1
        return None

    def _exec_block(self, stmts: Sequence[ast.stmt], loc: Dict[str, Any]) -> None:
        is_star = self.star_prog is not None
        for stmt in stmts:
            self._tick()
            if isinstance(stmt, ast.Pass):
                continue
            if isinstance(stmt, ast.Expr):
                if isinstance(self.ev(stmt.value, loc), Iterator):
                    raise ExprError("E_EXPR_BARE_GENERATOR", "禁止悬空生成器表达式")
            elif isinstance(stmt, ast.Assign):
                val = self.ev(stmt.value, loc)
                for tgt in stmt.targets:
                    self._bind(tgt, val, loc)
            elif isinstance(stmt, ast.AugAssign) and isinstance(stmt.target, ast.Name):
                cur = self.ev(ast.Name(id=stmt.target.id, ctx=ast.Load()), loc)
                rhs = self.ev(stmt.value, loc)
                if isinstance(stmt.op, ast.Add):
                    loc[stmt.target.id] = _cap_val(cur + rhs, is_star)
                elif isinstance(stmt.op, ast.Sub):
                    loc[stmt.target.id] = _cap_val(cur - rhs, is_star)
                else:
                    raise ExprError("E_STAR_FORBIDDEN_NODE", "增量赋值仅支持 += 与 -=")
            elif isinstance(stmt, ast.If):
                branch = stmt.body if bool(self.ev(stmt.test, loc)) else stmt.orelse
                self._exec_block(branch, loc)
            elif isinstance(stmt, ast.For):
                iterable = self.ev(stmt.iter, loc)
                if isinstance(iterable, _MissingAttr) or iterable is None:
                    continue
                if not isinstance(iterable, Iterable) or isinstance(iterable, (str, bytes)):
                    raise ExprError("E_EXPR_ITER", "for 循环目标须为非字符串序列")
                for item in iterable:
                    self._tick()
                    self._bind(stmt.target, item, loc)
                    try:
                        self._exec_block(stmt.body, loc)
                    except _StarContinue:
                        continue
                    except _StarBreak:
                        break
            elif isinstance(stmt, ast.Break):
                raise _StarBreak()
            elif isinstance(stmt, ast.Continue):
                raise _StarContinue()
            elif isinstance(stmt, ast.Return):
                raise _StarReturn(self.ev(stmt.value, loc) if stmt.value is not None else None)
            else:
                raise ExprError("E_STAR_FORBIDDEN_NODE", f"不支持的语句 {type(stmt).__name__}")

    def _comp(
        self,
        elt: ast.AST,
        gens: List[ast.comprehension],
        idx: int,
        loc: Dict[str, Any],
    ) -> Iterator[Any]:
        if idx >= len(gens):
            yield self.ev(elt, loc)
            return
        gen = gens[idx]
        iterable = self.ev(gen.iter, loc)
        if isinstance(iterable, _MissingAttr) or iterable is None:
            return
        if not isinstance(iterable, Iterable) or isinstance(iterable, (str, bytes)):
            raise ExprError("E_EXPR_ITER", "推导目标须为非字符串序列")
        for item in iterable:
            self._tick()
            scoped = dict(loc)
            self._bind(gen.target, item, scoped)
            if all(bool(self.ev(cond, scoped)) for cond in gen.ifs):
                yield from self._comp(elt, gens, idx + 1, scoped)

    @staticmethod
    def _root_name(node: ast.AST) -> str:
        cur = node
        while isinstance(cur, ast.Attribute):
            cur = cur.value
        return cur.id if isinstance(cur, ast.Name) else ""

    def _bind(self, target: ast.AST, val: Any, env: Dict[str, Any]) -> None:
        if isinstance(target, ast.Name):
            env[target.id] = val
        elif isinstance(target, ast.Tuple) and isinstance(val, (tuple, list)) and len(val) == len(target.elts):
            for sub_t, sub_v in zip(target.elts, val):
                self._bind(sub_t, sub_v, env)
        else:
            raise ExprError("E_EXPR_UNPACK", "非法变量解包目标")


def _validate_star_expr_subtree(
    root_node: ast.AST,
    *,
    allowed_calls: Set[str],
    raw_fns: Mapping[str, ast.FunctionDef],
    ctx_label: str,
    chk_target: Optional[Callable[[ast.AST], None]] = None,
    allow_stmt_nodes: bool = False,
) -> Set[str]:
    """Validate every AST node and call inside a starlark_lite constant or function subtree."""
    callees: Set[str] = set()
    allowed_types = (
        (*_ALLOWED_EXPR_NODES, ast.stmt, ast.arguments, ast.arg)
        if allow_stmt_nodes
        else _ALLOWED_EXPR_NODES
    )
    for sub in ast.walk(root_node):
        if allow_stmt_nodes and sub is root_node:
            continue
        if not isinstance(sub, allowed_types):
            raise ExprError(
                "E_STAR_FORBIDDEN_NODE",
                f"{ctx_label} 包含不支持的语法节点 '{type(sub).__name__}'",
            )
        if isinstance(sub, ast.comprehension) and chk_target is not None:
            chk_target(sub.target)
        if isinstance(sub, ast.Call):
            if not isinstance(sub.func, ast.Name) or sub.func.id not in allowed_calls:
                callee_lbl = sub.func.id if isinstance(sub.func, ast.Name) else "method"
                raise ExprError(
                    "E_EXPR_FORBIDDEN_CALL",
                    f"{ctx_label} 调用了未授权函数或对象方法 '{callee_lbl}'",
                )
            if any(kw.arg is None for kw in sub.keywords):
                raise ExprError("E_STAR_SYNTAX", f"{ctx_label} 禁止 **kwargs 展开调用")
            if sub.func.id in raw_fns:
                callees.add(sub.func.id)
            elif sub.func.id in ("fail", "check"):
                alw_kw = {"msg", "blame", "code", "input_required"} | (
                    {"cond"} if sub.func.id == "check" else set()
                )
                if any(kw.arg not in alw_kw for kw in sub.keywords):
                    raise ExprError("E_STAR_ARITY", f"'{sub.func.id}' 含未知关键字参数")
            elif sub.keywords:
                raise ExprError(
                    "E_EXPR_FORBIDDEN_CALL",
                    f"内置函数 '{sub.func.id}' 仅支持位置参数调用",
                )
    return callees


_STAR_PROG_CACHE: Dict[str, StarProgram] = {}


def compile_and_check_starlark(src_text: str) -> StarProgram:
    """Compile and statically audit schema/rules.star under starlark_lite guarantees."""
    if not isinstance(src_text, str) or not src_text.strip():
        return StarProgram(constants={}, functions={})
    norm = src_text.replace("\r\n", "\n")
    ckey = sha256_16(norm)
    cached_prog = _STAR_PROG_CACHE.get(ckey)
    if cached_prog is not None:
        return cached_prog
    if len(norm.encode("utf-8")) > MAX_STAR_SRC_BYTES:
        raise ExprError("E_STAR_TOO_LONG", f"schema/rules.star 体积超过 {MAX_STAR_SRC_BYTES} 字节上限")
    if len(norm.splitlines()) > MAX_STAR_LINES:
        raise ExprError("E_STAR_TOO_LONG", f"schema/rules.star 行数超过 {MAX_STAR_LINES} 行上限")
    try:
        tree = ast.parse(norm, mode="exec")
    except SyntaxError as exc:
        raise ExprError("E_STAR_SYNTAX", f"rules.star 语法错误（L{exc.lineno}）：{exc.msg}") from exc
    nodes = list(ast.walk(tree))
    if len(nodes) > MAX_STAR_AST_NODES:
        raise ExprError("E_STAR_COMPLEXITY", f"rules.star AST 节点数 ({len(nodes)}) > {MAX_STAR_AST_NODES}")

    for node in nodes:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            raise ExprError("E_STAR_IMPORT_FORBIDDEN", "starlark_lite 禁止 import 任何外部模块")
        if isinstance(node, ast.While):
            raise ExprError("E_STAR_WHILE_FORBIDDEN", "starlark_lite 禁止 while 无界循环，请使用有界 for")
        if isinstance(
            node,
            (
                ast.ClassDef,
                ast.Lambda,
                ast.AsyncFunctionDef,
                ast.AsyncFor,
                ast.AsyncWith,
                ast.With,
                ast.Try,
                ast.Raise,
                ast.Yield,
                ast.YieldFrom,
                ast.Await,
                ast.Global,
                ast.Nonlocal,
                ast.Delete,
            ),
        ):
            raise ExprError("E_STAR_FORBIDDEN_NODE", f"starlark_lite 禁用语法结构 '{type(node).__name__}'")
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                raise ExprError("E_EXPR_PRIVATE_ATTR", f"禁止访问私有属性 '{node.attr}'")
            if isinstance(node.ctx, ast.Store):
                raise ExprError("E_STAR_MUTATION_FORBIDDEN", "starlark_lite 禁止原地修改对象属性")
        if isinstance(node, ast.Subscript):
            if isinstance(node.ctx, ast.Store):
                raise ExprError("E_STAR_MUTATION_FORBIDDEN", "starlark_lite 禁止原地修改列表或字典元素")
            if isinstance(node.slice, ast.Slice):
                raise ExprError("E_EXPR_FORBIDDEN_NODE", "下标访问禁止切片区间语法")
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            raise ExprError("E_EXPR_PRIVATE_NAME", f"禁止下划线私有标识符 '{node.id}'")

    constants: Dict[str, Any] = {}
    raw_fns: Dict[str, ast.FunctionDef] = {}
    const_allowed_calls = set(STAR_BUILTINS)

    def _chk_const_target(target: ast.AST) -> None:
        if isinstance(target, ast.Name):
            if target.id in _STAR_RESERVED or target.id in constants or target.id in raw_fns:
                raise ExprError("E_STAR_MUTATION_FORBIDDEN", f"禁止覆写顶层常量、函数或内置符号 '{target.id}'")
        elif isinstance(target, ast.Tuple) and target.elts:
            for el in target.elts:
                _chk_const_target(el)
        else:
            raise ExprError("E_STAR_MUTATION_FORBIDDEN", "推导目标仅允许局部变量标识符")

    for stmt in tree.body:
        if isinstance(stmt, ast.Pass) or (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)):
            continue
        if isinstance(stmt, ast.Assign):
            if len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name):
                raise ExprError("E_STAR_TOPLEVEL", "rules.star 顶层常量赋值仅支持单标识符")
            cname = stmt.targets[0].id
            if cname in _STAR_RESERVED or cname in constants or cname in raw_fns:
                raise ExprError("E_STAR_DUPLICATE_NAME", f"顶层常量名 '{cname}' 冲突或覆盖内置函数")
            _check_comp_depth(stmt.value, 0, None, allow_seq_wrap=True)
            _validate_star_expr_subtree(
                stmt.value,
                allowed_calls=const_allowed_calls,
                raw_fns={},
                ctx_label=f"顶层常量 '{cname}'",
                chk_target=_chk_const_target,
                allow_stmt_nodes=False,
            )
            try:
                cval = _Evaluator(
                    constants,
                    max_steps=1000,
                    star_prog=StarProgram(constants=constants, functions={}),
                ).ev(stmt.value, {})
            except ExprError:
                raise
            except (_StarRuleFail, TypeError, ValueError, LookupError, ArithmeticError, re.error) as exc:
                raise ExprError("E_EXPR_TYPE", f"rules.star 顶层常量 '{cname}' 求值错误：{exc}") from exc
            if isinstance(cval, Iterator):
                raise ExprError("E_EXPR_BARE_GENERATOR", f"顶层常量 '{cname}' 禁止裸生成器")
            constants[cname] = _freeze_const(_cap_val(cval, True))
        elif isinstance(stmt, ast.FunctionDef):
            fn = stmt.name
            if stmt.decorator_list:
                raise ExprError("E_STAR_FORBIDDEN_NODE", f"函数 '{fn}' 禁止使用装饰器")
            if (
                stmt.args.vararg
                or stmt.args.kwarg
                or stmt.args.kwonlyargs
                or getattr(stmt.args, "posonlyargs", [])
            ):
                raise ExprError("E_STAR_SYNTAX", f"函数 '{fn}' 仅支持标准位置参数")
            if fn in _STAR_RESERVED or fn in constants or fn in raw_fns:
                raise ExprError("E_STAR_DUPLICATE_NAME", f"函数名 '{fn}' 冲突或覆盖内置函数")
            raw_fns[fn] = stmt
        else:
            raise ExprError("E_STAR_TOPLEVEL", f"rules.star 顶层仅允许常量与 def 函数（检出 {type(stmt).__name__}）")

    def _chk_target(target: ast.AST) -> None:
        if isinstance(target, ast.Name):
            if target.id in _STAR_RESERVED or target.id in constants or target.id in raw_fns:
                raise ExprError("E_STAR_MUTATION_FORBIDDEN", f"禁止覆写顶层常量、函数或内置符号 '{target.id}'")
        elif isinstance(target, ast.Tuple) and target.elts:
            for el in target.elts:
                _chk_target(el)
        else:
            raise ExprError("E_STAR_MUTATION_FORBIDDEN", "赋值目标仅允许局部变量标识符")

    def _chk_stmts(stmts: Sequence[ast.stmt], in_loop: bool) -> None:
        for st in stmts:
            if isinstance(st, ast.FunctionDef):
                raise ExprError("E_STAR_FORBIDDEN_NODE", "禁止嵌套定义内部函数")
            if isinstance(st, ast.Pass):
                continue
            if isinstance(st, ast.Expr):
                _check_comp_depth(st.value, 0, None, allow_seq_wrap=True)
            elif isinstance(st, ast.Assign):
                for tg in st.targets:
                    _chk_target(tg)
                _check_comp_depth(st.value, 0, None, allow_seq_wrap=True)
            elif isinstance(st, ast.AugAssign):
                _chk_target(st.target)
                if not isinstance(st.op, (ast.Add, ast.Sub)):
                    raise ExprError("E_STAR_FORBIDDEN_NODE", "增量赋值仅支持 += 与 -=")
                _check_comp_depth(st.value, 0, None, allow_seq_wrap=True)
            elif isinstance(st, ast.If):
                _check_comp_depth(st.test, 0, None, allow_seq_wrap=True)
                _chk_stmts(st.body, in_loop)
                _chk_stmts(st.orelse, in_loop)
            elif isinstance(st, ast.For):
                if st.orelse:
                    raise ExprError("E_STAR_FORBIDDEN_NODE", "for 循环禁止携带 else 分支")
                _chk_target(st.target)
                _check_comp_depth(st.iter, 0, None, allow_seq_wrap=True)
                _chk_stmts(st.body, True)
            elif isinstance(st, (ast.Break, ast.Continue)):
                if not in_loop:
                    raise ExprError("E_STAR_SYNTAX", "break/continue 仅允许出现在 for 循环内")
            elif isinstance(st, ast.Return):
                if st.value is not None:
                    _check_comp_depth(st.value, 0, None, allow_seq_wrap=True)
            else:
                raise ExprError("E_STAR_FORBIDDEN_NODE", f"函数体内不支持语句 '{type(st).__name__}'")

    functions: Dict[str, StarFunction] = {}
    call_edges: Dict[str, Set[str]] = {}
    allowed_calls = (set(_STAR_RESERVED) - {"True", "False", "None"}) | set(raw_fns)

    for fn, fnode in raw_fns.items():
        pnames: List[str] = []
        for arg in fnode.args.args:
            if arg.arg.startswith("_"):
                raise ExprError("E_EXPR_PRIVATE_NAME", f"函数 '{fn}' 参数 '{arg.arg}' 禁止以下划线开头")
            if arg.arg in pnames or arg.arg in _STAR_RESERVED:
                raise ExprError("E_STAR_SYNTAX", f"函数 '{fn}' 参数名 '{arg.arg}' 重复或与内置名冲突")
            pnames.append(arg.arg)
        defs: Dict[str, Any] = {}
        d_off = len(pnames) - len(fnode.args.defaults)
        for idx_d, dnode in enumerate(fnode.args.defaults):
            if not isinstance(dnode, ast.Constant):
                raise ExprError("E_STAR_SYNTAX", f"函数 '{fn}' 默认参数须为字面量常量")
            defs[pnames[d_off + idx_d]] = _cap_val(dnode.value, True)
        _chk_stmts(fnode.body, False)
        callees = _validate_star_expr_subtree(
            fnode,
            allowed_calls=allowed_calls,
            raw_fns=raw_fns,
            ctx_label=f"函数 '{fn}'",
            chk_target=_chk_target,
            allow_stmt_nodes=True,
        )
        call_edges[fn] = callees
        functions[fn] = StarFunction(
            name=fn,
            params=tuple(pnames),
            defaults=defs,
            body=tuple(fnode.body),
        )

    visit_state: Dict[str, int] = {}

    def _dfs(u: str) -> None:
        visit_state[u] = 1
        for v in sorted(call_edges.get(u) or ()):
            if visit_state.get(v) == 1:
                raise ExprError("E_STAR_RECURSION", f"rules.star 禁止直接或间接递归调用：'{u}' -> '{v}'")
            if visit_state.get(v, 0) == 0:
                _dfs(v)
        visit_state[u] = 2

    for fn in sorted(functions):
        if visit_state.get(fn, 0) == 0:
            _dfs(fn)
    prog = StarProgram(constants=constants, functions=functions)
    if len(_STAR_PROG_CACHE) >= 64:
        _STAR_PROG_CACHE.pop(next(iter(_STAR_PROG_CACHE)))
    _STAR_PROG_CACHE[ckey] = prog
    return prog


def eval_star_rule(
    program: StarProgram,
    func_name: str,
    context: Mapping[str, Any],
    *,
    default_msg: str = "",
    default_blame: Optional[Sequence[str]] = None,
    allow_empty_mapping: bool = False,
    max_steps: int = 0,
    max_wall_ms: int = 0,
) -> StarEvalResult:
    """Invoke a verified starlark_lite rule function with explicit parameter binding."""
    if func_name not in program.functions:
        raise ExprError("E_STAR_UNDEFINED_FUNC", f"schema/rules.star 中未定义规则函数 '{func_name}'")
    fdef = program.functions[func_name]
    ev = _Evaluator(context, max_steps=(max_steps if max_steps > 0 else MAX_STAR_STEPS), max_wall_ms=max_wall_ms, star_prog=program)
    kwargs: Dict[str, Any] = {}
    for pn in fdef.params:
        if pn in context:
            kwargs[pn] = context[pn]
        elif pn not in fdef.defaults:
            raise ExprError("E_STAR_UNKNOWN_PARAM", f"规则函数 '{func_name}' 请求了当前上下文不支持的参数 '{pn}'")
    fb_blames = [str(x) for x in (default_blame or ()) if str(x)]
    try:
        ret = ev.call_star_fn(fdef, (), kwargs)
    except _StarRuleFail as rf:
        return StarEvalResult(
            passed=False,
            message=rf.msg,
            blame_ids=(rf.blames or fb_blames),
            value=False,
            steps=ev.steps,
            error_code=rf.code,
            input_required=rf.input_required,
        )
    except ExprError:
        raise
    except (TypeError, ValueError, LookupError, ArithmeticError, re.error) as exc:
        raise ExprError("E_EXPR_TYPE", f"rules.star 函数 '{func_name}' 运行期类型错误：{exc}") from exc
    if isinstance(ret, Iterator):
        raise ExprError("E_EXPR_BARE_GENERATOR", f"规则函数 '{func_name}' 禁止返回裸生成器")
    if allow_empty_mapping and isinstance(ret, Mapping):
        passed = True
    else:
        passed = (ret is not False) if (ret is None or isinstance(ret, bool)) else bool(ret)
    return StarEvalResult(
        passed=passed,
        message=("" if passed else (default_msg or f"starlark_lite 规则 '{func_name}' 校验未通过")),
        blame_ids=([] if passed else fb_blames),
        value=ret,
        steps=ev.steps,
    )


def eval_expr(
    expr_text: str,
    context: Mapping[str, Any],
    *,
    auto_blame: bool = True,
) -> EvalResult:
    """Evaluate a single-line boolean expression with optional auto-blame extraction."""
    tree = compile_and_check_expr(expr_text)
    ev = _Evaluator(context)
    blames: List[str] = []
    try:
        raw_res = ev.ev(tree, {})
        if isinstance(raw_res, Iterator):
            raise ExprError("E_EXPR_BARE_GENERATOR", "禁止裸生成器作为布尔条件，请配合 all()/any() 使用")
        passed = bool(raw_res)
        if (
            not passed
            and auto_blame
            and isinstance(tree.body, ast.Call)
            and isinstance(tree.body.func, ast.Name)
            and tree.body.func.id == "all"
            and len(tree.body.args) == 1
            and isinstance(tree.body.args[0], (ast.GeneratorExp, ast.ListComp))
        ):
            comp = tree.body.args[0]
            if len(comp.generators) == 1 and isinstance(comp.generators[0].target, ast.Name):
                gen = comp.generators[0]
                bev = _Evaluator(context)
                try:
                    for item in bev.ev(gen.iter, {}):
                        scoped = {gen.target.id: item}
                        if all(bool(bev.ev(cd, scoped)) for cd in gen.ifs) and not bool(
                            bev.ev(comp.elt, scoped)
                        ):
                            cid = str(
                                item.get("id") if isinstance(item, Mapping) else getattr(item, "id", "") or ""
                            )
                            if cid and cid not in blames:
                                blames.append(cid)
                except (ExprError, TypeError, ValueError):
                    pass
    except ExprError:
        raise
    except (TypeError, ValueError, LookupError, ArithmeticError, re.error) as exc:
        raise ExprError("E_EXPR_TYPE", f"布尔表达式运行期类型错误：{exc}") from exc
    return EvalResult(passed=passed, blame_ids=blames, steps=ev.steps)
