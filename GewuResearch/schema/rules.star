# gewu-compiled-from: blueprint.yaml | bp_sha16=8554178d32a8c06a | content_sha16=b3d5c4750525c540
"""GewuResearch starlark_lite 规则集（G01-dropzone..G06-artifacts / G04F 快轨 / M01-decision / M02-workbench / S10-system）。"""

COLD_TUP = ("superseded", "offline", "retired")
IMG_EXT = r"(?i:png|jpe?g|webp|svg|gif|bmp|avif)"
LEAK_LNK_RE = r"(?<!`)(?:!\[|(?<!!)\[)[^\]]*\]\(\s*<?(?:file://)?(?:/(?:Users|Volumes|private/var/folders|home|root)/[^\s)\"'>`]+|[A-Za-z]:[\\/][^\s)\"'>`]+)>?\s*\)"
RAW_IMG_RE = r"(?<!`)!\[[^\]]*\]\(\s*(?!https?://|data:|(?:\.\./)*S10-system/assets/)[^)\s`]+\.(?i:png|jpe?g|webp|svg|gif|bmp)\b[^)`]*\)"
MD_SRC_IMG_RE = r"(?<!`)!\[[^\]]*\]\(\s*(?:\./)?(?:\.\./)*S10-system/assets/[^)\s\"']+\." + IMG_EXT + r"(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)"
DVJS_FENCE_RE = r"(?im)^ {0,3}(?:`{3,}|~{3,})\s*dataviewjs\b"
LEG_AST_RE = r"(?<!`)\]\(\s*(?:\./)?(?:\.\./)*(?:20-assets|90-system/assets)/[^)\s\"'`]+"
DOC_AST_RE = r"(?:\]\(\s*(?:\.\./)*|!\[\[)S10-system/assets/[^/\s)\"'\]]+/"
G1_BAD_RE = r"(?<!`)(?:!\[[^\]]*\]\(\s*(?!https?://|data:|(?:\.\./)*S10-system/assets/)[^)\s`]+\.(?i:png|jpe?g|webp|svg|gif|bmp)\b|\]\(\s*(?:<?(?:file://|/(?:Users|Volumes|private/var/folders|home|root)/|[A-Za-z]:[\\/])|(?:\./)?(?:\.\./)*(?:20-assets|90-system/assets)/))"
AST_SC_RE = r"(?m)^assets_dir=[0-9a-f]{16}$"
SLC_SC_RE = r"(?m)^slices_dir=[0-9a-f]{16}$"
BARE_SRC_REF_RE = r"(?m)^SRC-(?:[0-9]{4,}|[0-9a-f]{6,12})(?:#(?!S\d{4,}).*)?$"
BARE_SRC_WL_RE = r"(?m)^SRC-(?:[0-9]{4,}|[0-9a-f]{6,12})(?:-(?!TOC$|S\d{4,}$).*)?$"
FENCE_RE = r"(?m)^( {0,3}(?:`{3,}[^`\n]*|~{3,}[^\n]*))$"
ICODE_RE = r"(`{3}[^`\n]+`{3}|`{2}[^`\n]+`{2}|`[^`\n]+`)"
MMD_HDR_RE = r"^(?:flowchart(?:\s+(?:TB|TD|BT|RL|LR))?|graph(?:\s+(?:TB|TD|BT|RL|LR))?|sequenceDiagram|stateDiagram-v2|stateDiagram|architecture-beta|C4Context|C4Container|C4Component|C4Dynamic|C4Deployment|erDiagram|classDiagram)(?:\s|$)"
MMD_TAG_RE = r"<(/?)([A-Za-z][A-Za-z0-9-]*(?:\s[^>]*)?)>"
FLOW_PAR_RE = r"[A-Za-z0-9_]\[[^\]\"\n]*\([^\]\"\n]*\]"
FAST_SRC_RE = r"(?m)(?:^ {4,}(?:`{3,}|~{3,})|\[\[|\{\{|<!--\s*gewu:auto:|!\[[^\]]*\]\(|\]\(\s*<?(?:file://|/(?:Users|Volumes|private/var/folders|home|root)/|[A-Za-z]:[\\/])|(?<![A-Za-z0-9_.-])/(?:Users|Volumes|private/var/folders)/|(?<![A-Za-z0-9_])[A-Za-z]:[\\/](?i:Users)[\\/]|^ {0,3}(?:`{3,}|~{3,})\s*(?i:mermaid|dataviewjs)\b)"
HIT_RE = r"(?:\[\[|\{\{|<!--\s*gewu:auto:|!\[|\]\(\s*<?(?:file://|/|[A-Za-z]:))"

