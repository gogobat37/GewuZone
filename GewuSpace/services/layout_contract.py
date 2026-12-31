#!/usr/bin/env python3
"""Pure-stdlib single-source schema/layout.yaml & schema/gates.yaml resolver for HarnessBridge."""
from __future__ import annotations

from pathlib import Path
import re
from typing import Dict, List, Optional, Tuple

_ZONE_KIND_RE = re.compile(
    r'(?m)^  ([A-Za-z0-9._-]+):\s*(?:\{[^}\n]*kind:\s*["\']?(staging|unmanaged|output)["\']?'
    r'|\n(?:    [^\n]+\n)*?    kind:\s*["\']?(staging|unmanaged|output)["\']?)'
)
_FALLBACK_WRITABLE_ZONES: Tuple[str, ...] = (
    "M02-workbench", "K02-workbench", "60-workbench",
    "G01-dropzone", "G01a-dropzone", "05-dropzone", "00-dropzone",
)


def find_domain_schema_dir(ws_root: Optional[Path], data_root: Path, cur_dom: str) -> Optional[Path]:
    cands: List[Path] = []
    if ws_root is not None:
        cands.append(ws_root / cur_dom / "schema")
    cands.append(data_root / ".gewu" / "domains" / cur_dom / "schema")
    for sd in cands:
        if sd.is_dir() and not sd.is_symlink():
            return sd
    return None


def resolve_domain_writable_zones(ws_root: Optional[Path], data_root: Path, cur_dom: str = "") -> Tuple[str, ...]:
    """Resolve staging/unmanaged zones dynamically from schema/layout.yaml, merged with legacy fallbacks."""
    slots: List[str] = []
    dom_names = [cur_dom] if cur_dom else []
    if not dom_names and ws_root is not None and ws_root.is_dir():
        dom_names = [
            ch.name for ch in sorted(ws_root.iterdir())
            if ch.is_dir() and not ch.is_symlink() and not ch.name.startswith(".") and (ch / "schema/layout.yaml").is_file()
        ]
    for dn in dom_names:
        sd = find_domain_schema_dir(ws_root, data_root, dn)
        if sd is None:
            continue
        lp = sd / "layout.yaml"
        if not lp.is_file() or lp.is_symlink():
            continue
        try:
            ltxt = lp.read_text("utf-8", errors="replace")
            for mz in _ZONE_KIND_RE.finditer(ltxt):
                zn = mz.group(1).strip("/")
                zk = mz.group(2) or mz.group(3)
                if zk in ("staging", "unmanaged") and zn and zn not in slots:
                    slots.append(zn)
        except OSError:
            continue
    for fb in _FALLBACK_WRITABLE_ZONES:
        if fb not in slots:
            slots.append(fb)
    return tuple(slots)


def resolve_dynamic_domain_gates_line(
    ws_root: Optional[Path],
    data_root: Path,
    cur_dom: str,
    cache: Optional[Dict[str, Tuple[str, str]]] = None,
    max_cache: int = 64,
) -> str:
    """Read schema/layout.yaml + schema/gates.yaml dynamically (mtime-cached) as single source of truth."""
    sd = find_domain_schema_dir(ws_root, data_root, cur_dom)
    if sd is None:
        return "按域 schema 目录与受控网关运行"
    lp = sd / "layout.yaml"
    gp = sd / "gates.yaml"
    try:
        mt_l = lp.stat().st_mtime if (lp.is_file() and not lp.is_symlink()) else 0.0
        mt_g = gp.stat().st_mtime if (gp.is_file() and not gp.is_symlink()) else 0.0
        ck = f"{sd}:{mt_l}:{mt_g}"
        if cache is not None:
            cached = cache.get(str(sd))
            if cached is not None and cached[0] == ck:
                return cached[1]
        sdir_name = "S10-system"
        stage_dirs: List[str] = []
        common_dirs: List[str] = []
        if lp.is_file() and not lp.is_symlink():
            ltxt = lp.read_text("utf-8", errors="replace")
            ms = re.search(r'(?m)^system_dir:\s*["\']?([^\s"\'#]+)["\']?', ltxt)
            if ms:
                sdir_name = ms.group(1).strip("/")
            for mz in _ZONE_KIND_RE.finditer(ltxt):
                zn = mz.group(1).strip("/")
                zk = mz.group(2) or mz.group(3)
                if zk == "staging" and zn not in stage_dirs:
                    stage_dirs.append(zn)
                elif zk in ("unmanaged", "output") and zn not in common_dirs:
                    common_dirs.append(zn)
            mp = re.search(r"(?m)^partitions:\s*\n((?:  [^\n]+\n)+)", ltxt)
            part_dirs: List[str] = []
            if mp:
                for pv in re.findall(r":\s*([^\s#]+)", mp.group(1)):
                    pvc = pv.strip().strip("\"'").strip("/")
                    if pvc and pvc not in part_dirs and pvc != sdir_name:
                        part_dirs.append(pvc)
            mi = re.search(r"(?m)^init_dirs:\s*\[([^\]]*)\]", ltxt)
            if mi:
                for iv in mi.group(1).split(","):
                    ivc = iv.strip().strip("\"'").strip("/")
                    if ivc and ivc not in part_dirs and ivc != sdir_name:
                        part_dirs.append(ivc)
            part_dirs.sort(key=lambda s: (0 if re.match(r"^G\d+", s) else 1, s))
            for pd in part_dirs:
                if pd not in stage_dirs and pd not in common_dirs:
                    stage_dirs.append(pd)
        gids: List[str] = []
        if gp.is_file() and not gp.is_symlink():
            gtxt = gp.read_text("utf-8", errors="replace")
            gids = list(dict.fromkeys(re.findall(r'^\s*-?\s*id:\s*["\']?([A-Za-z][A-Za-z0-9_-]*)["\']?', gtxt, re.M)))[:16]
        parts_out: List[str] = []
        if stage_dirs:
            parts_out.append(" → ".join(stage_dirs))
        elif gids:
            parts_out.append(" → ".join(gids))
        if gids and stage_dirs:
            extra_gids = [g for g in gids if not any(sd_i.startswith(g + "-") or sd_i == g for sd_i in stage_dirs)]
            if extra_gids:
                parts_out.append(f"并行/支路门禁({', '.join(extra_gids)})")
        tail = [d for d in common_dirs if d != sdir_name] + [sdir_name]
        line = " + ".join([*parts_out, *tail]) if parts_out else "按域 schema 目录与受控网关运行"
        if cache is not None:
            if len(cache) >= max_cache and str(sd) not in cache:
                cache.pop(next(iter(cache)), None)
            cache[str(sd)] = (ck, line)
        return line
    except OSError:
        return "按域 schema 目录与受控网关运行"
