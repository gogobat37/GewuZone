#!/usr/bin/env python3
# gewu-budget: heavy
"""Stateless Markdown normalizer & universal source sanitizer: frontmatter/HR shield, fence dedent, Mermaid repair/fallback & inline token escaping."""
from __future__ import annotations
import argparse, json, os, re, sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

RAW_HTML_TAG_RE = re.compile(r"<(/?)([A-Za-z][A-Za-z0-9-]*(?:\s[^>]*)?)>")
MERMAID_HDR_RE = re.compile(r"^(?:flowchart(?:\s+(?:TB|TD|BT|RL|LR))?|graph(?:\s+(?:TB|TD|BT|RL|LR))?|sequenceDiagram|stateDiagram-v2|stateDiagram|architecture-beta|C4Context|C4Container|C4Component|C4Dynamic|C4Deployment|erDiagram|classDiagram)(?:\s|$)")
_STATE_EDGE_RE = re.compile(r"^(\[\*\]|[A-Za-z0-9_-]+)\s*-->\s*(\[\*\]|[A-Za-z0-9_-]+)")
_STATE_DECL_RE = re.compile(r'^state\s+(?:"[^"]+"\s+as\s+)?([A-Za-z0-9_-]+)\b')
_FLOW_EDGE_RE = re.compile(r"\s*(?:-->|-\.->|==>|---|~~~|--\s+[^-]+\s+-->|-\.\s+[^.]+\s+\.->)\s*")
_NODE_ID_RE = re.compile(r"^([A-Za-z0-9_-]+)")
RAW_LOCAL_IMG_RE = re.compile(r"(?<!`)!\[[^\]]*\]\(\s*(?!https?://|data:|(?:\.\./)*(?:S10|90)-system/assets/|(?:\./)?20-assets/)[^)\s`]+\.(?:png|jpe?g|webp|svg|gif|bmp)\b[^)`]*\)", re.I)
HOST_LINK_RE = re.compile(r"(?<!`)(?:!\[|(?<!!)\[)[^\]]*\]\(\s*<?(?:file://)?(?:/(?:Users|Volumes|private/var/folders|home|root)/[^\s)\"'>`]+|[A-Za-z]:[\\/][^\s)\"'>`]+)>?\s*\)")
RFC1918_URL_RE = re.compile(r"https?://(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})(?::\d+)?(?:/[^\s\"'<>)\]`]*)?", re.I)


def _code_mask(lines: List[str]) -> List[bool]:
    mask, op = [], None
    for ln in lines:
        m = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", ln)
        if m and op is None and (m.group(1)[0] != "`" or "`" not in m.group(2)): op = m.group(1); mask.append(True); continue
        if m and op is not None and m.group(1)[0] == op[0] and len(m.group(1)) >= len(op) and not m.group(2).strip(): op = None; mask.append(True); continue
        mask.append(op is not None)
    return mask


def _fix_flow_parens(line: str, quote_it: bool = False) -> Tuple[str, bool]:
    out, i, n, hit = [], 0, len(line), False
    while i < n:
        if line[i] == "[" and i > 0 and (line[i - 1].isalnum() or line[i - 1] == "_"):
            j, in_q = i + 1, False
            while j < n and not (line[j] == "]" and not in_q):
                in_q = (not in_q) if line[j] == '"' else in_q; j += 1
            if j < n and line[j] == "]":
                inner = line[i + 1 : j]
                shp = len(inner) >= 2 and ((inner[0], inner[-1]) in (("(", ")"), ("[", "]")) or (inner[0] in "/\\" and inner[-1] in "/\\"))
                core, qs, bad = (inner[1:-1] if shp else inner), False, False
                for ch in core:
                    if ch == '"': qs = not qs
                    elif ch in "()" and not qs: bad = True; break
                if bad and quote_it:
                    qc = '"' + core.replace('"', "'") + '"'
                    out.append("[" + (f"{inner[0]}{qc}{inner[-1]}" if shp else qc) + "]"); hit, i = True, j + 1; continue
                hit = hit or bad; out.append(line[i : j + 1]); i = j + 1; continue
        out.append(line[i]); i += 1
    return "".join(out), hit


