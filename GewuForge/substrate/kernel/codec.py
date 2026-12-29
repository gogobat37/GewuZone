"""Pure-memory card codec: flat GW-Frontmatter-Subset, 16-hex SHA-256, wikilinks, GFM tables & Mermaid lint."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import re
from typing import Any, Dict, Iterator, List, Optional, Tuple

AUTO_START = "<!-- gewu:auto:start -->"
AUTO_END = "<!-- gewu:auto:end -->"

KERNEL_MANAGED_ORDER = (
    "id", "uid", "object_type", "scope", "status", "body_sha256", "upstream_snapshots",
    "sidecar_shas", "frozen_by_package", "review_round", "prior_active_status", "offline_note", "updated_at",
)
COMMON_TRACE_ORDER = (
    "title", "change_kind", "upstream_ids", "constraint_ids",
    "open_questions", "decisions", "aliases", "created_by", "updated_by",
)
_LIST_HINT_KEYS = frozenset({
    "open_questions", "decisions", "aliases", "tags", "anchors",
    "upstream_snapshots", "sidecar_shas", "upstream_ids", "constraint_ids",
})

_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})([^\n]*)$")
_WIKILINK_RE = re.compile(r"(?<!!)\[\[([^\[\]\n]+)\]\]")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_EXPLICIT_ANCHOR_RE = re.compile(r"\{#([A-Za-z0-9_.:-]+)\}\s*$")
_BLOCK_ID_RE = re.compile(r"(?:^|\s)\^([A-Za-z0-9_.:-]+)\s*$")
_HTML_COMMENT_RE = re.compile(r"<!--(.*?)-->", re.S)
_RAW_HTML_TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9-]*(?:\s[^>]*)?>")
_ID_TOKEN_RE = re.compile(
    r"^([A-Za-z][A-Za-z0-9]*-\d{3,}|[A-Z][A-Za-z0-9_]*\d{2,}|[A-Za-z0-9_]+-[A-Za-z0-9_-]+)\b"
)
_MERMAID_HDR_RE = re.compile(
    r"^(?:flowchart(?:\s+(?:TB|TD|BT|RL|LR))?"
    r"|graph(?:\s+(?:TB|TD|BT|RL|LR))?"
    r"|sequenceDiagram"
    r"|stateDiagram-v2"
    r"|stateDiagram"
    r"|architecture-beta"
    r"|C4Context|C4Container|C4Component|C4Dynamic|C4Deployment"
    r"|erDiagram"
    r"|classDiagram)(?:\s|$)"
)
_MERMAID_STATE_EDGE_RE = re.compile(r"^(\[\*\]|[A-Za-z0-9_-]+)\s*-->\s*(\[\*\]|[A-Za-z0-9_-]+)")
_MERMAID_STATE_DECL_RE = re.compile(r'^state\s+(?:"[^"]+"\s+as\s+)?([A-Za-z0-9_-]+)\b')
_MERMAID_FLOW_EDGE_RE = re.compile(
    r"\s*(?:-->|-\.->|==>|---|~~~|--\s+[^-]+\s+-->|-\.\s+[^.]+\s+\.->)\s*"
)
_MERMAID_NODE_ID_RE = re.compile(r"^([A-Za-z0-9_-]+)")


class CodecError(ValueError):
    """Structured codec or frontmatter parsing error."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class AttrDict(dict):
    """Dictionary exposing keys as read-only attributes for rule evaluation."""

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


class TableCollection(list):
    """List of GFM tables retaining each table's nearest preceding Markdown heading."""

    def __init__(self, tables: List[List[AttrDict]], headings: List[str]) -> None:
        super().__init__(tables)
        self._headings = headings

    def by_heading(self, kw: str) -> List[AttrDict]:
        needle = kw.casefold()
        for heading, table in zip(self._headings, self):
            if needle in heading.casefold():
                return table
        return []


@dataclass(frozen=True)
class WikilinkRef:
    raw: str
    target_token: str
    anchor: str
    alias: str


