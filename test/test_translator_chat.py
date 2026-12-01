"""The translator chat's record half (docs/live-translator.md 18.6.3).

The S-shim: the origin mark (`TRANSLATOR_ORIGIN`, `is_translator_chat`),
`ChatStore.open(focus=False)` (a translator chat never becomes current,
finding 4), the one message-level key `translation` (`append`), the two
reads the turn path needs (`origin_of`, `last_translation`), the one origin
key written after birth (`set_translator_memory`) and the `_HarnessSessions`
pass-throughs the hub reaches them by. AC-834's listed and searchable half
is here too, and Lane S's daemon half: the birth `kind` on
`POST /api/session/new` (409 only on a STATIC problem, finding 1; born with
`focus=False`, finding 4), a restart never attaching to a translator chat,
no automatic title, the phone skip (AC-828), the two-level memory filter
(index-time kind, search-time live setting) and its per-chat opt-in route
(owner-only), the model route's closed table, and the engine wiring in
`build_hub`, the startup path and `_restart_cleanup`.
`test/test_chats.py` is unchanged.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from daemon import chats  # noqa: E402
from daemon.chats import (TRANSLATOR_ORIGIN, ChatStore,  # noqa: E402
                          is_translator_chat)
from test_chats import _brain  # noqa: E402

ORIGIN = {"kind": "translator", "pair": ["en", "pt"]}
# Every top-level field the record contract allows (daemon/AGENTS.md "The
# conversation record"): a translator chat adds none.
RECORD_FIELDS = {"id", "createdAt", "updatedAt", "harness", "model",
                 "sessionRef", "messages", "parentChatId", "parentMessageId",
                 "project", "sessionGen", "origin", "seenAt", "autoTitle"}
PLAIN_MESSAGE = {"id", "role", "content", "timestamp"}


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    """Strictly increasing record stamps, so which record is newest (what a
    fresh store attaches to) never rests on two writes landing in different
    milliseconds."""
    ticks = iter(range(1_000_000, 10_000_000))
    monkeypatch.setattr(chats, "_now_ms", lambda: next(ticks))


def _store(tmp_path) -> ChatStore:
    return ChatStore(tmp_path / "chats")


def _translator(store: ChatStore) -> str:
    """A translator chat born the way the route births one: focus=False, in
    a named project, with the origin stamped."""
    return store.rotate(project="C:/work", focus=False,
                        origin=dict(ORIGIN))["id"]


def _on_disk(store: ChatStore, cid: str) -> dict:
    return json.loads((store.root / f"{cid}.json").read_text("utf-8"))


# --------------------------------------------------------------------------- #
# The origin mark
# --------------------------------------------------------------------------- #
def test_the_origin_kind_is_translator():
    assert TRANSLATOR_ORIGIN == "translator"


@pytest.mark.parametrize("row,expected", [
    ({"origin": {"kind": "translator", "pair": ["en", "pt"]}}, True),
    ({"origin": {"kind": "translator"}}, True),
    ({"origin": {"kind": chats.GUEST_ORIGIN}}, False),
    ({"origin": {"kind": "automation", "title": "x"}}, False),
    ({"origin": None}, False),
    ({"origin": "translator"}, False),
    ({}, False),
])
def test_is_translator_chat(row, expected):
    """The `is_guest_chat` shape: a record, a listing row or a transcript."""
    assert is_translator_chat(row) is expected


def test_a_guest_chat_is_not_a_translator_chat_and_back():
    assert not chats.is_guest_chat({"origin": dict(ORIGIN)})


# --------------------------------------------------------------------------- #
# open(focus=False): never current (finding 4)
# --------------------------------------------------------------------------- #
def test_open_without_focus_holds_the_chat_and_leaves_the_pointer(tmp_path):
    store = _store(tmp_path)
    current = store.current()["id"]
    cid = _translator(store)
    store.append(cid, "user", "bom dia")
    assert store.current()["id"] == current
    store.append(current, "user", "the owner's chat, newer")

    # A fresh store (a restart) holds only what it attached to.
    again = ChatStore(tmp_path / "chats")
    assert again.current()["id"] == current
    assert not again.is_open(cid)
    held = again.open(cid, focus=False)
    assert held is not None and held["id"] == cid
    assert again.is_open(cid)
    assert again.current()["id"] == current
    # The held dict wins and is the same one on a second open.
    assert again.open(cid, focus=False) is held
    assert again.current()["id"] == current


def test_open_with_focus_still_moves_the_pointer(tmp_path):
    """The default is unchanged: `POST /api/session/open` keeps its shape."""
    store = _store(tmp_path)
    store.append(store.current()["id"], "user", "first")
    first = store.current()["id"]
    store.rotate()
    store.append(store.current()["id"], "user", "second")
    assert store.current()["id"] != first
    assert store.open(first)["id"] == first
    assert store.current()["id"] == first


def test_open_without_focus_of_an_unknown_id_is_none(tmp_path):
    store = _store(tmp_path)
    current = store.current()["id"]
    assert store.open("chat-nope", focus=False) is None
    assert store.current()["id"] == current


# --------------------------------------------------------------------------- #
# The record: one message-level key, written only when given
# --------------------------------------------------------------------------- #
def test_append_answers_the_minted_message_id(tmp_path):
    store = _store(tmp_path)
    cid = store.current()["id"]
    mid = store.append(cid, "user", "hello")
    assert mid and mid.startswith("msg-")
    assert store.find(cid)["messages"][-1]["id"] == mid


def test_append_to_an_unknown_chat_answers_empty(tmp_path, capsys):
    store = _store(tmp_path)
    assert store.append("chat-nope", "user", "hello") == ""
    assert "dropped" in capsys.readouterr().out


def test_the_translation_key_is_written_only_when_given(tmp_path):
    store = _store(tmp_path)
    cid = _translator(store)
    orig = store.append(cid, "user", "Good morning")
    mid = store.append(cid, "assistant", "Bom dia",
                       translation={"src": "en", "tgt": "pt", "of": orig})
    plain = store.append(cid, "assistant", "a note of Butler's own")
    msgs = {m["id"]: m for m in _on_disk(store, cid)["messages"]}
    assert set(msgs[orig]) == PLAIN_MESSAGE
    assert set(msgs[plain]) == PLAIN_MESSAGE
    assert set(msgs[mid]) == PLAIN_MESSAGE | {"translation"}
    assert msgs[mid]["translation"] == {"src": "en", "tgt": "pt", "of": orig}
    assert msgs[orig]["role"] == "user"
    assert msgs[mid]["role"] == "assistant"


def test_a_translator_record_adds_no_record_field(tmp_path):
    """daemon/AGENTS.md: no new RECORD field; the mark is `origin`."""
    store = _store(tmp_path)
    cid = _translator(store)
    orig = store.append(cid, "user", "Good morning")
    store.append(cid, "assistant", "Bom dia",
                 translation={"src": "en", "tgt": "pt", "of": orig})
    record = _on_disk(store, cid)
    assert set(record) <= RECORD_FIELDS, set(record) - RECORD_FIELDS
    assert record["origin"] == ORIGIN
    assert record["project"] == "C:/work"
    assert "title" not in record and "autoTitle" not in record


def test_the_translation_dict_is_copied_not_shared(tmp_path):
    store = _store(tmp_path)
    cid = _translator(store)
    orig = store.append(cid, "user", "Good morning")
    given = {"src": "en", "tgt": "pt", "of": orig}
    store.append(cid, "assistant", "Bom dia", translation=given)
    given["tgt"] = "xx"
    assert _on_disk(store, cid)["messages"][-1]["translation"]["tgt"] == "pt"


# --------------------------------------------------------------------------- #
# origin_of and last_translation
# --------------------------------------------------------------------------- #
def test_origin_of_reads_the_held_dict_then_the_record(tmp_path):
    store = _store(tmp_path)
    cid = _translator(store)
    assert store.origin_of(cid) == ORIGIN           # held, nothing on disk
    store.append(cid, "user", "bom dia")
    store.append(store.current()["id"], "user", "the owner's, newer")
    again = ChatStore(tmp_path / "chats")
    assert not again.is_open(cid)
    assert again.origin_of(cid) == ORIGIN           # found by id on disk
    plain = again.rotate()["id"]
    assert again.origin_of(plain) is None
    assert again.origin_of("chat-nope") is None
    assert again.origin_of("..\\..\\secret") is None


def test_origin_of_does_not_hold_or_move_anything(tmp_path):
    store = _store(tmp_path)
    store.append(store.current()["id"], "user", "the owner's chat")
    cid = _translator(store)
    store.append(cid, "user", "bom dia")
    store.append(store.current()["id"], "user", "the owner's, newer")
    again = ChatStore(tmp_path / "chats")
    current = again.current()["id"]
    assert current != cid
    assert again.origin_of(cid) == ORIGIN
    assert not again.is_open(cid)
    assert again.current()["id"] == current


def test_last_translation_is_none_before_any(tmp_path):
    store = _store(tmp_path)
    cid = _translator(store)
    assert store.last_translation(cid) is None
    store.append(cid, "user", "bom dia")
    store.append(cid, "assistant", "not a translation")
    assert store.last_translation(cid) is None
    assert store.last_translation("chat-nope") is None


def test_last_translation_is_the_newest_with_its_original(tmp_path):
    store = _store(tmp_path)
    cid = _translator(store)
    o1 = store.append(cid, "user", "Good morning")
    store.append(cid, "assistant", "Bom dia",
                 translation={"src": "en", "tgt": "pt", "of": o1})
    o2 = store.append(cid, "user", "Tudo bem?")
    t2 = store.append(cid, "assistant", "All good?",
                      translation={"src": "pt", "tgt": "en", "of": o2})
    store.append(cid, "assistant", "a later note, not a translation")
    assert store.last_translation(cid) == {
        "msg": t2, "of": o2, "original": "Tudo bem?", "text": "All good?",
        "src": "pt", "tgt": "en"}


def test_a_redo_is_the_last_translation_once_appended(tmp_path):
    """A redo APPENDS (never edits) and names what it redoes; the original
    is unchanged and still the one it is `of`."""
    store = _store(tmp_path)
    cid = _translator(store)
    o1 = store.append(cid, "user", "Sim")
    t1 = store.append(cid, "assistant", "Yes",
                      translation={"src": "pt", "tgt": "en", "of": o1})
    t2 = store.append(cid, "assistant", "Sim",
                      translation={"src": "en", "tgt": "pt", "of": o1,
                                   "redoes": t1})
    assert store.last_translation(cid) == {
        "msg": t2, "of": o1, "original": "Sim", "text": "Sim",
        "src": "en", "tgt": "pt"}
    msgs = _on_disk(store, cid)["messages"]
    assert [m["id"] for m in msgs] == [o1, t1, t2]
    assert msgs[1]["content"] == "Yes"


def test_last_translation_reads_a_record_on_disk(tmp_path):
    store = _store(tmp_path)
    cid = _translator(store)
    o1 = store.append(cid, "user", "Good morning")
    t1 = store.append(cid, "assistant", "Bom dia",
                      translation={"src": "en", "tgt": "pt", "of": o1})
    again = ChatStore(tmp_path / "chats")
    assert again.last_translation(cid)["msg"] == t1


# --------------------------------------------------------------------------- #
# The one origin key written after birth (R6, AC-834)
# --------------------------------------------------------------------------- #
def test_set_translator_memory_writes_origin_memory_only(tmp_path):
    store = _store(tmp_path)
    cid = _translator(store)
    store.append(cid, "user", "bom dia")
    before = _on_disk(store, cid)
    answer = store.set_translator_memory(cid, True)
    after = _on_disk(store, cid)
    assert answer == {"id": cid, "origin": {**ORIGIN, "memory": True}}
    assert after["origin"] == {**ORIGIN, "memory": True}
    # Nothing else moved, `updatedAt` included (the set_auto_title rule).
    assert {k: v for k, v in after.items() if k != "origin"} == \
        {k: v for k, v in before.items() if k != "origin"}
    assert store.set_translator_memory(cid, False)["origin"]["memory"] is False
    assert _on_disk(store, cid)["origin"]["memory"] is False


def test_set_translator_memory_reaches_an_unheld_record(tmp_path):
    store = _store(tmp_path)
    cid = _translator(store)
    store.append(cid, "user", "bom dia")
    again = ChatStore(tmp_path / "chats")
    again.open(again.rotate()["id"])
    assert again.set_translator_memory(cid, True)["origin"]["memory"] is True
    assert _on_disk(again, cid)["origin"]["memory"] is True


def test_set_translator_memory_refuses_what_it_should(tmp_path):
    store = _store(tmp_path)
    cid = _translator(store)
    store.append(cid, "user", "bom dia")
    plain = store.current()["id"]
    store.append(plain, "user", "an ordinary chat")
    before = _on_disk(store, plain)
    assert store.set_translator_memory("chat-nope", True) is None
    with pytest.raises(ValueError):
        store.set_translator_memory(plain, True)
    assert _on_disk(store, plain) == before
    for bad in (1, "true", None):
        with pytest.raises(ValueError):
            store.set_translator_memory(cid, bad)
    assert "memory" not in _on_disk(store, cid)["origin"]


# --------------------------------------------------------------------------- #
# Listed, searchable, titled by the first user line (AC-834)
# --------------------------------------------------------------------------- #
def test_a_translator_chat_is_listed_and_searchable(tmp_path):
    store = _store(tmp_path)
    store.append(store.current()["id"], "user", "an ordinary chat")
    cid = _translator(store)
    orig = store.append(cid, "user", "Where is the station")
    store.append(cid, "assistant", "Onde fica a estacao",
                 translation={"src": "en", "tgt": "pt", "of": orig})
    rows = {r["id"]: r for r in store.listing()}
    assert cid in rows
    assert is_translator_chat(rows[cid])
    assert rows[cid]["title"] == "Where is the station"
    hits = store.search("estacao")
    assert [r["id"] for r in hits] == [cid]
    assert hits[0]["snippet"]


# --------------------------------------------------------------------------- #
# The _HarnessSessions pass-throughs (the record_note precedent)
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_record_translation_writes_the_pair(tmp_path, fake_openai):
    brain, agents, store = _brain(tmp_path, fake_openai)
    current = store.current()["id"]
    cid = await brain.new_conversation(focus=False,
                                       origin=dict(ORIGIN))
    assert store.current()["id"] == current
    ids = brain.record_translation(cid, "Good morning", "Bom dia", "en", "pt")
    assert set(ids) == {"orig_msg", "msg"}
    msgs = _on_disk(store, cid)["messages"]
    assert [(m["id"], m["role"], m["content"]) for m in msgs] == [
        (ids["orig_msg"], "user", "Good morning"),
        (ids["msg"], "assistant", "Bom dia")]
    assert msgs[1]["translation"] == {"src": "en", "tgt": "pt",
                                      "of": ids["orig_msg"]}
    assert "translation" not in msgs[0]
    assert brain.chat_origin(cid) == ORIGIN
    assert brain.last_translation(cid) == {
        "msg": ids["msg"], "of": ids["orig_msg"], "original": "Good morning",
        "text": "Bom dia", "src": "en", "tgt": "pt"}
    # No harness child is ever spawned for it.
    assert agents.all == []


@pytest.mark.asyncio
async def test_record_translation_with_redoes_appends_the_assistant_only(
        tmp_path, fake_openai):
    brain, _, store = _brain(tmp_path, fake_openai)
    cid = await brain.new_conversation(focus=False,
                                       origin=dict(ORIGIN))
    first = brain.record_translation(cid, "Sim", "Yes", "pt", "en")
    redo = brain.record_translation(cid, "Sim", "Sim", "en", "pt",
                                    redoes=first["msg"])
    assert redo["orig_msg"] == first["orig_msg"]
    msgs = _on_disk(store, cid)["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "assistant"]
    assert msgs[2]["id"] == redo["msg"]
    assert msgs[2]["translation"] == {"src": "en", "tgt": "pt",
                                      "of": first["orig_msg"],
                                      "redoes": first["msg"]}
    assert msgs[1]["content"] == "Yes"
    assert brain.last_translation(cid)["msg"] == redo["msg"]


@pytest.mark.asyncio
async def test_a_redo_of_anything_but_the_last_translation_is_refused(
        tmp_path, fake_openai):
    brain, _, store = _brain(tmp_path, fake_openai)
    cid = await brain.new_conversation(focus=False,
                                       origin=dict(ORIGIN))
    first = brain.record_translation(cid, "Sim", "Yes", "pt", "en")
    brain.record_translation(cid, "Nao", "No", "pt", "en")
    before = _on_disk(store, cid)
    with pytest.raises(ValueError):
        brain.record_translation(cid, "Sim", "Sim", "en", "pt",
                                 redoes=first["msg"])
    assert _on_disk(store, cid) == before


@pytest.mark.asyncio
async def test_set_translator_memory_passes_through(tmp_path, fake_openai):
    brain, _, store = _brain(tmp_path, fake_openai)
    cid = await brain.new_conversation(focus=False,
                                       origin=dict(ORIGIN))
    brain.record_translation(cid, "Sim", "Yes", "pt", "en")
    assert brain.set_translator_memory(cid, True) == {
        "id": cid, "origin": {**ORIGIN, "memory": True}}
    assert brain.chat_origin(cid)["memory"] is True


# =========================================================================== #
# Lane S, after the shim: routes, restart, titles, phone, memory, wiring
# =========================================================================== #
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from daemon import access, butlerd, settings  # noqa: E402
from daemon import hub as hub_mod  # noqa: E402
from daemon import memory_index as index_mod  # noqa: E402
from daemon import translator as translator_mod  # noqa: E402
from daemon import whatsapp as wa_mod  # noqa: E402
from daemon.memory import MemoryStore  # noqa: E402
from test_access_gate import GATE, _lan_or_skip  # noqa: E402
from test_library_voice import _harness_hub  # noqa: E402
from test_listeners import _Three  # noqa: E402
from test_whatsapp_guests import GuestWa  # noqa: E402

TRANSLATOR_OFF = "The translator is off. Turn it on in Settings, Translator."


class _Engine:
    """A recorder in the Engine's place: a route test must never start the
    real node child (an `attach` on a hub with the translator on would)."""

    def __init__(self):
        self.state = "off"
        self.problem = ""
        self.calls: list = []

    def attach(self, prefs) -> None:
        self.calls.append(("attach", prefs))

    async def stop(self) -> None:
        self.calls.append(("stop",))

    async def translate(self, text, src, tgt, *, caption=False):
        raise AssertionError("nothing in Lane S translates")


class _Recognizer:
    """A loaded recognizer as the birth route reads it: `info` only."""

    def __init__(self, languages):
        self.info = {"arch": "stub", "languages": list(languages)}

    async def warm(self) -> None:
        """The app's warm-up reaches it; nothing to load."""


