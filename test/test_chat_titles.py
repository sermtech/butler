"""Smart chat titles (docs/chat-titles.md TT-1..TT-9, AC-860..AC-866).

A model writes ONE title per chat when the owner asks for it (`chat_titles`
= `smart`); otherwise a chat is called by its first words, exactly as before.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_harness_question import _hub, frames, until            # noqa: E402
from daemon import chat_titles, settings as settings_mod          # noqa: E402
from daemon.chats import TITLE_CHARS, ChatStore                   # noqa: E402

FIRST = "explain the GIL to me like I am five please"
TITLE = "The GIL for beginners"


def _said(store: ChatStore, user: str = FIRST, answer: str = "It is a lock.",
          **fields) -> str:
    """A chat on disk with one exchange, plus any extra record fields."""
    chat = store.current()
    chat.update(fields)
    store.append(chat["id"], "user", user)
    if answer:
        store.append(chat["id"], "assistant", answer)
    return chat["id"]


# --------------------------------------------------------------------------- #
# AC-860 -- the setting
# --------------------------------------------------------------------------- #
def test_the_setting_is_smart_by_default_and_both_values_are_labelled(
        tmp_path):
    prefs = settings_mod.Settings(tmp_path / "settings.json")
    # Owner, 2026-11-06: on by default.
    assert prefs.get("chat_titles") == "smart"
    spec = settings_mod.BY_KEY["chat_titles"]
    assert spec.group == "brain" and not spec.restart
    assert set(spec.choices) == {"first_words", "smart"}
    assert set(spec.labels) == set(spec.choices), spec.labels


# --------------------------------------------------------------------------- #
# AC-862 -- what a chat is called
# --------------------------------------------------------------------------- #
def test_a_written_title_is_what_every_reader_shows(tmp_path):
    store = ChatStore(tmp_path)
    chat_id = _said(store)
    store.set_auto_title(chat_id, TITLE, store.title_source(chat_id))
    assert store.title() == TITLE
    assert store.listing()[0]["title"] == TITLE
    assert store.find(chat_id)["title"] == TITLE
    assert store.search("beginners")[0]["id"] == chat_id
    # On DISK, so a restarted daemon reads it too.
    assert ChatStore(tmp_path).find(chat_id)["title"] == TITLE


def test_without_a_written_title_the_first_words_stay(tmp_path):
    store = ChatStore(tmp_path)
    _said(store)
    assert store.title() == FIRST


def test_a_scheduled_runs_own_title_still_wins(tmp_path):
    store = ChatStore(tmp_path)
    chat_id = _said(store, origin={"kind": "automation",
                                   "title": "Digest - Mon 09:00"})
    store.set_auto_title(chat_id, TITLE, store.title_source(chat_id))
    assert store.find(chat_id)["title"] == "Digest - Mon 09:00"


def test_writing_a_title_does_not_reorder_the_list(tmp_path):
    store = ChatStore(tmp_path)
    chat_id = _said(store)
    before = store.find(chat_id) and store.listing()[0]["updatedAt"]
    store.set_auto_title(chat_id, TITLE, store.title_source(chat_id))
    assert store.listing()[0]["updatedAt"] == before


# --------------------------------------------------------------------------- #
# AC-863 -- what is never sent
# --------------------------------------------------------------------------- #
def test_the_source_is_the_first_exchange(tmp_path):
    store = ChatStore(tmp_path)
    chat_id = _said(store)
    store.append(chat_id, "user", "and the second question")
    assert store.title_source(chat_id) == (FIRST, "It is a lock.")


@pytest.mark.parametrize("case", ["titled", "guest", "scheduled", "silent"])
def test_some_chats_are_never_sent_to_the_model(tmp_path, case):
    store = ChatStore(tmp_path)
    if case == "titled":
        chat_id = _said(store, autoTitle="Already named")
    elif case == "guest":
        chat_id = _said(store, origin={"kind": "whatsapp_guest"})
    elif case == "scheduled":
        chat_id = _said(store, origin={"kind": "automation", "title": "Run"})
    else:
        chat_id = store.current()["id"]
        store.append(chat_id, "assistant", "Butler spoke first.")
    assert store.title_source(chat_id) is None


# --------------------------------------------------------------------------- #
# AC-866 -- rewind
# --------------------------------------------------------------------------- #
def test_a_rewind_copy_keeps_the_title_and_an_emptied_chat_loses_it(tmp_path):
    store = ChatStore(tmp_path)
    chat_id = _said(store)
    store.set_auto_title(chat_id, TITLE, store.title_source(chat_id))
    first = store.current()["messages"][0]["id"]
    done = store.rewind(first)
    assert store.find(done["snapshot"])["title"] == TITLE
    assert "autoTitle" not in store.current()


def test_a_rewind_that_keeps_an_answer_keeps_the_title(tmp_path):
    store = ChatStore(tmp_path)
    chat_id = _said(store)
    store.append(chat_id, "user", "second")
    store.set_auto_title(chat_id, TITLE, store.title_source(chat_id))
    second = store.current()["messages"][2]["id"]
    store.rewind(second)
    assert store.current()["autoTitle"] == TITLE


# --------------------------------------------------------------------------- #
# TT-3, TT-4 -- the one call and the cleaning
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_the_title_call_goes_to_the_router_with_no_tools(fake_openai):
    from conftest import StubResolver
    fake_openai.answer('"The GIL for beginners."\nextra line')
    titler = chat_titles.Titler(StubResolver(fake_openai.base_url))
    raw = await titler(FIRST, "x" * 5000)
    assert chat_titles.clean(raw) == TITLE
    body = fake_openai.asks[-1].body
    assert body["model"] == "fake-router"
    assert "tools" not in body
    sent = json.dumps(body["messages"])
    assert FIRST in sent
    assert "x" * chat_titles.SOURCE_CHARS in sent
    assert "x" * (chat_titles.SOURCE_CHARS + 1) not in sent


def test_cleaning_cuts_and_empties():
    assert chat_titles.clean("") == ""
    assert chat_titles.clean("  \n  ") == ""
    assert chat_titles.clean("'Short'") == "Short"
    assert len(chat_titles.clean("word " * 40)) <= TITLE_CHARS


# --------------------------------------------------------------------------- #
# AC-861, AC-864, AC-865 -- the hub writes it after a turn
# --------------------------------------------------------------------------- #
class _Titler:
    def __init__(self, answer=TITLE, fail=None):
        self.calls: list[tuple] = []
        self.answer = answer
        self.fail = fail

    async def __call__(self, user, assistant):
        self.calls.append((user, assistant))
        if self.fail:
            raise self.fail
        return self.answer


async def _turn(tmp_path, mode, titler):
    from test_conversation import hub_turn
    hub, s, _h, chats = _hub(tmp_path)
    hub.settings.set("chat_titles", mode)
    hub.titler = titler
    chat_id = chats.current()["id"]
    await hub_turn(hub, s, turn=870, text=FIRST)
    await asyncio.gather(*list(hub._title_tasks))
    return hub, s, chats, chat_id


@pytest.mark.asyncio
async def test_a_smart_chat_is_titled_after_its_first_turn(tmp_path):
    titler = _Titler()
    hub, s, chats, chat_id = await _turn(tmp_path, "smart", titler)
    assert len(titler.calls) == 1 and titler.calls[0][0] == FIRST
    assert chats.find(chat_id)["title"] == TITLE
    told = frames(s, "chat_titled")
    assert told == [{"type": "chat_titled", "chat": chat_id, "title": TITLE}]


@pytest.mark.asyncio
async def test_first_words_never_asks_a_model(tmp_path):
    titler = _Titler()
    _hub_, s, chats, chat_id = await _turn(tmp_path, "first_words", titler)
    assert titler.calls == []
    assert chats.find(chat_id)["title"] == FIRST
    assert frames(s, "chat_titled") == []


@pytest.mark.asyncio
async def test_a_titled_chat_is_not_titled_again(tmp_path):
    from test_conversation import hub_turn
    titler = _Titler()
    hub, s, chats, chat_id = await _turn(tmp_path, "smart", titler)
    await hub_turn(hub, s, turn=871, text="and another thing")
    await asyncio.gather(*list(hub._title_tasks))
    assert len(titler.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("titler", [_Titler(fail=ConnectionError("no router")),
                                    _Titler(answer="  ")])
async def test_a_failed_title_stores_nothing_and_says_why(tmp_path, capsys,
                                                         titler):
    hub, s, chats, chat_id = await _turn(tmp_path, "smart", titler)
    assert chats.find(chat_id)["title"] == FIRST
    assert "autoTitle" not in chats.current()
    assert frames(s, "chat_titled") == []
    assert chat_id in capsys.readouterr().out


def test_the_page_re_reads_the_list_when_a_chat_is_titled():
    """Source pin (test/AGENTS.md, grep gates over web/): the frame is a hint
    to re-read the list, which repaints the header for the chat on screen."""
    import re
    src = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(
        encoding="utf-8")
    src = re.sub(r"//[^\n]*", "", src)
    block = re.search(r'm\.type === "chat_titled"\)\s*\{([^}]*)\}', src)
    assert block, "no chat_titled handler"
    assert "loadChats()" in block.group(1)
    # The header too, even when a search hides the chat's row (review).
    assert '$("chatTitle").textContent = m.title' in block.group(1)


def test_cleaning_drops_a_reasoning_block():
    """A server that leaves the model's reasoning inline must not store it."""
    assert chat_titles.clean("<think>\nthe user asks\n</think>\nCats") == "Cats"


