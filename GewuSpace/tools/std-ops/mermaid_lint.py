#!/usr/bin/env python3
"""Mermaid diagram static checker for design cards & specs (ported from product-mermaid)."""
from __future__ import annotations

import argparse, json, re, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
SUPPORTED_RE = re.compile(
    r"^(?:flowchart(?:\s+(?:TB|TD|BT|RL|LR))?|graph(?:\s+(?:TB|TD|BT|RL|LR))?"
    r"|sequenceDiagram|stateDiagram-v2|stateDiagram|architecture-beta"
    r"|C4Context|C4Container|C4Component|C4Dynamic|C4Deployment|erDiagram|classDiagram)(?:\s|$)"
)
FORBIDDEN_HTML_RE = re.compile(r"</?(?:br|script|div|span)\b[^>]*>", re.I)
UNQUOTED_PAREN_RE = re.compile(r'\b[A-Za-z0-9_-]+\[[^"\[\]\n]*[()][^"\[\]\n]*\]')


def _strip_frontmatter_and_evidence(text: str) -> str:
    norm = text.replace("\r\n", "\n")
    if norm.startswith("---\n"):
        end = norm.find("\n---\n", 4)
        if end != -1:
            norm = norm[end + 5 :]
    s_auto = norm.find("<!-- gewu:auto:start -->")
    if s_auto != -1:
        norm = norm[:s_auto]
    lines, fence = norm.splitlines(keepends=True), ""
    for idx, ln in enumerate(lines):
        cln = re.sub(r"^(?: {0,3}>\s?)+", "", ln.rstrip("\r\n"))
        m = FENCE_RE.match(cln)
        if m:
            tok = m.group(1)
            if not fence:
                fence = tok
            elif tok[0] == fence[0] and len(tok) >= len(fence) and not m.group(2).strip():
                fence = ""
        elif not fence and re.match(r"^ {0,3}##\s+证据引用\s*$", cln):
            return "".join(lines[:idx])
    return norm


def _check_state_graph(lines: List[str], idx: int) -> List[str]:
    errs, edges, nodes = [], [], set()
    edge_re = re.compile(r"^(\[\*\]|[A-Za-z0-9_-]+)\s*-->\s*(\[\*\]|[A-Za-z0-9_-]+)")
    decl_re = re.compile(r'^state\s+(?:"[^"]+"\s+as\s+)?([A-Za-z0-9_-]+)\b')
    for ln in lines:
        if ln in ("{", "}") or ln.startswith(("note ", "end note", "direction ")):
            continue
        em = edge_re.match(ln)
        if em:
            edges.append((em.group(1), em.group(2)))
            nodes.update(x for x in em.groups() if x != "[*]")
        elif decl_re.match(ln):
            nodes.add(decl_re.match(ln).group(1))  # type: ignore[union-attr]
    connected, incoming, outgoing = set(), set(), {}
    for s, d in edges:
        if s != "[*]": connected.add(s)
        if d != "[*]":
            connected.add(d)
            incoming.add(d)
        if s != "[*]" and s != d: outgoing.setdefault(s, set()).add(d)
    if len(nodes) > 1 and (nodes - connected):
        errs.append(f"Mermaid 状态图 #{idx} 存在孤立状态：{sorted(nodes - connected)}")
    dead = [n for n in sorted(incoming) if not outgoing.get(n)]
    if dead:
        errs.append(f"Mermaid 状态图 #{idx} 存在死胡同状态（须指向下一状态或 [*]）：{dead}")
    return errs


def _check_flow_islands(lines: List[str], idx: int) -> List[str]:
    edge_re = re.compile(r"\s*(?:-->|-\.->|==>|---|~~~|--\s+[^-]+\s+-->|-\.\s+[^.]+\s+\.->)\s*")
    nid_re = re.compile(r"^([A-Za-z0-9_-]+)")
    conn: Set[str] = set()
    alone: Set[str] = set()
    subs: Set[str] = set()
    for ln in lines:
        low = ln.lower()
        if low == "end" or low.startswith(("subgraph ", "end ", "direction ", "classdef ", "class ", "style ", "linkstyle ", "click ")):
            if low.startswith("subgraph "):
                m = nid_re.match(ln[9:].strip())
                if m: subs.add(m.group(1))
            continue
        parts = edge_re.split(ln)
        if len(parts) >= 2:
            for p in parts:
                clean = re.sub(r"^\|[^|]*\|\s*", "", p.strip())
                for tok in clean.split("&"):
                    m = nid_re.match(tok.strip())
                    if m: conn.add(m.group(1))
        else:
            m = nid_re.match(ln)
            if m: alone.add(m.group(1))
    isl = (alone - conn) - subs
    return [f"Mermaid 流程图 #{idx} 存在孤岛节点：{sorted(isl)}"] if isl and (len(conn) + len(isl) > 1) else []


