#!/usr/bin/env python3
"""只读门禁探针 (G04)：剥离代码块、表格与列表后，按 zh/en 双语分流执行套话拦截与散文句长/词数标准差检测。"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from pathlib import Path

COLD_STS = {"superseded", "offline", "retired", "declined"}
FRONTMATTER_RE = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
FENCE_BLOCK_RE = re.compile(r"```.*?```|~~~.*?~~~", re.DOTALL)
WIKILINK_RE = re.compile(r"\[\[(?:[^\]|]+\|)?([^\]]+)\]\]")
ZH_CLICHES = ("赋能", "抓手", "颗粒度", "组合拳", "闭环生态", "致力于", "旨在", "无独有偶", "显而易见")
EN_CLICHES = ("delve into", "testament to", "rich tapestry", "it is important to note", "in conclusion", "game-changer")


def _parse_card(fp: Path) -> tuple[dict, str] | None:
    raw = fp.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    m = FRONTMATTER_RE.match(raw)
    if not m:
        return {"id": fp.stem, "target_lang": "zh", "status": "in_review"}, raw
    meta: dict = {}
    for ln in m.group(1).splitlines():
        if ":" in ln and not ln.lstrip().startswith(("#", "-")):
            k, v = (x.strip() for x in ln.split(":", 1))
            meta[k] = v.strip("\"'")
    if str(meta.get("status") or "") in COLD_STS:
        return None
    body = raw[m.end() :].split("<!-- gewu:auto:start -->", 1)[0]
    return meta, body


def _pure_prose(md_body: str) -> str:
    no_code = FENCE_BLOCK_RE.sub("", md_body)
    lines = []
    for raw_ln in no_code.splitlines():
        ln = raw_ln.strip()
        if not ln or ln.startswith(("#", "|", ">", "-", "*", "+", "!", "<!--")) or re.match(r"^\d+[.)、]\s", ln):
            continue
        lines.append(WIKILINK_RE.sub(r"\1", ln))
    return "\n".join(lines)


def check_single_emission(cid: str, lang: str, md_body: str, min_zh_stdev: float = 5.5, min_en_stdev: float = 4.0) -> list[str]:
    prose = _pure_prose(md_body)
    errs: list[str] = []
    if lang == "en":
        low = prose.lower()
        hits = [w for w in EN_CLICHES if w in low]
        if hits:
            errs.append(f"{cid}: E_EN_CLICHE 英文正文散文命中高频 AI 套话 {hits}")
        sents = [s.strip() for s in re.split(r"[.!?\n]+", prose) if len(s.split()) >= 4]
        if len(sents) >= 6:
            sd = statistics.pstdev(len(s.split()) for s in sents)
            if sd < min_en_stdev:
                errs.append(f"{cid}: E_EN_MONOTONY 英文散文词数标准差过低 ({sd:.1f} < {min_en_stdev})，请穿插长短句改善节奏")
    else:
        hits = [w for w in ZH_CLICHES if w in prose]
        if hits:
            errs.append(f"{cid}: E_ZH_CLICHE 中文正文散文命中禁用黑话套话 {hits}")
        sents = [s.strip() for s in re.split(r"[。！？!?；;\n]+", prose) if len(s.strip()) >= 5]
        if len(sents) >= 6:
            sd = statistics.pstdev(len(s) for s in sents)
            if sd < min_zh_stdev:
                errs.append(f"{cid}: E_ZH_MONOTONY 中文散文句长标准差过低 ({sd:.1f} < {min_zh_stdev})，存在机械整齐排比句")
    return errs


def main() -> int:
    ap = argparse.ArgumentParser(description="Read-only bilingual prose cliche & sentence rhythm variance probe")
    ap.add_argument("--snapshot-root", default="")
    ap.add_argument("--package", default="")
    ap.add_argument("--draft-file", default="")
    ap.add_argument("--lang", choices=["zh", "en"], default="zh")
    args = ap.parse_args()

    failures: list[str] = []
    blames: list[str] = []
    if args.draft_file:
        dp = Path(args.draft_file)
        parsed = _parse_card(dp)
        if parsed:
            errs = check_single_emission(dp.stem, args.lang, parsed[1])
            failures.extend(errs)
            if errs:
                blames.append(dp.stem)
    else:
        edir = Path(args.snapshot_root) / "C05-emits"
        if edir.is_dir():
            for fp in sorted(edir.glob("EMT-*.md")):
                parsed = _parse_card(fp)
                if not parsed:
                    continue
                meta, body = parsed
                cid = str(meta.get("id") or fp.stem)
                if args.package and cid != args.package:
                    continue
                errs = check_single_emission(cid, str(meta.get("target_lang") or "zh"), body)
                if errs:
                    failures.extend(errs)
                    blames.append(cid)

    sys.stdout.write(json.dumps({"passed": not failures, "failures": failures, "blame_ids": blames}, ensure_ascii=False) + "\n")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
