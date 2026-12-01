"""SPIKE S4b for `docs/live-translator.md`: AUDIO spoken-language ID, pt vs en.

Not a test -- nothing asserts, and `manual/` is excluded by `pytest.ini`.
Runs in its OWN uv environment (the project `.venv`, pyproject and uv.lock are
never touched), CPU only:

    uv run --no-project --with speechbrain --with torch --with torchaudio
        --with numpy --with py3langid python -X utf8
        test\\manual\\spike_translator_lid.py measure --data E:/Butler-Spike/translator

    ... spike_translator_lid.py serve --data E:/Butler-Spike/translator

Model: SpeechBrain `speechbrain/lang-id-voxlingua107-ecapa` (107 languages),
cached under `<data>/models/` (never the repo), fetched with the COPY
strategy because Windows symlinks need rights this machine does not grant.
The 107-way posterior is cut to {pt, en} by renormalizing those two classes.

`measure` (S4b) needs `<data>/audio.json`, the FLEURS wavs and the 40 short
wavs from `spike_translator_shortwavs.py`:
- the 200 FLEURS clips in `audio.json`, scored on the FULL clip, its FIRST
  1.0 s and FIRST 2.0 s, and the 40 short wavs: accuracy and mean ms per call;
- on the 40 short replies, four decision rules in the two contexts of
  `spike_translator_langid.py` (ALTERNATING: the previous phrase was the other
  language; CONTINUATION: the same). Text probability is py3langid on the
  RECOGNIZER's text (`audio.json` `short[].hyp`), exactly the daemon's
  classifier (`norm_probs=True`, languages en/pt). An empty transcript gives
  the text no vote (0.5 / 0.5), so only the audio can decide it; the text-only
  rule calls that LOST. The short wavs keep the 300 ms lead and 600 ms tail
  they have in a live turn, so the audio scores include that silence.
  Rules: (a) text only, floor 0.70, abstain -> other; (b) audio argmax;
  (c) normalize(p_text * p_audio), floor 0.70, abstain -> other;
  (d) the same, abstain -> latch.
- writes `<data>/lid.json` with every per-item score.

`serve` is the try-it app's child process. stdin: one JSON per line
{"pcm_b64": <16 kHz mono int16 little-endian, base64>}; stdout: one JSON per
line {"en": p, "pt": p, "ms": elapsed}, after one {"ready": true} once the
model is loaded. Diagnostics go to stderr. Exits on EOF. A bad line or a
failed model load is a loud error and a nonzero exit.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import json
import sys
import time
import wave
from pathlib import Path

import numpy as np

SOURCE = "speechbrain/lang-id-voxlingua107-ecapa"
FLEURS = {"pt": "pt_br", "en": "en_us"}
FLOOR = 0.70
SR = 16000


# --------------------------------------------------------------------------- #
# Model
# --------------------------------------------------------------------------- #
class Lid:
    def __init__(self, data: Path):
        import torch
        from speechbrain.inference.classifiers import EncoderClassifier
        from speechbrain.utils.fetching import LocalStrategy

        self.torch = torch
        with contextlib.redirect_stdout(sys.stderr):      # stdout is the protocol
            self.clf = EncoderClassifier.from_hparams(
                source=SOURCE, savedir=str(data / "models" / "lang-id-voxlingua107-ecapa"),
                run_opts={"device": "cpu"}, local_strategy=LocalStrategy.COPY)
        ind2lab = self.clf.hparams.label_encoder.ind2lab
        self.idx = {}
        for lang in ("en", "pt"):
            hit = [i for i, lab in ind2lab.items() if lab.split(":")[0].strip() == lang]
            if len(hit) != 1:
                raise RuntimeError(f"label for {lang!r} not unique in the model: {hit}")
            self.idx[lang] = hit[0]
        self.score(np.zeros(SR, dtype="<i2").tobytes())      # warm the graph

    def score(self, pcm: bytes) -> dict:
        """pcm: 16 kHz mono int16. {"en", "pt"} renormalized, plus "ms"."""
        sig = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        if sig.size == 0:
            raise ValueError("empty audio")
        t0 = time.perf_counter()
        with self.torch.no_grad():
            out_prob = self.clf.classify_batch(self.torch.from_numpy(sig)[None, :])[0]
        post = out_prob[0].exp()                  # the head returns log posteriors
        two = np.array([float(post[self.idx["en"]]), float(post[self.idx["pt"]])])
        two = two / two.sum()
        ms = (time.perf_counter() - t0) * 1000
        return {"en": float(two[0]), "pt": float(two[1]), "ms": ms}


# --------------------------------------------------------------------------- #
# Small parsers (the uv env cannot import daemon code)
# --------------------------------------------------------------------------- #
def read_float_wav(path: Path) -> bytes:
    """FLEURS float32 mono 16 kHz WAV -> int16 PCM (as spike_translator_audio)."""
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
    if (tag, ch, sr, bits) != (3, 1, SR, 32):
        raise ValueError(f"{path}: want float32 mono 16 kHz, got "
                         f"tag={tag} ch={ch} sr={sr} bits={bits}")
    f = np.frombuffer(data, dtype="<f4")
    return (np.clip(f, -1.0, 1.0) * 32767).astype("<i2").tobytes()


def read_int16_wav(path: Path) -> bytes:
    with wave.open(str(path), "rb") as w:
        if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, SR):
            raise ValueError(f"{path}: want int16 mono 16 kHz")
        return w.readframes(w.getnframes())


def load_tsv(path: Path) -> dict[str, str]:
    """id -> wav name of the first row, as spike_translator_audio.load_tsv."""
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        f = line.split("\t")
        out.setdefault(f[0], f[1])
    return out


# --------------------------------------------------------------------------- #
# measure
# --------------------------------------------------------------------------- #
def other(lang: str) -> str:
    return "pt" if lang == "en" else "en"


def normalize(a: float, b: float) -> float:
    return a / (a + b)


def decide(p_pt: float, previous: str, rule: str) -> str:
    """Floor 0.70 on the winning side; abstain -> latch or other."""
    if p_pt >= FLOOR:
        return "pt"
    if 1 - p_pt >= FLOOR:
        return "en"
    return previous if rule == "latch" else other(previous)


def measure(args) -> int:
    from py3langid.langid import MODEL_FILE, LanguageIdentifier

    root = Path(args.data)
    audio = json.loads((root / "audio.json").read_text(encoding="utf-8"))
    tsv = {k: load_tsv(root / "fleurs" / f"{v}-test.tsv") for k, v in FLEURS.items()}
    shorts = json.loads((root / "short" / "index.json").read_text(encoding="utf-8"))
    heard = {(s["lang"], s["text"]): s["hyp"].strip() for s in audio["short"]}

    t0 = time.perf_counter()
    lid = Lid(root)
    print(f"[S4b] model loaded in {time.perf_counter() - t0:.1f} s", file=sys.stderr)
    ident = LanguageIdentifier.from_model_file(MODEL_FILE, norm_probs=True)
    ident.set_languages(["en", "pt"])

    items: dict[str, list[dict]] = {"full": [], "first1s": [], "first2s": [], "short": []}
    for k, c in enumerate(audio["clips"], 1):
        wav = root / "fleurs" / FLEURS[c["lang"]] / "test" / tsv[c["lang"]][c["id"]]
        pcm = read_float_wav(wav)
        for name, cut in (("full", None), ("first1s", SR * 2), ("first2s", SR * 4)):
            s = lid.score(pcm if cut is None else pcm[:cut])
            items[name].append({"id": c["id"], "lang": c["lang"], **s})
        if k % 50 == 0:
            print(f"[S4b] {k}/{len(audio['clips'])} clips", file=sys.stderr)

    rows = []
    for e in shorts:
        s = lid.score(read_int16_wav(root / "short" / e["file"]))
        hyp = heard[(e["lang"], e["text"])]
        if hyp:
            lang, conf = ident.classify(hyp)
            t_pt = conf if lang == "pt" else 1 - conf
        else:
            t_pt = 0.5
        a_pt = s["pt"]
        c_pt = normalize(t_pt * a_pt, (1 - t_pt) * (1 - a_pt))
        row = {"file": e["file"], "lang": e["lang"], "text": e["text"], "hyp": hyp,
               "audio_en": s["en"], "audio_pt": s["pt"], "ms": s["ms"],
               "text_pt": t_pt, "combined_pt": c_pt}
        rows.append(row)
        items["short"].append({"id": e["file"], "lang": e["lang"], **s})

    print("\n[S4b] audio language ID, restricted to {pt, en}")
    print(f"{'set':<9} {'n':>4} {'right':>6} {'accuracy':>9} {'mean ms':>8}")
    for name, rs in items.items():
        right = sum((r["pt"] > r["en"]) == (r["lang"] == "pt") for r in rs)
        ms = sum(r["ms"] for r in rs) / len(rs)
        print(f"{name:<9} {len(rs):>4} {right:>6} {right / len(rs):>9.3f} {ms:>8.1f}")

    tally = {}
    for r in rows:
        for ctx, prev in (("alternating", other(r["lang"])),
                          ("continuation", r["lang"])):
            verdicts = {
                "a text 0.70 other": (None if not r["hyp"] else
                                      decide(r["text_pt"], prev, "other")),
                "b audio argmax": "pt" if r["audio_pt"] > r["audio_en"] else "en",
                "c combined other": decide(r["combined_pt"], prev, "other"),
                "d combined latch": decide(r["combined_pt"], prev, "latch"),
            }
            for rule, v in verdicts.items():
                t = tally.setdefault((rule, ctx), {"wrong": 0, "lost": 0})
                if v is None:
                    t["lost"] += 1
                elif v != r["lang"]:
                    t["wrong"] += 1
                r.setdefault("verdicts", {}).setdefault(ctx, {})[rule] = v

    print(f"\n[S4b] wrong directions out of {len(rows)} short replies, by rule and context")
    print(f"{'rule':<18} {'alternating':>12} {'continuation':>13} {'lost':>5}")
    for rule in ("a text 0.70 other", "b audio argmax", "c combined other",
                 "d combined latch"):
        alt, con = tally[(rule, "alternating")], tally[(rule, "continuation")]
        print(f"{rule:<18} {alt['wrong']:>12} {con['wrong']:>13} {alt['lost']:>5}")

    (root / "lid.json").write_text(json.dumps(
        {"meta": {"model": SOURCE, "floor": FLOOR}, "sets": items, "short_rules": rows},
        ensure_ascii=True, indent=1), encoding="utf-8")
    print(f"\nwrote {root / 'lid.json'}")
    return 0


# --------------------------------------------------------------------------- #
# serve
# --------------------------------------------------------------------------- #
def serve(args) -> int:
    lid = Lid(Path(args.data))
    out = sys.stdout
    out.write(json.dumps({"ready": True}) + "\n")
    out.flush()
    for line in sys.stdin:
        if not line.strip():
            continue
        s = lid.score(base64.b64decode(json.loads(line)["pcm_b64"], validate=True))
        out.write(json.dumps({"en": s["en"], "pt": s["pt"], "ms": round(s["ms"], 1)}) + "\n")
        out.flush()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("measure", measure), ("serve", serve)):
        p = sub.add_parser(name)
        p.add_argument("--data", required=True)
        p.set_defaults(fn=fn)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
