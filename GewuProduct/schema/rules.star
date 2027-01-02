# gewu-compiled-from: blueprint.yaml | bp_sha16=73fe7fe806e07147 | content_sha16=6cb25567d8ae1a54
"""GewuProduct starlark_lite 业务规则集（零副作用、微内核进程内 AST 纯函数求值）。"""

SKIP_REF_RE = r"^REF-(?:[0-9]{4,}|[0-9a-f]{6,12})\s*[:：]\s*\S.{2,}"
TITLE_SEQ_PREFIX_RE = r"^[0-9]{2,}-\S"
TITLE_SEQ_EXTRACT_RE = r"^([0-9]{2,})-"
HEX_COLOR_RE = r"#[0-9A-Fa-f]{6}"
ORIGIN_SIDECAR_RE = r"^origin_file=[0-9a-f]{16}$"
ASSETS_SIDECAR_RE = r"^assets_dir=[0-9a-f]{16}$"
SLICES_SIDECAR_RE = r"^slices_dir=[0-9a-f]{16}$"
FIGURES_SIDECAR_RE = r"^figures_dir=[0-9a-f]{16}$"
HEX16_RE = r"^[0-9a-f]{16}$"
HOST_ABS_PATH_RE = r"(?<![A-Za-z0-9_.-])(?:/(?:Users|Volumes|private/var/folders)/|[A-Za-z]:\\Users\\)"
RAW_LOCAL_IMG_RE = r"!\[[^\]]*\]\(\s*(?!https?://|(?:\.\./)*(?:S10|90)-system/assets/|(?:\./)?S10-system/assets/)[^)\s]+\.(?i:png|jpe?g|webp|svg|gif|bmp)\b"
SOURCE_ASSET_IMG_RE = r"!\[[^\]]*\]\(\s*(?:\.\./)*(?:S10-system/assets/[^/\s)\x27\"]+/|S10-system/assets/)[^)\s]+\.(?i:png|jpe?g|webp|svg|gif|bmp)\b"
BODY_ASSET_IMG_RE = r"!\[[^\]]*\]\(\s*(?:\.\./){0,3}(?:\./)?S10-system/assets/(?:[^/\s)\"']+/)?([^/\s)\"']+)"
FENCE_BLOCK_RE = r"(?ms)^ {0,3}(?:`{3,}|~{3,})[^\n]*\n.*?^ {0,3}(?:`{3,}|~{3,})\s*$"
INLINE_CODE_RE = r"`+[^`\n]*`+"
EPISTEMIC_NOISE_RE = r"(?:\[(?:推断|待定|待确认)(?:\s*[:：][^\]]*)?\]|【(?:推断|待定|待确认)(?:\s*[:：][^】]*)?】)"
NEG_CASE_KINDS = ("negative", "reject", "error")
GENERIC_CHALLENGERS = ("", "Agent", "agent")
RAW_INTAKE_TYPES = ("prd", "ref")
MODELING_SETTLED_TYPES = ("component", "page", "data_rule", "prototype")
FINGERPRINT_IGNORE_FIELDS = {"requirement": ("ticket_id",)}


def unique_nonempty(items):
    out = []
    for raw in items:
        s = strip(raw)
        if len(s) >= 1 and (s not in out):
            out = out + [s]
    return out


def has_design_md_body(body, tables):
    return matches(body, HEX_COLOR_RE) and len(tables) >= 1


