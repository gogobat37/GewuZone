# gewu-compiled-from: blueprint.yaml | bp_sha16=473652fb6366daaa | content_sha16=208235cdaff4e6d5
SKIP_KEYS = ("id", "uid", "object_type", "prefix", "scope", "body", "body_sha256", "upstream_snapshots", "sidecar_shas", "frozen_by_package", "review_round", "updated_at", "open_questions", "decisions", "complete_l1", "require_post_review", "takeover", "cancel_reason", "handoff_note", "force")
NEW_STRIP_KEYS = ("creator_approved", "review_status", "review_gate", "review_mandate", "signed_body_sha256", "dev_scope_sha256", "finish_commit", "verify_receipt", "closed_at", "archived_at", "cancelled_from", "returned_by", "returned_at", "return_to", "return_reason", "reject_class", "valid_return_count", "false_positive_count", "paused_by", "paused_at", "pause_reason", "resume_when", "escalate_human", "handoff_from", "prior_post_review_status")
MANAGED_TS = ("created_at", "picked_at", "closed_at", "archived_at", "returned_at", "paused_at")
KEEP_OLD_KEYS = ("dev_scope_sha256", "cancelled_from", "signed_body_sha256", "verify_receipt", "handoff_from", "prior_post_review_status", "valid_return_count", "false_positive_count")
ACTIVE_STS = ("open", "in_progress", "in_review", "returned")
DIRECT_FORBIDDEN_STS = ("archived", "offline", "retired", "frozen")
DLG_RE = r"^##[ \t]+6(?:[ .、．]*[ \t]+|[ .、．]+)对话流\b"
SEC1_RE = r"(?ms)^##[ \t]+1(?:[ .、．][^\n]*)?\n(.*?)(?=^##[ \t]|\Z)"
L1_UNCHECKED_RE = r"^\s*-\s*\[ \]\s*(?:\[[Ll]1\]\s*|(?!\[[Ll][012]\])).*"
KERNEL_WS_RE = r"(?i)(?:^|[/\\])(?:kernel|runtime)(?:$|[/\\])"
def bval(v):
    return v == True or v == 1 or str(v) in ("true", "True", "1")
def add_dlg(body, who, tag, detail, now):
    dt = strip(detail) if strip(detail) else tag
    ent = "### " + now + " · " + who + " · " + tag + "\n\n" + dt + "\n"
    b = rstrip(body)
    if "## 6 对话流" not in body and "## 6. 对话流" not in body:
        return b + ("\n\n" if b else "") + "## 6 对话流\n\n" + ent
    return b + "\n\n" + ent
def norm_ws(rws):
    if rws == None or rws == "": return []
    if rws == str(rws): return [strip(x) for x in split(strip(str(rws), "[]"), ",") if strip(x)]
    if not starts_with(canon_json(rws), "["): fail("字段 'write_scope' 须为路径列表或逗号分隔字符串", code="E_FIELD_TYPE")
    return [strip(str(x)) for x in list(rws) if strip(str(x))]
def sc_dig(title, ws, body):
    secs = re_findall(SEC1_RE, body)
    s1 = join("\n", [strip(re_sub(r"\[[xX ]\]", "[ ]", s)) for s in secs])
    w = sorted([strip(str(x)) for x in list(ws) if strip(str(x))])
    return sha16(canon_json({"sec1": s1, "title": str(title), "write_scope": w}))
def core_body_no_dlg(body):
    if not matches(body, "(?m)" + DLG_RE): return body
    out, in_f, ch, fl = [], False, "", 0
    for ln in lines(body):
        st = lstrip(ln)
        if not in_f and (starts_with(st, "```") or starts_with(st, "~~~")):
            ch = "`" if starts_with(st, "```") else "~"
            fl = len(st) - len(lstrip(st, ch))
            if fl >= 3:
                in_f = True
                out = out + [ln]
                continue
        if in_f:
            ts = strip(st)
            if ts and lstrip(ts, ch) == "" and len(ts) >= fl: in_f = False
            out = out + [ln]
            continue
        if matches(ln, DLG_RE): break
        out = out + [ln]
    res = rstrip(join("\n", out))
    return (res + "\n") if res else ""
