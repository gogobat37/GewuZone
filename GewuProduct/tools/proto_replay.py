#!/usr/bin/env python3
"""Stateless workbench HTML prototype scaffolder & offline CSP dual-viewport (1440x900 / 1280x600) Chromium verifier (zero formal volume writes)."""
from __future__ import annotations
import argparse, base64, hashlib, html.parser, json, os, re, shutil, subprocess, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

sys.path[:0] = [str(p) for _d in (Path(__file__).resolve().parent,) for p in (_d, _d.parents[1] / "packs", _d.parents[1] / "GewuSpace/tools/std-ops", _d.parents[1] / "GewuForge/substrate/tool-catalog") if p.is_dir()]
import tool_sdk

VIEWPORTS = [{"width": 1440, "height": 900}, {"width": 1280, "height": 600}]
_SPEC_RE = re.compile(r"^SPEC-(?:[0-9]{4,}|[0-9a-f]{6,12})$")
_sha16 = lambda b: hashlib.sha256(b).hexdigest()[:16]

NODE_REPLAY_JS = r"""
const fs = require('fs'), {chromium} = require(process.env.GEWU_PLAYWRIGHT_MODULE || 'playwright');
const launch = () => chromium.launch({headless: true}).catch(() => chromium.launch({headless: true, args: ['--no-sandbox', '--single-process', '--no-zygote', '--disable-gpu']}));
(async () => {
  const {htmlB64, routes, viewports} = JSON.parse(fs.readFileSync(0, 'utf8'));
  const browser = await launch(), completed = [], errors = [];
  const csp = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; connect-src 'none'";
  try {
    for (const vp of viewports) for (const rt of routes) {
      const ctx = await browser.newContext({viewport: vp, serviceWorkers: 'block'}), url = 'https://prototype.invalid/';
      await ctx.route('**/*', r => r.request().url() === url ? r.fulfill({contentType: 'text/html; charset=utf-8', headers: {'Content-Security-Policy': csp}, body: Buffer.from(htmlB64, 'base64')}) : r.abort());
      const page = await ctx.newPage(); page.setDefaultTimeout(3500); page.on('pageerror', e => errors.push(String(e.message || e)));
      await page.goto(url);
      if (await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 2)) throw new Error(`viewport ${vp.width}x${vp.height} 发生整页横向滚动溢出`);
      for (const [i, st] of (rt.steps || []).entries()) {
        if (st.click) await ((st.click.startsWith('#') || st.click.startsWith('.')) ? page.locator(st.click).first() : page.getByRole('button', {name: st.click, exact: true})).click();
        else if (st.fill) await page.locator(st.fill).fill(String(st.value ?? ''));
        else if (st.select) await page.locator(st.select).selectOption(String(st.value ?? ''));
        else if (st.press) await page.keyboard.press(String(st.key || st.press));
        else if (st.expect) {
          const loc = page.locator(st.expect).first();
          await loc.waitFor({state: (st.state === 'hidden' || st.state === 'closed') ? 'hidden' : 'visible'});
          if (st.text !== undefined) {
            const txt = (await loc.textContent() || '').replace(/\s+/g, ' ').trim();
            if (!txt.includes(String(st.text).trim())) throw new Error(`step ${i+1} expected '${st.text}' got '${txt}'`);
          }
        }
      }
      completed.push(`${rt.name}@${vp.width}x${vp.height}`); await ctx.close();
    }
    if (errors.length) throw new Error('JS pageerror: ' + errors[0]);
    process.stdout.write(JSON.stringify({ok: true, completed}));
  } catch (e) { process.stdout.write(JSON.stringify({ok: false, error: String(e.message || e), completed})); process.exitCode = 2; }
  finally { await browser.close(); }
})();
"""


class DOMScan(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__(); self.ids: Set[str] = set(); self.dups: List[str] = []; self.anchors: Set[str] = set(); self.cdns: List[str] = []
    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        ad = {k.lower(): (v or "") for k, v in attrs}
        if ad.get("id"):
            i = ad["id"].strip()
            if i in self.ids and i not in self.dups: self.dups.append(i)
            self.ids.add(i); self.anchors.add(i)
        for k in ("data-anchor", "data-slot"):
            if ad.get(k): self.anchors.add(ad[k].strip().lstrip("#"))
        for uk in ("src", "href"):
            v = ad.get(uk, "").strip()
            if tag.lower() in ("script", "link", "img", "iframe") and v.lower().startswith(("http://", "https://", "//")): self.cdns.append(f"<{tag} {uk}={v}>")


def _find_playwright_node(ws: Path) -> Optional[Tuple[str, Dict[str, str]]]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "DYLD_", "LD_"))}
    tc = ws / ".runtime/install-env/js/toolchain"
    tc_node = tc / ("node.exe" if os.name == "nt" else "node")
    node = str(tc_node) if tc_node.is_file() else (shutil.which("node") or "")
    if not node: return None
    if (tc / "node_modules/playwright").is_dir(): env["GEWU_PLAYWRIGHT_MODULE"] = str(tc / "node_modules/playwright")
    for bp in (tc / "browsers", ws / ".local/browsers"):
        if bp.is_dir(): env["PLAYWRIGHT_BROWSERS_PATH"] = str(bp); break
    p = subprocess.run([node, "-e", "require(process.env.GEWU_PLAYWRIGHT_MODULE || 'playwright')"], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=8, check=False)
    return (node, env) if p.returncode == 0 else None