def slugify(t):
    c = strip(re_sub(r"-{2,}", "-", re_sub(r"\s+", "-", re_sub(r'[\\/:*?"<>|#^\[\]\x00-\x1f]+', "-", strip(str(t))))), "-.")
    if len(c) > 36:
        c = rstrip(re_sub(r"(?s)^(.{36}).*$", r"\1", c), "-.")
    return c if c else "untitled"

def norm_card_assets(card, op, base_up, wiki_img=False):
    b = card.body
    if (not matches(b, "S10-system/assets/")) and (not matches(b, "90-system/assets/")) and (not matches(b, "20-assets/")):
        return b
    up = base_up + ("../" if (card.status in COLD_TUP) else "")
    doc_d = card.id
    cid_q = re_sub(r"([.^$*+?{}\[\]\\|()])", r"\\\1", card.id)
    cid_pat = cid_q + r"(?:-[^/\s)\"']+)?"
    cid_wpat = cid_q + r"(?:-[^/\]|#\n]+)?"
    if wiki_img:
        b = re_sub(r"`?!\[[^\]]*\]\(\s*(?:\./)?(?:\.\./)*(?:(?:S10|90)-system/assets/" + cid_pat + r"|20-assets/" + cid_q + r")/([^)\s\"']+\." + IMG_EXT + r")(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)`?", r"![[S10-system/assets/" + doc_d + r"/\1]]", b)
        b = re_sub(r"`?!\[[^\]]*\]\(\s*(?:\./)?(?:\.\./)*(?:S10|90)-system/assets/([^/\s)\"']+)/([^)\s\"']+\." + IMG_EXT + r")(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)`?", r"![[S10-system/assets/\1/\2]]", b)
        b = re_sub(r"!\[\[(?:\./)?(?:\.\./)*(?:(?:S10|90)-system/assets/" + cid_wpat + r"|20-assets/" + cid_q + r")/([^\]|#\n]+\." + IMG_EXT + r")(?:\|[^\]\n]*)?\]\]", r"![[S10-system/assets/" + doc_d + r"/\1]]", b)
        b = re_sub(r"!\[\[(?:\./)?(?:\.\./)*(?:S10|90)-system/assets/([^/\]|#\n]+)/([^\]|#\n]+\." + IMG_EXT + r")(?:\|[^\]\n]*)?\]\]", r"![[S10-system/assets/\1/\2]]", b)
    b = re_sub(r"(\]\(\s*)(?:\./)?(?:\.\./)*(?:(?:S10|90)-system/assets/" + cid_pat + r"|20-assets/" + cid_q + r")/", r"\g<1>" + up + "S10-system/assets/" + doc_d + "/", b)
    return re_sub(r"(\]\(\s*)(?:\.\./)*(?:S10|90)-system/assets/", r"\g<1>" + up + "S10-system/assets/", b)