def check_source_body_g02(card, dicts):
    check(len(strip(card.body)) >= 1, "G02 来源卡片正文不能为空：" + card.id, blame=[card.id])
    check(not matches(card.body, dicts.methodology.placeholder_regex), "G02 来源卡片正文禁止残留‘待补充’占位文本：" + card.id, blame=[card.id])
    prose_body = re_sub(INLINE_CODE_RE, "", re_sub(FENCE_BLOCK_RE, "", card.body))
    check(not matches(prose_body, HOST_ABS_PATH_RE), "G02 来源卡片正文禁止泄露宿主机绝对物理路径：" + card.id, blame=[card.id])
    check(not matches(prose_body, RAW_LOCAL_IMG_RE), "G02 来源卡片正文存在未入库至 S10-system/assets/ 的本地图片引用：" + card.id, blame=[card.id])
    kind = strip(card.source_kind)
    sname = strip(card.source_name)
    ssha = lower(strip(card.source_sha256))
    has_origin = any(matches(s, ORIGIN_SIDECAR_RE) for s in card.sidecar_shas)
    if kind == "file" or len(sname) >= 1:
        check(has_origin, "G02 文件来源卡片（" + card.id + "）缺少 S10-system/archives/ 原件归档（origin_file）", blame=[card.id])
    if kind == "url":
        check(len(strip(card.source_url)) >= 1, "G02 网页来源卡片（" + card.id + "）须填写 source_url", blame=[card.id])
    if kind == "interactive":
        check(len(strip(card.request_key)) >= 1, "G02 对话简报卡片（" + card.id + "）须填写稳定幂等键 request_key", blame=[card.id])
    if has_origin and len(ssha) >= 1:
        check(("origin_file=" + ssha) in card.sidecar_shas, "G02 来源卡片（" + card.id + "）的 source_sha256 与伴生原件 origin_file 实测哈希不一致", blame=[card.id])

def check_source_figures_g04(card):
    acnt = int(get_field(card, "asset_count", 0))
    body_assets = unique_nonempty(re_findall(BODY_ASSET_IMG_RE, card.body))
    has_assets = (acnt >= 1) or any(matches(s, ASSETS_SIDECAR_RE) for s in card.sidecar_shas) or matches(card.body, SOURCE_ASSET_IMG_RE)
    if has_assets:
        has_figs = any(matches(s, FIGURES_SIDECAR_RE) for s in card.sidecar_shas)
        fig_idx = card.attachments.figures_dir
        fig_list = list(fig_idx.figures) if (has_figs and fig_idx) else []
        fig_assets = unique_nonempty([get_field(f, "asset", "") for f in fig_list])
        req_cnt = max(acnt, max(len(body_assets), 1))
        all_body_cov = all(ba in fig_assets for ba in body_assets)
        cnt_ok = len(fig_list) == len(fig_assets) and len(fig_assets) >= req_cnt and (acnt < 1 or len(fig_assets) == acnt)
        check(has_figs and fig_idx and cnt_ok and all_body_cov, "G04 来源卡片（" + card.id + "）包含提取图片（S10-system/assets/），须对全部配图 1:1 完成读图并经 intake_dropzone.py figures 挂载 G04-figures/ 图解卡片", blame=[card.id])


def check_title_seq_prefix(old, card, op):
    if op.is_new or (old == None) or (strip(card.title) != strip(old.title)):
        check(matches(strip(card.title), TITLE_SEQ_PREFIX_RE), "卡片 " + card.id + " 的标题（title）须带 2 位及以上数字序号前缀（格式：'01-标题'，使文件名自动落盘为 '<ID>-01-<标题>.md'）；当前 title='" + strip(card.title) + "'", blame=[card.id])


def check_unique_title_seq(items, label):
    seen = {}
    for c in items:
        m = re_findall(TITLE_SEQ_EXTRACT_RE, c.title)
        if m:
            seq_key = str(int(m[0]))
            prev = get_field(seen, seq_key, "")
            if prev:
                fail(label + " 存在重复标题序号前缀 '" + m[0] + "-'（" + prev + " 与 " + c.id + "），请按同类型递增编号调整 title", blame=[c.id])
            seen = merge(seen, {seq_key: c.id})


def build_sid_map(cards):
    m = {}
    for c in list(cards.prd) + list(cards.ref):
        if c.attachments.slices_dir:
            m = merge(m, {c.id: True})
    return m


def build_live_tokens(up_cards):
    live = {}
    for u in up_cards:
        uid = u.id
        live = merge(live, {uid: uid + "@" + lower(get_field(u, "body_sha256", ""))})
        sdir = u.attachments.slices_dir
        if sdir:
            pfx = uid + "-"
            for s in sdir.slices:
                k = uid + "#" + replace(s.id, pfx, "", 1)
                live = merge(live, {k: k + "@" + lower(s.sha16)})
    return live


