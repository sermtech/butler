"""The live translator's per-chat turn state and its live captions
(`docs/live-translator.md` 18.6.6, finding 17; AC-836, AC-843, AC-844).

Held here so `hub.py` stays thin: the hub owns WHEN a phrase is translated,
spoken and recorded; this module owns what one translator conversation
remembers between phrases (`Conversation`), the one phrase that may still be
joined (`Pending`), and the hybrid caption rule of one capture (`Captions`).
Nothing here sends a frame itself or imports the hub: the hub hands
`Captions` its three callables, so every frame is still sent from hub.py
(`test_protocol_doc.py`).
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Callable

from . import translator

#: The page's speech detector, served in `ready.translator.detector`: the
#: page has no threshold or window of its own (finding 16). [SPIKE DEFAULT]
DETECTOR = {"model": "models/silero_vad_v5.onnx", "threshold": 0.5,
            "min_speech_ms": 96}
#: A phrase resumed within this long of the previous one's last voice, and
#: before the voice starts, is joined to it (AC-844). [MEASURED] section 15.
JOIN_MS = 1500
#: How long after a phrase's last voice it may be recorded and spoken: the
#: join window's grace, per `translator_pause`. quick [SPIKE DEFAULT];
#: balanced, patient [MEASURED] S7, section 12.3.
GRACE_MS = {"quick": 300, "balanced": 500, "patient": 800}
#: Device mode (18.6.4): how long the daemon waits for the page's
#: `translate_result` before the request is a `TranslateError`. [DECIDED]
DEVICE_TRANSLATE_S = 10
DEVICE_CAPTION_S = 3
#: At most one live caption request this often (section 16). [SPIKE DEFAULT
#: live_poll_ms]
CAPTION_EVERY_MS = 500


@dataclass
class Pending:
    """A phrase not yet recorded: the one a speech fire may still join."""
    turn: int
    session: object                        # the SatelliteSession that owns it
    text: str                              # cleaned, wake phrase stripped
    last_voice_t: float                    # pipeline clock at its last voice
    clock: Callable[[], float]             # that pipeline's injectable clock


class Conversation:
    """One translator chat's runtime state, in memory only (18.6.6).

    `previous` is the last phrase's source language (AC-829's abstain rule
    answers the other one); `forced` is the side button's language for the
    NEXT phrase only (AC-831); `prefixes` is joined text by the turn whose
    final takes it (AC-844), so one device's join never lands in another
    device's phrase (review finding 7); `ending` is "spoken" once the exit
    phrase was heard, so the turn that heard it ends the session from its
    own `finally`."""

    def __init__(self, chat: str):
        self.chat = chat
        self.previous: str | None = None
        self.forced: str | None = None
        self.prefixes: dict[int, str] = {}
        self.pending: Pending | None = None
        self.ending: str | None = None


class Captions:
    """The live line of ONE capture, by the hybrid rule (section 16, AC-836).

    `translate(text, src, tgt)` is an awaitable answering the translation
    (cleaned and collapsed by the hub) or raising `TranslateError` /
    `Superseded`; `decide_dir(text)` answers a `translator.Decision`;
    `send(fixed, live, src, tgt)` is an awaitable that puts one
    `translator_caption` frame on the wire.

    Each committed sentence ending in . ! ? or U+2026 is translated ONCE and
    fixed in order; only the words after the leading run of fixed sentences
    are retranslated, at most every `every_ms`. ONE request of this capture
    is in flight at a time, fixes first, from one pump: the desk engine has
    ONE latest-wins caption slot, so a live request sent beside a queued fix
    would supersede the fix and the fixed run would stop there for good
    (review finding 1). A generation counter, bumped by every newly
    committed sentence, drops a live answer that sentence made stale. The
    direction locks on the forced side, else on the first decision at or
    above the floor. A superseded fix (another capture's caption took the
    slot) is asked again; a superseded live request waits for the next
    update. A failure is logged once and never spoken; a failed fix ends the
    fixing, and the live part keeps its words. After `close()` nothing more
    is sent.
    """

    def __init__(self, translate, decide_dir, send,
                 every_ms: int = CAPTION_EVERY_MS):
        self._translate = translate
        self._decide = decide_dir
        self._send = send
        self.every_s = every_ms / 1000.0
        self._closed = False
        self._text = ""
        self._sources: list[str] = []          # committed sentences, in order
        self._fixed: list[str | None] = []     # their translations, None until
        self._gen = 0                          # bumped by every new sentence
        self._fixing = True                    # False once a fix failed
        self._live = ""
        self._live_src: str | None = None
        self._last_live_at: float | None = None
        self._dir: translator.Decision | None = None
        self._last: tuple[str, str] = ("", "")
        self._pump: asyncio.Task | None = None
        self._tasks: set[asyncio.Task] = set()
        self._warned = False

    async def update(self, committed: str, tentative: str) -> None:
        """The recognizer's latest text: fix new sentences, refresh the
        live part. Returns at once; the requests run as tasks."""
        if self._closed:
            return
        self._text = " ".join(x for x in (committed, tentative) if x).strip()
        done = [p for p in translator.sentences(committed or "")
                if p.endswith((".", "!", "?", "\u2026"))]
        for sentence in done[len(self._sources):]:
            self._sources.append(sentence)
            self._fixed.append(None)
            self._gen += 1
        self._kick()

    def close(self) -> None:
        """Idempotent: nothing is sent after this, and every request this
        capture asked is cancelled."""
        self._closed = True
        for task in list(self._tasks):
            task.cancel()

    # -- internals ---------------------------------------------------------- #
    def _spawn(self, coro) -> asyncio.Task:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return task

    def _done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if task.cancelled():
            return
        e = task.exception()
        if e is not None:
            # A bug, not an engine failure: loud, and never the turn's end.
            print(f"[butler] translator caption task failed: {e!r}",
                  flush=True)

    def _direction(self, text: str) -> translator.Decision:
        if self._dir is not None:
            return self._dir
        d = self._decide(text)
        if d.confidence is None or d.confidence >= translator.LANGUAGE_FLOOR:
            self._dir = d
        return d

    def _failed(self, e: Exception) -> None:
        if not self._warned:
            self._warned = True
            print(f"[butler] live caption not translated: {e}", flush=True)

    def _run(self) -> list[str]:
        """The leading run of fixed translations, in order."""
        out = []
        for tr in self._fixed:
            if tr is None:
                break
            out.append(tr)
        return out

    def _rest(self) -> str:
        """The words after the leading run of fixed sentences."""
        n = len(self._run())
        done = len(" ".join(self._sources[:n]).split())
        return " ".join(self._text.split()[done:])

    async def _emit(self) -> None:
        if self._closed:
            return
        src, tgt = ((self._dir.src, self._dir.tgt) if self._dir is not None
                    else self._last)
        await self._send(" ".join(self._run()), self._live, src, tgt)

    def _kick(self) -> None:
        if self._closed or (self._pump is not None and not self._pump.done()):
            return
        self._pump = self._spawn(self._run_pump())

    def _next_fix(self) -> int | None:
        """The first committed sentence not yet fixed, while fixing goes on."""
        n = len(self._run())
        return n if self._fixing and n < len(self._sources) else None

    async def _run_pump(self) -> None:
        """The ONE request loop of this capture: a fix first whenever one is
        waiting, else the live part (review finding 1)."""
        loop = asyncio.get_running_loop()
        while not self._closed:
            i = self._next_fix()
            if i is not None:
                await self._fix(i)
                continue
            src = self._rest()
            if not src:
                if self._live:
                    self._live = ""
                    await self._emit()
                return
            if src == self._live_src:
                return
            if self._last_live_at is not None:
                wait = self._last_live_at + self.every_s - loop.time()
                if wait > 0:
                    await asyncio.sleep(wait)
                    continue
            if not await self._live_once(loop, src) and \
                    self._next_fix() is None:
                return

    async def _fix(self, i: int) -> None:
        sentence = self._sources[i]
        d = self._direction(sentence)
        try:
            out = await self._translate(sentence, d.src, d.tgt)
        except translator.Superseded:
            # Another capture's caption took the engine's one slot: ask
            # again, never leave a hole in the fixed run.
            await asyncio.sleep(self.every_s)
            return
        except translator.TranslateError as e:
            # Stays out of the fixed run, so the live part keeps it.
            self._failed(e)
            self._fixing = False
            return
        if self._closed:
            return
        self._fixed[i] = out
        self._last = (d.src, d.tgt)
        # The live text covered this sentence: ask again for what is left.
        self._live, self._live_src = "", None
        await self._emit()

    async def _live_once(self, loop, src: str) -> bool:
        """One live request; False when it was superseded or failed."""
        self._last_live_at = loop.time()
        self._live_src = src
        gen = self._gen
        d = self._direction(src)
        try:
            out = await self._translate(src, d.src, d.tgt)
        except translator.Superseded:
            self._live_src = None           # the next update asks again
            return False
        except translator.TranslateError as e:
            self._failed(e)
            self._live_src = None
            return False
        if self._closed:
            return True
        if gen == self._gen:                # else stale: a sentence committed
            self._live = out
            self._last = (d.src, d.tgt)
            await self._emit()
        else:
            self._live_src = None
        return True