# --------------------------------------------------------------------------- #
# Review 2026-11-06 -- races and the never-wait rule
# --------------------------------------------------------------------------- #
def test_a_title_for_a_rewound_chat_is_not_written(tmp_path):
    """The title was asked for the first exchange; a rewind to the first
    message took that exchange away while the model was answering (TT-9).
    The late answer must land nowhere, and say so."""
    store = ChatStore(tmp_path)
    chat_id = _said(store)
    source = store.title_source(chat_id)
    store.rewind(store.current()["messages"][0]["id"])
    assert store.set_auto_title(chat_id, TITLE, source) is False
    assert "autoTitle" not in store.current()


def test_a_title_lands_only_on_the_exchange_it_was_written_from(tmp_path):
    store = ChatStore(tmp_path)
    chat_id = _said(store)
    source = store.title_source(chat_id)
    assert store.set_auto_title(chat_id, TITLE, source) is True
    assert store.find(chat_id)["title"] == TITLE


@pytest.mark.asyncio
async def test_one_chat_has_one_title_request_at_a_time(tmp_path):
    """Two turn ends in one chat while the model is still answering: ONE
    request (TT-2)."""
    gate = asyncio.Event()

    class _Slow(_Titler):
        async def __call__(self, user, assistant):
            self.calls.append((user, assistant))
            await gate.wait()
            return self.answer

    hub, s, _h, chats = _hub(tmp_path)
    hub.settings.set("chat_titles", "smart")
    hub.titler = titler = _Slow()
    chat_id = _said(chats)
    hub._title_soon(chat_id)
    hub._title_soon(chat_id)
    await asyncio.sleep(0)
    gate.set()
    await asyncio.gather(*list(hub._title_tasks))
    assert len(titler.calls) == 1