def _mermaid_ok(block_lines: List[str]) -> bool:
    clns = [ln.strip() for ln in block_lines if ln.strip() and not ln.strip().startswith("%%")]
    if len(clns) < 2 or not MERMAID_HDR_RE.match(clns[0]): return False
    kind = clns[0].split()[0].lower()
    if any(RAW_HTML_TAG_RE.search(ln) or (kind in ("flowchart", "graph") and _fix_flow_parens(ln, False)[1]) for ln in clns[1:]): return False
    if kind in ("statediagram-v2", "statediagram"):
        edges, decl = [], set()
        for ln in clns[1:]:
            if ln in ("{", "}") or ln.startswith(("note ", "end note", "direction ")): continue
            if em := _STATE_EDGE_RE.match(ln): edges.append((em.group(1), em.group(2))); decl.update(x for x in em.groups() if x != "[*]")
            elif dm := _STATE_DECL_RE.match(ln): decl.add(dm.group(1))
        conn, inc, outg = {x for e in edges for x in e if x != "[*]"}, {d for _, d in edges if d != "[*]"}, {s for s, d in edges if s != "[*]" and s != d}
        return not ((len(decl) > 1 and (decl - conn)) or any(nd not in outg for nd in inc))
    if kind in ("flowchart", "graph"):
        conn, stnd, subg = set(), set(), set()
        for ln in clns[1:]:
            low = ln.lower()
            if low == "end" or low.startswith(("subgraph ", "end ", "direction ", "classdef ", "class ", "style ", "linkstyle ", "click ")):
                if low.startswith("subgraph ") and (sm := _NODE_ID_RE.match(ln[9:].strip())): subg.add(sm.group(1))
                continue
            pts = _FLOW_EDGE_RE.split(ln)
            if len(pts) >= 2: conn.update(nm.group(1) for pt in pts for tok in re.sub(r"^\|[^|]*\|\s*", "", pt.strip()).split("&") if (nm := _NODE_ID_RE.match(tok.strip())))
            elif nm := _NODE_ID_RE.match(ln): stnd.add(nm.group(1))
        iso = (stnd - conn) - subg
        return not (iso and (len(conn) + len(iso) > 1))
    return True


def _sanitize_prose_line(line: str, is_html: bool, kept_fns: Sequence[str]) -> str:
    ep = (lambda s: re.sub(r"(?<!\\)\|", r"\\|", s)) if line.lstrip().startswith("|") else (lambda s: s)
    def _clean(seg: str) -> str:
        seg = re.sub(r"<!--\s*gewu:auto:(?:start|end)\s*-->", lambda m: f"`{m.group(0)}`", seg)
        seg = re.sub(r"!\[\[(?!(?:S10|90)-system/assets/[^\]\n]+\.(?:png|jpe?g|webp|svg|gif|bmp|avif)(?:\|[^\]\n]*)?\]\])([^\[\]\n]+)\]\]", lambda m: f"`![[{ep(m.group(1))}]]`", seg, flags=re.I)
        seg = re.sub(r"(?<!!)\[\[([^\[\]\n]+)\]\]", lambda m: f"`` [[{ep(m.group(1))}]] ``", seg)
        seg = re.sub(r"\{\{(?!id\}\}|title\}\})([^{}\n]+)\}\}", r"`{{\1}}`", seg)
        return HOST_LINK_RE.sub(lambda m: f"`{m.group(0)}`", RAW_LOCAL_IMG_RE.sub(lambda m: m.group(0) if any(f"({fn})" in m.group(0) for fn in kept_fns) else f"`{m.group(0)}`", seg)) if not is_html else seg
    out, i, n, ps = [], 0, len(line), 0
    while i < n:
        if line[i] != "`": i += 1; continue
        re_end = i
        while re_end < n and line[re_end] == "`": re_end += 1
        ticks, j, close_at = re_end - i, re_end, -1
        while j < n and close_at == -1:
            if line[j] != "`": j += 1; continue
            ce = j
            while ce < n and line[ce] == "`": ce += 1
            if ce - j == ticks: close_at = ce
            else: j = ce
        if close_at != -1:
            if i > ps: out.append(_clean(line[ps:i]))
            inner = line[i + ticks : close_at - ticks]
            out.append(f"{'```' if '``' in inner else '``'} {ep(inner)} {'```' if '``' in inner else '``'}" if (ticks == 1 and re.search(r"\[\[[^`\[\]\n]+\]\]", inner)) else line[i:close_at])
            i = ps = close_at
        else: i = re_end
    return "".join([*out, *([_clean(line[ps:])] if ps < n else [])])


