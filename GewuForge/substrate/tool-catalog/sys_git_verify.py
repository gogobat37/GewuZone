#!/usr/bin/env python3
# gewu-budget: std-ops
"""Out-of-box Git ancestry & write_scope verifier for GewuTicket SYS tickets (zero kernel subprocess)."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
_BUCKETS = ("active", "paused", "closed", "archive")


def _run_git(repo: Path, args: List[str]) -> Tuple[int, str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "DYLD_", "LD_"))}
    try:
        p = subprocess.run(
            ["git", "-c", "core.quotePath=false", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=20,
            check=False,
        )
        return p.returncode, p.stdout.rstrip("\r\n"), p.stderr.strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, "", str(exc)


def _resolve_volumes_dir(repo: Path, explicit_arg: str) -> Path:
    if explicit_arg:
        ep = Path(explicit_arg)
        return ep.resolve() if ep.is_absolute() else (repo / ep).resolve()
    raw_map = os.environ.get("GEWU_VOLUME_MAP", "").strip()
    if raw_map:
        try:
            mp = json.loads(raw_map)
            if isinstance(mp, dict):
                base = str(mp.get("GewuTicket") or mp.get("*") or "").strip()
                if base:
                    bp = Path(base)
                    return bp.resolve() if bp.is_absolute() else (repo / bp).resolve()
        except (OSError, ValueError, TypeError):
            pass
    cfg_p = repo / ".runtime/volumes-config.json"
    if cfg_p.is_file() and not cfg_p.is_symlink():
        try:
            vd = str((json.loads(cfg_p.read_text("utf-8")) or {}).get("volumes_dir") or "").strip()
            if vd:
                vp = Path(vd)
                return vp.resolve() if vp.is_absolute() else (repo / vp).resolve()
        except (OSError, ValueError, TypeError):
            pass
    return (repo / "volumes").resolve()


def _parse_scope_list(raw: str) -> List[str]:
    s = str(raw or "").strip()
    if not s:
        return []
    if s.startswith("["):
        try:
            arr = json.loads(s)
            if isinstance(arr, list):
                return [str(x).strip() for x in arr if str(x).strip()]
        except json.JSONDecodeError:
            pass
    return [x.strip().strip("\"'") for x in s.strip("[]").split(",") if x.strip().strip("\"'")]


def _read_ticket_fields(vol_dir: Path, scope: str, ticket_id: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {"start_commit": "", "finish_commit": "", "write_scope": []}
    sc_dir = vol_dir / "GewuTicket-data" / scope
    pf = ticket_id.split("-", 1)[0].upper() if "-" in ticket_id else "SYS"
    roots = [*(sc_dir / c for c in dict.fromkeys((pf, "SYS", "PROC", "DEC", "MSG", "DLV"))), sc_dir]
    target = next(
        (
            fp
            for r in roots
            for bkt in _BUCKETS
            if (r / bkt).is_dir()
            for fp in sorted((r / bkt).glob(f"{ticket_id}*.md"))
            if fp.is_file() and not fp.is_symlink() and (fp.stem == ticket_id or fp.stem.startswith(f"{ticket_id}-"))
        ),
        None,
    )
    if target is None:
        return out
    raw = target.read_text("utf-8-sig").replace("\r\n", "\n")
    if not raw.startswith("---\n") or "\n---\n" not in raw[4:]:
        return out
    cur_list = ""
    for ln in raw[4 : raw.find("\n---\n", 4)].splitlines():
        st = ln.lstrip(" ")
        if cur_list == "write_scope" and st.startswith("- "):
            val = st[2:].strip().strip("\"'")
            if val:
                out["write_scope"].append(val)
            continue
        cur_list = ""
        m = re.match(r"^(start_commit|finish_commit|write_scope)\s*:\s*(.*)$", ln)
        if not m:
            continue
        k, v = m.group(1), m.group(2).strip()
        if k == "write_scope":
            if not v:
                cur_list = "write_scope"
            else:
                out["write_scope"] = _parse_scope_list(v)
        else:
            out[k] = v.strip("\"'")
    return out


def _norm_rel(path_s: str) -> str:
    p = str(path_s or "").replace("\\", "/").strip()
    while p.startswith("./"):
        p = p[2:]
    return p.rstrip("/")


def _in_scope(rel_path: str, scopes: List[str]) -> bool:
    rp = _norm_rel(rel_path)
    return any(ns and (ns in (".", "*") or rp == ns or rp.startswith(ns + "/")) for ns in (_norm_rel(sc) for sc in scopes))


def _parse_porcelain(raw: str) -> List[str]:
    files: List[str] = []
    for ln in raw.splitlines():
        if len(ln) < 4:
            continue
        xy, rest = ln[:2], ln[3:].strip()
        if ("R" in xy or "C" in xy or " -> " in rest) and " -> " in rest:
            old_p, new_p = rest.split(" -> ", 1)
            for cand in (old_p, new_p):
                cp = _norm_rel(cand.strip().strip("\""))
                if cp:
                    files.append(cp)
        else:
            cp = _norm_rel(rest.strip("\""))
            if cp:
                files.append(cp)
    return sorted(dict.fromkeys(files))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Verify SYS ticket start_commit/finish_commit ancestry and write_scope via Git.")
    ap.add_argument("--repo", default=(os.environ.get("GEWU_WORKSPACE_ROOT") or "."), help="Git repository root directory")
    ap.add_argument("--start", default="", help="Declared start_commit hex SHA")
    ap.add_argument("--finish", default="", help="Declared finish_commit hex SHA (defaults to ticket value or HEAD)")
    ap.add_argument("--write-scope", default="", help="Allowed write_scope paths (JSON array or comma-separated)")
    ap.add_argument("--ticket", default="", help="Optional SYS ticket ID to read frontmatter fields")
    ap.add_argument("--scope", default="WS-0001", help="GewuTicket scope ID when using --ticket")
    ap.add_argument("--volumes-dir", default="", help="Volumes root directory when using --ticket (auto-resolved if omitted)")
    ap.add_argument("--allow-dirty", action="store_true", help="Allow uncommitted changes if inside write_scope")
    args = ap.parse_args(argv)

    repo = Path(args.repo).resolve()
    vdir = _resolve_volumes_dir(repo, args.volumes_dir)
    tfields = _read_ticket_fields(vdir, args.scope, args.ticket) if args.ticket else {}
    start_sha = (args.start or str(tfields.get("start_commit") or "")).strip()
    finish_sha = (args.finish or str(tfields.get("finish_commit") or "")).strip()
    scopes = _parse_scope_list(args.write_scope) if args.write_scope else list(tfields.get("write_scope") or [])

    failures: List[str] = [
        f"write_scope 含非法越界路径：{sc!r}"
        for sc in scopes
        if (not _norm_rel(sc) or _norm_rel(sc).startswith("/") or ".." in _norm_rel(sc).split("/"))
    ]
    rc_g, out_g, _ = _run_git(repo, ["rev-parse", "--is-inside-work-tree"])
    if rc_g != 0 or out_g != "true":
        if not _SHA_RE.fullmatch(start_sha):
            failures.append(f"start_commit 非合法 7~40 位十六进制哈希：{start_sha!r}")
        if finish_sha and not _SHA_RE.fullmatch(finish_sha):
            failures.append(f"finish_commit 非合法 7~40 位十六进制哈希：{finish_sha!r}")
        res = {
            "ok": not failures,
            "evidence_level": "declared_only",
            "warning": "未检测到可用 Git 仓库，降级为 declared_only 声明态证据",
            "start_commit": start_sha,
            "finish_commit": finish_sha,
            "write_scope": scopes,
            "changed_files": [],
            "out_of_scope_files": [],
            "dirty_files": [],
            "receipt_sha16": "",
            "failures": failures,
        }
        sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
        return 0 if not failures else 2

    if not _SHA_RE.fullmatch(start_sha):
        failures.append(f"start_commit 非合法 7~40 位十六进制哈希：{start_sha!r}")
    if not finish_sha:
        rc_hd, hd_out, _ = _run_git(repo, ["rev-parse", "HEAD"])
        finish_sha = hd_out if rc_hd == 0 else ""
    if not _SHA_RE.fullmatch(finish_sha):
        failures.append(f"finish_commit 非合法 7~40 位十六进制哈希：{finish_sha!r}")

    start_full, finish_full, changed, out_of_scope = "", "", [], []
    if not failures:
        rc_s, start_full, _ = _run_git(repo, ["rev-parse", "--verify", f"{start_sha}^{{commit}}"])
        if rc_s != 0:
            failures.append(f"start_commit 不存在于当前仓库：{start_sha}")
        rc_f, finish_full, _ = _run_git(repo, ["rev-parse", "--verify", f"{finish_sha}^{{commit}}"])
        if rc_f != 0:
            failures.append(f"finish_commit 不存在于当前仓库：{finish_sha}")
    if not failures and _run_git(repo, ["merge-base", "--is-ancestor", start_full, finish_full])[0] != 0:
        failures.append(f"提交拓扑异常：{finish_sha} 不是 {start_sha} 的后代提交")
    if not failures:
        rc_df, df_out, _ = _run_git(repo, ["-c", "core.quotePath=false", "diff", "--name-only", "--no-renames", f"{start_full}..{finish_full}"])
        if rc_df != 0:
            failures.append("读取提交区间变更文件列表失败")
        else:
            changed = sorted({_norm_rel(x.strip("\"")) for x in df_out.splitlines() if x.strip()})
            out_of_scope = [f for f in changed if scopes and not _in_scope(f, scopes)]
            if out_of_scope:
                failures.append(f"提交区间包含越出 write_scope 的文件（{len(out_of_scope)} 个）：{', '.join(out_of_scope[:5])}")

    _, st_out, _ = _run_git(repo, ["-c", "core.quotePath=false", "status", "--porcelain"])
    dirty = _parse_porcelain(st_out)
    dirty_oos = [f for f in dirty if scopes and not _in_scope(f, scopes)]
    if dirty and not args.allow_dirty:
        failures.append(f"工作区存在 {len(dirty)} 处未提交改动，提交结单前须保持干净基线（或显式传 --allow-dirty 核验在途范围）")
    elif dirty_oos:
        failures.append(f"工作区未提交改动越出 write_scope：{', '.join(dirty_oos[:5])}")

    ok = not failures
    receipt = (
        hashlib.sha256(
            json.dumps(
                {"start_commit": start_full, "finish_commit": finish_full, "write_scope": sorted(scopes), "changed_files": changed},
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()[:16]
        if ok
        else ""
    )
    res = {
        "ok": ok,
        "evidence_level": "git_verified",
        "start_commit": start_full or start_sha,
        "finish_commit": finish_full or finish_sha,
        "write_scope": scopes,
        "changed_files": changed,
        "out_of_scope_files": out_of_scope,
        "dirty_files": dirty,
        "receipt_sha16": receipt,
        "failures": failures,
    }
    sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