def clean_span(tok):
    if not matches(tok, HIT_RE):
        return tok
    if matches(tok, r"\|") and matches(tok, r"\[\[[^\[\]\n]*\|"):
        rows = []
        for ln in split(tok, "\n"):
            if starts_with(lstrip(ln), "|") and matches(ln, r"\[\["):
                ln = re_sub(r"!\[\[([^\[\]\n|\\]+)\|([^\[\]\n]+)\]\]", r"![[\1\\|\2]]", ln)
                ln = re_sub(r"(?<!!)\[\[([^\[\]\n|\\]+)\|([^\[\]\n]+)\]\]", r"[[\1\\|\2]]", ln)
            rows = rows + [ln]
        tok = join("\n", rows)
    tok = re_sub(r"<!--\s*gewu:auto:(start|end)\s*-->", r"`<!-- gewu:auto:\1 -->`", tok)
    tok = re_sub(r"\{\{(?!id\}\}|title\}\})([^{}\n]+)\}\}", r"`{{\1}}`", tok)
    tok = re_sub(r"!\[\[(?!S10-system/assets/[^\]\n]+\." + IMG_EXT + r"(?:\|[^\]\n]*)?\]\])([^\[\]\n]+)\]\]", r"`![[\1]]`", tok)
    tok = re_sub(r"(?<!!)\[\[([^\[\]\n]+)\]\]", r"`` [[\1]] ``", tok)
    tok = re_sub(RAW_IMG_RE, r"`\g<0>`", tok)
    return re_sub(LEAK_LNK_RE, r"`\g<0>`", tok)

def clean_prose(chunk):
    if not matches(chunk, HIT_RE): return chunk
    out, in_c = [], False
    for pt in split(re_sub(ICODE_RE, "\u001e\\1\u001e", replace(chunk, "\u001e", "")), "\u001e"):
        if in_c:
            if starts_with(pt, "`") and (not starts_with(pt, "``")) and matches(pt, r"\[\[[^`\[\]\n]+\]\]"):
                pt = re_sub(r"^`(.*)`$", r"`` \1 ``", pt)
            out = out + [pt]
        else: out = out + [clean_span(pt)]
        in_c = not in_c
    return join("", out)

def fmt_mmd(oh, omk, mb, cl):
    imk = replace(oh, lstrip(oh), omk, 1)
    cb = re_sub(MMD_TAG_RE, r"‹\1\2›", re_sub(r"(?i)<br\s*/?>", " / ", mb))
    fs = ""
    for rl in lines(cb):
        s = strip(rl)
        if s and not starts_with(s, "%%"):
            fs = s
            break
    if (not fs) or (not matches(fs, MMD_HDR_RE)) or ((starts_with(lower(fs), "flowchart") or starts_with(lower(fs), "graph")) and matches(cb, FLOW_PAR_RE)):
        return imk + "text\n" + mb + cl
    return oh + "\n" + cb + cl

def xform_src(body, prose_only):
    segs = split(re_sub(FENCE_RE, "\u001f\\1", replace(body, "\u001f", "")), "\u001f")
    if len(segs) == 1: return body if prose_only else clean_prose(body)
    out, first, omk, oh, is_m, is_dv, cbuf = [], True, "", "", False, False, []
    for seg in segs:
        if first:
            first, out = False, out + [seg if prose_only else clean_prose(seg)]
            continue
        hdr, nl = split(seg, "\n")[0], matches(seg, "\n")
        aft, st = (replace(seg, hdr + "\n", "", 1) if nl else ""), lstrip(hdr)
        if omk == "":
            omk = re_findall(r"^(?:`{3,}|~{3,})", st)[0]
            inf = lower(strip(replace(st, omk, "", 1)))
            oh, is_m, is_dv, cbuf = hdr, (inf == "mermaid" or starts_with(inf, "mermaid ")), (inf == "dataviewjs" or starts_with(inf, "dataviewjs ")), [aft]
        else:
            sc = strip(hdr)
            if starts_with(sc, omk[0]) and len(sc) >= len(omk) and (not strip(replace(sc, omk[0], ""))):
                cb = join("", cbuf)
                if not prose_only: out = out + [fmt_mmd(oh, omk, cb, hdr) if is_m else ((replace(oh, lstrip(oh), omk, 1) + "text\n" + cb + hdr) if is_dv else (oh + "\n" + cb + hdr))]
                if nl: out = out + [("\n" + aft) if prose_only else ("\n" + clean_prose(aft))]
                omk, oh, is_m, is_dv, cbuf = "", "", False, False, []
            else: cbuf = cbuf + [hdr + ("\n" + aft if nl else "")]
    if omk != "" and (not prose_only):
        cb, ca = join("", cbuf), "\n" + replace(oh, lstrip(oh), omk, 1)
        out = out + [fmt_mmd(oh, omk, cb, ca) if is_m else ((replace(oh, lstrip(oh), omk, 1) + "text\n" + cb + ca) if is_dv else (oh + "\n" + cb + ca))]
    return join("", out)

