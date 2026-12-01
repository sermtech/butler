"""The live translator's engine module (`docs/live-translator.md` 18.6.5,
18.6.9 E list): the pure helpers, the engine's lifetime and failure rules
over a fake serve script, and both directions on the real node child
(`slow`; skips loudly without node or the fetched model files).

The language cases use the daemon's own text detector (py3langid over
("en", "pt"), `dialogue._identifier`), read on this desk 2026-11-24:
"Sim." scores 0.50 (abstains), "Yes." 0.87, "Bom dia, como voce esta hoje?"
1.00 pt, "Good morning, how are you today?" 1.00 en.
"""
from __future__ import annotations

import asyncio
import shutil
import sys
import time
from pathlib import Path

import pytest

from daemon import translator as t
from daemon.settings import Settings

ABSTAINS = "Sim."                       # 0.50 < 0.70 [READ, above]
SURE_EN = "Good morning, how are you today?"
SURE_PT = "Bom dia, como voce esta hoje?"


# -- decide (AC-829) -------------------------------------------------------- #

def test_the_floor_is_the_measured_one():
    """AC-829: the floor is 0.70 (S4, section 9.4), not dialogue's 0.60."""
    assert t.LANGUAGE_FLOOR == 0.70
    assert t.LANGS == ("en", "pt")


@pytest.mark.parametrize("previous, expect", [("en", "pt"), ("pt", "en")])
def test_an_abstained_phrase_is_the_other_language_than_the_previous(previous, expect):
    """AC-829. Both directions, so a LATCH (keep the previous) and a fixed
    guess ("en" for "Sim.") each fail one of the two rows."""
    d = t.decide(ABSTAINS, previous, None)
    assert d.confidence is not None and d.confidence < t.LANGUAGE_FLOOR, d
    assert (d.src, d.tgt) == (expect, t.other(expect)), d


@pytest.mark.parametrize("text, previous, expect", [
    (SURE_EN, "en", "en"), (SURE_PT, "pt", "pt"),
    (SURE_EN, "pt", "en"), (SURE_PT, "en", "pt")])
def test_a_confident_phrase_keeps_its_own_language_whatever_came_before(text, previous, expect):
    """AC-829's other half: the abstain rule applies only below the floor."""
    d = t.decide(text, previous, None)
    assert d.confidence >= t.LANGUAGE_FLOOR, d
    assert (d.src, d.tgt) == (expect, t.other(expect)), d


def test_the_first_phrase_below_the_floor_keeps_the_guess():
    """18.6.5: no previous phrase -> the detector's guess, not an error."""
    d = t.decide("Yes.", None, None, floor=0.95)        # 0.87 < 0.95
    assert d.confidence < 0.95
    assert (d.src, d.tgt) == ("en", "pt"), d


def test_a_raised_floor_makes_a_confident_phrase_abstain():
    """The floor parameter is the one compared: "Yes." (0.87) is taken as is
    at 0.70 and flipped from previous at 0.95."""
    assert t.decide("Yes.", "en", None).src == "en"
    assert t.decide("Yes.", "en", None, floor=0.95).src == "pt"


@pytest.mark.parametrize("forced", ["en", "pt"])
def test_a_forced_side_wins_over_the_text_and_the_previous(forced):
    """AC-831: the side button decides; no confidence is claimed."""
    text = SURE_PT if forced == "en" else SURE_EN       # the text says otherwise
    d = t.decide(text, forced, forced)
    assert (d.src, d.tgt, d.confidence) == (forced, t.other(forced), None), d


# -- collapse_repeat (AC-838) ----------------------------------------------- #

@pytest.mark.parametrize("src, out, expect", [
    ("Sim.", "Yeah. Yeah. Yeah.", "Yeah."),                   # [MEASURED] 17
    ("Obrigado.", "Thank you. Thank you.", "Thank you."),     # [MEASURED] 17
    ("Sim.", "Yeah. yeah! Yeah", "Yeah."),        # case and end marks ignored
])
def test_one_sentence_answered_by_one_sentence_repeated_keeps_one_copy(src, out, expect):
    assert t.collapse_repeat(src, out) == expect


@pytest.mark.parametrize("src, out", [
    ("Sim.", "Yeah."),                                       # one copy already
    ("Sim.", "Yeah. Sure."),                                 # sentences differ
    ("Sim. Sim.", "Yes. Yes."),                    # the speaker said it twice
])
def test_anything_else_is_left_as_the_engine_wrote_it(src, out):
    assert t.collapse_repeat(src, out) == out


# -- clean, norm_key, sentences --------------------------------------------- #

