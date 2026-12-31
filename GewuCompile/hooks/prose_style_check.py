#!/usr/bin/env python3
"""只读门禁探针 (G04)：加载 PRF-* 动态黑名单与标准差配置，剥离多反引号围栏与行内代码后执行双语套话拦截与散文节奏检测。"""
from __future__ import annotations
import argparse, json, re, statistics, sys
from pathlib import Path

COLD_STS = {"superseded", "offline", "retired", "declined"}
FRONTMATTER_RE, FENCE_RE = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL), re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
INLINE_CODE_RE, WIKILINK_RE = re.compile(r"(`+)(?!`)(?:(?!\1).)+?(?<!`)\1"), re.compile(r"\[\[(?:[^\]|]+\|)?([^\]]+)\]\]")
EN_ABBR_RE = re.compile(r"\b(?:e\.g|i\.e|vs|etc|fig|dr|mr|mrs|ms|no|vol)\.", re.I)
ZH_CLICHES = ("赋能", "抓手", "颗粒度", "组合拳", "闭环生态", "致力于", "旨在", "无独有偶", "显而易见")
EN_CLICHES = ("delve into", "testament to", "rich tapestry", "it is important to note", "in conclusion", "game-changer")


def _parse_card(fp: Path) -> tuple[dict, str] | None:
    raw = fp.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    m = FRONTMATTER_RE.match(raw)
    if not m:
        return {"id": fp.stem, "target_lang": "zh", "status": "in_review"}, raw
    meta, ck = {}, ""
    for ln in m.group(1).splitlines():
        st = ln.strip()
        if not st or st.startswith("#"):
            continue
        if ck and ln.startswith("  - "):
            meta.setdefault(ck, []).append(st[2:].strip().strip("\"'"))
        elif ":" in st:
            k, v = (x.strip() for x in st.split(":", 1))
            ck = k if not v else ""
            meta[k] = [] if not v else ([x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip().strip("\"'")] if (v.startswith("[") and v.endswith("]")) else v.strip("\"'"))
        else:
            ck = ""
    if str(meta.get("status") or "") in COLD_STS:
        return None
    return meta, raw[m.end() :].split("<!-- gewu:auto:start -->", 1)[0]


def _load_profiles(snap: Path) -> dict[str, dict]:
    cdir = snap / "C01-specs"
    if not cdir.is_dir():
        return {}
    cards = [p for fp in sorted(cdir.glob("*.md")) if (p := _parse_card(fp))]
    return {str(m.get("id")): m for m, _ in cards if m.get("object_type") == "style_profile" or str(m.get("id") or "").startswith("PRF-")}


def _pure_prose(md_body: str) -> str:
    lines, fence = [], None
    for raw_ln in md_body.splitlines():
        mf = FENCE_RE.match(re.sub(r"^(?: {0,3}>\s?)+", "", raw_ln))
        if mf:
            mk, tail = mf.group(1), mf.group(2).strip()
            fence = mk if fence is None else (None if mk[0] == fence[0] and len(mk) >= len(fence) and not tail else fence)
        elif fence is None:
            ln = raw_ln.strip()
            if ln and not ln.startswith(("#", "|", ">", "-", "*", "+", "!", "<!--")) and not re.match(r"^\d+[.)、]\s", ln):
                lines.append(WIKILINK_RE.sub(r"\1", INLINE_CODE_RE.sub("code", ln)))
    return "\n".join(lines)


def _profile_opts(prf: dict | None) -> tuple[float | None, list[str]]:
    if not prf:
        return None, []
    raw_sd, raw_bl = prf.get("min_sentence_stdev"), (prf.get("extra_blacklist") or [])
    sd_val = float(raw_sd) if str(raw_sd or "").replace(".", "", 1).isdigit() else None
    bl_list = [str(x).strip() for x in (raw_bl if isinstance(raw_bl, list) else str(raw_bl).split(",")) if str(x).strip()]
    return sd_val, bl_list