def inspect_markdown(text: str, *, require: bool = False, allow_exempt: bool = False) -> Dict[str, Any]:
    prose = _strip_frontmatter_and_evidence(text)
    if allow_exempt and (re.search(r"^\s*mermaid_exempt\s*:\s*true\s*$", text.replace("\r\n", "\n"), re.M | re.I) or "免图示" in prose):
        return {"ok": True, "diagram_count": 0, "types": [], "issues": [], "exempt": True}
    fence, info, buf, types, issues = "", "", [], [], []
    b_idx = 0
    for raw in prose.splitlines():
        cln = re.sub(r"^(?: {0,3}>\s?)+", "", raw)
        m = FENCE_RE.match(cln)
        if not fence:
            if m and (m.group(1)[0] == "~" or "`" not in m.group(2)):
                fence, info, buf = m.group(1), m.group(2).strip(), []
        elif m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not m.group(2).strip():
            if info.split()[:1] and info.split()[0].lower() == "mermaid":
                b_idx += 1
                eff = [ln.strip() for ln in buf if ln.strip() and not ln.strip().startswith("%%")]
                if not eff:
                    issues.append(f"Mermaid 图 #{b_idx} 内容为空")
                elif not SUPPORTED_RE.match(eff[0]):
                    issues.append(f"Mermaid 图 #{b_idx} 类型不受支持：{eff[0][:40]}")
                elif len(eff) < 2:
                    issues.append(f"Mermaid 图 #{b_idx} 仅有类型头声明，缺少节点与关系")
                elif FORBIDDEN_HTML_RE.search("\n".join(buf)):
                    issues.append(f"Mermaid 图 #{b_idx} 禁止包含 <br/> 或 <script> 等 HTML 标签")
                else:
                    kind = eff[0].split()[0].lower()
                    if kind in ("flowchart", "graph") and any(UNQUOTED_PAREN_RE.search(x) for x in eff[1:]):
                        issues.append(f"Mermaid 图 #{b_idx} 含括号标签须加双引号包裹")
                    if kind in ("statediagram-v2", "statediagram"):
                        issues.extend(_check_state_graph(eff[1:], b_idx))
                    elif kind in ("flowchart", "graph"):
                        issues.extend(_check_flow_islands(eff[1:], b_idx))
                    types.append(eff[0].split()[0])
            fence, info, buf = "", "", []
        else:
            buf.append(cln)
    if fence:
        issues.append("存在未闭合的代码围栏")
    if require and not types and not issues:
        issues.append("正文须包含至少 1 幅有效闭合的 Mermaid 图")
    return {"ok": not issues and (not require or bool(types)), "diagram_count": len(types), "types": types, "issues": issues}


def _resolve_f(f: str, sc: str = "") -> Path:
    if Path(f).is_file(): return Path(f)
    if str(Path(__file__).resolve().parent) not in sys.path: sys.path.insert(0, str(Path(__file__).resolve().parent))
    import tool_sdk  # type: ignore
    return tool_sdk.resolve_data_file(f, sc)
def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Mermaid static validator for Gewu cards")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--require", action="store_true")
    ap.add_argument("--allow-exempt", action="store_true")
    ap.add_argument("--scope", default="")
    args = ap.parse_args(argv)
    results = {f: inspect_markdown(_resolve_f(f, args.scope).read_text("utf-8"), require=args.require, allow_exempt=args.allow_exempt) for f in args.files}
    ok = all(r["ok"] for r in results.values())
    sys.stdout.write(json.dumps({"ok": ok, "results": results}, ensure_ascii=False, indent=2) + "\n")
    return 0 if ok else 2
if __name__ == "__main__": raise SystemExit(main())
