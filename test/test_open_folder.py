"""Open a project's folder (docs/open-folder.md, OF-1..OF-6, AC-870..AC-874).

`POST /api/project/{id}/open` makes the DAEMON's machine show a project's
folder in Explorer or Finder. The route names a project ROW, never a path, and
it is owner-only: a window appearing on the owner's screen is not something a
paired phone may cause. Every claim is asserted by CONSEQUENCE -- the recorder
standing in for `butlerd.open_folder` -- because a route that answered 200 and
never opened anything, or answered 404 and opened something anyway, would pass
a status check (test/AGENTS.md). The real Explorer or Finder is never started.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "test"))
sys.path.insert(0, str(REPO))

from conftest import QuietTts                                    # noqa: E402
from daemon import access, butlerd                               # noqa: E402
from daemon import hub as hub_mod, ports                         # noqa: E402
from daemon import shortcuts as shortcuts_mod                    # noqa: E402
from daemon.adapters.asr_fake import FakeAsr                     # noqa: E402
from daemon.adapters.brain_fake import FakeBrain                 # noqa: E402
from daemon.modes import ModeStore                               # noqa: E402
from daemon.settings import Settings                             # noqa: E402
from test_access_gate import GATE, _lan_or_skip, _send           # noqa: E402
from test_listeners import _Three, _hub                          # noqa: E402


class Opens:
    """Every folder the route asked the platform to show."""

    def __init__(self, boom: Exception | None = None):
        self.calls: list[str] = []
        self.boom = boom

    def __call__(self, path: str) -> None:
        self.calls.append(path)
        if self.boom is not None:
            raise self.boom


@pytest.fixture
def served(tmp_path, monkeypatch):
    """`(store, row id, folder, opens)` on a real app with one project row."""
    folder = tmp_path / "proj"
    folder.mkdir()
    store = shortcuts_mod.ShortcutStore(tmp_path / "shortcuts.json")
    sid = store.upsert("", str(folder), "Proj").id
    hub = hub_mod.Hub(asr=FakeAsr(), tts=QuietTts(), brain=FakeBrain(),
                      modes=ModeStore(tmp_path / "mode.json"),
                      asr_config=ports.AsrConfig(model="test"),
                      settings=Settings(tmp_path / "settings.json"),
                      shortcuts=store)
    opens = Opens()
    monkeypatch.setattr(butlerd, "open_folder", opens)
    monkeypatch.setattr(butlerd, "build_hub", lambda cfg: hub)
    return store, sid, folder, opens


async def call(method: str, path: str):
    """`(status, payload)` from the real app over a test server."""
    from aiohttp.test_utils import TestClient, TestServer

    client = TestClient(TestServer(butlerd.make_app({})))
    await client.start_server()
    try:
        answer = await client.request(method, path)
        return answer.status, await answer.json()
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_open_shows_the_rows_own_folder(served):
    """AC-870: the platform opener gets the row's path and nothing else."""
    _, sid, folder, opens = served
    status, body = await call("POST", f"/api/project/{sid}/open")
    assert status == 200, body
    assert opens.calls == [str(folder)]
    assert body == {"opened": str(folder), "app": butlerd.FOLDER_APP}


def test_the_folder_app_word_follows_the_platform():
    """OF-5: the daemon names the program, the page names no OS."""
    import os
    assert butlerd.FOLDER_APP == ("Explorer" if os.name == "nt" else "Finder")


@pytest.mark.asyncio
async def test_an_unknown_id_is_404_and_opens_nothing(served):
    """AC-871 (OF-2): a request can only open a row the owner added."""
    _, _, _, opens = served
    status, body = await call("POST", "/api/project/nope/open")
    assert status == 404 and "nope" in body["error"], body
    assert opens.calls == []


@pytest.mark.asyncio
async def test_a_row_whose_folder_is_gone_is_400_and_opens_nothing(served):
    """AC-871: the row survives, the folder does not."""
    _, sid, folder, opens = served
    folder.rmdir()
    status, body = await call("POST", f"/api/project/{sid}/open")
    assert status == 400 and "error" in body, body
    assert opens.calls == []


@pytest.mark.asyncio
async def test_an_opener_failure_is_502_naming_the_reason(served):
    """AC-872: the failure reaches the caller, never a silent 200."""
    _, sid, folder, opens = served
    opens.boom = OSError("the shell said no")
    status, body = await call("POST", f"/api/project/{sid}/open")
    assert status == 502 and "the shell said no" in body["error"], body
    assert opens.calls == [str(folder)]


