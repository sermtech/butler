"""SPIKE S1, S2 and the speech half of S5 for `docs/live-translator.md`.

Not a test -- nothing asserts, and `manual/` is excluded by `pytest.ini`.

    .venv\\Scripts\\python.exe -X utf8 test\\manual\\spike_translator_audio.py
        --data E:/Butler-Spike/translator [--n 100] [--seed 7]
        [--latency low|balanced|accurate] [--out audio.json]

`--data` must already hold FLEURS (`fleurs/<lang>-test.tsv` and the extracted
`fleurs/<lang>/test/*.wav` for `pt_br` and `en_us`). It writes `--out`
(default `audio.json`, which the S3/S4 scripts read) there and prints a summary. Starts no daemon and touches no port; it loads
the real recognizer GGUF and starts Pocket TTS loopback servers.

- S1: the FLEURS ids both languages share (FLEURS is parallel), a seeded
  sample of `--n`, plus SHORT_REPLIES synthesized by the real Pocket voices.
- S2: every clip through the real STREAMING recognizer, UNPINNED (as live
  turns run it, `docs/language-auto.md` 1.2). Word error rate per language
  and `finalize_ms`: the recognizer's cost AFTER the last audio, which is
  the slice of the end-of-speech wait it owns.
- S5 (speech half): Pocket's time to first audio for target-language text,
  warm, which is the slice of the wait the speech engine owns.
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
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "test" / "manual"))

from daemon import ports                                       # noqa: E402
from daemon.adapters import tts_pocket                         # noqa: E402,F401
from daemon.engines import stt_engine as S                     # noqa: E402
from spike_language_id import resample_24k_to_16k              # noqa: E402

SLUG = "nemotron-3.5-asr-streaming-0.6b"
BACKEND = "cpu"            # the desk's `asr_engine.backend`
LATENCY = "accurate"       # `asr_latency` default
VOICE = {"pt": "pt_rafael", "en": "en_alba"}
FLEURS = {"pt": "pt_br", "en": "en_us"}
PAD_LEAD = bytes(32 * 300)     # 300 ms of 16 kHz int16 silence
PAD_TAIL = bytes(32 * 600)

# Whole-word answers: the cases `docs/language-auto.md` 4.2 found the
# detector abstains on or gets wrong. ASCII escapes keep the file ASCII.
SHORT_REPLIES = {
    "pt": ["sim", "n\u00e3o", "ok", "t\u00e1 bom", "obrigado", "obrigada",
           "pode ser", "claro", "beleza", "com certeza", "quanto custa",
           "onde fica", "tudo bem", "de nada", "agora n\u00e3o", "talvez",
           "isso mesmo", "entendi", "por favor", "at\u00e9 logo"],
    "en": ["yes", "no", "okay", "sure", "thanks", "thank you", "maybe",
           "of course", "how much", "where is it", "all right",
           "you're welcome", "not now", "got it", "please", "see you",
           "exactly", "I see", "sounds good", "no problem"],
}


def read_float_wav(path: Path) -> bytes:
    """FLEURS ships 32-bit float WAV, which `wave` refuses; parse the RIFF
    chunks and hand back 16 kHz mono int16, refusing any other shape."""
    raw = path.read_bytes()
    if raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise ValueError(f"{path}: not RIFF/WAVE")
    pos, fmt, data = 12, None, None
    while pos + 8 <= len(raw):
        cid, size = raw[pos:pos + 4], int.from_bytes(raw[pos + 4:pos + 8], "little")
        body = raw[pos + 8:pos + 8 + size]
        if cid == b"fmt ":
            fmt = body
        elif cid == b"data":
            data = body
        pos += 8 + size + (size & 1)
    tag = int.from_bytes(fmt[0:2], "little")
    ch = int.from_bytes(fmt[2:4], "little")
    sr = int.from_bytes(fmt[4:8], "little")
    bits = int.from_bytes(fmt[14:16], "little")
    if (tag, ch, sr, bits) != (3, 1, 16000, 32):
        raise ValueError(f"{path}: want float32 mono 16 kHz, got "
                         f"tag={tag} ch={ch} sr={sr} bits={bits}")
    f = np.frombuffer(data, dtype="<f4")
    return (np.clip(f, -1.0, 1.0) * 32767).astype("<i2").tobytes()


def load_tsv(path: Path) -> dict[str, dict]:
    """id -> first row: wav name, raw text, normalized text."""
    out: dict[str, dict] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        f = line.split("\t")
        out.setdefault(f[0], {"wav": f[1], "raw": f[2], "norm": f[3]})
    return out


def norm_words(text: str) -> list[str]:
    return re.sub(r"[^\w\s']", " ", text.lower()).split()


def wer(ref: str, hyp: str) -> float:
    r, h = norm_words(ref), norm_words(hyp)
    d = list(range(len(h) + 1))
    for i, rw in enumerate(r, 1):
        prev, d[0] = d[0], i
        for j, hw in enumerate(h, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (rw != hw))
    return d[len(h)] / max(len(r), 1)


class Recognizer:
    """One StreamingSession reused across clips, one utterance per clip."""

    def __init__(self, latency: str = LATENCY):
        self.finals: list[dict] = []
        self.sess = S.StreamingSession(
            slug=SLUG, quant=None, backend=BACKEND, latency=latency,
            language=None,
            emit=lambda kind, p: self.finals.append(p) if kind == "final" else None)

    def decode(self, pcm: bytes) -> dict:
        self.finals.clear()
        for i in range(0, len(pcm), 3200):        # 100 ms frames
            self.sess.feed(pcm[i:i + 3200])
        self.sess.finalize()
        t0 = time.time()
        while not self.finals and time.time() - t0 < 120:
            time.sleep(0.01)
        if not self.finals:
            raise RuntimeError("recognizer produced no final in 120 s")
        return dict(self.finals[0])

    def close(self):
        self.sess.close()


async def synth(tts, text: str, voice: str) -> tuple[bytes, float, float]:
    """PCM at 24 kHz, ms to first chunk, ms total."""
    t0 = time.perf_counter()
    first, chunks = None, []
    async for c in tts.synthesize(text, voice, handle=("spike", text)):
        if first is None:
            first = (time.perf_counter() - t0) * 1000
        chunks.append(c)
    return b"".join(chunks), first, (time.perf_counter() - t0) * 1000


def med(xs):
    return round(statistics.median(xs), 1) if xs else None


def p90(xs):
    return round(sorted(xs)[int(0.9 * (len(xs) - 1))], 1) if xs else None


async def main_async(args) -> int:
    root = Path(args.data)
    tsv = {k: load_tsv(root / "fleurs" / f"{v}-test.tsv") for k, v in FLEURS.items()}
    shared = sorted(set(tsv["pt"]) & set(tsv["en"]))
    ids = sorted(random.Random(args.seed).sample(shared, args.n))
    print(f"[S1] shared ids {len(shared)}; sampled {len(ids)} (seed {args.seed})")

    tts = ports.build(ports.TTSS, "pocket")
    await tts.warm()
    for v in VOICE.values():                     # one server per language, warm
        await synth(tts, "ok", v)

    rec = Recognizer(args.latency)
    out = {"meta": {"slug": SLUG, "backend": BACKEND, "latency": args.latency,
                    "seed": args.seed, "n": args.n}, "clips": [], "short": [],
           "tts": []}
    try:
        for k, cid in enumerate(ids, 1):
            for lang, other in (("en", "pt"), ("pt", "en")):
                row = tsv[lang][cid]
                pcm = read_float_wav(root / "fleurs" / FLEURS[lang] / "test" / row["wav"])
                fin = rec.decode(pcm)
                out["clips"].append({
                    "id": cid, "lang": lang, "ref": row["raw"],
                    "target_ref": tsv[other][cid]["raw"], "hyp": fin["text"],
                    "wer": round(wer(row["norm"], fin["text"]), 4),
                    "finalize_ms": fin["finalize_ms"], "turn_ms": fin["turn_ms"],
                    "audio_ms": round(len(pcm) / 32)})
            if k % 10 == 0:
                print(f"[S2] {k}/{len(ids)} ids decoded")
        for lang, texts in SHORT_REPLIES.items():
            for text in texts:
                pcm24, _, _ = await synth(tts, text, VOICE[lang])
                # The adapter trims edge silence (EdgeTrimmer); a live turn
                # carries lead-in and the endpointer's >= 280 ms of tail.
                fin = rec.decode(PAD_LEAD + resample_24k_to_16k(pcm24) + PAD_TAIL)
                out["short"].append({"lang": lang, "text": text, "hyp": fin["text"],
                                     "finalize_ms": fin["finalize_ms"]})
        print(f"[S1] {len(out['short'])} short replies synthesized and decoded")
        # S5 speech half: the TARGET text a translation would hand the voice.
        for c in out["clips"][: 2 * 25]:
            target = "pt" if c["lang"] == "en" else "en"
            pcm24, first, total = await synth(tts, c["target_ref"], VOICE[target])
            out["tts"].append({"lang": target, "chars": len(c["target_ref"]),
                               "first_audio_ms": round(first, 1),
                               "total_ms": round(total, 1),
                               "audio_ms": round(len(pcm24) / 48)})
    finally:
        rec.close()

    (root / args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1),
                                 encoding="utf-8")
    print(f"\nwrote {root / args.out}\n")
    for lang in ("en", "pt"):
        cs = [c for c in out["clips"] if c["lang"] == lang]
        rtf = [c["turn_ms"] / c["audio_ms"] for c in cs]
        print(f"[S2] {lang}: clips {len(cs)}  WER mean {statistics.mean(c['wer'] for c in cs):.3f}"
              f"  median {med([c['wer'] for c in cs])}"
              f"  finalize_ms median {med([c['finalize_ms'] for c in cs])} p90 {p90([c['finalize_ms'] for c in cs])}"
              f"  RTF median {med(rtf)}")
        ts = [t for t in out["tts"] if t["lang"] == lang]
        print(f"[S5] tts {lang}: first_audio_ms median {med([t['first_audio_ms'] for t in ts])}"
              f" p90 {p90([t['first_audio_ms'] for t in ts])} (n={len(ts)})")
    for s in out["short"]:
        print(f"  short {s['lang']} {s['text']!r:>18} -> {s['hyp']!r}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", required=True)
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--latency", default=LATENCY, choices=("low", "balanced", "accurate"))
    ap.add_argument("--out", default="audio.json", help="file name inside --data")
    return asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