def check_wikilinks_no_raw_source(c, sid_map):
    for wt in c.wikilink_targets:
        if wt in sid_map:
            fail("卡片 " + c.id + " 正文双链 [[" + wt + "]] 禁止回链完整来源原件，请改用切片双链 [[" + wt + "-Sxxxx]] 或目录 [[" + wt + "-TOC]]", blame=[c.id])
        if not matches(wt, r"-(?:TOC|S\d{4,})$"):
            pts = split(wt, "-")
            if len(pts) >= 3:
                cs = pts[0] + "-" + pts[1]
                if cs in sid_map:
                    fail("卡片 " + c.id + " 正文双链 [[" + wt + "]] 禁止回链完整来源原件，请改用切片双链 [[" + cs + "-Sxxxx]] 或目录 [[" + cs + "-TOC]]", blame=[c.id])


def check_layer_all(items, live, sid_map, label):
    has_s = len(sid_map) > 0
    seen = {}
    for c in items:
        snaps = get_field(c, "upstream_snapshots", [])
        for raw in get_field(c, "upstream_ids", []) + get_field(c, "constraint_ids", []) + get_field(c, "source_citations", []):
            if not raw:
                continue
            if "#" in raw:
                key = split(raw, ":")[0]
                exp = get_field(live, key, "")
                if exp:
                    if exp not in snaps:
                        fail(label + " 存在待复核卡片 " + c.id + "（上游切片 " + key + " 已变更，请评估修订或执行 put --id " + c.id + " --touch-fresh）", blame=[c.id])
                else:
                    uid = split(key, "#")[0]
                    if uid not in live:
                        fail(label + " 卡片 " + c.id + " 引用上游 " + uid + " 已缺失或下线，请先解除引用或修正后重试", blame=[c.id])
                    if uid in sid_map:
                        fail(label + " 卡片 " + c.id + " 引用已切片来源 " + uid + " 的切片 " + key + " 非法或已消失，请精确指向有效切片（" + uid + "#Sxxxx）", blame=[c.id])
            else:
                if raw in sid_map:
                    fail(label + " 卡片 " + c.id + " 引用已切片来源 " + raw + " 时须精确到切片锚点（" + raw + "#Sxxxx），禁止回指完整原件", blame=[c.id])
                exp = get_field(live, raw, "")
                if not exp:
                    fail(label + " 卡片 " + c.id + " 引用上游 " + raw + " 已缺失或下线，请先解除引用或修正后重试", blame=[c.id])
                if exp not in snaps:
                    fail(label + " 存在待复核卡片 " + c.id + "（上游 " + raw + " 正文已变更，请评估修订或执行 put --id " + c.id + " --touch-fresh）", blame=[c.id])
        if has_s:
            check_wikilinks_no_raw_source(c, sid_map)
        m = re_findall(TITLE_SEQ_EXTRACT_RE, c.title)
        if m:
            sk = str(int(m[0]))
            prev = get_field(seen, sk, "")
            if prev:
                fail(label + " 存在重复标题序号前缀 '" + m[0] + "-'（" + prev + " 与 " + c.id + "），请按同类型递增编号调整 title", blame=[c.id])
            seen = merge(seen, {sk: c.id})


def gate_g01(cards):
    check(len(cards.prd) + len(cards.ref) >= 1, "G01 尚未受理入库任何需求或参考文档（PRD/REF）：请先将原件放入 G01-dropzone/ 入库，或通过对话写入首份 PRD 后再推进 G01")

def gate_g02(cards, dicts):
    for prd in cards.prd:
        check_source_body_g02(prd, dicts)
    for ref in cards.ref:
        check_source_body_g02(ref, dicts)
    check_unique_title_seq(cards.prd, "G02 PRD 需求原件")
    check_unique_title_seq(cards.ref, "G02 REF 参考规范")