def _hub(tmp_path, monkeypatch, **prefs):
    hub = _harness_hub(tmp_path, monkeypatch)
    hub.translator_engine = _Engine()
    for key, value in prefs.items():
        hub.settings.set(key, value)
    return hub


@contextlib.asynccontextmanager
async def _client(hub, monkeypatch):
    monkeypatch.setattr(butlerd, "build_hub", lambda cfg: hub)
    client = TestClient(TestServer(butlerd.make_app({})))
    await client.start_server()
    try:
        yield client
    finally:
        await client.close()


def _held(hub) -> tuple:
    """What a birth would change: the registry and the current pointer."""
    store = hub.brain.host._chats
    return sorted(store._open), store.current()["id"]


async def _birth(client, **body):
    r = await client.post("/api/session/new", json=body)
    return r.status, await r.json()


# --------------------------------------------------------------------------- #
# The birth: `kind` on the ONE birth route (18.6.3)
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_a_translator_birth_is_409_while_the_translator_is_off(
        tmp_path, monkeypatch):
    """AC-824: off by default, and a birth then mints nothing."""
    hub = _hub(tmp_path, monkeypatch)
    before = _held(hub)
    on_disk = sorted((tmp_path / "chats").glob("*.json"))
    async with _client(hub, monkeypatch) as client:
        status, body = await _birth(client, kind="translator")
    assert (status, body) == (409, {"error": TRANSLATOR_OFF})
    assert _held(hub) == before
    assert sorted((tmp_path / "chats").glob("*.json")) == on_disk


