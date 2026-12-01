"""The live translator's turn path (`docs/live-translator.md` 18.3, 18.6.6,
18.6.9 T list).

Every assertion is on the CALLER (D-18): a real `HarnessBrain` over a real
`ChatStore` (`test_chat_belongs_to_project._hub`), a real `TurnPipeline` fed
voiced PCM through the fake recognizer, the frames on the session's socket,
and the record. The engine is `FakeTranslate` at the Hub's one callable
(18.6.8): its answer is the input REVERSED, so an original and a translation
never share a word (test/AGENTS.md). Per-turn state is tested over several
turns (D-1), and the join window runs on the pipeline's injected clock, never
the wall (finding 17).
"""
import asyncio
import json
import sys
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from conftest import QuietTts, StubTts, attach_session          # noqa: E402
from test_chat_belongs_to_project import _hub                   # noqa: E402
from translator_fakes import FakeTranslate                      # noqa: E402
from daemon import endpointing, translator, translator_live     # noqa: E402
from daemon import hub as hub_mod                               # noqa: E402
from daemon.adapters.asr_fake import BYTES_PER_MS, CHUNK_MS, FakeAsr  # noqa: E402
from daemon.hub import CAPTURING, IDLE, SPEAKING, THINKING      # noqa: E402
from daemon.ports import Final                                  # noqa: E402