def sha256_16(data: Any) -> str:
    """Return 16-hex SHA-256 prefix of bytes or UTF-8 string."""
    payload = data if isinstance(data, bytes) else str(data).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def iter_markdown_lines(text: str) -> Iterator[Tuple[int, str, bool, bool, str]]:
    """Yield (line_no_1based, line, is_fence_delim, in_fence, fence_info) over normalized Markdown."""
    in_fence = False
    fence_char = ""
    fence_len = 0
    fence_info = ""
    for idx, line in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        if not in_fence:
            match = _FENCE_RE.match(line)
            if match:
                marker = match.group(1)
                info = match.group(2)
                # CommonMark: backtick fence info strings cannot contain backticks.
                if marker[0] == "`" and "`" in info:
                    yield idx, line, False, False, ""
                    continue
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                fence_info = info.strip()
                yield idx, line, True, True, fence_info
                continue
            yield idx, line, False, False, ""
            continue
        stripped = line.strip()
        leading_spaces = len(line) - len(line.lstrip(" "))
        is_closing = (
            leading_spaces <= 3
            and bool(stripped)
            and len(stripped) >= fence_len
            and all(ch == fence_char for ch in stripped)
        )
        if is_closing:
            closing_info = fence_info
            in_fence = False
            fence_char = ""
            fence_len = 0
            fence_info = ""
            yield idx, line, True, True, closing_info
            continue
        yield idx, line, False, True, fence_info


def strip_inline_code(line: str) -> str:
    """Mask CommonMark single- and multi-backtick inline code spans on a single line."""
    if "`" not in line:
        return line
    out: List[str] = []
    i = 0
    n = len(line)
    while i < n:
        if line[i] != "`":
            out.append(line[i])
            i += 1
            continue
        j = i
        while j < n and line[j] == "`":
            j += 1
        tick_len = j - i
        # Scan for a closing run of exact length tick_len.
        k = j
        found = -1
        while k < n:
            if line[k] == "`":
                m = k
                while m < n and line[m] == "`":
                    m += 1
                if (m - k) == tick_len:
                    found = m
                    break
                k = m
            else:
                k += 1
        if found != -1:
            out.append(" ")
            i = found
        else:
            out.append(line[i:j])
            i = j
    return "".join(out)


def _strip_html_comments_preserve_inline_code(chunk: str) -> str:
    """Remove HTML comments from non-fenced text while preserving inline backtick code spans."""
    if "<!--" not in chunk:
        return chunk
    if "`" not in chunk:
        return _HTML_COMMENT_RE.sub("", chunk)
    placeholders: List[str] = []
    protected_lines: List[str] = []
    for line in chunk.split("\n"):
        if "`" not in line:
            protected_lines.append(line)
            continue
        buf: List[str] = []
        i = 0
        n = len(line)
        while i < n:
            if line[i] != "`":
                buf.append(line[i])
                i += 1
                continue
            j = i
            while j < n and line[j] == "`":
                j += 1
            tick_len = j - i
            k = j
            found = -1
            while k < n:
                if line[k] == "`":
                    m = k
                    while m < n and line[m] == "`":
                        m += 1
                    if (m - k) == tick_len:
                        found = m
                        break
                    k = m
                else:
                    k += 1
            if found != -1:
                token = f"\x01GEWU_CODE_{len(placeholders)}\x02"
                placeholders.append(line[i:found])
                buf.append(token)
                i = found
            else:
                buf.append(line[i:j])
                i = j
        protected_lines.append("".join(buf))
    cleaned = _HTML_COMMENT_RE.sub("", "\n".join(protected_lines))
    for idx, original in enumerate(placeholders):
        cleaned = cleaned.replace(f"\x01GEWU_CODE_{idx}\x02", original)
    return cleaned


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


