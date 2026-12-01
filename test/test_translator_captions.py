"""The live caption is the translation (`docs/live-translator.md` 16,
18.6.6 Captions, AC-836).

Two halves. `Captions` at its own public API (`update`, `close`, the three
callables the hub hands it): a committed sentence is translated ONCE and
stays, only the words after the fixed run are retranslated, and a live
answer made stale by a newly fixed sentence is dropped. Then on the CALLER
(D-18): the hub feeds the turn's captions from the recognizer's partials only
when `translator_captions` is on, and an abandoned capture sends none after
the abandon.
"""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_translator_turn import (_of, _phrase, _send, _setup,   # noqa: E402
                                  until)
from translator_fakes import FakeTranslate                      # noqa: E402
from daemon import translator, translator_live                  # noqa: E402
from daemon.hub import CAPTURING                                # noqa: E402


class _Wire:
    """What a `Captions` sent, as the frames' fields."""

    def __init__(self):
        self.frames: list[dict] = []

    async def __call__(self, fixed, live, src, tgt):
        self.frames.append({"fixed": fixed, "live": live, "src": src,
                            "tgt": tgt})


def _captions(fake, wire, forced=None):
    return translator_live.Captions(
        translate=lambda text, src, tgt: fake(text, src, tgt, caption=True),
        decide_dir=lambda text: translator.decide(text, None, forced),
        send=wire, every_ms=0)


async def _quiet(caps) -> None:
    """Every request the captions started has finished."""
    await until(lambda: not caps._tasks, "the caption requests finished")


def test_the_shipped_caption_pace_is_the_spikes():
    # Shortened to 0 above (every_ms=0); this is the shipped value.
    assert translator_live.CAPTION_EVERY_MS == 500


@pytest.mark.asyncio
async def test_a_committed_sentence_is_translated_once_and_stays():
    """AC-836: "Good morning." is asked once however many partials repeat
    it, and stays first in `fixed` while the rest is retranslated."""
    fake, wire = FakeTranslate(), _Wire()
    caps = _captions(fake, wire, forced="en")
    first = "Good morning, my friend."
    committed_at = None
    for committed, tentative in (
            ("", "Good"),
            ("Good morning, my", "friend."),     # still tentative: live only
            (first, "How"),
            (f"{first} How are", "you"),
            (f"{first} How are you", "today")):
        if committed.startswith(first) and committed_at is None:
            committed_at = len(fake.calls)
        await caps.update(committed, tentative)
        await _quiet(caps)
    asked = [c[0] for c in fake.calls[committed_at:]]
    assert asked.count(first) == 1, asked
    assert all(c[3] is True for c in fake.calls), "a caption call was a final"
    want_fixed = f"<en>pt: {first[::-1]}"
    last = wire.frames[-1]
    assert last["fixed"] == want_fixed, last
    assert last["live"] == "<en>pt: " + "How are you today"[::-1], last
    assert (last["src"], last["tgt"]) == ("en", "pt")
    # Every frame after the sentence was fixed keeps it, unchanged.
    after = wire.frames[[f["fixed"] for f in wire.frames].index(want_fixed):]
    assert all(f["fixed"] == want_fixed for f in after), after
    caps.close()


@pytest.mark.asyncio
async def test_a_live_answer_made_stale_by_a_fixed_sentence_is_dropped():
    """The live request for "Good morning, my friend. How" is in flight when
    the sentence is committed; its answer would show the sentence twice once
    it is fixed, so it is never sent. The fix waits for that one request (one
    in flight per capture, review finding 1)."""
    fake, wire = FakeTranslate(), _Wire()
    caps = _captions(fake, wire, forced="en")
    first = "Good morning, my friend."
    gate = asyncio.Event()
    real = fake.__call__

    async def held(text, src, tgt, *, caption=False):
        if text != first:               # hold only the LIVE request
            await gate.wait()
        return await real(text, src, tgt, caption=caption)

    caps._translate = lambda text, src, tgt: held(text, src, tgt,
                                                  caption=True)
    await caps.update("Good morning, my", "friend. How")
    await until(lambda: len(fake.calls) == 0 and caps._live_src is not None,
                "the live request is in flight")
    await caps.update(first, "How")      # the sentence is now committed
    assert fake.calls == [], "a second request went out beside the live one"
    stale = "<en>pt: " + "Good morning, my friend. How"[::-1]
    gate.set()
    await _quiet(caps)
    assert any(f["fixed"] for f in wire.frames), "the sentence was not fixed"
    assert all(f["live"] != stale for f in wire.frames), wire.frames
    assert wire.frames[-1]["live"] == "<en>pt: " + "How"[::-1], wire.frames
    caps.close()


