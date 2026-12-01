"""SPIKE S7 for `docs/live-translator.md` section 12: mid-sentence pauses.

Not a test -- nothing asserts, and `manual/` is excluded by `pytest.ini`.
Runs in its own uv environment (playwright, numpy); never imports daemon code.

    uv run --no-project --with playwright --with numpy python -X utf8
        test\\manual\\spike_translator_pauses.py build --data E:/Butler-Spike/translator
    ... run --data <dir> --url http://127.0.0.1:8791/ --config defaults --settings "{}"
    ... report --data <dir>

build: FLEURS test sentences (5-12 s, `--n` per language, seeded) with the
  longest low-energy dip in their middle 30-70% widened by each `--gaps` ms.
  Writes `<data>/pauses/*.wav` (1 s lead, 9 s tail) and `index.json`.
run: one fresh headless Chrome per clip, the clip as its fake microphone, the
  try-it page at `--url` with `--settings` written to its localStorage before
  load. Waits for the page to go quiet, then reads its cards. Each clip is
  scored: WHOLE (one turn, covering >= 80% of the reference words), JOINED
  (one turn that the page joined from parts), CUT (two or more turns), or
  LOST (one turn missing > 20% of the words: the end was never heard).
  Writes `<data>/pauses/result-<config>.json`.
report: the table per config and gap.

The fake microphone plays in real time, so a run takes about 20 s per clip.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import re
import statistics
import sys
import time
import unicodedata
import wave
from pathlib import Path

import numpy as np

FLEURS = {"en": "en_us", "pt": "pt_br"}


def read_float_wav(path: Path) -> np.ndarray:
    raw = path.read_bytes()
    pos, fmt, data = 12, None, None
    while pos + 8 <= len(raw):
        cid, size = raw[pos:pos + 4], int.from_bytes(raw[pos + 4:pos + 8], "little")
        if cid == b"fmt ":
            fmt = raw[pos + 8:pos + 8 + size]
        elif cid == b"data":
            data = raw[pos + 8:pos + 8 + size]
        pos += 8 + size + (size & 1)
    shape = (int.from_bytes(fmt[0:2], "little"), int.from_bytes(fmt[2:4], "little"),
             int.from_bytes(fmt[4:8], "little"), int.from_bytes(fmt[14:16], "little"))
    if shape != (3, 1, 16000, 32):
        raise ValueError(f"{path}: want float32 mono 16 kHz, got {shape}")
    return np.frombuffer(data, dtype="<f4")


def load_tsv(path: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        f = line.split("\t")
        out.setdefault(f[0], {"wav": f[1], "raw": f[2]})
    return out


def words(text: str) -> list[str]:
    bare = "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))
    return re.sub(r"[^\w\s']", " ", bare).split()


def widen(x: np.ndarray, gap_ms: int) -> tuple[np.ndarray, float]:
    """Insert `gap_ms` of silence at the middle of the longest quiet run in
    the middle 30-70% of the clip. Returns the new clip and the cut second."""
    fr = 320
    r = np.array([np.sqrt(np.mean(x[i:i + fr] ** 2)) for i in range(0, len(x) - fr, fr)])
    lo, hi = int(len(r) * 0.3), int(len(r) * 0.7)
    q, thr = r[lo:hi], np.percentile(r, 20)
    best, i = (0, lo + (hi - lo) // 2), 0
    while i < len(q):
        j = i
        while j < len(q) and q[j] <= thr:
            j += 1
        if j - i > best[0]:
            best = (j - i, lo + i)
        i = j + 1
    cut = (best[1] + best[0] // 2) * fr
    return np.concatenate([x[:cut], np.zeros(16 * gap_ms, dtype=x.dtype), x[cut:]]), cut / 16000


def write_wav(path: Path, x: np.ndarray):
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(pcm)


def build(args) -> int:
    root = Path(args.data)
    out = root / "pauses"
    out.mkdir(exist_ok=True)
    tsv = {k: load_tsv(root / "fleurs" / f"{v}-test.tsv") for k, v in FLEURS.items()}
    shared = sorted(set(tsv["en"]) & set(tsv["pt"]))
    rnd = random.Random(args.seed)
    index = []
    for lang in ("en", "pt"):
        picked = []
        for cid in rnd.sample(shared, len(shared)):
            x = read_float_wav(root / "fleurs" / FLEURS[lang] / "test" / tsv[lang][cid]["wav"])
            if 5 <= len(x) / 16000 <= 12:
                picked.append((cid, x))
            if len(picked) == args.n:
                break
        for cid, x in picked:
            for gap in args.gaps:
                y, cut_s = widen(x, gap)
                name = f"{lang}_{cid}_{gap}.wav"
                write_wav(out / name, np.concatenate([np.zeros(16000, dtype=y.dtype), y,
                                                      np.zeros(16 * 9000, dtype=y.dtype)]))
                index.append({"file": name, "lang": lang, "id": cid, "gap": gap, "cut_s": round(cut_s, 2),
                              "secs": round(len(y) / 16000 + 10, 1), "ref": tsv[lang][cid]["raw"]})
    (out / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {len(index)} clips to {out}")
    return 0


async def one(pw, url: str, settings: dict, wav: Path, secs: float) -> dict:
    b = await pw.chromium.launch(channel="chrome", headless=True, args=[
        "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
        f"--use-file-for-fake-audio-capture={wav.as_posix()}%noloop",
        "--autoplay-policy=no-user-gesture-required"])
    try:
        ctx = await b.new_context(ignore_https_errors=True)
        await ctx.add_init_script("localStorage.setItem('tl-spike-settings-v1', %s);"
                                  "localStorage.removeItem('tl-spike-learned-v1');" % json.dumps(json.dumps(settings)))
        pg = await ctx.new_page()
        errs: list[str] = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto(url, wait_until="domcontentloaded")
        await pg.wait_for_function("document.querySelector('#micBtn') !== null", timeout=30000)
        await pg.click("#micBtn")
        t0, quiet_since = time.time(), None
        while time.time() - t0 < secs + 20:
            idle = await pg.evaluate("E.state === 'listening' && !E.U && !E.T")
            if time.time() - t0 > secs and idle:
                quiet_since = quiet_since or time.time()
                if time.time() - quiet_since > 1.5:
                    break
            else:
                quiet_since = None
            await asyncio.sleep(0.25)
        cards = await pg.evaluate("""() => [...document.querySelectorAll('.card')].map(c => ({
            err: c.classList.contains('err'), say: c.classList.contains('say'),
            heard: (c.querySelector('.heard') || {}).innerText || '',
            msg: (c.querySelector('.errmsg') || {}).innerText || '',
            tags: (c.querySelector('.tags') || {}).innerText || '',
            why: (c.querySelector('details.why summary') || {}).innerText || ''}))""")
        return {"cards": cards, "errors": errs}
    finally:
        await b.close()


async def run_async(args) -> int:
    from playwright.async_api import async_playwright
    root = Path(args.data) / "pauses"
    index = json.loads((root / "index.json").read_text(encoding="utf-8"))
    if args.only:
        index = index[: args.only]
    if args.files:
        index = [i for i in index if i["file"] in args.files.split(",")]
    settings = json.loads(args.settings)
    rows = []
    async with async_playwright() as pw:
        for k, item in enumerate(index, 1):
            res = await one(pw, args.url, settings, root / item["file"], item["secs"])
            turns = [c for c in res["cards"] if not c["err"] and not c["say"]]
            ref = set(words(item["ref"]))
            heard = set(w for c in turns for w in words(c["heard"].replace("cut in", " ")))
            last = set(words(turns[-1]["heard"])) if turns else set()
            cover_all = len(ref & heard) / max(1, len(ref))
            cover_last = len(ref & last) / max(1, len(ref))
            if len(turns) >= 2:
                verdict = "CUT"
            elif not turns or cover_last < 0.8:
                verdict = "LOST"
            elif "joined" in turns[0]["tags"]:
                verdict = "JOINED"
            else:
                verdict = "WHOLE"
            row = {**{k2: item[k2] for k2 in ("file", "lang", "gap")}, "verdict": verdict, "turns": len(turns),
                   "cover_all": round(cover_all, 2), "cover_last": round(cover_last, 2),
                   "errors": len([c for c in res["cards"] if c["err"]]) + len(res["errors"]),
                   "cards": res["cards"]}
            rows.append(row)
            print(f"[{args.config}] {k}/{len(index)} {item['file']}: {verdict} turns={len(turns)} "
                  f"cover={cover_last:.2f} errors={row['errors']}", flush=True)
    (root / f"result-{args.config}.json").write_text(
        json.dumps({"config": args.config, "settings": settings, "rows": rows}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    return 0


def report(args) -> int:
    root = Path(args.data) / "pauses"
    print(f"{'config':<12} {'gap':>5} {'n':>3} {'WHOLE':>6} {'JOINED':>7} {'CUT':>4} {'LOST':>5} {'kept':>6} {'errors':>7}")
    for f in sorted(root.glob("result-*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        for gap in sorted({r["gap"] for r in d["rows"]}):
            rs = [r for r in d["rows"] if r["gap"] == gap]
            c = {v: sum(1 for r in rs if r["verdict"] == v) for v in ("WHOLE", "JOINED", "CUT", "LOST")}
            kept = (c["WHOLE"] + c["JOINED"]) / len(rs)
            print(f"{d['config']:<12} {gap:>5} {len(rs):>3} {c['WHOLE']:>6} {c['JOINED']:>7} {c['CUT']:>4} "
                  f"{c['LOST']:>5} {kept:>6.0%} {sum(r['errors'] for r in rs):>7}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--data", required=True)
    b.add_argument("--n", type=int, default=10)
    b.add_argument("--gaps", type=lambda s: [int(x) for x in s.split(",")], default=[400, 700, 1000])
    b.add_argument("--seed", type=int, default=11)
    r = sub.add_parser("run")
    r.add_argument("--data", required=True)
    r.add_argument("--url", required=True)
    r.add_argument("--config", required=True)
    r.add_argument("--settings", default="{}")
    r.add_argument("--only", type=int, default=0)
    r.add_argument("--files", default="", help="comma-separated clip names")
    p = sub.add_parser("report")
    p.add_argument("--data", required=True)
    args = ap.parse_args()
    if args.cmd == "build":
        return build(args)
    if args.cmd == "run":
        return asyncio.run(run_async(args))
    return report(args)


if __name__ == "__main__":
    sys.exit(main())
