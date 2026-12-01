"""Try-it app for the live translator SPIKE (`docs/live-translator.md` 9-10).

Not Butler and not the feature: a throwaway server that runs the spike's
real pipeline so the owner can talk to it. Nothing is saved to disk.

    .venv\\Scripts\\python.exe -X utf8 test\\manual\\spike_translator_app.py
        --data E:/Butler-Spike/translator [--host 127.0.0.1] [--port 8788]
        [--cert-dir E:/Butler-Data/.butler/ssl] [--lid]

`--data` holds `vendor/` (Silero VAD for the browser: vad-web 0.0.31 and
onnxruntime-web 1.31.1, npm tarballs checked against their registry
integrity), `models/bergamot/` (the default translation engine, run by
`spike_translator_bergamot.mjs --serve` as a node child that always starts;
the app exits if it does not become ready) and, with `--lid`, the audio
language-ID model that `spike_translator_lid.py serve` loads in its own uv
environment as a child.
Phone over the tailnet: `--host <desk tailscale ip> --cert-dir ...` and open
https://<ip>:8788/ (a page gets the microphone only over HTTPS; the cert is
READ, never written). Never 8140-8142 (Butler) or 8765 (ocbridge).

Per phrase (section 10's suggestions, all optional on the page):
- The page detects speech (Silero VAD or the energy gate) and STREAMS 16 kHz
  int16 PCM while the person talks (`/api/stream/*`), so recognition runs
  during speech and only the tail is left at the end.
- Language: text ID (`dialogue._identifier`) with a floor and an abstain
  rule; optionally times the audio ID's probability (`--lid`); or forced by
  a tap / a manual side.
- Translation: Bergamot (Firefox Translations, offline WASM on node, the
  default), google keyless (blocked with 429 since 2026-11) or a brain pool
  (`spike_translator_mt`), with a phrase cache (prewarmed with the spike's short replies), then an
  optional background brain correction with the last turns as context
  (`/api/refine`).
- Speech: split into sentences and streamed to the page as raw PCM pieces
  (NDJSON), each sentence cached by voice and text.
- Turn-taking (spec section 12): the PAGE decides when a phrase ends; on each
  pause it asks `/api/stream/check` for the words so far and, if asked, the
  daemon's Smart Turn score of the last 8 s. Ending a phrase is two calls:
  `/api/stream/finish` frees the recognizer and returns this part's words;
  `/api/turn?id=&prefix=<earlier parts>` translates and speaks them. The page
  sends every recognizer call through ONE queue, so a phrase's start never
  overtakes the previous phrase's finish (section 14); the translation call
  is off that queue.
- Sentences while speaking (spec section 13): the recognizer COMMITS a
  sentence with its full stop once the next one starts (measured), so the
  page sends each committed sentence to `/api/pre`, which translates it and
  prepares its voice into the caches. With `pre=1` the end of the phrase
  speaks the final text sentence by sentence from those caches, then
  (`revise=1`) translates the whole paragraph once and reports whether the
  full-context version differs (a `revision` line); it is never spoken
  unless the page asks.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import collections
import difflib
import json
import queue
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(HERE))

from daemon import dialogue, ports                             # noqa: E402
from daemon.adapters import pocket_pin                         # noqa: E402
from daemon.adapters.endpointer_smartturn import SmartTurnEndpointer  # noqa: E402
from daemon.engines import stt_engine as S                     # noqa: E402
import spike_translator_audio as audio                         # noqa: E402
import spike_translator_mt as mt                               # noqa: E402

PAGE = HERE / "spike_translator_app.html"
ENGINES = {"bergamot": "bergamot", "google": "google", "glm": "brain:pool:glm-flash",
           "deepseek": "brain:pool:deepseek-flash"}
REFINE_POOL = "pool:glm-flash"           # the fastest brain in S3
LANGS = ("en", "pt")
MAX_UTTER_BYTES = 32 * 30_000            # 30 s of 16 kHz int16
STALE_UTTER_S = 5                        # no upload for this long: the page is gone, reclaim
UTTER_WAIT_S = 15                        # a start queues this long behind another page's phrase
                                         # (under the page's 20 s request deadline)
FINISHED_KEEP = 16                       # finished parts kept for /api/turn
SMART_WINDOW_BYTES = 32 * 8000           # Smart Turn scores the last 8 s (endpointing.SMART_WINDOW_MS)
CACHE_MAX = 2000
FIRST_CHUNK = 24000 * 2 * 15 // 100      # 150 ms of 24 kHz int16: start playing early
NEXT_CHUNK = 24000 * 2 // 2              # then 500 ms pieces
# Every Pocket voice per language, from the adapter's own table (never a list here).
VOICES = {lang: [v["id"] for v in pocket_pin.voice_entries() if v["language"] == loc]
          for lang, loc in (("en", "en-US"), ("pt", "pt-BR"))}
VENDOR_TYPES = {".js": "text/javascript", ".mjs": "text/javascript",
                ".wasm": "application/wasm", ".onnx": "application/octet-stream"}

REFINE_SYSTEM = (
    "You are a live interpreter between Brazilian Portuguese and English. The "
    "source text came from speech recognition and may contain misheard words; "
    "use the conversation so far to recover what was most likely said. "
    "Translate from {src} to {tgt}. Register: casual but respectful; in "
    "Portuguese use 'voc\u00ea', never 'tu', and no slang the speaker did not "
    "use. Keep names and numbers. Reply with the translation only.")


class Busy(Exception):
    """Another utterance is streaming; the page shows it rather than queueing."""


def other(lang: str) -> str:
    return "pt" if lang == "en" else "en"


def clean_asr(text: str) -> str:
    """The recognizer can emit a literal `<unk>` token (seen live,
    "aceitou agora<unk>"); it is never a word."""
    return " ".join(text.replace("<unk>", " ").split())


def norm_key(text: str) -> str:
    """Case, punctuation and accents ignored: "Distancias." == "distancias"."""
    bare = "".join(c for c in unicodedata.normalize("NFKD", text.lower())
                   if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^\w\s']", " ", bare).split())


SENTENCE_END = re.compile(r"(?<=[.!?\u2026])\s+")


def source_sentences(text: str) -> list[str]:
    """The speaker's sentences, split exactly as the page splits the
    committed text, so a prepared sentence is found again at the end."""
    return [p.strip() for p in SENTENCE_END.split(text.strip()) if p.strip()]


def split_sentences(text: str) -> list[str]:
    """Sentence pieces for streamed speech; a piece under 25 characters rides
    with its neighbour so a one-word sentence does not cost its own request."""
    parts = [p for p in re.split(r"(?<=[.!?])\s+", text.strip()) if p]
    out: list[str] = []
    for p in parts:
        if out and (len(out[-1]) < 25 or len(p) < 25):
            out[-1] = out[-1] + " " + p
        else:
            out.append(p)
    return out or [text.strip()]


def collapse_repeat(src_text: str, out: str) -> str:
    """Bergamot answers a one-word reply with the same sentence repeated
    ("Sim." -> "Yeah. Yeah. Yeah."): when the input is ONE sentence and the
    output is one sentence 2 or more times (case and trailing punctuation
    ignored), keep one copy. Outputs whose sentences differ are untouched."""
    split = lambda t: [p for p in re.split(r"(?<=[.!?])\s+", t.strip()) if p]
    if len(split(src_text)) != 1:
        return out
    parts = split(out)
    same = {p.rstrip(".!? ").lower() for p in parts}
    return parts[0] if len(parts) >= 2 and len(same) == 1 else out


class Lru:
    def __init__(self, cap: int):
        self.cap, self.d, self.lock = cap, collections.OrderedDict(), threading.Lock()

    def get(self, key):
        with self.lock:
            if key in self.d:
                self.d.move_to_end(key)
                return self.d[key]
            return None

    def put(self, key, value):
        with self.lock:
            self.d[key] = value
            self.d.move_to_end(key)
            while len(self.d) > self.cap:
                self.d.popitem(last=False)


class LidChild:
    """`spike_translator_lid.py serve` in its own uv environment, one JSON
    line in and out. Loads in the background; `state` says where it is."""

    def __init__(self, data: Path):
        uv = shutil.which("uv")
        if not uv:
            raise SystemExit("--lid needs uv on PATH")
        cmd = [uv, "run", "--no-project", "--with", "speechbrain", "--with", "torch",
               "--with", "torchaudio", "--with", "numpy", "--with", "py3langid",
               "python", "-X", "utf8", str(HERE / "spike_translator_lid.py"),
               "serve", "--data", str(data)]
        self.log = open(data / "lid-child.log", "w", encoding="utf-8")
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=self.log, text=True, encoding="utf-8", bufsize=1)
        self.state = "loading"
        self.lock = threading.Lock()
        threading.Thread(target=self._wait_ready, daemon=True).start()

    def _wait_ready(self):
        line = self.proc.stdout.readline()
        ok = bool(line) and json.loads(line).get("ready") is True
        self.state = "ready" if ok else "failed"
        print(f"[app] audio language ID {self.state}", file=sys.stderr)

    def score(self, pcm: bytes) -> dict:
        if self.state != "ready":
            raise RuntimeError(f"audio language ID is {self.state}")
        with self.lock:
            self.proc.stdin.write(json.dumps({"pcm_b64": base64.b64encode(pcm).decode()}) + "\n")
            self.proc.stdin.flush()
            line = self.proc.stdout.readline()
        if not line:
            self.state = "failed"
            raise RuntimeError("audio language ID child exited (see lid-child.log)")
        return json.loads(line)

    def stop(self):
        self.proc.kill()


class BergamotChild:
    """`spike_translator_bergamot.mjs --serve` under node, one JSON line in and
    out. Started at app start; the app refuses to run if it is not ready.
    `engine` has the shape of the `spike_translator_mt` engines."""

    READY_S = 60

    def __init__(self, data: Path):
        node = shutil.which("node")
        if not node:
            raise SystemExit("the bergamot engine needs node on PATH")
        self.log = open(data / "bergamot-child.log", "w", encoding="utf-8")
        self.proc = subprocess.Popen(
            [node, str(HERE / "spike_translator_bergamot.mjs"), "--data", str(data), "--serve"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log,
            text=True, encoding="utf-8", bufsize=1)
        self.lock = threading.Lock()
        self.next_id = 1
        ready: queue.Queue = queue.Queue()
        threading.Thread(target=lambda: ready.put(self.proc.stdout.readline()), daemon=True).start()
        try:
            line = ready.get(timeout=self.READY_S)
        except queue.Empty:
            self.proc.kill()
            raise SystemExit(f"bergamot child not ready after {self.READY_S} s (see {data / 'bergamot-child.log'})")
        if not line or json.loads(line).get("ready") is not True:
            raise SystemExit(f"bergamot child failed to start (see {data / 'bergamot-child.log'})")
        print("[app] bergamot ready", file=sys.stderr)

    def _call(self, text: str, src: str, tgt: str) -> dict:
        with self.lock:                      # the engine is single threaded: one request at a time
            rid, self.next_id = self.next_id, self.next_id + 1
            self.proc.stdin.write(json.dumps({"id": rid, "text": text, "src": src, "tgt": tgt}) + "\n")
            self.proc.stdin.flush()
            line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError("bergamot child exited (see bergamot-child.log)")
        r = json.loads(line)
        if r.get("id") != rid:
            raise RuntimeError(f"bergamot answered request {r.get('id')}, expected {rid}")
        if r.get("error"):
            raise RuntimeError(r["error"])
        return r

    def engine(self, text: str, src: str, tgt: str) -> dict:
        t0 = time.perf_counter()
        r = self._call(text, src, tgt)
        out = collapse_repeat(text, r["text"])
        ms = (time.perf_counter() - t0) * 1000
        return {"text": out, "first_ms": ms, "total_ms": ms}

    def stop(self):
        self.proc.kill()


class Pipeline:
    def __init__(self, data: Path, with_lid: bool):
        self.bergamot = BergamotChild(data)
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        self.tts = ports.build(ports.TTSS, "pocket")
        self._run(self.tts.warm())
        for v in audio.VOICE.values():
            self._run(audio.synth(self.tts, "ok", v))
        self.smart = SmartTurnEndpointer()
        self._run(self.smart.warm())
        self.partial = self.committed = ""
        self.finals: queue.Queue = queue.Queue()
        self.sess = S.StreamingSession(
            slug=audio.SLUG, quant=None, backend=audio.BACKEND, latency=audio.LATENCY,
            language=None, emit=self._emit)
        self.utt: dict | None = None
        self.utt_lock = threading.Lock()
        self.utt_free = threading.Condition(self.utt_lock)   # signalled when a phrase ends
        self.tts_lock = threading.Lock()
        self.ident = dialogue._identifier(LANGS)
        self.engines = mt.engines()
        self.engines["bergamot"] = self.bergamot.engine
        self.mt_cache, self.tts_cache = Lru(CACHE_MAX), Lru(CACHE_MAX)
        self.finished = Lru(FINISHED_KEEP)
        self.lid = LidChild(data) if with_lid else None
        threading.Thread(target=self._prewarm, daemon=True).start()

    def _run(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout=120)

    def _emit(self, kind: str, payload: dict):
        if kind == "partial":
            self.committed = clean_asr(payload.get("committed", ""))
            self.partial = clean_asr(f"{payload.get('committed', '')} {payload.get('tentative', '')}")
        elif kind == "final":
            self.finals.put(payload)
        elif kind == "error":
            self.finals.put({"error": payload.get("message", "recognizer error")})

    def _prewarm(self):
        """The spike's short replies, both ways, default voices: the phrases a
        conversation repeats most are answered from cache from the first use."""
        t0, n = time.perf_counter(), 0
        for lang, texts in audio.SHORT_REPLIES.items():
            for text in texts:
                tr, _ = self.translate(text, lang, other(lang), "bergamot")
                for s in split_sentences(tr):
                    for _ in self.speak(s, audio.VOICE[other(lang)]):
                        pass
                n += 1
        print(f"[app] phrase cache prewarmed: {n} phrases in "
              f"{time.perf_counter() - t0:.1f} s", file=sys.stderr)

    # -- streaming recognition ------------------------------------------------
    def stream_start(self, latency: str) -> str:
        """Queue for the one recognizer. Within a page, the page's own queue
        already orders starts after finishes; this orders different pages or
        devices: a start waits for the phrase in progress to finish or go
        stale, and is refused only after UTTER_WAIT_S."""
        with self.utt_free:
            deadline = time.time() + UTTER_WAIT_S
            while self.utt and time.time() - self.utt["last"] < STALE_UTTER_S:
                left = deadline - time.time()
                if left <= 0:
                    raise Busy(f"the recognizer stayed busy for {UTTER_WAIT_S} s (another page or device)")
                self.utt_free.wait(min(left, 0.5))
            if latency not in ("low", "balanced", "accurate"):
                raise ValueError(f"unknown recognizer latency {latency!r}")
            self.sess.reset_turn()
            # Per phrase: the stream is built from _family at its first audio
            # (stt_engine._begin_turn). A private attribute: spike code only.
            self.sess._family = S._family_ext(audio.SLUG, latency)
            while not self.finals.empty():
                self.finals.get_nowait()
            self.utt = {"id": uuid.uuid4().hex, "pcm": bytearray(), "last": time.time()}
            self.partial = self.committed = ""
            return self.utt["id"]

    def _current(self, uid: str) -> dict:
        if not self.utt or self.utt["id"] != uid:
            raise ValueError("unknown or finished utterance")
        return self.utt

    def stream_feed(self, uid: str, chunk: bytes):
        with self.utt_lock:
            u = self._current(uid)
            if len(chunk) % 2 or len(u["pcm"]) + len(chunk) > MAX_UTTER_BYTES:
                raise ValueError("chunk refused (odd length or over 30 s)")
            u["pcm"] += chunk
            u["last"] = time.time()
            self.sess.feed(chunk)

    def stream_check(self, uid: str, smart: bool, trim_ms: int) -> dict:
        """The words heard so far and, if asked, P(finished) from Smart Turn.

        `trim_ms` of trailing silence is cut first, so the model always sees
        the speech plus the same short tail however long the pause has run
        (the page sends the silence beyond 300 ms)."""
        with self.utt_lock:
            u = self._current(uid)
            end = max(0, len(u["pcm"]) - max(0, trim_ms) * 32)
            pcm = bytes(u["pcm"][:end][-SMART_WINDOW_BYTES:])
            text, committed = self.partial, self.committed
        out = {"text": text, "committed": committed, "p": None, "smart_ms": None}
        if smart and pcm:
            t0 = time.perf_counter()
            out["p"] = round(float(self._run(self.smart(pcm))), 3)
            out["smart_ms"] = round((time.perf_counter() - t0) * 1000)
        return out

    def stream_cancel(self, uid: str):
        with self.utt_lock:
            self._current(uid)
            self.sess.reset_turn()
            self.utt = None
            self.utt_free.notify_all()

    def stream_finish(self, uid: str) -> dict:
        """End the recognizer stream and keep this part for `/api/turn`. Needs
        nothing but the audio already sent, so it is never held up by a
        translation."""
        with self.utt_lock:
            u = self._current(uid)
            t0 = time.perf_counter()
            self.sess.feed(audio.PAD_TAIL)
            self.sess.finalize()
            try:
                fin = self.finals.get(timeout=60)
            finally:
                self.utt = None
                self.utt_free.notify_all()
        if "error" in fin:
            raise RuntimeError(fin["error"])
        pcm = bytes(u["pcm"])
        timings = {"asr_wait_ms": round((time.perf_counter() - t0) * 1000),
                   "asr_finalize_ms": fin["finalize_ms"], "audio_ms": round(len(pcm) / 32)}
        part = clean_asr(fin["text"])
        self.finished.put(uid, {"part": part, "pcm": pcm, "timings": timings})
        return {"part": part, "timings": timings}

    def turn(self, uid: str, prefix: str, opts: dict):
        f = self.finished.get(uid)
        if f is None:
            raise ValueError("unknown or expired phrase (finish it first)")
        prefix, part = " ".join(prefix.split()), f["part"]
        heard = " ".join(f"{prefix} {part}".split())
        if not heard:
            raise ValueError("nothing to translate")
        if prefix and part:
            a, b = self._sure_lang(prefix, opts["floor"]), self._sure_lang(part, opts["floor"])
            if a and b and a != b:
                return self._two_turns(prefix, part, a, f, opts)
        return self.turn_events(heard, opts, dict(f["timings"]), f["pcm"],
                                {"part": part, "prefix": prefix})

    def _sure_lang(self, text: str, floor: float) -> str | None:
        lang, conf = self.ident.classify(text)
        return str(lang) if float(conf) >= floor else None

    def _two_turns(self, prefix: str, part: str, prefix_lang: str, f: dict, opts: dict):
        """The continuation is in the OTHER language: the other person answered
        inside the join window. Two turns, each in its own direction, in one
        reply (the page shows two cards)."""
        free = dict(opts, force="")
        for ev in self.turn_events(prefix, free, {}, None, {"part": prefix, "prefix": "", "split": 1}):
            if ev["type"] != "done":
                yield ev
        yield from self.turn_events(part, dict(free, prev=prefix_lang), dict(f["timings"]), f["pcm"],
                                    {"part": part, "prefix": "", "split": 2})

    # -- language, translation, speech ------------------------------------------
    def decide(self, text: str, opts: dict, pcm: bytes | None) -> dict:
        if opts["force"] in LANGS:
            return {"src": opts["force"], "how": "forced by tap or side", "confidence": None}
        lang, conf = self.ident.classify(text)
        p_pt = float(conf) if lang == "pt" else 1.0 - float(conf)
        how = f"text pt={p_pt:.2f}"
        if opts["lid"]:
            if pcm is None:
                raise ValueError("audio language ID needs speech, not typed text")
            a = self.lid.score(pcm)
            p_pt = p_pt * a["pt"] / (p_pt * a["pt"] + (1 - p_pt) * a["en"])
            how += f", audio pt={a['pt']:.2f} ({a['ms']:.0f} ms), combined pt={p_pt:.2f}"
        lang = "pt" if p_pt >= 0.5 else "en"
        conf = round(max(p_pt, 1 - p_pt), 3)
        if conf >= opts["floor"]:
            return {"src": lang, "how": how + f" >= {opts['floor']}", "confidence": conf}
        prev = opts["prev"]
        if prev not in LANGS:
            return {"src": lang, "how": how + ", unsure, first phrase: kept the guess",
                    "confidence": conf}
        src = prev if opts["rule"] == "latch" else other(prev)
        return {"src": src, "how": how + f" < {opts['floor']}: rule '{opts['rule']}'",
                "confidence": conf}

    def translate(self, text: str, src: str, tgt: str, engine: str) -> tuple[str, bool]:
        key = (engine, src, tgt, norm_key(text))
        hit = self.mt_cache.get(key)
        if hit is not None:
            return hit, True
        r = mt.call(self.engines[ENGINES[engine]], text, src, tgt)
        if r.get("error"):
            raise RuntimeError(f"translation failed ({engine}): {r['error']}")
        self.mt_cache.put(key, r["text"])
        return r["text"], False

    def speak(self, text: str, voice: str):
        """Yield events of raw 24 kHz int16 PCM as Pocket makes it (a 150 ms
        first piece, then 500 ms pieces), so the page starts playing before
        the sentence is synthesized; the whole sentence is then cached."""
        key = (voice, text)
        hit = self.tts_cache.get(key)
        if hit is None:
            # A sentence being prepared by /api/pre holds the lock: wait for it
            # and take its result rather than synthesizing the same words twice.
            with self.tts_lock:
                hit = self.tts_cache.get(key)
        if hit is not None:
            for k, i in enumerate(range(0, len(hit), NEXT_CHUNK)):
                yield {"b64": base64.b64encode(hit[i:i + NEXT_CHUNK]).decode(),
                       "cached": True, "tts_first_ms": 0 if k == 0 else None}
            return
        q: queue.Queue = queue.Queue()

        async def pump():
            try:
                async for c in self.tts.synthesize(text, voice, handle=("app", uuid.uuid4().hex)):
                    q.put(c)
            except Exception as e:                              # noqa: BLE001
                q.put(e)
            finally:
                q.put(None)

        with self.tts_lock:                  # Pocket is serial (tts_pocket.py)
            t0 = time.perf_counter()
            asyncio.run_coroutine_threadsafe(pump(), self.loop)
            whole, pending, first = bytearray(), bytearray(), True
            while True:
                c = q.get(timeout=120)
                if c is None:
                    break
                if isinstance(c, Exception):
                    raise c
                whole += c
                pending += c
                cut = len(pending) - len(pending) % 2
                if cut >= (FIRST_CHUNK if first else NEXT_CHUNK):
                    yield {"b64": base64.b64encode(bytes(pending[:cut])).decode(), "cached": False,
                           "tts_first_ms": round((time.perf_counter() - t0) * 1000) if first else None}
                    del pending[:cut]
                    first = False
            if pending:
                yield {"b64": base64.b64encode(bytes(pending)).decode(), "cached": False,
                       "tts_first_ms": round((time.perf_counter() - t0) * 1000) if first else None}
        self.tts_cache.put(key, bytes(whole))

    def prepare(self, text: str, opts: dict) -> dict:
        """Option 1: translate one committed sentence and prepare its voice."""
        d = self.decide(text, opts, None)
        src, tgt = d["src"], other(d["src"])
        t0 = time.perf_counter()
        tr, hit = self.translate(text, src, tgt, opts["engine"])
        mt_ms = round((time.perf_counter() - t0) * 1000)
        t1 = time.perf_counter()
        if opts["prevoice"]:                 # costs CPU the recognizer is using (spec 13)
            for _ in self.speak(tr, opts["voice_" + tgt]):
                pass
        return {"src": src, "tgt": tgt, "translation": tr, "confidence": d["confidence"], "how": d["how"],
                "mt_cached": hit, "mt_ms": mt_ms, "tts_ms": round((time.perf_counter() - t1) * 1000)}

    def turn_events(self, heard: str, opts: dict, timings: dict, pcm: bytes | None,
                    extra: dict | None = None):
        d = self.decide(heard, opts, pcm)
        src, tgt = d["src"], other(d["src"])
        voice = opts["voice_" + tgt]
        t0 = time.perf_counter()
        if opts["pre"] and len(source_sentences(heard)) > 1:
            yield from self._sentence_turn(heard, d, opts, timings, extra)
            return
        tr, hit = self.translate(heard, src, tgt, opts["engine"])
        sents = split_sentences(tr)
        timings.update(mt_ms=round((time.perf_counter() - t0) * 1000), mt_cached=hit)
        yield {"type": "text", "heard": heard, **d, "tgt": tgt, "translation": tr,
               "engine": opts["engine"], "voice": voice, "n": len(sents), "timings": timings,
               **(extra or {})}
        for i, s in enumerate(sents):
            for ev in self.speak(s, voice):
                yield {"type": "pcm", "i": i, **ev}
        yield {"type": "done"}

    def _sentence_turn(self, heard: str, d: dict, opts: dict, timings: dict, extra: dict | None):
        """Option 1 at the end of a phrase: each sentence's text, then its voice,
        in order. A sentence /api/pre prepared costs nothing, so the first one
        plays at once while later ones are still being translated."""
        src, tgt = d["src"], other(d["src"])
        voice, srcs = opts["voice_" + tgt], source_sentences(heard)
        timings.update(segments=len(srcs), segments_cached=0)
        yield {"type": "text", "heard": heard, **d, "tgt": tgt, "translation": "", "engine": opts["engine"],
               "voice": voice, "n": len(srcs), "timings": timings, **(extra or {})}
        trs = []
        for i, s in enumerate(srcs):
            t0 = time.perf_counter()
            tr_s, hit = self.translate(s, src, tgt, opts["engine"])
            timings["segments_cached"] += int(hit)
            trs.append(tr_s)
            yield {"type": "seg", "i": i, "tr": tr_s, "cached": hit,
                   "mt_ms": round((time.perf_counter() - t0) * 1000)}
            for ev in self.speak(tr_s, voice):
                yield {"type": "pcm", "i": i, **ev}
        joined = " ".join(trs)
        yield {"type": "segdone", "translation": joined, "timings": timings}
        if opts["revise"]:
            t1 = time.perf_counter()
            full, _ = self.translate(heard, src, tgt, opts["engine"])
            ratio = difflib.SequenceMatcher(None, norm_key(full).split(), norm_key(joined).split()).ratio()
            yield {"type": "revision", "full": full, "ratio": round(ratio, 3),
                   "changed": ratio < opts["revise_ratio"], "ms": round((time.perf_counter() - t1) * 1000)}
        yield {"type": "done"}

    def say_events(self, text: str, opts: dict):
        lang = opts["force"] if opts["force"] in LANGS else str(self.ident.classify(text)[0])
        voice = opts["voice_" + lang]
        sents = split_sentences(text)
        yield {"type": "say", "said": text, "lang": lang, "voice": voice, "n": len(sents)}
        for i, s in enumerate(sents):
            for ev in self.speak(s, voice):
                yield {"type": "pcm", "i": i, **ev}
        yield {"type": "done"}

    def refine(self, req: dict) -> dict:
        """The brain's context-aware second opinion on a quick translation."""
        src, tgt = req["src"], req["tgt"]
        if src not in LANGS or tgt not in LANGS:
            raise ValueError("src/tgt must be en or pt")
        ctx = "\n".join(f"- {t['heard']} => {t['translation']}" for t in req.get("context", [])[-3:])
        user = (f"Conversation so far:\n{ctx or '(none)'}\n\n"
                f"Quick machine translation (may be wrong): {req['quick']}\n\n"
                f"Translate this: {req['text']}")
        body = json.dumps({"model": REFINE_POOL, "stream": False, "temperature": 0,
                           "max_tokens": 600, "messages": [
                               {"role": "system", "content": REFINE_SYSTEM.format(
                                   src=mt.NAMES[src], tgt=mt.NAMES[tgt])},
                               {"role": "user", "content": user}]}).encode()
        t0 = time.perf_counter()
        r = urllib.request.Request(mt.OCBRIDGE, data=body,
                                   headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(r, timeout=60) as resp:
            out = json.loads(resp.read().decode("utf-8"))["choices"][0]["message"]["content"]
        out = re.sub(r"<think>.*?</think>", "", out or "", flags=re.S).strip()
        if not out:
            raise RuntimeError("the brain returned an empty correction")
        ms = round((time.perf_counter() - t0) * 1000)
        lang, conf = self.ident.classify(out)
        if lang != tgt and conf >= 0.9:      # it answered in the source language: not a correction
            return {"refined": out, "changed": False, "wrong_language": str(lang), "ms": ms,
                    "pool": REFINE_POOL}
        return {"refined": out, "changed": norm_key(out) != norm_key(req["quick"]),
                "ms": ms, "pool": REFINE_POOL}


def options(q: dict, pipe: Pipeline) -> dict:
    get = lambda k, d: (q.get(k) or [d])[0]
    o = {"engine": get("engine", "bergamot"), "force": get("force", ""),
         "prev": get("prev", ""), "rule": get("rule", "other"),
         "floor": float(get("floor", "0.70")), "lid": get("lid", "") == "1",
         "voice_en": get("voice_en", audio.VOICE["en"]),
         "voice_pt": get("voice_pt", audio.VOICE["pt"]),
         "pre": get("pre", "") == "1", "prevoice": get("prevoice", "") == "1", "revise": get("revise", "") == "1",
         "revise_ratio": float(get("revise_ratio", "0.90"))}
    if o["engine"] not in ENGINES:
        raise ValueError(f"unknown engine {o['engine']!r}")
    if o["rule"] not in ("other", "latch"):
        raise ValueError(f"unknown rule {o['rule']!r}")
    if o["lid"] and pipe.lid is None:
        raise ValueError("audio language ID is off (start the app with --lid)")
    for lang in LANGS:
        if o["voice_" + lang] not in VOICES[lang]:
            raise ValueError(f"unknown {lang} voice {o['voice_' + lang]!r}")
    return o


def make_handler(pipe: Pipeline, vendor: Path):
    vendor_files = {p.name for p in vendor.iterdir() if p.suffix in VENDOR_TYPES}

    class H(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj: dict):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _ndjson(self, events):
            """One JSON object per line, flushed as made; HTTP/1.0 ends at close.
            An error after the first line arrives as a `type: error` line."""
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                for ev in events:
                    self.wfile.write((json.dumps(ev, ensure_ascii=False) + "\n").encode("utf-8"))
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, ssl.SSLError):
                pass                                 # the page dropped it (grace merge, barge-in)
            except Exception as e:                             # noqa: BLE001
                print(f"[app] {type(e).__name__}: {e}", file=sys.stderr)
                try:
                    self.wfile.write((json.dumps({"type": "error", "error": f"{type(e).__name__}: {e}"})
                                      + "\n").encode("utf-8"))
                except OSError:
                    pass
            finally:
                close = getattr(events, "close", None)
                if close:
                    close()                          # releases the voice lock a generator holds

        def _body(self, limit: int) -> bytes:
            n = int(self.headers.get("Content-Length", "0"))
            if n < 0 or n > limit:
                raise ValueError(f"body of {n} bytes refused")
            return self.rfile.read(n)

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/":
                self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            elif path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
            elif path == "/api/voices":
                self._json(200, {"voices": VOICES, "defaults": audio.VOICE})
            elif path == "/api/status":
                self._json(200, {"lid": pipe.lid.state if pipe.lid else "off"})
            elif path.startswith("/vendor/") and path[8:] in vendor_files:
                name = path[8:]
                self._send(200, (vendor / name).read_bytes(), VENDOR_TYPES[Path(name).suffix])
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):
            url = urlparse(self.path)
            q = parse_qs(url.query)
            uid = (q.get("id") or [""])[0]
            try:
                if url.path == "/api/stream/start":
                    self._body(0)
                    return self._json(200, {"id": pipe.stream_start((q.get("latency") or [audio.LATENCY])[0])})
                if url.path == "/api/stream/feed":
                    pipe.stream_feed(uid, self._body(MAX_UTTER_BYTES))
                    return self._json(200, {"ok": True})
                if url.path == "/api/stream/check":
                    self._body(0)
                    return self._json(200, pipe.stream_check(uid, (q.get("smart") or [""])[0] == "1",
                                                             int((q.get("trim_ms") or ["0"])[0])))
                if url.path == "/api/stream/cancel":
                    self._body(0)
                    pipe.stream_cancel(uid)
                    return self._json(200, {"ok": True})
                if url.path == "/api/stream/finish":
                    self._body(0)
                    return self._json(200, pipe.stream_finish(uid))
                if url.path == "/api/refine":
                    return self._json(200, pipe.refine(json.loads(self._body(64_000))))
                opts = options(q, pipe)
                if url.path == "/api/turn":
                    self._body(0)
                    return self._ndjson(pipe.turn(uid, (q.get("prefix") or [""])[0], opts))
                text = json.loads(self._body(64_000).decode("utf-8"))["text"].strip()
                if not text:
                    raise ValueError("empty text")
                if url.path == "/api/text":
                    return self._ndjson(pipe.turn_events(text, opts, {}, None))
                if url.path == "/api/say":
                    return self._ndjson(pipe.say_events(text, opts))
                if url.path == "/api/pre":
                    return self._json(200, pipe.prepare(text, opts))
                self._json(404, {"error": "not found"})
            except Busy as e:
                self._json(409, {"error": str(e)})
            except ValueError as e:
                self._json(400, {"error": str(e)})
            except Exception as e:                             # noqa: BLE001
                print(f"[app] {type(e).__name__}: {e}", file=sys.stderr)
                self._json(502, {"error": f"{type(e).__name__}: {e}"})

        def log_message(self, fmt, *args):
            line, code = (str(args[0]), str(args[1])) if len(args) > 1 else ("", "")
            quiet = code == "200" and any(p in line for p in ("/api/stream/feed", "/api/stream/check", "/api/pre"))
            if not quiet:                    # frequent calls are logged only when they fail
                print(f"[app] {self.address_string()} {fmt % args}", file=sys.stderr)
    return H


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", required=True)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8788)
    ap.add_argument("--cert-dir", default="")
    ap.add_argument("--lid", action="store_true", help="start the audio language-ID child")
    args = ap.parse_args()
    if args.port in (8140, 8141, 8142, 8765):
        raise SystemExit(f"port {args.port} belongs to Butler or ocbridge")
    data = Path(args.data)
    vendor = data / "vendor"
    if not (vendor / "bundle.min.js").exists():
        raise SystemExit(f"{vendor} has no vad-web bundle (see the docstring)")
    print("[app] loading recognizer and voices ...", file=sys.stderr)
    pipe = Pipeline(data, args.lid)
    srv = ThreadingHTTPServer((args.host, args.port), make_handler(pipe, vendor))
    scheme = "http"
    if args.cert_dir:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        d = Path(args.cert_dir)
        ctx.load_cert_chain(d / "cert.pem", d / "key.pem")
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
        scheme = "https"
    print(f"[app] ready: {scheme}://{args.host}:{args.port}/", file=sys.stderr)
    try:
        srv.serve_forever()
    finally:
        pipe.bergamot.stop()
        if pipe.lid:
            pipe.lid.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