@pytest.mark.asyncio
@pytest.mark.parametrize("recognizer, voices, said", [
    (["en"], None, settings.TRANSLATOR_RECOGNIZER_PROBLEM),
    (["en-US", "pt-BR"], [{"id": "v", "language": "en-US"}],
     settings.TRANSLATOR_VOICE_PROBLEM.format(label="Portuguese")),
])
async def test_a_translator_birth_is_409_on_a_static_problem(
        tmp_path, monkeypatch, recognizer, voices, said):
    """18.6.3: the LOADED engines are read (`hub.asr`, `hub.tts`); a
    recognizer that cannot hear one side, or no voice for one, refuses."""
    hub = _hub(tmp_path, monkeypatch, translator_enabled=True)
    hub.asr = _Recognizer(recognizer)
    if voices is not None:
        monkeypatch.setattr(type(hub.tts), "info",
                            property(lambda self: {"voices": voices}))
    before = _held(hub)
    async with _client(hub, monkeypatch) as client:
        status, body = await _birth(client, kind="translator")
    assert (status, body) == (409, {"error": said})
    assert _held(hub) == before


@pytest.mark.asyncio
async def test_a_failed_engine_never_refuses_a_birth(tmp_path, monkeypatch):
    """Finding 1 and 4: the engine's health is not a refusal; the chat is
    born unfocused in the named project with the translator origin. The
    current conversation stays current, the router's memory is kept, and no
    agent child is spawned."""
    hub = _hub(tmp_path, monkeypatch, translator_enabled=True)
    hub.translator_engine.state = "failed"
    hub.translator_engine.problem = "the translation engine stopped: boom"
    work = tmp_path / "work"
    work.mkdir()
    hub.shortcuts.upsert(sid="", path=str(work), label="WORK")
    row = next(r for r in hub.shortcuts.all() if r.label == "WORK")
    store = hub.brain.host._chats
    current = store.current()["id"]
    hub.history.append({"role": "user", "content": "the owner's chat"})
    async with _client(hub, monkeypatch) as client:
        status, body = await _birth(client, kind="translator",
                                    project=row.id)
    assert status == 200, body
    assert set(body) == {"id", "project", "projectId"}
    assert body["projectId"] == row.id
    assert store.current()["id"] == current, (
        "a translator birth moved the daemon's current conversation")
    assert list(hub.history) == [{"role": "user",
                                  "content": "the owner's chat"}]
    assert store.is_open(body["id"])
    assert store.origin_of(body["id"]) == ORIGIN
    assert hub.brain.host._children == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("body, said", [
    ({"kind": "interpreter"}, "unknown chat kind 'interpreter'"),
    ({"kind": "translator", "agent": "pi"}, None),
])
async def test_a_bad_kind_or_kind_with_an_agent_is_400(tmp_path, monkeypatch,
                                                       body, said):
    hub = _hub(tmp_path, monkeypatch, translator_enabled=True)
    before = _held(hub)
    async with _client(hub, monkeypatch) as client:
        status, answer = await _birth(client, **body)
    assert status == 400, answer
    if said is not None:
        assert answer == {"error": said}
    assert _held(hub) == before


