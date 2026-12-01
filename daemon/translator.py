"""The live translator's language rule, text helpers and engine
(`docs/live-translator.md` 18.6.5, AC-829, AC-837, AC-838).

PURE HELPERS (no I/O, no hub import), ported from the spike
(`test/manual/spike_translator_app.py`): `clean`, `norm_key`, `sentences`,
`collapse_repeat`, `decide` and `PhraseCache`. The HUB applies `clean`,
`collapse_repeat` and the cache to desk and device results alike; the engine
returns the engine's raw text.

THE ENGINE (`Engine`) holds the Bergamot node child
(`daemon/engines/bergamot/serve.mjs`, JSON lines on stdin/stdout) over the
files `scripts/fetch-bergamot.py` puts in `models/bergamot/`. Its lifetime
and failure rules are 18.6.5's (review finding 11); see the class docstring.
"""
from __future__ import annotations

import asyncio
import collections
import json
import queue
import re
import shutil
import subprocess
import sys
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from daemon import childproc

REPO = Path(__file__).resolve().parents[1]
SERVE = REPO / "daemon" / "engines" / "bergamot" / "serve.mjs"
MODELS_DIR = REPO / "models" / "bergamot"

LANGS = ("en", "pt")
LANGUAGE_FLOOR = 0.70                    # [MEASURED, S4 / section 9.4]

READY_S = 60                             # [SPIKE DEFAULT] first `{"ready": true}`
START_WAIT_S = 3                         # [DECIDED] translate() while starting
ENGINE_TIMEOUT_S = 5                     # [DECIDED; p90 258 ms MEASURED] per request
MAX_RESTARTS = 3                         # lazy restarts, reset by off/on

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

#: The settings whose change starts or stops the child (18.6.5).
SWITCH_KEYS = ("translator_enabled", "translator_where")

_END = re.compile(r"(?<=[.!?\u2026])\s+")
_REPEAT_END = re.compile(r"(?<=[.!?])\s+")


def other(lang: str) -> str:
    return "pt" if lang == "en" else "en"


def clean(text: str) -> str:
    """The recognizer can emit a literal `<unk>` token (seen live,
    "aceitou agora<unk>"); it is never a word."""
    return " ".join(text.replace("<unk>", " ").split())