@pytest.mark.asyncio
async def test_the_turn_never_waits_for_the_title(tmp_path):
    """TT-2: the turn re-arms while the model has not answered yet."""
    from test_conversation import hub_turn
    gate = asyncio.Event()

    class _Stuck(_Titler):
        async def __call__(self, user, assistant):
            self.calls.append((user, assistant))
            await gate.wait()
            return self.answer

    hub, s, _h, chats = _hub(tmp_path)
    hub.settings.set("chat_titles", "smart")
    hub.titler = titler = _Stuck()
    await asyncio.wait_for(hub_turn(hub, s, turn=880, text=FIRST), 10)
    assert titler.calls and hub._title_tasks, "the title was never asked for"
    gate.set()
    await asyncio.gather(*list(hub._title_tasks))


@pytest.mark.asyncio
async def test_a_dropped_title_is_not_announced(tmp_path):
    """TT-6 says AFTER the write: a chat deleted mid-request gets no frame."""
    class _Deleting(_Titler):
        async def __call__(self, user, assistant):
            chats.delete(chat_id)
            return self.answer

    hub, s, _h, chats = _hub(tmp_path)
    hub.settings.set("chat_titles", "smart")
    hub.titler = _Deleting()
    chat_id = _said(chats)
    hub._title_soon(chat_id)
    await asyncio.gather(*list(hub._title_tasks))
    assert frames(s, "chat_titled") == []


@pytest.mark.asyncio
async def test_a_broken_title_check_never_costs_the_microphone(tmp_path,
                                                               capsys):
    """D-1: `_title_soon` runs in `_reply`'s `finally` before the re-arm, so
    whatever it hits is logged and the turn still ends."""
    from test_conversation import hub_turn
    hub, s, _h, chats = _hub(tmp_path)
    hub.settings.set("chat_titles", "smart")

    def broken(_chat_id):
        raise OSError("disk gone")

    hub.session_brain().host.title_source = broken
    await asyncio.wait_for(hub_turn(hub, s, turn=881, text=FIRST), 10)
    assert "disk gone" in capsys.readouterr().out