def _run_browser_replay(ws: Path, raw_html: bytes, routes: List[Dict[str, Any]], viewports: List[Dict[str, int]]) -> Tuple[str, List[str], List[str]]:
    pw, active = _find_playwright_node(ws), [r for r in routes if r.get("steps")]
    if not pw or not active: return "static-dom-fallback", [], []
    payload = json.dumps({"htmlB64": base64.b64encode(raw_html).decode("ascii"), "routes": active, "viewports": viewports or VIEWPORTS})
    pr = subprocess.run([pw[0], "-e", NODE_REPLAY_JS], input=payload, capture_output=True, text=True, encoding="utf-8", errors="replace", env=pw[1], timeout=45, check=False)
    jr = json.loads(pr.stdout) if pr.stdout.strip().startswith("{") else {"ok": False, "error": pr.stderr.strip()}
    return "playwright-chromium", (jr.get("completed") or []), ([] if jr.get("ok") else [str(jr.get("error") or "浏览器复测失败")])


def _pkg_pages(ws: Path, alias: str, scope: str, spec_id: str, actor: str = "") -> List[Dict[str, Any]]:
    sp_items = tool_sdk.query_ro(ws, alias, scope, ids=[spec_id], actor=actor)
    if not sp_items: raise ValueError(f"未找到规格包 {spec_id}")
    sm = sp_items[0].get("meta") or sp_items[0]
    mids = [str(x).split("#", 1)[0].strip() for x in (sm.get("member_ids") or []) if str(x).strip().startswith("PG-")]
    rev_hits = tool_sdk.query_ro(ws, alias, scope, obj_type="page", limit=500, actor=actor)
    all_pg_ids = list(dict.fromkeys([*mids, *(str(h["id"]) for h in rev_hits if h.get("id") and any(str(u).split("#", 1)[0].strip() == spec_id for u in (h.get("upstream_ids") or [])))]))
    return tool_sdk.query_ro(ws, alias, scope, ids=all_pg_ids, actor=actor) if all_pg_ids else []


