"""A chat's title, written once by the small model (docs/chat-titles.md).

The owner's choice (`chat_titles` = `smart`, TT-1): after a chat's first turn
the router model is asked for a short title, which `ChatStore` keeps as
`autoTitle`. This module is the prompt, the one call and the cleaning; WHEN
to ask is the hub's (`Hub._title_soon`).

The call is `brain_endpoint.GuestCall`'s shape for the same reason: one
completion outside any turn, through `SettingsResolver.resolve(role)` and
`llm.Client.complete`, which has no tools parameter. The router role is the
small always-warm model (TT-3). Persona and memory are never sent; the router
never sees them (daemon/AGENTS.md).
"""
from __future__ import annotations

import re

from . import llm
from .chats import TITLE_CHARS

#: How much of each message the model reads (TT-3). The opening of a
#: conversation says what it is about; a long pasted file does not.
SOURCE_CHARS = 1500

#: Names no language: the model answers in the conversation's own
#: (docs/language.md D2).
PROMPT = ("Write a title of 2 to 6 words for the conversation below, in the "
          "language it is written in. Answer with the title only: no quotes, "
          "no final punctuation.")


#: A reasoning block a server left inline in the answer's text.
THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


class Titler:
    """ONE title request: the first exchange in, the model's raw answer out.

    Raises whatever the resolver or the client raises (no connection for the
    router, a refused request); the hub logs it and stores nothing (TT-7).
    """

    def __init__(self, resolver, client: llm.Client | None = None):
        self._resolver = resolver
        self._client = client if client is not None else llm.Client()
        # Negative ids, `GuestCall`'s reason: the client's abort registry is
        # keyed by turn id, and no hub turn is ever negative.
        self._next = 0

    async def __call__(self, user: str, assistant: str) -> str:
        target = self._resolver.resolve("router")
        text = "User: " + user[:SOURCE_CHARS]
        if assistant:
            text += "\n\nAssistant: " + assistant[:SOURCE_CHARS]
        messages = [{"role": "system", "content": PROMPT},
                    {"role": "user", "content": text}]
        self._next -= 1
        done = await self._client.complete(target, messages,
                                           turn_id=self._next)
        return done.text


def clean(answer: str) -> str:
    """The stored title (TT-4): the answer's first non-blank line, spaces
    collapsed, wrapping quotes and a final full stop stripped, cut at
    `TITLE_CHARS`, after any inline `<think>` block is removed. "" means
    the model gave nothing usable."""
    answer = THINK.sub("", answer or "")
    line = next((l for l in answer.splitlines() if l.strip()), "")
    title = " ".join(line.split()).strip("\"'` ").rstrip(".").strip()
    return title[:TITLE_CHARS].rstrip()
