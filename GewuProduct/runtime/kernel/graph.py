"""Stateless dual-granularity (card + #anchor/#subitem 16-hex) causal graph, :memory: FTS5 search & usecase matcher."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

from .codec import AttrDict, iter_markdown_lines, sha256_16
from .expr import ExprError, eval_expr

# Invalidated/dead statuses (citing them triggers STALE; gates exclude them). "archived" is settled historical archive, NOT cold.
COLD_STATUSES = frozenset({"declined", "offline", "superseded", "retired"})
_SEL_RE = re.compile(r"^([a-z][a-z0-9_]*)(?:\[status=([a-z0-9_|]+)\])?$")
_TOK_RE = re.compile(r"[A-Za-z0-9_#-]+|[\u4e00-\u9fff]+")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_LINE_SPAN_RE = re.compile(r":L\d+(?:-L?\d+)?$")
_LINE_SPAN_TAIL_RE = re.compile(r":L([^\s:#]*)$")
_CARD_PREFIX_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_]{0,15}-(?:[0-9]{4,}|[0-9a-f]{6,12}))(?=$|[^0-9A-Za-z])")


@dataclass(frozen=True)
class FreshnessStatus:
    card_id: str
    is_stale: bool
    reasons: List[str]


def _strip_dot_slash(raw: str) -> str:
    text = raw.strip()
    while text.startswith("./"):
        text = text[2:]
    return text


def validate_citation_ref(raw: Any) -> Tuple[str, str, Optional[str]]:
    """Validate and split a citation token into (target_token, anchor_without_linespan, error)."""
    rs = str(raw or "").strip()
    if not rs:
        return "", "", None
    if "#" in rs:
        ut, ua = (rs.split("#", 1) + [""])[:2]
    else:
        ut, ua = rs, ""
    ut, ua = ut.strip(), ua.strip()
    mt = _LINE_SPAN_TAIL_RE.search(ua)
    if mt is not None:
        ms = re.fullmatch(r"(\d+)(?:-L?(\d+))?", mt.group(1))
        if not ms:
            return ut, ua, f"行号后缀 ':L{mt.group(1)}' 格式非法（标准格式：:L12 或 :L12-L24）"
        ls = int(ms.group(1))
        le = int(ms.group(2)) if ms.group(2) is not None else ls
        if ls < 1 or le < ls:
            return ut, ua, f"行号区间 ':L{mt.group(1)}' 须满足 1 <= 起始行 <= 结束行"
        ua = ua[: mt.start()].strip()
        if not ua:
            return ut, "", "指定行号区间时须同时指明切片或章节锚点（如 #S0001:L12-L24）"
    return ut, ua, None


def parse_citation_ref(raw: Any) -> Tuple[str, str]:
    """Parse a citation reference into (target_token, anchor)."""
    ut, ua, err = validate_citation_ref(raw)
    return (ut, _LINE_SPAN_RE.sub("", ua)) if err else (ut, ua)


def extract_subitem_hashes(
    raw: Any,
    card_id: str = "",
    *,
    items_key: str = "items",
    id_key: str = "id",
    sha_key: str = "sha16",
    text_key: str = "text",
) -> Dict[str, str]:
    """Extract subitem_id -> 16-hex SHA mapping from a declared subitem index JSON payload."""
    out: Dict[str, str] = {}
    try:
        obj = json.loads(raw.decode("utf-8-sig") if isinstance(raw, (bytes, bytearray)) else str(raw))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return out
    if not isinstance(obj, dict):
        return out
    items = obj.get(items_key) if isinstance(obj.get(items_key), list) else []
    for it in items:
        if not isinstance(it, dict) or not it.get(id_key):
            continue
        sid = str(it[id_key]).strip().lstrip("#")
        sh = str(it.get(sha_key) or "").strip()[:16]
        if not sh and text_key and it.get(text_key) is not None:
            sh = sha256_16(str(it[text_key]))
        if sid and len(sh) == 16:
            out[sid] = sh
            if "#" in sid and sid.split("#", 1)[1].strip():
                out.setdefault(sid.split("#", 1)[1].strip(), sh)
            if card_id and sid.startswith(f"{card_id}-") and sid[len(card_id) + 1 :].strip():
                out.setdefault(sid[len(card_id) + 1 :].strip(), sh)
            anc_s = str(it.get("anchor") or "").strip().lstrip("#")
            if anc_s:
                out.setdefault(anc_s, sh)
    return out


def package_member_fields(sp: Optional[Mapping[str, Any]]) -> Tuple[str, ...]:
    """Return declared package membership reference field names from package_policy."""
    if not isinstance(sp, Mapping):
        return ()
    pp = sp.get("package_policy")
    if isinstance(pp, Mapping) and isinstance(pp.get("member_fields"), list):
        return tuple(dict.fromkeys(str(x).strip() for x in pp["member_fields"] if str(x).strip()))
    if sp.get("role") == "package":
        return ("member_ids",)
    return ()


def select_attachment_tmpl(
    acfg: Mapping[str, Any],
    meta: Mapping[str, Any],
    dicts: Optional[Mapping[str, Any]] = None,
) -> str:
    """Evaluate optional when_paths rules on an attachment config, falling back to path."""
    wpaths = acfg.get("when_paths")
    if isinstance(wpaths, list) and wpaths:
        proxy = AttrDict(meta)
        ctx = {"card": proxy, "dicts": dicts or AttrDict()}
        for wp in wpaths:
            if not isinstance(wp, Mapping) or not wp.get("when") or not wp.get("path"):
                continue
            try:
                if eval_expr(str(wp["when"]), ctx, auto_blame=False).passed:
                    return str(wp["path"])
            except ExprError:
                continue
    return str(acfg.get("path") or "")


def _append_sec_re(append_section: str) -> Optional[re.Pattern[str]]:
    match = re.match(r"^(#{1,6})\s+(?:(\d+)[ .、．]*\s*)?(.+?)\s*$", str(append_section or "").strip())
    if not match:
        return None
    if match.group(2):
        pat = (
            rf"^{re.escape(match.group(1))}[ \t]+{re.escape(match.group(2))}"
            rf"(?:[ .、．]*[ \t]+|[ .、．]+){re.escape(match.group(3))}\b"
        )
    else:
        pat = rf"^{re.escape(match.group(1))}[ \t]+{re.escape(match.group(3))}\s*$"
    return re.compile(pat, re.M)


def core_body_for_freshness(body: str, append_section: str = "") -> str:
    """Return card body prefix preceding any append-only trailing section."""
    sre = _append_sec_re(append_section)
    if sre is None or not sre.search(body):
        return body
    out: List[str] = []
    for _, line, is_delim, in_fence, _ in iter_markdown_lines(body):
        if not is_delim and not in_fence and sre.match(line):
            break
        out.append(line)
    res = "\n".join(out).rstrip()
    return (res + "\n") if res else ""


def _tokens(text: str) -> List[str]:
    """Tokenize ASCII identifiers/words and CJK bigrams (plus single CJK chars when alone)."""
    out: List[str] = []
    for match in _TOK_RE.finditer(text):
        tok = match.group(0)
        if re.fullmatch(r"[\u4e00-\u9fff]+", tok):
            if len(tok) >= 2:
                out.extend(tok[i : i + 2] for i in range(len(tok) - 1))
                if len(tok) >= 3:
                    out.append(tok)
            else:
                out.append(tok)
        else:
            out.append(tok.lower())
    return list(dict.fromkeys(out))


def _cjk_fts_text(text: str) -> str:
    """Augment text with space-separated CJK bigrams so SQLite FTS5 unicode61 indexes Chinese terms."""
    if not text:
        return ""
    bigrams: List[str] = []
    for match in _CJK_RUN_RE.finditer(text):
        run = match.group(0)
        bigrams.extend(run[i : i + 2] for i in range(len(run) - 1))
    if not bigrams:
        return text
    return f"{text}\n{' '.join(bigrams)}"


def _fts_sanitize_token(token: str) -> str:
    return re.sub(r'["\'^*()-]', " ", token).strip()


def _build_fts_queries(query: str) -> Tuple[str, str]:
    """Build (strict_and_query, relaxed_or_query) for FTS5 MATCH."""
    clauses: List[str] = []
    all_terms: List[str] = []
    for part in query.split():
        part_terms: List[str] = []
        for match in _TOK_RE.finditer(part):
            tok = match.group(0)
            if re.fullmatch(r"[\u4e00-\u9fff]+", tok):
                sub = [tok[i : i + 2] for i in range(len(tok) - 1)] if len(tok) >= 2 else [tok]
            else:
                sub = [tok.lower()]
            for item in sub:
                clean = _fts_sanitize_token(item)
                if clean:
                    part_terms.append(f'"{clean}"')
                    all_terms.append(f'"{clean}"')
        if part_terms:
            part_terms = list(dict.fromkeys(part_terms))
            clauses.append("(" + " AND ".join(part_terms) + ")" if len(part_terms) > 1 else part_terms[0])
    all_terms = list(dict.fromkeys(all_terms))
    and_q = " AND ".join(clauses) if len(clauses) > 1 else (clauses[0] if clauses else "")
    or_q = " OR ".join(all_terms)
    return and_q, or_q


class CausalGraph:
    """Stateless causal graph for freshness propagation, coverage checks, and FTS5 search."""

    def __init__(
        self,
        domain_cfg: Dict[str, Any],
        cards: Dict[str, Any],
        *,
        purged_receipts: Optional[Mapping[str, Any]] = None,
        scope_root: Optional[Path] = None,
        subitem_hashes_by_card: Optional[Mapping[str, Mapping[str, str]]] = None,
    ) -> None:
        self.cfg = domain_cfg
        self.cards = cards
        self.objects = dict(domain_cfg.get("objects") or {})
        self.dicts = domain_cfg.get("dicts") or AttrDict()
        self.purged_receipts = dict(purged_receipts or {})
        self.scope_root = scope_root
        self._subitem_cache: Dict[str, Dict[str, str]] = {
            str(k): dict(v) for k, v in (subitem_hashes_by_card or {}).items()
        }
        self.stem_to_id: Dict[str, str] = {}
        self.upstream_edges: Dict[str, Set[str]] = {cid: set() for cid in cards}
        self.downstream_edges: Dict[str, Set[str]] = {cid: set() for cid in cards}
        self._formal_up: Dict[str, Set[str]] = {cid: set() for cid in cards}
        self._fresh_cache: Dict[str, FreshnessStatus] = {}

        for cid in sorted(cards):
            self.stem_to_id[cid] = cid
        for cid, card in sorted(cards.items()):
            self.stem_to_id.setdefault(PurePosixPath(card.rel_path).stem, cid)
            if card.meta.get("uid"):
                self.stem_to_id.setdefault(str(card.meta["uid"]), cid)
        for cid, card in sorted(cards.items()):
            for alias in card.meta.get("aliases") or []:
                self.stem_to_id.setdefault(str(alias), cid)
        for pid in sorted(self.purged_receipts):
            self.stem_to_id.setdefault(pid, pid)

        for cid, card in cards.items():
            for fn in self._cite_fields(card.object_type):
                for raw in card.meta.get(fn) or []:
                    utok, _ = parse_citation_ref(raw)
                    uid = self.resolve_card_token(utok)
                    if uid and uid in cards and uid != cid:
                        self.upstream_edges[cid].add(uid)
                        self.downstream_edges[uid].add(cid)
                        self._formal_up[cid].add(uid)
            for wl in card.wikilinks:
                tid = self.resolve_card_token(wl.target_token)
                if tid and tid in cards and tid != cid:
                    self.upstream_edges[cid].add(tid)
                    self.downstream_edges[tid].add(cid)

    def _cite_fields(self, ot: str) -> Tuple[str, ...]:
        cf = str((self.objects.get(ot) or {}).get("citation_field") or "").strip()
        return tuple(dict.fromkeys(("upstream_ids", "constraint_ids", *([cf] if cf else ()))))

    def _subitem_hashes(self, uc: Any) -> Dict[str, str]:
        if uc.id in self._subitem_cache:
            return self._subitem_cache[uc.id]
        out: Dict[str, str] = {}
        sp = self.objects.get(uc.object_type) or {}
        si = sp.get("subitem_index") if isinstance(sp.get("subitem_index"), Mapping) else None
        atts = sp.get("attachments") if isinstance(sp.get("attachments"), Mapping) else {}
        if si and self.scope_root is not None and self.scope_root.is_dir():
            sname = str(si.get("slot") or "").strip()
            acfg = atts.get(sname) if isinstance(atts.get(sname), Mapping) else None
            if acfg and acfg.get("path"):
                ptmpl = select_attachment_tmpl(acfg, uc.meta, self.dicts)
                cdir = PurePosixPath(uc.rel_path).parent.as_posix() if getattr(uc, "rel_path", "") else ""
                pdir = str(sp.get("dir") or "").strip("/")
                vmap: Dict[str, str] = {"id": uc.id, "partition": pdir}
                if cdir and cdir != ".":
                    vmap["card_dir"] = cdir
                for k, v in uc.meta.items():
                    if isinstance(v, (str, int)) and not isinstance(v, bool):
                        vs = str(v).strip()
                        if vs and "/" not in vs and "\\" not in vs and ".." not in vs:
                            vmap[str(k)] = vs
                miss = False

                def _rep(match: re.Match[str]) -> str:
                    nonlocal miss
                    val = vmap.get(match.group(1), "")
                    if not val:
                        miss = True
                    return val

                exp = _strip_dot_slash(re.sub(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", _rep, ptmpl.strip()))
                if not miss and exp and not exp.startswith("/") and ".." not in PurePosixPath(exp).parts:
                    fp = self.scope_root / exp
                    if str(acfg.get("kind") or "file") == "dir":
                        idx_f = str(si.get("index_file") or acfg.get("json_index_file") or "index.json").strip()
                        fp = fp / idx_f
                    try:
                        sreal = Path(os.path.realpath(self.scope_root))
                        freal = Path(os.path.realpath(fp))
                        if fp.is_file() and not fp.is_symlink() and sreal in freal.parents:
                            out = extract_subitem_hashes(
                                fp.read_bytes(),
                                uc.id,
                                items_key=str(si.get("items_key") or "items"),
                                id_key=str(si.get("id_key") or "id"),
                                sha_key=str(si.get("sha_key") or "sha16"),
                                text_key=str(si.get("text_key") if si.get("text_key") is not None else "text"),
                            )
                    except OSError:
                        pass
        self._subitem_cache[uc.id] = out
        return out

    def resolve_card_token(self, token: str) -> Optional[str]:
        tok = token.strip()
        if not tok:
            return None
        if tok in self.stem_to_id:
            return self.stem_to_id[tok]
        match = _CARD_PREFIX_RE.match(tok)
        if match and (match.group(1) in self.cards or match.group(1) in self.purged_receipts):
            return match.group(1)
        return None

    def _check_fresh_rec(self, card: Any, visiting: Set[str]) -> Tuple[FreshnessStatus, bool]:
        """Compute freshness with cycle-aware O(V + E) memoization."""
        if card.id in self._fresh_cache:
            return self._fresh_cache[card.id], False
        if card.status in COLD_STATUSES or card.status == "archived":
            res = FreshnessStatus(card.id, False, [])
            self._fresh_cache[card.id] = res
            return res, False

        reasons: List[str] = []
        snaps = {
            s.rsplit("@", 1)[0].strip(): s.rsplit("@", 1)[1].strip()
            for s in (str(x).strip() for x in (card.meta.get("upstream_snapshots") or []))
            if "@" in s
        }
        up_ids: List[str] = []
        for fn in self._cite_fields(card.object_type):
            for raw in card.meta.get(fn) or []:
                rs = str(raw).strip()
                if not rs:
                    continue
                utok, anc = parse_citation_ref(rs)
                uid = self.resolve_card_token(utok)
                if uid and uid not in self.cards and uid in self.purged_receipts:
                    continue
                if not uid or uid not in self.cards:
                    reasons.append(f"引用上游对象缺失：{rs}")
                    continue
                uc = self.cards[uid]
                if uc.status in COLD_STATUSES:
                    reasons.append(f"引用上游 {uid} 已处于冷态（{uc.status}）")
                    continue
                up_ids.append(uid)
                key = f"{uid}#{anc}" if anc else uid
                rec = snaps.get(key) or snaps.get(rs)
                if not rec:
                    reasons.append(f"缺少上游快照记录：{key}")
                    continue
                if anc:
                    live = self._subitem_hashes(uc).get(anc) or uc.anchor_hashes.get(anc)
                    if not live:
                        reasons.append(f"上游子锚点已消失：{key}")
                    elif live != rec:
                        reasons.append(f"上游子锚点内容已变更：{key}（{rec} -> {live}）")
                else:
                    append_sec = str((self.objects.get(uc.object_type) or {}).get("append_section") or "")
                    live_b = sha256_16(core_body_for_freshness(uc.body, append_sec))
                    if rec not in (live_b, uc.body_sha256):
                        reasons.append(f"上游正文已变更：{uid}（{rec} -> {live_b}）")

        hit_cycle = False
        if not reasons:
            vis_next = visiting | {card.id}
            for uid in dict.fromkeys(up_ids):
                if uid in vis_next:
                    hit_cycle = True
                    continue
                ufs, sub_cycle = self._check_fresh_rec(self.cards[uid], vis_next)
                if sub_cycle:
                    hit_cycle = True
                if ufs.is_stale:
                    reasons.append(f"传递上游待复核：{uid}（{ufs.reasons[0]}）")

        res = FreshnessStatus(card.id, bool(reasons), reasons)
        # Cache unconditionally when acyclic or already proven stale; skip only clean results tainted by a cycle skip.
        if not hit_cycle or res.is_stale or not visiting:
            self._fresh_cache[card.id] = res
        return res, hit_cycle

    def check_card_freshness(self, card: Any) -> FreshnessStatus:
        res, _ = self._check_fresh_rec(card, set())
        return res

    def all_stale_cards(self, *, package_card: Optional[Any] = None) -> Dict[str, List[str]]:
        scoped_ids: Optional[Set[str]] = None
        if package_card is not None:
            scoped_ids = {package_card.id}
            mfields = package_member_fields(self.objects.get(package_card.object_type))
            raw_members = [x for mf in mfields for x in (package_card.meta.get(mf) or [])]
            for rm in raw_members:
                mid = self.resolve_card_token(parse_citation_ref(rm)[0]) or str(rm).split("#", 1)[0].strip()
                if mid:
                    scoped_ids.add(mid)
            for card in self.cards.values():
                if any(
                    (self.resolve_card_token(parse_citation_ref(u)[0]) or parse_citation_ref(u)[0])
                    == package_card.id
                    for fn in self._cite_fields(card.object_type)
                    for u in (card.meta.get(fn) or [])
                ):
                    scoped_ids.add(card.id)
        out: Dict[str, List[str]] = {}
        for cid in sorted(self.cards):
            if scoped_ids is not None and cid not in scoped_ids:
                continue
            fs = self.check_card_freshness(self.cards[cid])
            if fs.is_stale:
                out[cid] = fs.reasons
        return out

    def select_cards(self, selector: str, *, scoped_ids: Optional[Set[str]] = None) -> List[Any]:
        match = _SEL_RE.fullmatch(selector.strip())
        if not match:
            return []
        ot, sts = match.group(1), match.group(2)
        allowed = set(sts.split("|")) if sts else None
        out: List[Any] = []
        for cid in sorted(self.cards):
            if scoped_ids is not None and cid not in scoped_ids:
                continue
            card = self.cards[cid]
            if card.object_type != ot:
                continue
            if allowed is not None:
                if card.status in allowed:
                    out.append(card)
            elif card.status not in COLD_STATUSES:
                out.append(card)
        return out

    def check_covered_by(
        self,
        every_sel: str,
        by_sel: str,
        *,
        scoped_ids: Optional[Set[str]] = None,
    ) -> Tuple[List[str], int, int]:
        ups = self.select_cards(every_sel, scoped_ids=scoped_ids)
        dns = self.select_cards(by_sel, scoped_ids=scoped_ids)
        covered: Set[str] = set()
        for card in dns:
            for fn in self._cite_fields(card.object_type):
                for raw in card.meta.get(fn) or []:
                    uid = self.resolve_card_token(parse_citation_ref(raw)[0])
                    if uid:
                        covered.add(uid)
            for wl in card.wikilinks:
                tid = self.resolve_card_token(wl.target_token)
                if tid:
                    covered.add(tid)
        missing = [u.id for u in ups if u.id not in covered]
        return missing, len(ups), len(ups) - len(missing)

    def one_hop_graph(self, cid: str) -> Dict[str, Any]:
        return {"id": cid, "upstream": sorted(self.upstream_edges.get(cid) or set()), "downstream": sorted(self.downstream_edges.get(cid) or set())}

    def active_constraints(self, closure_ids: Optional[Set[str]] = None, project_id: str = "", extra_constraints: Optional[Sequence[Dict[str, str]]] = None) -> List[Dict[str, str]]:
        ct_types = {ot for ot, sp in self.objects.items() if sp.get("role") == "constraint" or ot in ("decision", "dec_ticket") or str(sp.get("prefix") or "").upper() == "DEC"}
        excl_sts = COLD_STATUSES | {"cancelled", "archived"}
        cands = [self.cards[cid] for cid in sorted(self.cards) if self.cards[cid].object_type in ct_types and self.cards[cid].status not in excl_sts]
        p_val = str(project_id or "").strip()
        if not p_val and closure_ids:
            p_vals = {str(self.cards[cid].meta.get("project_id") or "").strip() for cid in closure_ids if cid in self.cards and str(self.cards[cid].meta.get("project_id") or "").strip() not in ("", "0000-default")}
            p_val = next(iter(p_vals)) if len(p_vals) == 1 else ""

        def _rank(c: Any) -> Tuple[int, str]:
            in_cl = bool(closure_ids and c.id in closure_ids)
            c_prj = str(c.meta.get("project_id") or "").strip()
            is_global = c_prj in ("", "0000-default")
            is_role_ct = bool((self.objects.get(c.object_type) or {}).get("role") == "constraint")
            if in_cl or (p_val and c_prj == p_val): return (0, c.id)
            if is_role_ct and is_global: return (1, c.id)
            return (2, c.id) if is_global else (3, c.id)

        cands.sort(key=_rank)
        out = [{"id": c.id, "title": c.title, "rel_path": c.rel_path, "body_sha256": c.body_sha256} for c in cands[:20]]
        if extra_constraints and len(out) < 20:
            seen_ids = {item["id"] for item in out}
            for ex in extra_constraints:
                if len(out) >= 20: break
                if ex.get("id") and ex["id"] not in seen_ids:
                    seen_ids.add(ex["id"])
                    out.append(dict(ex))
        return out


    def search_with_total(
        self,
        query_text: str = "",
        *,
        obj_type: Optional[str] = None,
        statuses: Optional[Set[str]] = None,
        where_kv: Optional[Mapping[str, str]] = None,
        limit: int = 20,
        offset: int = 0,
    ) -> Tuple[List[Dict[str, Any]], int]:
        off = max(0, int(offset))
        cands: List[Any] = []
        for cid in sorted(self.cards):
            card = self.cards[cid]
            if (obj_type and card.object_type != obj_type) or (
                statuses is not None and card.status not in statuses
            ):
                continue
            if where_kv:
                matched_where = True
                for wk, wv in where_kv.items():
                    mv = card.meta.get(wk)
                    if isinstance(mv, list):
                        if wv not in [str(x) for x in mv]:
                            matched_where = False; break
                    elif isinstance(mv, bool):
                        if wv.lower() not in ("true", "false") or mv is not (wv.lower() == "true"):
                            matched_where = False; break
                    elif isinstance(mv, (int, float)) and re.fullmatch(r"-?(?:0|[1-9]\d*)(?:\.\d+)?", wv):
                        if float(mv) != float(wv):
                            matched_where = False; break
                    elif str(mv if mv is not None else "") != wv:
                        matched_where = False; break
                if not matched_where:
                    continue
            cands.append(card)

        q = query_text.strip()
        if not q:
            return [self._sum(c) for c in cands[off : off + limit]], len(cands)

        and_q, or_q = _build_fts_queries(q)
        if and_q or or_q:
            conn = sqlite3.connect(":memory:")
            try:
                conn.execute("CREATE VIRTUAL TABLE docs USING fts5(id UNINDEXED, title, body, tokenize='unicode61')")
                conn.executemany(
                    "INSERT INTO docs(id, title, body) VALUES (?, ?, ?)",
                    [
                        (c.id, _cjk_fts_text(c.title), _cjk_fts_text(f"{c.id} {c.title}\n{c.body}"))
                        for c in cands
                    ],
                )
                by_id = {c.id: c for c in cands}
                for fq in (and_q, or_q):
                    if not fq:
                        continue
                    tot_row = conn.execute("SELECT count(*) FROM docs WHERE docs MATCH ?", (fq,)).fetchone()
                    tot = int(tot_row[0]) if tot_row else 0
                    if tot > 0:
                        rows = conn.execute(
                            "SELECT id FROM docs WHERE docs MATCH ? ORDER BY bm25(docs) LIMIT ? OFFSET ?",
                            (fq, limit, off),
                        ).fetchall()
                        return [self._sum(by_id[r[0]]) for r in rows if r[0] in by_id], tot
            except sqlite3.OperationalError:
                pass
            finally:
                conn.close()

        ql = q.lower()
        q_tokens = _tokens(q)
        scored: List[Tuple[int, str, Any]] = []
        for card in cands:
            hay = f"{card.id} {card.title}\n{card.body}".lower()
            title_low = card.title.lower()
            score = (5 if ql in hay else 0) + sum(
                3 if tok in title_low else 1 for tok in q_tokens if tok in hay
            )
            if score > 0:
                scored.append((-score, card.id, card))
        scored.sort()
        matched = [item[2] for item in scored]
        return [self._sum(c) for c in matched[off : off + limit]], len(matched)

    def search(
        self,
        query_text: str = "",
        *,
        obj_type: Optional[str] = None,
        statuses: Optional[Set[str]] = None,
        where_kv: Optional[Mapping[str, str]] = None,
        limit: int = 20,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        return self.search_with_total(
            query_text,
            obj_type=obj_type,
            statuses=statuses,
            where_kv=where_kv,
            limit=limit,
            offset=offset,
        )[0]

    def triage_brief(self, brief: str, devlogs: List[Dict[str, Any]]) -> Dict[str, Any]:
        active = [c for c in self.cards.values() if c.status not in COLD_STATUSES and c.status != "archived"]
        hits = self.search(brief, limit=8)
        return {
            "brief": brief,
            "has_existing_matches": bool(hits),
            "matched_count": len(hits),
            "total_active_cards": len(active),
            "matched_existing_cards": hits,
            "active_constraints": self.active_constraints(),
            "recent_devlog": devlogs[-5:],
        }

    def _sum(self, card: Any) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "id": card.id,
            "object_type": card.object_type,
            "status": card.status,
            "title": card.title,
            "rel_path": card.rel_path,
            "body_sha256": card.body_sha256,
            "upstream_ids": [str(x) for x in (card.meta.get("upstream_ids") or [])],
            "stale": self.check_card_freshness(card).is_stale,
            "open_questions": len(card.meta.get("open_questions") or []),
            "frozen_by_package": str(card.meta.get("frozen_by_package") or ""),
        }
        cf = str((self.objects.get(card.object_type) or {}).get("citation_field") or "").strip()
        if cf and card.meta.get(cf):
            out[cf] = [str(x) for x in (card.meta.get(cf) or [])]
        for sk in ("source_url", "source_sha256"):
            if card.meta.get(sk):
                out[sk] = str(card.meta[sk])
        return out


_USECASE_CACHE: Dict[str, Tuple[int, int, str, str, str]] = {}
_USECASE_CACHE_MAX = 256


def match_usecases(domain_root: Path, query_text: str, limit: int = 3) -> List[Dict[str, str]]:
    """Match relevant usecases/*.md files by token relevance (returns empty list on zero match)."""
    ud = domain_root / "usecases"
    if not ud.is_dir():
        return []
    q_tokens = _tokens(query_text)
    ql = query_text.strip().lower()
    scored: List[Tuple[int, str, Dict[str, str]]] = []
    for md in sorted(ud.glob("*.md")):
        if md.name.lower() == "readme.md" or md.is_symlink():
            continue
        try:
            st = md.stat()
        except OSError:
            continue
        ck = str(md)
        ent = _USECASE_CACHE.get(ck)
        if ent is not None and ent[0] == st.st_mtime_ns and ent[1] == st.st_size:
            _, _, title, hay, excerpt = ent
        else:
            raw = md.read_text("utf-8")
            hm = re.search(r"^#\s+(.+)$", raw, re.M)
            title = hm.group(1).strip() if hm else md.stem
            hay = f"{md.stem} {title}\n{raw}".lower()
            excerpt = "\n".join(raw.strip().splitlines()[:28])
            if len(_USECASE_CACHE) >= _USECASE_CACHE_MAX:
                _USECASE_CACHE.clear()
            _USECASE_CACHE[ck] = (st.st_mtime_ns, st.st_size, title, hay, excerpt)
        if not ql:
            val = 1
        else:
            val = (6 if ql in hay else 0) + sum(2 for tok in q_tokens if tok in hay)
        if val > 0:
            scored.append(
                (
                    -val,
                    md.name,
                    {
                        "file": f"usecases/{md.name}",
                        "title": title,
                        "excerpt": excerpt,
                    },
                )
            )
    return [item[2] for item in sorted(scored)[:limit]]