def test_clean_drops_the_recognizers_unk_and_collapses_spaces():
    """Seen live: "aceitou agora<unk>" (spike clean_asr)."""
    assert t.clean("aceitou agora<unk>") == "aceitou agora"
    assert t.clean("  bom<unk>dia   tudo  bem ") == "bom dia tudo bem"
    assert t.clean("<unk>") == ""


def test_norm_key_ignores_case_punctuation_and_accents():
    assert t.norm_key("Dist\u00e2ncias.") == t.norm_key("distancias") == "distancias"
    assert t.norm_key("  Bom   dia!  ") == "bom dia"
    assert t.norm_key("Bom dia") != t.norm_key("Boa noite")


def test_sentences_split_after_each_end_mark():
    """18.6.5: after . ! ? or U+2026; a piece without an end mark stays."""
    text = "Eu fui. Voce veio? Que bom! Entao\u2026 e depois"
    assert t.sentences(text) == ["Eu fui.", "Voce veio?", "Que bom!",
                                 "Entao\u2026", "e depois"]
    assert t.sentences("  ") == []
    assert t.sentences("3.5 metros") == ["3.5 metros"]   # no space, no split


# -- PhraseCache ------------------------------------------------------------ #

def test_the_cache_keys_on_direction_and_the_normalized_text():
    c = t.PhraseCache()
    c.put("pt", "en", "Obrigado.", "Thank you.")
    assert c.get("pt", "en", "obrigado") == "Thank you."
    assert c.get("en", "pt", "Obrigado.") is None          # other direction
    assert c.get("pt", "en", "Obrigada.") is None


def test_the_cache_drops_the_least_recently_used():
    c = t.PhraseCache(cap=2)
    c.put("en", "pt", "one", "um")
    c.put("en", "pt", "two", "dois")
    assert c.get("en", "pt", "one") == "um"                # one is now newest
    c.put("en", "pt", "three", "tres")
    assert c.get("en", "pt", "two") is None
    assert c.get("en", "pt", "one") == "um"
    assert c.get("en", "pt", "three") == "tres"




# -- the engine child (18.6.5, finding 11) ---------------------------------- #
#
# Driven through a FAKE serve script (`test/assets/translator/fake_serve.py`,
# the real script's protocol) so each failure mode is cheap and exact; the
# real node child runs in the `slow` test at the end. Every await has a
# deadline (`until`, `within`): a missing wake-up FAILS naming what did not
# arrive, it never hangs (test/AGENTS.md).

FAKE = Path(__file__).parent / "assets" / "translator" / "fake_serve.py"
WAIT_S = 10.0


async def until(predicate, what: str, timeout: float = WAIT_S) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out waiting for {what}")
        await asyncio.sleep(0.02)


async def within(aw, what: str, timeout: float = WAIT_S):
    try:
        return await asyncio.wait_for(aw, timeout)
    except asyncio.TimeoutError:
        raise AssertionError(f"timed out waiting for {what}") from None


async def outcome(aw, what: str):
    """The awaitable's result, or the exception it raised, under a deadline."""
    try:
        return await within(aw, what)
    except AssertionError:
        raise
    except BaseException as e:                      # noqa: BLE001
        return e


class _Spawns:
    """Points the engine at the fake and records every child it starts: the
    models folder each `serve_argv` call got, and every `Popen` handed to
    `childproc.assign` (AC-36: assigned right after the spawn)."""

    def __init__(self, monkeypatch, mode: str, delay: float = 0.0):
        self.dirs: list[Path] = []
        self.procs: list = []
        real_assign = t.childproc.assign

        def argv(models_dir):
            self.dirs.append(models_dir)
            return [sys.executable, "-u", str(FAKE), "--mode", mode,
                    "--delay", str(delay), "--models", str(models_dir)]

        def assign(proc):
            self.procs.append(proc)
            return real_assign(proc)
        monkeypatch.setattr(t, "serve_argv", argv)
        monkeypatch.setattr(t.childproc, "assign", assign)

    def alive(self) -> list:
        return [p for p in self.procs if p.poll() is None]


def _settings(tmp_path, **values) -> Settings:
    s = Settings(tmp_path / "settings.json")
    s.update(values)
    return s


async def _settle(e: t.Engine) -> None:
    """Every switch the engine scheduled has run."""
    await asyncio.sleep(0)
    while e._tasks:
        await within(asyncio.gather(*list(e._tasks)), "the scheduled switches")
        await asyncio.sleep(0)            # the done callbacks that empty the set


