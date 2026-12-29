# gewu-compiled-from: blueprint.yaml | bp_sha16=4a886f96cc5cf017 | content_sha16=10e8f07df5f4bbf6
"""GewuAudit starlark_lite 审计门禁纯函数规则集。"""


def gate_g01(cards):
    check(len(cards.report) >= 1, "G01 至少需要 1 份 RPT 审计报告卡片")
    for r in cards.report:
        check(r.score >= 0 and r.score <= 100, "G01 审计评分须在 0..100 范围内：" + r.id, blame=[r.id])


def gate_g02(cards):
    check(len(cards.report) >= 1, "G02 缺少 RPT 审计报告卡片")
    for f in cards.finding:
        check(f.status in ("fixed", "waived"), "G02 存在未关闭或未豁免的审计发现：" + f.id, blame=[f.id])
    for r in cards.report:
        check(r.status in ("verified", "closed"), "G02 审计报告尚未复测结项：" + r.id, blame=[r.id])
