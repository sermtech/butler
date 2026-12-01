// THE LIVE TRANSLATOR VIEW (docs/live-translator.md 18.2, 18.6.7; the look is
// the owner's pick, web/mocks/translator-a.html, built on the page's tokens).
//
// An in-page view over the conversation column, the Tasks page's precedent:
// never a new URL, which would kill the microphone, the socket and playback.
// It owns NO policy. The daemon decides the language, the direction, when a
// phrase ends, what is said and what is recorded (18.6.6); this module draws
// the frames it is sent (18.6.4) and sends five of its own. Everything it
// shows that the daemon wrote goes through `textContent`.
//
// Three things run here and nowhere else:
//   * the SPEECH DETECTOR (AC-843), `web/vad.js` by its frozen interface
//     (18.6.12), fed the mic graph's 16 kHz frames while the view is open and
//     nothing plays; its model and numbers are the daemon's
//     (`ready.translator.detector`). A fire starts a capture like a wake word
//     does; it decides no end of speech (AC-111).
//   * DEVICE MODE (AC-842): with `engine` served, the page loads that worker
//     and the six model files from the daemon's route, answers each
//     `translate_request` with a `translate_result`, and a device that cannot
//     load the engine answers every request with `error` and says so. No
//     other engine is tried and nothing is stored (HTTP cache only, AC-8).
//   * the per-chat MEMORY switch (AC-834), `POST /api/chats/{cid}/memory`.
//
// The page names no setting (AC-41): "on", "where", "listen while speaking"
// and the pair are fields of the served block, never a key.

import { createSpeechDetector } from "./vad.js";

const $ = (id) => document.getElementById(id);

// The newest lines each half of the flip view shows (AC-846).
const FLIP_ROWS = 3;
// A speech start the daemon turned down (busy, speaking) may fire again after
// this long; otherwise the next state change re-arms the detector.
const REARM_AFTER_REJECT_MS = 1000;
// How close to the foot of the list still counts as "reading the newest".
const NEAR_BOTTOM_PX = 80;

const WORD = {
  off: "Off", nolink: "Not connected", listening: "Listening",
  hearing: "Hearing you", translating: "Translating", speaking: "Speaking",
  error: "Not translated",
};
const BUSY = new Set(["hearing", "translating", "speaking"]);

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

function words(e) {
  return String((e && e.message) || e || "unknown error");
}

