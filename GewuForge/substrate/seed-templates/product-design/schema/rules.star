"""产品设计起步模板 starlark_lite 规则集（零副作用、微内核进程内 AST 纯函数求值）。"""

CARRIER_PREFIX_RE = r"^(PG|DAT|CMP)"
NEG_CASE_KINDS = ("negative", "reject", "error")


def invariant_data_rule(card, dicts):
    has_neg_row = len(card.tables) >= 1 and any(matches(row, dicts.methodology.neg_regex) for row in card.tables[-1])
    check(has_neg_row, "DAT 数据与规则卡的正文表格须至少包含 1 条拒绝或异常反例用例")
    if card.attachments.dev_fixture:
        check(len(card.attachments.dev_fixture.cases) >= 1, "DAT 挂载的开发样例集 cases 不能为空")
    if card.attachments.acc_fixture:
        check(any(c.kind in NEG_CASE_KINDS for c in card.attachments.acc_fixture.cases), "DAT 挂载的验收集须包含反例")


def gate_g7(pkg):
    reqs = list(pkg.by_type.requirement)
    check(len(reqs) >= 1, "当前 SPEC 须至少纳入 1 条活跃需求（REQ）", blame=[pkg.id])
    for req in reqs:
        carried = any(matches(m.id, CARRIER_PREFIX_RE) and (req.id in m.upstream_card_ids) for m in pkg.members)
        check(carried, "当前 SPEC 需求缺少包内 PG/DAT/CMP 实质规格承接：" + req.id, blame=[req.id])
