"""The translator's settings half (docs/live-translator.md 18.6.1).

AC-824 (the group, off by default), AC-825 (desk by default), the STATIC
problem `Settings.translator_problem` and how `describe` serves it, the
inactive pass under Chat only, and the two spoken matchers the turn path
calls (`spoken_translator_exit`, `strip_wake_phrase`, AC-833). Each test
names the criterion and the failure it catches. Values are read off the
contract's table, which is the spec; lists the code already holds (the
groups, the wake words) are read off the code.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from daemon import settings  # noqa: E402
from daemon.settings import (BY_KEY, GROUPS, SCHEMA, Settings,  # noqa: E402
                             spoken_translator_exit, strip_wake_phrase)

KEYS = ("translator_enabled", "translator_where", "translator_pause",
        "translator_talk_over", "translator_captions", "translator_memory")

# The loaded engines' languages, in the shapes the hub hands over (18.6.1):
# the recognizer's `asr.info["languages"]` (locales) and
# `ports.voice_languages(tts.info)` (primary subtags).
PARAKEET = ["en"]
NEMOTRON = ["en-US", "es-ES", "fr-FR", "de-DE", "it-IT", "pt-BR", "nl-NL"]
BOTH_VOICES = ["en", "pt"]


# --------------------------------------------------------------------------- #
# The group and its six keys (AC-824, AC-825)
# --------------------------------------------------------------------------- #
def test_the_translator_group_sits_after_speech_with_no_stage():
    """AC-824. A group the sheet lists under Voice, right after Speech, and
    not a stage of the audio path (no stage, no headline)."""
    keys = list(GROUPS)
    assert keys.index("translator") == keys.index("tts") + 1
    assert keys[keys.index("translator") + 1] == "look"
    g = GROUPS["translator"]
    assert (g.label, g.stage, g.headline, g.section) == (
        "Translator", None, None, "voice")
    assert g.blurb == (
        "Butler as an interpreter between English and Portuguese, on its own "
        "screen: each phrase is spoken back in the other language and kept as "
        "a conversation. Nothing said there reaches the assistant or its "
        "tools.")
    assert not g.quick


def test_the_translator_is_off_by_default():
    """AC-824: a fresh install shows no translator entry and births none."""
    assert BY_KEY["translator_enabled"].default is False
    assert BY_KEY["translator_enabled"].kind == "bool"


def test_translation_runs_on_the_desk_by_default():
    """AC-825."""
    where = BY_KEY["translator_where"]
    assert where.default == "desk"
    assert where.choices == ("desk", "device")
    assert where.labels == {"desk": "This computer",
                            "device": "The phone or tablet"}


@pytest.mark.parametrize("key,kind,default,choices,labels", [
    ("translator_enabled", "bool", False, (), {}),
    ("translator_where", "choice", "desk", ("desk", "device"),
     {"desk": "This computer", "device": "The phone or tablet"}),
    ("translator_pause", "choice", "balanced",
     ("quick", "balanced", "patient"),
     {"quick": "Short", "balanced": "Medium", "patient": "Long"}),
    ("translator_talk_over", "bool", False, (), {}),
    ("translator_captions", "bool", True, (), {}),
    ("translator_memory", "bool", False, (), {}),
])
def test_every_key_is_the_contracts(key, kind, default, choices, labels):
    """18.6.1's table: kind, default, choices and labels, group
    `translator`, none quick, advanced or restart-flagged (all are read per
    turn or applied live)."""
    s = BY_KEY[key]
    assert (s.group, s.kind, s.default, s.choices, s.labels) == (
        "translator", kind, default, choices, labels)
    assert (s.quick, s.advanced, s.restart) == ("", False, False)


def test_the_group_holds_exactly_the_six_keys_in_order():
    assert tuple(s.key for s in SCHEMA if s.group == "translator") == KEYS


def test_labels_and_help_are_the_contracts_words():
    """18.6.1's wording, verbatim: the sheet prints these."""
    want = {
        "translator_enabled": (
            "Translator",
            "Shows a Translator screen that interprets a spoken conversation "
            "between English and Portuguese: each phrase is spoken back in "
            "the other language. Off by default. Needs a recognition model "
            "that understands both languages (Nemotron)."),
        "translator_where": (
            "Where translation runs",
            "Where the translating is done. This computer is the default. "
            "The phone or tablet translates in its own browser, which loads "
            "the translation files first; if it cannot, it says so and "
            "nothing is translated here instead. Recognition and the voice "
            "stay on this computer either way."),
        "translator_pause": (
            "Translator pause length",
            "How long a speaker may pause before their phrase is translated. "
            "Short answers soonest; Long gives time to think mid-sentence. A "
            "phrase picked up again quickly, before the voice starts, is "
            "joined to the one before."),
        "translator_talk_over": (
            "Talk over the voice",
            "Lets a speaker interrupt the translated voice: speech over it "
            "stops it and starts a new phrase. Off, the microphone waits "
            "while the voice plays, which is safer when the microphone can "
            "hear the speaker."),
        "translator_captions": (
            "Live captions",
            "Shows the translation on screen while the person is still "
            "speaking. A finished sentence is translated once and stays; the "
            "rest is updated as they talk."),
        "translator_memory": (
            "Remember translations",
            "Lets Butler's memory search read every translator conversation, "
            "old and new. Off, they are still listed and searchable in the "
            "chat list, but used as memory only when a conversation is opted "
            "in on its own."),
    }
    for key, (label, help_) in want.items():
        assert (BY_KEY[key].label, BY_KEY[key].help) == (label, help_), key