def _parse_scalar(raw: str) -> Any:
    tok = raw.strip()
    if not tok:
        return ""
    if tok.startswith('"'):
        if not (tok.endswith('"') and len(tok) >= 2):
            raise CodecError("E_FRONTMATTER_SYNTAX", f"双引号字符串未闭合：{tok}")
        try:
            val = json.loads(tok)
        except json.JSONDecodeError as exc:
            raise CodecError("E_FRONTMATTER_SYNTAX", f"非法双引号字符串：{tok}") from exc
        if isinstance(val, (dict, list)):
            raise CodecError("E_FRONTMATTER_NOT_FLAT", "扁平 YAML 头禁止嵌套对象或数组")
        return val
    if tok.startswith("'"):
        if not (tok.endswith("'") and len(tok) >= 2) or "'" in tok[1:-1].replace("''", ""):
            raise CodecError("E_FRONTMATTER_SYNTAX", f"单引号字符串未闭合或转义非法：{tok}")
        return tok[1:-1].replace("''", "'")
    if tok.startswith("["):
        raise CodecError("E_FRONTMATTER_SYNTAX", f"内联列表方括号未闭合：{tok}")
    if tok.startswith("{") or tok.endswith("}"):
        raise CodecError("E_FRONTMATTER_NOT_FLAT", f"扁平 YAML 头禁止嵌套字典：{tok}")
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


def _scalar_to_list_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bool):
        return "true" if val else "false"
    return str(val)


def _parse_inline_list(raw: str) -> List[str]:
    inner = raw.strip()[1:-1].strip()
    if not inner:
        return []
    items: List[str] = []
    cur: List[str] = []
    in_s = False
    in_d = False
    esc = False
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
        elif ch == "," and not in_s and not in_d:
            part = "".join(cur).strip()
            if not part or part.startswith(("[", "{")):
                raise CodecError("E_FRONTMATTER_NOT_FLAT", f"扁平列表元素非法：{raw}")
            items.append(_scalar_to_list_str(_parse_scalar(part)))
            cur = []
        else:
            cur.append(ch)
    if esc or in_s or in_d:
        raise CodecError("E_FRONTMATTER_SYNTAX", f"内联列表引号或转义未闭合：{raw}")
    tail = "".join(cur).strip()
    if not tail or tail.startswith(("[", "{")):
        code = "E_FRONTMATTER_NOT_FLAT" if tail.startswith(("[", "{")) else "E_FRONTMATTER_SYNTAX"
        raise CodecError(code, f"扁平列表元素非法：{raw}")
    items.append(_scalar_to_list_str(_parse_scalar(tail)))
    return items


def split_auto_footer(body: str) -> Tuple[str, str]:
    """Split trailing kernel auto-footer outside fenced code and inline backticks."""
    norm = body.replace("\r\n", "\n")
    if AUTO_START not in norm and AUTO_END not in norm:
        clean = norm.strip()
        return (clean + "\n" if clean else ""), ""
    lines, starts, ends = norm.split("\n"), [], []
    for lno, line, is_delim, in_fence, _ in iter_markdown_lines(norm):
        if is_delim or in_fence or (AUTO_START not in line and AUTO_END not in line):
            continue
        plain = strip_inline_code(line)
        if AUTO_START in plain:
            starts.append(lno - 1)
        if AUTO_END in plain:
            ends.append(lno - 1)
    if not starts and not ends:
        clean = "\n".join(lines).strip()
        return (clean + "\n" if clean else ""), ""
    if len(starts) != 1 or len(ends) != 1 or ends[0] < starts[0]:
        raise CodecError("E_UNCLOSED_AUTO_FOOTER", "卡片正文包含未闭合、孤立或重复的自动页脚标记")
    pre, mid, suf = "\n".join(lines[: starts[0]]).rstrip(), "\n".join(lines[starts[0] : ends[0] + 1]).strip(), "\n".join(lines[ends[0] + 1 :]).strip()
    joined = (pre + ("\n\n" + suf if suf else "")).strip()
    return (joined + "\n" if joined else ""), mid


