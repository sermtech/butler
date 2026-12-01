"""The PAGE half of the live translator (docs/live-translator.md 18.6.7,
AC-824, AC-826, AC-831..AC-835, AC-837, AC-842, AC-843, AC-846). GREP GATES,
in the shape of `test_terminal_page.py`: nothing here executes
`web/translator.js`. The daemon half is `test_translator_*.py`; the pixels
and the wire need a real browser against a scratch daemon
(`test/manual/probe_translator.py`).

Nothing in this file writes down a frame name or a setting key: frames are
read off `plan.md` 4.3 (`test_protocol_doc._documented`), keys off the
daemon's own schema (`daemon.settings.SCHEMA`), ids off 18.6.7's list as the
spec froze it.
"""
import re
from pathlib import Path

import pytest

from daemon.settings import SCHEMA
from test_protocol_doc import _documented

ROOT = Path(__file__).resolve().parents[1]
TR = ROOT / "web" / "translator.js"
APP = ROOT / "web" / "app.js"
INDEX = ROOT / "web" / "index.html"
SPEC = ROOT / "docs" / "live-translator.md"


def _strip_comments(js: str) -> str:
    js = re.sub(r"/\*.*?\*/", "", js, flags=re.S)
    return re.sub(r"(?m)^\s*//.*$|(?<=[;{}),])\s*//.*$", "", js)


def _fn_body(source: str, name: str) -> str:
    m = re.search(r"function\s+" + re.escape(name) + r"\s*\([^)]*\)\s*\{",
                  source)
    assert m, f"no `function {name}(...)` declaration found"
    depth = 0
    for i in range(m.end() - 1, len(source)):
        if source[i] == "{":
            depth += 1
        elif source[i] == "}":
            depth -= 1
            if depth == 0:
                return source[m.end() - 1:i + 1]
    raise AssertionError(f"unbalanced braces reading function {name}")


