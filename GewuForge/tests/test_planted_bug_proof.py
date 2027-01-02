#!/usr/bin/env python3
"""Unit & regression tests for deterministic hard-gate Planted-Bug Proof (`workshop/planted_bug_proof.py`)."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

WS_ROOT = Path(__file__).resolve().parents[2]
FORGE_ROOT = WS_ROOT / "GewuForge"
for _p in (str(FORGE_ROOT / "runtime"), str(FORGE_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from kernel.schema import load_and_lint_domain
from workshop import planted_bug_proof as pbp


class TestPlantedBugProof(unittest.TestCase):
    def test_online_product_and_research_pass(self) -> None:
        for did, min_custom in (("GewuProduct", 2), ("GewuResearch", 2)):
            dom = WS_ROOT / did
            cfg, rep = load_and_lint_domain(dom, require_full_cartridge=True)
            self.assertTrue(rep.ok, rep.errors)
            res = pbp.run_domain_rule_proofs(dom, did, cfg)
            self.assertTrue(res["ok"], f"{did}: {res['errors']}")
            self.assertGreaterEqual(res["universal_passed"], 1)
            self.assertGreaterEqual(res["custom_passed"], min_custom)

    def test_water_word_starlark_rule_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dom = Path(td)
            (dom / "schema").mkdir()
            (dom / "schema/rule-proofs.yaml").write_text(
                "rule_proofs:\n"
                "  - id: catch-dummy\n"
                "    rule: invariant_item\n"
                "    baseline:\n"
                "      card: {id: ITEM-0001, body: '正常正文'}\n"
                "    mutant:\n"
                "      card: {body: '待补充'}\n",
                encoding="utf-8",
            )
            cfg = {
                "objects": {"item": {"statuses": ["active"]}},
                "gates": [],
                "dicts": {},
                "star_rules_src": "def invariant_item(card, dicts):\n    return True\n",
            }
            res = pbp.run_domain_rule_proofs(dom, "GewuDummy", cfg)
            self.assertFalse(res["ok"])
            self.assertTrue(any("E_PROOF_MUTANT_SURVIVED" in e for e in res["errors"]), res["errors"])

    def test_dead_rule_ref_typo_in_gate_assert_caught(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dom = Path(td)
            cfg = {
                "objects": {"strategy": {"statuses": ["confirmed"]}},
                "dicts": {"methodology": {"route_open_regex": "(pending)"}},
                "gates": [
                    {
                        "id": "G05",
                        "asserts": [
                            {
                                "expr": 'all(not matches(s.body, dicts.methodology.typo_regex) for s in cards.typo_obj)',
                                "msg": "broken assert",
                            }
                        ],
                    }
                ],
                "star_rules_src": "",
            }
            res = pbp.run_domain_rule_proofs(dom, "GewuTypo", cfg)
            self.assertFalse(res["ok"])
            self.assertTrue(any("cards.typo_obj" in e and "E_DEAD_RULE_REF" in e for e in res["errors"]), res["errors"])
            self.assertTrue(any("dicts.methodology.typo_regex" in e and "E_DEAD_RULE_REF" in e for e in res["errors"]), res["errors"])

    def test_always_green_dummy_hook_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dom = Path(td)
            (dom / "hooks").mkdir()
            (dom / "hooks/always_ok.py").write_text(
                "import json\nprint(json.dumps({'passed': True}))\n",
                encoding="utf-8",
            )
            cfg = {
                "objects": {"item": {"statuses": ["active"]}},
                "dicts": {},
                "gates": [{"id": "G01", "hooks": ["hooks/always_ok.py"]}],
                "star_rules_src": "",
            }
            res = pbp.run_domain_rule_proofs(dom, "GewuDummyHook", cfg)
            self.assertFalse(res["ok"])
            self.assertTrue(any("E_HOOK_ALWAYS_PASS" in e for e in res["errors"]), res["errors"])

    def test_strict_proofs_flags_unproven_invariant(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dom = Path(td)
            cfg = {
                "objects": {"item": {"statuses": ["active"]}},
                "dicts": {},
                "gates": [],
                "star_rules_src": "def invariant_custom(card, dicts):\n    check(len(card.body) > 0, 'empty')\n",
            }
            res = pbp.run_domain_rule_proofs(dom, "GewuStrict", cfg, strict_proofs=True)
            self.assertFalse(res["ok"])
            self.assertTrue(any("E_UNPROVEN_RULES" in e and "invariant_custom" in e for e in res["errors"]), res["errors"])


if __name__ == "__main__":
    unittest.main()