ORIGIN = {"kind": "translator", "pair": ["en", "pt"]}
BUDGET_S = 10.0
# One fake-recognizer word's worth of VOICED audio: the fake emits a word per
# CHUNK_MS of non-silent PCM, and 8000/32768 is well over the energy gate.
WORD_PCM = (8000).to_bytes(2, "little", signed=True) * (CHUNK_MS * BYTES_PER_MS // 2)

EN = "Good morning, how are you today?"
PT = "Bom dia, como voce esta hoje?"
FAILED_PT = "N\u00e3o consegui traduzir isso."


class Clock:
    """The pipeline's injected clock (`Hub.pipeline_clock`): moved by hand."""

    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


class HeldTts(StubTts):
    """Holds every synthesis until `gate` is set, so a turn sits SPEAKING."""

    def __init__(self):
        super().__init__()
        self.gate = asyncio.Event()

    async def synthesize(self, text, voice, *, speed=1.0, handle=None):
        await self.gate.wait()
        if False:                                  # pragma: no cover
            yield b""


class DeadTts(StubTts):
    """Every synthesis fails: the synthesis-failure ending (AC-830)."""

    async def synthesize(self, text, voice, *, speed=1.0, handle=None):
        raise RuntimeError("the speech engine died")
        yield b""                                  # pragma: no cover


async def until(pred, what: str, timeout: float = BUDGET_S) -> None:
    deadline = time.monotonic() + timeout
    while not pred():
        if time.monotonic() > deadline:
            raise AssertionError(f"never happened: {what}")
        await asyncio.sleep(0.01)


def _sent(s) -> list[dict]:
    return [json.loads(m) for m in s.ws.sent if isinstance(m, str)]


def _of(s, kind: str) -> list[dict]:
    return [m for m in _sent(s) if m.get("type") == kind]


async def _send(hub, s, **frame) -> None:
    await hub._on_text(s, json.dumps(frame))


async def _setup(tmp_path, fake_openai, **settings):
    hub, child, chats, dirs, rows = _hub(tmp_path, fake_openai)
    hub.settings.update({"translator_enabled": True, **settings})
    hub.arbiter.window_s = 0
    fake = FakeTranslate()
    hub.translate = fake
    clock = Clock()
    hub.pipeline_clock = clock
    born = await hub.new_conversation(focus=False, origin=dict(ORIGIN))
    s = attach_session(hub, "phone")
    await _send(hub, s, type="showing", chat=born["id"])
    return types.SimpleNamespace(hub=hub, child=child, chats=chats, s=s,
                                 chat=born["id"], fake=fake, clock=clock,
                                 openai=fake_openai, dirs=dirs)


async def _translator_chat(t) -> str:
    return (await t.hub.new_conversation(focus=False,
                                         origin=dict(ORIGIN)))["id"]


async def _phrase(t, words, *, s=None, advance: float = 10.0,
                  finish: bool = True, wait: bool = True) -> int:
    """One spoken phrase: the view's detector fires, voiced PCM arrives, the
    page's end hint finalizes. `advance` moves the injected clock past the
    phrase's last voice before the end (10 s: the grace has passed and the
    join window has closed)."""
    s = s or t.s
    prev = s.reply_task
    t.hub.asr = FakeAsr(script=list(words))
    await _send(t.hub, s, type="translator_speech", chat=s.showing,
                score=0.9, ts_ms=0)
    assert s.state == CAPTURING, (
        f"the speech fire did not start a capture: {_sent(s)[-1:]}")
    turn = s.turn
    s.pipeline.feed(WORD_PCM * len(words))
    if not finish:
        return turn
    t.clock.t += advance
    await _send(t.hub, s, type="capture_end_hint")
    if wait:
        await _over(s, prev)
    return turn


async def _over(s, prev) -> None:
    """The turn after `prev` ended: re-armed, and its task finished (an
    abandoned one leaves `reply_task` None)."""
    await until(lambda: s.state == IDLE and (prev is None or prev.done())
                and (s.reply_task is None or (s.reply_task is not prev
                                              and s.reply_task.done())),
                "the translator turn ended")


def _finals(fake) -> list[tuple]:
    """The engine calls that were not captions: (text, src, tgt)."""
    return [c[:3] for c in fake.calls if not c[3]]


def _record(t, chat=None) -> list[dict]:
    return t.chats._open[chat or t.chat]["messages"]


# --------------------------------------------------------------------------- #
# AC-826: the served block, and its broadcast
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_ready_serves_the_translator_block(tmp_path, fake_openai):
    t = await _setup(tmp_path, fake_openai)
    fresh = attach_session(t.hub, "fresh")
    await t.hub._hello(fresh, {"device_id": "fresh"})
    block = _of(fresh, "ready")[0]["translator"]
    assert block == {
        "on": True, "problem": "", "where": "desk", "state": "off",
        "state_text": "",
        "pair": [{"lang": "en", "label": "English"},
                 {"lang": "pt", "label": "Portugu\u00eas"}],
        "listen_while_speaking": False,
        "detector": {"model": "models/silero_vad_v5.onnx", "threshold": 0.5,
                     "min_speech_ms": 96},
        "engine": None}
    # Names no setting (AC-41): the page learns "on" from the daemon.
    assert not any(k.startswith("translator_") for k in block)

    t.hub.settings.update({"translator_where": "device",
                           "translator_talk_over": True})
    block = t.hub.translator_frame()
    assert (block["state"], block["listen_while_speaking"]) == ("device", True)
    assert block["engine"] == {"worker": "vendor/bergamot/translator-worker.js",
                               "models": "/api/translator/model/"}

    # A failed engine never turns it off (finding 1).
    t.hub.settings.set("translator_where", "desk")
    t.hub.translator_engine = types.SimpleNamespace(
        state="failed", problem="the translation engine stopped: gone")
    block = t.hub.translator_frame()
    assert block["on"] is True and block["state"] == "failed"
    assert block["state_text"] == "the translation engine stopped: gone"

    t.hub.settings.set("translator_enabled", False)
    assert t.hub.translator_frame()["on"] is False


@pytest.mark.asyncio
async def test_a_translator_setting_change_is_broadcast(tmp_path, fake_openai):
    t = await _setup(tmp_path, fake_openai)
    t.hub._loop = asyncio.get_running_loop()    # what Hub.handle captures
    t.hub.settings.set("translator_talk_over", True)
    await until(lambda: _of(t.s, "translator"), "the translator broadcast")
    frame = _of(t.s, "translator")[-1]
    assert frame["listen_while_speaking"] is True
    assert {k: v for k, v in frame.items() if k != "type"} == \
        t.hub.translator_frame()
    t.hub.settings.set("translator_pause", "patient")    # not served
    await asyncio.sleep(0.05)
    assert len(_of(t.s, "translator")) == 1


# --------------------------------------------------------------------------- #
# AC-827, AC-840: spoken back in the other language, recorded, the desk too
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_each_language_is_spoken_back_in_the_other(tmp_path,
                                                         fake_openai):
    """English becomes Portuguese and back, each spoken with the TARGET's
    voice even with a `voice` setting pinned (AC-827), and both lines of
    each pair are in the record."""
    t = await _setup(tmp_path, fake_openai, voice="stub_a")
    await _phrase(t, EN.split())
    await _phrase(t, PT.split())
    assert _finals(t.fake) == [(EN, "en", "pt"), (PT, "pt", "en")]
    pairs = _of(t.s, "translation")
    assert [(p["original"], p["src"], p["tgt"]) for p in pairs] == [
        (EN, "en", "pt"), (PT, "pt", "en")]
    assert [p["text"] for p in pairs] == [f"<en>pt: {EN[::-1]}",
                                          f"<pt>en: {PT[::-1]}"]
    starts = _of(t.s, "speak_start")
    assert [(f["voice"], f["lang"]) for f in starts] == [
        ("stub_b", "pt-BR"), ("stub_a", "en-US")]
    assert _of(t.s, "reply") == [], "a translation was sent as a reply"
    msgs = _record(t)
    assert [(m["role"], m["content"]) for m in msgs] == [
        ("user", EN), ("assistant", pairs[0]["text"]),
        ("user", PT), ("assistant", pairs[1]["text"])]
    assert msgs[1]["translation"] == {"src": "en", "tgt": "pt",
                                      "of": msgs[0]["id"]}
    assert (pairs[0]["msg"], pairs[0]["orig_msg"], pairs[0]["redoes"]) == (
        msgs[1]["id"], msgs[0]["id"], None)


@pytest.mark.asyncio
async def test_the_desk_scene_uses_the_same_path(tmp_path, fake_openai):
    """AC-840: a session that `is_desk` translates exactly the same way."""
    t = await _setup(tmp_path, fake_openai)
    desk = attach_session(t.hub, "desk")
    desk.listener = hub_mod.LOCAL
    assert desk.is_desk
    await _send(t.hub, desk, type="showing", chat=t.chat)
    await _phrase(t, PT.split(), s=desk)
    assert _finals(t.fake) == [(PT, "pt", "en")]
    assert [f["voice"] for f in _of(desk, "speak_start")] == ["stub_a"]
    assert desk.state == IDLE


# --------------------------------------------------------------------------- #
# AC-828: nothing said in a translator chat reaches the brain or a tool
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_no_translator_utterance_reaches_the_brain(tmp_path,
                                                         fake_openai):
    """Phrases that name Butler, a daemon command or a tool are translated,
    over several turns, spoken and typed: the router is never asked, no
    coding agent is spawned, the router's short memory stays empty, no
    conversation is born and nothing navigates."""
    t = await _setup(tmp_path, fake_openai, turn_mode="smart")
    t.hub.memory = types.SimpleNamespace()       # "remember that" is live
    before = {c["id"] for c in t.chats.listing()}
    said = ["hey butler run the tests and fix them",
            "new conversation",
            "work in crawler",
            "remember that the key is blue"]
    for words in said:
        await _phrase(t, words.split())
    await _send(t.hub, t.s, type="typed", text="switch to pause mode")
    await until(lambda: len(_of(t.s, "translation")) == 5, "the typed pair")
    await _over(t.s, None)
    assert t.openai.asks == [], "the router was asked about a translator phrase"
    assert t.child.all == [], "a coding agent was spawned"
    assert list(t.hub.history) == []
    assert {c["id"] for c in t.chats.listing()} <= before | {t.chat}
    assert _of(t.s, "opened") == []
    assert t.hub.settings.get("turn_mode") == "smart", "a mode phrase acted"
    # The wake phrase is stripped before translating (18.6.6 step 4).
    assert [o for o, _s, _t in _finals(t.fake)] == [
        "run the tests and fix them", "new conversation",
        "work in crawler", "remember that the key is blue",
        "switch to pause mode"]


@pytest.mark.asyncio
async def test_no_turn_runs_in_a_translator_chat_the_session_does_not_show(
        tmp_path, fake_openai):
    """finding 4: a translator turn needs `showing == chat`; one that
    arose otherwise is re-armed, never translated or answered."""
    t = await _setup(tmp_path, fake_openai)
    s2 = attach_session(t.hub, "other")
    s2.showing = t.chat
    turn = t.hub._begin_turn(s2)
    s2.showing = None                              # looked away
    await t.hub._on_final(s2, turn, Final(text=EN), "silence")
    await asyncio.sleep(0.05)
    assert t.fake.calls == [] and t.openai.asks == []
    assert s2.state == IDLE and s2.turn is None


# --------------------------------------------------------------------------- #
# AC-829: an abstained phrase goes the other way than the previous one
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_an_abstained_phrase_is_the_other_language(tmp_path,
                                                         fake_openai):
    """"ok" and "sim" sit below the 0.70 floor; each is taken as the other
    language than the phrase before -- "ok" after Portuguese is English
    though the detector leans Portuguese, "sim" after English is Portuguese
    though it leans English."""
    t = await _setup(tmp_path, fake_openai)
    assert translator.decide("ok", None, None).src == "pt"
    assert translator.decide("sim", None, None).src == "en"
    await _phrase(t, PT.split())
    await _phrase(t, ["ok"])
    await _phrase(t, ["sim"])
    assert _finals(t.fake) == [(PT, "pt", "en"), ("ok", "en", "pt"),
                               ("sim", "pt", "en")]


# --------------------------------------------------------------------------- #
# AC-830: the microphone re-arms after every ending
# --------------------------------------------------------------------------- #
async def _rearmed(t, s=None) -> None:
    s = s or t.s
    assert s.state == IDLE and s.turn is None, (s.state, s.turn)
    starts = len(_of(s, "capture_start"))
    t.hub.asr = FakeAsr(script=[])
    await _send(t.hub, s, type="translator_speech", chat=s.showing,
                score=0.9, ts_ms=0)
    assert len(_of(s, "capture_start")) == starts + 1, _sent(s)[-1:]
    await s.abandon()


@pytest.mark.asyncio
async def test_the_microphone_rearms_after_every_ending(tmp_path,
                                                        fake_openai):
    """Success, synthesis failure, engine failure and cancel, in turns 1..4
    of one session, each followed by a speech fire that starts a capture."""
    t = await _setup(tmp_path, fake_openai, translator_captions=False)
    await _phrase(t, EN.split())                               # success
    await _rearmed(t)

    t.hub.tts = DeadTts()                                      # synthesis
    await _phrase(t, PT.split())
    assert _of(t.s, "translator_failed")[-1]["stage"] == "speech"
    await _rearmed(t)
    t.hub.tts = QuietTts()

    # Every phrase below is new text: a repeated one is served from the
    # phrase cache and never reaches the engine.
    t.fake.fail_next = translator.TranslateError("engine down")  # engine
    await _phrase(t, "Thank you very much for your help today.".split())
    assert _of(t.s, "translator_failed")[-1]["stage"] == "engine"
    await _rearmed(t)

    t.fake.hold = asyncio.Event()                              # cancel
    prev = t.s.reply_task
    await _phrase(t, "Muito obrigado pela ajuda de hoje.".split(), wait=False)
    await until(lambda: t.s.state == THINKING and len(_finals(t.fake)) == 4,
                "the cancelled phrase is translating")
    await _send(t.hub, t.s, type="stop", chat=t.chat)
    await _over(t.s, prev)
    t.fake.hold = None
    await _rearmed(t)

    await _phrase(t, "I went to the market.".split())          # and again
    assert len(_of(t.s, "translation")) == 3
    await _rearmed(t)


# --------------------------------------------------------------------------- #
# AC-831: a side button forces the NEXT phrase only
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_a_side_button_forces_only_the_next_phrase(tmp_path,
                                                         fake_openai):
    t = await _setup(tmp_path, fake_openai)
    other = attach_session(t.hub, "tablet")
    await _send(t.hub, t.s, type="translator_side", chat=t.chat, lang="pt")
    assert _of(other, "translator_state")[-1] == {
        "type": "translator_state", "chat": t.chat, "next": "pt"}
    await _phrase(t, EN.split())
    assert _of(other, "translator_state")[-1]["next"] is None
    await _phrase(t, EN.split())
    assert _finals(t.fake) == [(EN, "pt", "en"), (EN, "en", "pt")]

    await _send(t.hub, t.s, type="translator_side", chat=t.chat, lang="fr")
    assert "lang" in _of(t.s, "error")[-1]["message"]


# --------------------------------------------------------------------------- #
# AC-832: redo
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_redo_retranslates_the_last_phrase_the_other_way(tmp_path,
                                                               fake_openai):
    t = await _setup(tmp_path, fake_openai)
    await _phrase(t, EN.split())
    last = _of(t.s, "translation")[-1]

    await _send(t.hub, t.s, type="translator_redo", chat=t.chat, msg="msg-x")
    assert "last translation" in _of(t.s, "error")[-1]["message"]
    assert len(_finals(t.fake)) == 1, "a wrong id was translated"

    t.fake.hold = asyncio.Event()
    prev = t.s.reply_task
    await _send(t.hub, t.s, type="translator_redo", chat=t.chat,
                msg=last["msg"])
    assert t.s.state == THINKING and t.s.reply_task is not prev
    t.fake.hold.set()
    await _over(t.s, prev)
    t.fake.hold = None
    redo = _of(t.s, "translation")[-1]
    assert _finals(t.fake)[-1] == (EN, "pt", "en")
    assert (redo["redoes"], redo["orig_msg"], redo["src"], redo["tgt"]) == (
        last["msg"], last["orig_msg"], "pt", "en")
    msgs = _record(t)
    assert [m["role"] for m in msgs] == ["user", "assistant", "assistant"]
    assert msgs[1]["content"] == last["text"], "the redo edited a message"
    assert msgs[2]["translation"]["redoes"] == last["msg"]
    await _rearmed(t)
    # The redo's source is now `previous`: "ok" abstains and goes the other
    # way than Portuguese.
    await _phrase(t, ["ok"])
    assert _finals(t.fake)[-1] == ("ok", "en", "pt")


# --------------------------------------------------------------------------- #
# AC-833: ending the session
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_the_exit_phrase_ends_the_session_with_or_without_the_wake(
        tmp_path, fake_openai):
    t = await _setup(tmp_path, fake_openai)
    seen = []
    watcher = attach_session(t.hub, "watcher")
    real_send = watcher.send

    async def send(**payload):
        if payload.get("type") == "translator_ended":
            seen.append(t.s.state)
        await real_send(**payload)

    watcher.send = send
    await _phrase(t, ["Hey", "Butler,", "parar", "tradu\u00e7\u00e3o."])
    assert _of(watcher, "translator_ended") == [
        {"type": "translator_ended", "chat": t.chat, "why": "spoken"}]
    assert seen == [IDLE], "the session ended before its turn re-armed"
    assert _finals(t.fake) == [] and _of(t.s, "translation") == []

    await _phrase(t, ["STOP", "translating!"])
    assert len(_of(watcher, "translator_ended")) == 2

    await _phrase(t, ["stop", "translating", "that"])
    await _phrase(t, ["hey", "butler", "good", "morning", "my", "friend"])
    assert [o for o, _s, _t in _finals(t.fake)] == [
        "stop translating that", "good morning my friend"]
    assert len(_of(watcher, "translator_ended")) == 2
    await _rearmed(t)


@pytest.mark.asyncio
async def test_the_close_button_ends_a_turn_in_flight_and_the_session(
        tmp_path, fake_openai):
    t = await _setup(tmp_path, fake_openai)
    t.fake.hold = asyncio.Event()
    prev = t.s.reply_task
    await _phrase(t, EN.split(), wait=False)
    await until(lambda: t.s.state == THINKING and _finals(t.fake),
                "translating")
    await _send(t.hub, t.s, type="translator_exit", chat=t.chat)
    await _over(t.s, prev)
    assert _of(t.s, "translator_ended")[-1]["why"] == "closed"
    assert _of(t.s, "translation") == []
    assert t.s.state == IDLE
    # Nothing in flight: it still ends (LookupError ignored).
    await _send(t.hub, t.s, type="translator_exit", chat=t.chat)
    assert len(_of(t.s, "translator_ended")) == 2


@pytest.mark.asyncio
async def test_a_new_wake_word_births_nothing_in_a_translator_chat(
        tmp_path, fake_openai):
    t = await _setup(tmp_path, fake_openai)
    t.hub.settings.set("wake_hey_butler", "new")
    before = len(t.chats.listing())
    held = set(t.chats._open)
    await _send(t.hub, t.s, type="wake_candidate", word="hey_butler",
                score=0.9, ts_ms=0)
    start = _of(t.s, "capture_start")[-1]
    assert start["chat"] == t.chat
    assert _of(t.s, "opened") == []
    assert len(t.chats.listing()) == before and set(t.chats._open) == held
    t.s.pipeline.feed(WORD_PCM * 2)
    t.hub.asr = FakeAsr(script=[])
    await t.s.abandon()


# --------------------------------------------------------------------------- #
# AC-835: typed text is translated and shown, not spoken
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_typed_text_is_translated_and_not_spoken(tmp_path, fake_openai):
    t = await _setup(tmp_path, fake_openai)
    await _send(t.hub, t.s, type="typed", text=PT)
    await until(lambda: _of(t.s, "translation"), "the typed pair")
    await _over(t.s, None)
    assert _finals(t.fake) == [(PT, "pt", "en")]
    assert _of(t.s, "speak_start") == [] and t.hub.tts.said == []
    assert [m["content"] for m in _record(t)][0] == PT
    assert t.s.state == IDLE


# --------------------------------------------------------------------------- #
# AC-837: an engine failure is said, in the speaker's language, and the
# session keeps listening
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_an_engine_failure_is_said_and_the_next_phrase_translates(
        tmp_path, fake_openai):
    t = await _setup(tmp_path, fake_openai, translator_captions=False)
    t.fake.fail_next = translator.TranslateError("the engine stopped")
    await _phrase(t, PT.split())
    failed = _of(t.s, "translator_failed")
    assert failed == [{"type": "translator_failed", "turn": failed[0]["turn"],
                       "chat": t.chat, "stage": "engine",
                       "message": FAILED_PT}]
    assert t.hub.tts.said == [FAILED_PT]
    assert _of(t.s, "speak_start")[-1]["lang"] == "pt-BR"
    assert len(_finals(t.fake)) == 1, "another engine was tried"
    assert _of(t.s, "translation") == [] and _record(t) == []
    await _phrase(t, PT.split())
    assert len(_of(t.s, "translation")) == 1


# --------------------------------------------------------------------------- #
# AC-838: the hub keeps one copy of a repeated answer
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_a_repeated_one_sentence_answer_keeps_one_copy(tmp_path,
                                                             fake_openai):
    t = await _setup(tmp_path, fake_openai, translator_captions=False)
    t.fake.table["Sim."] = "Yeah. Yeah. Yeah."
    await _phrase(t, ["Sim."])
    assert _of(t.s, "translation")[-1]["text"] == "Yeah."
    assert _record(t)[-1]["content"] == "Yeah."
    assert t.hub.tts.said == ["Yeah."]


# --------------------------------------------------------------------------- #
# AC-842, daemon half: device mode
# --------------------------------------------------------------------------- #
def test_the_shipped_device_timeouts():
    # Shortened by monkeypatch below; these are the shipped values.
    assert (translator_live.DEVICE_TRANSLATE_S,
            translator_live.DEVICE_CAPTION_S) == (10, 3)


def _final_requests(s) -> list[dict]:
    return [f for f in _of(s, "translate_request") if f["purpose"] == "final"]


async def _device_request(t, words) -> dict:
    prev, asked = t.s.reply_task, len(_final_requests(t.s))
    await _phrase(t, words, wait=False)
    await until(lambda: len(_final_requests(t.s)) > asked, "a final request")
    t.prev = prev
    return _final_requests(t.s)[-1]


@pytest.mark.asyncio
async def test_device_mode_asks_the_page_and_never_the_desk(tmp_path,
                                                            fake_openai,
                                                            monkeypatch):
    t = await _setup(tmp_path, fake_openai, translator_where="device",
                     translator_captions=False)
    req = await _device_request(t, PT.split())
    assert req["rid"].startswith("tr-") and (req["src"], req["tgt"],
                                             req["text"]) == ("pt", "en", PT)
    await _send(t.hub, t.s, type="translate_result", rid=req["rid"],
                text="  Good  morning<unk>, how are you today?")
    await _over(t.s, t.prev)
    assert _of(t.s, "translation")[-1]["text"] == \
        "Good morning , how are you today?"
    # A late answer to an ended rid is dropped: no frame at all.
    seen = len(t.s.ws.sent)
    await _send(t.hub, t.s, type="translate_result", rid=req["rid"], text="x")
    assert len(t.s.ws.sent) == seen
    # An rid nobody minted is an error frame.
    await _send(t.hub, t.s, type="translate_result", rid="tr-999", text="x")
    assert "tr-999" in _of(t.s, "error")[-1]["message"]

    # The page could not load the engine: said, and nothing on the desk.
    req = await _device_request(t, EN.split())
    await _send(t.hub, t.s, type="translate_result", rid=req["rid"],
                error="the engine did not load")
    await _over(t.s, t.prev)
    failed = _of(t.s, "translator_failed")[-1]
    assert (failed["stage"], failed["message"]) == (
        "device", hub_mod.Hub.TRANSLATE_FAILED)

    # No answer at all: a timeout is the same failure line.
    monkeypatch.setattr(translator_live, "DEVICE_TRANSLATE_S", 0.2)
    req = await _device_request(t, EN.split())
    await _over(t.s, t.prev)
    assert len(_of(t.s, "translator_failed")) == 2
    seen = len(t.s.ws.sent)
    await _send(t.hub, t.s, type="translate_result", rid=req["rid"], text="y")
    assert len(t.s.ws.sent) == seen, "a timed-out rid's late answer was framed"
    assert t.fake.calls == [], "device mode translated on the desk"
    await _rearmed(t)


# --------------------------------------------------------------------------- #
# AC-843, daemon half: the state table, the pause, the unpinned recognizer
# --------------------------------------------------------------------------- #
def _rejects(s) -> list[str]:
    return [f["reason"] for f in _of(s, "wake_reject")]


@pytest.mark.asyncio
async def test_each_speech_fire_answer_of_the_state_table(tmp_path,
                                                          fake_openai):
    t = await _setup(tmp_path, fake_openai)
    ordinary = (await t.hub.new_conversation(focus=False))["id"]
    fire = dict(type="translator_speech", score=0.9, ts_ms=0)
    # not_translator: an ordinary chat, a translator chat not shown, off.
    await _send(t.hub, t.s, **fire, chat=ordinary)
    other = await _translator_chat(t)
    await _send(t.hub, t.s, **fire, chat=other)
    t.hub.settings.set("translator_enabled", False)
    await _send(t.hub, t.s, **fire, chat=t.chat)
    t.hub.settings.set("translator_enabled", True)
    assert _rejects(t.s) == ["not_translator"] * 3
    assert _of(t.s, "capture_start") == [] and t.s.state == IDLE
    # busy: a capture is open.
    await _phrase(t, ["one"], finish=False)
    await _send(t.hub, t.s, **fire, chat=t.chat)
    assert _rejects(t.s)[-1] == "busy"
    await t.s.abandon()
    # speaking: the voice plays and talk-over is off.
    t.hub.tts = HeldTts()
    prev = t.s.reply_task
    await _phrase(t, EN.split(), wait=False)
    await until(lambda: t.s.state == SPEAKING, "speaking")
    await _send(t.hub, t.s, **fire, chat=t.chat)
    assert _rejects(t.s)[-1] == "speaking" and t.s.state == SPEAKING
    t.hub.tts.gate.set()
    await _over(t.s, prev)


@pytest.mark.asyncio
async def test_the_pause_setting_reaches_the_policy(tmp_path, fake_openai):
    t = await _setup(tmp_path, fake_openai)

    async def endpointer(_pcm):
        return 0.0

    t.hub.endpointer = endpointer
    for pause, numbers in endpointing.TRANSLATOR_PAUSE.items():
        t.hub.settings.set("translator_pause", pause)
        await _phrase(t, ["one"], finish=False)
        policy = t.s.pipeline.policy
        assert isinstance(policy, endpointing.TranslatorTurnEnd), policy
        assert (policy.first_check_ms, policy.threshold, policy.recheck_ms,
                policy.max_wait_ms) == numbers
        await t.s.abandon()
    assert endpointing.TRANSLATOR_PAUSE == {
        "quick": (200, 0.50, 350, 1200), "balanced": (300, 0.60, 450, 2000),
        "patient": (500, 0.70, 600, 3000)}
    t.hub.endpointer = None
    for pause, silence in (("quick", 400), ("balanced", 600),
                           ("patient", 900)):
        t.hub.settings.set("translator_pause", pause)
        await _phrase(t, ["one"], finish=False)
        policy = t.s.pipeline.policy
        assert isinstance(policy, endpointing.SilenceEnd)
        assert policy.silence_ms == silence
        await t.s.abandon()


def test_the_translator_policy_scores_only_300_ms_of_the_silence():
    async def endpointer(_pcm):
        return 0.0

    policy = endpointing.translator_policy("balanced", endpointer)
    pcm = bytes(range(256)) * 400                  # 102400 bytes
    st = endpointing.TurnState(silence_ms=1000.4, speech_ms=2000,
                               elapsed_ms=3000, voiced=True, transcript="",
                               utterance=pcm)
    cut = int((1000.4 - endpointing.SMART_TAIL_MS) * endpointing.BYTES_PER_MS)
    cut -= cut % 2
    assert policy.window(st) == pcm[:len(pcm) - cut]
    st.silence_ms = 250
    assert policy.window(st) == pcm


@pytest.mark.asyncio
async def test_a_translator_turn_runs_the_recognizer_unpinned(tmp_path,
                                                              fake_openai):
    t = await _setup(tmp_path, fake_openai, language="en-US")
    await _phrase(t, EN.split())
    assert _of(t.s, "final")[-1]["lang"] is None
    # The control: an ordinary capture on this hub is pinned.
    await _send(t.hub, t.s, type="showing", chat=None)
    t.hub.asr = FakeAsr(script=[])
    await t.hub._start_capture(t.s)
    await _send(t.hub, t.s, type="capture_end_hint")
    await until(lambda: len(_of(t.s, "final")) == 2, "the ordinary final")
    assert _of(t.s, "final")[-1]["lang"] == "en-US"


# --------------------------------------------------------------------------- #
# AC-844: the join window, on the pipeline's clock
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_a_phrase_resumed_inside_the_window_is_joined(tmp_path,
                                                            fake_openai):
    t = await _setup(tmp_path, fake_openai, translator_captions=False)
    fire = dict(type="translator_speech", chat=t.chat, score=0.9, ts_ms=0)
    # Inside the window while TRANSLATING: joined.
    t.fake.hold = asyncio.Event()
    await _phrase(t, ["Eu", "fui", "ao"], advance=0, wait=False)
    await until(lambda: t.s.state == THINKING and _finals(t.fake),
                "the first half is translating")
    t.clock.t += 1.4
    prev = t.s.reply_task
    t.fake.hold = None                   # the joined phrase is not held
    await _phrase(t, ["mercado", "comprar", "frutas."])
    await _over(t.s, prev)
    assert [p["original"] for p in _of(t.s, "translation")] == [
        "Eu fui ao mercado comprar frutas."]
    assert len(_record(t)) == 2

    # Inside the window while in the GRACE (translated, not yet recorded).
    prev = t.s.reply_task
    await _phrase(t, ["I", "went", "to"], advance=0, wait=False)
    await until(lambda: t.s.state == THINKING
                and _finals(t.fake)[-1][0] == "I went to", "in the grace")
    await asyncio.sleep(0.05)
    assert len(_of(t.s, "translation")) == 1, "recorded inside the grace"
    t.clock.t += 0.2
    await _phrase(t, ["the", "market."])
    await _over(t.s, prev)
    assert _of(t.s, "translation")[-1]["original"] == "I went to the market."

    # Outside the window: busy, and the first phrase is its own.
    t.fake.hold = asyncio.Event()
    prev = t.s.reply_task
    await _phrase(t, ["Thank", "you", "very", "much."], advance=0, wait=False)
    await until(lambda: t.s.state == THINKING
                and _finals(t.fake)[-1][0] == "Thank you very much.",
                "translating")
    t.clock.t += 1.6
    await _send(t.hub, t.s, **fire)
    assert _rejects(t.s) == ["busy"]
    t.fake.hold.set()
    t.fake.hold = None
    await _over(t.s, prev)
    assert _of(t.s, "translation")[-1]["original"] == "Thank you very much."

    # After the record (the voice is starting): never a join.
    t.hub.tts = HeldTts()
    prev = t.s.reply_task
    await _phrase(t, ["Muito", "obrigado."], advance=0.6, wait=False)
    await until(lambda: t.s.state == SPEAKING, "speaking")
    await _send(t.hub, t.s, **fire)
    assert _rejects(t.s)[-1] == "speaking"
    t.hub.tts.gate.set()
    await _over(t.s, prev)
    assert len(_of(t.s, "translation")) == 4


@pytest.mark.asyncio
async def test_a_join_in_two_languages_is_two_phrases(tmp_path, fake_openai):
    """section 15: the other person answered inside the window."""
    t = await _setup(tmp_path, fake_openai, translator_captions=False)
    t.fake.hold = asyncio.Event()
    first = "Eu fui ao mercado comprar frutas."
    await _phrase(t, first.split(), advance=0, wait=False)
    await until(lambda: t.s.state == THINKING and _finals(t.fake),
                "translating")
    t.clock.t += 0.7
    prev = t.s.reply_task
    t.fake.hold = None
    await _phrase(t, "Thank you very much for your help today.".split())
    await _over(t.s, prev)
    pairs = _of(t.s, "translation")
    assert [(p["original"], p["src"], p["tgt"]) for p in pairs] == [
        (first, "pt", "en"),
        ("Thank you very much for your help today.", "en", "pt")]
    assert [m["role"] for m in _record(t)] == ["user", "assistant"] * 2


# --------------------------------------------------------------------------- #
# AC-845: talk-over
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_talk_over_ends_only_this_sessions_voice(tmp_path, fake_openai):
    t = await _setup(tmp_path, fake_openai, translator_talk_over=True,
                     translator_captions=False)
    t.hub.tts = HeldTts()
    s2 = attach_session(t.hub, "desk")
    await _send(t.hub, s2, type="showing", chat=await _translator_chat(t))
    prev2 = s2.reply_task
    await _phrase(t, PT.split(), s=s2, wait=False)
    await until(lambda: s2.state == SPEAKING, "the other device speaks")
    turn2 = s2.turn
    await _phrase(t, EN.split(), wait=False)
    await until(lambda: t.s.state == SPEAKING, "this device speaks")
    mine = t.s.turn
    starts = len(_of(t.s, "capture_start"))
    t.hub.asr = FakeAsr(script=["sim"])
    await _send(t.hub, t.s, type="translator_speech", chat=t.chat, score=0.9,
                ts_ms=0)
    assert len(_of(t.s, "capture_start")) == starts + 1
    assert t.s.state == CAPTURING and t.s.turn != mine
    assert (s2.state, s2.turn) == (SPEAKING, turn2), "the other turn was cut"
    assert t.hub.tts.aborted == [mine]
    # Never a join: the new phrase is translated alone.
    t.s.pipeline.feed(WORD_PCM)
    t.clock.t += 10
    prev = t.s.reply_task
    t.hub.tts.gate.set()
    await _send(t.hub, t.s, type="capture_end_hint")
    await _over(t.s, prev)
    await _over(s2, prev2)
    assert _finals(t.fake)[-1][0] == "sim"


# --------------------------------------------------------------------------- #
# finding 4 and 19: navigation, opening, announcements
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_going_to_a_project_skips_its_translator_chats(tmp_path,
                                                             fake_openai):
    t = await _setup(tmp_path, fake_openai)
    ordinary = (await t.hub.new_conversation())["id"]
    t.chats.append(ordinary, "user", "an ordinary question")
    await _phrase(t, EN.split())          # the translator chat is now newest
    assert t.chats.listing()[0]["id"] == t.chat
    assert await t.hub.go_to_project(t.dirs["butler"]) == ordinary


@pytest.mark.asyncio
async def test_opening_a_translator_chat_does_not_make_it_current(
        tmp_path, fake_openai):
    t = await _setup(tmp_path, fake_openai)
    current = t.hub.current_chat_id()
    t.hub.history.append({"role": "user", "content": "kept"})
    opened = t.hub.open_conversation(t.chat)
    assert opened is not None and opened["id"] == t.chat
    assert t.hub.current_chat_id() == current != t.chat
    assert list(t.hub.history), "opening a translator chat cleared history"


@pytest.mark.asyncio
async def test_announce_waits_while_the_desk_shows_a_translator_chat(
        tmp_path, fake_openai, monkeypatch):
    assert hub_mod.ANNOUNCE_WAIT_S == 120.0      # the shipped wait
    t = await _setup(tmp_path, fake_openai)
    desk = attach_session(t.hub, "desk")
    desk.listener = hub_mod.LOCAL
    desk.caps = {"wake": True, "tts": True}
    await _send(t.hub, desk, type="showing", chat=t.chat)
    monkeypatch.setattr(hub_mod, "ANNOUNCE_WAIT_S", 0.3)
    outcome = await t.hub.announce("Your run finished.")
    assert outcome.startswith("dropped"), outcome
    assert t.hub.tts.said == []
    await _send(t.hub, desk, type="showing", chat=None)
    assert await t.hub.announce("Your run finished.") == "said"


# --------------------------------------------------------------------------- #
# Review findings on the turn path (2026-11-24)
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["speech", "redo"])
async def test_a_turn_in_another_chat_on_this_device_is_not_the_translators(
        tmp_path, fake_openai, how):
    """review finding 2: `s.state` is this device's front door in ANY chat.
    With a coding turn speaking in chat A while the device shows the
    translator chat, a speech fire starts a translator capture (as from
    IDLE), and a redo abandons nothing in A."""
    t = await _setup(tmp_path, fake_openai, translator_captions=False)
    await _phrase(t, EN.split())
    last = _of(t.s, "translation")[-1]
    ordinary = (await t.hub.new_conversation(focus=False))["id"]
    t.hub.tts = HeldTts()
    await _send(t.hub, t.s, type="showing", chat=ordinary)
    await _send(t.hub, t.s, type="typed", text="what is on the list today")
    await until(lambda: t.s.state == SPEAKING, "the coding turn speaks in A")
    coding = t.s.turn
    assert t.s.chat_by_turn[coding] == ordinary
    await _send(t.hub, t.s, type="showing", chat=t.chat)
    if how == "speech":
        starts = len(_of(t.s, "capture_start"))
        t.hub.asr = FakeAsr(script=[])
        await _send(t.hub, t.s, type="translator_speech", chat=t.chat,
                    score=0.9, ts_ms=0)
        assert _rejects(t.s) == [], "a turn in chat A was read as this chat's"
        assert len(_of(t.s, "capture_start")) == starts + 1
        assert t.s.state == CAPTURING
        assert t.s.chat_by_turn[t.s.turn] == t.chat
    else:
        await _send(t.hub, t.s, type="translator_redo", chat=t.chat,
                    msg=last["msg"])
        assert t.s.chat_by_turn[t.s.turn] == t.chat
    assert coding not in t.hub.tts.aborted, "chat A's voice was cut"
    assert t.s.turn_by_chat.get(ordinary) == coding, "chat A's turn was ended"
    if how == "speech":
        await t.s.abandon()
    t.hub.tts.gate.set()
    await until(lambda: not t.hub._turn_in_flight(ordinary)
                and t.s.state == IDLE, "both turns ended")
    if how == "redo":
        assert _of(t.s, "translation")[-1]["redoes"] == last["msg"]


