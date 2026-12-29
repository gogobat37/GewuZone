#!/usr/bin/env python3
"""SYS-d7abaa95: Control-plane security hardening & approval contract compatibility regression tests."""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
from typing import Any, Callable, Dict, List, Mapping, Tuple


def _load_mod(tag: str, path: Path) -> Any:
    sp = importlib.util.spec_from_file_location(tag, str(path))
    assert sp is not None and sp.loader is not None, f"Cannot load {path}"
    mod = importlib.util.module_from_spec(sp)
    sys.modules[tag] = mod
    sp.loader.exec_module(mod)
    return mod


def _run_gw_with_stdin(
    ws: Path,
    args: List[str],
    *,
    stdin_text: str = "",
    extra_env: Mapping[str, str] | None = None,
) -> Tuple[int, Dict[str, Any]]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("GEWU_", "PYTHONPATH", "PYTHONHOME", "DYLD_", "LD_"))
    }
    env["GEWU_WORKSPACE_ROOT"] = str(ws)
    if extra_env:
        env.update({str(k): str(v) for k, v in extra_env.items()})
    proc = subprocess.run(
        [sys.executable, "-I", "-X", "utf8", "-B", str(ws / "gewu"), *args],
        cwd=str(ws),
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=60,
        check=False,
    )
    raw = (proc.stdout or proc.stderr or "").strip()
    assert "{" in raw, f"Expected JSON from {args}, got stdout={proc.stdout!r} stderr={proc.stderr!r}"
    return proc.returncode, json.loads(raw[raw.index("{"):])