def parse_card_markdown(text: str) -> Tuple[Dict[str, Any], str, str]:
    """Parse a flat GW-Frontmatter-Subset Markdown card into (meta, body, auto_footer)."""
    if "\x00" in text:
        raise CodecError("E_FRONTMATTER_SYNTAX", "卡片内容禁止包含 NUL 空字节")
    norm = text.lstrip("\ufeff").replace("\r\n", "\n")
    if not norm.startswith("---\n"):
        raise CodecError("E_FRONTMATTER_MISSING", "卡片须以 '---' YAML 头起首")
    if norm == "---\n---" or norm.startswith("---\n---\n"):
        htxt = ""
        rbody = norm[8:] if norm.startswith("---\n---\n") else ""
    else:
        end_idx = norm.find("\n---\n", 4)
        if end_idx == -1:
            if norm.endswith("\n---"):
                htxt = norm[4 : len(norm) - 4]
                rbody = ""
            else:
                raise CodecError("E_FRONTMATTER_UNCLOSED", "YAML 头部闭合 '---' 缺失")
        else:
            htxt = norm[4:end_idx]
            rbody = norm[end_idx + 5 :]

    meta: Dict[str, Any] = {}
    cur_list: Optional[str] = None
    pending_empty: set = set()
    for lno, raw_line in enumerate(htxt.split("\n"), 1):
        stripped = _strip_comment(raw_line)
        if not stripped.strip():
            continue
        ws_len = len(stripped) - len(stripped.lstrip(" \t"))
        if "\t" in stripped[:ws_len]:
            raise CodecError("E_FRONTMATTER_SYNTAX", f"第 {lno} 行禁止 Tab 缩进")
        indent = ws_len
        content = stripped.strip()
        is_list_item = content.startswith("- ") or content == "-"
        if indent > 0 or (cur_list is not None and is_list_item):
            if cur_list is None or not is_list_item:
                raise CodecError("E_FRONTMATTER_NOT_FLAT", f"第 {lno} 行禁止嵌套字典")
            item = content[2:].strip() if content.startswith("- ") else ""
            if (
                not item
                or item.startswith(("{", "["))
                or (
                    not item.startswith(('"', "'"))
                    and re.match(r"^[A-Za-z_][A-Za-z0-9_-]*\s*:(?:\s|$)", item)
                )
            ):
                raise CodecError("E_FRONTMATTER_NOT_FLAT", f"第 {lno} 行禁止对象数组")
            meta[cur_list].append(_scalar_to_list_str(_parse_scalar(item)))
            pending_empty.discard(cur_list)
            continue

        cur_list = None
        if ":" not in content:
            raise CodecError("E_FRONTMATTER_SYNTAX", f"第 {lno} 行缺少 ':'")
        key_raw, val_raw = content.split(":", 1)
        key = key_raw.strip()
        val_str = val_raw.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", key):
            raise CodecError("E_FRONTMATTER_SYNTAX", f"非法键名 '{key}'")
        if key in meta:
            raise CodecError("E_FRONTMATTER_DUPLICATE_KEY", f"第 {lno} 行存在重复键 '{key}'")
        if val_str == "":
            meta[key] = []
            cur_list = key
            pending_empty.add(key)
        elif val_str.startswith("["):
            if not val_str.endswith("]"):
                raise CodecError("E_FRONTMATTER_SYNTAX", f"键 '{key}' 内联列表方括号未闭合")
            meta[key] = _parse_inline_list(val_str)
        elif val_str.startswith("{"):
            raise CodecError("E_FRONTMATTER_NOT_FLAT", f"键 '{key}' 禁止嵌套字典")
        else:
            meta[key] = _parse_scalar(val_str)

    for empty_key in pending_empty:
        if empty_key not in _LIST_HINT_KEYS and not empty_key.endswith("_ids"):
            meta[empty_key] = ""

    clean_body, footer = split_auto_footer(rbody)
    return meta, clean_body, footer