PRJ_DV_SEC = (
    "```dataviewjs\n"
    + "const base = dv.current().file.folder;\n"
    + "const pages = dv.pages('\"' + base + '\"').where(p => !p.file.path.includes(\"/_inactive/\") && !p.file.path.includes(\"/G03-slices/\") && !p.file.path.includes(\"/G01-dropzone/\") && !p.file.path.includes(\"/S10-system/\") && p.status !== \"retired\").array();\n"
    + "const inDir = (p, sub) => p.file.folder === base + \"/\" + sub || p.file.folder.startsWith(base + \"/\" + sub + \"/\");\n"
    + "const docLink = p => p.title ? dv.fileLink(p.file.path, false, String(p.title)) : p.file.link;\n"
    + "const fmtDate = p => {\n"
    + "  const d = p.updated_at ? (typeof p.updated_at.toFormat === \"function\" ? p.updated_at : dv.date(String(p.updated_at))) : null;\n"
    + "  return d ? d.toFormat(\"yyyy-MM-dd\") : p.file.mtime.toFormat(\"yyyy-MM-dd\");\n"
    + "};\n"
    + "const byRound = (a, b) => String(a.round ?? \"\").localeCompare(String(b.round ?? \"\")) || a.file.name.localeCompare(b.file.name);\n"
    + "const byName = (a, b) => a.file.name.localeCompare(b.file.name);\n"
    + "const secs = [\n"
    + "  [\"G02-source（来源与问询）\", \"G02-source\", [\"编号\", \"文档\", \"类型\", \"状态\", \"审批/已读\", \"更新时间\"], p => [p.id ?? \"\", docLink(p), p.object_type ?? \"\", p.status ?? \"\", p.review_by ?? \"\", fmtDate(p)], byName],\n"
    + "  [\"G04-atoms（认识论原子）\", \"G04-atoms\", [\"编号\", \"文档\", \"认识论\", \"状态\", \"审批/已读\", \"更新时间\"], p => [p.id ?? \"\", docLink(p), p.epistemic_type ?? \"\", p.status ?? \"\", p.review_by ?? \"\", fmtDate(p)], byName],\n"
    + "  [\"G05-moc（概念地图）\", \"G05-moc\", [\"编号\", \"文档\", \"覆盖领域\", \"状态\", \"审批/已读\", \"更新时间\"], p => [p.id ?? \"\", docLink(p), p.coverage_domain ?? \"\", p.status ?? \"\", p.review_by ?? \"\", fmtDate(p)], byName],\n"
    + "  [\"G06-artifacts（成果物与图解）\", \"G06-artifacts\", [\"编号\", \"文档\", \"框架/类型\", \"状态\", \"审批/已读\", \"更新时间\"], p => [p.id ?? \"\", docLink(p), p.report_framework ?? p.figure_kind ?? \"\", p.status ?? \"\", p.review_by ?? \"\", fmtDate(p)], byRound],\n"
    + "  [\"M01-decision（冲突裁决）\", \"M01-decision\", [\"文档\", \"状态\", \"更新时间\"], p => [docLink(p), p.status ?? \"\", fmtDate(p)], byName],\n"
    + "  [\"M02-workbench（人类工作台）\", \"M02-workbench\", [\"文档\", \"子目录\", \"修改时间\"], p => [docLink(p), p.file.folder === base + \"/M02-workbench\" ? \"-\" : p.file.folder.slice((base + \"/M02-workbench/\").length), p.file.mtime.toFormat(\"yyyy-MM-dd HH:mm\")], (a, b) => a.file.path.localeCompare(b.file.path)],\n"
    + "];\n"
    + "for (const [title, sub, cols, rowFn, cmp] of secs) {\n"
    + "  const rows = pages.filter(p => inDir(p, sub)).sort(cmp);\n"
    + "  if (!rows.length) continue;\n"
    + "  dv.header(3, title);\n"
    + "  dv.table(cols, rows.map(rowFn));\n"
    + "}\n"
    + "```"
)