def signoff_dig(title, ws, mids, body):
    cb = strip(re_sub(r"\[[xX ]\]", "[ ]", core_body_no_dlg(body)))
    w = sorted([strip(str(x)) for x in list(ws) if strip(str(x))])
    mi = sorted([strip(str(x)) for x in list(mids) if strip(str(x))])
    return sha16(canon_json({"body": cb, "member_ids": mi, "title": str(title), "write_scope": w}))
def checkoff_l1(body):
    out, s1, inf = [], False, False
    for ln in lines(body):
        if matches(ln, r"^##[ \t]+1(?:[ .、．]|$)"):
            s1, inf = True, False
            out = out + [ln]
            continue
        if s1 and matches(ln, r"^##[ \t]+"): s1 = False
        if s1:
            if starts_with(strip(ln), "```"): inf = not inf
            elif not inf and matches(ln, L1_UNCHECKED_RE): ln = replace(ln, "[ ]", "[x]", 1)
        out = out + [ln]
    res = join("\n", out)
    return (res + "\n") if (body and ends_with(body, "\n")) else res
def has_unchecked_s1(body):
    s1, inf = False, False
    for ln in lines(body):
        if matches(ln, r"^##[ \t]+1(?:[ .、．]|$)"):
            s1, inf = True, False
            continue
        if s1 and matches(ln, r"^##[ \t]+"): s1 = False
        if s1:
            if starts_with(strip(ln), "```"): inf = not inf
            elif not inf and matches(ln, r"^\s*-\s*\[ \]"): return True
    return False
