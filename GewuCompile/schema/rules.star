# gewu-compiled-from: blueprint.yaml | bp_sha16=6f969a8159dd21a1 | content_sha16=1a0bb0eba390018f
"""GewuCompile starlark_lite 进程内纯函数守卫（零 I/O、必然停机、< 5ms）。"""
COLD_TUP = ("superseded", "offline", "retired")
SLICE_ANCHOR_RE = r"^SRC-(?:[0-9]{4,}|[0-9a-f]{6,12})#S\d{4,}$"
EXACT_PCT_RE = r"\d+(?:\.\d+)?%"
SLC_SC_RE = r"(?m)^slices_dir=[0-9a-f]{16}$"
PLACEHOLDER_RE = r"(?:\bTBD\b|\bTODO\b|待补充|Lorem ipsum)"

def invariant_compile_job(card):
    hdr = strip(str(card.domain_axiom_header))
    check(len(hdr) >= 8 and len(hdr) <= 160, "JOB domain_axiom_header 须控制在 8~160 字以内：" + card.id, blame=[card.id])
    check(not matches(card.body, PLACEHOLDER_RE), "JOB 正文禁止残留待补充占位符：" + card.id, blame=[card.id])

def invariant_claim(card):
    a = strip(str(card.assertion))
    check(len(a) >= 8 and len(a) <= 220, "CLM 单卡 assertion 须为 8~220 字单一原子判断：" + card.id, blame=[card.id])
    check(not matches(card.body, PLACEHOLDER_RE), "CLM 正文禁止残留待补充占位符：" + card.id, blame=[card.id])
    k = card.epistemic_kind
    m = card.evidence_mode
    src_refs = list(card.source_citations or ()) + [u for u in list(card.upstream_ids or ()) if starts_with(u, "SRC-")]
    ups = [u for u in list(card.upstream_card_ids or ()) if starts_with(u, "CLM-")]
    q = strip(str(card.exact_quote))

    if m == "grounded":
        check(k not in ("AXIOM", "PREMISE"), "有源挂载模式禁止使用 AXIOM/PREMISE 根节点，请改用 FACT 或 ASSUMPTION：" + card.id, blame=[card.id])
        if k == "FACT":
            check(len(src_refs) >= 1 and all([matches(c, SLICE_ANCHOR_RE) for c in src_refs]), "FACT 卡必须绑定 SRC-xxxx#S0001 切片锚点（严禁裸引 SRC 原文）：" + card.id, blame=[card.id])
            check(len(q) >= 6, "FACT 卡必须提供不少于 6 字的原文摘录子串 exact_quote：" + card.id, blame=[card.id])
    else:
        check(k != "FACT", "pure_gen 无源纯生成模式禁止伪造外部 FACT 卡：" + card.id, blame=[card.id])
        if matches(a, EXACT_PCT_RE):
            check(k == "ASSUMPTION", "无源模式下包含精确百分比统计数字的论断必须显式标为 ASSUMPTION：" + card.id, blame=[card.id])

    if k in ("DEDUCTION", "COUNTER"):
        check(len(ups) >= 1, "DEDUCTION 与 COUNTER 卡必须通过 upstream_ids 指向至少 1 张上游 CLM 卡：" + card.id, blame=[card.id])

def gate_g01(cards):
    for job in cards.compile_job:
        if job.evidence_mode == "grounded" and job.compile_tier != "O0":
            check(len(cards.source) >= 1, "G01 有源编译模式（grounded）至少须入库 1 张 SRC 证据卡", blame=[job.id])
    for src in cards.source:
        if src.status not in COLD_TUP:
            idx = src.attachments.slices_dir
            check(idx and matches(src.sidecar_shas, SLC_SC_RE) and lower(idx.edition_sha16) == src.body_sha256 and idx.covered_lines == idx.total_lines and idx.slice_count >= 1, "G01 证据卡缺少 S10-system/slices 切片或正文变动未重切：" + src.id, blame=[src.id])

def gate_g04(cards, pkg):
    if pkg.compile_tier in ("O1", "O2"):
        irs = [m for m in list(pkg.all_members or ()) if m.object_type == "ir_graph"]
        check(len(irs) >= 1, "G04 O1/O2 编译成品包必须在 member_ids 中绑定锁定的 IR 骨架卡：" + pkg.id, blame=[pkg.id])
