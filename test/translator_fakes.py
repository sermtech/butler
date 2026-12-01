"""A fake for `Hub.translate` (`docs/live-translator.md` 18.6.8).

Importable by every translator test (the `harness_replay.py` precedent).
Its default answer is the input REVERSED, so the output shares no word with
the input and a test can tell an original from a translation (test/AGENTS.md:
the two inputs share no words).
"""
from __future__ import annotations

import asyncio


class FakeTranslate:
    """An async callable with Hub.translate's signature."""

    def __init__(self, table: dict[str, str] | None = None):
        self.table = dict(table or {})
        self.calls: list[tuple[str, str, str, bool]] = []   # (text, src, tgt, caption)
        self.fail_next: Exception | None = None             # raised once, then cleared
        self.hold: asyncio.Event | None = None              # set by the test to release

    async def __call__(self, text, src, tgt, *, caption=False) -> str:
        self.calls.append((text, src, tgt, caption))
        if self.hold is not None:
            await self.hold.wait()
        if self.fail_next is not None:
            e, self.fail_next = self.fail_next, None
            raise e
        if text in self.table:
            return self.table[text]
        return f"<{src}>{tgt}: {text[::-1]}"
