"""Drive `web/vad.js` in headless Chrome on the page's onnxruntime 1.18
(docs/live-translator.md 18.6.7, interface 18.6.12).

    uv run --no-project --with patchright python -X utf8 E:/PROJECTS/butler/test/manual/probe_vad.py
    ... probe_vad.py --vad <copy.js>   # serve another detector file (D-13)

Run it from a folder OUTSIDE the repo: inside it, uv reuses `.venv`'s
patchright, whose headless shell is not installed (2026-11-24).

Serves a throwaway static page from 127.0.0.1 on an OS-chosen port (no
daemon, nothing written outside a temp dir): `web/ort18/`, the vendored
`web/models/silero_vad_v5.onnx`, the detector, and the repo's own 16 kHz
fixtures (`test/assets/*.wav`) as float32. Each case builds a fresh detector
(threshold 0.5, minSpeechMs 96: the served `detector` numbers) and pushes
audio in 10 ms frames, so the frame where `onFire` ran is known. Checks:

  A. silence (digital zeros, `silence_2s.wav` and uniform noise of about
     -55 dBFS RMS, 2 s each) never fires;
  B. 1 s of silence then speech fires ONCE, between minSpeechMs - one
     window and minSpeechMs + three windows after the speech onset;
  C. a second utterance without `rearm()` does not fire; after `rearm()`
     silence still does not fire and the next utterance fires once more;
  D. minSpeechMs longer than the utterance never fires;
  E. the detector uses the `ort` it was given (one session created through
     it), returns exactly {push, rearm, release}, and `release()` frees that
     session; a push after release rejects; bad options throw.
Also prints ms per 512-sample window over the long utterance, on each of
ort-wasm.wasm (simd off) and ort-wasm-simd.wasm. Exit 0 only if every check
holds on both flavours.
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
import tempfile
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from shutil import copy

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "web"
ASSETS = ROOT / "test" / "assets"
SR = 16000
THRESHOLD = 0.5
MIN_SPEECH_MS = 96
WINDOW_MS = 32
ONSET_LEVEL = 0.02       # first 10 ms frame whose peak passes this is the onset
CLIPS = ("silence_2s", "short_question", "two_sentences", "long_utterance")

PAGE = """<!doctype html><meta charset="utf-8"><title>probe_vad</title>
<script src="ort18/ort.wasm.min.js"></script><body>probe_vad</body>
"""

# Runs in the page's main world. Returns every observation; Python judges.
JS = r"""
async ({simd, clips, threshold, minSpeechMs}) => {
  ort.env.wasm.wasmPaths = new URL('ort18/', location.href).href;
  ort.env.wasm.numThreads = 1; ort.env.wasm.proxy = false; ort.env.wasm.simd = simd;
  const { createSpeechDetector } = await import('./vad.js');
  const audio = {};
  for (const c of clips) audio[c] = new Float32Array(await (await fetch('audio/' + c + '.f32')).arrayBuffer());
  const zeros = (n) => new Float32Array(n);
  let seed = 7;
  const noise = (n) => { const a = new Float32Array(n); for (let i = 0; i < n; i++) { seed = (seed * 1103515245 + 12345) >>> 0; a[i] = ((seed / 4294967296) - 0.5) * 0.0063; } return a; };

  let creates = 0, releases = 0;
  const spyOrt = { Tensor: ort.Tensor, InferenceSession: { create: async (...a) => {
    creates++; const s = await ort.InferenceSession.create(...a);
    const real = s.release.bind(s); s.release = async () => { releases++; return real(); };
    return s; } } };

  async function make(ms) {
    const fires = [];
    let pushed = 0;
    const det = await createSpeechDetector({ ort: spyOrt, modelUrl: 'models/silero_vad_v5.onnx',
      threshold, minSpeechMs: ms, onFire: (score) => fires.push({ at: pushed, score }) });
    const feed = async (buf) => {   // 10 ms frames; `at` is samples pushed when it fired
      for (let o = 0; o < buf.length; o += 160) { const f = buf.subarray(o, Math.min(buf.length, o + 160)); pushed += f.length; await det.push(f); }
    };
    return { det, fires, feed, pos: () => pushed };
  }
  const r = { simd };

  // A
  let d = await make(minSpeechMs);
  await d.feed(zeros(32000)); await d.feed(audio.silence_2s); await d.feed(noise(32000));
  r.silenceFires = d.fires.length; await d.det.release();

  // B + C
  d = await make(minSpeechMs);
  await d.feed(zeros(16000)); const onsetBase = d.pos();
  await d.feed(audio.short_question);
  r.first = { onsetBase, fires: d.fires.slice() };
  await d.feed(zeros(16000)); await d.feed(audio.two_sentences);
  r.withoutRearm = d.fires.length;
  d.det.rearm();
  await d.feed(zeros(16000)); r.afterRearmSilence = d.fires.length;
  const secondBase = d.pos();
  await d.feed(audio.short_question);
  r.second = { onsetBase: secondBase, fires: d.fires.slice(1) };
  await d.det.release();

  // D
  d = await make(10000);
  await d.feed(audio.short_question); r.longMinFires = d.fires.length; await d.det.release();

  // E + timing
  creates = 0; releases = 0;
  d = await make(minSpeechMs);
  r.keys = Object.keys(d.det).sort();
  const t0 = performance.now(); await d.det.push(audio.long_utterance.slice());
  r.msPerWindow = (performance.now() - t0) / Math.floor(audio.long_utterance.length / 512);
  r.longFires = d.fires.length;
  await d.det.release();
  r.creates = creates; r.releases = releases;
  try { await d.det.push(zeros(512)); r.pushAfterRelease = 'resolved'; } catch (e) { r.pushAfterRelease = 'rejected'; }
  r.badOptions = [];
  for (const bad of [{ threshold: 0 }, { threshold: 1.5 }, { minSpeechMs: -1 }, { onFire: null }, { ort: null }]) {
    try { await createSpeechDetector(Object.assign({ ort: spyOrt, modelUrl: 'models/silero_vad_v5.onnx', threshold, minSpeechMs, onFire: () => {} }, bad)); r.badOptions.push('accepted ' + JSON.stringify(bad)); }
    catch (e) { r.badOptions.push('threw'); }
  }
  r.createsAfterBad = creates;
  return r;
}
"""


def read_wav16(path: Path) -> list[float]:
    b = path.read_bytes()
    i, fmt, data = 12, None, None
    while i < len(b):
        cid, n = b[i:i + 4], struct.unpack("<I", b[i + 4:i + 8])[0]
        if cid == b"fmt ":
            fmt = struct.unpack("<HHIIHH", b[i + 8:i + 24])
        elif cid == b"data":
            data = b[i + 8:i + 8 + n]
        i += 8 + n + (n & 1)
    if fmt is None or data is None or fmt[:3] != (1, 1, SR) or fmt[5] != 16:
        raise SystemExit(f"{path}: expected PCM16 mono {SR} Hz, got fmt {fmt}")
    return [v / 32768.0 for v in struct.unpack(f"<{len(data) // 2}h", data)]


def onset_sample(samples: list[float]) -> int:
    for o in range(0, len(samples), 160):
        if max(abs(v) for v in samples[o:o + 160]) >= ONSET_LEVEL:
            return o
    raise SystemExit("fixture has no onset")


class Handler(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map,
                      ".js": "text/javascript", ".wasm": "application/wasm",
                      ".html": "text/html", ".onnx": "application/octet-stream",
                      ".f32": "application/octet-stream"}

    def log_message(self, *a):  # quiet
        pass


def judge(r: dict, onsets: dict[str, int]) -> list[str]:
    bad = []
    win = WINDOW_MS * SR // 1000
    lo = (MIN_SPEECH_MS - WINDOW_MS) * SR // 1000
    hi = (MIN_SPEECH_MS + 3 * WINDOW_MS) * SR // 1000
    if r["silenceFires"] != 0:
        bad.append(f"A: fired {r['silenceFires']} times on silence")
    for key in ("first", "second"):
        f = r[key]["fires"]
        if len(f) != 1:
            bad.append(f"{key}: fired {len(f)} times on one utterance, wanted 1")
            continue
        lag = f[0]["at"] - (r[key]["onsetBase"] + onsets["short_question"])
        r[key]["lagMs"] = round(lag * 1000 / SR)
        if not lo <= lag <= hi + win:   # `at` is counted in 10 ms frames, one window late at most
            bad.append(f"{key}: fired {r[key]['lagMs']} ms after onset, wanted "
                       f"{lo * 1000 // SR}..{(hi + win) * 1000 // SR}")
        if f[0]["score"] < THRESHOLD:
            bad.append(f"{key}: fired on score {f[0]['score']} < {THRESHOLD}")
    if r["withoutRearm"] != 1:
        bad.append(f"C: {r['withoutRearm']} fires before rearm, wanted 1")
    if r["afterRearmSilence"] != 1:
        bad.append("C: silence after rearm fired")
    if r["longMinFires"] != 0:
        bad.append("D: fired with minSpeechMs longer than the utterance")
    if r["longFires"] != 1:
        bad.append(f"E: long utterance fired {r['longFires']} times")
    if r["keys"] != ["push", "rearm", "release"]:
        bad.append(f"E: detector keys {r['keys']}")
    if r["creates"] != 1 or r["releases"] != 1:
        bad.append(f"E: {r['creates']} sessions created, {r['releases']} released, wanted 1/1")
    if r["pushAfterRelease"] != "rejected":
        bad.append("E: a push after release resolved")
    if r["badOptions"] != ["threw"] * 5 or r["createsAfterBad"] != 1:
        bad.append(f"E: bad options {r['badOptions']}, sessions after {r['createsAfterBad']}")
    return bad


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vad", type=Path, default=WEB / "vad.js",
                    help="detector file to serve as vad.js (a mutated copy for D-13)")
    args = ap.parse_args()
    model = WEB / "models" / "silero_vad_v5.onnx"
    if not model.exists():
        print(f"missing {model}: run scripts/fetch-models.py")
        return 2
    from patchright.sync_api import sync_playwright

    onsets = {}
    with tempfile.TemporaryDirectory() as tmp:
        site = Path(tmp)
        (site / "ort18").mkdir()
        for f in (WEB / "ort18").iterdir():
            copy(f, site / "ort18" / f.name)
        (site / "models").mkdir()
        copy(model, site / "models" / model.name)
        copy(args.vad, site / "vad.js")
        (site / "index.html").write_text(PAGE, encoding="ascii")
        (site / "audio").mkdir()
        for c in CLIPS:
            s = read_wav16(ASSETS / f"{c}.wav")
            onsets[c] = onset_sample(s) if c != "silence_2s" else -1
            (site / "audio" / f"{c}.f32").write_bytes(struct.pack(f"<{len(s)}f", *s))

        server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(site)))
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        failures = []
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                try:
                    for simd in (False, True):
                        page = browser.new_page()
                        wasm = []
                        page.on("request", lambda rq, w=wasm: w.append(rq.url.rsplit("/", 1)[-1])
                                if rq.url.endswith(".wasm") else None)
                        errors = []
                        page.on("pageerror", lambda e, er=errors: er.append(str(e)))
                        page.goto(f"http://127.0.0.1:{port}/index.html", wait_until="domcontentloaded")
                        r = page.evaluate(JS, {"simd": simd, "clips": list(CLIPS),
                                               "threshold": THRESHOLD, "minSpeechMs": MIN_SPEECH_MS},
                                          isolated_context=False)
                        bad = judge(r, onsets)
                        want = "ort-wasm-simd.wasm" if simd else "ort-wasm.wasm"
                        if wasm != [want]:
                            bad.append(f"loaded {wasm}, wanted [{want}]")
                        if errors:
                            bad.append(f"page errors {errors}")
                        print(json.dumps({"wasm": wasm, "lagMs": [r["first"].get("lagMs"), r["second"].get("lagMs")],
                                          "fireScores": [round(x["score"], 3) for x in r["first"]["fires"] + r["second"]["fires"]],
                                          "msPerWindow": round(r["msPerWindow"], 3), "silenceFires": r["silenceFires"],
                                          "withoutRearm": r["withoutRearm"], "longMinFires": r["longMinFires"],
                                          "sessions": [r["creates"], r["releases"]]}))
                        for b in bad:
                            print(f"FAIL [{want}] {b}")
                        failures += bad
                        page.close()
                finally:
                    browser.close()
        finally:
            server.shutdown()
            server.server_close()
    print("probe_vad: " + ("OK" if not failures else f"{len(failures)} failure(s)"))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
