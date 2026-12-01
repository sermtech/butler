"""The command palette, Ctrl+K (docs/command-palette.md, AC-880..AC-895).

GREP GATES over `web/`, in the shape of `test_lantern_shell_page.py`: nothing
in this suite runs the page's JavaScript, so these pin the wiring a browser
walk exercises. Each test asserts on the CALLER (D-18): the palette reaches
chats, recipes, projects and actions through the functions the existing
buttons already call, never through a copy.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "web" / "app.js"
INDEX = ROOT / "web" / "index.html"
LIBRARY = ROOT / "web" / "library.js"
PALETTE = ROOT / "web" / "palette.js"
GUIDE = ROOT / "daemon" / "guide_features.py"


@pytest.fixture(scope="module")
def app():
    return APP.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def library():
    return LIBRARY.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def palette():
    assert PALETTE.exists(), "web/palette.js does not exist"
    return PALETTE.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def markup():
    index = INDEX.read_text(encoding="utf-8")
    body = index[index.index("<body>"):]
    return re.sub(r"<!--.*?-->", "", body, flags=re.S)


def _fn_body(source: str, name: str) -> str:
    m = re.search(r"function\s+" + re.escape(name) + r"\s*\([^)]*\)\s*\{", source)
    assert m, f"no `function {name}(...)` declaration found"
    start = m.end() - 1
    depth = 0
    for i in range(start, len(source)):
        if source[i] == "{":
            depth += 1
        elif source[i] == "}":
            depth -= 1
            if depth == 0:
                return source[start:i + 1]
    raise AssertionError(f"unbalanced braces reading function {name}")


def _env(app: str) -> str:
    """The object app.js hands `mountPalette`."""
    m = re.search(r"mountPalette\(\{(.*?)\n\}\);", app, re.S)
    assert m, "app.js does not mount the palette"
    return m.group(1)


def _key_branch(app: str) -> str:
    m = re.search(r'\n  if \(\(e\.key === "k" \|\| e\.key === "K"\)(.*?)\n  \}\n', app, re.S)
    assert m, "no Ctrl+K branch in the document keydown handler"
    return m.group(0)


# -- AC-880, AC-881: the key ---------------------------------------------- #

def test_ctrl_or_cmd_k_toggles_the_palette_and_keeps_the_browser_out(app):
    branch = _key_branch(app)
    assert "e.ctrlKey || e.metaKey" in branch
    assert "e.preventDefault()" in branch
    assert "palette.toggle()" in branch


def test_ctrl_k_does_nothing_over_settings_or_another_modal(app):
    branch = _key_branch(app)
    assert "panelOpen()" in branch
    assert 'dialog[open]' in branch, "another open modal is not checked"
    # Refused or not, the browser's own Ctrl+K never fires (AC-880).
    assert branch.index("e.preventDefault()") < branch.index("panelOpen()")


# -- AC-882: Escape closes the palette and nothing else -------------------- #

def test_the_palette_is_a_modal_that_takes_escape_whole(palette, markup):
    assert re.search(r'<dialog\b[^>]*\bid="palette"', markup), "no <dialog id=palette>"
    assert 'env.modal($("palette")' in palette


def test_the_global_escape_handler_gained_no_palette_case(app):
    m = re.search(r'if \(e\.key === "Escape"\) \{(.*?)\n  \}', app, re.S)
    assert m and "palette" not in m.group(1)


# -- AC-883, AC-884, AC-893: chats ---------------------------------------- #

def test_an_empty_query_lists_the_rows_the_sidebar_already_holds(palette, app):
    assert "env.chats()" in palette
    assert re.search(r"chats: \(\) => chats\b", _env(app))


def test_a_query_asks_the_daemon_and_drops_late_answers(palette):
    body = _fn_body(palette, "searchChats")
    assert '"/api/chats?q=" + encodeURIComponent(' in body
    # Both the answer and the failure of a superseded search are dropped.
    assert body.count("if (mine !== seq) return;") == 2, (
        "a late answer could paint over a newer one")


def test_the_page_has_no_chat_matching_rule(palette):
    """AC-884, chat-search D1: the daemon's answer is drawn as served."""
    body = _fn_body(palette, "chatRows")
    assert ".filter(" not in body and "words(" not in body


def test_a_chat_opens_through_open_chat(palette, app):
    assert "env.openChat(" in palette
    assert "openChat: (id) => openChat(id)" in _env(app)


def test_nothing_matched_and_a_failed_search_are_said(palette):
    assert '"Nothing matched"' in palette
    assert "Chat search failed" in palette


# -- AC-885..AC-888: recipes ----------------------------------------------- #

def test_recipes_come_from_the_library(palette, app, library):
    assert "env.recipes()" in palette
    assert "recipes: () => library.recipeList()" in _env(app)
    body = _fn_body(library, "recipeList")
    assert "recipes.project" in body and "recipes.global" in body
    # Its own read, never load(), whose sequence a library frame supersedes.
    assert "/api/library?project=" in body and "load()" not in body


def test_enter_loads_a_recipe_through_the_slash_pickers_own_path(palette, app, library):
    assert "loadRecipe: (r) => library.loadRecipe(r)" in _env(app)
    # The slash picker's choice and the palette's Enter are ONE function.
    assert "loadRecipe(r)" in _fn_body(library, "choose")
    load = _fn_body(library, "loadRecipe")
    assert 'openValues(r, "insert"' in load and "env.insertText(" in load
    assert "env.loadRecipe(" in palette


def test_shift_enter_runs_a_recipe_through_library_run(palette, app, library):
    assert "runRecipe: (r) => library.runRecipe(r)" in _env(app)
    assert "startRun(" in _fn_body(library, "runRecipe")
    assert "env.runRecipe(" in palette
    assert "e.shiftKey" in _fn_body(palette, "onKey")