export function mountTranslator(env) {
  let served = { on: false };     // the last ready.translator / translator frame
  let chatId = "";                // the translator chat on screen, "" when shut
  let pairs = [];                 // {msg, orig_msg, original, text, src, tgt}
  let forced = null;              // the daemon's forced side for the next phrase
  let remember = false;           // this chat's origin.memory, as the daemon said
  let live = null;                // the phrase being heard (partials, captions)
  let failure = null;             // the last translator_failed, until the next phrase
  let flipped = false;
  let notice = "";                // a failure this page owns (device engine, memory)
  let lastWord = "";
  let redoPending = false;

  let detector = null, detectorKey = "", detectorGen = 0, rearmTimer = 0;
  let engine = null;              // device mode: {key, worker, rpc, ready, error, loaded}

  const view = $("trView");
  const list = $("trList");
  const redoBtn = $("trRedo");

  // -- the served block (18.6.2) ------------------------------------------- //
  function label(lang) {
    const side = (served.pair || []).find((p) => p.lang === lang);
    return side ? side.label : lang;
  }
  function sideLang(i) {
    const side = (served.pair || [])[i];
    return side ? side.lang : "";
  }
  function sideOf(lang) {
    return lang && lang === sideLang(1) ? "b" : "a";
  }

  function applyServed(t) {
    served = t && typeof t === "object" ? t : { on: false };
    $("translatorBtn").hidden = !served.on;
    if (!chatId) return;
    if (!served.on) { env.leave(); return; }
    syncDetector();
    syncEngine();
    paintHead();
    render();
  }

  // -- open and close ------------------------------------------------------ //
  function takes(doc) {
    return !!(served.on && doc && doc.origin
              && doc.origin.kind === "translator");
  }

  function open(id, messages, origin) {
    chatId = String(id || "");
    if (!chatId) return;
    pairs = fromRecord(messages);
    forced = null;
    remember = !!(origin && origin.memory);
    live = null;
    failure = null;
    flipped = false;
    notice = "";
    lastWord = "";
    redoPending = false;
    view.hidden = false;
    $("trInput").value = "";
    syncDetector();
    syncEngine();
    paintHead();
    paintRemember();
    render();
    list.scrollTop = list.scrollHeight;
    (env.isPhone() ? $("trClose") : $("trInput")).focus();
  }

  function close() {
    if (!chatId) return;
    chatId = "";
    view.hidden = true;
    syncDetector();
    syncEngine();
  }

  // After a reconnect the frames sent while the socket was down are lost:
  // the pairs are re-read from the record. The forced side is not served
  // outside `translator_state`, so it is cleared rather than guessed.
  async function refresh() {
    const id = chatId;
    if (!id) return;
    try {
      const r = await fetch("/api/chats/" + encodeURIComponent(id));
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.error || ("HTTP " + r.status));
      if (id !== chatId) return;
      pairs = fromRecord(d.messages);
      remember = !!(d.origin && d.origin.memory);
      forced = null;
      live = null;
      redoPending = false;
      paintRemember();
      render(true);
    } catch (e) {
      say("The conversation could not be re-read: " + words(e) + ".");
    }
  }

  function isOpen() { return !!chatId; }
  function chat() { return chatId; }

  // The close button and Escape (AC-833): the daemon ends a turn in flight
  // there and the session, and answers `translator_ended` to every page.
  // This page leaves at once rather than waiting for it.
  function exit() {
    if (!chatId) return;
    env.send({ type: "translator_exit", chat: chatId });
    env.leave();
  }

  // -- the record and the pairs -------------------------------------------- //
  // The newest translation of each original (18.6.3: a redo APPENDS with
  // `redoes`; the page shows the newest).
  function fromRecord(messages) {
    const said = new Map();
    const out = [];
    for (const m of messages || []) {
      if (m.role === "user") said.set(m.id, m.content || "");
      const t = m.translation;
      if (m.role !== "assistant" || !t) continue;
      place(out, { msg: m.id, orig_msg: t.of, original: said.get(t.of) || "",
                   text: m.content || "", src: t.src, tgt: t.tgt }, t.redoes);
    }
    return out;
  }

  function place(into, pair, redoes) {
    const i = redoes ? into.findIndex((p) => p.msg === redoes) : -1;
    if (i >= 0) into[i] = pair;
    else into.push(pair);
  }

  // -- frames (18.6.4), routed here by app.js ------------------------------ //
  function onFrame(m) {
    switch (m.type) {
      case "translator":
        applyServed(m);
        break;
      case "translator_state":
        if (m.chat !== chatId) break;
        forced = m.next || null;
        paintSides();
        paintPill();
        break;
      case "translator_ended":
        if (chatId && m.chat === chatId) env.leave();
        break;
      case "translation":
        if (!chatId || m.chat !== chatId) break;
        redoPending = false;
        place(pairs, { msg: m.msg, orig_msg: m.orig_msg, original: m.original || "",
                       text: m.text || "", src: m.src, tgt: m.tgt }, m.redoes);
        live = null;
        failure = null;
        render(true);
        break;
      case "translator_caption":
        if (!chatId || m.chat !== chatId || !live) break;
        live.fixed = m.fixed || "";
        live.live = m.live || "";
        if (m.src) { live.src = m.src; live.tgt = m.tgt; }
        repaintLive();
        break;
      case "partial":
        if (!chatId || !live) break;
        live.committed = m.committed || "";
        live.tentative = m.tentative || "";
        repaintLive();
        break;
      case "translator_failed":
        if (!chatId || m.chat !== chatId) break;
        redoPending = false;
        failure = { message: m.message || "", stage: m.stage || "" };
        live = null;
        render(true);
        break;
      case "translate_request":
        answerRequest(m);
        break;
    }
  }

  // The first frame of a redo THIS page asked for names the redo's turn; the
  // page never mints one (D-6), so app.js adopts it from here (AC-832).
  function adoptsTurn(m) {
    if (!redoPending || !chatId || m.chat !== chatId || m.turn == null) return false;
    return (m.type === "translation" && !!m.redoes)
      || (m.type === "translate_request" && m.purpose === "redo")
      || m.type === "translator_failed";
  }

  // An error frame with no turn: a redo the daemon refused (not the last
  // translation) leaves no turn to wait for.
  function daemonError() {
    if (!redoPending) return;
    redoPending = false;
    paintRedo();
  }

  // -- the speech detector (AC-843) ---------------------------------------- //
  function canHear() {
    if (!chatId || !served.on || !detector) return false;
    const v = env.view();
    if (v.word === "off" || v.word === "nolink" || v.word === "hearing") return false;
    if (v.pending || v.dictating || v.covered) return false;
    return v.word !== "speaking" || !!served.listen_while_speaking;
  }

  function syncDetector() {
    const det = chatId && served.on ? served.detector : null;
    const key = det ? JSON.stringify(det) : "";
    if (key === detectorKey) return;
    dropDetector();
    detectorKey = key;
    // Every creation carries its generation: a close and a reopen with the
    // same served numbers make the same key, and the slower creation would
    // otherwise be adopted over the newer one and leak (review, 2026-11-24).
    const gen = detectorGen;
    if (!det) return;
    const ortReady = window.ortReady
      || Promise.reject(new Error("onnxruntime-web is not loaded"));
    // Created on the wake word's lane: sessions one after another (wake.js,
    // iOS) and no run of the other detector in between.
    ortReady.then((ort) => env.ortLane(() => createSpeechDetector({
      ort, modelUrl: det.model, threshold: det.threshold,
      minSpeechMs: det.min_speech_ms, onFire: onSpeech,
    }))).then((d) => {
      if (gen !== detectorGen) { releaseDetector(d); return; }
      detector = d;
    }).catch((e) => {
      if (gen !== detectorGen) return;
      say("Speech detection did not start: " + words(e)
          + ". Say the wake word, or type.");
      env.showError("translator speech detector: " + words(e));
    });
  }

  function releaseDetector(d) {
    env.ortLane(() => d.release())
      .catch((e) => env.showError("speech detector release: " + words(e)));
  }

  // Any detector in hand or still being created is void from here.
  function dropDetector() {
    detectorGen += 1;
    if (!detector) return;
    const old = detector;
    detector = null;
    releaseDetector(old);
  }

  // From app.js's frame path, after cue suppression: the same 16 kHz frames
  // the pre-roll ring holds, as int16.
  function hear(buf) {
    if (!canHear()) return;
    const i16 = new Int16Array(buf);
    const f = new Float32Array(i16.length);
    for (let k = 0; k < i16.length; k++) f[k] = i16[k] / 32768;
    const d = detector;
    // A push queued behind a failure finds its detector gone and does nothing.
    env.ortLane(() => (d === detector ? d.push(f) : null)).catch((e) => {
      if (d !== detector) return;
      // The FIRST failure drops the detector and is said once; the key stays,
      // so it is not rebuilt in a loop. The wake word still starts a phrase.
      dropDetector();
      env.showError("translator speech detector: " + words(e));
      say("Speech detection stopped: " + words(e) + ". Say the wake word, or type.");
    });
  }

  function onSpeech(score) {
    if (!canHear()) { rearmSoon(); return; }
    // The lookback stops where the speech that fired began (18.6.4), so
    // those words are inside the turn.
    if (!env.beginPreroll(served.detector.min_speech_ms)) { rearmSoon(); return; }
    env.send({ type: "translator_speech", chat: chatId, score, ts_ms: Date.now() });
  }

  function rearm() {
    clearTimeout(rearmTimer);
    if (detector) detector.rearm();
  }
  function rearmSoon() {
    clearTimeout(rearmTimer);
    rearmTimer = setTimeout(rearm, REARM_AFTER_REJECT_MS);
  }
  // app.js: the daemon answered this page's speech start with a wake_reject.
  function rejected() { rearmSoon(); }

  // -- device mode (AC-842) ------------------------------------------------ //
  function syncEngine() {
    const cfg = chatId && served.on ? served.engine : null;
    const key = cfg ? cfg.worker + " " + cfg.models : "";
    if ((engine ? engine.key : "") === key) return;
    if (engine) {
      // Every request still waiting is answered with an error FIRST (its
      // translate_result goes out), then the worker goes.
      const old = engine;
      engine = null;
      old.stop(new Error("the translator on this device was closed"));
    }
    if (key) engine = loadEngine(cfg, key);
  }

  function loadEngine(cfg, key) {
    const e = { key, worker: null, rpc: null, ready: null, stop: null, error: "",
                loaded: false };
    const waits = new Map();
    let seq = 0;
    const failAll = (err) => {
      for (const w of waits.values()) w.reject(err);
      waits.clear();
    };
    // `transfer` hands the model buffers to the worker instead of copying
    // about 72 MB on the main thread.
    const call = (transfer, name, ...args) => new Promise((resolve, reject) => {
      if (!e.worker) { reject(new Error("the engine is not running")); return; }
      seq += 1;
      waits.set(seq, { resolve, reject });
      e.worker.postMessage({ id: seq, name, args }, transfer);
    });
    e.rpc = (name, ...args) => call([], name, ...args);
    e.stop = (err) => {
      failAll(err);
      if (e.worker) e.worker.terminate();
      e.worker = null;
    };
    e.ready = (async () => {
      e.worker = new Worker(cfg.worker);
      e.worker.onmessage = ({ data }) => {
        const w = data && waits.get(data.id);
        if (!w) return;
        waits.delete(data.id);
        if (data.error) w.reject(new Error(data.error.message || data.error.name || "the engine failed"));
        else w.resolve(data.result);
      };
      e.worker.onerror = (ev) => {
        ev.preventDefault();
        failAll(new Error(ev.message || "the engine stopped"));
      };
      await e.rpc("initialize", { useNativeIntGemm: false, cacheSize: 0 });
      for (const [from, to] of [[sideLang(0), sideLang(1)], [sideLang(1), sideLang(0)]]) {
        const base = cfg.models + from + "-" + to + "/";
        const [model, shortlist, vocab] = await Promise.all(
          ["model", "lex", "vocab"].map((part) => fetchBytes(base + part)));
        await call([model, shortlist, vocab], "loadTranslationModel", { from, to },
                   { model, shortlist, vocabs: [vocab, vocab] });
      }
    })();
    e.ready.then(() => {
      e.loaded = true;
      if (engine === e) paintHead();
    }, (err) => {
      e.error = "this device could not load the translator (" + words(err) + ")";
      if (engine !== e) return;
      say("Nothing can be translated here: " + e.error + ".");
      env.showError("translator, device mode: " + e.error);
      paintHead();
    });
    paintHead();
    return e;
  }

  async function fetchBytes(url) {
    const r = await fetch(url);
    if (!r.ok) {
      const d = await r.json().catch(() => ({}));
      throw new Error(d.error || ("HTTP " + r.status + " for a model file"));
    }
    return r.arrayBuffer();
  }

  // Every request gets an answer: the text, or the words of why not. The
  // daemon says its failure line and keeps listening; it never translates in
  // this page's place (AC-842, fail fast).
  async function answerRequest(m) {
    const rid = m.rid;
    // THIS request's engine, held across the awaits: a close or a switch in
    // between answers it with an error, never with another engine's work.
    const e = engine;
    try {
      if (!e) throw new Error("this device has no translator loaded");
      await e.ready;
      const out = await e.rpc("translate", {
        models: [{ from: m.src, to: m.tgt }],
        texts: [{ text: String(m.text || ""), html: false }],
      });
      const text = out && out[0] && out[0].target ? String(out[0].target.text || "") : "";
      env.send({ type: "translate_result", rid, text });
    } catch (err) {
      const why = e && e.error ? e.error : words(err);
      if (m.purpose !== "caption") say("Not translated on this device: " + why + ".");
      env.send({ type: "translate_result", rid, error: why });
    }
  }

  // -- the controls -------------------------------------------------------- //
  // AC-831: the NEXT phrase only. The button paints from the daemon's
  // `translator_state`, never from the press.
  function pressSide(i) {
    const lang = sideLang(i);
    if (!chatId || !lang) return;
    if (!env.send({ type: "translator_side", chat: chatId,
                    lang: forced === lang ? null : lang })) {
      say("Not connected: the choice did not reach Butler.");
    }
  }

  // AC-832: the last pair, the other way.
  function pressRedo() {
    const last = pairs[pairs.length - 1];
    if (!chatId || !last || redoPending) return;
    if (env.send({ type: "translator_redo", chat: chatId, msg: last.msg })) {
      redoPending = true;
      paintRedo();
    } else {
      say("Not connected: nothing was redone.");
    }
  }

  // AC-834: per chat, the daemon's answer painted.
  async function pressRemember() {
    const id = chatId;
    const sw = $("trRemember");
    if (!id || sw.disabled) return;
    sw.disabled = true;
    try {
      const r = await fetch("/api/chats/" + encodeURIComponent(id) + "/memory", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ remember: !remember }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.error || ("HTTP " + r.status));
      if (id !== chatId) return;
      remember = !!(d.origin && d.origin.memory);
      notice = "";
      paintNotice();
      env.toast(remember ? "Memory may learn from this chat" : "Memory will not learn from this chat");
    } catch (e) {
      say("The memory switch did not change: " + words(e) + ".");
      env.showError("translator memory switch: " + words(e));
    } finally {
      sw.disabled = false;
      paintRemember();
    }
  }

  // AC-835: shown, not spoken. The daemon decides that; this sends the text.
  function submitTyped(e) {
    e.preventDefault();
    const box = $("trInput");
    const text = box.value.trim();
    if (!text || !chatId) return;
    if (env.sendTyped(text)) box.value = "";
    else say("Not connected: nothing was sent. The text is still in the box.");
  }

  // The pill is the view's one voice control: it starts listening when the
  // microphone is off and stops a phrase in flight (the page's one stop,
  // AC-111). While listening it does nothing, and says so.
  function pressPill() {
    const w = env.view().word;
    if (w === "off") env.micAction().act();
    else if (BUSY.has(w)) env.stopTurn();
  }

  // -- drawing ------------------------------------------------------------- //
  function say(text) {
    notice = text;
    paintNotice();
  }

  function paintNotice() {
    const text = notice || (served.where !== "device" && served.state_text) || "";
    const box = $("trState");
    box.textContent = text;
    box.hidden = !text;
  }

  function whereWords() {
    if (served.where === "device") {
      if (!engine) return "Translated on this device";
      if (engine.error) return "Not loaded on this device";
      return engine.loaded ? "Translated on this device" : "Loading on this device";
    }
    if (served.state === "starting") return "Starting on the desk";
    if (served.state === "failed") return "Stopped on the desk";
    return "Translated on the desk";
  }

  function paintHead() {
    if (!chatId) return;
    $("trLangA").textContent = label(sideLang(0));
    $("trLangB").textContent = label(sideLang(1));
    $("trLangA").lang = sideLang(0);
    $("trLangB").lang = sideLang(1);
    $("trHeadA").textContent = label(sideLang(0));
    $("trHeadB").textContent = label(sideLang(1));
    $("trWhere").textContent = whereWords();
    paintNotice();
  }

  function paintRemember() {
    const sw = $("trRemember");
    sw.setAttribute("aria-checked", String(remember));
    $("trRememberSub").textContent = remember
      ? "Butler's memory may learn from this chat."
      : "Kept in your chats, not learned from.";
  }

  function paintSides() {
    for (const [id, i] of [["trSideA", 0], ["trSideB", 1]]) {
      const lang = sideLang(i);
      const on = !!lang && forced === lang;
      const b = $(id);
      b.querySelector(".l").textContent = label(lang);
      b.querySelector(".k").textContent = on ? "Next phrase is" : "Next phrase";
      b.setAttribute("aria-pressed", String(on));
      b.setAttribute("aria-label", "Next phrase is " + label(lang) + (on ? ", chosen" : ""));
    }
  }

  function paintRedo() {
    redoBtn.disabled = redoPending;
  }

  function detailFor(word) {
    if (word === "off") return "Tap to listen";
    if (word === "nolink") return "Reconnecting";
    if (word === "error") return "Still listening";
    if (word === "listening") return forced ? "Next: " + label(forced) : "Either language";
    if (word === "hearing") return live && live.src ? label(live.src) : "";
    if (word === "translating") return live && live.tgt ? "Into " + label(live.tgt) : "";
    const last = pairs[pairs.length - 1];
    return word === "speaking" && last ? "In " + label(last.tgt) : "";
  }

  function paintPill() {
    const v = env.view();
    const word = v.word === "listening" && failure ? "error" : v.word;
    view.dataset.tr = word;
    const detail = detailFor(word);
    $("trPillWord").textContent = WORD[word] || word;
    $("trPillDetail").textContent = detail;
    const pill = $("trPill");
    const act = word === "off" ? "Tap to start listening"
      : BUSY.has(word) ? "Tap to stop" : "";
    pill.setAttribute("aria-label", [WORD[word] || word, detail, act]
      .filter(Boolean).join(". "));
    pill.setAttribute("aria-disabled", String(!act));
  }

  // THE ONE WRITER of #trLive (18.6.7): the phrase being heard, its
  // translation streaming under it (AC-836).
  function renderTrLive() {
    const box = $("trLive");
    const v = chatId ? env.view() : { word: "" };
    const show = !!live && (v.word === "hearing" || v.word === "translating");
    box.hidden = !show;
    if (!show) return;
    box.className = "trpair live " + sideOf(live.src);
    const hearing = v.word === "hearing";
    const who = box.querySelector(".trwho .w");
    who.textContent = hearing ? (live.src ? "Hearing " + label(live.src) : "Hearing you")
      : "Translating";
    const orig = box.querySelector(".trorig");
    orig.replaceChildren(live.committed + (live.committed && live.tentative ? " " : ""),
                         el("span", "tent", live.tentative));
    orig.lang = live.src || "";
    const text = box.querySelector(".trtext");
    text.replaceChildren(live.fixed + (live.fixed && live.live ? " " : ""),
                         el("span", "tent", live.live));
    if (hearing) text.append(el("span", "trcaret"));
    text.lang = live.tgt || "";
  }

  function renderFail() {
    const box = $("trFail");
    box.hidden = !failure;
    if (!failure) return;
    box.querySelector(".msg").textContent = "Not translated. " + failure.message;
    box.querySelector(".sub").textContent = failure.stage === "speech"
      ? "Shown, not heard: the voice failed."
      : "Butler said this aloud and is still listening.";
  }

  function pairEl(p, last) {
    const d = el("article", "trpair " + sideOf(p.src));
    d.dataset.msg = p.msg;
    d.append(el("div", "trwho", label(p.src) + " to " + label(p.tgt)));
    const o = el("div", "trorig", p.original);
    o.lang = p.src || "";
    const t = el("div", "trtext", p.text);
    t.lang = p.tgt || "";
    d.append(o, t);
    if (last) {
      const acts = el("div", "tracts");
      acts.append(redoBtn);
      d.append(acts);
    }
    return d;
  }

  function renderPairs() {
    $("trPairs").replaceChildren(...pairs.map((p, i) => pairEl(p, i === pairs.length - 1)));
    redoBtn.hidden = !pairs.length;
    paintRedo();
  }

  function flipLine(lang, own, parts, newest) {
    const n = el("div", "trfline " + (own ? "own" : "them") + (newest ? " newest" : ""));
    n.lang = lang;
    n.append(...parts);
    return n;
  }

  function renderFlip() {
    view.classList.toggle("flipped", flipped);
    $("trFlip").setAttribute("aria-pressed", String(flipped));
    if (!flipped) return;
    for (const [box, i] of [[$("trTop"), 1], [$("trBottom"), 0]]) {
      const lang = sideLang(i);
      box.replaceChildren(el("div", "trfhead", label(lang)));
      const rows = pairs.slice(-FLIP_ROWS);
      rows.forEach((p, k) => {
        const own = p.src === lang;
        box.append(flipLine(lang, own, [own ? p.original : p.text],
                            k === rows.length - 1 && !live && !failure && !own));
      });
      if (live && live.src) {
        const own = live.src === lang;
        const parts = own
          ? [live.committed + " ", el("span", "tent", live.tentative)]
          : [live.fixed + " ", el("span", "tent", live.live)];
        box.append(flipLine(lang, own, parts, !own));
      }
      if (failure) box.append(flipLine(lang, false, [failure.message], false));
    }
  }

  function nearBottom() {
    return list.scrollHeight - list.scrollTop - list.clientHeight < NEAR_BOTTOM_PX;
  }
  function stick(force) {
    if (force || nearBottom()) list.scrollTop = list.scrollHeight;
  }

  // The phrase being heard moved: its live line and the flip view follow.
  function repaintLive() {
    renderTrLive();
    renderFlip();
    stick(false);
  }

  function render(force) {
    if (!chatId) return;
    const was = nearBottom();
    renderPairs();
    renderTrLive();
    renderFail();
    renderFlip();
    paintSides();
    paintPill();
    stick(force || was);
  }

  // app.js's paint(): the page's state moved. A capture opening starts a new
  // live line; a phrase over (a pair, a failure, nothing heard) ends it.
  function paint() {
    if (!chatId) return;
    const word = env.view().word;
    if (word !== lastWord) {
      if (word === "hearing") {
        live = { committed: "", tentative: "", fixed: "", live: "",
                 src: forced || "", tgt: "" };
        failure = null;
      } else if (word !== "translating") {
        live = null;
      }
      if (word === "listening" || word === "translating") rearm();
      lastWord = word;
      renderFail();
      repaintLive();
    }
    paintPill();
  }

  // -- wiring -------------------------------------------------------------- //
  $("trClose").onclick = exit;
  $("trFlip").onclick = () => { flipped = !flipped; renderFlip(); };
  $("trSideA").onclick = () => pressSide(0);
  $("trSideB").onclick = () => pressSide(1);
  redoBtn.onclick = pressRedo;
  $("trRemember").onclick = pressRemember;
  $("trPill").onclick = pressPill;
  $("trForm").addEventListener("submit", submitTyped);
  // A draft in the box: Escape clears it and goes no further (the global
  // order would close the view, AC-112).
  $("trInput").addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || !e.target.value) return;
    e.target.value = "";
    e.stopPropagation();
    e.preventDefault();
  });

  return { open, close, isOpen, chat, exit, takes, onFrame, adoptsTurn,
           daemonError, rejected, hear, paint, refresh };
}