def check_source_slices_g03(card):
    has_sl = any(matches(s, SLICES_SIDECAR_RE) for s in card.sidecar_shas)
    idx = card.attachments.slices_dir
    check(has_sl and idx, "G03 来源卡片（" + card.id + "）缺少伴生语义切片目录 G03-slices/（slices_dir），请先执行 intake_dropzone.py ingest 或 slice_build.py build --render-md 并经 --attach slices_dir=... 入账", blame=[card.id])
    check(strip(idx.source_id) == card.id, "G03 来源卡片（" + card.id + "）的 slices_dir/index.json 中 source_id 与卡号不一致", blame=[card.id])
    check(lower(strip(idx.edition_sha16)) == lower(strip(card.body_sha256)), "G03 来源卡片（" + card.id + "）正文已变更，G03-slices/index.json 已过期，请重新构建并挂载 slices_dir", blame=[card.id])
    sl_list = list(idx.slices)
    scnt = get_field(idx, "slice_count", 0)
    tlines = get_field(idx, "total_lines", 0)
    clines = get_field(idx, "covered_lines", 0)
    check(len(sl_list) >= 1 and scnt == len(sl_list), "G03 来源卡片（" + card.id + "）的 G03-slices/index.json 切片数组为空或与 slice_count 不一致", blame=[card.id])
    check((not bool(get_field(idx, "truncated", False))) and tlines >= 1 and clines == tlines, "G03 来源卡片（" + card.id + "）的 G03-slices/index.json 存在截断或未覆盖全部原文行号", blame=[card.id])
    check(all(len(strip(s.id)) >= 1 and get_field(s, "chars", 0) >= 1 and matches(lower(strip(s.sha16)), HEX16_RE) for s in sl_list), "G03 来源卡片（" + card.id + "）存在空切片或缺少 16 位 sha16 指纹的切片条目", blame=[card.id])


def gate_g03(cards):
    for prd in cards.prd:
        check_source_slices_g03(prd)
    for ref in cards.ref:
        check_source_slices_g03(ref)


def gate_g04(cards):
    for prd in cards.prd:
        check_source_figures_g04(prd)
    for ref in cards.ref:
        check_source_figures_g04(ref)


def check_slice_only_refs(card, sid_map):
    if len(sid_map) == 0:
        return
    for r in get_field(card, "upstream_ids", []) + get_field(card, "constraint_ids", []) + get_field(card, "source_citations", []):
        if r:
            base_r = split(r, "#")[0]
            if base_r in sid_map:
                if (r == base_r) or (not matches(r, "^" + base_r + r"#S\d{4,}")):
                    fail("卡片 " + card.id + " 引用已切片来源 " + base_r + " 时须精确到切片锚点（" + base_r + "#Sxxxx），禁止回指完整原件或非切片锚点：" + r, blame=[card.id])
    check_wikilinks_no_raw_source(card, sid_map)


def check_settled_edit_guard(old, card, op, locked_statuses, review_st, label):
    if (not op.is_new) and (not op.admin_override) and (old != None):
        if (old.status in locked_statuses) or (card.status in locked_statuses):
            same_text = (strip(card.body) == strip(old.body)) and (strip(card.title) == strip(old.title))
            check(same_text, label + "（" + card.id + "）在 '" + old.status + " -> " + card.status + "' 定案保护下禁止直接改写正文或标题；修改前须先单独置 status=revising 进入返修态，修订后置 " + review_st + " 经独立盲审通过，最后单独置为 confirmed", blame=[card.id])


def before_put(old, card, actor, op, dicts):
    check_title_seq_prefix(old, card, op)

def before_put_strategy(old, card, actor, op, dicts):
    check_settled_edit_guard(old, card, op, ("confirmed",), "in_review", "STG 策略卡")
    check_title_seq_prefix(old, card, op)

def before_put_scenario(old, card, actor, op, dicts):
    check_settled_edit_guard(old, card, op, ("confirmed",), "in_review", "SCN 场景卡")
    check_title_seq_prefix(old, card, op)

def before_put_requirement(old, card, actor, op, dicts):
    check_settled_edit_guard(old, card, op, dicts.methodology.accepted_req_statuses, "in_review", "REQ 需求卡")
    check_title_seq_prefix(old, card, op)

def before_put_component(old, card, actor, op, dicts):
    check_settled_edit_guard(old, card, op, ("confirmed",), "in_review", "CMP 组件卡")
    check_title_seq_prefix(old, card, op)

def before_put_page(old, card, actor, op, dicts):
    check_settled_edit_guard(old, card, op, ("confirmed",), "in_review", "PG 页面卡")
    check_title_seq_prefix(old, card, op)

def before_put_data_rule(old, card, actor, op, dicts):
    check_settled_edit_guard(old, card, op, ("confirmed",), "in_review", "DAT 数据规则卡")
    check_title_seq_prefix(old, card, op)