async def _running(tmp_path, monkeypatch, mode: str, delay: float = 0.0):
    spawns = _Spawns(monkeypatch, mode, delay)
    states: list[str] = []
    e = t.Engine(models_dir=tmp_path / "models",
                 on_state=lambda: states.append(e.state))
    e.attach(_settings(tmp_path, translator_enabled=True))
    await until(lambda: e.state == "ready", f"the {mode} child to be ready")
    return e, spawns, states


def test_the_shipped_bounds_are_the_contracts():
    """18.6.5. Tests below shorten these; this pins the shipped values
    (test/AGENTS.md: shorten a constant only beside this assertion)."""
    assert (t.READY_S, t.START_WAIT_S, t.ENGINE_TIMEOUT_S, t.MAX_RESTARTS) == (
        60, 3, 5, 3)
    assert t.SWITCH_KEYS == ("translator_enabled", "translator_where")


@pytest.mark.asyncio
async def test_the_child_runs_only_while_on_and_on_the_desk(tmp_path, monkeypatch):
    """18.6.5: the child runs while `translator_enabled` and `translator_where
    == "desk"`; `attach` and the setting listener never wait on it; every
    state change calls `on_state`; the engine's own models folder reaches the
    child (18.6.12); `stop()` is idempotent and leaves no child."""
    spawns = _Spawns(monkeypatch, "ok")
    states: list[str] = []
    e = t.Engine(models_dir=tmp_path / "models",
                 on_state=lambda: states.append(e.state))
    settings = _settings(tmp_path)
    e.attach(settings)                                  # off: nothing starts
    await _settle(e)
    assert (e.state, spawns.procs) == ("off", [])
    with pytest.raises(t.TranslateError, match="the translation engine is off"):
        await e.translate("Good morning.", "en", "pt")
    try:
        settings.set("translator_enabled", True)
        assert e.state == "off"                         # nothing awaited yet
        await until(lambda: e.state == "ready", "ready after switching on")
        assert spawns.dirs == [tmp_path / "models"]
        assert len(spawns.alive()) == 1
        assert await within(e.translate("abc", "en", "pt"), "a reply") == "1:cba"

        settings.set("translator_where", "device")      # the phone translates
        await _settle(e)
        assert e.state == "off" and spawns.alive() == []
        with pytest.raises(t.TranslateError, match="is off"):
            await e.translate("abc", "en", "pt")
        assert states == ["starting", "ready", "off"]

        settings.set("translator_where", "desk")
        await until(lambda: e.state == "ready", "ready on the desk again")
        assert len(spawns.procs) == 2
    finally:
        await e.stop()
        await e.stop()
    assert e.state == "off" and spawns.alive() == []


@pytest.mark.asyncio
async def test_the_engines_own_error_and_a_bad_pair_are_loud(tmp_path, monkeypatch):
    """AC-837: the engine's error text is the TranslateError; a pair the
    engine has no model for is refused before anything is sent."""
    e, spawns, _ = await _running(tmp_path, monkeypatch, "error")
    try:
        with pytest.raises(t.TranslateError, match="fake engine error"):
            await within(e.translate("abc", "en", "pt"), "the error reply")
        with pytest.raises(t.TranslateError, match="en->en"):
            await e.translate("abc", "en", "en")
        assert e.state == "ready"                       # an answer, not a death
    finally:
        await e.stop()


@pytest.mark.asyncio
async def test_a_dead_child_fails_every_queued_and_in_flight_request(tmp_path, monkeypatch):
    """18.6.5 (finding 11): on child death EVERY queued and in-flight future
    gets TranslateError("the translation engine stopped: <tail>"), the caption
    slot is emptied and the state is `failed`. A future left pending is a
    turn holding the microphone forever (D-1)."""
    e, spawns, states = await _running(tmp_path, monkeypatch, "die", delay=0.5)
    try:
        jobs = [asyncio.ensure_future(e.translate("one", "en", "pt"))]
        await asyncio.sleep(0.1)                        # "one" is in flight
        jobs += [asyncio.ensure_future(e.translate("two", "pt", "en")),
                 asyncio.ensure_future(e.translate("three", "en", "pt")),
                 asyncio.ensure_future(e.translate("live", "en", "pt",
                                                   caption=True))]
        got = [await outcome(j, f"request {i} to end")
               for i, j in enumerate(jobs)]
        for i, r in enumerate(got):
            assert isinstance(r, t.TranslateError), (i, r)
            assert "the translation engine stopped" in str(r), (i, r)
            assert "fatal: the fake engine died" in str(r), (i, r)
        assert e.state == "failed" and "fake engine died" in e.problem
        assert states[-1] == "failed"
        await until(lambda: spawns.alive() == [], "the dead child to be reaped")
    finally:
        await e.stop()


