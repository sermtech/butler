# Command palette (Ctrl+K) -- spec and build order

**Status: BUILT 2026-11-10 (6e9ed4e); Mac mini synced and restarted the same
day; the laptop was offline and is not synced yet.** Criteria AC-880..AC-895 (896-899
reserved). Owner, 2026-11-10: "ok, go with your recommendations" -- OD-1 and
OD-2 are ruled as section 6 recommends.

Owner's ask, 2026-11-10:

> "i'd like a ctrl+K feature to search chat, load and save prompts, and other
> things in the app, like we have at e projects an earlier prototype."

---

## 0. What already exists (READ FROM CODE, 2026-11-10)

The palette needs no new search engine and no new prompt store. Every row it
would show is already served or already drawn; this feature is ONE keyboard
door in front of them.

| Need | Already there | Where |
|------|---------------|-------|
| Search chats by title AND content, with a snippet | `GET /api/chats?q=` (one rule, on the daemon, off the event loop) | `daemon/butlerd.py` `get_chats`, `docs/chat-search.md` D1-D4 |
| Recent chats, newest first | The same route with no `q`; the sidebar already holds the rows | `web/app.js` `loadChats()` |
| Saved prompts | RECIPES: per project plus Global, with placeholders | `daemon/library.py` `RecipeStore`, `GET /api/library` |
| Load a prompt into the box | The slash picker fills the box, never sends (AC-450) | `web/library.js` slash picker |
| Fill placeholders | `POST /api/recipes/{rid}/expand`, THE one expansion (AU-3) | `web/library.js` `expand()`, `openValues()` |
| Run a prompt in a new chat | `env.runInNewChat` (AU-4, AC-449) | `web/library.js` `startRun()` |
| Save a prompt | The recipe editor dialog | `web/library.js` `openEditor(r, scope)` |
| Projects | Rows in the shortcuts store | `GET /api/shortcuts` |
| Open a terminal in a project | Closed agent table, `cmd` refusal (AC-120) | `POST /api/terminal`, `docs/shortcuts.md` |
| Open a project's folder | `POST /api/project/{id}/open` (OF-2) | `docs/open-folder.md` |
| Settings search | The sheet's own `data-hay` search (AC-702) | `web/settings.js`, `openPanel(open, key)` |
| Shell actions | New chat, sidebar, files, library, tasks, keys sheet, diagnostics, restart | `web/app.js` (`newChatFrom`, `toggleSidebar`, `openPanelTab`, `openDiag`, ...) |

An earlier prototype (`scripts/dashboard/client/src/components/CommandPalette.tsx`)
is the reference for BEHAVIOUR, not code: it is React plus `cmdk`, and this
page has no build step and no npm (`web/AGENTS.md`). What carries over:
grouped results (Chats, Recipes, Projects, Actions), an empty query showing
recent chats first so Ctrl+K then Enter returns to the last chat, a recipe
with placeholders asking for values inside the palette, and a group whose
LABEL matches every typed word moving to the top (its SHELL-11).

What does NOT carry over:

- Its recents list lives in `localStorage`. This page may hold no browser
  storage (AC-8, D-2, grep-gated). v1 keeps no recents of its own: chats are
  already newest-first on the daemon.
- Its palette matches chat titles in the page. Here the daemon's `?q=` is the
  only chat rule (`docs/chat-search.md` D1); the palette draws what comes back.
- Its theme and fast-mode toggles name settings. The page may name no setting
  (AC-41), so settings are reached through the sheet's own search (CP-5).

## 1. Decisions

**CP-1. One new file, `web/palette.js`.** `app.js` is 8486 lines, far past
the split line; the palette gets its own module with an `env` object, the
same seam `library.js` uses. It owns no rule: every result comes from a route
or from a function `app.js` or `library.js` already exports.

**CP-2. The palette is a MODAL, like the sheets.** A `dialog` opened with
`showModal()`, closed by its own capture-phase Escape listener through
`modal()` in `app.js`. It takes NO case in the global Escape order (AC-112)
and never stops Butler. Opening it while Butler speaks does not stop the
speech.

**CP-3. The key.** Ctrl+K (Cmd+K on macOS), handled in the page's existing
document keydown branch beside Ctrl+B, `preventDefault` so the browser's own
Ctrl+K (address-bar search) does not fire. It works while typing in the
composer. It does nothing while Settings or another modal is open. Pressing
it again while open closes it.

**CP-4. Groups and order.** Empty query: Chats (the newest 8), Recipes (the
project on screen, then Global), Actions. With a query: Chats from
`?q=` (debounced, title hits before content hits, content hits with their
served snippet), Recipes whose name or prompt holds every word, Projects
whose name holds every word, Actions whose label or keywords hold every word,
then one row "Search settings for <query>". A group whose label matches every
word moves first (an earlier prototype SHELL-11). Arrow keys move, Enter acts, the
first row is selected. A row the owner moved to (arrow or pointer) stays
selected when chat hits or recipes land above it; an Enter pressed while a
chat search is still out waits for its answer (review 2026-11-10). An empty
query leaves out the chat on screen, so Enter goes to the one before.

