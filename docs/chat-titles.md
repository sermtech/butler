# Smart chat titles (BUILT)

Written 2026-11-06 against HEAD `48f5d4e`. Approved by the owner the same day
("write the specs files and implement it"). AC-860..AC-866 are in `plan.md`;
AC-867..AC-869 stay reserved. Spec-local ids are TT-n.

## 0. The owner's request [OWNER]

2026-11-06: "The name of each chat I think right now is the first few words of
the chat we should have like a smarter title like chat GPT and others too so I
want that as an option."

This REVERSES two lines of `daemon/AGENTS.md` ("The conversation record"):
"Do not add `title`" and "`title` comes from `ChatStore.title`, the first user
utterance; never invent one". The reversal is narrow: a model may write ONE
title per chat, it is stored under its own key, and it is marked as written
by a model. Rename still does not exist.

## 1. What is true today [READ 2026-11-06]

- `chats._title` (`daemon/chats.py`) is the ONE title rule: a scheduled run's
  `origin.title`, else the first user message cut at `TITLE_CHARS` (60) plus
  "...", else "". The listing, search, `find`, the live header
  (`ChatStore.title`) and the memory index all call it.
- `GET /api/chats` is re-read by the page at every turn end and on several
  frames; nothing is broadcast when a chat changes otherwise.
- `brain_endpoint.GuestCall` is the precedent for a one-shot completion
  outside a turn: `SettingsResolver.resolve(role)` plus `llm.Client.complete`,
  no tools, in every brain mode.

## 2. The rule

- **TT-1 One setting, `chat_titles`** (group Brain): `smart` (default since
  the owner's 2026-11-06 ruling) or `first_words` (the behaviour before this
  spec). Not restart-flagged; read when a title would be written.
- **TT-2 When.** With `smart` on, after a turn in a chat ends (every exit of
  `Hub._reply`), the daemon writes a title once: only if the chat has no
  `autoTitle`, no `origin.title` (a scheduled run), is not a guest chat, and
  has at least one user message with text. It runs as a background task; the
  turn, its re-arm and its playback never wait on it. One title request per
  chat at a time.
- **TT-3 What the model sees.** The router role (`router_model`, the small
  model) through `SettingsResolver.resolve("router")` and
  `llm.Client.complete`, no tools. One system line asking for a 2 to 6 word
  title in the conversation's own language, no quotes, no final punctuation;
  then the first user message and the first assistant message, each cut at
  `SOURCE_CHARS` (1,500). Persona and memory are never sent (the router never
  sees them, `daemon/AGENTS.md`).
- **TT-4 What is stored.** `autoTitle` on the record: the answer's first
  line, whitespace collapsed, wrapping quotes and trailing `.` stripped, cut
  at `TITLE_CHARS`, after any inline `<think>` block is removed. Written
  through `_write` only if `title_source` still answers the exchange the
  title was asked for (a chat deleted or rewound meanwhile is a loud drop);
  `updatedAt` does NOT move (a title is not activity, so the list does not
  reorder).
- **TT-5 What is shown.** `_title`: `origin.title`, else `autoTitle`, else
  the first words. So the list, search, the header and the memory index all
  follow with no other change.
- **TT-6 Every device is told.** After a KEPT write the hub broadcasts
  `{type:"chat_titled", chat, title}`; the page re-reads the list and, when
  that chat is on screen, repaints the header.
- **TT-7 Failure is loud and costs nothing else.** No router connection, a
  refused request or an empty answer: one log line naming the chat and the
  reason, nothing stored, the row keeps its first words. Nothing retries
  inside that turn; the chat stays untitled, so its next turn end asks
  again (one log line per turn while no router model is chosen). A failure
  reading the record is the same log line and never delays the re-arm
  (D-1).
- **TT-8 Switching back keeps what was written.** The setting decides what
  NEW titles are written; stored `autoTitle`s stay (a record is a record).
  The help text says so.
- **TT-9 Rewind.** The snapshot copy keeps the `autoTitle`. The truncated
  chat drops its `autoTitle` when no assistant message is left, so its next
  first answer is titled again.

## 3. Out of scope

- Renaming a chat by hand (not asked for).
- Re-titling as a chat goes on (ChatGPT titles once).
- Titling chats that existed before the setting was switched on.

## 4. Acceptance criteria (promoted to `plan.md`)

- AC-860 -- `chat_titles` exists in group Brain, `smart` default, both
  values labelled; with `first_words` no title request is ever sent.
- AC-861 -- with `smart`, a turn's end sends ONE router request carrying the
  first user and assistant messages and no tools, and stores `autoTitle`
  without moving `updatedAt`.
- AC-862 -- the listing, `find` and the live header show `autoTitle`; a
  scheduled run's `origin.title` still wins.
- AC-863 -- a chat that already has `autoTitle`, a guest chat and a chat with
  no user text are never sent to the model.
- AC-864 -- `{type:"chat_titled", chat, title}` is broadcast after the write
  and is in `plan.md` 4.3.
- AC-865 -- a failed or empty answer stores nothing and logs the chat id and
  the reason; the turn is unaffected.
- AC-866 -- a rewind's snapshot keeps `autoTitle`; the truncated chat with no
  assistant message left loses it.

## 5. Where it lives

- `daemon/chat_titles.py`: the prompt, the cleaning and the one call.
- `daemon/chats.py`: `autoTitle` in `_title`, `title_source`, `set_auto_title`.
- `daemon/hub.py`: `_title_soon` at the end of `_reply`, the broadcast.
- `web/app.js`: the `chat_titled` frame.
- Tests: `test/test_chat_titles.py`.