@pytest.mark.asyncio
async def test_a_request_past_the_timeout_kills_the_child(tmp_path, monkeypatch):
    """18.6.5: ENGINE_TIMEOUT_S per request; on expiry the child is killed and
    the request fails loudly."""
    monkeypatch.setattr(t, "ENGINE_TIMEOUT_S", 0.5)
    e, spawns, _ = await _running(tmp_path, monkeypatch, "hang")
    try:
        started = time.monotonic()
        r = await outcome(e.translate("abc", "en", "pt"), "the timeout")
        assert isinstance(r, t.TranslateError) and "stopped" in str(r), r
        assert time.monotonic() - started < 3
        assert e.state == "failed"
        await until(lambda: spawns.alive() == [], "the hung child to be killed")
    finally:
        await e.stop()


@pytest.mark.asyncio
async def test_translate_while_starting_gives_up_after_START_WAIT_S(tmp_path, monkeypatch):
    """18.6.5: no turn waits longer than START_WAIT_S on a starting engine;
    a child that never says ready is killed after READY_S."""
    monkeypatch.setattr(t, "START_WAIT_S", 0.3)
    monkeypatch.setattr(t, "READY_S", 1.5)
    spawns = _Spawns(monkeypatch, "never_ready")
    e = t.Engine(models_dir=tmp_path / "models")
    e.attach(_settings(tmp_path, translator_enabled=True))
    try:
        await until(lambda: e.state == "starting", "the start")
        started = time.monotonic()
        with pytest.raises(t.TranslateError,
                           match="the translation engine is still starting"):
            await within(e.translate("abc", "en", "pt"), "the start bound")
        assert 0.25 <= time.monotonic() - started < 1.2
        await until(lambda: e.state == "failed", "READY_S to expire")
        assert "ready" in e.problem
        await until(lambda: spawns.alive() == [], "the silent child to be killed")
    finally:
        await e.stop()


@pytest.mark.asyncio
async def test_a_final_overtakes_a_queued_caption(tmp_path, monkeypatch):
    """18.6.5: finals are a FIFO served first; a caption is sent only when no
    final waits. The fake numbers requests in the order it received them."""
    e, _, _ = await _running(tmp_path, monkeypatch, "ok", delay=0.3)
    try:
        first = asyncio.ensure_future(e.translate("a", "en", "pt"))
        await asyncio.sleep(0.1)                        # "a" is in flight
        caption = asyncio.ensure_future(
            e.translate("c", "en", "pt", caption=True))
        await asyncio.sleep(0)
        final = asyncio.ensure_future(e.translate("f", "pt", "en"))
        got = [await within(j, "a reply") for j in (first, final, caption)]
        assert got == ["1:a", "2:f", "3:c"]
    finally:
        await e.stop()


@pytest.mark.asyncio
async def test_a_replaced_caption_raises_superseded(tmp_path, monkeypatch):
    """18.6.5: the caption slot is latest-wins; the one replaced before it was
    sent raises Superseded and is never sent."""
    e, _, _ = await _running(tmp_path, monkeypatch, "ok", delay=0.3)
    try:
        first = asyncio.ensure_future(e.translate("a", "en", "pt"))
        await asyncio.sleep(0.1)
        old = asyncio.ensure_future(e.translate("old", "en", "pt", caption=True))
        await asyncio.sleep(0)
        new = asyncio.ensure_future(e.translate("new", "en", "pt", caption=True))
        assert isinstance(await outcome(old, "the replaced caption"),
                          t.Superseded)
        assert await within(first, "the final") == "1:a"
        assert await within(new, "the newer caption") == "2:wen"
    finally:
        await e.stop()


@pytest.mark.parametrize("key, away, back", [
    ("translator_enabled", False, True), ("translator_where", "device", "desk")])
@pytest.mark.asyncio
async def test_restarts_stop_at_MAX_RESTARTS_and_reset_on_off_and_on(tmp_path, monkeypatch, key, away, back):
    """18.6.5: a dead child restarts lazily from the next translate(), at most
    MAX_RESTARTS times; switching the translator off and on again (either
    key) resets the count."""
    spawns = _Spawns(monkeypatch, "die")
    e = t.Engine(models_dir=tmp_path / "models")
    settings = _settings(tmp_path, translator_enabled=True)
    e.attach(settings)

    async def dies():
        r = await outcome(e.translate("abc", "en", "pt"), "the request to end")
        assert isinstance(r, t.TranslateError), r
        return r
    try:
        await until(lambda: e.state == "ready", "the first start")
        for n in range(t.MAX_RESTARTS + 1):            # the start + 3 restarts
            await dies()
            assert e.state == "failed"
            assert len(spawns.procs) == n + 1
        r = await dies()                               # no 5th child
        assert len(spawns.procs) == t.MAX_RESTARTS + 1
        assert "fake engine died" in str(r)
        settings.set(key, away)
        await _settle(e)
        assert e.state == "off"
        settings.set(key, back)
        await until(lambda: e.state == "ready", "the start after off and on")
        await dies()
        await dies()                                   # a restart is allowed again
        assert len(spawns.procs) == t.MAX_RESTARTS + 3
    finally:
        await e.stop()
    assert spawns.alive() == []