def cmd_scaffold(ws: Path, sroot: Path, scope: str, alias: str, sdir: str, edir: str, wb_id: str, spec_id: str, actor: str = "") -> Dict[str, Any]:
    tool_sdk.assert_writable()
    if not _SPEC_RE.fullmatch(spec_id): raise ValueError(f"E_BOUNDARY_ESCAPE: 非法 SPEC 编号 {spec_id!r}")
    wdir = tool_sdk.resolve_workbench_dir(sroot, wb_id, sdir) / spec_id
    pgs = _pkg_pages(ws, alias, scope, spec_id, actor=actor)
    secs = [f'<article data-page="{pg["id"]}"><h2>{pg.get("title", pg["id"])}</h2>' + "".join(f'<section id="{str(a).split("|",1)[0].strip().lstrip("#")}" class="proto-box">{pg["id"]} · {a}</section>' for a in ((pg.get("meta") or pg).get("anchors") or ["main"])) + "<button type=\"button\" onclick=\"document.getElementById('proto-toast').textContent='已生效'\">提交操作</button></article>" for pg in pgs]
    csp_meta = "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; connect-src 'none'\">"
    html_txt = f"<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>{csp_meta}<title>{spec_id}</title><style>body{{margin:0;padding:16px;font-family:sans-serif;max-width:100%}}.proto-box{{padding:8px;border:1px solid #cbd5e1;margin:8px 0}}</style></head><body>{''.join(secs)}<div id='proto-toast' role='status'>就绪</div></body></html>\n"
    hp = tool_sdk.atomic_write_sandbox(sroot, wdir / "prototype.html", html_txt, system_dir=sdir, exports_dir=edir)
    hsha = _sha16(hp.read_bytes())
    first_anc = "#" + str(((pgs[0].get("meta") or pgs[0]).get("anchors") or ["proto-toast"])[0]).split("|", 1)[0].strip().lstrip("#") if pgs else "#proto-toast"
    sp = tool_sdk.atomic_write_sandbox(sroot, wdir / "scenarios.json", json.dumps({"sha256": hsha, "viewports": VIEWPORTS, "steps": [{"expect": first_anc, "state": "visible"}]}, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir)
    return {"spec_id": spec_id, "workbench": wb_id, "html_file": hp.relative_to(sroot).as_posix(), "scenarios_file": sp.relative_to(sroot).as_posix(), "html_sha16": hsha}


def cmd_check(ws: Path, sroot: Path, scope: str, alias: str, sdir: str, edir: str, wb_id: str, spec_id: str, html_arg: str, scen_arg: str, actor: str = "") -> Dict[str, Any]:
    tool_sdk.assert_writable()
    if not _SPEC_RE.fullmatch(spec_id): raise ValueError(f"E_BOUNDARY_ESCAPE: 非法 SPEC 编号 {spec_id!r}")
    wdir = tool_sdk.resolve_workbench_dir(sroot, wb_id, sdir) / spec_id
    html_path = tool_sdk.within_fence(sroot, Path(html_arg) if Path(html_arg).is_absolute() else (sroot / html_arg.lstrip("/"))) if html_arg else (wdir / "prototype.html")
    if not html_path.is_file(): raise ValueError(f"未找到待检原型 HTML 文件：{html_arg or 'prototype.html'}")
    raw_h = html_path.read_bytes(); hsha = _sha16(raw_h); sc = DOMScan(); sc.feed(raw_h.decode("utf-8", "replace"))
    pgs = _pkg_pages(ws, alias, scope, spec_id, actor=actor)
    req_ancs = {str(a).split("|", 1)[0].strip().lstrip("#"): pg["id"] for pg in pgs for a in ((pg.get("meta") or pg).get("anchors") or []) if str(a).strip()}
    errs = [*(f"重复 HTML id '#{d}'" for d in sc.dups), *(f"外部 CDN 泄露 {c}" for c in sc.cdns), *(f"{pid} 缺少锚点 '#{a}'" for a, pid in sorted(req_ancs.items()) if a not in sc.anchors)]
    sp_in = tool_sdk.within_fence(sroot, Path(scen_arg) if Path(scen_arg).is_absolute() else (sroot / scen_arg.lstrip("/"))) if scen_arg else (html_path.parent / "scenarios.json")
    scen = json.loads(sp_in.read_text("utf-8")) if sp_in.is_file() else {"sha256": hsha, "viewports": VIEWPORTS, "steps": []}
    engine, completed, b_errs = ("static-dom-fallback", [], []) if errs else _run_browser_replay(ws, raw_h, [{"name": "main", "steps": scen.get("steps") or []}], scen.get("viewports") or VIEWPORTS)
    errs.extend(b_errs)
    if errs: raise ValueError("原型复测未通过：" + "；".join(errs))
    hp_out = tool_sdk.atomic_write_sandbox(sroot, wdir / "prototype.html", raw_h, system_dir=sdir, exports_dir=edir)
    sp_out = tool_sdk.atomic_write_sandbox(sroot, wdir / "scenarios.json", json.dumps({**scen, "sha256": hsha, "viewports": scen.get("viewports") or VIEWPORTS}, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir)
    r_h, r_s = hp_out.relative_to(sroot).as_posix(), sp_out.relative_to(sroot).as_posix()
    up_json = json.dumps([spec_id, *[p["id"] for p in pgs]], ensure_ascii=False)
    degraded = bool(engine == "static-dom-fallback" and (scen.get("steps") or []))
    return {
        "spec_id": spec_id, "verdict": "pass", "engine": engine, "html_sha16": hsha, "completed_runs": completed, "draft_files": {"entry_html": r_h, "scenarios": r_s},
        **({"degraded_static_only": True, "warning": "当前环境未检测到 Playwright/Chromium，仅完成静态 DOM/锚点/离线 CSP 核验，未执行动态交互步骤与双视口溢出实测"} if degraded else {}),
        "next_put_command": f"./gewu.command {alias} put --scope \"{scope}\" --type prototype --set title=\"01-{spec_id} 交互原型\" --set upstream_ids='{up_json}' --attach entry_html={r_h} --attach scenarios={r_s} --body-file -",
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Stateless workbench prototype scaffolder & offline CSP dual-viewport Chromium verifier")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ps = sub.add_parser("scaffold"); ps.add_argument("--scope", required=True); ps.add_argument("--workbench", required=True); ps.add_argument("--spec", required=True); ps.add_argument("--actor", default="")
    pc = sub.add_parser("check"); pc.add_argument("--scope", required=True); pc.add_argument("--workbench", required=True); pc.add_argument("--spec", required=True); pc.add_argument("--html", default=""); pc.add_argument("--scenarios", default=""); pc.add_argument("--actor", default="")
    sub.add_parser("probe-browser")
    a = ap.parse_args(argv); dom = Path(__file__).resolve().parents[1]; ws = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or dom.parent).resolve()
    try:
        if a.cmd == "probe-browser": data: Any = {"playwright_available": _find_playwright_node(ws) is not None}
        else:
            sroot, sc, alias, sdir, edir = tool_sdk.resolve_scope_root(dom, a.scope)
            data = cmd_scaffold(ws, sroot, sc, alias, sdir, edir, a.workbench, a.spec, actor=a.actor) if a.cmd == "scaffold" else cmd_check(ws, sroot, sc, alias, sdir, edir, a.workbench, a.spec, a.html, a.scenarios, actor=a.actor)
        sys.stdout.write(json.dumps({"ok": True, "data": data}, ensure_ascii=False, indent=2) + "\n"); return 0
    except Exception as exc:  # noqa: BLE001
        sys.stdout.write(json.dumps({"ok": False, "error": tool_sdk.redact_paths(str(exc))}, ensure_ascii=False) + "\n"); return 2


if __name__ == "__main__": raise SystemExit(main())
