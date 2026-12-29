#!/usr/bin/env python3
# gewu-budget: std-ops
"""Standard Cockpit Stage tool (<60KB zero-CDN cockpit.html + stage-delta.json + diagnostic walkthrough & loopback SSE bridge)."""
from __future__ import annotations
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, Mapping, Optional, Tuple
import argparse, contextlib, http.cookies, http.server, json, os, re, secrets, socketserver, tempfile, threading, time, urllib.parse
_CSP = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
_REDACT_RE, _FB_TH_LOCK = re.compile(r"(?<![A-Za-z0-9_.-])/(?:Users|home|root|private|var/folders|tmp|opt|etc|Volumes|mnt|data)/[^\s\"'<>|]+|(?:[A-Za-z]:\\|\\\\[^\\/\s]+\\)[^\s\"'<>|]+"), threading.Lock()
COCKPIT_HTML = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Gewu Cockpit</title><style>:root{--bg:#0b1020;--panel:#131b33;--card:#1a2442;--line:#33487a;--text:#e9eefb;--muted:#93a3c8;--ok:#2dd4bf;--amber:#f59e0b;--stale:#f43f5e;--lock:#a78bfa;--focus:#38bdf8}*{box-sizing:border-box;margin:0;padding:0}body{background:var(--bg);color:var(--text);font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;padding:18px}header{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;padding:12px 16px;background:var(--panel);border:1px solid var(--line);border-radius:12px;margin-bottom:14px}.gates{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px}.gate-pill{padding:5px 12px;border-radius:999px;background:var(--panel);border:1px solid var(--line);font-weight:600;font-size:12px}.gate-pill.pass{border-color:var(--ok);color:var(--ok)}.gate-pill.ckpt{box-shadow:0 0 0 1px var(--focus);border-color:var(--focus)}.main-grid{display:grid;grid-template-columns:1fr;gap:16px;align-items:start}.main-grid.has-diag{grid-template-columns:minmax(0,1fr) 360px}@media(max-width:960px){.main-grid.has-diag{grid-template-columns:1fr}}.stage-wrap{position:relative}.lanes{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:14px;position:relative;z-index:2}.lane{background:rgba(19,27,51,.88);border:1px solid var(--line);border-radius:12px;padding:11px}.lane h3{font-size:12px;text-transform:uppercase;color:var(--muted);margin-bottom:9px}.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:9px 11px;margin-bottom:9px;cursor:pointer;transition:border-color .15s,transform .15s}.card:hover{border-color:var(--focus)}.card.has-q{border-color:var(--amber)}.card.is-stale,.card.has-fric{border-color:var(--stale)}.card.is-frozen{border-color:var(--lock)}.card.is-focus{border-color:var(--focus);box-shadow:0 0 0 2px rgba(56,189,248,.35);transform:translateY(-1px)}.card.is-anc{border-color:var(--ok);box-shadow:0 0 10px rgba(45,212,191,.28)}.card.is-dim{opacity:.42}.cid{font-weight:700;font-size:12px;color:var(--ok)}.ctitle{font-size:13px;margin:4px 0}.badges{display:flex;gap:5px;flex-wrap:wrap;font-size:11px}.badge{padding:1px 6px;border-radius:4px;background:#25335a;color:var(--muted)}.badge.q{background:rgba(245,158,11,.2);color:var(--amber)}.badge.stale,.badge.fric{background:rgba(244,63,94,.2);color:var(--stale)}.badge.frozen{background:rgba(167,139,250,.2);color:var(--lock)}.badge.done{background:rgba(45,212,191,.2);color:var(--ok)}svg#filaments{position:absolute;inset:0;width:100%;height:100%;pointer-events:none;z-index:1}.drawer{background:var(--panel);border:1px solid var(--focus);border-radius:12px;padding:14px;position:sticky;top:16px}.d-hdr{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px}.d-meta{font-size:12px;color:var(--muted);margin-bottom:10px}.stepper{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px}.step-dot{padding:3px 9px;border-radius:999px;border:1px solid var(--line);background:var(--card);color:var(--text);font-size:12px;cursor:pointer}.step-dot.cur{border-color:var(--focus);color:var(--focus);font-weight:700}.step-dot.ans{border-color:var(--ok);color:var(--ok)}.excerpt{font-size:12px;background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:8px 10px;margin:8px 0;max-height:110px;overflow:auto;white-space:pre-wrap;color:var(--muted)}.sigs{font-size:12px;color:var(--amber);margin:6px 0}.opt{display:flex;gap:8px;align-items:flex-start;padding:7px 9px;border:1px solid var(--line);border-radius:8px;margin-bottom:6px;cursor:pointer;font-size:12px;background:var(--card)}.opt.sel{border-color:var(--focus);background:rgba(56,189,248,.12)}textarea{width:100%;min-height:60px;background:var(--bg);color:var(--text);border:1px solid var(--line);border-radius:8px;padding:8px;font:inherit;font-size:12px;margin:6px 0}button.btn{width:100%;padding:8px 12px;border-radius:8px;border:none;background:var(--focus);color:#061224;font-weight:700;cursor:pointer;font-size:13px}button.btn:disabled{opacity:.5;cursor:not-allowed}.msg{font-size:12px;margin-top:6px;color:var(--ok)}</style></head><body><header><div><strong id="dom-title">Gewu Cockpit</strong> · <span id="scope-label"></span></div><div id="updated-at" style="color:var(--muted);font-size:12px"></div></header><section class="gates" id="gate-track"></section><div class="main-grid" id="main-grid"><div class="stage-wrap" id="stage-wrap"><svg id="filaments"></svg><section class="lanes" id="lanes"></section></div><aside class="drawer" id="diag-drawer" hidden></aside></div><script>const INLINE_DELTA=__GEWU_INLINE_DELTA__;let CUR_DATA=INLINE_DELTA,FOCUS_ID="",DIAG_IDX=0,SEL_CH="",ACT_TOK=(typeof location!=="undefined"?(new URLSearchParams(location.search).get("token")||""):"");function ancSet(cid,edges){const s=new Set(),q=[cid];while(q.length){const x=q.shift();(edges||[]).forEach(e=>{if(e.to===x&&!s.has(e.from)){s.add(e.from);q.push(e.from)}})}return s}
function render(d){if(!d)return;CUR_DATA=d;const dg=d.diag||null,its=(dg&&dg.items)||[],fmap=(dg&&dg.friction_cards)||{},ckpts=new Set((dg&&dg.checkpoints)||[]);if(its.length){if(DIAG_IDX>=its.length)DIAG_IDX=0;if(!FOCUS_ID)FOCUS_ID=its[DIAG_IDX].card_id||""}const ancs=FOCUS_ID?ancSet(FOCUS_ID,d.edges||[]):new Set();document.getElementById("dom-title").textContent=d.domain_title||d.domain||"Gewu Cockpit";document.getElementById("scope-label").textContent=(d.scope||"")+(dg?" · 诊断模式 ("+(dg.path_id||"default")+")":"");document.getElementById("updated-at").textContent="Updated: "+(d.updated_at||"");const gt=document.getElementById("gate-track");gt.innerHTML="";(d.gates||[]).forEach(g=>{const el=document.createElement("div");el.className="gate-pill"+(g.passed?" pass":"")+(ckpts.has(g.id)?" ckpt":"");el.textContent=g.id+" · "+g.name+(ckpts.has(g.id)?" [评估点]":"");gt.appendChild(el)});const mg=document.getElementById("main-grid"),dr=document.getElementById("diag-drawer");mg.className="main-grid"+(its.length?" has-diag":"");dr.hidden=!its.length;const lanes=document.getElementById("lanes");lanes.innerHTML="";const byType={},ansByCard={};its.forEach(it=>{if(it.answered)ansByCard[it.card_id]=it.answered.choice});(d.cards||[]).forEach(c=>{(byType[c.object_type]=byType[c.object_type]||[]).push(c)});(d.object_order||Object.keys(byType)).forEach(ot=>{const list=byType[ot]||[],lane=document.createElement("div");lane.className="lane";const h3=document.createElement("h3");h3.textContent=ot+" ("+list.length+")";lane.appendChild(h3);list.forEach(c=>{const fr=fmap[c.id],isF=FOCUS_ID===c.id,isA=ancs.has(c.id),dim=Boolean(FOCUS_ID&&!isF&&!isA),card=document.createElement("div");card.className="card"+(c.open_questions>0?" has-q":"")+(c.stale?" is-stale":"")+(fr?" has-fric":"")+(c.frozen?" is-frozen":"")+(isF?" is-focus":"")+(isA?" is-anc":"")+(dim?" is-dim":"");card.dataset.cid=c.id;card.onclick=()=>{FOCUS_ID=(FOCUS_ID===c.id&&!its.length)?"":c.id;const hi=its.findIndex(x=>x.card_id===c.id);if(hi>=0){DIAG_IDX=hi;SEL_CH=""}render(CUR_DATA)};const top=document.createElement("div");top.className="cid";top.textContent=c.id+" · "+c.status;const ttl=document.createElement("div");ttl.className="ctitle";ttl.textContent=c.title;const bgs=document.createElement("div");bgs.className="badges";const mkB=(cl,tx)=>{const b=document.createElement("span");b.className="badge "+cl;b.textContent=tx;bgs.appendChild(b)};if(c.open_questions>0)mkB("q","疑问 "+c.open_questions);if(c.stale)mkB("stale","STALE_UPSTREAM");if(fr)mkB("fric","摩擦 "+((fr.blamed_count||0)+(fr.revise_count||0)));if(ansByCard[c.id])mkB("done","已评 "+ansByCard[c.id]);if(c.frozen)mkB("frozen","FROZEN "+c.frozen);card.append(top,ttl,bgs);lane.appendChild(card)});lanes.appendChild(lane)});if(its.length)renderDiag(dg,its[DIAG_IDX],its);requestAnimationFrame(()=>drawEdges(d.edges||[],ancs))}
function renderDiag(dg,it,its){const dr=document.getElementById("diag-drawer");dr.innerHTML="";const sm=dg.summary_metrics||{},ans=it.answered||null;if(!SEL_CH)SEL_CH=(ans&&ans.choice)||"A";const mk=(tg,cl,tx)=>{const e=document.createElement(tg);if(cl)e.className=cl;if(tx)e.textContent=tx;return e};const hdr=mk("div","d-hdr"),st=mk("strong","","评估点 "+(dg.current_checkpoint||it.checkpoint||"")+" 逐项走查"),sp=mk("span","","已评 "+(dg.answered_count||0)+"/"+its.length);sp.style.cssText="font-size:12px;color:var(--ok)";hdr.append(st,sp);const mt=mk("div","d-meta","路段: "+((dg.segment&&dg.segment.label)||"全程")+" · 错参 "+(sm.param_fix_count||0)+" · 盲审打回 "+(sm.blind_revise_count||0)),bar=mk("div","stepper");its.forEach((x,i)=>{const b=mk("button","step-dot"+(i===DIAG_IDX?" cur":"")+(x.answered?" ans":""),(i+1)+"."+x.card_id);b.onclick=()=>{DIAG_IDX=i;FOCUS_ID=x.card_id;SEL_CH="";render(CUR_DATA)};bar.appendChild(b)});const ttl=mk("div","","["+it.checkpoint+"] "+it.card_id+" · "+(it.title||""));ttl.style.fontWeight="600";const anc=mk("div","d-meta","上游溯源链: "+((it.ancestors&&it.ancestors.length)?it.ancestors.join(" ← "):"源头卡片（无上游）")),sg=mk("div","sigs",(it.signals&&it.signals.length)?"关注原因: "+it.signals.join("；"):""),ex=mk("div","excerpt",it.excerpt||"（点击左侧卡片对照查看）"),form=mk("div","");(it.options||[]).forEach(op=>{const lb=mk("div","opt"+(SEL_CH===op.key?" sel":""));lb.onclick=()=>{SEL_CH=op.key;render(CUR_DATA)};lb.append(mk("strong","",op.key+"."),mk("span","",op.label));form.appendChild(lb)});const ta=mk("textarea","");ta.id="diag-note";ta.placeholder=(SEL_CH==="E"?"必填：请输入你的具体修改建议...":"可选：补充具体槽点或期望（选 E 时必填）");ta.value=(ans&&ans.note)||"";const btn=mk("button","btn",DIAG_IDX+1<its.length?"提交反馈并看下一项":"提交最后一项反馈"),msg=mk("div","msg");btn.onclick=async()=>{const note=ta.value.trim();if(SEL_CH==="E"&&!note){msg.style.color="var(--stale)";msg.textContent="选择 E.其他建议 时请填写具体说明";return}if(!location.protocol.startsWith("http")||!ACT_TOK){msg.textContent="离线快照模式：请在终端使用 trial_drive.py answer 提交";return}btn.disabled=true;try{const r=await fetch("/act",{method:"POST",headers:{"Content-Type":"application/json","X-Gewu-Stage-Token":ACT_TOK},body:JSON.stringify({action:"diag_feedback",item_id:it.item_id,choice:SEL_CH,note:note,by:"User"})}),j=await r.json();if(r.ok&&j.ok){if(j.next_token)ACT_TOK=j.next_token;it.answered={choice:SEL_CH,note:note};if(DIAG_IDX+1<its.length){DIAG_IDX+=1;FOCUS_ID=its[DIAG_IDX].card_id;SEL_CH=""}render(CUR_DATA)}else{msg.style.color="var(--stale)";msg.textContent=j.error||"提交失败 ("+r.status+")";btn.disabled=false}}catch(e){msg.style.color="var(--stale)";msg.textContent="网络异常";btn.disabled=false}};dr.append(hdr,mt,bar,ttl,anc,sg,ex,form,ta,btn,msg)}
function drawEdges(edges,ancs){const wrap=document.getElementById("stage-wrap"),svg=document.getElementById("filaments"),rect=wrap.getBoundingClientRect();svg.setAttribute("viewBox",`0 0 ${Math.max(1,rect.width)} ${Math.max(1,rect.height)}`);svg.innerHTML="";const chain=new Set(ancs||[]);if(FOCUS_ID)chain.add(FOCUS_ID);edges.forEach(e=>{const a=wrap.querySelector(`[data-cid="${CSS.escape(e.from)}"]`),b=wrap.querySelector(`[data-cid="${CSS.escape(e.to)}"]`);if(!a||!b)return;const hi=FOCUS_ID&&chain.has(e.from)&&chain.has(e.to),ra=a.getBoundingClientRect(),rb=b.getBoundingClientRect(),x1=ra.right-rect.left,y1=ra.top+ra.height/2-rect.top,x2=rb.left-rect.left,y2=rb.top+rb.height/2-rect.top,cx=(x1+x2)/2,p=document.createElementNS("http://www.w3.org/2000/svg","path");p.setAttribute("d",`M ${x1} ${y1} C ${cx} ${y1}, ${cx} ${y2}, ${x2} ${y2}`);p.setAttribute("fill","none");p.setAttribute("stroke",hi?"rgba(56,189,248,0.92)":(FOCUS_ID?"rgba(45,212,191,0.14)":"rgba(45,212,191,0.35)"));p.setAttribute("stroke-width",hi?"2.6":"1.6");svg.appendChild(p)})}
render(INLINE_DELTA);window.addEventListener("resize",()=>requestAnimationFrame(()=>drawEdges((CUR_DATA&&CUR_DATA.edges)||[],FOCUS_ID?ancSet(FOCUS_ID,(CUR_DATA&&CUR_DATA.edges)||[]):new Set())));if(location.protocol.startsWith("http")&&typeof EventSource!=="undefined"){const es=new EventSource("/events");es.onmessage=e=>{try{render(JSON.parse(e.data))}catch{}};}</script></body></html>"""
def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".gw-ck-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(text.replace("\r\n", "\n").encode("utf-8"))
            fp.flush()
            os.fsync(fp.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        (os.unlink(tmp) if os.path.exists(tmp) else None)
        raise
@contextlib.contextmanager
def _flock(lp: Path) -> Iterator[None]:
    if lp.is_symlink(): raise ValueError("E_SYMLINK_REFUSED: 锁文件禁止符号链接")
    lp.parent.mkdir(parents=True, exist_ok=True)
    with lp.open("a+b") as fp:
        if os.name == "nt":
            import msvcrt
            lk = lambda a: (fp.seek(0), msvcrt.locking(fp.fileno(), a, 1))
            lk(msvcrt.LK_LOCK)
            rel = lambda: lk(msvcrt.LK_UNLCK)
        else:
            import fcntl
            fcntl.flock(fp.fileno(), fcntl.LOCK_EX)
            rel = lambda: fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
        try: yield
        finally: rel()
_safe_inline_json, render_cockpit_html = (lambda obj: json.dumps(obj, ensure_ascii=False).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")), (lambda delta: COCKPIT_HTML.replace("__GEWU_INLINE_DELTA__", _safe_inline_json(delta)))
def _rjson(p: Path) -> Any:
    if not p.is_file() or p.is_symlink(): return None
    try: return json.loads(p.read_text("utf-8-sig").strip() or "{}")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError): return None
def _sync_diag_overlay(scope_root: Path, sdir: str, delta: Mapping[str, Any]) -> Dict[str, Any]:
    out, qf, ff = dict(delta), scope_root / sdir / "tmp/diag-queue.json", scope_root / sdir / "logs/diag-feedback.jsonl"
    if not isinstance(dq := _rjson(qf), dict): return out
    cur_pid, ans_map, fb_cnt = str(dq.get("path_id") or "default"), {}, 0
    for ln in (ff.read_text("utf-8", errors="replace").splitlines() if (ff.is_file() and not ff.is_symlink()) else []):
        if ln.strip():
            try:
                if isinstance(r := json.loads(ln), dict) and r.get("item_id"):
                    rk = (str(r.get("path_id") or "default"), str(r.get("checkpoint") or ""), str(r["item_id"]))
                    ans_map[rk] = r
                    fb_cnt += int(rk[0] == cur_pid)
            except json.JSONDecodeError: pass
    pick = lambda it: ans_map.get((cur_pid, str(it.get("checkpoint") or dq.get("current_checkpoint") or ""), str(it.get("item_id") or ""))) or (it.get("answered") if isinstance(it.get("answered"), dict) and str(it["answered"].get("path_id") or cur_pid) == cur_pid else None)
    items = [dict(it, answered=pick(it)) for it in (dq.get("items") or []) if isinstance(it, dict)]
    dq.update({"items": items, "answered_count": sum(1 for x in items if x.get("answered")), "feedback_count": fb_cnt})
    out["diag"] = dq
    return out
def write_cockpit_artifacts(scope_root: Path, system_dir: str, delta: Mapping[str, Any]) -> Dict[str, str]:
    sdir = str(system_dir or "90-system").strip("/")
    dp, hp = scope_root / sdir / "tmp/stage-delta.json", scope_root / sdir / "tmp/cockpit.html"
    merged = _sync_diag_overlay(scope_root, sdir, delta)
    _atomic_write_text(dp, json.dumps(merged, ensure_ascii=False, indent=2) + "\n")
    _atomic_write_text(hp, render_cockpit_html(merged))
    return {"delta_path": str(dp), "html_path": str(hp)}
def record_diag_feedback(scope_root: Path, sdir: str, pl: Mapping[str, Any]) -> Tuple[int, str]:
    if str(os.environ.get("GEWU_MOUNT_MODE") or "rw").strip().lower() == "ro": return 403, "Read-only mount"
    iid, ch, note, by = str(pl.get("item_id") or "").strip()[:96], str(pl.get("choice") or "").strip().upper(), _REDACT_RE.sub("<redacted-path>", str(pl.get("note") or "").strip())[:1000], _REDACT_RE.sub("<redacted-path>", str(pl.get("by") or "User").strip())[:64] or "User"
    if not iid or not re.fullmatch(r"[A-Za-z0-9_.:-]+", iid) or ch not in ("A", "B", "C", "D", "E"): return 400, "Invalid item_id or choice"
    qf, ff, dp, lf = scope_root / sdir / "tmp/diag-queue.json", scope_root / sdir / "logs/diag-feedback.jsonl", scope_root / sdir / "tmp/stage-delta.json", scope_root / sdir / "logs/.diag-feedback.lock"
    if ff.is_symlink() or lf.is_symlink(): return 403, "Symlink refused"
    with _FB_TH_LOCK, _flock(lf):
        if ff.is_symlink(): return 403, "Symlink refused"
        dq = json.loads(qf.read_text("utf-8-sig")) if (qf.is_file() and not qf.is_symlink()) else {}
        hit = next((it for it in (dq.get("items") or []) if isinstance(it, dict) and str(it.get("item_id")) == iid), {})
        opt = next((o for o in (hit.get("options") or []) if isinstance(o, dict) and str(o.get("key")) == ch), {})
        if (ch == "E" or opt.get("is_other")) and not note: return 400, "Other advice requires note"
        ent = {"ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "item_id": iid, "card_id": str(hit.get("card_id") or pl.get("card_id") or ""), "object_type": str(hit.get("object_type") or ""), "checkpoint": str(hit.get("checkpoint") or dq.get("current_checkpoint") or ""), "path_id": str(dq.get("path_id") or "default"), "ancestors": list(hit.get("ancestors") or []), "choice": ch, "choice_label": str(opt.get("label") or ch), "target": str(opt.get("target") or ("custom_mof" if ch == "E" else "")), "is_other": bool(opt.get("is_other") or ch == "E"), "note": note, "by": by}
        old = ff.read_text("utf-8", errors="replace") if ff.is_file() else ""
        _atomic_write_text(ff, (old.rstrip("\n") + "\n" if old.strip() else "") + json.dumps(ent, ensure_ascii=False) + "\n")
        if isinstance(cur_d := _rjson(dp), dict): write_cockpit_artifacts(scope_root, sdir, cur_d)
    return 200, ""
def serve_cockpit_bridge(scope_root: Path, domain_cfg: Optional[Mapping[str, Any]] = None, port: int = 0, idle_timeout_sec: int = 1800, background_check_only: bool = False, system_dir: str = "") -> Dict[str, Any]:
    sdir = (system_dir or str(((domain_cfg or {}).get("storage") or {}).get("system_dir") or "90-system")).strip("/")
    dp, qf, ff, tok = scope_root / sdir / "tmp/stage-delta.json", scope_root / sdir / "tmp/diag-queue.json", scope_root / sdir / "logs/diag-feedback.jsonl", secrets.token_hex(32)
    st: Dict[str, Any] = {"last_active": time.monotonic(), "token": tok, "running": True}
    cache: Dict[str, Any] = {"sig": None, "compact": "{}"}
    act_lock = threading.Lock()
    def _read_delta_cached() -> Tuple[Optional[Tuple[int, int]], str]:
        try: sig = tuple((int(p.stat().st_mtime_ns), int(p.stat().st_size)) if p.is_file() else (0, 0) for p in (dp, qf, ff))
        except OSError: return None, "{}"
        if cache["sig"] != sig:
            try:
                base = json.loads(dp.read_text("utf-8-sig").strip() or "{}") if dp.is_file() else {}
                cache["compact"] = json.dumps(_sync_diag_overlay(scope_root, sdir, base), ensure_ascii=False)
                cache["sig"] = sig
            except (OSError, UnicodeDecodeError, json.JSONDecodeError): pass
        return sig[0], str(cache["compact"])
    class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer): daemon_threads = True
    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None: return
        def _sec_headers(self) -> None: [self.send_header(k, v) for k, v in (("Content-Security-Policy", _CSP), ("X-Frame-Options", "DENY"), ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"))]
        def _ok_host(self) -> bool:
            exp, orig = f"127.0.0.1:{self.server.server_address[1]}", (self.headers.get("Origin") or "").strip()
            return (self.headers.get("Host") or "").strip() == exp and (not orig or orig == f"http://{exp}")
        def _ok_tok(self, *, allow_cookie: bool = False, query_tok: str = "") -> bool:
            cur, t = str(st["token"]), (self.headers.get("X-Gewu-Stage-Token") or "").strip()
            if (t and secrets.compare_digest(t, cur)) or (query_tok and secrets.compare_digest(query_tok, cur)): return True
            if allow_cookie and self.headers.get("Cookie"):
                ck = http.cookies.SimpleCookie()
                try: ck.load(self.headers.get("Cookie") or "")
                except http.cookies.CookieError: return False
                return bool("gewu_stage_tok" in ck and ck["gewu_stage_tok"].value and secrets.compare_digest(ck["gewu_stage_tok"].value, cur))
            return False
        def do_GET(self) -> None:  # noqa: N802
            if not self._ok_host():
                self.send_error(403, "DNS Rebinding blocked")
                return
            sp = urllib.parse.urlsplit(self.path)
            qtok = str((urllib.parse.parse_qs(sp.query).get("token") or [""])[0]).strip()
            if sp.path in ("/", "/events") and not self._ok_tok(allow_cookie=True, query_tok=qtok):
                self.send_error(403, "Stage token required")
                return
            if sp.path == "/":
                st["last_active"] = time.monotonic()
                _, comp = _read_delta_cached()
                body = render_cockpit_html(json.loads(comp) if comp else {}).encode("utf-8")
                self.send_response(200)
                self._sec_headers()
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Set-Cookie", f"gewu_stage_tok={st['token']}; HttpOnly; SameSite=Strict; Path=/")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if sp.path == "/events":
                st["last_active"] = time.monotonic()
                self.send_response(200)
                self._sec_headers()
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                last = ""
                try:
                    while st["running"] and (time.monotonic() - float(st["last_active"])) < idle_timeout_sec:
                        _, comp = _read_delta_cached()
                        if comp != last:
                            self.wfile.write(f"data: {comp}\n\n".encode("utf-8"))
                            self.wfile.flush()
                            last, st["last_active"] = comp, time.monotonic()
                        time.sleep(0.25)
                except (BrokenPipeError, ConnectionResetError, OSError): pass
                return
            self.send_error(404)
        def do_POST(self) -> None:  # noqa: N802
            cl_s = (self.headers.get("Content-Length") or "0").strip()
            ln0 = max(0, min(int(cl_s), 65536)) if cl_s.isdigit() else -1
            if not self._ok_host():
                (self.rfile.read(ln0) if ln0 > 0 else b"")
                self.send_error(403, "Rejected")
                return
            with act_lock:
                if not self._ok_tok(allow_cookie=False) or urllib.parse.urlsplit(self.path).path != "/act":
                    (self.rfile.read(ln0) if ln0 > 0 else b"")
                    self.send_error(403 if not self._ok_tok(allow_cookie=False) else 404)
                    return
                if ln0 < 0:
                    self.send_error(400, "Invalid Content-Length")
                    return
                st["last_active"] = time.monotonic()
                if (raw_b := (self.rfile.read(ln0) if ln0 > 0 else b"")).strip():
                    try: pl = json.loads(raw_b.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        self.send_error(400, "Invalid JSON")
                        return
                    if isinstance(pl, dict) and pl.get("action") == "diag_feedback" and (rf := record_diag_feedback(scope_root, sdir, pl))[0] != 200:
                        eb = json.dumps({"ok": False, "error": rf[1]}, ensure_ascii=False).encode("utf-8")
                        self.send_response(rf[0])
                        self._sec_headers()
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(eb)))
                        self.end_headers()
                        self.wfile.write(eb)
                        return
                nxt = secrets.token_hex(32)
                st["token"] = nxt
                body = json.dumps({"ok": True, "next_token": nxt}).encode("utf-8")
            self.send_response(200)
            self._sec_headers()
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Gewu-Stage-Token", nxt)
            self.send_header("Set-Cookie", f"gewu_stage_tok={nxt}; HttpOnly; SameSite=Strict; Path=/")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    httpd = _Server(("127.0.0.1", port), _Handler)
    bp = int(httpd.server_address[1])
    if background_check_only:
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        return {"host": "127.0.0.1", "port": bp, "token": tok, "url": f"http://127.0.0.1:{bp}/?token={tok}", "_server": httpd, "_state": st}
    threading.Thread(target=lambda: [time.sleep(1.0) or ((time.monotonic() - float(st["last_active"])) >= idle_timeout_sec and (st.__setitem__("running", False) or httpd.shutdown() or True)) for _ in iter(int, 1) if st["running"]], daemon=True).start()
    try: httpd.serve_forever()
    finally:
        st["running"] = False
        httpd.server_close()
    return {"host": "127.0.0.1", "port": bp, "status": "stopped_on_idle"}
def _resolve_sroot_arg(raw_sr: str, dom_dir: Path) -> Path:
    ws, s, emap = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or dom_dir.parent).resolve(), str(raw_sr or "").strip(), os.environ.get("GEWU_VOLUME_MAP", "").strip()
    cf, rt, vb = ws / ".runtime/volumes-config.json", ws / ".runtime", None
    dmd, ly = dom_dir / "DOMAIN.md", dom_dir / "schema/layout.yaml"
    head = dmd.read_text("utf-8", errors="ignore") if (dmd.is_file() and not dmd.is_symlink()) else ""
    ltxt = ly.read_text("utf-8", errors="ignore") if (ly.is_file() and not ly.is_symlink()) else ""
    did = m1.group(1) if (m1 := re.search(r'^domain_id:\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*$', head, re.M)) else dom_dir.name
    alias = m2.group(1) if (m2 := re.search(r'^(?:cli_alias|domain_alias):\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*$', head, re.M)) else did.lower()
    is_single = bool(re.search(r'^\s*scope_mode\s*:\s*["\']?singleton["\']?\s*$', head + "\n" + ltxt, re.M))
    if emap:
        try: mp = json.loads(emap)
        except json.JSONDecodeError as exc: raise ValueError(f"E_VOLUMES_CONFIG_CORRUPT: {exc}") from exc
        if not isinstance(mp, dict) or ((hk := next((k for k in (did, "*") if k and k in mp), "")) and (not isinstance(mp[hk], str) or not mp[hk].strip())): raise ValueError("E_VOLUMES_CONFIG_CORRUPT: GEWU_VOLUME_MAP 结构或路径非法")
        if hk: vb = Path(mp[hk].strip()) if Path(mp[hk].strip()).is_absolute() else (ws / mp[hk].strip())
    if vb is None and ((rt.exists() and rt.is_symlink()) or cf.is_symlink()): raise ValueError("E_SYMLINK_REFUSED: volumes-config.json 禁止符号链接")
    if vb is None and cf.exists():
        try: obj = json.loads(cf.read_text("utf-8")) if cf.is_file() else None
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc: raise ValueError(f"E_VOLUMES_CONFIG_CORRUPT: {exc}") from exc
        if not isinstance(obj, dict) or ("volumes_dir" in obj and obj["volumes_dir"] is not None and not isinstance(obj["volumes_dir"], str)): raise ValueError("E_VOLUMES_CONFIG_CORRUPT: volumes-config.json 结构非法")
        if vd := str(obj.get("volumes_dir") or "").strip(): vb = Path(vd) if Path(vd).is_absolute() else (ws / vd)
    if (vroot := (vb if vb is not None else (ws / "volumes"))).exists() and vroot.is_symlink(): raise ValueError("E_SYMLINK_REFUSED: 数据卷目录禁止符号链接")
    if s.startswith("vol://"):
        if not (mv := re.match(r"^vol://([A-Za-z0-9_-]+)/([^/\\?#\s]+)/*$", s)) or len(sc := mv.group(2)) > 80 or sc[0] in (".", "_") or ".." in sc or re.search(r'[\\/:*?"<>|\x00-\x1f\s]', sc): raise ValueError(f"E_INVALID_SCOPE: 非法逻辑卷地址 {s!r}")
        if mv.group(1).casefold() not in {did.casefold(), alias.casefold(), dom_dir.name.casefold()}: raise ValueError(f"E_INVALID_SCOPE: 逻辑卷域不匹配 {s!r}")
        if (dvol := vroot.resolve() / f"{did}-data").is_symlink() or (out := (dvol if is_single else (dvol / sc))).is_symlink() or (not is_single and out.resolve().parent != dvol.resolve()): raise ValueError(f"E_BOUNDARY_ESCAPE: 逻辑卷作用域越界或含符号链接 {s!r}")
        return out.resolve()
    if not s or (out := (vroot.resolve().joinpath(*Path(s).parts[1:]) if (vb is not None and not Path(s).is_absolute() and Path(s).parts and Path(s).parts[0] == "volumes") else Path(s))).is_symlink(): raise ValueError("E_SYMLINK_REFUSED: scope_root 为空或禁止符号链接")
    return out.resolve()
def _cli_render(sr: Path, sdir: str) -> Dict[str, str]:
    if str(os.environ.get("GEWU_MOUNT_MODE") or "rw").strip().lower() == "ro": raise ValueError("E_READONLY_MOUNT: 只读挂载下禁止写入显影舞台")
    base = _rjson(sr / sdir / "tmp/stage-delta.json")
    write_cockpit_artifacts(sr, sdir, base if isinstance(base, dict) else {})
    return {"delta_rel": f"{sdir}/tmp/stage-delta.json", "html_rel": f"{sdir}/tmp/cockpit.html"}
def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="Gewu Cockpit Stage local loopback server")
    sub = ap.add_subparsers(dest="cmd", required=True)
    [(p := sub.add_parser(nm, help=hl), p.add_argument("--domain-dir", default=""), p.add_argument("--scope-root", required=True), p.add_argument("--system-dir", default="90-system"), (nm == "serve" and (p.add_argument("--port", type=int, default=0), p.add_argument("--idle-sec", type=int, default=1800)))) for nm, hl in (("serve", "Start hardened loopback SSE cockpit bridge"), ("render", "Render offline cockpit.html from stage-delta.json"))]
    args = ap.parse_args(argv)
    _dd = args.domain_dir or os.environ.get("GEWU_CARTRIDGE_PATH") or ""
    sr, sdir = _resolve_sroot_arg(args.scope_root, Path(_dd).resolve() if _dd else Path(__file__).resolve().parents[1]), str(args.system_dir or "90-system").strip("/")
    print(json.dumps({"ok": True, "data": _cli_render(sr, sdir) if args.cmd == "render" else serve_cockpit_bridge(sr, port=args.port, idle_timeout_sec=args.idle_sec, system_dir=sdir)}, ensure_ascii=False))
    return 0
if __name__ == "__main__": raise SystemExit(main())
