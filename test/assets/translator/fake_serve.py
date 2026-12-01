"""A fake `daemon/engines/bergamot/serve.mjs` for `test_translator_engine.py`
(`docs/live-translator.md` 18.6.5, 18.6.9).

Same JSON-lines protocol as the real script: `{"ready": true}` on stdout once
loaded, then one request per stdin line `{"id", "text", "src", "tgt"}` and one
reply per request, in order, `{"id", "text", "ms", "error"}`. Diagnostics go
to stderr. The reply text is `"<n>:<text reversed>"`, where n counts the
requests this child received, so a test reads the ORDER the engine sent them
in from the answers.

    python fake_serve.py --mode ok|never_ready|die|hang|flood|error
                         [--delay S] --models <dir>

- ok           answers every request after `--delay` seconds
- never_ready  prints nothing on stdout, reads stdin until it closes
- die          ready; on the first request sleeps `--delay`, writes its last
               words to stderr and exits 3
- hang         ready; reads requests and never answers
- flood        writes 1 MB to stderr BEFORE ready, then behaves as ok
- error        ready; answers every request with the engine's own error text
"""
from __future__ import annotations

import argparse
import json
import sys
import time

p = argparse.ArgumentParser()
p.add_argument("--mode", required=True,
               choices=("ok", "never_ready", "die", "hang", "flood", "error"))
p.add_argument("--delay", type=float, default=0.0)
p.add_argument("--models", required=True)
a = p.parse_args()


def say(obj) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


if a.mode == "never_ready":
    for _ in sys.stdin:
        pass
    sys.exit(0)

if a.mode == "flood":
    line = "x" * 1023 + "\n"
    for _ in range(1024):                    # 1 MB, more than any pipe buffer
        sys.stderr.write(line)
    sys.stderr.flush()

print(f"fake engine loaded from {a.models}", file=sys.stderr, flush=True)
say({"ready": True})

n = 0
for raw in sys.stdin:
    if not raw.strip():
        continue
    req = json.loads(raw)
    n += 1
    if a.mode == "hang":
        continue
    time.sleep(a.delay)
    if a.mode == "die":
        print("fatal: the fake engine died", file=sys.stderr, flush=True)
        sys.exit(3)
    if a.mode == "error":
        say({"id": req["id"], "text": "", "ms": 0.0,
             "error": "fake engine error: no model for that"})
        continue
    say({"id": req["id"], "text": f"{n}:{req['text'][::-1]}",
         "ms": a.delay * 1000, "error": None})