def _sanitize_source_lines(lines: List[str], is_html: bool, kept_fns: Sequence[str]) -> Tuple[List[str], int]:
    fixes = 0
    while lines and not lines[0].strip(): lines.pop(0)
    if lines and lines[0].strip() == "---":
        ef = next((i for i in range(1, min(len(lines), 120)) if lines[i].strip() in ("---", "...")), -1)
        if ef != -1 and not any(re.match(r"^#{1,6}\s+", lines[k]) for k in range(1, ef)):
            lines = ["```yaml", *lines[1:ef], "```", "", *lines[ef + 1 :]] if any(x.strip() for x in lines[1:ef]) else lines[ef + 1 :]
        else: lines[0] = "* * *"
        fixes += 1
    ded, op, excess = [], None, 0
    for ln in lines:
        if op is None:
            m = re.match(r"^( *)((?:`{3,}|~{3,}))(.*)$", ln)
            if m and not (m.group(2)[0] == "`" and m.group(3).rstrip().endswith(m.group(2)) and len(m.group(3).strip()) >= len(m.group(2))):
                sp_n, mk, info = len(m.group(1)), m.group(2), (m.group(3).replace("`", "'") if m.group(2)[0] == "`" else m.group(3))
                excess, op = max(0, sp_n - 3), mk; ded.append(("   " if sp_n > 3 else m.group(1)) + mk + info); fixes += int(sp_n > 3 or info != m.group(3)); continue
            ded.append(ln)
        elif mc := re.match(r"^( *)(" + op[0] + "{" + str(len(op)) + r",})\s*$", ln):
            ded.append(("   " if len(mc.group(1)) > 3 else mc.group(1)) + mc.group(2)); fixes += int(len(mc.group(1)) > 3); op, excess = None, 0
        else: ded.append(ln[min(excess, len(ln) - len(ln.lstrip(" "))) :] if excess > 0 else ln)
    if op is not None: ded.append(op); fixes += 1
    out, i, n = [], 0, len(ded)
    while i < n:
        m = re.match(r"^( {0,3})(`{3,}|~{3,})(.*)$", ded[i])
        if m and (m.group(2)[0] != "`" or "`" not in m.group(3)):
            ind, mk, info, j = m.group(1), m.group(2), m.group(3).strip(), i + 1
            while j < n and not re.match(r"^ {0,3}" + mk[0] + "{" + str(len(mk)) + r",}\s*$", ded[j]): j += 1
            if info.lower() == "mermaid" or info.lower().startswith("mermaid "):
                blk = ded[i + 1 : j]; hdr = next((x.strip() for x in blk if x.strip() and not x.strip().startswith("%%")), "")
                is_fl = hdr.split()[0].lower() in ("flowchart", "graph") if hdr else False
                sblk = [bl if bl.strip().startswith("%%") else (_fix_flow_parens(nb, True)[0] if is_fl else nb) for bl in blk for nb in [RAW_HTML_TAG_RE.sub(lambda hm: f"‹{hm.group(1)}{hm.group(2)}›", re.sub(r"<br\s*/?>", " / ", bl, flags=re.I))]]
                ok_m = _mermaid_ok(sblk); out.extend([ded[i], *sblk] if ok_m else [f"{ind}{mk}text", *blk]); fixes += int(not ok_m or sblk != blk)
            elif info.lower() == "dataviewjs" or info.lower().startswith("dataviewjs "): out.extend([f"{ind}{mk}text", *ded[i + 1 : j]]); fixes += 1
            else: out.extend(ded[i:j])
            if j < n: out.append(ded[j])
            i = j + 1; continue
        nl = _sanitize_prose_line(ded[i], is_html, kept_fns); fixes += int(nl != ded[i]); out.append(nl); i += 1
    return out, fixes


