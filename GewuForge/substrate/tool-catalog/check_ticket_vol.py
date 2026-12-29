#!/usr/bin/env python3
"""Read-only Gate Hook probe for ticket volume non-executable 0644 files, pre-review & path hygiene."""
from __future__ import annotations

import argparse, json, os, re, stat, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ABS_LEAK_RE = re.compile(r"/(?:Users|home|private|var/folders)/[^\s\"'<>|]+|[A-Za-z]:\\[^\s\"'<>|]+")
_FM_VAL = lambda hdr, key: re.search(rf"^{key}:\s*[\"']?([A-Za-z0-9_-]+)[\"']?\s*(?:#.*)?$", hdr, re.M)


def _is_link(p: Path) -> bool:
    try:
        return p.is_symlink() or (os.name == "nt" and bool(getattr(p.lstat(), "st_file_attributes", 0) & 0x400))
    except OSError:
        return False


def _detect_layout_dirs(snapshot_root: Path) -> Tuple[Tuple[str, ...], Set[Path]]:
    sys_px: Set[str] = {"90-system/"}
    idx_cands: Set[Path] = {snapshot_root / "INDEX.md", snapshot_root / "00-index/INDEX.md"}
    ly = Path(__file__).resolve().parents[1] / "schema/layout.yaml"
    if ly.is_file() and not ly.is_symlink():
        ltxt = ly.read_text("utf-8", errors="ignore")[:4096]
        if ms := re.search(r'^\s*system_dir\s*:\s*["\']?([^"\'#\r\n]+)["\']?\s*$', ltxt, re.M):
            if sd := ms.group(1).strip().strip("/"): sys_px.add(f"{sd}/")
        if mi := re.search(r'^\s*index_dir\s*:\s*["\']?([^"\'#\r\n]+)["\']?\s*$', ltxt, re.M):
            if idd := mi.group(1).strip().strip("/"): idx_cands.add(snapshot_root / idd / "INDEX.md")
    if snapshot_root.is_dir():
        for d in sorted(snapshot_root.rglob("*")):
            if not d.is_dir() or _is_link(d):
                continue
            if (d / "scope.json").is_file() or (d / "state/gates.json").is_file() or (d / "state/mandate.json").is_file() or (d / "logs/devlog.jsonl").is_file() or ((d / "state").is_dir() and (d / "logs").is_dir()):
                sys_px.add(d.relative_to(snapshot_root).as_posix() + "/")
            if (d / "INDEX.md").is_file():
                idx_cands.add(d / "INDEX.md")
    return tuple(sorted(sys_px)), idx_cands


def verify_snapshot(snapshot_root: Path) -> Dict[str, Any]:
    failures: List[str] = []
    blames: List[str] = []
    sys_px, idx_cands = _detect_layout_dirs(snapshot_root)
    for dirpath, dirnames, filenames in os.walk(snapshot_root, followlinks=False):
        dp = Path(dirpath)
        keep_d: List[str] = []
        for dn in sorted(dirnames):
            if dn == ".git":
                continue
            cand_d = dp / dn
            if _is_link(cand_d):
                failures.append(f"数据卷内禁止符号链接目录：{cand_d.relative_to(snapshot_root).as_posix()}")
                continue
            keep_d.append(dn)
        dirnames[:] = keep_d
        for fn in sorted(filenames):
            fp = dp / fn
            if _is_link(fp):
                failures.append(f"数据卷内禁止符号链接文件：{fp.name}")
                continue
            st = fp.lstat()
            if os.name != "nt" and stat.S_ISREG(st.st_mode) and (st.st_mode & 0o111) != 0:
                failures.append(f"数据卷内禁止携带可执行权限位：{fp.relative_to(snapshot_root).as_posix()}")

    for idx_p in sorted(idx_cands):
        if idx_p.is_file() and not idx_p.is_symlink() and ABS_LEAK_RE.search(idx_p.read_text("utf-8", errors="ignore")):
            failures.append(f"{idx_p.relative_to(snapshot_root).as_posix()} 检出宿主机绝对物理路径残留")

    for md_p in sorted(snapshot_root.rglob("*.md")):
        if md_p.is_symlink():
            continue
        rel_p = md_p.relative_to(snapshot_root)
        rel_s, rel_parts = rel_p.as_posix(), rel_p.parts
        if rel_s.startswith(sys_px) or "90-system" in rel_parts or "release" in rel_parts or any(pt.startswith(".") for pt in rel_parts):
            continue
        raw = md_p.read_text("utf-8-sig", errors="ignore").replace("\r\n", "\n")
        if not raw.startswith("---\n") or "\n---\n" not in raw[4:]:
            continue
        hdr = raw[4 : raw.find("\n---\n", 4)]
        m_id, m_st, m_pre, m_fin = _FM_VAL(hdr, "id"), _FM_VAL(hdr, "status"), _FM_VAL(hdr, "pre_review_status"), _FM_VAL(hdr, "final_status")
        cid = m_id.group(1) if m_id else md_p.stem
        st_v = m_st.group(1) if m_st else ""
        pre_v = m_pre.group(1) if m_pre else "not_required"
        fin_v = m_fin.group(1) if m_fin else ""
        if (st_v in ("in_progress", "in_review", "done", "frozen") or (st_v == "archived" and fin_v == "done")) and pre_v in ("pending", "rejected"):
            failures.append(f"工单 {cid} 处于 {st_v} 但前置阻塞审阅未通过（pre_review_status={pre_v}）")
            blames.append(cid)
    return {"passed": not failures, "failures": failures, "blame_ids": blames}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only ticket volume compliance probe")
    ap.add_argument("--snapshot-root", required=True)
    ap.add_argument("--package", default="")
    args = ap.parse_args(argv)
    res = verify_snapshot(Path(args.snapshot_root))
    sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
    return 0 if res["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