@pytest.mark.asyncio
async def test_every_committed_sentence_is_fixed_on_the_real_engine(
        tmp_path, monkeypatch):
    """review finding 1: the real `Engine` has ONE latest-wins caption slot,
    so two caption requests of one capture in flight at once supersede each
    other. Over the fake serve script (0.3 s a request), both committed
    sentences are fixed in order and the live part is what follows them."""
    from test_translator_engine import _running
    engine, _, _ = await _running(tmp_path, monkeypatch, "ok", delay=0.3)
    try:
        wire = _Wire()
        caps = translator_live.Captions(
            translate=lambda text, src, tgt: engine.translate(
                text, src, tgt, caption=True),
            decide_dir=lambda text: translator.Decision("en", "pt", None,
                                                        "forced"),
            send=wire, every_ms=0)
        first, second = "Good morning.", "I went to the market."
        await caps.update(f"{first} {second}", "and then")
        await until(lambda: not caps._tasks, "the caption requests finished")
        caps.close()
        last = wire.frames[-1] if wire.frames else {}
        fixed = last.get("fixed", "")
        assert first[::-1] in fixed and second[::-1] in fixed, wire.frames
        assert fixed.index(first[::-1]) < fixed.index(second[::-1])
        assert last["live"].endswith("and then"[::-1]), last
    finally:
        await engine.stop()


@pytest.mark.asyncio
async def test_nothing_is_sent_after_close():
    fake, wire = FakeTranslate(), _Wire()
    fake.hold = asyncio.Event()
    caps = _captions(fake, wire, forced="pt")
    await caps.update("", "Bom dia")
    await until(lambda: fake.calls, "the live request was asked")
    caps.close()
    fake.hold.set()
    await asyncio.sleep(0.05)
    assert wire.frames == []


# --------------------------------------------------------------------------- #
# On the caller: the hub
# --------------------------------------------------------------------------- #
WORDS = ["Good", "morning,", "my", "friend.", "How", "are", "you?"]


@pytest.mark.asyncio
async def test_the_hub_sends_captions_only_with_the_setting_on(tmp_path,
                                                               fake_openai):
    t = await _setup(tmp_path, fake_openai)
    await _phrase(t, WORDS)
    shown = _of(t.s, "translator_caption")
    assert shown, "captions are on by default and none was sent"
    assert all(f["chat"] == t.chat and f["turn"] for f in shown), shown
    assert any(f["fixed"] for f in shown), shown
    captioned = [c for c in t.fake.calls if c[3]]
    assert [c[0] for c in captioned].count("Good morning, my friend.") == 1

    t.hub.settings.set("translator_captions", False)
    before = len(_of(t.s, "translator_caption"))
    calls = len(t.fake.calls)
    await _phrase(t, ["Bom", "dia,", "meu", "amigo.", "Tudo", "bem?"])
    assert len(_of(t.s, "translator_caption")) == before, \
        "captions off still sent a caption"
    assert all(not c[3] for c in t.fake.calls[calls:]), \
        "captions off still asked the engine for one"


class _Answering(FakeTranslate):
    """Records each request whose answer was actually awaited to the end."""

    def __init__(self):
        super().__init__()
        self.answered: list[str] = []

    async def __call__(self, text, src, tgt, *, caption=False):
        out = await super().__call__(text, src, tgt, caption=caption)
        self.answered.append(text)
        return out


@pytest.mark.asyncio
async def test_an_abandoned_capture_sends_no_caption_after_the_abandon(
        tmp_path, fake_openai):
    """finding 19: `abandon()` closes the abandoned turn's captions, so the
    request in flight is cancelled rather than answered into a dead turn
    (the wire would drop the frame anyway; the engine's work is the
    consequence that says the captions were closed)."""
    t = await _setup(tmp_path, fake_openai)
    t.fake = t.hub.translate = _Answering()
    t.fake.hold = asyncio.Event()
    turn = await _phrase(t, ["Good", "morning", "to", "you"], finish=False)
    await until(lambda: any(c[3] for c in t.fake.calls),
                "a live caption request is in flight")
    assert t.s.state == CAPTURING
    await _send(t.hub, t.s, type="stop", turn=turn, chat=t.chat)
    seen = len(t.s.ws.sent)
    t.fake.hold.set()
    await asyncio.sleep(0.1)
    late = [json.loads(m) for m in t.s.ws.sent[seen:] if isinstance(m, str)]
    assert [m for m in late if m.get("type") == "translator_caption"] == [], \
        late
    assert t.fake.answered == [], (
        f"the abandoned capture's caption request ran to its answer "
        f"{t.fake.answered}: its captions were never closed")
