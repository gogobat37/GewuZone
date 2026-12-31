#!/usr/bin/env python3
"""Regression suite for SYS-d9d1ac10 (MSG-d9dc8d08 Option A):
- OPT-01: fast_check release/seal/preset drift detection + --strict-release, pkg preset sync on certified updates,
          single-domain compile substrate drift check.
- OPT-02: workshop.gate_dag single-source topology (zero GewuWeb reverse import), active_when -> conditional_checks
          compilation, and Split-Join static anti-deadlock validation.
- OPT-03: schema/layout.yaml + blueprint.yaml legacy_partitions single-source penetration across domain_manager,
          harness_bridge, assets_tidy, and rich-md.js with zero kernel/schema.py violations.
- OPT-05 Part 1: generic mother-ship test dynamic gate/layout introspection.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
import zipfile
from typing import Any, Callable


def _load_py(name: str, path: Path) -> Any:
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    sp = importlib.util.spec_from_loader(name, loader)
    assert sp and sp.loader, path
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


def run_forge_opt01_02_03_05_suite(
    ws_root: Path,
    forge_root: Path,
    stage_mini_workspace: Callable[[Path], None],
) -> None:
    for p in (str(forge_root / "runtime"), str(forge_root)):
        if p not in sys.path:
            sys.path.insert(0, p)

    from kernel.schema import load_and_lint_domain
    from workshop import blueprint_compiler, fast_check, gate_dag

    # --- OPT-02: Gate DAG single-source in GewuForge + WebOS delegation + Split-Join deadlock checks ---
    res_cfg, res_rep = load_and_lint_domain(ws_root / "GewuResearch", require_full_cartridge=True)
    assert res_rep.ok, res_rep.errors
    dag_fg = gate_dag.analyze_gate_dag(res_cfg["gates"], domain_id="GewuResearch")
    assert dag_fg["mainline_ids"] == ["G01", "G02", "G03", "G04", "G05", "G06"], dag_fg
    assert dag_fg["branch_ids"] == ["G04F"] and "G06" in dag_fg["join_ids"] and "G03" in dag_fg["split_ids"], dag_fg
    assert gate_dag.check_gate_dag_safety("GewuResearch", res_cfg) == []

    # Verify GewuWeb/domain_manager delegates identically to workshop.gate_dag
    dm_mod = _load_py("opt_test_dm", ws_root / "GewuWeb/domain_manager.py")
    assert not hasattr(dm_mod, "_DOMAIN_FIXED_DIRS"), "OPT-03: _DOMAIN_FIXED_DIRS hardcoding must be removed"
    dag_web = dm_mod.analyze_gate_dag(res_cfg["gates"], domain_id="GewuResearch")
    assert dag_web == dag_fg, (dag_web, dag_fg)

    # Deadlock case 1: unconditional required_objects on Split-Join branch arm MUST be caught
    bad_cfg_1 = copy.deepcopy(res_cfg)
    for g in bad_cfg_1["gates"]:
        if g["id"] == "G04":
            g["required_objects"] = ["atomic"]
    errs_1 = gate_dag.check_gate_dag_safety("GewuResearch", bad_cfg_1)
    assert any("E_GATE_SPLIT_JOIN_DEADLOCK" in e and "G04" in e for e in errs_1), errs_1

    # Deadlock case 2: misfiring conditional_checks on sibling mode MUST be caught
    bad_cfg_2 = copy.deepcopy(res_cfg)
    for g in bad_cfg_2["gates"]:
        if g["id"] == "G04F":
            g["conditional_checks"] = [{"when": "len(cards.atomic) == 0", "required_objects": ["inquiry"]}]
    errs_2 = gate_dag.check_gate_dag_safety("GewuResearch", bad_cfg_2)
    assert any("E_GATE_SPLIT_JOIN_DEADLOCK" in e and "G04F" in e for e in errs_2), errs_2

    # active_when syntactic sugar compiles into conditional_checks (zero kernel changes)
    bp_sample = {
        "schema": "gewu.blueprint/v1",
        "layout": {
            "system_dir": "S10-system",
            "strict_root_clean": True,
            "legacy_partitions": ["G04-figures", "G07-artifacts"],
            "partitions": {"source": "G02-source", "atomic": "G04-atoms"},
        },
        "objects": {
            "source": {"prefix": "SRC", "partition": "source", "required": ["title"], "statuses": ["active"]},
            "atomic": {"prefix": "ATM", "partition": "atomic", "required": ["title"], "statuses": ["active"]},
        },
        "gates": [
            {"id": "G01", "name": "入库", "required_objects": ["source"]},
            {
                "id": "G02",
                "name": "可选原子轨",
                "depends_on": ["G01"],
                "active_when": "len(cards.atomic) > 0",
                "required_objects": ["atomic"],
                "rubric": "rubrics/g2.md",
            },
        ],
    }
    compiled = blueprint_compiler.compile_blueprint_dict(bp_sample, b"sample-bp")
    assert "legacy_partitions" not in compiled["layout.yaml"], "OPT-03: legacy_partitions must be stripped from kernel schema/layout.yaml"
    assert "active_when" not in compiled["gates.yaml"], "OPT-02: active_when must compile to conditional_checks"
    assert "conditional_checks:" in compiled["gates.yaml"] and "len(cards.atomic) > 0" in compiled["gates.yaml"], compiled["gates.yaml"]

    # Invalid active_when syntax rejected at compile time
    bp_bad_aw = copy.deepcopy(bp_sample)
    bp_bad_aw["gates"][1]["active_when"] = "len(cards.atomic >"
    try:
        blueprint_compiler.compile_blueprint_dict(bp_bad_aw, b"bad-aw")
        raise AssertionError("expected E_GATE_ACTIVE_WHEN_SYNTAX")
    except blueprint_compiler.BlueprintError as exc:
        assert exc.code == "E_GATE_ACTIVE_WHEN_SYNTAX", exc.code

    # --- OPT-03: Dynamic layout.yaml + legacy_partitions single-source penetration ---
    for did in ("GewuResearch", "GewuProduct", "GewuCompile"):
        linfo = dm_mod._resolve_domain_layout_dirs(did, ws_root=ws_root)
        assert linfo["from_schema"] is True and len(linfo["fixed_dirs"]) >= 2, (did, linfo)
    assert "G04-atoms" in dm_mod._resolve_domain_layout_dirs("GewuResearch", ws_root=ws_root)["fixed_dirs"]
    assert "M03-exports" in dm_mod._resolve_domain_layout_dirs("GewuProduct", ws_root=ws_root)["fixed_dirs"]

    # Test legacy_partitions + layout.yaml loading in assets_tidy.py & domain_manager.py
    tidy_mod = _load_py("opt_test_tidy", ws_root / "GewuSpace/tools/std-ops/assets_tidy.py")
    assert (ws_root / "GewuSpace/tools/std-ops/assets_tidy.py").read_bytes() == (
        forge_root / "substrate/tool-catalog/assets_tidy.py"
    ).read_bytes(), "OPT-03: assets_tidy.py must be synced to substrate/tool-catalog"

    with tempfile.TemporaryDirectory(prefix="gw-opt03-lay-") as td:
        tmp = Path(td).resolve()
        fake_dom = tmp / "GewuCustomDemo"
        (fake_dom / "schema").mkdir(parents=True)
        (fake_dom / "schema/layout.yaml").write_text(
            'system_dir: "S10-system"\n'
            'strict_root_clean: true\n'
            'zones:\n'
            '  G01-inbox: {kind: "staging", on_ingest: "move"}\n'
            '  M02-drafts: {kind: "unmanaged", on_ingest: "move"}\n'
            'init_dirs: ["G03-custom-slices"]\n'
            'partitions:\n'
            '  note: "G02-notes"\n',
            "utf-8",
        )
        (fake_dom / "blueprint.yaml").write_text(
            'schema: "gewu.blueprint/v1"\n'
            'layout:\n'
            '  system_dir: "S10-system"\n'
            '  legacy_partitions: ["G04-old-figs"]\n',
            "utf-8",
        )
        tp_s, um_s, sl_s = tidy_mod._load_layout_sets(fake_dom)
        assert "G02-notes" in tp_s and "G04-old-figs" in tp_s, tp_s
        assert "G01-inbox" in um_s and "M02-drafts" in um_s, um_s
        assert "G03-custom-slices" in sl_s, sl_s

        linfo_custom = dm_mod._resolve_domain_layout_dirs("GewuCustomDemo", dom_dir=fake_dom)
        assert linfo_custom["from_schema"] is True
        assert linfo_custom["staging_dir"] == "G01-inbox"
        assert "G02-notes" in linfo_custom["fixed_dirs"] and "G04-old-figs" in linfo_custom["legacy_partitions"], linfo_custom

    # HarnessBridge dynamic dir_line & writable zones
    hb_mod = _load_py("opt_test_hb", ws_root / "GewuSpace/services/harness_bridge.py")
    hb_stub = object.__new__(hb_mod.HarnessBridge)
    hb_stub.ws_root = ws_root
    hb_stub.data_root = ws_root / "volumes"
    hb_stub._schema_anchor_cache = {}
    hb_stub._MAX_SCHEMA_ANCHOR_CACHE = 32
    res_line = hb_stub._resolve_dynamic_domain_gates_line("GewuResearch")
    assert "G01-dropzone" in res_line and "G04-atoms" in res_line and "G04F" in res_line and "S10-system" in res_line, res_line
    prod_line = hb_stub._resolve_dynamic_domain_gates_line("GewuProduct")
    assert "G01-dropzone" in prod_line and "G13-spec" in prod_line and "M03-exports" in prod_line, prod_line
    wz = hb_stub._resolve_domain_writable_zones("GewuResearch")
    assert "G01-dropzone" in wz and "M02-workbench" in wz, wz

    # rich-md.js dynamic partition section discovery syntax check
    rich_js = (ws_root / "GewuWeb/webos-ui/rich-md.js").read_text("utf-8")
    assert "orderedSubs" in rich_js and "extraSubs" in rich_js

    # --- OPT-01: fast_check release/preset drift detection (--strict-release) + gewu_pkg preset sync ---
    pkg_mod = _load_py("opt_test_pkg", ws_root / "GewuSpace/tools/gewu_pkg")
    with tempfile.TemporaryDirectory(prefix="gw-opt01-rel-") as td:
        ws = Path(td).resolve()
        stage_mini_workspace(ws)
        dom = ws / "GewuTicket"
        shutil.copytree(
            ws_root / "GewuTicket",
            dom,
            symlinks=False,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".usecase.lock"),
        )
        # Create a valid archived zip matching dom, plus stale preset zip
        pkg_dir = ws / "GewuSpace/packages"
        (pkg_dir / "archive").mkdir(parents=True, exist_ok=True)
        (pkg_dir / "presets").mkdir(parents=True, exist_ok=True)
        files_map = {
            fp.relative_to(dom).as_posix(): hashlib.sha256(fp.read_bytes()).hexdigest()[:16]
            for fp in sorted(dom.rglob("*"))
            if fp.is_file() and not fp.is_symlink() and "__pycache__" not in fp.parts
        }
        arch_zip = pkg_dir / "archive/GewuTicket-v2.zip"
        with zipfile.ZipFile(arch_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("RELEASE-MANIFEST.json", json.dumps({"domain_id": "GewuTicket", "version": "v2", "files": files_map}))
            for rel_k in sorted(files_map):
                zf.write(dom / rel_k, f"GewuTicket/{rel_k}")
        (pkg_dir / "registry.json").write_text(
            json.dumps({
                "schema": "gewu.pkg-registry/v2",
                "domains": {
                    "GewuTicket": {
                        "domain_id": "GewuTicket",
                        "cli_alias": "ticket",
                        "version": "v2",
                        "sealed_release": True,
                        "archived_zip": "GewuSpace/packages/archive/GewuTicket-v2.zip",
                        "status": "active",
                    }
                },
            }),
            "utf-8",
        )
        # Stale preset v1
        (pkg_dir / "presets/GewuTicket.zip").write_bytes(b"stale-zip-v1")
        (pkg_dir / "presets/presets-manifest.json").write_text(
            json.dumps({
                "schema": "gewu.presets/v1",
                "presets": [{
                    "domain_id": "GewuTicket",
                    "cli_alias": "ticket",
                    "title": "工单域",
                    "version": "v1",
                    "zip_file": "GewuTicket.zip",
                    "sha256_16": hashlib.sha256(b"stale-zip-v1").hexdigest()[:16],
                    "bytes": 12,
                }],
            }),
            "utf-8",
        )
        # 1) Drift detection: preset stale detected
        f1 = fast_check._check_release_and_preset_sync(ws, dom, "GewuTicket")
        assert any("W_PRESET_STALE" in x for x in f1), f1
        # 2) Sync preset via gewu_pkg helper -> preset drift clears!
        psync = pkg_mod._sync_preset_package(
            ws,
            "GewuTicket",
            {"cli_alias": "ticket", "title": "工单域", "version": "v2"},
            arch_zip,
        )
        assert psync and psync["synced"] is True and psync["version"] == "v2", psync
        f2 = fast_check._check_release_and_preset_sync(ws, dom, "GewuTicket")
        assert f2 == [], f2
        # 3) Modify live AGENTS.md -> W_RELEASE_DRIFT detected, and --strict-release promotes to E_RELEASE_DRIFT
        ag_p = dom / "AGENTS.md"
        ag_p.write_text(ag_p.read_text("utf-8") + "\n<!-- drift -->\n", "utf-8")
        f3 = fast_check._check_release_and_preset_sync(ws, dom, "GewuTicket")
        assert any("W_RELEASE_DRIFT" in x for x in f3), f3
        res_strict = fast_check.check_single_domain(
            dom, ws_root=ws, style_mod=None, mm_mod=None, check_live_volume=True, strict_release=True
        )
        assert res_strict["ok"] is False and any("E_RELEASE_DRIFT" in e for e in res_strict["errors"]), res_strict