def normalize_md(text: str, *, for_source: bool = False, is_html: bool = False, kept_asset_fns: Sequence[str] = ()) -> Tuple[str, Dict[str, int]]:
    lines = text.lstrip("\ufeff").replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n").splitlines()
    lines, fixes = _sanitize_source_lines(lines, is_html, kept_asset_fns) if for_source else (lines, 0)
    mask, skips = _code_mask(lines), 0
    if mask and mask[-1] and not re.match(r"^ {0,3}(`{3,}|~{3,})\s*$", lines[-1]): lines.append("```"); mask.append(True); fixes += 1
    lvls = {len(m.group(1)) for ln, ic in zip(lines, mask) if not ic for m in [re.match(r"^(#{1,6})\s+", ln)] if m}
    remap, out, prev = ({v: min(lvls) + i for i, v in enumerate(sorted(lvls))} if lvls else {}), [], 0
    for ln, ic in zip(lines, mask):
        if not ic:
            ln = ln.rstrip()
            if m := re.match(r"^(#{1,6})(\s+.+)$", ln):
                nl = remap.get(len(m.group(1)), len(m.group(1)))
                if nl != len(m.group(1)): ln, fixes = "#" * nl + m.group(2), fixes + 1
                skips += int(bool(prev and nl > prev + 1)); prev = nl
                if out and out[-1].strip(): out.append(""); fixes += 1
            if not ln.strip() and out and not out[-1].strip(): fixes += 1; continue
        out.append(ln)
    res = "\n".join(out).strip() + "\n"
    if for_source:
        for raw_p, tok in ((os.environ.get("GEWU_WORKSPACE_ROOT", ""), "‹workspace›"), (os.path.expanduser("~"), "‹home›")):
            for cand in ({raw_p.rstrip("/\\"), os.path.realpath(raw_p).rstrip("/\\")} if raw_p and raw_p != "~" and len(raw_p) > 2 else ()):
                if cand and cand in res: res, fixes = res.replace(cand, tok), fixes + 1
        res2 = re.sub(r"(?<![A-Za-z0-9_.-])/(Users|Volumes|private/var/folders)/", r"/‹\1›/", res)
        res2 = re.sub(r"(?<![A-Za-z0-9_])([A-Za-z]:[\\/])(?i:Users)([\\/])", r"\1‹Users›\2", res2)
        res2 = re.sub(r"(?<![A-Za-z0-9_\\])\\\\([A-Za-z0-9_.-]{2,})\\(?=[^\s\"'<>|])", r"//‹UNC:\1›/", res2)
        res2 = RFC1918_URL_RE.sub("‹redacted-internal-url›", res2)
        if res2 != res: res, fixes = res2, fixes + 1
    if for_source and (len(res) > 240000 or len(res.encode("utf-8")) > 480000):
        kept, bcnt, ccnt = [], 0, 0
        for ln in res.splitlines():
            if bcnt + len(ln.encode("utf-8")) > 465000 or ccnt + len(ln) > 235000: break
            kept.append(ln); bcnt += len(ln.encode("utf-8")) + 1; ccnt += len(ln) + 1
        if kept and _code_mask(kept)[-1]: kept.append("```")
        res = "\n".join([*kept, "", "> [转译提示] 原文篇幅超过单卡上限，完整原件已无损保存于伴生原件归档区。"]).strip() + "\n"; fixes += 1
    return res, {"fixes": fixes, "heading_skips": skips}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Stateless universal source Markdown sanitizer preview")
    ap.add_argument("file"); ap.add_argument("--sandbox", action="store_true", help="Run inside OS native read-only/no-net sandbox when available")
    a = ap.parse_args(argv)
    if a.sandbox and not os.environ.get("GEWU_IN_NATIVE_SANDBOX"):
        import shutil, subprocess
        if sys.platform == "darwin" and shutil.which("sandbox-exec"):
            prof = "(version 1)(allow default)(deny network*)(deny file-write*)"
            p = subprocess.run(["sandbox-exec", "-p", prof, sys.executable, "-I", "-B", str(Path(__file__).resolve()), a.file], env={**os.environ, "GEWU_IN_NATIVE_SANDBOX": "1"}, capture_output=True, text=True)
            sys.stdout.write(p.stdout); return p.returncode
        sys.stderr.write("[warn] native OS sandbox unavailable on this host; falling back to host-direct with static RFC1918 redaction\n")
    norm, st = normalize_md(Path(a.file).read_text("utf-8", errors="replace"), for_source=True)
    sys.stdout.write(json.dumps({"ok": True, "pack": "fmt-convert", "helper": "fmt_sanitize", **st, "chars": len(norm), "sandboxed": bool(os.environ.get("GEWU_IN_NATIVE_SANDBOX"))}, ensure_ascii=False) + "\n"); return 0


if __name__ == "__main__": raise SystemExit(main())