**CP-5. Settings are a hand-off, never a list.** "Search settings for X"
opens the sheet with X typed into its search box. The palette names no
setting, group or value (AC-41).

**CP-6. Recipes: Enter LOADS, Shift+Enter RUNS** (owner, OD-1). Enter puts
the expanded text into the composer and sends nothing, the slash picker's
rule (AC-450): the palette calls the SAME function the slash picker's choice
calls. Shift+Enter runs it in a new chat through the Library's Run
(AC-449). A recipe with a value to fill closes the palette and opens the
Library's existing values dialog (`#recipeRunDlg`) -- one form, not a second
one inside the palette (changed from the first draft while building). The
text always comes from `POST /api/recipes/{rid}/expand`, never from the
page.

**CP-7. Saving a prompt.** Two actions: "New recipe" opens the recipe editor
empty; "Save message as recipe" opens it with the composer's draft as the
prompt and the project on screen as the scope. One change to `library.js`:
`openEditor` takes an optional initial prompt text. No new route; the daemon
still checks name, prompt and placeholders on Save.

**CP-8. Projects.** Offered only once a typed word is part of a project's
name. The project's row opens its newest chat (or a new one if it has none);
its offers, each kept when its label holds every typed word, use the project
menu's own words: "New chat in <project>", "Open <agent> in <project>" for
each agent the daemon offers, "Open <project> in <folder app>". Each calls
the existing function (`openTerminal`, `openFolder`); the palette never
builds a path or a command.

**CP-9. Text is untrusted.** Chat titles, snippets, recipe names and prompts
reach the DOM through `textContent` and `createElement` only, as in
`library.js`. ASCII-only source.

**CP-10. Phone, and the Search row** (owner, OD-2). The palette opens full
screen on a phone (900 px and below), with a Cancel button. The sidebar's
Search row opens the palette on every device; the inline field that filtered
the sidebar (`#searchBox`, `#chatSearch`) is deleted, so there is ONE search
door. The sidebar no longer filters: the page half of AC-188 is superseded
by AC-895. The daemon's `?q=` (AC-185..AC-187) is unchanged and is what the
palette asks.

## 2. Acceptance criteria

- **AC-880** Ctrl+K (Cmd+K on macOS) opens the palette from anywhere on the
  page, including while typing in the composer; the browser's own Ctrl+K does
  not fire, also when the palette is refused (AC-881); a second press closes
  it.
- **AC-881** Ctrl+K does nothing while Settings or another modal sheet is
  open.
- **AC-882** Escape closes the palette and nothing else: it never stops
  Butler and never clears the draft.
- **AC-883** An empty query lists the newest chats first; Ctrl+K then Enter
  opens the most recent chat.
- **AC-884** A typed query asks `GET /api/chats?q=` (debounced) and draws its
  answer in the served order; a content hit shows the served snippet. The
  page has no chat-matching rule of its own (pinned: no title filter in
  `palette.js`).
- **AC-885** Recipes of the project on screen and Global are listed; a query
  keeps those whose name or prompt holds every typed word.
- **AC-886** Enter on a recipe puts its expanded text into the composer and
  sends nothing; Shift+Enter runs it in a new chat through `runInNewChat`.
- **AC-887** A recipe with a value to fill opens the Library's values
  dialog; the text sent or loaded comes from `/expand`.
- **AC-888** "Save message as recipe" opens the recipe editor with the draft
  as its prompt and the project on screen as its scope; "New recipe" opens it
  empty.
- **AC-889** A project row opens its newest chat; "New chat in", "Open
  <agent> in" (offered agents only) and "Open <project> in <folder app>" call
  the existing functions.
- **AC-890** Actions: New chat, Show or hide the sidebar, Show or hide the
  files, Library, Tasks and automations, Keyboard shortcuts, Diagnostics,
  Restart Butler (through its existing confirm). Each calls the function the
  existing button calls (D-18: assert on the CALLER).
- **AC-891** "Search settings for X" opens the settings sheet with X in its
  search box; `palette.js` names no setting (pinned by
  `test_the_palette_names_no_group_or_setting_key`).
- **AC-892** A group whose label matches every typed word is drawn first.
- **AC-893** No result says "Nothing matched"; a failed chat search says so
  on the palette and keeps the other groups (fail fast, never a silent empty).
- **AC-894** The Keyboard shortcuts sheet lists Ctrl K; the guide table
  (`daemon/guide_features.py`, BH-3) names the palette.
- **AC-895** The sidebar's Search row opens the palette; the inline search
  field is gone and the sidebar's listing never sends `?q=`.