def strip_template_comments(body: str) -> str:
    """Strip HTML template comments outside fenced code and inline backtick code spans."""
    clean_body, footer = split_auto_footer(body)
    out: List[str] = []
    buf: List[str] = []
    for _, line, is_delim, in_fence, _ in iter_markdown_lines(clean_body):
        if is_delim or in_fence:
            if buf:
                out.append(_strip_html_comments_preserve_inline_code("\n".join(buf)))
                buf.clear()
            out.append(line)
        else:
            buf.append(line)
    if buf:
        out.append(_strip_html_comments_preserve_inline_code("\n".join(buf)))
    rebuilt = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    result = (rebuilt + "\n") if rebuilt else ""
    if footer:
        return ((result.rstrip() + "\n\n" + footer + "\n") if result else (footer + "\n"))
    return result


def serialize_card_markdown(
    meta: Dict[str, Any],
    body: str,
    *,
    auto_footer: str = "",
    extra_field_order: Tuple[str, ...] = (),
) -> str:
    """Serialize card metadata, body, and optional auto-footer to canonical Markdown."""
    if "\x00" in body or "\x00" in auto_footer:
        raise CodecError("E_FRONTMATTER_SYNTAX", "卡片正文禁止包含 NUL 空字节")
    clean_body, existing_footer = split_auto_footer(body)
    effective_footer = auto_footer or existing_footer
    ordered_keys = list(
        dict.fromkeys(
            k
            for k in (*KERNEL_MANAGED_ORDER, *COMMON_TRACE_ORDER, *extra_field_order, *sorted(meta.keys()))
            if k in meta
        )
    )
    header = ["---"]
    for key in ordered_keys:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", str(key)):
            raise CodecError("E_FRONTMATTER_SYNTAX", f"非法键名 '{key}'")
        val = meta[key]
        if isinstance(val, dict):
            raise CodecError("E_FRONTMATTER_NOT_FLAT", f"字段 '{key}' 禁止嵌套字典")
        if isinstance(val, (list, tuple)):
            if not val:
                header.append(f"{key}: []")
            else:
                header.append(f"{key}:")
                for item in val:
                    if item is None or isinstance(item, (dict, list, tuple)):
                        raise CodecError("E_FRONTMATTER_NOT_FLAT", f"列表 '{key}' 禁止空值或嵌套结构")
                    if isinstance(item, float) and not math.isfinite(item):
                        raise CodecError("E_FRONTMATTER_SYNTAX", f"列表 '{key}' 禁止 NaN/Infinity")
                    s_item = _scalar_to_list_str(item)
                    if "\x00" in s_item:
                        raise CodecError("E_FRONTMATTER_SYNTAX", f"列表 '{key}' 禁止包含 NUL 空字节")
                    header.append(f"  - {json.dumps(s_item, ensure_ascii=False)}")
        elif val is None:
            header.append(f'{key}: ""')
        elif isinstance(val, bool):
            header.append(f"{key}: {'true' if val else 'false'}")
        elif isinstance(val, (int, float)):
            if isinstance(val, float) and not math.isfinite(val):
                raise CodecError("E_FRONTMATTER_SYNTAX", f"字段 '{key}' 禁止 NaN 或 Infinity 浮点数")
            header.append(f"{key}: {val}")
        else:
            s_val = str(val)
            if "\x00" in s_val:
                raise CodecError("E_FRONTMATTER_SYNTAX", f"字段 '{key}' 禁止包含 NUL 空字节")
            header.append(f"{key}: {json.dumps(s_val, ensure_ascii=False)}")
    header.append("---")
    parts = ["\n".join(header)]
    if clean_body.strip():
        parts.append(clean_body.strip())
    if effective_footer.strip():
        parts.append(effective_footer.strip())
    return "\n\n".join(parts) + "\n"


def _non_fenced_lines(body: str) -> List[Tuple[int, str]]:
    clean_body, _ = split_auto_footer(body)
    return [
        (idx, line)
        for idx, line, is_delim, in_fence, _ in iter_markdown_lines(clean_body)
        if not is_delim and not in_fence
    ]