def before_put(old, card, actor, op):
    cid, pf, now, ops, rm, tr = card.id, upper(card.prefix), op.now, op.raw_set, op.raw_frontmatter, op.transient
    ops_ks = dict_keys(ops)
    if "force" in tr or "force" in ops or "force" in rm:
        fail("工单 " + cid + " 已废止 force 旁路参数，禁止跳过 --expected-sha 与执勤身份校验", code="E_FORCE_FORBIDDEN")
    cl1 = bval(tr.complete_l1) or bval(ops.complete_l1)
    req_p = bval(tr.require_post_review) or bval(ops.require_post_review)
    tk_ov = bval(tr.takeover) or bval(ops.takeover)
    creason = strip(str(tr.cancel_reason or ops.cancel_reason))
    hnote = strip(str(tr.handoff_note or ops.handoff_note))
    m, dropped, body = merge(omit(card, SKIP_KEYS), {"category": pf}), [], card.body
    if "write_scope" in dict_keys(m):
        ws = norm_ws(m.write_scope)
        if ws and pf != "SYS": fail("工单 '" + pf + "' 禁止声明 write_scope", code="E_POLICY_FORBIDDEN")
        m = merge(m, {"write_scope": ws})
    elif pf == "SYS": m = merge(m, {"write_scope": []})
    for ck in ("start_commit", "finish_commit"):
        cv = strip(str(get_field(m, ck, "")))
        if cv:
            if not matches(cv, r"^[0-9a-fA-F]{7,40}$"): fail("工单 " + cid + " 字段 '" + ck + "' 须为 7~40 位十六进制 Git 提交哈希（当前：" + cv + "）", code="E_INVALID_COMMIT_HASH")
            m = merge(m, {ck: lower(cv)})
    if cl1:
        if op.is_append_only: fail("卡片 " + cid + " 当前处于 '" + old.status + "' 只读追加态，核心正文已锁定，禁止通过 complete_l1 修改核心任务清单", code="E_IMMUTABLE_BODY")
        body = checkoff_l1(body)
    if op.is_new:
        st0 = str(m.status or "open")
        if st0 != "open" and not op.admin_override: fail("新建工单 " + cid + " 初始状态须为 open", code="E_TICKET_STATE")
        epre = strip(str(ops.pre_review_status or rm.pre_review_status))
        m, dropped = omit(m, NEW_STRIP_KEYS), dropped + list(NEW_STRIP_KEYS)
        cby = strip(str(m.created_by or actor)) or actor
        pk0 = str(m.picked_by) if op.admin_override else ""
        nh0 = bval(m.need_human)
        m = merge(m, {"status": st0, "created_by": cby, "updated_by": actor, "return_count": 0, "picked_by": pk0, "archived": False, "post_review_status": "not_required", "to_agent": str(m.to_agent or "all"), "created_at": str(m.created_at or now)})
        if pf == "SYS" or nh0 or epre in ("pending", "rejected", "approved"):
            if epre == "approved" and not op.admin_override: fail("新建工单 " + cid + " 禁止免审自批", code="E_PRE_REVIEW_REQUIRED", input_required=True)
            if epre == "approved" and op.admin_override:
                m = merge(m, {"pre_review_status": "approved", "need_human": False})
                if pf == "SYS": m = merge(m, {"dev_scope_sha256": sc_dig(m.title, m.write_scope, body)})
            else: m = merge(m, {"pre_review_status": "pending", "need_human": True})
        else: m = merge(m, {"pre_review_status": "not_required", "need_human": False})
        itag = "建单立项 [SUPER_ADMIN_OVERRIDE]" if op.admin_override else ("发起通知" if pf == "MSG" else "建单立项")
        if "## 6 对话流" not in body and "## 6. 对话流" not in body: body = add_dlg(body, cby, itag, str(m.title or cid), now)
        return {"set": m, "unset": [k for k in dropped if k not in dict_keys(m)], "body": body}
    ost, nst = str(old.status), str(m.status or old.status)
    for tk_ts in MANAGED_TS:
        ov_ts = get_field(old, tk_ts, None)
        if ov_ts != None and ov_ts != "": m = merge(m, {tk_ts: ov_ts})
        elif not op.admin_override: m, dropped = omit(m, (tk_ts,)), dropped + [tk_ts]
    cby = str(old.created_by or actor)
    m = merge(m, {"created_by": cby, "created_at": str(old.created_at or now), "updated_by": actor, "return_count": int(old.return_count or 0)})
    for k in KEEP_OLD_KEYS:
        ov_k = get_field(old, k, None)
        if ov_k != None and ov_k != "" and k not in ops_ks: m = merge(m, {k: ov_k})
        elif (ov_k == None or ov_k == "") and k in ("dev_scope_sha256", "cancelled_from", "signed_body_sha256"): m, dropped = omit(m, (k,)), dropped + [k]
    if not str(m.to_agent): m = merge(m, {"to_agent": str(old.to_agent or "all")})
    opre = str(old.pre_review_status or ("pending" if pf == "SYS" else "not_required"))
    if not str(m.pre_review_status): m = merge(m, {"pre_review_status": opre})
    opost = str(old.post_review_status or "not_required")
    if not str(m.post_review_status): m = merge(m, {"post_review_status": opost})
    hsha, npre, ab_txt = bool(op.has_expected_sha), str(m.pre_review_status or "not_required"), strip(str(op.append_body))
    has_handoff, has_takeover = bool(hsha and (tk_ov or hnote or ab_txt)), bool(hsha and (tk_ov or hnote))
    act_low, opk, pre_ok = lower(strip(actor)), strip(str(old.picked_by)), False
    if npre != opre and npre in ("approved", "rejected"):
        if not hsha and not op.admin_override: fail("办理 " + cid + " 前置审阅须传 16 位 --expected-sha", code="E_EXPECTED_SHA_REQUIRED", input_required=True)
        if not op.admin_override and (actor == cby or (opk and actor == opk) or act_low == "agent"): fail("工单 " + cid + " 禁止创建方、接手方或泛指 Agent 自审自批前置审阅", code="E_ACTOR_MISMATCH")
        if npre == "approved" and pf == "SYS" and not op.admin_override and act_low not in ("user", "admin", "superadmin", "human") and any(matches(str(x), KERNEL_WS_RE) for x in list(m.write_scope)): fail("SYS 工单 " + cid + " 涉及修改 kernel/runtime 源码，必须由人类亲自批签前置审阅", code="E_KERNEL_SIGNOFF_REQUIRED", input_required=True)
        if npre == "approved":
            pre_ok, m = True, merge(m, {"need_human": False, "escalate_human": False})
            if ost != "in_review": m = merge(m, {"review_gate": ""})
            if pf == "SYS": m = merge(m, {"dev_scope_sha256": sc_dig(m.title, m.write_scope, body)})
        else: m = merge(m, {"need_human": (nst != "returned")})
    if opre == "approved" and npre == "pending" and not op.admin_override and actor not in (cby, opk) and act_low not in ("user", "admin", "superadmin", "human"):
        fail("仅创建方、认领方或人类可撤回 " + cid + " 已批准的前置审阅", code="E_ACTOR_MISMATCH")
    orv, nrv, rv_res = str(old.review_status), str(m.review_status), False
    rv_act = (nrv != orv or "review_status" in ops_ks) and nrv in ("approved", "rejected", "changes_requested")
    if rv_act:
        if ost != "in_review" and not op.admin_override: fail("仅 in_review 工单可办理 review_status=" + nrv, code="E_TICKET_STATE")
        if not hsha and not op.admin_override: fail("门禁审阅须传 --expected-sha", code="E_EXPECTED_SHA_REQUIRED", input_required=True)
        if opk and cby != opk and actor == opk and not op.admin_override: fail("派单 " + cid + " 禁止接手方自审自批", code="E_ACTOR_MISMATCH")
        if nrv == "approved":
            m = merge(m, {"need_human": False, "review_gate": "", "review_mandate": ""})
            if nst == "in_review":
                nst, rv_res = ("in_progress" if opk else "open"), bool(opk)
                m = merge(m, {"status": nst})
    oca, nca = bval(old.creator_approved), bval(m.creator_approved)
    ca_act = (nca and not oca) or ("creator_approved" in ops_ks and nca)
    if ca_act:
        if actor != cby and not op.admin_override:
            if has_takeover and (not opk or actor != opk) and act_low != "agent": m = merge(m, {"handoff_from": cby})
            else: fail("仅发起方 '" + cby + "'（或原会话离线时独立接管方凭 --expected-sha + --set takeover=true）可签 creator_approved", code="E_ACTOR_MISMATCH")
        if not hsha and not op.admin_override: fail("签 creator_approved 须传 --expected-sha", code="E_EXPECTED_SHA_REQUIRED", input_required=True)
        m, nca = merge(m, {"creator_approved": True}), True
    elif "creator_approved" in dict_keys(m):
        nca = bool(oca and nca)
        m = merge(m, {"creator_approved": nca})
    disp_s = bool(cby and opk and cby != opk)
    if (orv == "approved" or oca) and not op.admin_override:
        exp_sdig = str(old.signed_body_sha256 or signoff_dig(old.title, old.write_scope, old.member_ids, old.body))
        cur_sdig = signoff_dig(m.title, m.write_scope, m.member_ids, body)
        wk_app = bool(disp_s and actor == opk and ab_txt)
        re_app = (rv_act and nrv == "approved") or ca_act or (actor == cby and nst == "done")
        if (cur_sdig != exp_sdig or wk_app) and not re_app:
            if orv == "approved" and str(m.review_status) == "approved": nrv, m = "stale", merge(m, {"review_status": "stale"})
            if oca: nca, m = False, merge(m, {"creator_approved": False})
            m, dropped = omit(m, ("signed_body_sha256",)), dropped + ["signed_body_sha256"]
    npost = str(m.post_review_status or "not_required")
    if npost != opost:
        if opost in ("pending_review", "changes_requested") and npost == "not_required" and not op.admin_override:
            fail("工单 " + cid + " 处于 " + opost + " 完工审阅未闭环态，禁止直接置回 not_required", code="E_TICKET_STATE")
        if npost in ("approved", "changes_requested"):
            if ost not in ("done", "archived", "frozen") and not op.admin_override: fail("仅已结单工单可办理完工审阅", code="E_TICKET_STATE")
            if not hsha and not op.admin_override: fail("完工审阅须传 --expected-sha", code="E_EXPECTED_SHA_REQUIRED", input_required=True)
            if not op.admin_override and (actor == opk or act_low == "agent"): fail("工单 " + cid + " 禁止接手方或泛指 Agent 自批完工审阅", code="E_ACTOR_MISMATCH")
    if pf == "SYS" and opre == "approved":
        ows = sorted([strip(str(x)) for x in list(old.write_scope) if strip(str(x))])
        nws = sorted([strip(str(x)) for x in list(m.write_scope) if strip(str(x))])
        od, ld = str(old.dev_scope_sha256 or sc_dig(old.title, ows, old.body)), sc_dig(m.title, nws, body)
        if ows != nws or od != ld:
            if op.admin_override or pre_ok: m = merge(m, {"dev_scope_sha256": ld})
            elif hsha and str(ops.pre_review_status) == "approved":
                if actor == cby or (opk and actor == opk) or act_low == "agent": fail("SYS 工单 " + cid + " 范围漂移重批禁止创建方、接手方或泛指 Agent 自审自批", code="E_ACTOR_MISMATCH")
                if act_low not in ("user", "admin", "superadmin", "human") and any(matches(str(x), KERNEL_WS_RE) for x in nws): fail("SYS 工单 " + cid + " 范围涉及修改 kernel/runtime 源码，必须由人类亲自批签", code="E_KERNEL_SIGNOFF_REQUIRED", input_required=True)
                m = merge(m, {"dev_scope_sha256": ld})
            elif npre == "pending" and nst in ("open", "returned", "paused"):
                m, dropped = merge(omit(m, ("dev_scope_sha256",)), {"pre_review_status": "pending", "need_human": True}), dropped + ["dev_scope_sha256"]
            else: fail("SYS 工单 " + cid + " 标题、write_scope 或 §1 任务发生漂移", code="E_DEV_SCOPE_DRIFT", input_required=True)
    tag = ""
    if nst != ost and nst in DIRECT_FORBIDDEN_STS and not op.admin_override:
        fail("工单 " + cid + " 禁止经 put 直接置为受控状态 '" + nst + "'", code="E_TICKET_STATE")
    if ost != "in_progress" and nst == "in_progress":
        if ost not in ("open", "returned", "in_review") and not op.admin_override: fail("状态 '" + ost + "' 不可直接认领", code="E_TICKET_STATE")
        if (pf == "SYS" or bval(m.need_human) or m.pre_review_status in ("pending", "rejected")) and m.pre_review_status != "approved" and not op.admin_override:
            fail("工单 " + cid + " 前置审阅未通过", code="E_PRE_REVIEW_REQUIRED", input_required=True)
        if rv_res: m, tag = merge(m, {"picked_by": (opk or actor)}), "审阅通过恢复执行"
        else:
            pk = strip(str(ops.picked_by or actor)) or actor
            tgt = strip(str((old.return_to if ost == "returned" else old.to_agent) or "all"))
            if tgt not in ("", "all") and pk != tgt and not op.admin_override:
                if has_handoff:
                    m = merge(m, {"handoff_from": tgt})
                    if ost == "open": m = merge(m, {"to_agent": pk})
                else: fail("定向目标为 '" + tgt + "'，非 '" + pk + "'；如需跨主体接管请传 --expected-sha <sha16> --set takeover=true --append-body \"<接管说明>\"", code="E_TARGET_MISMATCH")
            rks = ("creator_approved", "review_status", "signed_body_sha256", "returned_by", "returned_at", "return_to", "return_reason", "reject_class")
            m, dropped = omit(merge(m, {"picked_by": pk, "picked_at": now, "review_gate": ""}), rks), dropped + list(rks)
            tag = ("跨主体接管认领 [" + tgt + " -> " + pk + "]") if (tgt not in ("", "all") and pk != tgt) else ("接单返修" if ost == "returned" else "接单开始")
        if pf == "SYS":
            if not list(m.write_scope): fail("SYS 工单缺少 write_scope", code="E_MISSING_WRITE_SCOPE")
            if not strip(str(m.start_commit)) and not op.admin_override: fail("SYS 工单缺少 start_commit", code="E_MISSING_START_COMMIT")
            if not str(m.dev_scope_sha256): m = merge(m, {"dev_scope_sha256": sc_dig(m.title, m.write_scope, body)})
    elif ost == "in_progress" and nst == "in_progress" and opk:
        want_pk = (strip(str(ops.picked_by or actor)) or actor) if ("picked_by" in ops_ks or "status" in ops_ks or tk_ov) else opk
        if want_pk != opk:
            if not op.admin_override and not has_handoff: fail("工单 " + cid + " 由 '" + opk + "' 办理中；如需跨主体接管请传 --expected-sha <sha16> --set takeover=true --append-body \"<接管说明>\"", code="E_ACTOR_MISMATCH")
            m = merge(m, {"handoff_from": opk, "picked_by": want_pk, "picked_at": now})
            if str(m.to_agent) == opk: m = merge(m, {"to_agent": want_pk})
            rks2 = ("creator_approved", "review_status", "signed_body_sha256")
            m, dropped = omit(m, rks2), dropped + list(rks2)
            tag = ("跨主体接管 [" + opk + " -> " + want_pk + "]") if not op.admin_override else ("重指派办理人 -> " + want_pk)
    elif nst == "open" and ost != "open":
        if ost == "in_progress":
            if opk and actor != opk and actor != cby and not op.admin_override and not has_handoff: fail("仅接手方、创建方或持 --expected-sha + 交接说明的接管方可释放回池", code="E_ACTOR_MISMATCH")
            if opk and actor != opk: m = merge(m, {"handoff_from": opk})
            cks = ("dev_scope_sha256", "creator_approved", "review_status", "signed_body_sha256")
            m, dropped = omit(merge(m, {"picked_by": "", "picked_at": ""}), cks), dropped + list(cks)
            tag = ("跨主体释放回池 [from " + opk + "]") if (opk and actor != opk) else "主动弃权交回"
        elif ost == "in_review":
            if not (rv_act and nrv == "approved"):
                if opk and actor != opk and actor != cby and not op.admin_override and not has_handoff: fail("仅提审接手方、创建方或持 --expected-sha 交接方可撤回审阅置回 open", code="E_ACTOR_MISMATCH")
                if opk and actor != opk: m = merge(m, {"handoff_from": opk})
                cks_ir = ("dev_scope_sha256", "creator_approved", "review_status", "signed_body_sha256")
                m, dropped = omit(merge(m, {"picked_by": "", "picked_at": "", "review_gate": "", "need_human": (pf == "SYS" and m.pre_review_status != "approved")}), cks_ir), dropped + list(cks_ir)
                tag = "撤回审阅交回"
        elif ost == "paused":
            pks = ("pause_reason", "resume_when", "paused_by", "paused_at")
            m, dropped = omit(m, pks), dropped + list(pks)
            if pf == "SYS" and not op.admin_override: m, dropped = merge(omit(m, ("dev_scope_sha256",)), {"pre_review_status": "pending", "need_human": True}), dropped + ["dev_scope_sha256"]
            tag = "恢复在途"
        elif ost in ("done", "cancelled", "archived", "frozen"):
            if opost in ("pending_review", "changes_requested") and not op.admin_override and not (hsha and (ab_txt or creason or hnote)):
                fail("工单 " + cid + " 处于完工审阅态（" + opost + "），重开须传 --expected-sha 并附说明", code="E_POST_REVIEW_PROTECTED", input_required=True)
            if opost in ("pending_review", "changes_requested"): m = merge(m, {"prior_post_review_status": opost, "post_review_policy": "required"})
            cks2 = ("closed_at", "archived_at", "dev_scope_sha256", "pause_reason", "resume_when", "creator_approved", "review_status", "signed_body_sha256", "verify_receipt", "cancelled_from")
            m, dropped = omit(merge(m, {"picked_by": "", "picked_at": "", "archived": False, "post_review_status": "not_required"}), cks2), dropped + list(cks2)
            if pf == "SYS" and not op.admin_override: m = merge(m, {"pre_review_status": "pending", "need_human": True})
            tag = "重新激活 [REOPEN]"
        elif not op.admin_override: fail("状态 '" + ost + "' 不可直接置回 open", code="E_TICKET_STATE")
    elif nst == "in_review" and ost != "in_review":
        if ost not in ("in_progress", "open") and not op.admin_override: fail("状态 " + ost + " 不可提审", code="E_TICKET_STATE")
        if ost == "in_progress" and opk and actor != opk and not op.admin_override: fail("仅接手方可提审", code="E_ACTOR_MISMATCH")
        rg = str(m.review_gate or "GATE")
        m, dropped = merge(omit(m, ("signed_body_sha256",)), {"review_gate": rg, "review_status": "pending", "need_human": not bool(m.review_mandate)}), dropped + ["signed_body_sha256"]
        tag = "提交审阅 [" + rg + "]"
    elif nst == "returned" and ost != "returned":
        if ost == "open" and (pf == "SYS" or opre == "pending") and npre != "rejected" and not op.admin_override: fail("前置审阅未处理", code="E_PRE_REVIEW_REQUIRED", input_required=True)
        rsn = strip(str(m.return_reason))
        if not rsn: fail("退回须传 return_reason", code="E_MISSING_RETURN_REASON")
        rcls = upper(strip(str(m.reject_class or "R3")))
        if rcls not in ("R1", "R2", "R3", "R4", "R5"): fail("退回性质 reject_class 须为 R1..R5", code="E_INVALID_REJECT_CLASS")
        tgt_r, cnt = strip(str(ops.return_to or opk or cby or "all")), int(old.return_count or 0) + 1
        vcnt = int(old.valid_return_count if old.valid_return_count != None else (old.return_count or 0)) + (1 if rcls in ("R3", "R4", "R5") else 0)
        fpcnt = int(old.false_positive_count or 0) + (1 if rcls == "R1" else 0)
        rks3 = ("creator_approved", "signed_body_sha256", "dev_scope_sha256", "closed_at", "archived_at")
        m, dropped = omit(merge(m, {"return_count": cnt, "valid_return_count": vcnt, "false_positive_count": fpcnt, "reject_class": rcls, "return_to": tgt_r, "return_reason": rsn, "returned_by": actor, "returned_at": now, "picked_by": "", "picked_at": "", "review_gate": "", "need_human": (vcnt >= 3), "escalate_human": (vcnt >= 3), "archived": False}), rks3), dropped + list(rks3)
        if ost == "in_review" and nrv not in ("rejected", "changes_requested"): m = merge(m, {"review_status": "changes_requested"})
        elif ost != "in_review": m, dropped = omit(m, ("review_status",)), dropped + ["review_status"]
        tag = "退回返修 [RETURN #" + str(cnt) + " (" + rcls + ") -> " + tgt_r + "]"
    elif nst == "paused" and ost != "paused":
        if ost not in ACTIVE_STS and not op.admin_override: fail("仅在途工单可暂停", code="E_TICKET_STATE")
        if pf == "MSG" and actor != cby and not op.admin_override:
            if has_takeover: m = merge(m, {"handoff_from": cby})
            else: fail("MSG 仅发起方（或持 --expected-sha + --set takeover=true 接管方）可暂停", code="E_ACTOR_MISMATCH")
        if pf != "MSG" and not op.admin_override:
            old_rt, old_to = strip(str(old.return_to)), strip(str(old.to_agent))
            ap = [cby] + ([opk] if opk else ([old_rt] if (ost == "returned" and old_rt not in ("", "all")) else ([old_to] if old_to not in ("", "all") else [])))
            if actor not in ap and not has_takeover: fail("无权暂停该工单", code="E_ACTOR_MISMATCH")
        pr, rw = strip(str(m.pause_reason)), strip(str(m.resume_when))
        if (not pr or not rw) and not op.admin_override: fail("暂停须同时提供 pause_reason 与 resume_when", code="E_MISSING_PAUSE_FIELDS")
        m, dropped = merge(omit(m, ("dev_scope_sha256",)), {"picked_by": "", "picked_at": "", "review_gate": "", "paused_by": actor, "paused_at": now}), dropped + ["dev_scope_sha256"]
        tag = "暂缓搁置（" + (pr or "admin") + "）"
    elif nst == "done" and ost != "done":
        if pf == "MSG":
            if ost not in ("open", "in_progress") and not op.admin_override: fail("MSG 不可从 " + ost + " 结单", code="E_TICKET_STATE")
            if actor != cby and not op.admin_override:
                if has_takeover: m = merge(m, {"handoff_from": cby})
                else: fail("MSG 仅发起方 '" + cby + "'（或原会话离线时持 --expected-sha + --set takeover=true 的接管方）可结单", code="E_ACTOR_MISMATCH")
        elif not op.admin_override:
            if ost not in ("in_progress", "in_review"): fail("工单 " + cid + " 须先认领后再结单", code="E_TICKET_STATE")
            disp, sub_creator = bool(cby and opk and cby != opk), bool(has_takeover and (not opk or actor != opk) and act_low != "agent")
            if ost == "in_review" and actor != cby and not sub_creator and str(m.review_status) != "approved": fail("in_review 待审工单须先审阅通过或发起方直结", code="E_TICKET_STATE")
            if disp:
                if actor not in (opk, cby) and not sub_creator: fail("无权结单", code="E_ACTOR_MISMATCH")
                if actor == cby or sub_creator:
                    m = merge(m, {"creator_approved": True})
                    if sub_creator and actor != cby: m = merge(m, {"handoff_from": cby})
                elif not (bval(m.creator_approved) or str(m.review_status) == "approved"):
                    fail("派发工单须由创建方/审阅方对当前最新交付正文签阅确认后再结单", code="E_CREATOR_SIGNOFF_REQUIRED", input_required=True)
            elif opk and actor != opk: fail("结单方须匹配接手方", code="E_ACTOR_MISMATCH")
            if (pf == "SYS" or bval(m.need_human) or m.pre_review_status in ("pending", "rejected")) and m.pre_review_status != "approved":
                fail("前置审阅未通过", code="E_PRE_REVIEW_REQUIRED", input_required=True)
            if pf == "SYS":
                if not strip(str(m.start_commit)) or not strip(str(m.finish_commit)): fail("SYS 结单须具备 start_commit 与 finish_commit", code="E_DONE_GATE_BLOCKED")
                if has_unchecked_s1(body): fail("SYS 工单 " + cid + " §1 仍有未核销任务", code="E_DONE_GATE_BLOCKED")
                if "完成反馈" not in body: fail("SYS 结单正文须附带‘完成反馈’", code="E_DONE_GATE_BLOCKED")
        rp = req_p or str(m.post_review_policy) == "required" or str(m.post_review_status) == "pending_review"
        m, dropped = merge(omit(m, ("dev_scope_sha256",)), {"post_review_status": ("pending_review" if rp else "not_required"), "closed_at": now, "archived": False, "need_human": False, "review_gate": ""}), dropped + ["dev_scope_sha256"]
        tag = ("跨主体代结单 [from " + cby + "]") if (pf == "MSG" and actor != cby and not op.admin_override) else "完成反馈与结单"
    elif nst == "cancelled" and ost != "cancelled":
        if pf == "MSG" and actor != cby and not op.admin_override:
            if has_takeover: m = merge(m, {"handoff_from": cby})
            else: fail("MSG 仅发起方（或持 --expected-sha + --set takeover=true 接管方）可取消", code="E_ACTOR_MISMATCH")
        if pf != "MSG" and not op.admin_override:
            aa = [x for x in (cby, opk) if x]
            if aa and actor not in aa and not has_takeover: fail("无权取消该工单", code="E_ACTOR_MISMATCH")
            if aa and actor not in aa and has_takeover: m = merge(m, {"handoff_from": (opk or cby)})
        pbkt = str(op.old_bucket or "active")
        if opost in ("pending_review", "changes_requested") and not op.admin_override:
            if not (hsha and (ab_txt or creason or hnote)): fail("工单 " + cid + " 处于完工审阅态（" + opost + "），取消须传 --expected-sha 并附说明", code="E_POST_REVIEW_PROTECTED", input_required=True)
            m = merge(m, {"prior_post_review_status": opost})
        elif (ost in ("done", "archived", "frozen") or pbkt in ("closed", "archive")) and not (op.has_append_body or creason) and not op.admin_override:
            fail("取消已结单或归档工单须附说明", code="E_CANCEL_NOTE_REQUIRED")
        cf_val, sks = pbkt + "/" + ost, ("pause_reason", "resume_when", "paused_by", "paused_at", "return_to", "return_reason", "dev_scope_sha256", "archived_at")
        m, dropped = omit(merge(m, {"cancelled_from": cf_val, "closed_at": now, "archived": False, "picked_by": "", "picked_at": "", "need_human": False, "review_gate": "", "post_review_status": "not_required"}), sks), dropped + list(sks)
        tag = "取消关闭 [FROM " + cf_val + "]"
    if (nst == "done" and ost != "done") or ((str(m.review_status) == "approved" or bval(m.creator_approved)) and ((rv_act and str(m.review_status) == "approved") or ca_act)):
        m = merge(m, {"signed_body_sha256": signoff_dig(m.title, m.write_scope, m.member_ids, body)})
    dtl = creason or hnote or tag
    if op.admin_override:
        otag = (tag + " [SUPER_ADMIN_OVERRIDE]") if tag else "超管应急修订 [SUPER_ADMIN_OVERRIDE]"
        body = add_dlg(body, actor, otag, (creason or hnote or otag), now)
    elif tag and not op.has_append_body: body = add_dlg(body, actor, tag, dtl, now)
    elif tag and "跨主体" in tag and op.has_append_body: body = add_dlg(body, actor, tag, (hnote or tag), now)
    return {"set": m, "unset": [k for k in dropped if k not in dict_keys(m)], "body": body}