def test_the_recognition_model_help_no_longer_says_nemotron_refuses_auto():
    """18.0, D-12: the desk runs Nemotron under `language: auto`, so the
    `asr_model` help saying it "refuses Automatic" was stale prose."""
    assert "refuses" not in BY_KEY["asr_model"].help
    assert "Automatic" in BY_KEY["asr_model"].help


def test_a_fresh_store_reads_the_defaults(tmp_path):
    prefs = Settings(tmp_path / "settings.json")
    assert {k: prefs.get(k) for k in KEYS} == {
        "translator_enabled": False, "translator_where": "desk",
        "translator_pause": "balanced", "translator_talk_over": False,
        "translator_captions": True, "translator_memory": False}


# --------------------------------------------------------------------------- #
# The STATIC problem (18.6.1, findings 10 and 19)
# --------------------------------------------------------------------------- #
def _problem(recognizer, voices) -> str:
    return Settings(Path("unused.json")).translator_problem(recognizer, voices)


def test_nemotron_with_both_voices_is_no_problem():
    assert _problem(NEMOTRON, BOTH_VOICES) == ""


def test_an_english_only_recognizer_is_the_recognizer_line():
    """Parakeet cannot hear the Portuguese side."""
    assert _problem(PARAKEET, BOTH_VOICES) == \
        settings.TRANSLATOR_RECOGNIZER_PROBLEM


def test_an_empty_recognizer_list_is_trusted():
    """hub.py's rule: an adapter that reports no languages is trusted."""
    assert _problem([], BOTH_VOICES) == ""


def test_no_portuguese_voice_names_portuguese():
    assert _problem(NEMOTRON, ["en"]) == \
        settings.TRANSLATOR_VOICE_PROBLEM.format(label="Portuguese")


def test_no_english_voice_names_english():
    assert _problem(NEMOTRON, ["pt", "es"]) == \
        settings.TRANSLATOR_VOICE_PROBLEM.format(label="English")


def test_an_empty_voice_list_is_a_problem():
    """Unlike the recognizer, an engine with no voices cannot speak either
    side: both languages are named, English first."""
    out = _problem(NEMOTRON, [])
    assert out
    assert out.index("English") < out.index("Portuguese")


def test_the_recognizer_line_comes_before_the_voice_line():
    out = _problem(PARAKEET, ["en"])
    assert out.startswith(settings.TRANSLATOR_RECOGNIZER_PROBLEM)
    assert out.endswith(
        settings.TRANSLATOR_VOICE_PROBLEM.format(label="Portuguese"))


def test_a_portuguese_only_recognizer_is_also_the_recognizer_line():
    assert _problem(["pt-BR"], BOTH_VOICES) == \
        settings.TRANSLATOR_RECOGNIZER_PROBLEM


def test_describe_serves_the_problem_on_translator_enabled(tmp_path):
    """18.6.1: `problem` on `translator_enabled`, read through
    `languages_in_use` (set by `build_hub`), and "" when the store was built
    without engines."""
    prefs = Settings(tmp_path / "settings.json")

    def problem(store, key="translator_enabled"):
        return next(s["problem"] for s in store.describe()["settings"]
                    if s["key"] == key)

    assert prefs.languages_in_use is None
    assert problem(prefs) == ""
    prefs.languages_in_use = lambda: (PARAKEET, BOTH_VOICES)
    assert problem(prefs) == settings.TRANSLATOR_RECOGNIZER_PROBLEM
    # Only the switch carries it; no other row does.
    assert problem(prefs, "translator_where") == ""
    prefs.languages_in_use = lambda: (NEMOTRON, BOTH_VOICES)
    assert problem(prefs) == ""


