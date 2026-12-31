#!/usr/bin/env python3
"""Clean publication exporter for GewuCompile EMT-* emissions into M03-exports/ (export_only)."""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
for _d in (_HERE.parents[1], _HERE.parents[2] / "tool-catalog", _HERE.parents[2] / "tools"):
    if (_d / "tool_sdk.py").is_file() and str(_d) not in sys.path:
        sys.path.insert(0, str(_d))
import handoff_archive
import tool_sdk

COLD_STS = frozenset({"offline", "retired", "superseded", "declined"})
ASSET_LINK_RE = re.compile(r"!\[\[((?:S10|90)-system/assets/[^\]|#\n]+)(?:\|[^\]\n]*)?\]\]|!\[([^\]]*)\]\((?:\./|\.\./)*((?:S10|90)-system/assets/[^)\s\"']+)\)")


def _sha16(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _slug(text: str) -> str:
    s = re.sub(r"-{2,}", "-", re.sub(r"[^A-Za-z0-9\u4e00-\u9fff]+", "-", str(text or "").strip())).strip("-")
    return (s[:32].rstrip("-") or "article")


def _clean_body(md_body: str, asset_map: Dict[str, str]) -> str:
    def _rep_asset(m: re.Match[str]) -> str:
        rel = m.group(1) or m.group(3) or ""
        alt = m.group(2) or Path(rel).stem
        dst = asset_map.get(rel, rel)
        return f"![{alt}]({dst})"

    txt = ASSET_LINK_RE.sub(_rep_asset, md_body)
    txt = re.sub(r"\[\[(?:[^\]|]+)\\?\|([^\]]+)\]\]", r"\1", txt)
    return re.sub(r"(?<!!)\[\[([^\]|]+)\]\]", r"\1", txt)


def _load_decisions(sroot: Path, sdir: str) -> List[str]:
    ddir = sroot / sdir / "decisions"
    if not ddir.is_dir() or ddir.is_symlink():
        return []
    out: List[str] = []
    for fp in sorted(ddir.glob("DEC-*.md")):
        if not fp.is_file() or fp.is_symlink():
            continue
        raw = fp.read_text("utf-8", errors="replace").replace("\r\n", "\n")
        if raw.startswith("---\n") and "\n---\n" in raw[4:]:
            raw = raw[raw.find("\n---\n", 4) + 5 :]
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip() and not ln.strip().startswith("<!--")]
        if lines:
            out.append(f"- `{fp.stem}`：{lines[0].lstrip('# ').strip()[:120]}")
    return out


def build_emit(
    sroot: Path,
    sdir: str,
    edir: str,
    pkg_raw: str,
    label: str,
    include_prov: bool,
    cards: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    tool_sdk.assert_writable()
    emit_ids = [s.strip() for s in pkg_raw.split(",") if s.strip()] or [
        c["id"] for c in sorted(cards.values(), key=lambda x: x["id"]) if c["type"] == "emission" and c["status"] not in COLD_STS
    ]
    if not emit_ids:
        raise ValueError("未指定或未找到可导出的 EMT 成品包卡片")
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
    folder_name = f"{ts}-{'_'.join(emit_ids)}" + (f"-{label}" if label else "")
    folder = tool_sdk.resolve_exports_dir(sroot, folder_name, edir)
    exported_files: List[str] = []
    copied_assets: List[str] = []
    decs = _load_decisions(sroot, sdir) if include_prov else []

    for eid in emit_ids:
        if eid not in cards:
            raise ValueError(f"未找到 EMT 成品包：{eid}")
        ec = cards[eid]
        em = ec["meta"]
        asset_map: Dict[str, str] = {}
        for m in ASSET_LINK_RE.finditer(ec["body"]):
            arel = (m.group(1) or m.group(3) or "").strip()
            ap = tool_sdk.within_fence(sroot, sroot / arel)
            if arel and ap.is_file() and not ap.is_symlink():
                dst_rel = f"assets/{ap.parent.name}-{ap.name}"
                tool_sdk.atomic_write_sandbox(sroot, folder / dst_rel, ap.read_bytes(), system_dir=sdir, exports_dir=edir)
                asset_map[arel] = dst_rel
                if dst_rel not in copied_assets:
                    copied_assets.append(dst_rel)
        pure_md = _clean_body(re.sub(r"^#\s+[^\n]+\n*", "", ec["body"]).strip(), asset_map)
        secs = [f"# {ec['title']}", "", pure_md, ""]
        if include_prov:
            mids = [str(x).split("#", 1)[0].strip() for x in (em.get("member_ids") or []) if str(x).strip()]
            ir_cards = [cards[i] for i in mids if i in cards and cards[i]["type"] == "ir_graph"]
            clm_cards = [cards[i] for i in mids if i in cards and cards[i]["type"] == "claim"]
            if ir_cards or clm_cards or decs:
                secs.extend(["---", "", "## 编译溯源附录", ""])
                for irc in ir_cards:
                    secs.append(f"- **核心骨架**（`{irc['id']}`）：{irc['meta'].get('core_thesis') or irc['title']}")
                if clm_cards:
                    secs.extend(["", "| 论断编号 | 类型 | 维度 | 核心论断 |", "| :--- | :---: | :--- | :--- |"])
                    for cc in clm_cards:
                        cm = cc["meta"]
                        secs.append(f"| `{cc['id']}` | `{cm.get('epistemic_kind', '')}` | {cm.get('facet', '')} | {cm.get('assertion', cc['title'])} |")
                if decs:
                    secs.extend(["", "### 人类前提拍板记录", "", *decs])
                secs.append("")
        md_out = "\n".join(secs).strip() + "\n"
        stem = f"{eid}-{_slug(ec['title'])}"
        tool_sdk.atomic_write_sandbox(sroot, folder / f"{stem}.md", md_out, system_dir=sdir, exports_dir=edir)
        tool_sdk.atomic_write_sandbox(sroot, folder / f"{stem}.html", handoff_archive.md_to_html(md_out, ec["title"]), system_dir=sdir, exports_dir=edir)
        exported_files.extend([f"{stem}.md", f"{stem}.html"])

    mf = {
        "schema": "gewu.compile-emit-export/v1",
        "scope": sroot.name,
        "emissions": emit_ids,
        "exported_at": ts,
        "include_provenance": include_prov,
        "files": [*exported_files, *copied_assets],
    }
    mf_txt = json.dumps(mf, ensure_ascii=False, indent=2) + "\n"
    tool_sdk.atomic_write_sandbox(sroot, folder / "export-manifest.json", mf_txt, system_dir=sdir, exports_dir=edir)
    return {"export_dir": folder.relative_to(sroot).as_posix(), "manifest_sha16": _sha16(mf_txt.encode("utf-8")), **mf}


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Clean publication exporter helper for GewuCompile EMT cards")
    ap.add_argument("--help-info", action="store_true", help="Invoke via bundle_export.py emit")
    ap.parse_args(argv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