def check_single_emission(cid: str, lang: str, md_body: str, *, min_stdev: float | None = None, extra_blacklist: list[str] | None = None) -> list[str]:
    prose = _pure_prose(md_body)
    low, errs = prose.lower(), []
    ext_hits = [w for w in (extra_blacklist or []) if w and (w.lower() in low if w.isascii() else w in prose)]
    if ext_hits:
        errs.append(f"{cid}: E_PRF_BLACKLIST 正文散文命中 PRF 文风包自定义禁用词 {ext_hits}")
    if lang == "en":
        eff_min = 4.0 if min_stdev is None else min_stdev
        hits = [w for w in EN_CLICHES if w in low]
        if hits:
            errs.append(f"{cid}: E_EN_CLICHE 英文正文散文命中高频 AI 套话 {hits}")
        norm = EN_ABBR_RE.sub(lambda m: m.group(0).replace(".", ""), re.sub(r"(?<=\d)\.(?=\d)", "_", prose))
        sents = [s.strip() for s in re.split(r"[.!?\n]+", norm) if len(s.split()) >= 4]
        if len(sents) >= 4 and (sd := statistics.pstdev(len(s.split()) for s in sents)) < eff_min:
            errs.append(f"{cid}: E_EN_MONOTONY 英文散文词数标准差过低 ({sd:.1f} < {eff_min})，请穿插长短句改善节奏")
    else:
        eff_min = 5.5 if min_stdev is None else min_stdev
        hits = [w for w in ZH_CLICHES if w in prose]
        if hits:
            errs.append(f"{cid}: E_ZH_CLICHE 中文正文散文命中禁用黑话套话 {hits}")
        sents = [s.strip() for s in re.split(r"[。！？!?；;\n]+", prose) if len(s.strip()) >= 5]
        if len(sents) >= 4 and (sd := statistics.pstdev(len(s) for s in sents)) < eff_min:
            errs.append(f"{cid}: E_ZH_MONOTONY 中文散文句长标准差过低 ({sd:.1f} < {eff_min})，存在机械整齐排比句")
    return errs


def main() -> int:
    ap = argparse.ArgumentParser(description="Read-only bilingual prose cliche & PRF-aware sentence rhythm probe")
    for flg in ("--snapshot-root", "--package", "--draft-file", "--profile-file"):
        ap.add_argument(flg, default="")
    ap.add_argument("--lang", choices=["zh", "en"], default="zh")
    args = ap.parse_args()
    failures, blames = [], []
    if args.draft_file:
        dp = Path(args.draft_file)
        parsed = _parse_card(dp)
        prf_p = _parse_card(Path(args.profile_file)) if args.profile_file and Path(args.profile_file).is_file() else None
        sd_v, bl_v = _profile_opts(prf_p[0] if prf_p else None)
        errs = check_single_emission(dp.stem, str(parsed[0].get("target_lang") or args.lang), parsed[1], min_stdev=sd_v, extra_blacklist=bl_v) if parsed else []
        if errs:
            failures.extend(errs)
            blames.append(dp.stem)
    else:
        snap = Path(args.snapshot_root)
        profiles, edir = _load_profiles(snap), snap / "C05-emits"
        for fp in (sorted(edir.glob("EMT-*.md")) if edir.is_dir() else ()):
            parsed = _parse_card(fp)
            if not parsed:
                continue
            meta, body = parsed
            cid, pid = str(meta.get("id") or fp.stem), str(meta.get("profile_id") or "").strip()
            if args.package and cid != args.package:
                continue
            prf_obj = profiles.get(pid) or (next(iter(profiles.values())) if (profiles and not pid.startswith("PRF-") and pid) else None)
            sd_v, bl_v = _profile_opts(prf_obj)
            errs = ([f"{cid}: E_MISSING_PROFILE 绑定的文风目标包 {pid or '<empty>'} 不存在或已下线"] if (profiles and (not pid or (pid.startswith("PRF-") and pid not in profiles))) else []) + check_single_emission(cid, str(meta.get("target_lang") or "zh"), body, min_stdev=sd_v, extra_blacklist=bl_v)
            if errs:
                failures.extend(errs)
                blames.append(cid)
    sys.stdout.write(json.dumps({"passed": not failures, "failures": failures, "blame_ids": blames}, ensure_ascii=False) + "\n")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