@pytest.mark.asyncio
async def test_an_unexpected_failure_is_said_and_the_microphone_rearms(
        tmp_path, fake_openai, monkeypatch):
    """review finding 3: a record write that raises OSError is not a
    TranslateError, and it still ends the turn loudly (D-1, AC-837)."""
    t = await _setup(tmp_path, fake_openai, translator_captions=False)
    brain = t.hub.session_brain()
    real = brain.record_translation

    def refuse(*_a, **_k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(brain, "record_translation", refuse)
    await _phrase(t, PT.split())
    assert [f["message"] for f in _of(t.s, "translator_failed")] == [
        FAILED_PT]
    assert t.hub.tts.said == [FAILED_PT]
    await _rearmed(t)
    monkeypatch.setattr(brain, "record_translation", real)
    await _phrase(t, PT.split())
    assert len(_of(t.s, "translation")) == 1


@pytest.mark.asyncio
async def test_boot_warms_the_translators_language_detector(tmp_path,
                                                            monkeypatch):
    """review finding 4: `translator.decide` asks `dialogue._identifier(
    translator.LANGS)`; boot loads that exact one (D-10), whatever languages
    the speech engine has."""
    from conftest import make_hub
    from daemon import butlerd, dialogue
    monkeypatch.setattr(dialogue, "_IDENTIFIERS", {})
    monkeypatch.setattr(butlerd.ports, "voice_languages",
                        lambda _info: ["en", "es"])
    await butlerd.warmup(make_hub(tmp_path))
    assert translator.LANGS in dialogue._IDENTIFIERS, (
        f"boot warmed {sorted(dialogue._IDENTIFIERS)}, not the translator's")
    warmed = dict(dialogue._IDENTIFIERS)
    translator.decide(EN, None, None)
    assert dialogue._IDENTIFIERS == warmed, "decide loaded a model on a turn"


@pytest.mark.asyncio
async def test_a_translator_phrase_does_not_move_the_phone_chat(tmp_path,
                                                                fake_openai):
    """review finding 5: `phone_chat: current` answers in the chat the owner
    last spoke in; a translator phrase is not the owner talking to Butler."""
    from daemon import whatsapp as wa_mod
    from test_whatsapp_guests import GuestWa
    t = await _setup(tmp_path, fake_openai, translator_captions=False,
                     phone_chat="current")
    crawler = next(r for r in t.hub.shortcuts.all()
                   if r.path == t.dirs["crawler"])
    mine = (await t.hub.new_conversation(crawler.id, focus=False))["id"]
    t.chats.append(mine, "user", "the owner's own question")
    t.hub.last_owner_chat = mine
    inbound = wa_mod.Inbound(t.hub, GuestWa(),
                             queue_folder=tmp_path / "phone")
    # Typed first: the first turn of this chat, before any speech fire.
    await _send(t.hub, t.s, type="typed", text=PT)
    await until(lambda: _of(t.s, "translation") and t.s.state == IDLE,
                "the typed pair")
    assert await inbound._target() == mine, "a typed phrase moved it"
    await _phrase(t, EN.split())
    assert await inbound._target() == mine, "a spoken phrase moved it"


@pytest.mark.asyncio
async def test_no_caption_follows_the_translation(tmp_path, fake_openai):
    """review finding 6: a caption request still in flight at the final is
    closed when the translator turn starts, so no `translator_caption` for
    that capture comes after its `translation` frame."""
    t = await _setup(tmp_path, fake_openai)
    fake, gate = FakeTranslate(), asyncio.Event()

    async def held(text, src, tgt, *, caption=False):
        if caption:
            await gate.wait()
        return await fake(text, src, tgt, caption=caption)
    t.hub.translate = held
    t.hub.tts = HeldTts()
    turn = await _phrase(t, EN.split(), finish=False)
    await until(lambda: t.s.captions.get(turn) is not None
                and t.s.captions[turn]._tasks, "a caption is in flight")
    t.clock.t += 10
    await _send(t.hub, t.s, type="capture_end_hint")
    await until(lambda: _of(t.s, "translation"), "the translation")
    gate.set()
    await asyncio.sleep(0.1)
    kinds = [m["type"] for m in _sent(t.s) if m.get("turn") == turn]
    after = kinds[kinds.index("translation") + 1:]
    assert "translator_caption" not in after, after
    t.hub.tts.gate.set()
    await until(lambda: t.s.state == IDLE, "the turn ended")


class _HeldTexts(FakeTranslate):
    """Holds each request whose text has a gate until that gate is set."""

    def __init__(self):
        super().__init__()
        self.gates: dict[str, asyncio.Event] = {}

    async def __call__(self, text, src, tgt, *, caption=False):
        if text in self.gates:
            await self.gates[text].wait()
        return await super().__call__(text, src, tgt, caption=caption)


@pytest.mark.asyncio
async def test_two_devices_on_one_translator_chat_keep_their_own_phrases(
        tmp_path, fake_openai):
    """review finding 7: one device's phrase ending neither clears the other
    device's join window nor takes its joined prefix."""
    t = await _setup(tmp_path, fake_openai, translator_captions=False,
                     translator_pause="quick")
    t.fake = t.hub.translate = _HeldTexts()
    s2 = attach_session(t.hub, "tablet")
    await _send(t.hub, s2, type="showing", chat=t.chat)
    mine, theirs = "I went to", "Eu fui ao"
    t.fake.gates = {mine: asyncio.Event(), theirs: asyncio.Event()}
    prev = t.s.reply_task
    await _phrase(t, mine.split(), advance=0.1, wait=False)
    await until(lambda: t.s.state == THINKING, "this device translates")
    await _phrase(t, theirs.split(), s=s2, advance=0.1, wait=False)
    await until(lambda: s2.state == THINKING, "the other device translates")
    t.clock.t += 0.6                 # past the grace, inside s2's window
    t.fake.gates[mine].set()
    await _over(t.s, prev)
    assert [p["original"] for p in _of(t.s, "translation")] == [mine]
    # s2 resumes 0.7 s after its last voice: still joined.
    await _phrase(t, ["mercado", "frutas."], s=s2, finish=False)
    # This device's next phrase is its own, without s2's prefix.
    await _phrase(t, ["Thank", "you."])
    assert _of(t.s, "translation")[-1]["original"] == "Thank you."
    t.clock.t += 10
    await _send(t.hub, s2, type="capture_end_hint")
    await until(lambda: _of(s2, "translation"), "the joined phrase")
    await _over(s2, None)
    assert [p["original"] for p in _of(s2, "translation")] == [
        "Eu fui ao mercado frutas."]


@pytest.mark.asyncio
async def test_opening_a_translator_chat_holds_it_without_moving_current(
        tmp_path, fake_openai):
    """review finding 8: an unheld translator chat (after a restart) is
    opened with `ChatStore.open(focus=False)`: held, so a phrase appends to
    the held record, and the pointer and `hub.history` stay."""
    t = await _setup(tmp_path, fake_openai)
    await _phrase(t, EN.split())
    del t.chats._open[t.chat]                 # as after a restart
    current = t.hub.current_chat_id()
    t.hub.history.append({"role": "user", "content": "kept"})
    opened = t.hub.open_conversation(t.chat)
    assert opened is not None and opened["id"] == t.chat
    assert len(opened["messages"]) == 2
    assert t.chat in t.chats._open, "the translator chat was not held"
    assert t.hub.current_chat_id() == current != t.chat
    assert list(t.hub.history), "opening a translator chat cleared history"


@pytest.mark.asyncio
async def test_opening_an_ordinary_chat_scans_the_records_once(
        tmp_path, fake_openai, monkeypatch):
    """review finding 8: telling a translator chat from an ordinary one
    costs no second walk of the records."""
    t = await _setup(tmp_path, fake_openai)
    other = (await t.hub.new_conversation(focus=False))["id"]
    t.chats.append(other, "user", "an ordinary question")
    del t.chats._open[other]
    walks = []
    real = t.chats._records

    def counted():
        walks.append(1)
        return real()
    monkeypatch.setattr(t.chats, "_records", counted)
    assert t.hub.open_conversation(other)["id"] == other
    assert t.hub.current_chat_id() == other
    assert len(walks) == 1, f"{len(walks)} walks of the records"


@pytest.mark.asyncio
async def test_a_failed_chat_lookup_rejects_and_rearms_loudly(tmp_path,
                                                              fake_openai):
    """review finding 9: `_translator_for` raising in `_start_capture` or
    `_on_final` refuses or re-arms with an `error` frame, never a hang."""
    t = await _setup(tmp_path, fake_openai)

    async def broken(_chat):
        raise OSError(5, "the records folder is unreadable")
    real = t.hub._translator_for
    t.hub._translator_for = broken
    await t.hub._start_capture(t.s)
    assert t.s.state == IDLE and t.s.turn is None
    assert "unreadable" in _of(t.s, "error")[-1]["message"]
    assert _of(t.s, "wake_reject"), "the page was never told to re-arm"
    t.hub._translator_for = real
    turn = await _phrase(t, EN.split(), finish=False)
    t.hub._translator_for = broken
    errors = len(_of(t.s, "error"))
    t.clock.t += 10
    await _send(t.hub, t.s, type="capture_end_hint")
    await until(lambda: t.s.state == IDLE and t.s.turn is None,
                "the turn re-armed")
    assert len(_of(t.s, "error")) == errors + 1
    assert _of(t.s, "error")[-1]["turn"] == turn