def has_prj_dv(body):
    if not matches(body, r"(?m)^```dataviewjs\b"):
        return False
    first = True
    for blk in split(body, "```dataviewjs"):
        if first:
            first = False
            continue
        code = split(blk, "```")[0]
        if matches(code, "G02-source") and (matches(code, "G06-artifacts") or matches(code, "G07-artifacts")):
            return True
    return False

def before_put_project(old, card, actor, op, dicts):
    b = rstrip(card.body)
    if has_prj_dv(b):
        return {}
    b = rstrip(re_sub(r"(?s)\n*##\s+(?:\d+\.\s+)?课题文档索引\b.*$", "", b))
    nums = re_findall(r"(?m)^##\s+(\d+)\.\s+", b)
    hdr = "## " + str(len(nums) + 1) + ". 课题文档索引" if len(nums) > 0 else "## 课题文档索引"
    return {"body": ((b + "\n\n") if b else "") + hdr + "\n\n" + PRJ_DV_SEC + "\n"}

def before_put_source(old, card, actor, op, dicts):
    nb = norm_card_assets(card, op, "../", True)
    if len(nb) <= 2000000 and matches(nb, FAST_SRC_RE):
        nb = xform_src(re_sub(r"(?m)^ {4,}((?:`{3,}|~{3,})[^\n]*)$", r"   \1", nb), False)
        nb = re_sub(r"(?<![A-Za-z0-9_.-])/(Users|Volumes|private/var/folders)/", r"/‹\1›/", nb)
        nb = re_sub(r"(?<![A-Za-z0-9_])([A-Za-z]:[\\/])(?i:Users)([\\/])", r"\1‹Users›\2", nb)
    return {"body": nb} if nb != card.body else {}

def has_fig_img(body, ap):
    q = re_sub(r"([.^$*+?{}\[\]\\|()])", r"\\\1", ap)
    return matches(body, r"!\[\[" + q + r"(?:\|[^\]\n]*)?\]\]") or matches(body, r"(?<!`)!\[[^\]]*\]\(\s*(?:\./)?(?:\.\./)*" + q + r"(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)")

def before_put_figure(old, card, actor, op, dicts):
    nb = norm_card_assets(card, op, "../")
    ap = strip(str(card.asset_path or ""))
    patch = {}
    if ap and (not starts_with(ap, "S10-system/assets/")):
        fn = split(replace(ap, "\\", "/"), "/")[-1]
        ap = "S10-system/assets/" + card.id + "/" + fn
        patch = merge(patch, {"set": {"asset_path": ap}})
    if ap and starts_with(ap, "S10-system/assets/") and (card.status not in COLD_TUP) and (not has_fig_img(nb, ap)):
        lbl = strip(re_sub(r"[\|\[\]\r\n]+", " ", str(card.title or "")))
        emb = "![[" + ap + ("|" + lbl if lbl else "") + "]]"
        ls = lines(nb)
        if len(ls) > 0 and starts_with(ls[0], "# "):
            rest = lstrip(replace(nb, ls[0], "", 1))
            nb = ls[0] + "\n\n" + emb + ("\n\n" + rest if rest else "\n")
        else:
            nb = emb + ("\n\n" + lstrip(nb) if strip(nb) else "\n")
    if nb != card.body:
        patch = merge(patch, {"body": nb})
    return patch

def before_put_artifact(old, card, actor, op, dicts):
    nb = norm_card_assets(card, op, "../")
    return {"body": nb} if nb != card.body else {}