@pytest.mark.asyncio
async def test_an_empty_kind_is_todays_birth(tmp_path, monkeypatch):
    hub = _hub(tmp_path, monkeypatch)
    async with _client(hub, monkeypatch) as client:
        status, body = await _birth(client, kind="")
    assert status == 200, body
    assert hub.brain.host._chats.current()["id"] == body["id"]
    assert hub.brain.host._chats.origin_of(body["id"]) is None


# --------------------------------------------------------------------------- #
# A restart never attaches to a translator chat (18.6.12)
# --------------------------------------------------------------------------- #
def test_a_restart_never_attaches_to_a_translator_chat(tmp_path):
    store = _store(tmp_path)
    owner = store.current()["id"]
    store.append(owner, "user", "the owner's chat")
    cid = _translator(store)
    orig = store.append(cid, "user", "Good morning")
    store.append(cid, "assistant", "Bom dia",
                 translation={"src": "en", "tgt": "pt", "of": orig})
    assert store.listing()[0]["id"] == cid, "the translator chat is newest"
    assert ChatStore(store.root).current()["id"] == owner


def test_a_restart_with_only_translator_chats_holds_a_fresh_one(tmp_path):
    store = _store(tmp_path)
    cid = _translator(store)
    store.append(cid, "user", "Good morning")
    again = ChatStore(store.root).current()
    assert again["id"] != cid
    assert again["messages"] == []


