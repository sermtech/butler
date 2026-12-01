// THE COMMAND PALETTE: Ctrl+K and the sidebar's Search row
// (docs/command-palette.md, AC-880..AC-895).
//
// ONE KEYBOARD DOOR IN FRONT OF THINGS THAT ALREADY EXIST. It owns no rule:
// chats are the daemon's listing and its `?q=` search (docs/chat-search.md
// D1: the page has no chat-matching rule of its own), recipes are the
// Library's (`env.recipes`, loaded and run through the slash picker's and
// the Library's own functions), projects are the shortcuts store's rows,
// and every action is a function a button already calls (D-18). Settings
// are a hand-off to the sheet's own search, never a list: this file names
// no setting (AC-41).
//
// A MODAL, not a popover (CP-2): Escape closes it through `env.modal` and
// takes the key whole, so it never stops Butler and never clears the draft.
// It is not a `.sheet` either, because a sheet hands focus back to its
// opener on close, and a chosen row hands focus to what it opened.
//
// TEXT IS UNTRUSTED (CP-9): chat titles, snippets and recipe prompts are the
// owner's words and an agent's. Everything reaches the DOM through
// `textContent` and `createElement`.

const RECENT_CHATS = 8;        // an empty query's chats, newest first
const MAX_CHATS = 20;          // a query's chats, in the daemon's order
const RECENT_RECIPES = 6;      // an empty query's recipes
const SEARCH_MS = 220;         // the debounce the sidebar search used