def test_every_translator_key_is_inactive_under_chat_only(tmp_path):
    """18.6.1: Chat only keeps no conversations, so there is no translator
    screen; the keys stay stored and editable."""
    prefs = Settings(tmp_path / "settings.json")

    def inactive():
        return {s["key"]: s["inactive"] for s in prefs.describe()["settings"]
                if s["key"] in KEYS}

    assert prefs.get("brain_mode") == "endpoint"
    assert inactive() == {k: Settings.TRANSLATOR_UNDER_ENDPOINT for k in KEYS}
    prefs.set("brain_mode", "harness")
    assert inactive() == {k: "" for k in KEYS}
    prefs.set("brain_mode", "harness_only")
    assert inactive() == {k: "" for k in KEYS}
    # Still editable while inactive.
    prefs.set("brain_mode", "endpoint")
    prefs.set("translator_enabled", True)
    assert prefs.get("translator_enabled") is True


# --------------------------------------------------------------------------- #
# The spoken matchers (18.6.1, AC-833, finding 5)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("said,rest", [
    ("Hey Butler, parar tradu\u00e7\u00e3o.", "parar tradu\u00e7\u00e3o."),
    ("hey butler stop translating", "stop translating"),
    ("HEY BUTLER... Stop Translating!", "Stop Translating!"),
    ("Hey, Butler: what is this?", "what is this?"),
    ("hey jarvis bom dia", "bom dia"),
    ("Hey Butler.", ""),
    # Only ONE leading phrase is removed.
    ("hey butler hey butler hi", "hey butler hi"),
    # No leading wake phrase: unchanged, casing and all.
    ("Stop translating", "Stop translating"),
    ("Bom dia, hey butler", "Bom dia, hey butler"),
    ("hey there butler", "hey there butler"),
    ("hey butlers unite", "hey butlers unite"),
    ("", ""),
])
def test_strip_wake_phrase(said, rest):
    assert strip_wake_phrase(said) == rest


def test_strip_wake_phrase_covers_every_wake_word_on_or_off():
    """Read off the catalogue: a word set Off is still stripped, because a
    capture the page's detector opened can carry it either way."""
    for w in settings.WAKE_WORDS:
        assert strip_wake_phrase(f"{w.phrase.title()}, ola") == "ola", w.id


@pytest.mark.parametrize("said", [
    "stop translating",
    "STOP translating!",
    "Stop translating.",
    "parar traducao",
    "Parar tradu\u00e7\u00e3o",
    "Hey Butler, parar tradu\u00e7\u00e3o.",
    "hey butler stop translating",
    "Hey Jarvis... stop   translating",
])
def test_the_exit_phrase_ends_the_session(said):
    """AC-833: case and accents ignored, with or without a wake phrase."""
    assert spoken_translator_exit(said) is True


@pytest.mark.parametrize("said", [
    "stop translating that",
    "please stop translating",
    "hey butler stop",
    "parar",
    "traducao",
    "hey butler",
    "",
    "stop translation",
])
def test_anything_else_is_translated(said):
    """AC-833: a wake followed by anything else is translated; no fuzz."""
    assert spoken_translator_exit(said) is False


def test_the_exit_phrases_are_the_contracts():
    assert settings.SPOKEN_TRANSLATOR_EXIT == ("stop translating",
                                               "parar traducao")


# --------------------------------------------------------------------------- #
# The CALLER (D-18): `build_hub` wires `languages_in_use` to the LOADED
# engines, so the served problem follows them
# --------------------------------------------------------------------------- #
class _Recognizer:
    """A loaded recognizer as `languages_in_use` reads it: `info` only."""

    def __init__(self, languages):
        self.info = {"arch": "stub", "languages": list(languages)}


def test_build_hub_serves_the_loaded_engines_problem(tmp_path, monkeypatch):
    """18.6.1: `build_hub` sets `languages_in_use`, so `describe` reads the
    hub's recognizer and voice engine. The fakes are trusted (no recognizer
    list, voices in both languages); an English-only recognizer swapped in
    is the recognizer line, with no restart of the store."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_library_voice import _harness_hub
    hub = _harness_hub(tmp_path, monkeypatch)

    def problem():
        return next(s["problem"] for s in hub.settings.describe()["settings"]
                    if s["key"] == "translator_enabled")

    assert hub.settings.languages_in_use is not None, (
        "build_hub never wired languages_in_use: the page is told nothing")
    assert problem() == ""
    hub.asr = _Recognizer(PARAKEET)
    assert problem() == settings.TRANSLATOR_RECOGNIZER_PROBLEM
    hub.asr = _Recognizer(NEMOTRON)
    assert problem() == ""