@pytest.mark.asyncio
async def test_a_paired_device_is_refused_and_opens_nothing(tmp_path,
                                                            monkeypatch):
    """AC-873 (OF-4): the gate refuses a device before the handler runs; the
    owner on this machine reaches the same row."""
    ip = _lan_or_skip()
    folder = tmp_path / "proj"
    folder.mkdir()
    opens = Opens()
    monkeypatch.setattr(butlerd, "open_folder", opens)
    hub = _hub(tmp_path, monkeypatch)
    sid = hub.shortcuts.upsert("", str(folder), "Proj").id
    assert ("POST", "/api/project/{id}/open") in access.OWNER_ONLY
    async with _Three(hub, monkeypatch, main_host=ip) as three:
        device = await three.who(hub_mod.MAIN)
        status, headers, _ = await _send(
            three, hub_mod.MAIN, "POST", f"/api/project/{sid}/open", device)
        assert status == 403 and headers.get(GATE) == "refused"
        assert opens.calls == []
        status, _, _ = await _send(
            three, hub_mod.LOCAL, "POST", f"/api/project/{sid}/open")
        assert status == 200
        assert opens.calls == [str(folder)]


@pytest.mark.asyncio
async def test_shortcuts_carries_the_folder_app(served):
    """AC-874 (OF-5): the page reads the word from the daemon."""
    status, body = await call("GET", "/api/shortcuts")
    assert status == 200, body
    assert body["folder_app"] == butlerd.FOLDER_APP


@pytest.mark.asyncio
async def test_a_saved_answer_keeps_the_folder_app(served):
    """The page replaces its state with the DELETE answer, so that answer
    carries the word too or "Open in <app>" would vanish after a save."""
    store, _, _, _ = served
    other = store.upsert("", str(REPO), "Other").id
    status, body = await call("DELETE", f"/api/shortcuts/{other}")
    assert status == 200, body
    assert body["folder_app"] == butlerd.FOLDER_APP


def _code_only(source: str) -> str:
    """The JS with comments removed, so a pin means the code (test/AGENTS.md)."""
    return re.sub(r"//[^\n]*|/\*.*?\*/", "", source, flags=re.S)


def test_the_project_menu_offers_open_and_copy_path():
    """AC-874: `projectControls` posts to the open route and offers Copy path."""
    source = (REPO / "web" / "app.js").read_text(encoding="utf-8")
    start = source.index("function projectControls(")
    end = source.index("\nfunction ", start + 1)
    body = _code_only(source[start:end])
    # The route lives in `openFolder`, shared with the command palette
    # (docs/command-palette.md CP-8).
    assert "openFolder(row)" in body
    opener = source.index("async function openFolder(")
    route = _code_only(source[opener:source.index("\n}", opener)])
    assert "/api/project/" in route and "/open" in route
    assert "Copy path" in body
    assert "folder_app" in body


# --------------------------------------------------------------------------- #
# Review 2026-11-06 -- the opener itself, both platforms (D-13)
# --------------------------------------------------------------------------- #
def test_windows_opens_through_shellexecute(monkeypatch):
    from types import SimpleNamespace
    seen = []
    monkeypatch.setattr(butlerd, "os", SimpleNamespace(
        name="nt", startfile=seen.append))
    butlerd.open_folder("C:/x")
    assert seen == ["C:/x"]


@pytest.mark.parametrize("code", [0, 1])
def test_mac_opens_through_open_and_reads_its_exit_code(monkeypatch, code):
    from types import SimpleNamespace
    calls = []

    def run(argv, **kw):
        calls.append((argv, kw))
        return SimpleNamespace(returncode=code, stderr=b"no such folder")

    monkeypatch.setattr(butlerd, "os", SimpleNamespace(name="posix"))
    monkeypatch.setattr(butlerd.subprocess, "run", run)
    if code:
        with pytest.raises(OSError, match="no such folder"):
            butlerd.open_folder("/Users/x")
    else:
        butlerd.open_folder("/Users/x")
    assert calls[0][0] == ["open", "/Users/x"]
    assert calls[0][1]["timeout"] == 10


def test_open_cannot_be_double_clicked_into_two_windows():
    """Review 2026-11-06: the button is disabled for `LAUNCH_COOLDOWN_MS`
    after a click, like the agent buttons (AC-147)."""
    source = (REPO / "web" / "app.js").read_text(encoding="utf-8")
    start = source.index("function projectControls(")
    end = source.index("\nfunction ", start + 1)
    body = _code_only(source[start:end])
    handler = body[body.index("open.onclick"):body.index("tools.append(open)")]
    assert "open.disabled = true" in handler
    assert "LAUNCH_COOLDOWN_MS" in handler
