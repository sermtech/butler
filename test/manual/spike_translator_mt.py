"""SPIKE S3 and the translation half of S5 for `docs/live-translator.md`.

Not a test -- nothing asserts, and `manual/` is excluded by `pytest.ini`.

    uv run --no-project --with sacrebleu python -X utf8
        test\\manual\\spike_translator_mt.py --data E:/Butler-Spike/translator

Reads `audio.json` (written by `spike_translator_audio.py`), writes
`mt.json` and prints a table. Standalone on purpose: no daemon import, so
the scorer comes from `uv --with` and the project venv is left alone.

Engines:
- `brain:<pool>` -- an ocbridge pool on 127.0.0.1:8765, streamed, so time to
  the first content token is measured beside the total.
- `google` -- the keyless `translate_a/single?client=gtx` endpoint, which is
  UNOFFICIAL (no SLA, may rate-limit); one GET, total time only.

Every clip is translated twice: from its REFERENCE text (machine translation
alone) and from the recognizer's text (what a live turn would hand over), so
recognition loss and translation loss can be told apart. Quality is chrF
against the FLEURS reference in the other language. Latency is measured in a
separate SEQUENTIAL pass, because the quality pass runs calls in parallel.
A failed call is recorded, counted and printed, and scores as empty text.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import re
import statistics
import time
import urllib.parse
import urllib.request
from pathlib import Path

OCBRIDGE = "http://127.0.0.1:8765/v1/chat/completions"
POOLS = ("pool:deepseek-flash", "pool:glm-flash")
NAMES = {"en": "English", "pt": "Brazilian Portuguese"}
GTX = {"en": "en", "pt": "pt"}

SYSTEM = (
    "You are a live interpreter between Brazilian Portuguese and English. "
    "Translate the user's message from {src} to {tgt}. Register: casual but "
    "respectful; in Portuguese use 'voc\u00ea', never 'tu', and no slang the "
    "speaker did not use. Keep names and numbers. Reply with the translation "
    "only: no quotes, no notes, no explanation.")


def brain(pool: str, text: str, src: str, tgt: str) -> dict:
    body = json.dumps({
        "model": pool, "stream": True, "temperature": 0, "max_tokens": 600,
        "messages": [{"role": "system", "content": SYSTEM.format(src=NAMES[src], tgt=NAMES[tgt])},
                     {"role": "user", "content": text}]}).encode()
    req = urllib.request.Request(OCBRIDGE, data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    first, parts = None, []
    with urllib.request.urlopen(req, timeout=90) as resp:
        for raw in resp:
            line = raw.decode("utf-8").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            ev = json.loads(data)
            for ch in ev.get("choices", []):
                piece = (ch.get("delta") or {}).get("content") or ""
                if piece:
                    if first is None:
                        first = (time.perf_counter() - t0) * 1000
                    parts.append(piece)
    out = re.sub(r"<think>.*?</think>", "", "".join(parts), flags=re.S).strip()
    return {"text": out, "first_ms": first, "total_ms": (time.perf_counter() - t0) * 1000}


def google(text: str, src: str, tgt: str) -> dict:
    url = ("https://translate.googleapis.com/translate_a/single?client=gtx"
           f"&sl={GTX[src]}&tl={GTX[tgt]}&dt=t&q={urllib.parse.quote(text)}")
    t0 = time.perf_counter()
    with urllib.request.urlopen(url, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    total = (time.perf_counter() - t0) * 1000
    out = "".join(seg[0] for seg in data[0] if seg and seg[0])
    return {"text": out.strip(), "first_ms": total, "total_ms": total}


def engines() -> dict:
    e = {f"brain:{p}": (lambda p: lambda t, s, g: brain(p, t, s, g))(p) for p in POOLS}
    e["google"] = google
    return e


def call(fn, text, src, tgt) -> dict:
    if not text.strip():
        return {"text": "", "error": "empty input", "first_ms": None, "total_ms": None}
    try:
        return fn(text, src, tgt)
    except Exception as ex:                                    # noqa: BLE001
        return {"text": "", "error": f"{type(ex).__name__}: {ex}",
                "first_ms": None, "total_ms": None}


def med(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs)) if xs else None


def p90(xs):
    xs = sorted(x for x in xs if x is not None)
    return round(xs[int(0.9 * (len(xs) - 1))]) if xs else None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", required=True)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--latency-n", type=int, default=25, help="per direction")
    args = ap.parse_args()
    import sacrebleu       # scoring only; the try-it app imports this file without it
    root = Path(args.data)
    clips = json.loads((root / "audio.json").read_text(encoding="utf-8"))["clips"]
    eng = engines()

    jobs = [(name, c, kind) for name in eng for c in clips for kind in ("ref", "hyp")]
    results: dict[tuple, dict] = {}
    with cf.ThreadPoolExecutor(args.workers) as pool:
        futs = {pool.submit(call, eng[n], c[k], c["lang"], "pt" if c["lang"] == "en" else "en"):
                (n, c["id"], c["lang"], k) for n, c, k in jobs}
        for i, f in enumerate(cf.as_completed(futs), 1):
            results[futs[f]] = f.result()
            if i % 100 == 0:
                print(f"[S3] {i}/{len(jobs)} translations")

    lat: dict[str, list] = {n: [] for n in eng}
    for n in eng:                                  # sequential: honest latency
        for lang in ("en", "pt"):
            for c in [c for c in clips if c["lang"] == lang][: args.latency_n]:
                r = call(eng[n], c["hyp"], lang, "pt" if lang == "en" else "en")
                lat[n].append({"lang": lang, **{k: r.get(k) for k in ("first_ms", "total_ms", "error")}})

    rows = []
    print("\n[S3] chrF against the FLEURS reference (higher is better)")
    print(f"{'engine':<26} {'dir':<6} {'from ref':>9} {'from asr':>9} {'errors':>7}")
    for n in eng:
        for lang in ("en", "pt"):
            cs = [c for c in clips if c["lang"] == lang]
            line = {"engine": n, "dir": f"{lang}->{'pt' if lang == 'en' else 'en'}"}
            errs = 0
            for k in ("ref", "hyp"):
                hyps = [results[(n, c["id"], lang, k)]["text"] for c in cs]
                errs += sum(1 for c in cs if results[(n, c["id"], lang, k)].get("error"))
                line[k] = round(sacrebleu.corpus_chrf(hyps, [[c["target_ref"] for c in cs]]).score, 1)
            line["errors"] = errs
            rows.append(line)
            print(f"{n:<26} {line['dir']:<6} {line['ref']:>9} {line['hyp']:>9} {errs:>7}")

    print("\n[S5] translation latency, sequential, from recognizer text (ms)")
    print(f"{'engine':<26} {'first med':>9} {'first p90':>9} {'total med':>9} {'total p90':>9} {'errors':>7}")
    for n, ls in lat.items():
        print(f"{n:<26} {med([x['first_ms'] for x in ls]):>9} {p90([x['first_ms'] for x in ls]):>9}"
              f" {med([x['total_ms'] for x in ls]):>9} {p90([x['total_ms'] for x in ls]):>9}"
              f" {sum(1 for x in ls if x['error']):>7}")

    errors = sorted({r["error"] for r in results.values() if r.get("error")})
    for e in errors[:10]:
        print(f"  ERROR seen: {e}")
    samples = [{"engine": n, "id": i, "lang": l, "input": k, **r}
               for (n, i, l, k), r in results.items()]
    (root / "mt.json").write_text(json.dumps({"scores": rows, "latency": lat,
                                              "results": samples}, ensure_ascii=False, indent=1),
                                  encoding="utf-8")
    print(f"\nwrote {root / 'mt.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
