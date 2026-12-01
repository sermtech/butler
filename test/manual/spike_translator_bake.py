"""Scorer for the offline translation bake-off (`docs/live-translator.md` section 17).

Not a test -- nothing asserts, and `manual/` is excluded by `pytest.ini`.

    uv run --no-project --with sacrebleu python -X utf8
        test\\manual\\spike_translator_bake.py --data E:/Butler-Spike/translator [--short]

Reads every engine file in `<data>/bake/*.json` (contract: `bake/CONTRACT.md`)
and the online baseline in `<data>/mt.json` (google, brain pools), and prints
one table: chrF per direction from reference text and from recognizer text,
and the sequential latency median / p90 per direction. Clip ids repeat across
languages, so every lookup keys on (id, lang). `--short` also prints the 40
short replies side by side.
"""
from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

DIRS = (("en", "en->pt"), ("pt", "pt->en"))


def pct(xs, q):
    xs = sorted(x for x in xs if x is not None)
    return round(xs[int(q * (len(xs) - 1))]) if xs else None


def chrf(sacrebleu, clips, rows, lang, kind):
    got = {(r["id"], r["lang"]): r for r in rows if r["input"] == kind}
    cs = [c for c in clips if c["lang"] == lang]
    if not all((c["id"], lang) in got for c in cs):
        return None, None
    hyps = [got[(c["id"], lang)]["text"] for c in cs]
    errs = sum(1 for c in cs if got[(c["id"], lang)].get("error"))
    return round(sacrebleu.corpus_chrf(hyps, [[c["target_ref"] for c in cs]]).score, 1), errs


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", required=True)
    ap.add_argument("--short", action="store_true")
    args = ap.parse_args()
    import sacrebleu
    root = Path(args.data)
    audio = json.loads((root / "audio.json").read_text(encoding="utf-8"))
    clips = audio["clips"]

    runs = []
    mt = json.loads((root / "mt.json").read_text(encoding="utf-8"))
    for name in sorted({r["engine"] for r in mt["results"]}):
        rows = [{"id": r["id"], "lang": r["lang"], "input": r["input"], "text": r["text"],
                 "error": r.get("error")} for r in mt["results"] if r["engine"] == name]
        lat = [{"lang": x["lang"], "total_ms": x["total_ms"], "error": x["error"]}
               for x in mt["latency"][name]]
        runs.append({"name": f"{name} (online)", "device": "api", "results": rows, "latency": lat,
                     "short": []})
    for f in sorted((root / "bake").glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        runs.append({"name": f.stem, **d})

    print(f"{'engine':<28} {'device':<13} {'en->pt ref/asr':>15} {'pt->en ref/asr':>15}"
          f" {'en->pt ms med/p90':>18} {'pt->en ms med/p90':>18} {'err':>4}")
    for r in runs:
        cells, errs = [], 0
        for lang, _ in DIRS:
            a, ea = chrf(sacrebleu, clips, r["results"], lang, "ref")
            b, eb = chrf(sacrebleu, clips, r["results"], lang, "hyp")
            cells.append(f"{a} / {b}" if a is not None else "not run")
            errs += (ea or 0) + (eb or 0)
        lats = []
        for lang, _ in DIRS:
            xs = [x["total_ms"] for x in r["latency"] if x["lang"] == lang and not x.get("error")]
            errs += sum(1 for x in r["latency"] if x["lang"] == lang and x.get("error"))
            lats.append(f"{round(statistics.median(xs))} / {pct(xs, 0.9)}" if xs else "-")
        print(f"{r['name']:<28} {r.get('device', ''):<13} {cells[0]:>15} {cells[1]:>15}"
              f" {lats[0]:>18} {lats[1]:>18} {errs:>4}")

    if args.short:
        named = [r for r in runs if r["short"]]
        for i, s in enumerate(audio["short"]):
            print(f"\n[{s['lang']}] said {s['text']!r} heard {s['hyp']!r}")
            for r in named:
                o = r["short"][i]
                print(f"   {r['name']:<24} {o.get('error') or o['text']!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