def chk_pure_assets(card, label, wiki_img=False):
    b = card.body
    if wiki_img:
        check(not matches(b, DVJS_FENCE_RE), label + " 来源卡正文禁止可执行 dataviewjs 围栏（须降级为 text）：" + card.id)
    if matches(b, G1_BAD_RE) or (wiki_img and matches(b, MD_SRC_IMG_RE)):
        pr = b if len(b) > 2000000 else xform_src(b, True)
        check(not matches(pr, LEAK_LNK_RE), label + " 正文禁止未脱敏宿主机文件链接：" + card.id)
        check(not matches(pr, LEG_AST_RE), label + " 禁止引用旧附件目录，请统一归档至 S10-system/assets/{id}/：" + card.id)
        check(not matches(pr, RAW_IMG_RE), label + " 正文存在未归档至 S10-system/assets/ 的本地图片路径：" + card.id)
        if wiki_img:
            check(not matches(pr, MD_SRC_IMG_RE), label + " 归档图片须使用 ![[S10-system/assets/{id}/{file}]] 双链嵌入：" + card.id)

def invariant_project(card, dicts):
    check(has_prj_dv(card.body), "PRJ 课题清单须包含基于 dataviewjs 的 G02-G06 / M01 / M02 按需文档索引：" + card.id)

def invariant_source(card, dicts):
    chk_pure_assets(card, "SRC", True)

def invariant_figure(card, dicts):
    chk_pure_assets(card, "FIG")
    ap = strip(str(card.asset_path or ""))
    check((not ap) or starts_with(ap, "S10-system/assets/"), "FIG asset_path 须位于 S10-system/assets/{id}/：" + card.id)
    if ap and starts_with(ap, "S10-system/assets/") and (card.status not in COLD_TUP):
        check(has_fig_img(card.body, ap), "FIG 图解卡正文须嵌入 asset_path 对应图片（![[" + ap + "]]）：" + card.id)

def invariant_artifact(card, dicts):
    check(not matches(card.body, dicts.methodology.placeholder_regex) and len(strip(card.body)) >= 20, "ART 交付物正文禁止空壳或待补充占位符")
    check(card.report_framework in dicts.methodology.report_frameworks, "交付物框架须在受控词表内")
    if card.report_framework != "adopted_note":
        check(not matches(card.body, dicts.methodology.ceremony_ban_regex), "研报禁止人类官僚审批仪式段落")
    chk_pure_assets(card, "ART")

def sid_map(cards):
    m = {}
    for src in cards.source:
        if src.attachments.slices_dir:
            m = merge(m, {src.id: True})
    return m

def chk_slice_refs(c, smap):
    if len(smap) == 0:
        return
    for r in list(c.upstream_ids or ()) + list(c.source_citations or ()):
        if r:
            br = split(r, "#")[0]
            if br in smap and ((r == br) or (not matches(r, "^" + br + r"#S\d{4,}"))):
                fail("卡片 " + c.id + " 引用来源须精确到切片 " + br + "#Sxxxx：" + r, blame=[c.id])
    for wt in c.wikilink_targets:
        if wt in smap:
            fail("卡片 " + c.id + " 禁止双链完整原件 [[" + wt + "]]，请改引切片 [[" + wt + "-Sxxxx]]", blame=[c.id])
        elif starts_with(wt, "SRC-") and (not matches(wt, r"-(?:TOC|S\d{4,})$")):
            pts = split(wt, "-")
            if len(pts) >= 3 and (pts[0] + "-" + pts[1]) in smap:
                fail("卡片 " + c.id + " 禁止双链完整原件 [[" + wt + "]]", blame=[c.id])

def has_bare_src(c):
    return matches(c.source_citations, BARE_SRC_REF_RE) or matches(c.upstream_ids, BARE_SRC_REF_RE) or matches(c.wikilink_targets, BARE_SRC_WL_RE)