def extract_wikilinks(body: str) -> List[WikilinkRef]:
    """Extract [[target#anchor|alias]] wikilinks outside fences and inline code."""
    if "[[" not in body: return []
    refs: List[WikilinkRef] = []
    for _, line in _non_fenced_lines(body):
        if "[[" not in line: continue
        for match in _WIKILINK_RE.finditer(strip_inline_code(line)):
            raw = match.group(1).strip()
            if not raw: continue
            target_part, alias = (raw.split("|", 1) + [""])[:2] if "|" in raw else (raw, "")
            if target_part.endswith("\\"): target_part = target_part[:-1]
            token, anchor = (target_part.strip().split("#", 1) + [""])[:2] if "#" in target_part else (target_part.strip(), "")
            if token.strip():
                refs.append(WikilinkRef(raw=raw, target_token=token.strip(), anchor=anchor.strip(), alias=alias.strip()))
    return refs


def _split_pipe(line: str) -> List[str]:
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|") and not text.endswith(r"\|"):
        text = text[:-1]
    cells: List[str] = []
    cur: List[str] = []
    esc = False
    for ch in text:
        if esc:
            cur.append("|" if ch == "|" else "\\" + ch)
            esc = False
            continue
        if ch == "\\":
            esc = True
            continue
        if ch == "|":
            cells.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    if esc:
        cur.append("\\")
    cells.append("".join(cur).strip())
    return cells


def extract_tables(body: str) -> TableCollection:
    """Extract contiguous GFM tables outside fenced code blocks."""
    if "|" not in body: return TableCollection([], [])
    lines = _non_fenced_lines(body)
    tables: List[List[AttrDict]] = []
    headings: List[str] = []
    current_heading = ""
    i = 0
    while i < len(lines):
        lno, line = lines[i]
        hm = _HEADING_RE.match(line)
        if hm:
            current_heading = hm.group(2).strip()
            i += 1
            continue
        if (
            "|" in line
            and i + 1 < len(lines)
            and lines[i + 1][0] == lno + 1
            and "|" in lines[i + 1][1]
        ):
            header_cells = _split_pipe(line)
            divider_cells = _split_pipe(lines[i + 1][1])
            if (
                len(header_cells) >= 2
                and len(header_cells) == len(divider_cells)
                and all(bool(re.fullmatch(r":?-{2,}:?", c.strip())) for c in divider_cells)
            ):
                rows: List[AttrDict] = []
                j = i + 2
                while (
                    j < len(lines)
                    and lines[j][0] == lines[j - 1][0] + 1
                    and "|" in lines[j][1]
                    and lines[j][1].strip()
                ):
                    vals = _split_pipe(lines[j][1])
                    rows.append(
                        AttrDict(
                            (col, vals[ci] if ci < len(vals) else "")
                            for ci, col in enumerate(header_cells)
                        )
                    )
                    j += 1
                tables.append(rows)
                headings.append(current_heading)
                i = j
                continue
        i += 1
    return TableCollection(tables, headings)