def before_put_prototype(old, card, actor, op, dicts):
    check_settled_edit_guard(old, card, op, ("confirmed",), "in_review", "PT 原型卡")
    check_title_seq_prefix(old, card, op)

def gate_g05(cards):
    sid_map = build_sid_map(cards)
    check_layer_all(cards.strategy, build_live_tokens(cards.prd + cards.ref), sid_map, "G05 STG 策略卡")

def gate_g06(cards):
    for stg in cards.strategy:
        if stg.status != "confirmed":
            fail("G06 推进前上游策略卡（" + stg.id + "）须在 G05 盲审通过后置为 status=confirmed 定案（当前为 " + stg.status + "）", blame=[stg.id])
    sid_map = build_sid_map(cards)
    check_layer_all(cards.scenario, build_live_tokens(cards.prd + cards.ref + cards.strategy), sid_map, "G06 SCN 场景卡")

def invariant_requirement(card, dicts):
    check(not matches(card.body, dicts.methodology.placeholder_regex), "REQ 需求正文禁止残留‘待补充’占位文本")
    for item in card.skip_refs:
        check(matches(item, SKIP_REF_RE), "REQ.skip_refs 每项须按 'REF-xxxx: 具体不适用原因' 格式显式说明")
    asha = strip(get_field(card, "acceptance_sha256", ""))
    if len(asha) >= 1:
        check(card.status in ("confirmed", "offline", "retired"), "REQ 仅允许在 status=confirmed 定案态下挂载或保留 G13b 验收回执（当前为 " + card.status + "）")

def guard_requirement_to_confirmed(old, card):
    new_asha = strip(get_field(card, "acceptance_sha256", ""))
    if len(new_asha) >= 1:
        old_st = strip(get_field(old, "status", ""))
        old_asha = strip(get_field(old, "acceptance_sha256", ""))
        check(old_st != "pending" and new_asha == old_asha, "G13b 验收回执（acceptance_receipt）须在 REQ 已处于 confirmed 定案态并完成 G13 冻结后单独通过 --attach 挂载")

def invariant_theme(card, dicts):
    check(not matches(card.body, dicts.methodology.placeholder_regex), "THM 主题正文禁止残留‘待补充’占位文本")
    ok = len(card.sidecar_shas) >= 1 or has_design_md_body(card.body, card.tables)
    check(ok, "THM 主题卡须按 9 节 DESIGN.md 规范在正文声明语义色值（#RRGGBB）与字阶排版表，或通过 --attach design_md=... 挂载外部 DESIGN.md 原件")

def invariant_data_rule(card, dicts):
    check(not matches(card.body, dicts.methodology.placeholder_regex), "DAT 数据与规则正文禁止残留‘待补充’占位文本")
    has_tbl_neg = len(card.tables) >= 1 and any(matches(row, dicts.methodology.neg_regex) for row in card.tables[-1])
    check(has_tbl_neg, "DAT 数据与规则卡的正文表格须至少包含 1 条拒绝或异常反例用例")
    dev_fx = card.attachments.dev_fixture
    if dev_fx:
        check(len(dev_fx.cases) >= 1, "DAT 挂载的开发样例集（dev_fixture）cases 数组不能为空")
    acc_fx = card.attachments.acc_fixture
    if acc_fx:
        check(len(acc_fx.cases) >= 1, "DAT 挂载的隐藏验收集（acc_fixture）cases 数组不能为空")
        check(any(c.kind in NEG_CASE_KINDS for c in acc_fx.cases), "DAT 挂载的隐藏验收集（acc_fixture）须至少包含 1 条 negative/reject 反例")

def ref_declared_on_req(ref_id, req):
    pat = r"(?m)^" + ref_id + r"\b"
    return matches(req.constraint_ids, pat) or matches(req.skip_refs, pat)

