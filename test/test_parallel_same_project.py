"""Several agents in one project (docs/parallel-same-project.md, AC-564..AC-567,
AC-574).

The daemon already held N children per project (`project_agent_limit`); the
page asked "stop the running agent?" whenever ONE was busy, so a second chat
on a project was never possible from the page. These tests pin the row data
the page now decides from (AC-566), that nothing stops by surprise (AC-565,
AC-567: the stop route is gone), the shipped default (AC-564) and the line
an agent is told when another agent is mid-turn in its folder (AC-574).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from daemon import butlerd                                        # noqa: E402
from daemon import dialogue                                       # noqa: E402
from daemon.settings import SCHEMA, Settings                      # noqa: E402

from test_parallel_agents import _brain, _prefs, _turn            # noqa: E402
from test_project_stop import _call, _project_hub                 # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _strip_js_comments(src: str) -> str:
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return re.sub(r"(?m)^\s*//.*$", "", src)


def _fn_body(src: str, name: str) -> str:
    start = src.index(f"function {name}(")
    depth, i = 0, src.index("{", start)
    for j in range(i, len(src)):
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if depth == 0:
            return src[i:j + 1]
    raise AssertionError(f"{name} has no closing brace")


# --------------------------------------------------------------------------- #
# AC-564: the shipped default
# --------------------------------------------------------------------------- #
def test_the_default_limit_is_four_and_the_help_text_does_not_say_one(tmp_path):
    prefs = Settings(tmp_path / "settings.json")
    assert prefs["project_agent_limit"] == 4
    field = next(f for f in SCHEMA if f.key == "project_agent_limit")
    assert "enforced at 1" not in field.help, field.help


# --------------------------------------------------------------------------- #
# AC-566: the row says how many are running and whether the project is FULL
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_a_project_row_counts_its_running_agents_against_the_limit(
        tmp_path, fake_openai, monkeypatch):
    proj = tmp_path / "proj"
    proj.mkdir()
    hub, store, prefs, brain, agents, chats = _project_hub(
        tmp_path, fake_openai, project_agent_limit=2)
    prefs.set("harness_cwd", str(proj))
    store.upsert(sid="", path=str(proj), label="Proj")
    monkeypatch.setattr(butlerd, "build_hub", lambda cfg: hub)

    _s, empty = await _call("GET", "/api/shortcuts")
    row = empty["rows"][0]
    assert (row["running"], row["limit"], row["full"]) == (0, 2, False), row

    first = chats.current()
    await brain.host.ensure(first, await brain.host.plan(first))
    _s, one = await _call("GET", "/api/shortcuts")
    row = one["rows"][0]
    assert (row["running"], row["full"], row["busy"]) == (1, False, True), (
        f"one busy agent under a limit of 2 must read running, not full: "
        f"{row}")

    await brain.new_conversation()
    second = chats.current()
    await brain.host.ensure(second, await brain.host.plan(second))
    _s, two = await _call("GET", "/api/shortcuts")
    row = two["rows"][0]
    assert (row["running"], row["full"]) == (2, True), row

    # An IDLE held child is not running: a new chat would evict it (D1=A).
    brain.host.note_idle(first["id"])
    _s, idle = await _call("GET", "/api/shortcuts")
    row = idle["rows"][0]
    assert (row["running"], row["full"]) == (1, False), row


# --------------------------------------------------------------------------- #
# AC-565 / AC-567: nothing is stopped to make room
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_the_project_stop_route_is_gone(tmp_path, fake_openai,
                                              monkeypatch):
    proj = tmp_path / "proj"
    proj.mkdir()
    hub, store, prefs, brain, agents, chats = _project_hub(tmp_path,
                                                           fake_openai)
    prefs.set("harness_cwd", str(proj))
    row = store.upsert(sid="", path=str(proj), label="Proj")
    monkeypatch.setattr(butlerd, "build_hub", lambda cfg: hub)
    chat = chats.current()
    await brain.host.ensure(chat, await brain.host.plan(chat))

    from aiohttp.test_utils import TestClient, TestServer
    client = TestClient(TestServer(butlerd.make_app({})))
    await client.start_server()
    try:
        status = (await client.post(f"/api/project/{row.id}/stop")).status
    finally:
        await client.close()

    assert status in (404, 405), status
    assert agents[0].disposals == 0, "a project stop still disposed a child"


def test_the_new_chat_gate_decides_from_full_and_never_stops_anything():
    src = _strip_js_comments((ROOT / "web" / "app.js").read_text("utf-8"))
    body = _fn_body(src, "gateNewChat")
    assert "row.full" in body, "the gate does not read the daemon's `full`"
    assert "row.busy" not in body, (
        "the gate still refuses a project that merely has a busy agent")
    assert "/stop" not in src, "the page still calls a project stop route"
    markup = (ROOT / "web" / "index.html").read_text("utf-8")
    assert "Stop and start new chat" not in markup


# --------------------------------------------------------------------------- #
# AC-574: an agent is told when another agent is mid-turn in its folder
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_a_prompt_names_another_agent_running_in_the_same_folder(
        tmp_path, fake_openai):
    prefs = _prefs(tmp_path, project_agent_limit=2)
    brain, agents, chats, _ = _brain(tmp_path, fake_openai, prefs=prefs)
    first = chats.current()
    # Busy: spawned and never idle, the state a child is in mid-turn.
    await brain.host.ensure(first, await brain.host.plan(first))

    await brain.new_conversation()
    await _turn(brain, "fix the parser", turn_id=2)

    sent = agents.all[1].prompts[0]
    assert sent.endswith("Request: fix the parser"), sent
    assert dialogue.shared_folder_note(1) in sent, sent


@pytest.mark.asyncio
async def test_a_prompt_is_unchanged_when_the_other_agent_is_idle(
        tmp_path, fake_openai):
    prefs = _prefs(tmp_path, project_agent_limit=2)
    brain, agents, chats, _ = _brain(tmp_path, fake_openai, prefs=prefs)
    first = chats.current()
    await brain.host.ensure(first, await brain.host.plan(first))
    brain.host.note_idle(first["id"])

    await brain.new_conversation()
    await _turn(brain, "fix the parser", turn_id=2)

    assert agents.all[1].prompts == ["fix the parser"]


def test_the_shared_folder_note_names_the_count_and_the_git_commands():
    one = dialogue.shared_folder_note(1)
    assert "1 other agent" in one
    for word in ("checkout", "reset", "stash", "clean"):
        assert word in one, one
    assert "2 other agents" in dialogue.shared_folder_note(2)
    assert dialogue.shared_folder_note(0) == ""
