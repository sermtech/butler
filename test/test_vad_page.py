"""The translator's speech detector, `web/vad.js` (docs/live-translator.md
18.6.7; interface frozen in 18.6.12). GREP GATES: nothing here executes the
module. Its behaviour (fires once on speech, never on silence, again only
after `rearm`, `release` frees) is driven in a real browser by
`test/manual/probe_vad.py`.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
VAD = ROOT / "web" / "vad.js"
FETCH = ROOT / "scripts" / "fetch-models.py"


def _strip_comments(js: str) -> str:
    js = re.sub(r"/\*.*?\*/", "", js, flags=re.S)
    return re.sub(r"(?m)^\s*//.*$|(?<=[;{}),])\s*//.*$", "", js)


@pytest.fixture(scope="module")
def vad() -> str:
    return _strip_comments(VAD.read_text(encoding="ascii"))


def test_the_detector_is_ascii_with_no_control_bytes():
    """The project's ASCII rule, as bytes (a stray NUL once passed grep)."""
    bad = [i for i, b in enumerate(VAD.read_bytes())
           if b > 0x7E or (b < 0x20 and b not in (0x09, 0x0A, 0x0D))]
    assert bad == [], f"non-ASCII or control bytes at offsets {bad[:5]}"


def test_the_detector_keeps_nothing_in_browser_storage(vad):
    """AC-8, D-2: no browser storage of any kind."""
    for word in ("localStorage", "sessionStorage", "indexedDB", "caches."):
        assert word not in vad, f"web/vad.js uses {word}"


def test_the_detector_exports_exactly_the_frozen_name(vad):
    """18.6.12: the screen lane imports `createSpeechDetector` and nothing
    else; a second export would be a contract nobody froze."""
    exports = re.findall(r"\bexport\s+(?:async\s+)?(?:function|const|let|var|class)\s+(\w+)", vad)
    assert exports == ["createSpeechDetector"], exports
    assert not re.search(r"\bexport\s*(?:\{|default\b|\*)", vad), "an extra export form"
    sig = re.search(r"export\s+async\s+function\s+createSpeechDetector\s*\(\s*\{([^}]*)\}\s*\)", vad)
    assert sig, "createSpeechDetector must take one destructured options object"
    params = sorted(p.strip() for p in sig.group(1).split(","))
    assert params == sorted(["ort", "modelUrl", "threshold", "minSpeechMs", "onFire"]), params
    assert re.search(r"return\s*\{\s*push\s*,\s*rearm\s*,\s*release\s*\}\s*;", vad), \
        "the detector must return exactly {push, rearm, release}"


def test_the_detector_uses_the_ort_it_is_given_and_no_second_runtime(vad):
    """18.6.7: Silero runs on the page's onnxruntime 1.18, never a second
    runtime (iOS memory). The module imports nothing, reaches no global
    `ort`, loads no script and leaves `ort.env` to index.html."""
    assert not re.search(r"\bimport\b", vad), "web/vad.js must import nothing"
    for word in ("window", "globalThis", "self.", "document", "ort18/",
                 "ort.min", "ort.wasm", ".mjs", "ort.env", "createElement",
                 "importScripts", "fetch("):
        assert word not in vad, f"web/vad.js reaches {word!r}"
    assert "ort.InferenceSession.create(" in vad


def test_the_detector_model_is_fetched_with_its_pinned_hash():
    """18.6.7: `web/models/silero_vad_v5.onnx` with the spike's sha256, as a
    required (not optional) item of `scripts/fetch-models.py`."""
    src = FETCH.read_text(encoding="utf-8")
    m = re.search(r'Item\("web/models/silero_vad_v5\.onnx",\s*([^\n]+)\n\s*"([0-9a-f]{64})",'
                  r"\s*\n\s*(\w+)\)", src)
    assert m, "no required Item for web/models/silero_vad_v5.onnx"
    assert m.group(2) == "2623a2953f6ff3d2c1e61740c6cdb7168133479b267dfef114a4a3cc5bdd788f"