export function mountPalette(env) {
  const $ = (id) => document.getElementById(id);
  const dlg = $("palette");
  const input = $("palInput");
  const list = $("palList");

  let items = [];       // the rows drawn, in order: {key, label, run, shiftRun?}
  let at = 0;           // the selected row
  let atKey = "";       // the row the OWNER moved to, kept when answers land
  let pendingEnter = null;   // an Enter pressed while chats were being asked
  let seq = 0;          // late chat-search answers are dropped (D-6)
  let timer = 0;
  let found = null;     // the daemon's chats for the query; null while asked
  let chatError = "";
  let recipes = null;   // [[recipe, scope]] once read
  let recipeError = "";
  let recipeSeq = 0;    // an earlier opening's late answer is dropped
  let opener = null;

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }
  function words(q) { return q.toLowerCase().split(/\s+/).filter(Boolean); }
  function holds(hay, ws) {
    const h = hay.toLowerCase();
    return ws.every((w) => h.includes(w));
  }
  function firstLine(text) { return String(text || "").split("\n")[0]; }

  // ---- open and close ----------------------------------------------------- //
  function isOpen() { return dlg.open; }

  function open(from) {
    if (isOpen()) return;
    opener = from || document.activeElement;
    env.closePops();
    env.closeDrawer();
    input.value = "";
    found = null;
    chatError = "";
    recipes = null;
    recipeError = "";
    at = 0;
    atKey = "";
    pendingEnter = null;
    dlg.showModal();
    input.focus();
    paint();
    const mine = ++recipeSeq;
    env.recipes().then(
      (got) => {
        if (mine !== recipeSeq) return;
        recipes = got;
        if (isOpen()) paint();
      },
      (e) => {
        if (mine !== recipeSeq) return;
        recipes = [];
        recipeError = e.message || String(e);
        if (isOpen()) paint();
      });
  }

  // `back` is false when a row was chosen: focus belongs to what it opened.
  function close(back = true) {
    if (!isOpen()) return;
    seq += 1;
    if (timer) clearTimeout(timer);
    timer = 0;
    dlg.close();
    const to = back ? opener : null;
    opener = null;
    if (!to) return;
    // The opener may sit in a phone drawer the palette shut, which is inert
    // now: the page's fallback, as the sheets do.
    const usable = to.isConnected && to.offsetParent !== null && !to.closest("[inert]");
    const target = usable ? to : env.focusFallback();
    if (target) target.focus();
  }

  function toggle() { if (isOpen()) close(); else open(); }

  env.modal($("palette"), () => close());
  dlg.addEventListener("cancel", (e) => { e.preventDefault(); close(); });
  $("palCancel").onclick = () => close();

  // ---- chats: the daemon's, drawn as served -------------------------------- //
  async function searchChats(q) {
    const mine = ++seq;
    try {
      const r = await fetch("/api/chats?q=" + encodeURIComponent(q));
      const doc = await r.json().catch(() => ({}));
      if (mine !== seq) return;
      if (!r.ok) {
        throw new Error(r.status === 404 ? "this mode keeps no chats"
          : (doc.error || ("HTTP " + r.status)));
      }
      found = Array.isArray(doc.chats) ? doc.chats : [];
    } catch (e) {
      if (mine !== seq) return;
      found = [];
      chatError = e.message || String(e);
    }
    if (!isOpen()) return;
    paint();
    if (pendingEnter) {
      const shift = pendingEnter.shift;
      pendingEnter = null;
      act(at, shift);
    }
  }

  // The listing the sidebar holds, newest first. Neither an empty new
  // conversation nor the one on screen is somewhere to go back to (AC-883:
  // Ctrl+K, Enter = the chat used before this one).
  function recentChats() {
    const here = env.onScreen();
    return env.chats().filter((c) => c.turns > 0 && c.id !== here)
      .slice(0, RECENT_CHATS);
  }

  function chatRows(q) {
    const rows = q ? (found || []).slice(0, MAX_CHATS) : recentChats();
    return rows.map((c) => ({
      key: "chat:" + c.id,
      label: c.title || "New conversation",
      // A content hit says why it is here (AC-187); every row names its
      // project, because across projects that IS the information.
      note: c.snippet || "",
      side: chatSide(c),
      run: () => env.openChat(c.id),
    }));
  }

  function chatSide(c) {
    const when = c.updatedAt ? env.chatWhen(Number(c.updatedAt)) : "";
    if (!c.projectLabel) return when;
    return when ? c.projectLabel + " - " + when : c.projectLabel;
  }

  function chatLine(q) {
    if (!q) return "";
    if (chatError) return "Chat search failed: " + chatError;
    return found === null ? "Searching chats..." : "";
  }

  // ---- recipes: the Library's ---------------------------------------------- //
  function recipeRows(ws) {
    const rows = [];
    for (const [r, scope] of recipes || []) {
      if (ws.length && !holds(r.name + " " + r.prompt, ws)) continue;
      rows.push({ key: "recipe:" + r.id, label: "/" + r.name,
                  note: firstLine(r.prompt), side: scope,
                  run: () => env.loadRecipe(r), shiftRun: () => env.runRecipe(r) });
    }
    const shown = ws.length ? rows : rows.slice(0, RECENT_RECIPES);
    const make = [{ key: "make:new", label: "New recipe",
                    run: () => env.newRecipe() }];
    if (env.hasDraft()) {
      make.push({ key: "make:draft", label: "Save message as recipe",
                  run: () => env.saveDraft() });
    }
    return shown.concat(make.filter((m) => !ws.length || holds(m.label, ws)));
  }

  function recipeLine() {
    return recipeError ? "Recipes did not load: " + recipeError : "";
  }

  // ---- projects: only when the query names one (CP-8) ---------------------- //
  // A project is offered once a typed word is part of its name; then each
  // of its offers whose label holds every word ("claude butler").
  function projectRows(ws) {
    if (!ws.length) return [];
    const rows = [];
    for (const row of env.projects()) {
      const name = env.projectName(row);
      const lower = name.toLowerCase();
      if (!ws.some((w) => lower.includes(w))) continue;
      const k = "project:" + row.id + ":";
      const offers = [
        { key: k + "open", label: name, note: "Open its newest chat",
          run: () => openProject(row) },
        { key: k + "new", label: "New chat in " + name,
          run: () => env.newChatIn(row.id) },
        ...env.agents().map((agent) => ({
          key: k + "agent:" + agent, label: "Open " + agent + " in " + name,
          run: () => env.openTerminal(row, agent) })),
      ];
      if (env.folderApp()) {
        offers.push({ key: k + "folder",
                      label: "Open " + name + " in " + env.folderApp(),
                      run: async () => env.toast("Opened in "
                        + (await env.openFolder(row)) + " on Butler's computer") });
      }
      rows.push(...offers.filter((o) => holds(o.label, ws)));
    }
    return rows;
  }

  function openProject(row) {
    const newest = env.chats().find((c) => c.projectId === row.id && c.turns > 0);
    if (newest) env.openChat(newest.id);
    else env.newChatIn(row.id);
  }

  // ---- actions and the settings hand-off ----------------------------------- //
  function actionRows(ws) {
    return env.actions()
      .filter((a) => !ws.length || holds(a.label + " " + a.words, ws))
      .map((a) => ({ key: "action:" + a.label, label: a.label, run: a.run }));
  }

  // AC-892: while searching, a group whose LABEL holds every typed word is
  // drawn before groups that only mention it elsewhere (a prompt, a keyword).
  function orderGroups(groups, ws) {
    if (!ws.length) return groups;
    const labelHit = (g) => g.items.some((it) => holds(it.label, ws));
    return [...groups.filter(labelHit), ...groups.filter((g) => !labelHit(g))];
  }

  // ---- drawing ------------------------------------------------------------- //
  function paint() {
    const q = input.value.trim();
    const ws = words(q);
    const groups = orderGroups([
      { name: "Chats", items: chatRows(q), line: chatLine(q) },
      { name: "Recipes", items: recipeRows(ws), line: recipeLine() },
      { name: "Projects", items: projectRows(ws), line: "" },
      { name: "Actions", items: actionRows(ws), line: "" },
    ], ws);
    // The hand-off is last and never reordered: its label always holds q.
    if (q) {
      groups.push({ name: "Settings", line: "", items: [
        { key: "settings", label: "Search settings for \"" + q + "\"",
          run: () => env.searchSettings(q) }] });
    }
    items = [];
    list.replaceChildren();
    const hits = groups.reduce((n, g) => n + (g.name === "Settings" ? 0 : g.items.length), 0);
    // Said only once every source has answered and none failed: a failed
    // chat search was not a search that found nothing.
    const settled = !q || (found !== null && !chatError && recipes !== null);
    groups.forEach((g, gi) => {
      if (g.name === "Settings" && !hits && settled) {
        list.append(el("p", "palnone", "Nothing matched"));
      }
      if (!g.items.length && !g.line) return;
      const box = el("div", "palgroup");
      box.setAttribute("role", "group");
      const head = el("div", "palhead", g.name);
      head.id = "palHead" + gi;
      box.setAttribute("aria-labelledby", head.id);
      box.append(head);
      if (g.line) box.append(el("p", "palline", g.line));
      for (const it of g.items) box.append(option(it, items.push(it) - 1));
      list.append(box);
    });
    // A row the owner moved to stays selected when answers land above it,
    // so Enter never moves onto a newcomer; untouched, the top row is.
    const kept = atKey ? items.findIndex((it) => it.key === atKey) : -1;
    select(kept >= 0 ? kept : 0, false);
  }

  function option(it, i) {
    const opt = el("div", "palopt");
    opt.id = "palOpt" + i;
    opt.setAttribute("role", "option");
    opt.append(el("span", "pl", it.label));
    if (it.note) opt.append(el("span", "pn", it.note));
    if (it.side) opt.append(el("span", "ps", it.side));
    // Focus stays in the box; the press chooses.
    opt.addEventListener("pointerdown", (e) => e.preventDefault());
    opt.addEventListener("click", (e) => act(i, e.shiftKey));
    opt.addEventListener("pointermove", () => { if (at !== i) choose(i, false); });
    return opt;
  }

  function select(i, scroll) {
    at = i;
    for (const opt of list.querySelectorAll(".palopt")) {
      opt.setAttribute("aria-selected", String(opt.id === "palOpt" + i));
    }
    const cur = items.length ? $("palOpt" + i) : null;
    input.setAttribute("aria-activedescendant", cur ? cur.id : "");
    if (cur && scroll) cur.scrollIntoView({ block: "nearest" });
  }

  // The owner's own move: remembered by row (see `paint`).
  function choose(i, scroll) {
    atKey = items[i] ? items[i].key : "";
    select(i, scroll);
  }

  // The palette closes FIRST, so what a row opens (a dialog, a chat, the
  // settings sheet) is never stacked on it. A failure is said (fail fast).
  function act(i, shift) {
    const it = items[i];
    if (!it) return;
    const run = shift && it.shiftRun ? it.shiftRun : it.run;
    close(false);
    Promise.resolve().then(run)
      .catch((e) => env.showError(e.message || String(e)));
  }

  function onKey(e) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!items.length) return;
      const n = items.length;
      choose((at + (e.key === "ArrowDown" ? 1 : -1) + n) % n, true);
    } else if (e.key === "Enter" && !e.isComposing) {
      e.preventDefault();
      // While a chat search is still out, Enter waits for its answer, so it
      // acts on the list the owner is about to see, not on the one before.
      if (input.value.trim() && found === null && !chatError) {
        pendingEnter = { shift: e.shiftKey };
        return;
      }
      act(at, e.shiftKey);
    }
  }
  input.addEventListener("keydown", onKey);

  input.addEventListener("input", () => {
    at = 0;
    atKey = "";
    pendingEnter = null;
    seq += 1;
    if (timer) clearTimeout(timer);
    timer = 0;
    found = null;
    chatError = "";
    const q = input.value.trim();
    if (q) timer = setTimeout(() => { timer = 0; searchChats(q); }, SEARCH_MS);
    paint();
  });

  return { open, close, toggle, isOpen };
}