def compute_anchor_hashes(body: str, meta: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    """Compute 16-hex hashes for section headings, {#explicit} anchors, ^block IDs, and meta.anchors."""
    clean_body, _ = split_auto_footer(body)
    raw_lines = clean_body.split("\n")
    anchors: Dict[str, str] = {}
    heading_positions: List[Tuple[int, int, str]] = []
    non_fenced: List[Tuple[int, str]] = []
    for lno, line, is_delim, in_fence, _ in iter_markdown_lines(clean_body):
        if is_delim or in_fence:
            continue
        non_fenced.append((lno, line))
        hm = _HEADING_RE.match(line)
        if hm:
            heading_positions.append((lno - 1, len(hm.group(1)), hm.group(2).strip()))

    for pos_idx, (start_line, level, raw_title) in enumerate(heading_positions):
        end_line = next(
            (nl for nl, nlvl, _ in heading_positions[pos_idx + 1 :] if nlvl <= level),
            len(raw_lines),
        )
        digest = sha256_16("\n".join(raw_lines[start_line:end_line]).strip())
        title_clean = raw_title
        exp_m = _EXPLICIT_ANCHOR_RE.search(raw_title)
        if exp_m:
            anchors[exp_m.group(1)] = digest
            title_clean = raw_title[: exp_m.start()].strip()
        anchors[title_clean] = digest
        slug = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", title_clean).strip("-")
        if slug:
            anchors[slug] = digest
        tok_m = _ID_TOKEN_RE.match(title_clean)
        if tok_m:
            anchors[tok_m.group(1)] = digest

    for _, line in non_fenced:
        bm = _BLOCK_ID_RE.search(line)
        if bm:
            anchors[f"^{bm.group(1)}"] = anchors[bm.group(1)] = sha256_16(line.strip())

    for anchor in (meta or {}).get("anchors") or []:
        a_str = str(anchor).split("|", 1)[0].strip().lstrip("#")
        if a_str and a_str not in anchors:
            matched_lines = [line.strip() for _, line in non_fenced if a_str in line]
            anchors[a_str] = sha256_16("\n".join(matched_lines) if matched_lines else f"anchor:{a_str}")
    return anchors


def _is_mermaid_exempt(clean_body: str) -> bool:
    for _, line, is_delim, in_fence, _ in iter_markdown_lines(clean_body):
        if is_delim or in_fence:
            continue
        plain = strip_inline_code(line)
        if re.search(r"\bmermaid_exempt\s*:\s*true\b", plain, re.I):
            return True
        for match in re.finditer(r"免图示", plain):
            prefix = plain[max(0, match.start() - 4) : match.start()]
            if not re.search(r"(?:禁止|不可|不得|不能|严禁|并非|非)\s*$", prefix):
                return True
    return False


def _has_unquoted_mermaid_parens(line: str) -> bool:
    """Detect unquoted parentheses inside flowchart/graph node brackets while allowing Mermaid shapes."""
    i = 0
    n = len(line)
    while i < n:
        if line[i] == "[" and i > 0 and (line[i - 1].isalnum() or line[i - 1] == "_"):
            # Find matching ']' outside double quotes.
            j = i + 1
            in_q = False
            while j < n:
                ch = line[j]
                if ch == '"':
                    in_q = not in_q
                elif ch == "]" and not in_q:
                    break
                j += 1
            if j < n and line[j] == "]":
                inner = line[i + 1 : j]
                # Unwrap valid Mermaid bracket shapes: cylinder [(...)], subroutine [[...]], parallelogram [/.../].
                core = inner
                if len(inner) >= 2 and (
                    (inner[0] == "(" and inner[-1] == ")")
                    or (inner[0] == "[" and inner[-1] == "]")
                    or (inner[0] in ("/", "\\") and inner[-1] in ("/", "\\"))
                ):
                    core = inner[1:-1]
                # Scan core for parentheses outside double quotes.
                q_state = False
                for ch in core:
                    if ch == '"':
                        q_state = not q_state
                    elif ch in ("(", ")") and not q_state:
                        return True
                i = j + 1
                continue
        i += 1
    return False


def validate_mermaid_blocks(
    body: str, *, require_mermaid: bool = False, allow_exempt: bool = False
) -> List[str]:
    """Validate Mermaid fenced blocks (closure, supported types, HTML ban, quotes, topology)."""
    clean_body, _ = split_auto_footer(body)
    exempt = allow_exempt and _is_mermaid_exempt(clean_body)

    blocks: List[str] = []
    in_mermaid = False
    buf: List[str] = []
    for _, line, is_delim, in_fence, fence_info in iter_markdown_lines(clean_body):
        info_low = fence_info.lower()
        is_mermaid_info = info_low == "mermaid" or info_low.startswith("mermaid ")
        if is_delim and in_fence and not in_mermaid:
            if is_mermaid_info:
                in_mermaid = True
                buf = []
        elif is_delim and in_mermaid:
            blocks.append("\n".join(buf))
            in_mermaid = False
            buf = []
        elif in_mermaid:
            buf.append(line)

    if in_mermaid:
        return ["Mermaid 代码围栏未闭合"]
    if require_mermaid and not blocks and not exempt:
        return ["该类卡片要求至少包含 1 幅有效闭合的 Mermaid 图"]

    errors: List[str] = []
    for idx, block in enumerate(blocks, 1):
        lines = [
            ln.strip()
            for ln in block.splitlines()
            if ln.strip() and not ln.strip().startswith("%%")
        ]
        if not lines:
            errors.append(f"Mermaid 图 #{idx} 内容为空")
            continue
        if not _MERMAID_HDR_RE.match(lines[0]):
            errors.append(f"Mermaid 图 #{idx} 类型不受支持：'{lines[0]}'")
            continue
        if len(lines) < 2:
            errors.append(f"Mermaid 图 #{idx} 仅有类型声明，缺少节点或连线")
            continue
        kind = lines[0].split()[0].lower()
        for ln in lines[1:]:
            if _RAW_HTML_TAG_RE.search(ln):
                errors.append(f"Mermaid 图 #{idx} 禁止包含 HTML 标签：{ln}")
                break
            if kind in ("flowchart", "graph") and _has_unquoted_mermaid_parens(ln):
                errors.append(f"Mermaid 图 #{idx} 含括号标签须用双引号包裹：{ln}")
                break
        if kind in ("statediagram-v2", "statediagram"):
            edges: List[Tuple[str, str]] = []
            declared: set = set()
            for ln in lines[1:]:
                if ln in ("{", "}") or ln.startswith(("note ", "end note", "direction ")):
                    continue
                em = _MERMAID_STATE_EDGE_RE.match(ln)
                if em:
                    edges.append((em.group(1), em.group(2)))
                    declared.update(x for x in em.groups() if x != "[*]")
                else:
                    dm = _MERMAID_STATE_DECL_RE.match(ln)
                    if dm:
                        declared.add(dm.group(1))
            connected: set = set()
            incoming: set = set()
            outgoing: Dict[str, set] = {}
            for src, dst in edges:
                if src != "[*]":
                    connected.add(src)
                if dst != "[*]":
                    connected.add(dst)
                    incoming.add(dst)
                if src != "[*]" and src != dst:
                    outgoing.setdefault(src, set()).add(dst)
            if len(declared) > 1 and (declared - connected):
                errors.append(
                    f"Mermaid 状态图 #{idx} 存在孤立状态节点：{sorted(declared - connected)}"
                )
            dead_ends = [node for node in sorted(incoming) if not outgoing.get(node)]
            if dead_ends:
                errors.append(f"Mermaid 状态图 #{idx} 存在无出边死胡同状态：{dead_ends}")
        elif kind in ("flowchart", "graph"):
            connected = set()
            standalone: set = set()
            subgraphs: set = set()
            for ln in lines[1:]:
                low = ln.lower()
                if low == "end" or low.startswith(
                    (
                        "subgraph ",
                        "end ",
                        "direction ",
                        "classdef ",
                        "class ",
                        "style ",
                        "linkstyle ",
                        "click ",
                    )
                ):
                    if low.startswith("subgraph "):
                        sm = _MERMAID_NODE_ID_RE.match(ln[9:].strip())
                        if sm:
                            subgraphs.add(sm.group(1))
                    continue
                parts = _MERMAID_FLOW_EDGE_RE.split(ln)
                if len(parts) >= 2:
                    for part in parts:
                        for token in re.sub(r"^\|[^|]*\|\s*", "", part.strip()).split("&"):
                            nm = _MERMAID_NODE_ID_RE.match(token.strip())
                            if nm:
                                connected.add(nm.group(1))
                else:
                    nm = _MERMAID_NODE_ID_RE.match(ln)
                    if nm:
                        standalone.add(nm.group(1))
            isolated = (standalone - connected) - subgraphs
            if isolated and (len(connected) + len(isolated) > 1):
                errors.append(f"Mermaid 流程图 #{idx} 存在未连线孤岛节点：{sorted(isolated)}")
    return errors