## 3. Scenarios

```gherkin
Scenario: Back to the last chat
  Given I am in a new, empty chat
  When I press Ctrl+K and then Enter
  Then the chat I used most recently is open

Scenario: Find a chat by something said in it
  Given a chat whose title is "fix the build" and which contains "WinError 10048"
  When I press Ctrl+K and type "10048"
  Then that chat is listed with a snippet holding "WinError 10048"

Scenario: Load a saved prompt without sending
  Given a Global recipe "weekly review" with no placeholders
  When I press Ctrl+K, type "weekly", and press Enter
  Then the composer holds the recipe's text
  And nothing has been sent

Scenario: A recipe with placeholders
  Given a recipe "summarize {topic}" with no default for topic
  When I choose it in the palette
  Then the palette closes and the values dialog asks for "topic"

Scenario: Save what I typed
  Given the composer holds "check the laptop's daemon log"
  When I press Ctrl+K and choose "Save message as recipe"
  Then the recipe editor opens with that text as the prompt

Scenario: Escape while Butler speaks
  Given Butler is speaking and the palette is open
  When I press Escape
  Then the palette closes and Butler is still speaking

Scenario: The daemon's search fails
  Given GET /api/chats?q= answers 500
  When I type "x" in the palette
  Then the Chats group says the search failed
  And matching recipes and actions are still listed
```

## 4. Build order

Each step is red-green with source-pinned page tests (the pattern of
`test/test_library_page.py` and `test/test_tasks_page.py`), then one browser
walk on a SCRATCH daemon (never 8140, root `AGENTS.md`).

1. **Shell.** `web/palette.js`, the `dialog` in `index.html`, Ctrl+K in the
   document keydown branch, `modal()` wiring, the Keyboard shortcuts row.
   Pins AC-880, AC-881, AC-882, AC-894 (the keys sheet half), and AC-895 (the Search row opens it; the
   inline field, its listing branch and the sidebar snippet go).
2. **Chats.** Empty-query list from the rows `loadChats()` holds; query via
   `?q=`, debounced; open through `openChat(id)`. Pins AC-883, AC-884, AC-893.
3. **Recipes, load and run.** From `GET /api/library`; Enter fills through
   the slash picker's fill function, Shift+Enter through `startRun`; the
   Library's values dialog for a recipe with a value to fill. Pins
   AC-885..AC-887.
4. **Save prompt.** `openEditor` gains the initial-text argument. Pins AC-888.
5. **Projects and actions.** Pins AC-889, AC-890, AC-892.
6. **Settings hand-off.** `settings.js` exposes "open with this query". Pins
   AC-891.
7. **Close-out.** `guide_features.py` row (AC-894), `web/AGENTS.md` (palette
   in the Escape-order paragraph, file index), spec-index status, an
   independent review, a walk on the desk page and on a phone.

Estimated size [DECIDED, not measured]: `palette.js` 400-600 lines, about 40
lines across `app.js`, `library.js`, `settings.js` and `index.html`. No
daemon change.

## 5. Risks and known gaps

- **Popovers outside `closeShellPops`.** The project "..." menu and the attach
  menu close on an outside pointer press, not on Ctrl+K, so one opened by
  mouse stays open behind the palette. `closeShellPops` has the same gap for
  the sheets; not changed here.
- **A chat of a removed project** shows its project label plainly; the
  sidebar's old search rows struck it through.

- **The desk agent's system-wide hook.** A project chord bound to Ctrl+K is
  suppressed before any browser sees it (`docs/shortcuts.md` AC-145), so the
  palette would silently never open on the desk. The live desk store has no
  Ctrl+K chord today (read 2026-11-10). Chord capture could refuse Ctrl+K;
  that is a separate small change, not in this build.
- **Chat search cost.** `?q=` reads every conversation on each debounce
  tick (`docs/chat-search.md` D3). It is already off the event loop; the
  debounce must be at least the sidebar search's.
- **Escape order test.** `test_tasks_page.py` counts the global Escape cases;
  the palette adds none, and that count must not change.

## 6. Decisions (owner)

OD-1 and OD-2 were ruled 2026-11-10 as recommended; OD-3 stays out of v1.

- **OD-1.** Enter on a recipe LOADS into the box (recommended: the slash
  picker's rule, nothing is sent by surprise) or RUNS it in a new chat
  (an earlier prototype's prompts send at once).
- **OD-2.** The phone has no Ctrl key. Options: the sidebar's existing
  "Search" row opens the palette instead of the inline chat search
  (recommended: one search door everywhere), or the phone keeps today's
  search and gets no palette.
- **OD-3.** Out of v1, add later if wanted: recents beyond the daemon's own
  ordering (would need a daemon store, since the page has no storage),
  files of the project (the file explorer already searches), and model or
  agent switching (those are settings, AC-41).