def norm_key(text: str) -> str:
    """Case, punctuation and accents ignored: "Distancias." == "distancias"."""
    bare = "".join(c for c in unicodedata.normalize("NFKD", text.lower())
                   if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^\w\s']", " ", bare).split())


def sentences(text: str) -> list[str]:
    """The speaker's sentences, split after . ! ? or U+2026 (the spike's
    `source_sentences`); a trailing piece without an end mark is kept."""
    return [p.strip() for p in _END.split(text.strip()) if p.strip()]


def collapse_repeat(src_text: str, out: str) -> str:
    """AC-838. Bergamot answers a one-word reply with the same sentence
    repeated ("Sim." -> "Yeah. Yeah. Yeah."): when the input is ONE sentence
    and the output is one sentence 2 or more times (case and trailing
    punctuation ignored), keep one copy. Outputs whose sentences differ are
    untouched."""
    split = lambda s: [p for p in _REPEAT_END.split(s.strip()) if p]   # noqa: E731
    if len(split(src_text)) != 1:
        return out
    parts = split(out)
    same = {p.rstrip(".!? ").lower() for p in parts}
    return parts[0] if len(parts) >= 2 and len(same) == 1 else out


@dataclass(frozen=True)
class Decision:
    src: str
    tgt: str
    confidence: float | None
    how: str


def decide(text: str, previous: str | None, forced: str | None,
           floor: float = LANGUAGE_FLOOR) -> Decision:
    """Which way a phrase goes (AC-829, AC-831).

    A forced side wins. Otherwise the text detector over LANGS
    (`dialogue._identifier`, the spike's call, NOT `detect_language`, which
    has floor 0.60, abstains with None and latches): p = P(pt), confidence
    max(p, 1 - p). At or above `floor` the detector's language; below it the
    OTHER language than the previous phrase (an interpreted conversation
    alternates, S4); on the first phrase the guess.
    """
    if forced in LANGS:
        return Decision(forced, other(forced), None, "forced by side")
    from daemon import dialogue
    lang, conf = dialogue._identifier(LANGS).classify(text)
    p_pt = float(conf) if lang == "pt" else 1.0 - float(conf)
    guess = "pt" if p_pt >= 0.5 else "en"
    confidence = max(p_pt, 1.0 - p_pt)
    how = f"text pt={p_pt:.2f}"
    if confidence >= floor:
        return Decision(guess, other(guess), confidence, f"{how} >= {floor}")
    if previous in LANGS:
        src = other(previous)
        return Decision(src, other(src), confidence,
                        f"{how} < {floor}: other than previous {previous}")
    return Decision(guess, other(guess), confidence,
                    f"{how} < {floor}, first phrase: kept the guess")


class PhraseCache:
    """LRU of finished translations, keyed (src, tgt, norm_key(text))."""

    def __init__(self, cap: int = 2000):
        self.cap = cap
        self._d: collections.OrderedDict = collections.OrderedDict()
        self._lock = threading.Lock()

    def get(self, src, tgt, text) -> str | None:
        key = (src, tgt, norm_key(text))
        with self._lock:
            if key not in self._d:
                return None
            self._d.move_to_end(key)
            return self._d[key]

    def put(self, src, tgt, text, out) -> None:
        key = (src, tgt, norm_key(text))
        with self._lock:
            self._d[key] = out
            self._d.move_to_end(key)
            while len(self._d) > self.cap:
                self._d.popitem(last=False)


class TranslateError(RuntimeError):
    """Loud: engine down or starting past the bound, child died, timeout,
    bad pair, the engine's own error text (AC-837)."""


class Superseded(Exception):
    """A caption replaced by a newer one before it was sent; callers ignore
    it (AC-836)."""


def serve_argv(models_dir: Path) -> list[str]:
    """The command that runs the engine child, on `models_dir` (the engine's
    own folder: no module default reaches the child, 18.6.12). A function, so
    a test can point the engine at a fake serve script (the
    `whatsapp.sidecar_argv` precedent)."""
    node = shutil.which("node")
    if node is None:
        raise TranslateError("node is not on PATH; the translation engine "
                             "needs Node 22 or later")
    return [node, str(SERVE), "--models", str(models_dir)]


class _Child:
    """One spawned engine process and the three threads that serve it."""

    def __init__(self, proc: subprocess.Popen):
        self.proc = proc
        self.outbox: queue.Queue = queue.Queue()
        self.reader: threading.Thread | None = None
        self.errors: threading.Thread | None = None
        self.ready_timer: asyncio.TimerHandle | None = None


class Engine:
    """The desk's translation engine: the Bergamot node child
    (`daemon/engines/bergamot/serve.mjs`), 18.6.5.

    Lifetime: the child runs while `translator_enabled` and `translator_where
    == "desk"`. `switch()` and `stop()` are serialized by `_switch`; `attach`
    and the settings listener only SCHEDULE `switch()`, so boot never waits on
    `READY_S`. Readiness, replies and death arrive from the reader thread
    through `call_soon_threadsafe`; everything that changes state runs on the
    loop.

    Requests: ONE in flight (the engine is single threaded). Finals are a FIFO
    served first; captions are one latest-wins slot served only when no final
    waits, and a caption replaced before it was sent raises `Superseded`.
    Every request is bounded by `ENGINE_TIMEOUT_S`; on expiry the child is
    killed. On death or kill EVERY queued and in-flight future fails with
    `TranslateError("the translation engine stopped: ...")` and the state is
    `failed`; the next `translate()` restarts it, at most `MAX_RESTARTS` times
    until the translator is switched off and on again.
    """

    def __init__(self, models_dir: Path | None = None, on_state=None):
        self.models_dir = Path(models_dir) if models_dir is not None else MODELS_DIR
        self.on_state = on_state
        self.state = "off"                   # off | starting | ready | failed
        self.problem = ""
        self.settings = None
        self.restarts = 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._switch = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()
        self._child: _Child | None = None
        self._tail: collections.deque = collections.deque(maxlen=40)
        self._settled = asyncio.Event()      # set whenever state leaves "starting"
        self._finals: collections.deque = collections.deque()
        self._caption: tuple | None = None   # (text, src, tgt, future)
        self._inflight: tuple | None = None  # (rid, future, timer)
        self._next_id = 1

    # -- lifetime ----------------------------------------------------------- #
    def attach(self, settings) -> None:
        """Register the settings listener and schedule the first switch.
        Never awaits: boot does not wait on the engine."""
        self.settings = settings
        self._loop = asyncio.get_running_loop()
        settings.on_change(self._on_setting)
        self._schedule()

    def _on_setting(self, key: str, _value) -> None:
        """`Settings.on_change` listener: synchronous and possibly off the
        loop, so it only schedules."""
        if self._loop is None or key not in SWITCH_KEYS:
            return
        self._loop.call_soon_threadsafe(self._schedule)

    def _schedule(self) -> None:
        self._track(self.switch())

    def _track(self, coro) -> None:
        task = self._loop.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _wanted(self) -> bool:
        s = self.settings
        return (s is not None and bool(s.get("translator_enabled"))
                and s.get("translator_where") == "desk")

    def _set_state(self, state: str, problem: str) -> None:
        changed = (state, problem) != (self.state, self.problem)
        self.state, self.problem = state, problem
        if state == "starting":
            self._settled.clear()
        else:
            self._settled.set()
        if changed and self.on_state is not None:
            self.on_state()

    async def switch(self) -> None:
        """Start or stop the child to match the settings. A failed engine is
        left failed: it restarts from the next `translate()`."""
        self._loop = asyncio.get_running_loop()
        async with self._switch:
            if not self._wanted():
                await self._halt()
            elif self.state == "off":
                await self._start()

    async def stop(self) -> None:
        """Idempotent; the daemon's cleanup and restart paths call it."""
        async with self._switch:
            await self._halt()

    async def _halt(self) -> None:
        """Off: no child, nothing pending, the restart count reset (the
        translator was switched off). Called holding `_switch`."""
        child, self._child = self._child, None
        if child is not None and child.ready_timer is not None:
            child.ready_timer.cancel()
        self._fail_pending(TranslateError("the translation engine is off"))
        self.restarts = 0
        self._set_state("off", "")
        if child is not None:
            await asyncio.to_thread(self._reap, child)

    async def _start(self) -> None:
        """Spawn the child; readiness arrives from its reader thread. Called
        holding `_switch`."""
        self._set_state("starting", "")
        self._tail.clear()
        try:
            proc = await asyncio.to_thread(self._spawn)
        except Exception as e:                        # noqa: BLE001 -- said, not swallowed
            print(f"[translator] start failed: {e}", file=sys.stderr, flush=True)
            self._set_state("failed", f"the translation engine did not start: {e}")
            return
        child = _Child(proc)
        self._child = child
        child.errors = threading.Thread(target=self._drain, args=(proc.stderr,),
                                        daemon=True, name="translator-stderr")
        child.reader = threading.Thread(target=self._read, args=(child,),
                                        daemon=True, name="translator-stdout")
        writer = threading.Thread(target=self._write, args=(child,),
                                  daemon=True, name="translator-stdin")
        for thread in (child.errors, child.reader, writer):
            thread.start()
        child.ready_timer = self._loop.call_later(READY_S, self._not_ready, child)
        print(f"[translator] engine child started, pid {proc.pid}",
              file=sys.stderr, flush=True)

    def _spawn(self) -> subprocess.Popen:
        proc = subprocess.Popen(
            serve_argv(self.models_dir), cwd=str(REPO),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=NO_WINDOW)
        # Before anything else (AC-36, D-24): the child dies with the daemon.
        childproc.assign(proc)
        return proc

    # -- the child's threads (blocking; never on the loop) ------------------ #
    def _drain(self, stream) -> None:
        for line in stream:
            line = line.rstrip()
            self._tail.append(line)
            print(f"[translator] {line}", file=sys.stderr, flush=True)

    def _write(self, child: _Child) -> None:
        while (line := child.outbox.get()) is not None:
            try:
                child.proc.stdin.write(line + "\n")
                child.proc.stdin.flush()
            except OSError:
                return                    # the child is gone; the reader reports it

    def _read(self, child: _Child) -> None:
        for line in child.proc.stdout:
            if line.strip():
                self._post(self._on_line, child, line.strip())
        code = child.proc.wait()
        child.errors.join(timeout=2)      # its last words, before the report
        child.outbox.put(None)
        self._post(self._on_exit, child, code)

    def _post(self, fn, *args) -> None:
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(fn, *args)

    def _reap(self, child: _Child) -> None:
        """Kill the child's tree and wait for its reader. Blocking."""
        child.outbox.put(None)
        if child.proc.poll() is None:
            childproc.kill_tree(child.proc.pid)
        child.proc.wait(timeout=10)
        if child.reader is not None:
            child.reader.join(timeout=5)

    # -- what the child says (on the loop) ---------------------------------- #
    def _tail_text(self) -> str:
        return (": " + " | ".join(self._tail)) if self._tail else ""

    def _on_line(self, child: _Child, line: str) -> None:
        if child is not self._child:
            return                        # a child already given up on
        try:
            msg = json.loads(line)
        except ValueError:
            self._die(child, f"it wrote a line that is not JSON: {line[:200]!r}")
            return
        if self.state == "starting":
            if msg.get("ready") is True:
                child.ready_timer.cancel()
                self._set_state("ready", "")
                print("[translator] engine ready", file=sys.stderr, flush=True)
                self._pump()
            else:
                self._die(child, f"its first line was {line[:200]!r}, not ready")
            return
        inflight, self._inflight = self._inflight, None
        if inflight is None or msg.get("id") != inflight[0]:
            want = None if inflight is None else inflight[0]
            self._inflight = inflight
            self._die(child, f"it answered request {msg.get('id')!r}, "
                             f"expected {want!r}")
            return
        _rid, fut, timer = inflight
        timer.cancel()
        if not fut.done():
            if msg.get("error"):
                fut.set_exception(TranslateError(str(msg["error"])))
            else:
                fut.set_result(str(msg.get("text", "")))
        self._pump()

    def _on_exit(self, child: _Child, code: int) -> None:
        self._die(child, f"it exited with code {code}")

    def _not_ready(self, child: _Child) -> None:
        if child is self._child and self.state == "starting":
            self._die(child, f"it was not ready after {READY_S:g} s")

    def _expired(self, child: _Child, rid: int) -> None:
        if child is self._child and self._inflight and self._inflight[0] == rid:
            self._die(child, f"no answer in {ENGINE_TIMEOUT_S:g} s")

    def _die(self, child: _Child, why: str) -> None:
        """The child is dead or about to be killed: fail EVERY waiting
        request, mark `failed`, reap the process off the loop."""
        if child is not self._child:
            return
        self._child = None
        if child.ready_timer is not None:
            child.ready_timer.cancel()
        problem = f"the translation engine stopped: {why}{self._tail_text()}"
        print(f"[translator] {problem}", file=sys.stderr, flush=True)
        self._fail_pending(TranslateError(problem))
        self._set_state("failed", problem)
        self._track(asyncio.to_thread(self._reap, child))

    def _fail_pending(self, error: TranslateError) -> None:
        waiting = [f for *_, f in self._finals]
        if self._caption is not None:
            waiting.append(self._caption[3])
        if self._inflight is not None:
            self._inflight[2].cancel()
            waiting.append(self._inflight[1])
        self._finals.clear()
        self._caption = self._inflight = None
        for fut in waiting:
            if not fut.done():
                fut.set_exception(error)

    # -- requests ----------------------------------------------------------- #
    def _pump(self) -> None:
        """Send the next request when none is in flight: a final first, the
        caption only when no final waits."""
        child = self._child
        if child is None or self.state != "ready" or self._inflight is not None:
            return
        while self._finals or self._caption is not None:
            if self._finals:
                text, src, tgt, fut = self._finals.popleft()
            else:
                (text, src, tgt, fut), self._caption = self._caption, None
            if fut.done():
                continue                  # the caller gave up while it waited
            rid, self._next_id = self._next_id, self._next_id + 1
            timer = self._loop.call_later(ENGINE_TIMEOUT_S, self._expired,
                                          child, rid)
            self._inflight = (rid, fut, timer)
            child.outbox.put(json.dumps({"id": rid, "text": text,
                                         "src": src, "tgt": tgt}))
            return

    async def _ensure_ready(self) -> None:
        """Wait at most START_WAIT_S for a starting engine; restart a failed
        one lazily (at most MAX_RESTARTS)."""
        if self.state == "failed" and self._wanted():
            async with self._switch:
                if self.state == "failed" and self.restarts < MAX_RESTARTS:
                    self.restarts += 1
                    print(f"[translator] restart {self.restarts}/{MAX_RESTARTS}",
                          file=sys.stderr, flush=True)
                    await self._start()
        if self.state == "starting":
            try:
                await asyncio.wait_for(self._settled.wait(), START_WAIT_S)
            except asyncio.TimeoutError:
                raise TranslateError("the translation engine is still "
                                     "starting") from None
        if self.state == "off":
            raise TranslateError("the translation engine is off")
        if self.state == "failed":
            raise TranslateError(self.problem)

    async def translate(self, text: str, src: str, tgt: str, *,
                        caption: bool = False) -> str:
        """The engine's raw translation of `text` from `src` to `tgt`. Raises
        TranslateError (loud) or, for a caption, Superseded."""
        if src not in LANGS or tgt != other(src):
            raise TranslateError(f"no translation model for {src}->{tgt}")
        self._loop = asyncio.get_running_loop()
        await self._ensure_ready()
        fut = self._loop.create_future()
        if caption:
            if self._caption is not None and not self._caption[3].done():
                self._caption[3].set_exception(Superseded())
            self._caption = (text, src, tgt, fut)
        else:
            self._finals.append((text, src, tgt, fut))
        self._pump()
        return await fut