# --------------------------------------------------------------------------- #
# No automatic title (18.6.3, 18.6.12): the first user line is the title
# --------------------------------------------------------------------------- #
def test_a_translator_chat_gets_no_automatic_title(tmp_path):
    store = _store(tmp_path)
    plain = store.current()["id"]
    store.append(plain, "user", "plan the week")
    store.append(plain, "assistant", "Sure")
    cid = _translator(store)
    orig = store.append(cid, "user", "Good morning")
    store.append(cid, "assistant", "Bom dia",
                 translation={"src": "en", "tgt": "pt", "of": orig})
    assert store.title_source(plain) == ("plan the week", "Sure")
    assert store.title_source(cid) is None
    assert store.set_auto_title(cid, "Greeting", ("Good morning",
                                                  "Bom dia")) is False
    assert "autoTitle" not in _on_disk(store, cid)


# --------------------------------------------------------------------------- #
# AC-828: a phone (WhatsApp) owner message never runs in a translator chat
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["current", "root"])
async def test_a_phone_message_never_lands_in_a_translator_chat(
        tmp_path, monkeypatch, mode):
    """Both of `_target`'s picks: `phone_chat: current` with the owner's
    last turn in the translator chat, and the newest root chat when the
    translator chat is the newest one there."""
    hub = _hub(tmp_path, monkeypatch, phone_chat=mode)
    brain = hub.brain
    owner = (await hub.new_conversation(None))["id"]     # in the root row
    brain.host._chats.append(owner, "user", "the owner's own chat")
    born = await hub.new_conversation(None, focus=False,
                                      origin=dict(ORIGIN))
    brain.record_translation(born["id"], "Good morning", "Bom dia", "en",
                             "pt")
    hub.last_owner_chat = born["id"]
    inbound = wa_mod.Inbound(hub, GuestWa(), queue_folder=tmp_path / "phone")
    target = await inbound._target()
    assert target != born["id"], "a phone turn would run in a translator chat"
    assert target == owner