def run_control_plane_hardening_suite(
    workspace_root: Path,
    forge_root: Path,
    stage_mini_workspace_fn: Callable[[Path], None],
    run_gateway_fn: Callable[[Path, List[str]], Tuple[int, Dict[str, Any]]],
) -> None:
    spec_m = _load_mod("cp_test_spec", workspace_root / "GewuSpace/tools/_dispatch_spec.py")
    id_m = _load_mod("cp_test_id", workspace_root / "GewuSpace/tools/agent_identity.py")
    mcp_m = _load_mod("cp_test_mcp", workspace_root / "GewuSpace/services/gewu_mcp.py")
    dm_daemon_m = _load_mod("cp_test_daemon", workspace_root / "GewuSpace/services/gewu_daemon.py")
    web_m = _load_mod("cp_test_web", workspace_root / "GewuWeb/gewu_web.py")
    wa_m = _load_mod("cp_test_wa", workspace_root / "GewuWeb/web_approvals.py")
    wvh_m = _load_mod("cp_test_wvh", workspace_root / "GewuWeb/web_volumes_helpers.py")
    dm_m = _load_mod("cp_test_dm", workspace_root / "GewuWeb/domain_manager.py")

    # 1. _dispatch_spec: --force extracted cleanly for delete-scope guard
    fl_del, _ = spec_m.extract_cli_flags(["--mode", "delete-scope", "--scope", "WS-1", "--force"])
    assert fl_del.get("force") is True and fl_del.get("mode") == "delete-scope", fl_del

    with tempfile.TemporaryDirectory(prefix="gw-cp-harden-") as td:
        ws = Path(td).resolve()
        stage_mini_workspace_fn(ws)
        shutil.copytree(
            workspace_root / "GewuTicket",
            ws / "GewuTicket",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        shutil.rmtree(ws / "GewuTicket/runtime/kernel")
        shutil.copytree(
            forge_root / "substrate/kernel",
            ws / "GewuTicket/runtime/kernel",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        mf_p = ws / "GewuTicket/runtime/substrate-manifest.json"
        mf_d = json.loads(mf_p.read_text("utf-8"))
        mf_d["files"] = {
            f"kernel/{p.name}": hashlib.sha256(p.read_bytes()).hexdigest()[:16]
            for p in sorted((ws / "GewuTicket/runtime/kernel").glob("*.py"))
        }
        mf_p.write_text(json.dumps(mf_d, ensure_ascii=False, indent=2) + "\n", "utf-8")
        assert run_gateway_fn(ws, ["space", "sync-catalog"])[0] == 0

        # Seed one ticket scope WS-0001
        rc_seed, pl_seed = run_gateway_fn(
            ws,
            [
                "ticket",
                "put",
                "--scope",
                "WS-0001",
                "--type",
                "msg_ticket",
                "--set",
                "title=控制面安全测试种子",
                "--body",
                "## 背景\n\n控制面安全测试种子。\n",
            ],
        )
        assert rc_seed == 0, pl_seed

        # 2. agent_identity: human_only & acl_mode=isolate block freeze/shadow-apply/delete-scope --force & --by NonReservedName spoofing
        gov_p = ws / "GewuSpace/policies/governance.yaml"
        orig_gov = gov_p.read_text("utf-8")
        try:
            gov_p.write_text(
                'schema: "gewu.governance/v1"\nidentity_mode: "human_only"\nrequire_badge: false\nacl_mode: "isolate"\n\n'
                "anti_exfiltration:\n  max_cards_per_query: 15\n  max_lines_per_window: 250\n  max_egress_bytes_per_min: 262144\n",
                "utf-8",
            )
            for bad_cmd, bad_args in (
                ("gate", ["--scope", "WS-0001", "--id", "G1", "--mode", "human-signoff", "--by", "Alice"]),
                ("gate", ["--scope", "WS-0001", "--id", "G1", "--mode", "freeze"]),
                ("ops", ["--mode", "shadow-apply"]),
                ("ops", ["--mode", "delete-scope", "--scope", "WS-0001", "--force"]),
                ("publish", ["--scope", "WS-0001"]),
            ):
                dec_ho = id_m.inspect_domain_dispatch(
                    ws,
                    {"GEWU_WORKSPACE_ROOT": str(ws)},
                    ws / "GewuTicket",
                    bad_cmd,
                    bad_args,
                )
                assert dec_ho["allow"] is False, (bad_cmd, bad_args, dec_ho)

            # Switch to auto + acl_mode=isolate: checked-in main Agent cannot spoof --by Alice on human-signoff,
            # while reviewer on reset-review still yields E_ACL_REVIEWER_READONLY
            gov_p.write_text(
                'schema: "gewu.governance/v1"\nidentity_mode: "auto"\nrequire_badge: true\nacl_mode: "isolate"\n\n'
                "anti_exfiltration:\n  max_cards_per_query: 15\n  max_lines_per_window: 250\n  max_egress_bytes_per_min: 262144\n",
                "utf-8",
            )
            rc_cm, pl_cm = id_m.dispatch_cli(
                ws,
                "checkin",
                ["--client", "codex", "--role", "main", "--scope", "WS-ACL-1"],
                {"GEWU_SESSION_ID": "cp-s-main"},
            )
            assert rc_cm == 0, pl_cm
            dec_spoof = id_m.inspect_domain_dispatch(
                ws,
                {
                    "GEWU_WORKSPACE_ROOT": str(ws),
                    "GEWU_SESSION_ID": "cp-s-main",
                    "GEWU_ACTOR": pl_cm["actor"],
                    "GEWU_BADGE": pl_cm["badge_token"],
                },
                ws / "GewuTicket",
                "gate",
                ["--scope", "WS-ACL-1", "--id", "G1", "--mode", "human-signoff", "--by", "Alice"],
            )
            assert dec_spoof["allow"] is False and dec_spoof["block_code"] == "E_ACTOR_SPOOF_BLOCKED", dec_spoof

            rc_cr, pl_cr = id_m.dispatch_cli(
                ws,
                "checkin",
                ["--client", "claude-code", "--role", "reviewer", "--scope", "WS-ACL-2"],
                {"GEWU_SESSION_ID": "cp-s-rev"},
            )
            assert rc_cr == 0, pl_cr
            dec_rev = id_m.inspect_domain_dispatch(
                ws,
                {
                    "GEWU_WORKSPACE_ROOT": str(ws),
                    "GEWU_SESSION_ID": "cp-s-rev",
                    "GEWU_ACTOR": pl_cr["actor"],
                    "GEWU_BADGE": pl_cr["badge_token"],
                },
                ws / "GewuTicket",
                "gate",
                ["--scope", "WS-ACL-2", "--id", "G1", "--mode", "reset-review"],
            )
            assert dec_rev["allow"] is False and dec_rev["block_code"] == "E_ACL_REVIEWER_READONLY", dec_rev
        finally:
            gov_p.write_text(orig_gov, "utf-8")

        # 3. gewu_mcp: gewu_gate excludes human-signoff/freeze; rejects reserved human actor/by even unbound; blocks pre_review_status & ops
        st_unbound = mcp_m.build_mcp_state(ws, {"GEWU_WORKSPACE_ROOT": str(ws)}, scoped_domain="GewuTicket")
        tmap = {t["name"]: t for t in st_unbound["tools"]}
        assert tmap["gewu_gate"]["inputSchema"]["properties"]["mode"]["enum"] == [
            "check",
            "review-pack",
            "record-review",
        ], tmap["gewu_gate"]

        def _mcp_call(tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
            req_b = (
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": tool_name, "arguments": arguments},
                    }
                ).encode("utf-8")
                + b"\n"
            )
            out_b = io.BytesIO()
            assert mcp_m.serve_stdio(st_unbound, io.BytesIO(req_b), out_b) == 0
            resp = json.loads(out_b.getvalue().decode("utf-8").strip())
            res_obj = resp["result"]
            inner = json.loads(res_obj["content"][0]["text"])
            return {"isError": bool(res_obj.get("isError")), "payload": inner}

        for m_bad in ("human-signoff", "freeze", "reset-review", "mandate"):
            r_g = _mcp_call("gewu_gate", {"scope": "WS-0001", "gate": "G1", "mode": m_bad})
            assert r_g["isError"] is True and r_g["payload"].get("error_code") == "E_HUMAN_SIGNOFF_REQUIRED", (m_bad, r_g)

        for op_bad in ("shadow-apply", "delete-scope"):
            r_op = _mcp_call("gewu_ops", {"mode": op_bad, "scope": "WS-0001"})
            assert r_op["isError"] is True and r_op["payload"].get("error_code") == "E_HUMAN_SIGNOFF_REQUIRED", (op_bad, r_op)

        r_pre = _mcp_call(
            "gewu_put",
            {
                "scope": "WS-0001",
                "type": "sys_ticket",
                "fields": {"title": "越权自批", "pre_review_status": "approved"},
            },
        )
        assert r_pre["isError"] is True and r_pre["payload"].get("error_code") == "E_HUMAN_SIGNOFF_REQUIRED", r_pre

        for spoof_args in (
            {"scope": "WS-0001", "type": "msg_ticket", "actor": "User", "fields": {"title": "伪造User"}},
            {"scope": "WS-0001", "type": "msg_ticket", "by": "Admin", "fields": {"title": "伪造Admin"}},
        ):
            r_sp = _mcp_call("gewu_put", spoof_args)
            assert r_sp["isError"] is True and r_sp["payload"].get("error_code") == "E_ACTOR_SPOOF_BLOCKED", r_sp

        # 4. gewud (GewuDaemonEngine & VolumeSealGuard): high-risk RPC block, env isolation, exclusive seal lock & egress sliding window
        eng = dm_daemon_m.GewuDaemonEngine(
            ws,
            ws / "volumes",
            ws / ".runtime",
            ws / "volumes/.gewu",
        )
        os.environ["GEWU_CP_HOST_POLLUTE_PROBE"] = "should_not_leak"
        try:
            assert "GEWU_CP_HOST_POLLUTE_PROBE" not in eng._base_env
        finally:
            os.environ.pop("GEWU_CP_HOST_POLLUTE_PROBE", None)

        rpc_blocked_cases: List[Tuple[List[str], Dict[str, str]]] = [
            (["--compact", "ticket", "gate", "--scope", "WS-0001", "--id", "G1", "--mode=human-signoff"], {}),
            (["ticket", "gate", "--scope", "WS-0001", "--id", "G1", "--mode", "freeze"], {}),
            (["ticket", "gate", "--scope", "WS-0001", "--id", "G1", "--mode", "reset-review"], {}),
            (["ticket", "--ops", "--mode", "shadow-apply"], {}),
            (["ticket", "ops", "--mode", "delete-scope", "--scope", "WS-0001", "--force"], {}),
            (["--compact", "space", "governance"], {}),
            (["pkg", "offline", "GewuTicket"], {}),
            (["volumes", "set", "alt-vol"], {}),
            (["admin", "init"], {}),
            (["acl", "mode", "--set", "off"], {}),
            (["ticket", "put", "--scope", "WS-0001", "--by=Admin"], {}),
            (["ticket", "query", "--scope", "WS-0001"], {"GEWU_ACTOR": "User"}),
            (["ticket", "put", "--scope", "WS-0001", "--set", "pre_review_status=approved"], {}),
            (["ticket", "query", "--admin-override"], {}),
        ]
        for b_argv, b_env in rpc_blocked_cases:
            res_rpc = eng.execute_cli(b_argv, extra_env=b_env)
            pl_rpc = json.loads(res_rpc["stdout"])
            assert res_rpc["exit_code"] == 2 and pl_rpc.get("error_code") == "E_HUMAN_SIGNOFF_REQUIRED", (
                b_argv,
                b_env,
                res_rpc,
            )
            assert isinstance(pl_rpc.get("escalation_card"), dict), pl_rpc

        mcp_spoof_env = eng.execute_mcp(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            extra_env={"GEWU_ACTOR": "SuperAdmin"},
        )
        sc_spoof = ((mcp_spoof_env.get("response") or {}).get("result") or {}).get("structuredContent") or {}
        assert mcp_spoof_env.get("ok") is False and sc_spoof.get("error_code") == "E_ACTOR_SPOOF_BLOCKED", mcp_spoof_env

        # Concurrent VolumeSealGuard write_transaction vs unlock/seal serialization
        seal_errs: List[str] = []

        def _worker_seal_tx(idx: int) -> None:
            try:
                for _ in range(4):
                    with eng.seal_guard.write_transaction("GewuTicket"):
                        p_probe = ws / "volumes/GewuTicket-data/WS-0001/90-system/state"
                        assert p_probe.is_dir()
                    with eng.seal_guard.domain_exclusive_lock("GewuTicket"):
                        eng.seal_guard.unseal_domain_for_write("GewuTicket")
                        eng.seal_guard.apply_seal("GewuTicket")
            except Exception as exc:  # noqa: BLE001
                seal_errs.append(f"t{idx}:{exc}")

        threads = [threading.Thread(target=_worker_seal_tx, args=(i,)) for i in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15)
        assert not seal_errs, seal_errs

        # 60s sliding-window anti_exfiltration.max_egress_bytes_per_min enforcement
        try:
            gov_p.write_text(
                'schema: "gewu.governance/v1"\nidentity_mode: "auto"\nrequire_badge: false\nacl_mode: "off"\n\n'
                "anti_exfiltration:\n  max_cards_per_query: 15\n  max_lines_per_window: 250\n  max_egress_bytes_per_min: 1800\n",
                "utf-8",
            )
            r_q1 = eng.execute_cli(["ticket", "query", "--scope", "WS-0001"])
            if r_q1["exit_code"] == 0:
                r_q2 = eng.execute_cli(["ticket", "query", "--scope", "WS-0001"])
                if r_q2["exit_code"] == 0:
                    r_q2 = eng.execute_cli(["ticket", "query", "--scope", "WS-0001"])
                pl_q2 = json.loads(r_q2["stdout"])
                assert r_q2["exit_code"] == 2 and pl_q2.get("error_code") == "E_ANTI_EXFIL_RATE_EXCEEDED", (r_q2, pl_q2)
            else:
                pl_q1 = json.loads(r_q1["stdout"])
                assert pl_q1.get("error_code") == "E_ANTI_EXFIL_RATE_EXCEEDED", (r_q1, pl_q1)
            r_m2 = eng.execute_mcp(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "gewu_query", "arguments": {"scope": "WS-0001"}},
                },
                scoped_domain="GewuTicket",
            )
            sc_m2 = ((r_m2.get("response") or {}).get("result") or {}).get("structuredContent") or {}
            assert r_m2.get("ok") is False and sc_m2.get("error_code") == "E_ANTI_EXFIL_RATE_EXCEEDED", r_m2
        finally:
            gov_p.write_text(orig_gov, "utf-8")
            with eng._egress_lock:
                eng._egress_windows.clear()

        # 5. GewuWeb: /api/harness/exec real admin token verification, Overlay signoff auth & pending discovery,
        # microkernel gates.json `records` compatibility, zero-seal-break review sidecar, and strict_root_clean adherence
        rc_ai, pl_ai = _run_gw_with_stdin(
            ws,
            ["admin", "init", "--passphrase-stdin"],
            stdin_text="TestPassphrase#2026!\n",
        )
        assert rc_ai == 0, pl_ai
        rc_ae, pl_ae = _run_gw_with_stdin(
            ws,
            ["admin", "elevate", "--passphrase-stdin"],
            stdin_text="TestPassphrase#2026!\n",
        )
        assert rc_ae == 0, pl_ae
        real_admin_tok = str(pl_ae.get("admin_token") or (pl_ae.get("data") or {}).get("admin_token") or "").strip()
        assert real_admin_tok.startswith("gwa_"), pl_ae

        env_web = {
            "GEWU_WORKSPACE_ROOT": str(ws),
            "GEWU_VOLUMES_ROOT": str(ws / "volumes"),
            "GEWU_DATA_ROOT": str(ws / "volumes"),
            "GEWU_OVERLAY_ROOT": str(ws / "volumes/.gewu"),
            "GEWU_RUNTIME_ROOT": str(ws / ".runtime"),
            "GEWU_DISABLE_PEER_SERVER": "1",
        }
        srv = web_m.ApprovalConsoleServer(ws, env_web, port=18765, desktop_ui=True, bind_and_activate=False)
        sid_c, csrf_tok = srv.exchange_startup_session()
        base_hdrs = {
            "Host": f"127.0.0.1:18765",
            "Origin": f"http://127.0.0.1:18765",
            "Cookie": f"gewu_web_sid={sid_c}",
            "X-Gewu-CSRF": csrf_tok,
            "Content-Type": "application/json",
        }

        # 5a. Forged X-Gewu-Admin-Token MUST be rejected with 403 on privileged /api/harness/exec commands
        forged_hdrs = {**base_hdrs, "X-Gewu-Admin-Token": "gwa_forged_fake_token_999999"}
        for priv_argv in (
            ["space", "governance"],
            ["acl", "mode", "--set", "off"],
            ["--compact", "ticket", "gate", "--scope", "WS-0001", "--id", "G1", "--mode=human-signoff"],
            ["ticket", "put", "--scope", "WS-0001", "--by=Admin"],
            ["ticket", "ops", "--mode", "shadow-apply"],
        ):
            st_f, _, body_f = web_m.dispatch_raw_http(
                srv,
                "POST",
                "/api/harness/exec",
                headers=forged_hdrs,
                body=json.dumps({"command": " ".join(priv_argv)}).encode("utf-8"),
            )
            obj_f = json.loads(body_f.decode("utf-8"))
            assert st_f == 403 and obj_f.get("error_code") in (
                "E_PRIVILEGED_CMD_BLOCKED",
                "E_USER_IMPERSONATION_BLOCKED",
            ), (priv_argv, st_f, obj_f)

        # Verified real admin token succeeds on privileged read/status command
        real_hdrs = {**base_hdrs, "X-Gewu-Admin-Token": real_admin_tok}
        st_ok, _, body_ok = web_m.dispatch_raw_http(
            srv,
            "POST",
            "/api/harness/exec",
            headers=real_hdrs,
            body=json.dumps({"command": "space governance"}).encode("utf-8"),
        )
        assert st_ok == 200 and json.loads(body_ok.decode("utf-8")).get("ok") is True, (st_ok, body_ok)

        # 5b. Create Overlay declarative domain with human_signoff_required gate & verify auth + pending discovery
        ov_root = ws / "volumes/.gewu"
        ov_res = dm_m.create_overlay_domain(
            ws,
            ov_root,
            ws / "volumes",
            {
                "domain_id": "GewuDemoFlow",
                "cli_alias": "demoflow",
                "title": "测试审批覆盖域",
                "template": "linear_mainline",
            },
            env=env_web,
        )
        assert ov_res.get("ok") is True, ov_res

        # Populate cards in Overlay scope OV-01 so G01 & G02 pass and G03 enters AWAITING_HUMAN_SIGNOFF
        ov_scope_dir = ws / "volumes/GewuDemoFlow-data/OV-01"
        for sub_d, cid_o, ot_o, st_o, tt_o in (
            ("10-sources", "SRC-0001", "source", "active", "素材1"),
            ("20-analysis", "ANA-0001", "analysis", "confirmed", "分析1"),
            ("30-deliverables", "DLV-0001", "deliverable", "in_review", "交付1"),
        ):
            p_o = ov_scope_dir / sub_d / f"{cid_o}.md"
            p_o.parent.mkdir(parents=True, exist_ok=True)
            p_o.write_text(
                f'---\nid: "{cid_o}"\nobject_type: "{ot_o}"\nstatus: "{st_o}"\ntitle: "{tt_o}"\n---\n\n正文。\n',
                "utf-8",
            )

        # Pending approvals collector discovers Overlay G03 awaiting human signoff
        pend_ov = wa_m.collect_pending_approvals(ws, env_web, domain_filter="demoflow")
        ov_gates = [g for g in pend_ov["pending_gates"] if g["domain"] == "GewuDemoFlow" and g["gate"] == "G03"]
        assert len(ov_gates) == 1 and ov_gates[0]["status"] == "AWAITING_HUMAN_SIGNOFF", pend_ov
        ov_digest = ov_gates[0]["pack_digest"]
        assert len(ov_digest) == 16, ov_gates[0]

        # Unauthenticated / non-admin Overlay human-signoff is blocked because admin.json is initialized!
        rc_ov_blk, pl_ov_blk = dm_m.run_overlay_kernel_cmd(
            ws,
            ov_root,
            ws / "volumes",
            "demoflow",
            ["gate", "--scope", "OV-01", "--id", "G03", "--mode", "human-signoff", "--expected-sha", ov_digest],
            env=env_web,
        )
        assert rc_ov_blk == 2 and pl_ov_blk.get("error_code") == "E_ADMIN_AUTH_REQUIRED", pl_ov_blk

        # Wrong expected-sha with valid admin token is blocked by optimistic lock
        rc_ov_sha, pl_ov_sha = dm_m.run_overlay_kernel_cmd(
            ws,
            ov_root,
            ws / "volumes",
            "demoflow",
            ["gate", "--scope", "OV-01", "--id", "G03", "--mode", "human-signoff", "--expected-sha", "0000000000000000"],
            env={**env_web, "GEWU_ADMIN_TOKEN": real_admin_tok},
        )
        assert rc_ov_sha == 2 and pl_ov_sha.get("error_code") in ("E_EXPECTED_SHA_MISMATCH", "E_OPTIMISTIC_LOCK_CONFLICT"), pl_ov_sha

        # Web /api/signoff-gate with verified X-Gewu-Admin-Token signs off Overlay gate cleanly
        st_sg, _, body_sg = web_m.dispatch_raw_http(
            srv,
            "POST",
            "/api/signoff-gate",
            headers=real_hdrs,
            body=json.dumps(
                {
                    "domain": "demoflow",
                    "scope": "OV-01",
                    "gate": "G03",
                    "expected_sha": ov_digest,
                    "note": "Approved Overlay G03",
                }
            ).encode("utf-8"),
        )
        obj_sg = json.loads(body_sg.decode("utf-8"))
        assert st_sg == 200 and obj_sg.get("ok") is True, (st_sg, obj_sg)

        # 5c. Microkernel `gates.json` `records["G8::SPEC-0001"]` compatibility in collect_pending_approvals
        fake_prod = ws / "GewuMockProd"
        (fake_prod / "schema").mkdir(parents=True, exist_ok=True)
        (fake_prod / "DOMAIN.md").write_text(
            '---\ndomain_id: "GewuMockProd"\ncli_alias: "mockprod"\nscope_mode: "scoped_instance"\n---\n# MockProd\n',
            "utf-8",
        )
        (fake_prod / "schema/layout.yaml").write_text('system_dir: "S10-system"\nstrict_root_clean: false\n', "utf-8")
        (fake_prod / "schema/gates.yaml").write_text(
            'gates:\n  - id: "G8"\n    human_signoff_required: true\n',
            "utf-8",
        )
        mp_state = ws / "volumes/GewuMockProd-data/TASK-01/S10-system/state"
        mp_state.mkdir(parents=True, exist_ok=True)
        (mp_state / "gates.json").write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "records": {
                        "G8::SPEC-0001": {
                            "gate_id": "G8",
                            "package_id": "SPEC-0001",
                            "review_status": "PASS",
                            "human_signoff": False,
                            "reviewed_pack_digest": "deadbeefcafe1234",
                        }
                    },
                },
                ensure_ascii=False,
            ),
            "utf-8",
        )
        pend_mp = wa_m.collect_pending_approvals(ws, env_web, domain_filter="mockprod")
        assert len(pend_mp["pending_gates"]) == 1, pend_mp
        g_mp = pend_mp["pending_gates"][0]
        assert (
            g_mp["gate"] == "G8"
            and g_mp.get("package") == "SPEC-0001"
            and g_mp["pack_digest"] == "deadbeefcafe1234"
            and g_mp["status"] == "AWAITING_HUMAN_SIGNOFF"
        ), g_mp

        # 5d. Zero-seal-break review stamping on 0444 controlled card + UTF-8 BOM stripping on writable draft
        from urllib.parse import quote as _urlquote

        ticket_scope_dir = ws / "volumes/GewuTicket-data/WS-0001"
        sealed_cards = list((ticket_scope_dir / "MSG/active").glob("MSG-*.md"))
        assert sealed_cards, "Expected seeded MSG card"
        sealed_card = sealed_cards[0]
        os.chmod(sealed_card, 0o444)
        before_bytes = sealed_card.read_bytes()
        before_sha = hashlib.sha256(before_bytes).hexdigest()
        rel_card = f"GewuTicket-data/WS-0001/{sealed_card.relative_to(ticket_scope_dir).as_posix()}"

        st_rv, _, body_rv = web_m.dispatch_raw_http(
            srv,
            "POST",
            "/api/deliverables/signoff",
            headers=real_hdrs,
            body=json.dumps(
                {
                    "domain": "GewuTicket",
                    "scope": "WS-0001",
                    "rel_path": rel_card,
                    "reviewer": "HumanReviewer",
                }
            ).encode("utf-8"),
        )
        obj_rv = json.loads(body_rv.decode("utf-8"))
        assert st_rv == 200 and obj_rv.get("ok") is True, (st_rv, obj_rv)
        after_bytes = sealed_card.read_bytes()
        assert after_bytes == before_bytes and hashlib.sha256(after_bytes).hexdigest() == before_sha
        assert stat.S_IMODE(sealed_card.stat().st_mode) == 0o444

        st_rb, _, body_rb = web_m.dispatch_raw_http(
            srv,
            "GET",
            f"/api/cards/read?path={_urlquote(rel_card, safe='/')}",
            headers=real_hdrs,
        )
        read_back = json.loads(body_rb.decode("utf-8"))
        assert st_rb == 200 and read_back.get("review_by") == "HumanReviewer" and read_back.get("reviewed_at"), (st_rb, read_back)

        # Writable unmanaged draft with UTF-8 BOM must not corrupt frontmatter
        draft_p = ws / "volumes/GewuDemoFlow-data/OV-01/00-dropzone/draft.md"
        draft_p.parent.mkdir(parents=True, exist_ok=True)
        draft_p.write_bytes("\ufeff---\ntitle: \"BOM草稿\"\n---\n\n正文内容。\n".encode("utf-8"))
        st_bom, _, body_bom = web_m.dispatch_raw_http(
            srv,
            "POST",
            "/api/deliverables/signoff",
            headers=real_hdrs,
            body=json.dumps(
                {
                    "domain": "GewuDemoFlow",
                    "scope": "OV-01",
                    "rel_path": "GewuDemoFlow-data/OV-01/00-dropzone/draft.md",
                    "reviewer": "HumanEditor",
                }
            ).encode("utf-8"),
        )
        obj_bom = json.loads(body_bom.decode("utf-8"))
        assert st_bom == 200 and obj_bom.get("ok") is True, (st_bom, obj_bom)
        draft_txt = draft_p.read_text("utf-8")
        assert draft_txt.startswith("---\n") and "\ufeff" not in draft_txt and 'review_by: "HumanEditor"' in draft_txt, draft_txt

        # 5e. strict_root_clean=True (GewuTicket) keeps MANIFEST inside 90-system/state/ without root or 60-workbench pollution
        mf_ticket_p = dm_m.resolve_task_manifest_path(ticket_scope_dir, "GewuTicket", "WS-0001", strict_root_clean=True)
        assert mf_ticket_p == ticket_scope_dir / "90-system/state/MANIFEST-GewuTicket-WS-0001.md", mf_ticket_p
        assert mf_ticket_p.is_file(), mf_ticket_p
        assert not (ticket_scope_dir / "60-workbench").exists()
        assert not (ticket_scope_dir / "MANIFEST-GewuTicket-WS-0001.md").exists()
