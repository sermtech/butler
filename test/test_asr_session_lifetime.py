"""Every turn closes the recognizer session it opened, on every end path.

MEASURED 2026-11-08 on the Mac mini: the daemon grew to 5.1 GB RSS (16.5 GB
of swap) in 37 h. A turn that ended normally finalized its session and was
then dropped by `Hub._rearm` without `close()`; only barge-in (`abandon`)
closed one. In `stt_engine` an unclosed session keeps its worker thread
blocked on its queue forever, and that thread keeps the native transcribe.cpp
session alive: about 57 MB per turn on Metal, about 210 MB of commit per turn
on the desk (scratch repro, 10 and 20 turns, flat once `close()` is called).

The fake recognizer cannot leak memory, so the assertion is on the CALLER
(D-18): the pipeline must call `close()` on what it opened, whichever way the
turn ended. Several turns per path, because per-turn state is the subject.
"""
import asyncio
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from conftest import QuietTts, attach_session, silence_pcm, tone_pcm  # noqa: E402
from daemon import hub as hub_mod, ports                               # noqa: E402
from daemon.adapters.asr_fake import FakeAsr                           # noqa: E402
from daemon.modes import ModeStore                                     # noqa: E402
from daemon.settings import Settings                                   # noqa: E402

TURNS = 3
WAIT_S = 10.0


class CountingAsr(FakeAsr):
    """The fake recognizer, recording every session it opened and its closes.

    An empty script: every Final is empty, so the hub never starts a reply
    and each turn returns to IDLE at once. The session lifetime under test
    does not depend on the words.
    """

    def __init__(self):
        super().__init__(script=[])
        self.opened = []

    def open(self, cfg, on_partial, on_final):
        sess = super().open(cfg, on_partial, on_final)
        sess.closes = 0
        inner_close = sess.close

        def close():
            sess.closes += 1
            inner_close()

        sess.close = close
        self.opened.append(sess)
        return sess


async def until(predicate, what, timeout=WAIT_S):
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, f"timed out: {what}"
        await asyncio.sleep(0.01)


async def end_by_silence(hub, s):
    s.pipeline.feed(tone_pcm(300))
    s.pipeline.feed(silence_pcm(1200))


async def end_by_hint(hub, s):
    s.pipeline.feed(tone_pcm(300))
    await s.pipeline.finalize_now()


async def end_by_no_speech(hub, s):
    pass                        # nothing said: the no-speech timer ends it


async def end_by_source_lost(hub, s):
    s.pipeline.feed(tone_pcm(300))
    s.alive = False             # AC-17: the device vanished mid-utterance


async def end_by_abandon(hub, s):
    s.pipeline.feed(tone_pcm(300))
    await s.abandon()           # barge-in: the path that already closed


@pytest.mark.asyncio
@pytest.mark.parametrize("end", [end_by_silence, end_by_hint, end_by_no_speech,
                                 end_by_source_lost, end_by_abandon],
                         ids=lambda f: f.__name__)
async def test_every_turn_closes_the_recognizer_session_it_opened(tmp_path, end):
    settings = Settings(tmp_path / "settings.json")
    settings.set("no_speech_ms", 1000)      # the schema's minimum
    asr = CountingAsr()
    hub = hub_mod.Hub(asr=asr, tts=QuietTts(),
                      brain=ports.build(ports.BRAINS, "fake"),
                      modes=ModeStore(tmp_path / "mode.json"),
                      asr_config=ports.AsrConfig(model="test"),
                      settings=settings)
    s = attach_session(hub)

    for i in range(TURNS):
        s.alive = True
        await hub._start_capture(s)
        task = s.task
        await end(hub, s)
        await until(task.done, f"turn {i + 1} to end ({end.__name__})")
        await until(lambda: s.state == hub_mod.IDLE,
                    f"turn {i + 1} to re-arm ({end.__name__})")

    assert len(asr.opened) == TURNS, (
        f"expected one session per turn, got {len(asr.opened)}")
    unclosed = [i + 1 for i, sess in enumerate(asr.opened) if sess.closes == 0]
    assert not unclosed, (
        f"turns {unclosed} of {TURNS} ended ({end.__name__}) and never closed "
        f"their recognizer session; in transcribe.cpp each one keeps a worker "
        f"thread and a native session alive for the life of the daemon")