@pytest.fixture(scope="module")
def tr():
    assert TR.exists(), "web/translator.js does not exist"
    return _strip_comments(TR.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def app():
    return _strip_comments(APP.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def index():
    return INDEX.read_text(encoding="utf-8")


def _element(markup: str, el_id: str) -> str:
    """The opening tag of the element with this id."""
    m = re.search(r"<[a-z]+[^>]*\bid=\"" + re.escape(el_id) + r"\"[^>]*>",
                  markup)
    assert m, f"#{el_id} is not in index.html"
    return m.group(0)


# -- 18.6.7: the module's shape and the view's ids -------------------------- #

def test_the_module_is_mounted_in_the_automations_shape(tr, app):
    assert "export function mountTranslator(env)" in tr
    ret = re.search(r"return \{([^}]*)\};\s*\}\s*$", tr.strip(), re.S)
    assert ret, "mountTranslator does not end by returning its API"
    api = ret.group(1)
    for name in ("open", "close", "isOpen", "onFrame"):
        assert re.search(r"\b" + name + r"\b", api), f"no `{name}` in the API"
    assert 'import { mountTranslator } from "./translator.js";' in app
    assert "mountTranslator({" in app


def test_every_frozen_id_is_in_the_markup(index):
    spec = SPEC.read_text(encoding="utf-8")
    sec = spec[spec.index("#### 18.6.7"):spec.index("#### 18.6.8")]
    ids = set(re.findall(r"`#(tr[A-Za-z]+)`", sec))
    assert {"trView", "trLive", "trRemember"} <= ids, (
        f"the spec's id list was not read: {sorted(ids)}")
    for el in sorted(ids):
        assert f'id="{el}"' in index, f"#{el} (18.6.7) is not in index.html"
    assert "hidden" in _element(index, "trView"), "the view ships open"


def test_the_view_sits_in_the_conversation_column(index):
    """The #tasksPage precedent (18.2): an in-page view, never a new URL,
    which would kill the microphone, the socket and playback."""
    css = index[index.index("<style>"):index.index("</style>")]
    assert re.search(r"\.app:has\(> #trView:not\(\[hidden\]\)\) > \.col "
                     r"\{ visibility: hidden; \}", css)
    assert re.search(r"#trView \{[^}]*grid-column: 2; grid-row: 2;", css)
    view = index.index('id="trView"')
    assert index.index('id="tasksPage"') < view < index.index(
        'id="filesPanel"'), "the view is not a child of .app beside the Tasks page"


# -- AC-824, AC-826, AC-41: the entry shows only when the daemon says so ---- #

def test_the_entry_ships_hidden_and_shows_only_from_the_served_block(tr, index):
    assert "hidden" in _element(index, "translatorBtn"), (
        "the Translator entry is drawn before the daemon has said it is on")
    writes = re.findall(r'\$\("translatorBtn"\)\.hidden = ([^;]+);', tr)
    assert writes == ["!served.on"], (
        f"the entry's visibility has another writer or another source: {writes}")


def test_the_page_names_no_translator_setting(tr, app, index):
    """AC-41: the page learns "on" from `ready.translator` / the
    `translator` frame, never from a setting's name."""
    keys = [s.key for s in SCHEMA if s.group == "translator"]
    assert len(keys) >= 6, f"the translator group was not read: {keys}"
    for key in keys:
        for name, src in (("translator.js", tr), ("app.js", app),
                          ("index.html", index)):
            assert key not in src, f"{name} names the setting {key!r} (AC-41)"


def test_no_browser_storage_and_no_markup_sink(tr):
    for banned in ("localStorage", "sessionStorage", "indexedDB", "caches.",
                   "innerHTML", "outerHTML", "insertAdjacentHTML"):
        assert banned not in tr, f"translator.js uses {banned}"


# -- plan.md 4.3: every frame the view speaks is a documented frame --------- #

def test_the_frames_sent_are_plan_4_3_inbound_frames(tr):
    inbound, _built, _later = _documented()
    sent = set(re.findall(r'\btype: "([a-z_]+)"', tr))
    assert {"translator_side", "translator_redo", "translator_exit",
            "translator_speech", "translate_result"} <= sent, sorted(sent)
    assert sent <= inbound, f"undocumented frames sent: {sent - inbound}"


def test_the_frames_routed_to_the_view_are_plan_4_3_outbound_frames(tr, app):
    _inbound, built, _later = _documented()
    routed = set(re.findall(r'"([a-z_]+)"', _fn_body(app, "isTranslatorFrame")
                            ))
    assert {"translation", "translator_caption", "translator_failed",
            "translate_request", "translator_state", "translator_ended",
            "translator"} <= routed, f"18.6.7's routing is incomplete: {routed}"
    assert routed <= built, f"routed frames not in plan.md 4.3: {routed - built}"
    handled = set(re.findall(r'case "([a-z_]+)":', _fn_body(tr, "onFrame")))
    assert routed <= handled, f"routed but not handled: {routed - handled}"


def test_the_page_decides_no_end_of_speech(tr):
    """AC-111, AC-843: the detector starts a capture; the daemon ends it."""
    for banned in ('"capture_end_hint"', '"stop"', '"final"'):
        assert banned not in tr, f"translator.js sends or fakes {banned}"


# -- AC-843: the speech detector is vad.js's frozen interface, fed served
#    numbers --------------------------------------------------------------- #

def test_the_detector_is_vad_js_with_the_daemons_numbers(tr):
    assert 'import { createSpeechDetector } from "./vad.js";' in tr
    call = re.search(r"createSpeechDetector\(\{(.*?)\}\)", tr, re.S)
    assert call, "createSpeechDetector is never called"
    args = call.group(1)
    for want in ("det.model", "det.threshold", "det.min_speech_ms", "onFire"):
        assert want in args, f"the detector is not given {want}"
    assert not re.search(r"\b0?\.\d+\b|\b96\b", args), (
        f"the detector has a number of its own: {args}")
    fire = _fn_body(tr, "onSpeech")
    assert "env.beginPreroll(" in fire and 'type: "translator_speech"' in fire
    assert fire.index("env.beginPreroll(") < fire.index("translator_speech")


def test_one_onnxruntime_run_at_a_time(tr, app):
    """The wake feed and the speech detector share one runtime; their runs
    interleaved broke it within 30 s (MEASURED 2026-11-24, web/AGENTS.md)."""
    assert "onOrtLane(() => (w === wake ? w.feed(f) : null))" in _fn_body(app, "pumpWake")
    assert "env.ortLane(() => (d === detector ? d.push(f) : null))" in _fn_body(tr, "hear")
    assert "env.ortLane(() => createSpeechDetector(" in _fn_body(tr, "syncDetector")
    assert not re.search(r"(?<!=> \(d === detector \? )d(etector)?\.push\(", tr), (
        "a detector run outside the lane")


def test_the_lookback_excludes_the_speech_that_fired(app):
    """18.6.4: lookback = ring bytes before (fire - min_speech_ms)."""
    body = _fn_body(app, "beginPreroll")
    assert "voicedMs" in body and "MIC_BYTES_PER_MS" in body


# -- AC-831, AC-832: the side buttons and redo ------------------------------ #

def test_a_side_button_sends_the_next_phrase_and_paints_from_the_daemon(tr):
    side = _fn_body(tr, "pressSide")
    assert 'type: "translator_side"' in side
    assert "aria-pressed" not in side, "the press paints itself (AC-831)"
    state = re.search(r'case "translator_state":(.*?)break;\s*case', tr, re.S)
    assert state and "forced = m.next" in state.group(1), (
        "the side buttons do not paint from the daemon's translator_state")


def test_redo_names_the_last_pair_only(tr):
    redo = _fn_body(tr, "pressRedo")
    assert 'type: "translator_redo"' in redo
    assert "last.msg" in redo


# -- AC-833: close ends the session; the daemon's ending leaves the view ---- #

def test_close_sends_exit_and_the_ending_leaves_the_view(tr, app):
    exit_ = _fn_body(tr, "exit")
    assert 'type: "translator_exit"' in exit_ and "env.leave()" in exit_
    ended = re.search(r'case "translator_ended":(.*?)break;', tr, re.S)
    assert ended and "env.leave()" in ended.group(1)
    leave = _fn_body(app, "leaveTranslator")
    assert leave.index("translator.close()") < leave.index("backToCurrent()")
    back = _fn_body(app, "backToCurrent")
    assert '"/api/session/current"' in back and "loadSession(" in back


def test_escape_closes_the_view_in_the_tasks_pages_first_place(app):
    m = re.search(r'if \(e\.key === "Escape"\) \{(.*?)\n  \}', app, re.S)
    assert m, "no global Escape block"
    first = m.group(1).strip().splitlines()
    first = next(ln for ln in first if ln.strip().startswith("if ("))
    # Settings open over the view take Escape before it (review finding 5).
    assert "automations.isOpen() || (translator.isOpen() && !panelOpen())" in first, first
    body = _fn_body(app, "closeColumnPage")
    assert "translator.exit()" in body and "automations.closePage()" in body


# -- AC-826: birth in the current project, declared, then opened ----------- #

def test_the_birth_declares_the_chat_before_opening_the_view(app):
    body = _fn_body(app, "startTranslator")
    assert '"/api/session/new"' in body
    assert 'kind: "translator"' in body and "currentProjectId()" in body
    assert body.index("setLiveChat(") < body.index("translator.open(")
    opened = _fn_body(app, "openChat")
    assert "translator.open(" in opened, (
        "a translator chat opened from the list does not open the view")


# -- AC-834: the per-chat memory switch is the daemon's ---------------------- #

def test_the_remember_switch_posts_and_paints_from_the_answer(tr):
    body = _fn_body(tr, "pressRemember")
    assert '"/api/chats/"' in body and '"/memory"' in body
    assert "remember:" in body
    assert "origin.memory" in body, "the switch paints from the press"


# -- AC-842: device mode, no fallback, no storage --------------------------- #

def test_device_mode_loads_only_what_the_daemon_serves(tr):
    assert not re.search(r"https?://", tr), "translator.js names a URL"
    assert "vendor/bergamot" not in tr and "/api/translator/model" not in tr, (
        "the engine's paths are written in the page, not served")
    assert "new Worker(cfg.worker)" in tr
    assert "cfg.models +" in tr


def test_a_device_that_cannot_translate_answers_every_request_with_error(tr):
    body = _fn_body(tr, "answerRequest")
    assert 'type: "translate_result"' in body
    assert "error:" in body and "text:" in body
    assert "say(" in body, "a load failure is not shown (AC-842)"


# -- review 2026-11-24: the fixes, pinned --------------------------------------- #

def test_a_dropped_speech_start_rearms_the_detector(app):
    """Finding 1 (walked in probe_translator.py phase D): every way the
    pre-roll goes -- refused, timed out, overflowed, cut -- re-arms, and only
    an ACCEPTED one (flushed) does not."""
    drop = _fn_body(app, "discardPreroll")
    assert "if (trSpeechPending) translator.rejected();" in drop
    flush = _fn_body(app, "flushPreroll")
    assert flush.index("trSpeechPending = false") < flush.index("discardPreroll()")


def test_every_typed_final_may_end_on_its_translation(app):
    """Finding 2 (walked in phase C): the mark is set for every typed final,
    so a translator chat opened as an ordinary one still re-arms."""
    assert "typedTrTurn = m.turn;" in app
    assert "typedTrTurn = translator.isOpen()" not in app


def test_the_tasks_page_covers_the_view(tr, app):
    """Finding 4 (walked in phase D)."""
    assert "covered: automations.isOpen()" in _fn_body(app, "translatorView")
    assert "v.covered" in _fn_body(tr, "canHear")


def test_leaving_drops_a_speech_start_in_flight(app):
    """Finding 6."""
    body = _fn_body(app, "leaveTranslator")
    assert "pendingWake && trSpeechPending" in body
    assert "clearTimeout(wakeTimer)" in body and "discardPreroll()" in body


def test_the_wake_word_creates_and_releases_on_the_lane(app):
    """Finding 7: creation, every close and every feed; a feed queued behind
    a release is dropped."""
    load = _fn_body(app, "loadWake")
    assert "onOrtLane(() => window.WakeWord.loadWakeWordDetector(" in load
    assert load.count("onOrtLane(() => det.close())") == 2
    assert "await det.close()" not in load
    assert "onOrtLane(() => old.close())" in _fn_body(app, "dropWake")
    assert "onOrtLane(() => (w === wake ? w.feed(f) : null))" in _fn_body(app, "pumpWake")


def test_device_mode_answers_with_its_own_engine(tr):
    """Finding 8: the request's engine is held across the awaits; a stopped
    engine fails every waiting request before the worker goes; the model
    buffers are transferred."""
    body = _fn_body(tr, "answerRequest")
    assert "const e = engine;" in body and "await e.ready" in body
    assert "engine.ready" not in body and "engine.rpc" not in body
    load = _fn_body(tr, "loadEngine")
    stop = load[load.index("e.stop = (err) => {"):]
    assert stop.index("failAll(err)") < stop.index("terminate()")
    assert "call([model, shortlist, vocab], \"loadTranslationModel\"" in load
    assert "postMessage({ id: seq, name, args }, transfer)" in load
    assert "old.stop(" in _fn_body(tr, "syncEngine")


def test_the_detector_is_one_per_generation_and_dropped_on_failure(tr):
    sync = _fn_body(tr, "syncDetector")
    assert "if (gen !== detectorGen) { releaseDetector(d); return; }" in sync
    assert "detectorGen += 1" in _fn_body(tr, "dropDetector")
    hear = _fn_body(tr, "hear")
    assert hear.index("dropDetector()") < hear.index("say(")


def test_a_talk_over_stops_the_voice_only_when_accepted(app):
    assert "stopPlayback()" not in _fn_body(app, "translatorPreroll")
    m = re.search(r'case "capture_start": \{(.*?)\n    \}', app, re.S)
    assert m and "trSpeechPending && state === SPEAK" in m.group(1)


def test_a_reconnect_rereads_the_open_view(app, tr):
    assert "translator.refresh();" in app
    body = _fn_body(tr, "refresh")
    assert '"/api/chats/"' in body and "fromRecord(d.messages)" in body