@pytest.mark.asyncio
async def test_start_and_stop_are_serialized(tmp_path, monkeypatch):
    """18.6.5: `_switch` serializes start and stop. A switch-on still spawning
    when the translator is switched off must not leave a child behind: the
    stop waits for the spawn, then kills what it made."""
    spawns = _Spawns(monkeypatch, "ok")
    settings = _settings(tmp_path, translator_enabled=True)
    e = t.Engine(models_dir=tmp_path / "models")
    e.settings = settings
    try:
        on = asyncio.ensure_future(e.switch())
        await asyncio.sleep(0)                          # inside the spawn
        settings.set("translator_enabled", False)
        await within(e.switch(), "the switch off")
        await within(on, "the switch on")
        await asyncio.sleep(0.3)
        assert len(spawns.procs) == 1
        assert e.state == "off"
        await until(lambda: spawns.alive() == [], "no child left running")
    finally:
        await e.stop()


@pytest.mark.asyncio
async def test_a_stderr_flood_before_ready_does_not_block_the_child(tmp_path, monkeypatch):
    """18.6.5: stderr is drained continuously into a bounded tail, so a chatty
    child never blocks on a full pipe (1 MB before ready)."""
    e, _, _ = await _running(tmp_path, monkeypatch, "flood")
    try:
        assert await within(e.translate("abc", "en", "pt"), "a reply") == "1:cba"
        assert len(e._tail) <= 40
    finally:
        await e.stop()


# -- the real node child (slow) --------------------------------------------- #

REAL_FILES = (                     # the fetch script's list (18.6.5's table)
    "en-pt/model.enpt.intgemm.alphas.bin", "en-pt/lex.50.50.enpt.s2t.bin",
    "en-pt/vocab.enpt.spm", "pt-en/model.pten.intgemm.alphas.bin",
    "pt-en/lex.50.50.pten.s2t.bin", "pt-en/vocab.pten.spm",
    "engine/bergamot-translator-worker.js",
    "engine/bergamot-translator-worker.wasm", "engine/translator-worker.js",
    "engine/package.json")


def _real_engine_or_skip() -> None:
    if shutil.which("node") is None:
        pytest.skip("SKIPPED LOUDLY: node is not on PATH, so the real Bergamot "
                    "child cannot run (it needs Node 22 or later)")
    missing = [p for p in REAL_FILES if not (t.MODELS_DIR / p).is_file()]
    if missing:
        pytest.skip(f"SKIPPED LOUDLY: the Bergamot files are not fetched "
                    f"({len(missing)} missing under {t.MODELS_DIR}, first "
                    f"{missing[0]}); run python -X utf8 scripts/fetch-bergamot.py")


@pytest.mark.slow
@pytest.mark.asyncio
async def test_the_real_child_translates_both_directions(tmp_path):
    """The engine half of AC-827 on `serve.mjs` + Bergamot, and AC-838's raw
    case: "Sim." comes back as one sentence repeated, which `collapse_repeat`
    (the hub's step) cuts to one copy."""
    _real_engine_or_skip()
    e = t.Engine()
    e.attach(_settings(tmp_path, translator_enabled=True))
    try:
        await until(lambda: e.state in ("ready", "failed"), "the real engine",
                    timeout=t.READY_S)
        assert e.state == "ready", e.problem
        pt = await within(e.translate("The weather is cold today.", "en", "pt"),
                          "en->pt")
        en = await within(e.translate("Eu gosto de cafe com leite.", "pt", "en"),
                          "pt->en")
        assert "frio" in t.norm_key(pt) and "hoje" in t.norm_key(pt), pt
        assert "coffee" in t.norm_key(en) and "milk" in t.norm_key(en), en
        raw = await within(e.translate("Sim.", "pt", "en"), "Sim.")
        one = t.collapse_repeat("Sim.", raw)
        assert len(t.sentences(one)) == 1, (raw, one)
    finally:
        await e.stop()