def test_save_message_as_recipe_opens_the_editor_with_the_draft(app, library):
    env = _env(app)
    assert "library.newRecipe(composerInput.value)" in env
    assert "library.newRecipe(\"\")" in env
    body = _fn_body(library, "newRecipe")
    assert "openEditor(null" in body
    assert "text" in _fn_body(library, "openEditor")


# -- AC-889: projects ------------------------------------------------------ #

def test_terminal_and_folder_have_one_function_each(app):
    """The project menu's buttons and the palette call the same two."""
    assert "openTerminal(row, agent)" in _fn_body(app, "agentButton")
    assert "openFolder(row)" in app.split("// \"Copy path\" (OF-6)")[0][-2500:]
    env = _env(app)
    assert "openTerminal: (row, agent) => openTerminal(row, agent)" in env
    assert "openFolder: (row) => openFolder(row)" in env
    assert '"/api/terminal"' in _fn_body(app, "openTerminal")
    assert '"/open"' in _fn_body(app, "openFolder")


def test_project_rows_come_from_the_shortcuts_store(app, palette):
    env = _env(app)
    assert "projects: () => (shortcuts && shortcuts.rows) || []" in env
    assert "agents: () => (shortcuts && shortcuts.agents) || []" in env
    assert "env.newChatIn(" in palette and "newChatIn: (id) =>" in env


# -- AC-890, AC-891: actions and the settings hand-off --------------------- #

ACTIONS = ("toggleList()", "files.toggle(", '$("libraryBtn").click()',
           "automations.openPage(", '$("keysBtn").click()', "openDiag(",
           '$("restartBtn").click()')


@pytest.mark.parametrize("call", ACTIONS)
def test_every_action_calls_the_existing_function(app, call):
    assert call in _fn_body(app, "paletteActions"), f"no action calls {call}"


def test_settings_are_a_hand_off_never_a_list(app, palette):
    assert "settings.searchFor(" in _env(app)
    assert "env.searchSettings(" in palette
    assert "settings.set(" not in palette and "/api/settings" not in palette


# -- AC-892: a label match moves its group first --------------------------- #

def test_a_group_with_a_label_match_is_drawn_first(palette):
    body = _fn_body(palette, "orderGroups")
    assert "labelHit" in body


# -- AC-894: the keys sheet and the guide ---------------------------------- #

def test_the_keys_sheet_lists_ctrl_k(markup):
    sheet = re.search(r'<dialog\b[^>]*id="keysSheet".*?</dialog>', markup, re.S).group(0)
    assert "<kbd>Ctrl</kbd> <kbd>K</kbd>" in sheet


def test_the_guide_names_the_palette():
    assert "Ctrl+K" in GUIDE.read_text(encoding="utf-8")


# -- AC-895: one search door ----------------------------------------------- #

def test_the_search_row_opens_the_palette(app, markup):
    assert 'id="searchRow"' in markup
    assert re.search(r'\$\("searchRow"\)\.onclick = \(\) => palette\.open\(', app)


def test_the_inline_search_field_is_gone(app, markup):
    for gone in ("chatSearch", "searchBox"):
        assert f'id="{gone}"' not in markup, f"#{gone} is still in the markup"
        assert f'$("{gone}")' not in app, f"app.js still looks up #{gone}"
    body = _fn_body(app, "loadChats")
    assert "?q=" not in body and "chatQuery" not in body


# -- review 2026-11-10: answers landing late ------------------------------- #

def test_the_selection_follows_its_row_when_answers_land(palette):
    """Chat hits and recipes arrive after the first paint; the row the owner
    arrowed to stays selected, so Enter never lands on a newcomer."""
    body = _fn_body(palette, "paint")
    assert "items.findIndex((it) => it.key === atKey)" in body
    # Only the owner's own move pins a row; the automatic top row does not.
    assert "atKey" not in _fn_body(palette, "select")
    assert "atKey = items[i] ? items[i].key" in _fn_body(palette, "choose")
    assert "choose(" in _fn_body(palette, "onKey")


def test_enter_waits_for_a_chat_search_still_out(palette):
    on_key = _fn_body(palette, "onKey")
    assert "pendingEnter = { shift: e.shiftKey }" in on_key
    assert "act(at, shift)" in _fn_body(palette, "searchChats")


def test_an_earlier_openings_recipes_are_dropped(palette):
    body = _fn_body(palette, "open")
    assert body.count("if (mine !== recipeSeq) return;") == 2


def test_nothing_matched_is_not_said_after_a_failed_search(palette):
    body = _fn_body(palette, "paint")
    assert "!chatError" in body and "recipes !== null" in body


def test_a_project_is_offered_only_when_the_query_names_it(palette):
    body = _fn_body(palette, "projectRows")
    assert "if (!ws.some((w) => lower.includes(w))) continue;" in body


def test_the_palette_names_no_group_or_setting_key(palette):
    """AC-41 / AC-891: the gate `test_settings_sheet_page.py` holds over
    settings.js, held over palette.js too."""
    from daemon.settings import GROUPS, SCHEMA
    code = re.sub(r"//.*", "", palette)
    literals = set(re.findall(r'"([A-Za-z0-9_]+)"', code))
    named = sorted(literals & (set(GROUPS) | {x.key for x in SCHEMA}))
    assert named == [], f"palette.js names {named} (AC-41)"


# -- CP-9: untrusted text ---------------------------------------------------- #

def test_the_palette_has_no_markup_sink(palette):
    assert "innerHTML" not in palette and "insertAdjacentHTML" not in palette