# --------------------------------------------------------------------------- #
# Memory (R6, AC-834): index-time kind, search-time live setting, opt-in
# --------------------------------------------------------------------------- #
PLAIN_WORDS = "kumquat harbour"
TRANSLATED_WORDS = "kumquat lighthouse"


def _memory(tmp_path, live=lambda: False) -> MemoryStore:
    index = index_mod.MemoryIndex(tmp_path / "index" / "memory.sqlite",
                                  tmp_path / "memory", tmp_path / "chats")
    index.open()
    store = MemoryStore(tmp_path / "memory", index=index)
    store.translator_memory = live
    return store


def _two_chats(tmp_path) -> tuple[ChatStore, str, str]:
    store = _store(tmp_path)
    plain = store.current()["id"]
    store.append(plain, "user", f"the {PLAIN_WORDS}")
    cid = _translator(store)
    orig = store.append(cid, "user", f"the {TRANSLATED_WORDS}")
    store.append(cid, "assistant", "o farol",
                 translation={"src": "en", "tgt": "pt", "of": orig})
    return store, plain, cid


def _found(memory: MemoryStore, words: str) -> list[str]:
    return [h["id"] for h in memory.search(words, 10)]


def _stamp(store: ChatStore, cid: str) -> tuple:
    st = (store.root / f"{cid}.json").stat()
    return st.st_mtime_ns, st.st_size


def test_a_translator_chat_is_indexed_but_not_as_a_chat(tmp_path):
    """Index time: the body is indexed, the row kind is `translator`; the
    plain query leaves it out and `translator=True` reads it."""
    store, plain, cid = _two_chats(tmp_path)
    memory = _memory(tmp_path)
    index = memory.index_db
    assert index.search("lighthouse", 10) == []
    assert [h["id"] for h in index.search("lighthouse", 10,
                                          translator=True)] == [cid]
    kinds = dict(index._con.execute("SELECT id, kind FROM docs"))
    assert kinds[cid] == "translator" and kinds[plain] == "chat"
    assert _found(memory, "kumquat") == [plain]


