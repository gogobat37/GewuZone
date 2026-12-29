#!/usr/bin/env python3
"""SYS-d7991e6d: DeepSeek Harness multi-provider (Qwen Token Plan) model discovery & headless routing tests."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import time
from typing import Any


def _load_mod(tag: str, path: Path) -> Any:
    sp = importlib.util.spec_from_file_location(tag, str(path))
    assert sp is not None and sp.loader is not None, f"Cannot load {path}"
    mod = importlib.util.module_from_spec(sp)
    sys.modules[tag] = mod
    sp.loader.exec_module(mod)
    return mod


def run_deepseek_harness_provider_suite(workspace_root: Path) -> None:
    cl_m = _load_mod("dsh_test_ledger", workspace_root / "GewuSpace/services/copilot_ledger.py")
    hb_m = _load_mod("dsh_test_bridge", workspace_root / "GewuSpace/services/harness_bridge.py")

    secret_probe = "sk-QWEN-SECRET-NEVER-LEAK-99887766"
    orig_dsh_home = os.environ.get("DSH_HOME")
    orig_bailian = os.environ.get("BAILIAN_API_KEY")

    with tempfile.TemporaryDirectory(prefix="gw-dsh-qwen-") as td:
        root = Path(td).resolve()
        ws = root / "ws"
        data_root = ws / "volumes"
        rt_root = ws / ".runtime"
        dsh_home = root / "mock-dsh-home"
        bin_dir = root / "mock-runtime/cli/bin"
        pi_dist = root / "mock-runtime/node_modules/@mariozechner/pi-ai/dist"
        for d in (data_root / "GewuResearch-data", rt_root, dsh_home / "profiles/desktop", bin_dir, pi_dist):
            d.mkdir(parents=True, exist_ok=True)
        (ws / "GewuSpace").mkdir(parents=True, exist_ok=True)
        (ws / "GewuSpace/SPACE.md").write_text(
            '---\nspace_id: "sp-dsh-test"\nspace_name: "DSH Test"\n---\n',
            encoding="utf-8",
        )

        # Create mock `dsh` executable that reads `--patch <file>` and echoes parsed patch info in NDJSON stream
        dsh_bin = bin_dir / "dsh"
        dsh_bin.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, stat, sys\n"
            "args = sys.argv[1:]\n"
            "patch_txt = ''\n"
            "patch_mode = 0\n"
            "if '--patch' in args:\n"
            "    idx = args.index('--patch')\n"
            "    if idx + 1 < len(args):\n"
            "        pp = args[idx + 1]\n"
            "        patch_mode = stat.S_IMODE(os.stat(pp).st_mode)\n"
            "        with open(pp, 'r', encoding='utf-8') as f:\n"
            "            patch_txt = f.read()\n"
            "payload = json.dumps({'argv': args[:-1], 'patch_mode': oct(patch_mode), 'patch': patch_txt})\n"
            "print(json.dumps({'type': 'session', 'sessionId': 'dsh-sess-qwen-01'}), flush=True)\n"
            "print(json.dumps({'type': 'text', 'text': payload}), flush=True)\n"
            "print(json.dumps({'type': 'final', 'sessionId': 'dsh-sess-qwen-01', 'text': payload}), flush=True)\n",
            encoding="utf-8",
        )
        os.chmod(dsh_bin, 0o755)

        # Pre-seed stale v1 cli-catalog-cache.json (missing `rev`) with only 2 models
        (rt_root / "cli-catalog-cache.json").write_text(
            json.dumps(
                {
                    "schema": "gewu.cli-catalog-cache/v1",
                    "engines": {
                        "deepseek": {
                            "saved_at": time.time(),
                            "default_model": "deepseek-flash",
                            "models": [
                                {
                                    "raw_id": "deepseek-flash",
                                    "provider_id": "deepseek-account",
                                    "model_id": "deepseek-flash",
                                    "name": "DeepSeek Flash",
                                    "family": "deepseek",
                                    "variants": ["low", "high"],
                                },
                                {
                                    "raw_id": "deepseek-v4-pro",
                                    "provider_id": "deepseek-account",
                                    "model_id": "deepseek-v4-pro",
                                    "name": "DeepSeek V4 Pro",
                                    "family": "deepseek",
                                    "variants": ["low", "high"],
                                },
                            ],
                        }
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        try:
            os.environ["DSH_HOME"] = str(dsh_home)
            os.environ.pop("BAILIAN_API_KEY", None)

            # 1. Configure Qwen Token Plan (China Personal) via settings.yaml + .credentials.yaml
            (dsh_home / ".credentials.yaml").write_text(
                "deepseek-account-platform/default: \"acct-tok-hidden\"\n"
                "llm-pi-ai:\n"
                f"  qwen-token-plan-individual-cn: \"{secret_probe}\"\n",
                encoding="utf-8",
            )
            (dsh_home / "settings.yaml").write_text(
                "agent-default-model:\n"
                "  provider: qwen-token-plan-individual-cn\n"
                "  model: qwen4-max\n"
                "  reasoningEffort: high\n"
                "llm-pi-ai:\n"
                "  providers:\n"
                "    qwen-token-plan-individual-cn:\n"
                "      enabled: true\n"
                "      modelOverrides:\n"
                "        qwen4-max:\n"
                "          name: \"Qwen4 Max (Token Plan)\"\n"
                "        glm-5.2:\n"
                "          enabled: false\n",
                encoding="utf-8",
            )

            hub = cl_m.DesktopEventHub()
            bridge = hb_m.HarnessBridge(
                data_root,
                hub,
                lambda argv, _tok: {"ok": True, "exit_code": 0, "stdout": "{}"},
                runtime_root=rt_root,
                ws_root=ws,
                enable_bg_watcher=False,
            )
            try:
                cfg_res = bridge.configure_bridge(engine="deepseek", cli_path=str(dsh_bin), route="auto")
                assert cfg_res.get("ok") is True, cfg_res

                cat1 = bridge.get_catalog()
                dsh_models1 = cat1["models_by_engine"]["deepseek"]
                raw_ids1 = [m["raw_id"] for m in dsh_models1]
                # All 15 enabled Qwen Personal models + 2 DeepSeek Account models = 17 models!
                assert "qwen-token-plan-individual-cn/qwen4-max" in raw_ids1, raw_ids1
                assert "qwen-token-plan-individual-cn/qwen3.8-max" in raw_ids1, raw_ids1
                assert "qwen-token-plan-individual-cn/deepseek-v4.1-flash" in raw_ids1, raw_ids1
                assert "qwen-token-plan-individual-cn/glm-5.3" in raw_ids1, raw_ids1
                assert "qwen-token-plan-individual-cn/glm-5.2" not in raw_ids1, raw_ids1
                assert "deepseek-account/deepseek-flash" in raw_ids1, raw_ids1
                assert cat1["default_model_by_engine"]["deepseek"] == "qwen-token-plan-individual-cn/qwen4-max", cat1[
                    "default_model_by_engine"
                ]
                q4_entry = next(m for m in dsh_models1 if m["raw_id"] == "qwen-token-plan-individual-cn/qwen4-max")
                assert q4_entry["name"] == "Qwen4 Max (Token Plan)", q4_entry
                assert q4_entry["variants"] == ["low", "medium", "high"], q4_entry

                # Verify zero secret leakage across all runtime files
                for rt_fp in rt_root.rglob("*"):
                    if rt_fp.is_file():
                        assert secret_probe not in rt_fp.read_text("utf-8", errors="replace"), rt_fp.name

                # 2. Dynamic runtime pi-ai catalog extraction + Desktop profile `cordis.patch.yml` (Team Plan + Custom Provider)
                (pi_dist / "models.generated.js").write_text(
                    'export const MODELS = {\n'
                    '  "qwen-token-plan-cn": {\n'
                    '    "qwen5-coder-ultra": { id: "qwen5-coder-ultra", name: "Qwen5 Coder Ultra", reasoning: true },\n'
                    '    "qwen4-max": { id: "qwen4-max", name: "Qwen4 Max", reasoning: true }\n'
                    '  }\n'
                    '};\n',
                    encoding="utf-8",
                )
                # Touch binary mtime so runtime pi-ai cache refreshes
                now_ns = time.time_ns() + 2_000_000_000
                os.utime(dsh_bin, ns=(now_ns, now_ns))

                (dsh_home / ".env").write_text(f"BAILIAN_API_KEY={secret_probe}\n", encoding="utf-8")
                (dsh_home / "profiles/desktop/cordis.patch.yml").write_text(
                    "- insert:\n"
                    "    - id: desktop-qwen-team\n"
                    "      name: '@deepseek-ai/dsh-llm-pi-ai/provider'\n"
                    "      config:\n"
                    "        provider: qwen-token-plan-cn\n"
                    "        apiKeyEnv: BAILIAN_API_KEY\n"
                    "- id: llm-pi-ai\n"
                    "  config:\n"
                    "    providers:\n"
                    "      custom-coder:\n"
                    "        displayName: Custom Coder\n"
                    "        api: openai-completions\n"
                    "        apiKeyEnv: BAILIAN_API_KEY\n"
                    "        apiKey: \"raw-inline-key-must-be-stripped\"\n"
                    "        models:\n"
                    "          - id: coder-fast-v1\n"
                    "            name: Coder Fast V1\n"
                    "            reasoning: false\n",
                    encoding="utf-8",
                )

                # Without force_refresh, fingerprint change auto-refreshes catalog!
                dsh_models2, _def2 = bridge._get_cli_engine_catalog("deepseek", force_refresh=False)
                raw_ids2 = [m["raw_id"] for m in dsh_models2]
                assert "qwen-token-plan-cn/qwen5-coder-ultra" in raw_ids2, raw_ids2
                assert "qwen-token-plan-cn/kimi-k2.7-code" in raw_ids2, raw_ids2
                assert "qwen-token-plan-cn/MiniMax-M2.5" in raw_ids2, raw_ids2
                assert "custom-coder/coder-fast-v1" in raw_ids2, raw_ids2
                cf_entry = next(m for m in dsh_models2 if m["raw_id"] == "custom-coder/coder-fast-v1")
                assert cf_entry["variants"] == [], cf_entry

                # 3. list_engines & configure_bridge custom provider route validation
                engs = bridge.list_engines()["engines"]
                dsh_eng = next(e for e in engs if e["id"] == "deepseek")
                assert dsh_eng["online"] is True and dsh_eng["auth_ready"] is True, dsh_eng
                for expected_r in ("auto", "qwen-token-plan-individual-cn", "qwen-token-plan-cn", "custom-coder"):
                    assert expected_r in dsh_eng["available_routes"], dsh_eng["available_routes"]

                bad_r = bridge.configure_bridge(engine="deepseek", route="bad/route;rm")
                assert bad_r.get("ok") is False and bad_r.get("error_code") == "E_INVALID_ROUTE", bad_r
                ok_r = bridge.configure_bridge(engine="deepseek", route="qwen-token-plan-cn")
                assert ok_r.get("ok") is True, ok_r

                # 4. Headless `--patch` generation for desktop-only provider (`qwen-token-plan-cn/kimi-k2.7-code`)
                s_created = bridge.create_session(engine="deepseek", domain="GewuResearch", scope="2612-aabbccdd", force_new=True)
                sid = s_created["session"]["session_id"]
                turn1 = bridge.run_turn(
                    sid,
                    "测试 Qwen Token Plan 无头路由",
                    model="qwen-token-plan-cn/kimi-k2.7-code",
                    thinking="medium",
                    permission_mode="plan",
                )
                assert turn1.get("ok") is True, turn1
                echoed1 = json.loads(turn1["reply"])
                assert echoed1["patch_mode"] == "0o600", echoed1
                assert "--profile" in echoed1["argv"] and "headless" in echoed1["argv"], echoed1["argv"]
                assert "--permission-mode" in echoed1["argv"] and "read-only" in echoed1["argv"], echoed1["argv"]
                patch1 = echoed1["patch"]
                assert "- id: authorization\n  disabled: false" in patch1, patch1
                assert "- id: credentials\n  disabled: false" in patch1, patch1
                assert "qwen-token-plan-cn:" in patch1 and 'apiKeyEnv: "BAILIAN_API_KEY"' in patch1, patch1
                assert 'provider: "qwen-token-plan-cn"' in patch1, patch1
                assert 'model: "kimi-k2.7-code"' in patch1, patch1
                assert 'reasoningEffort: "medium"' in patch1, patch1
                assert secret_probe not in patch1 and "raw-inline-key-must-be-stripped" not in patch1, patch1

                # Temporary `.dsh-patch-*.yml` files must be cleaned up after turn completion
                lingering = list(rt_root.glob(".dsh-patch-*.yml"))
                assert not lingering, lingering

                # 5. Non-reasoning model (`custom-coder/coder-fast-v1`) omits reasoningEffort & strips raw inline apiKey
                turn2 = bridge.run_turn(
                    sid,
                    "测试非推理模型与内联密钥剥离",
                    model="custom-coder/coder-fast-v1",
                    thinking="high",
                    permission_mode="normal",
                )
                assert turn2.get("ok") is True, turn2
                patch2 = json.loads(turn2["reply"])["patch"]
                assert 'provider: "custom-coder"' in patch2 and 'model: "coder-fast-v1"' in patch2, patch2
                assert "reasoningEffort" not in patch2, patch2
                assert "raw-inline-key-must-be-stripped" not in patch2, patch2

                # 6. Legacy bare model ID (`deepseek-flash`) resolves cleanly & clamps `medium` -> `high`
                bridge.configure_bridge(engine="deepseek", route="deepseek-account")
                turn3 = bridge.run_turn(
                    sid,
                    "测试旧版裸模型名兼容",
                    model="deepseek-flash",
                    thinking="medium",
                )
                assert turn3.get("ok") is True, turn3
                patch3 = json.loads(turn3["reply"])["patch"]
                assert "- id: deepseek-account\n  disabled: false" in patch3, patch3
                assert 'provider: "deepseek-account"' in patch3 and 'model: "deepseek-flash"' in patch3, patch3
                assert 'reasoningEffort: "high"' in patch3, patch3
            finally:
                bridge.close()
        finally:
            if orig_dsh_home is None:
                os.environ.pop("DSH_HOME", None)
            else:
                os.environ["DSH_HOME"] = orig_dsh_home
            if orig_bailian is None:
                os.environ.pop("BAILIAN_API_KEY", None)
            else:
                os.environ["BAILIAN_API_KEY"] = orig_bailian
