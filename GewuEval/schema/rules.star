# gewu-compiled-from: blueprint.yaml | bp_sha16=e1ff1e4ef10ce3ba | content_sha16=252db8f7de3a186c
"""GewuEval v6 starlark_lite 评测门禁纯函数规则集。"""


def in_pct(v):
    return v >= 0 and v <= 100


def gate_g04(cards):
    check(len(cards.score_card) >= 1, "G04 至少需要 1 张 SCR 判分卡")
    for s in cards.score_card:
        ok = (
            in_pct(s.d1_protocol)
            and in_pct(s.d2_grounding)
            and in_pct(s.d3_quality)
            and in_pct(s.d4_efficiency)
            and in_pct(s.d5_robustness)
            and in_pct(s.d6_stability)
            and in_pct(s.overall_score)
        )
        check(ok, "G04 六维与综合分值须均在 0..100 范围内：" + s.id, blame=[s.id])
        check(s.traps_passed <= s.traps_total, "G04 埋雷通过数不可大于埋雷总数：" + s.id, blame=[s.id])
        ct = get_field(s, "checklist_total", 0)
        cp = get_field(s, "checklist_passed", 0)
        if ct > 0:
            check(cp >= 0 and cp <= ct, "G04 认知核查点通过数不可大于核查点总数：" + s.id, blame=[s.id])