def test_the_live_setting_readmits_and_drops_without_touching_the_file(
        tmp_path):
    """Search time: the setting is read on every search, so toggling it
    re-admits and drops an OLD translator chat with no file changed and no
    re-index."""
    store, plain, cid = _two_chats(tmp_path)
    live = {"on": False}
    memory = _memory(tmp_path, live=lambda: live["on"])
    stamp = _stamp(store, cid)
    assert _found(memory, "lighthouse") == []
    live["on"] = True
    assert _found(memory, "lighthouse") == [cid]
    assert sorted(_found(memory, "kumquat")) == sorted([plain, cid])
    live["on"] = False
    assert _found(memory, "lighthouse") == []
    assert _found(memory, "kumquat") == [plain]
    assert _stamp(store, cid) == stamp


def test_a_chat_opted_in_is_found_with_the_setting_off(tmp_path):
    """Per-chat opt-in: `origin.memory` rewrites the file, the stat sync
    re-adds the row as `chat`; opting out drops it again."""
    store, _, cid = _two_chats(tmp_path)
    memory = _memory(tmp_path)
    assert _found(memory, "lighthouse") == []
    store.set_translator_memory(cid, True)
    assert _found(memory, "lighthouse") == [cid]
    store.set_translator_memory(cid, False)
    assert _found(memory, "lighthouse") == []


def test_build_hub_wires_the_live_setting_into_memory_search(tmp_path,
                                                            monkeypatch):
    """The CALLER (D-18): `build_hub` sets `MemoryStore.translator_memory`
    to the live `translator_memory` setting."""
    hub = _hub(tmp_path, monkeypatch)
    store = hub.brain.host._chats
    cid = _translator(store)
    orig = store.append(cid, "user", f"the {TRANSLATED_WORDS}")
    store.append(cid, "assistant", "o farol",
                 translation={"src": "en", "tgt": "pt", "of": orig})
    assert _found(hub.memory, "lighthouse") == []
    hub.settings.set("translator_memory", True)
    assert _found(hub.memory, "lighthouse") == [cid]
    hub.settings.set("translator_memory", False)
    assert _found(hub.memory, "lighthouse") == []


# -- the opt-in route: POST /api/chats/{cid}/memory ------------------------- #
async def _remember(client, cid, body):
    r = await client.post(f"/api/chats/{cid}/memory", json=body)
    return r.status, await r.json()


@pytest.mark.asyncio
async def test_the_memory_route_opts_a_chat_in_and_out(tmp_path,
                                                       monkeypatch):
    hub = _hub(tmp_path, monkeypatch)
    store = hub.brain.host._chats
    cid = _translator(store)
    orig = store.append(cid, "user", f"the {TRANSLATED_WORDS}")
    store.append(cid, "assistant", "o farol",
                 translation={"src": "en", "tgt": "pt", "of": orig})
    updated = _on_disk(store, cid)["updatedAt"]
    async with _client(hub, monkeypatch) as client:
        status, body = await _remember(client, cid, {"remember": True})
        assert (status, body) == (200, {"id": cid, "origin": {
            **ORIGIN, "memory": True}})
        assert _found(hub.memory, "lighthouse") == [cid]
        status, body = await _remember(client, cid, {"remember": False})
        assert status == 200 and body["origin"]["memory"] is False
    assert _found(hub.memory, "lighthouse") == []
    assert _on_disk(store, cid)["updatedAt"] == updated


@pytest.mark.asyncio
@pytest.mark.parametrize("which, body, status", [
    ("unknown", {"remember": True}, 404),
    ("plain", {"remember": True}, 400),
    ("translator", {"remember": "yes"}, 400),
    ("translator", {"remember": 1}, 400),
    ("translator", {}, 400),
])
async def test_the_memory_route_refuses_what_it_should(
        tmp_path, monkeypatch, which, body, status):
    hub = _hub(tmp_path, monkeypatch)
    store = hub.brain.host._chats
    plain = store.current()["id"]
    store.append(plain, "user", "an ordinary chat")
    cid = _translator(store)
    store.append(cid, "user", "Good morning")
    target = {"unknown": "chat-0-nobody", "plain": plain,
              "translator": cid}[which]
    before = {c: _on_disk(store, c) for c in (plain, cid)}
    async with _client(hub, monkeypatch) as client:
        got, answer = await _remember(client, target, body)
    assert got == status, answer
    assert "error" in answer
    assert {c: _on_disk(store, c) for c in (plain, cid)} == before


@pytest.mark.asyncio
async def test_a_paired_device_cannot_opt_a_chat_into_memory(tmp_path,
                                                             monkeypatch):
    """Owner-only (access.OWNER_ONLY): a paired device is refused by the
    gate and the record is unchanged; the owner on this machine is let
    through."""
    ip = _lan_or_skip()
    hub = _hub(tmp_path, monkeypatch)
    store = hub.brain.host._chats
    cid = _translator(store)
    store.append(cid, "user", "Good morning")
    before = _on_disk(store, cid)
    assert ("POST", "/api/chats/{cid}/memory") in access.OWNER_ONLY
    async with _Three(hub, monkeypatch, main_host=ip) as three:
        device = await three.who(hub_mod.MAIN)
        async with three.http.post(
                three.url(hub_mod.MAIN, f"/api/chats/{cid}/memory"),
                headers=device, json={"remember": True}) as r:
            assert r.status == 403 and r.headers.get(GATE) == "refused"
        assert _on_disk(store, cid) == before
        async with three.http.post(
                three.url(hub_mod.LOCAL, f"/api/chats/{cid}/memory"),
                json={"remember": True}) as r:
            assert r.status == 200, await r.text()
    assert _on_disk(store, cid)["origin"]["memory"] is True