def gate_g07(cards):
    for scn in cards.scenario:
        if scn.status != "confirmed":
            fail("G07 推进前上游场景卡（" + scn.id + "）须在 G06 盲审通过后置为 status=confirmed 定案（当前为 " + scn.status + "）", blame=[scn.id])
    sid_map = build_sid_map(cards)
    check_layer_all(cards.requirement, build_live_tokens(cards.prd + cards.ref + cards.strategy + cards.scenario), sid_map, "G07 REQ 需求卡")
    for ref in cards.ref:
        if not any(ref_declared_on_req(ref.id, req) for req in cards.requirement):
            fail("G07 活跃参考约束（" + ref.id + "）须挂载于 REQ.constraint_ids 或在 REQ.skip_refs 显式说明不适用理由", blame=[ref.id])

def gate_g08(cards):
    check_unique_title_seq(cards.group, "G08 GRP 业务模块")

def gate_g09(cards):
    check_unique_title_seq(cards.theme, "G09 THM 设计主题")
    check_unique_title_seq(cards.component, "G09 CMP 公共组件")

def gate_g10(cards):
    check_unique_title_seq(cards.page, "G10 PG 页面规格")

def gate_g11(cards):
    check_unique_title_seq(cards.data_rule, "G11 DAT 数据规则")


def gate_g12(cards, pkg, dicts):
    sid_map = build_sid_map(cards)
    check_slice_only_refs(pkg, sid_map)
    for m in pkg.all_members:
        check_slice_only_refs(m, sid_map)
    check_unique_title_seq(cards.spec, "G12 SPEC 规格包")
    check_unique_title_seq(cards.prototype, "G12 PT 交互原型")
    reqs = list(pkg.by_type.requirement)
    check(len(reqs) >= 1, "G12 纳入 SPEC 的需求列表不可为空", blame=[pkg.id])
    for req in reqs:
        if req.status not in dicts.methodology.accepted_req_statuses:
            fail("G12 纳入 SPEC 的需求须在 G07 盲审通过后置为 status=confirmed 定案（当前为 " + req.status + "）：" + req.id, blame=[req.id])
        if strip(get_field(req, "decision", "")) in ("deferred", "declined"):
            fail("G12 纳入 SPEC 的需求禁止处于暂缓（decision=deferred）或不做（decision=declined）分诊结论：" + req.id, blame=[req.id])
        covered = any(matches(m.id, "^(PG|DAT|CMP)") and (req.id in m.upstream_card_ids) for m in pkg.members)
        check(covered, "G12 当前 SPEC 每条需求（REQ）均须至少有 1 张包内实质规格卡（PG 页面、DAT 数据规则或 CMP 公共组件）承接", blame=[req.id])
    for m in pkg.members:
        if m.object_type == "data_rule":
            check(len(m.upstream_ids) + len(m.constraint_ids) > 0, "G12 包内每张数据规则卡（DAT）均须锚定有效上游需求或参考约束", blame=[m.id])
    if pkg.delivery_mode == "direct":
        check(pkg.direct_challenge_by not in GENERIC_CHALLENGERS and pkg.direct_challenge_by != pkg.created_by, "G12 免画原型（direct）的 SPEC 须由独立于创建人的具名挑战人填写 direct_challenge_by", blame=[pkg.id])
        check(pkg.direct_challenge_status == "pass", "G12 免画原型（direct）的 SPEC 须通过独立直交挑战并置 direct_challenge_status=pass", blame=[pkg.id])
        check(pkg.direct_challenge_sha256 == pkg.body_sha256, "G12 免画原型（direct）的 SPEC 须将 direct_challenge_sha256 绑定至当前 SPEC 的 body_sha256", blame=[pkg.id])


def gate_g13(cards, pkg):
    check(not matches(pkg.body, EPISTEMIC_NOISE_RE), "G13 冻结前认识论去噪拦截：规格包 " + pkg.id + " 正文仍残留未清零的 [推断]/[待定]/[待确认] 标签", blame=[pkg.id])
    for m in pkg.all_members:
        if m.object_type in MODELING_SETTLED_TYPES:
            check(m.status in ("confirmed", "frozen"), "G13 冻结前包内规格/原型卡（" + m.id + "）须置为 status=confirmed 定案（当前为 " + m.status + "）", blame=[m.id])
        if m.object_type not in RAW_INTAKE_TYPES:
            check(not matches(m.body, EPISTEMIC_NOISE_RE), "G13 冻结前认识论去噪拦截：包内卡片 " + m.id + " 正文仍残留未清零的 [推断]/[待定]/[待确认] 标签", blame=[m.id])
