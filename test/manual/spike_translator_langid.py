"""SPIKE S4 for `docs/live-translator.md`: which way should a phrase go?

Not a test -- nothing asserts, and `manual/` is excluded by `pytest.ini`.

    .venv\\Scripts\\python.exe -X utf8 test\\manual\\spike_translator_langid.py
        --data E:/Butler-Spike/translator

Reads `audio.json`. Every decision goes through the daemon's own
`dialogue.detect_language` (floor `DETECT_MIN_CONFIDENCE`), on the
RECOGNIZER's text, never the reference.

A short reply is scored in two contexts, because the two abstention rules
fail in opposite ones:
- ALTERNATING: the phrase before it was the other language (the guest
  answers the owner). Typical of an interpreted conversation.
- CONTINUATION: the phrase before it was the same language (one person says
  two things in a row).
Rules on abstention: LATCH keeps the previous language (what the chat does,
`docs/language-auto.md` 4.2); OTHER takes the opposite of the previous.
A confident wrong verdict is wrong under both rules. An empty transcript is
LOST: there is nothing to translate.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from daemon import dialogue                                    # noqa: E402

CANDIDATES = ("en", "pt")


def other(lang: str) -> str:
    return "pt" if lang == "en" else "en"


def decide(verdict, previous: str, rule: str) -> str:
    if verdict is not None:
        return verdict
    return previous if rule == "latch" else other(previous)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", required=True)
    root = Path(ap.parse_args().data)
    audio = json.loads((root / "audio.json").read_text(encoding="utf-8"))

    long_right = long_abstain = long_wrong = 0
    for c in audio["clips"]:
        v = dialogue.detect_language(c["hyp"], CANDIDATES)
        if v is None:
            long_abstain += 1
        elif v == c["lang"]:
            long_right += 1
        else:
            long_wrong += 1
            print(f"  LONG WRONG {c['lang']} {c['hyp'][:70]!r} -> {v}")
    print(f"[S4] long FLEURS phrases ({len(audio['clips'])}): right {long_right}, "
          f"abstained {long_abstain}, WRONG {long_wrong}")

    tally = {(rule, ctx): {"right": 0, "wrong": 0, "lost": 0}
             for rule in ("latch", "other") for ctx in ("alternating", "continuation")}
    print("\n[S4] short replies (recognized text -> verdict)")
    for s in audio["short"]:
        hyp = s["hyp"].strip()
        v = dialogue.detect_language(hyp, CANDIDATES) if hyp else None
        print(f"  {s['lang']} {s['text']!r:>18} heard {hyp!r:<18} verdict {v}")
        for ctx, prev in (("alternating", other(s["lang"])), ("continuation", s["lang"])):
            for rule in ("latch", "other"):
                t = tally[(rule, ctx)]
                if not hyp:
                    t["lost"] += 1
                elif decide(v, prev, rule) == s["lang"]:
                    t["right"] += 1
                else:
                    t["wrong"] += 1

    print("\n[S4] wrong-direction translations of short replies, by rule and context")
    print(f"{'rule':<6} {'context':<13} {'right':>6} {'WRONG':>6} {'lost':>5}")
    for (rule, ctx), t in tally.items():
        print(f"{rule:<6} {ctx:<13} {t['right']:>6} {t['wrong']:>6} {t['lost']:>5}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