# --------------------------------------------------------------------------- #
# The model route: GET /api/translator/model/{pair}/{part}, a closed table
# --------------------------------------------------------------------------- #
FILES = {("en-pt", "model"): "en-pt/model.enpt.intgemm.alphas.bin",
         ("en-pt", "lex"): "en-pt/lex.50.50.enpt.s2t.bin",
         ("en-pt", "vocab"): "en-pt/vocab.enpt.spm",
         ("pt-en", "model"): "pt-en/model.pten.intgemm.alphas.bin",
         ("pt-en", "lex"): "pt-en/lex.50.50.pten.s2t.bin",
         ("pt-en", "vocab"): "pt-en/vocab.pten.spm"}


@pytest.mark.asyncio
async def test_the_model_route_serves_only_its_table(tmp_path, monkeypatch):
    models = tmp_path / "bergamot"
    for (pair, part), rel in FILES.items():
        (models / rel).parent.mkdir(parents=True, exist_ok=True)
        (models / rel).write_bytes(f"{pair}:{part}".encode())
    (models / "en-pt" / "secret.txt").write_bytes(b"never")
    monkeypatch.setattr(butlerd, "BERGAMOT_MODELS", models)
    hub = _hub(tmp_path, monkeypatch)
    async with _client(hub, monkeypatch) as client:
        for (pair, part) in FILES:
            r = await client.get(f"/api/translator/model/{pair}/{part}")
            assert r.status == 200, (pair, part)
            assert await r.read() == f"{pair}:{part}".encode()
        for pair, part in [("en-pt", "secret.txt"), ("en-pt", "Model"),
                           ("en-fr", "model"), ("en-pt", "vocab.enpt.spm"),
                           ("..", "model"), ("en-pt", "..")]:
            r = await client.get(f"/api/translator/model/{pair}/{part}")
            assert r.status == 404, (pair, part, await r.text())
        (models / FILES[("pt-en", "lex")]).unlink()
        r = await client.get("/api/translator/model/pt-en/lex")
        assert r.status == 404
        assert "fetch-bergamot" in (await r.json())["error"]


# --------------------------------------------------------------------------- #
# The engine wiring (18.6.5): build_hub, the startup path, _restart_cleanup
# --------------------------------------------------------------------------- #
def test_build_hub_builds_one_engine_and_hands_over_its_translate(
        tmp_path, monkeypatch):
    hub = _harness_hub(tmp_path, monkeypatch)
    assert isinstance(hub.translator_engine, translator_mod.Engine)
    assert hub.translate == hub.translator_engine.translate
    assert hub.translator_engine.models_dir == butlerd.BERGAMOT_MODELS


@pytest.mark.asyncio
async def test_an_engine_state_change_reaches_a_connected_page(
        tmp_path, monkeypatch):
    """The CALLER (D-18): `build_hub` hands the engine the hub's scheduler,
    so a page learns the engine failed without reconnecting (AC-837's
    state line). The engine itself is the real one; only its callback is
    fired, as `_set_state` fires it."""
    hub = _harness_hub(tmp_path, monkeypatch)
    async with _client(hub, monkeypatch) as client:
        async with client.ws_connect("/ws") as ws:
            await ws.send_json({"type": "hello", "proto": 1,
                                "device_id": "t", "name": "phone",
                                "caps": {"wake": True, "tts": True}})
            while (await ws.receive_json(timeout=10)).get("type") != "ready":
                pass
            hub.translator_engine.on_state()
            deadline = asyncio.get_running_loop().time() + 10
            seen = []
            while asyncio.get_running_loop().time() < deadline:
                frame = await ws.receive_json(timeout=10)
                seen.append(frame.get("type"))
                if frame.get("type") == "translator":
                    assert "state" in frame, frame
                    return
            raise AssertionError(f"no translator frame; saw {seen}")


@pytest.mark.asyncio
async def test_the_startup_path_attaches_the_engine_to_the_settings(
        tmp_path, monkeypatch):
    hub = _hub(tmp_path, monkeypatch)
    async with _client(hub, monkeypatch):
        assert hub.translator_engine.calls == [("attach", hub.settings)]


@pytest.mark.asyncio
async def test_restart_cleanup_stops_the_engine(tmp_path, monkeypatch):
    hub = _hub(tmp_path, monkeypatch)
    await butlerd._restart_cleanup(hub)
    assert ("stop",) in hub.translator_engine.calls