def chk_src_body(src):
    if src.status in COLD_TUP:
        return
    check((not src.index_candidate) and ("index_candidate" not in src.tags), "目录候选页不得混入 G02-source：" + src.id, blame=[src.id])
    b = src.body
    check(not matches(b, DVJS_FENCE_RE), "G02 来源正文禁止可执行 dataviewjs 围栏（须降级为 text）：" + src.id, blame=[src.id])
    if matches(b, G1_BAD_RE) or matches(b, MD_SRC_IMG_RE):
        pr = b if len(b) > 2000000 else xform_src(b, True)
        check(not matches(pr, LEAK_LNK_RE), "G02 来源正文禁止未脱敏宿主机链接：" + src.id, blame=[src.id])
        check(not matches(pr, LEG_AST_RE), "G02 来源禁止引用旧附件目录，须归入 S10-system/assets/{id}/：" + src.id, blame=[src.id])
        check(not matches(pr, RAW_IMG_RE), "G02 来源正文存在未入库本地图片：" + src.id, blame=[src.id])
        check(not matches(pr, MD_SRC_IMG_RE), "G02 来源归档图片须使用 ![[S10-system/assets/{id}/{file}]] 双链嵌入：" + src.id, blame=[src.id])

def chk_src_slices(src):
    if src.status in COLD_TUP:
        return
    idx = src.attachments.slices_dir
    check(idx and matches(src.sidecar_shas, SLC_SC_RE) and idx.source_id == src.id and lower(idx.edition_sha16) == src.body_sha256 and (not idx.truncated) and idx.total_lines >= 1 and idx.covered_lines == idx.total_lines and len(idx.slices) == idx.slice_count and idx.slice_count >= 1, "G03 来源缺少 G03-slices 切片目录、正文已变更或行覆盖不全：" + src.id, blame=[src.id])

def chk_src_assets(src):
    if src.status in COLD_TUP:
        return
    if src.asset_count or matches(src.body, DOC_AST_RE):
        check(matches(src.sidecar_shas, AST_SC_RE), "G03 含图来源须挂载 --attach assets_dir=... 归入 S10-system/assets/：" + src.id, blame=[src.id])

def gate_g01(cards):
    check(len(cards.source) >= 1, "G01 尚未受理入库任何来源文档（SRC）：请先将原件放入 G01-dropzone/ 转译入库，或经网页抓取/对话来源入账至少 1 张 SRC 卡后再推进 G01")

def gate_g02(cards):
    for src in cards.source:
        chk_src_body(src)

def gate_g03(cards):
    for src in cards.source:
        chk_src_slices(src)
        chk_src_assets(src)

def gate_g04(cards):
    sm = None
    for atm in cards.atomic:
        if has_bare_src(atm):
            if sm == None: sm = sid_map(cards)
            chk_slice_refs(atm, sm)

def gate_g04f(cards):
    sm = None
    for iq in cards.inquiry:
        if has_bare_src(iq):
            if sm == None: sm = sid_map(cards)
            chk_slice_refs(iq, sm)

def gate_g05(cards):
    sm = None
    for moc in cards.moc:
        if has_bare_src(moc):
            if sm == None: sm = sid_map(cards)
            chk_slice_refs(moc, sm)

def gate_g06(cards, pkg):
    if pkg.report_framework != "adopted_note" and has_bare_src(pkg):
        chk_slice_refs(pkg, sid_map(cards))
    ref_sids = {}
    for c in [pkg] + list(pkg.all_members or ()):
        for r in list(c.upstream_ids or ()) + list(c.source_citations or ()):
            if r:
                br = split(r, "#")[0]
                if starts_with(br, "SRC-"):
                    ref_sids = merge(ref_sids, {br: True})
    if len(ref_sids) > 0:
        for src in cards.source:
            if src.id in ref_sids:
                chk_src_body(src)
                chk_src_slices(src)
                chk_src_assets(src)

def require_pkg_evidence_table(pkg):
    check(len(pkg.tables) >= 1, "交付包须包含至少 1 张证据对比或核查表：" + pkg.id, blame=[pkg.id])
