"""Walk the live translator's page against a SCRATCH daemon (docs/live-
translator.md 18.4, 18.6.7; AC-826, AC-831, AC-832, AC-833, AC-835, AC-842,
AC-843, AC-846, AC-847).

    python -X utf8 test/manual/probe_translator.py [--headed] [--keep]

It OWNS its daemon: port 8799, plain http on 127.0.0.1, a fresh data root
under E:/Butler-Scratch/, `hotkeys_enabled: false` before boot (a scratch
desk agent would take the owner's keys), the translator on, the real
recognizer (Nemotron on the CPU, `language: auto`) and harness brain mode. It
never touches 8140-8142 or the owner's records. The daemon is killed by the
PID that started it (`taskkill /T`) and by the PID found LISTENING on its own
port, never by name, and its folder is deleted unless `--keep`.

WRITES SETTINGS on that scratch daemon only (`translator_where`, `ui_style`,
`theme`). Reads the wire with `page.on("websocket")` (patchright runs no init
script, test/AGENTS.md); drives the page with real clicks and keys.

Phase A, a SILENT fake microphone (so no phrase starts by itself): the entry,
the birth, a typed translation, a side button for one phrase, redo, flip,
the memory switch, close, Escape, device mode, and screenshots at 390 x 844
and 1440 x 900 in Lantern and Caption, dark and light. Phase B, a fake
microphone playing a recorded English phrase: speech starts a capture with no
wake word and the translation is spoken. Exit 0 only when every step passed.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import wave
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PORT = 8799
URL = f"http://127.0.0.1:{PORT}/"
SCRATCH = Path("E:/Butler-Scratch")
SPOKEN_WAV = Path("E:/Butler-Spike/translator/fakemic.wav")
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
SHOTS = Path(os.environ.get(
    "TR_SHOTS", "C:/Users/user/AppData/Local/Temp/claude/cc49f60e23d69f6c/"
    "09bbcf41-699e-4611-a58f-f8fb98de43b7/scratchpad/trshots"))
HEADED = "--headed" in sys.argv
KEEP = "--keep" in sys.argv
# `--only=AD` runs those phases alone (C needs A's chat). The default is all.
ONLY = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--only=")), "ABDC")
FORBIDDEN_PORTS = {8140, 8141, 8142, 8765, 8788, 8794, 8796, 8798}

SETTINGS = {
    "hotkeys_enabled": False,
    "translator_enabled": True,
    "asr_model": "nemotron-3.5-asr-streaming-0.6b",
    "asr_backend": "cpu",
    "language": "auto",
    "brain_mode": "harness",
}

results: list[tuple[str, bool, str]] = []
SEEN: dict = {}            # the translator chat phase A births, for phase C


def step(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, bool(ok), detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""),
          flush=True)
    return bool(ok)


# --------------------------------------------------------------------------- #
# the scratch daemon
# --------------------------------------------------------------------------- #
class Daemon:
    def __init__(self):
        assert PORT not in FORBIDDEN_PORTS
        SCRATCH.mkdir(parents=True, exist_ok=True)
        self.dir = SCRATCH / f"tr-probe-{int(time.time())}"
        self.records = self.dir / ".butler"
        self.records.mkdir(parents=True)
        (self.records / "settings.json").write_text(json.dumps(SETTINGS),
                                                   encoding="utf-8")
        self.log = self.dir / "daemon.log"
        self.proc = None

    def start(self):
        env = {k: v for k, v in os.environ.items()
               if k not in ("BUTLER_STATE", "BUTLER_DATA", "BUTLER_PORT")}
        env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        py = REPO / ".venv" / "Scripts" / "python.exe"
        self.handle = open(self.log, "wb")
        self.proc = subprocess.Popen(
            [str(py), "-X", "utf8", "-m", "daemon.butlerd", "--port", str(PORT),
             "--no-tls", "--host", "127.0.0.1", "--data", str(self.dir)],
            cwd=str(REPO), env=env, stdout=self.handle, stderr=subprocess.STDOUT)
        print(f"scratch daemon PID {self.proc.pid}, data {self.dir}", flush=True)
        for _ in range(240):
            time.sleep(1)
            if self.proc.poll() is not None:
                raise SystemExit(f"the scratch daemon exited; see {self.log}")
            try:
                self.get("/api/settings")
                return
            except Exception:
                continue
        raise SystemExit(f"the scratch daemon never answered; see {self.log}")

    def get(self, path):
        with urllib.request.urlopen(URL.rstrip("/") + path, timeout=30) as r:
            return json.loads(r.read())

    def post(self, path, body):
        req = urllib.request.Request(
            URL.rstrip("/") + path, data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"{}")

    def listening_pid(self):
        out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True).stdout
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[1].endswith(f":{PORT}") and "LISTENING" in line:
                return int(parts[-1])
        return None

    def kill(self):
        """The daemon's tree, by PID; the data folder stays."""
        for pid in {p for p in (self.proc.pid if self.proc else None,
                                self.listening_pid()) if p}:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True)
        self.proc.wait(timeout=20)
        self.handle.close()
        for _ in range(40):
            if self.listening_pid() is None:
                return
            time.sleep(0.5)
        raise SystemExit("the scratch daemon still listens after its kill")

    def restart_with(self, changes: dict):
        """Kill, rewrite settings.json with `changes`, boot on the same data."""
        self.kill()
        path = self.records / "settings.json"
        values = json.loads(path.read_text(encoding="utf-8"))
        values.update(changes)
        path.write_text(json.dumps(values), encoding="utf-8")
        self.start()

    def frozen(self):
        """A context in which the daemon's process is SUSPENDED (Windows
        NtSuspendProcess): frames the page sends then get no answer until it
        ends. Always resumed, also on an exception."""
        import contextlib
        import ctypes
        pid = self.listening_pid()
        assert pid, "nothing listens on the scratch port"
        k32, ntdll = ctypes.windll.kernel32, ctypes.windll.ntdll
        k32.OpenProcess.restype = ctypes.c_void_p
        handle = k32.OpenProcess(0x0800, False, pid)   # PROCESS_SUSPEND_RESUME
        assert handle, f"cannot open the daemon process {pid}"

        @contextlib.contextmanager
        def ctx():
            ntdll.NtSuspendProcess(ctypes.c_void_p(handle))
            try:
                yield
            finally:
                ntdll.NtResumeProcess(ctypes.c_void_p(handle))
                k32.CloseHandle(ctypes.c_void_p(handle))
        return ctx()

    def stop(self):
        for pid in {p for p in (self.proc.pid if self.proc else None,
                                self.listening_pid()) if p}:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True)
            print(f"killed scratch daemon tree by PID {pid}", flush=True)
        if self.proc:
            try:
                self.proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                print("the scratch daemon did not exit within 20 s", flush=True)
        self.handle.close()
        left = self.listening_pid()
        step("teardown: nothing listens on the scratch port", left is None,
             f"PID {left}" if left else "")
        if KEEP:
            print(f"--keep: left {self.dir}")
            return
        time.sleep(1)
        shutil.rmtree(self.dir, ignore_errors=True)
        step("teardown: the scratch folder is deleted", not self.dir.exists(),
             str(self.dir))


# --------------------------------------------------------------------------- #
# the wire, read passively
# --------------------------------------------------------------------------- #
class Wire:
    def __init__(self, page):
        self.got: list[dict] = []
        self.sent: list[dict] = []
        page.on("websocket", self._opened)

    def _opened(self, ws):
        if "/ws" not in ws.url or "/terminal" in ws.url:
            return
        ws.on("framereceived", lambda p: self._add(self.got, p))
        ws.on("framesent", lambda p: self._add(self.sent, p))

    @staticmethod
    def _add(into, payload):
        if isinstance(payload, (bytes, bytearray)):
            return
        try:
            into.append(json.loads(payload))
        except ValueError:
            pass

    def wait(self, page, pred, where="got", timeout=30.0, since=0):
        box = self.got if where == "got" else self.sent
        end = time.time() + timeout
        while time.time() < end:
            for m in box[since:]:
                if pred(m):
                    return m
            page.wait_for_timeout(100)
        return None

    def mark(self, where="got"):
        return len(self.got if where == "got" else self.sent)


def silent_wav(path: Path, seconds=60):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\0\0" * 16000 * seconds)


def launch(p, wav: Path):
    return p.chromium.launch(
        headless=not HEADED, executable_path=CHROME,
        args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
              f"--use-file-for-fake-audio-capture={wav.as_posix()}",
              "--autoplay-policy=no-user-gesture-required"])


def new_page(browser, w, h):
    ctx = browser.new_context(permissions=["microphone"], viewport={"width": w, "height": h})
    page = ctx.new_page()
    errs = []
    page.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
    # A failed resource is named by its URL (the console line says only
    # "Failed to load resource"), so it can be told apart from this change's.
    page.on("console", lambda m: errs.append("console: " + m.text)
            if m.type == "error" and "Failed to load resource" not in m.text else None)
    page.on("response", lambda r: errs.append(f"HTTP {r.status} {r.request.method} {r.url}")
            if r.status >= 400 else None)
    wire = Wire(page)
    return ctx, page, wire, errs


# What this change loads: a failure here is the translator's. Any other
# failed route (terminals switched off answer 404 by design, an unpaired
# WhatsApp 503) is printed and is not this walk's to judge.
OURS = ("/api/translator/", "/vendor/bergamot/", "/models/silero", "/translator.js",
        "/vad.js", "/ort18/", "/api/session/new", "/memory")


def no_errors(name, errs):
    ours = [e for e in errs if not e.startswith("HTTP ") or any(k in e for k in OURS)]
    others = sorted({e.split("?")[0] for e in errs if e not in ours})
    step(name, not ours, "; ".join(ours)[:400] or
         ("other routes failed, not this change's: " + "; ".join(others))[:400])


def visible(page, sel):
    return page.evaluate(
        "s => { const e = document.querySelector(s); if (!e || e.closest('[hidden]')) return false;"
        " const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; }", sel)


def settle(page):
    """Headless Chrome never finishes a CSS transition on its own
    (test/AGENTS.md): the phone drawer would never count as stable."""
    page.evaluate("() => document.getAnimations().forEach(a => {"
                  " if (a.effect && a.effect.getComputedTiming().endTime !== Infinity)"
                  " a.finish(); })")
    page.wait_for_timeout(150)


def open_drawer_for(page, sel):
    if not visible(page, sel) or page.evaluate(
            "() => matchMedia('(max-width: 900px)').matches"
            " && document.documentElement.dataset.drawer !== 'open'"):
        page.click("#burger")
        settle(page)


def open_entry(page):
    open_drawer_for(page, "#translatorBtn")
    page.click("#translatorBtn")


def pairs(page):
    return page.evaluate(
        "() => [...document.querySelectorAll('#trPairs .trpair')].map(p => ({msg: p.dataset.msg,"
        " orig: p.querySelector('.trorig').textContent, text: p.querySelector('.trtext').textContent}))")


def look(d, page, style, theme):
    d.post("/api/settings", {"ui_style": style, "theme": theme})
    page.wait_for_function(
        "([s, t]) => document.documentElement.dataset.style === s"
        " && document.documentElement.dataset.theme === t", arg=[style, theme], timeout=10000)
    page.wait_for_timeout(500)


def type_phrase(page, wire, text, timeout=40.0):
    since = wire.mark()
    page.fill("#trInput", text)
    page.press("#trInput", "Enter")
    return wire.wait(page, lambda m: m.get("type") in ("translation", "translator_failed"),
                     timeout=timeout, since=since)


def wait_listening(page, timeout=20000):
    page.wait_for_function(
        "() => document.getElementById('trView').dataset.tr === 'listening'", timeout=timeout)


# --------------------------------------------------------------------------- #
# phase A: silent microphone
# --------------------------------------------------------------------------- #
def phase_a(d, p, silent):
    browser = launch(p, silent)
    try:
        ctx, page, wire, errs = new_page(browser, 390, 844)
        page.goto(URL, wait_until="load")
        ready = wire.wait(page, lambda m: m.get("type") == "ready", timeout=30)
        tr = (ready or {}).get("translator") or {}
        step("ready carries the translator block, on", bool(tr.get("on")),
             json.dumps({k: tr.get(k) for k in ("on", "where", "state", "problem")}))
        # The desk engine may still be starting; the view says so meanwhile.
        if tr.get("state") != "ready":
            m = wire.wait(page, lambda m: m.get("type") == "translator"
                          and m.get("state") in ("ready", "failed"), timeout=120)
            step("the desk engine reports ready", bool(m) and m.get("state") == "ready",
                 json.dumps(m)[:200] if m else "no translator frame in 120 s")
        page.wait_for_function("() => !document.getElementById('translatorBtn').hidden",
                               timeout=10000)
        step("entry visible (served on)", True)

        since = wire.mark("sent")
        open_entry(page)
        page.wait_for_function("() => !document.getElementById('trView').hidden", timeout=15000)
        shown = wire.wait(page, lambda m: m.get("type") == "showing" and m.get("chat"),
                          where="sent", timeout=10, since=since)
        chat = (shown or {}).get("chat", "")
        SEEN["chat"] = chat
        # A newborn nobody spoke in is not listed yet (it has no file); its
        # record is readable by id.
        rec = d.get(f"/api/chats/{chat}") if chat else {}
        step("birth: view open, showing declared, a translator chat born",
             bool(chat) and (rec.get("origin") or {}).get("kind") == "translator",
             f"{chat} origin={rec.get('origin')}")
        # Long enough for the speech detector and the wake word to have run
        # side by side on the shared runtime (a broken run says so here).
        page.wait_for_timeout(15000)
        notice = page.evaluate("() => document.getElementById('trState').textContent")
        step("the view says no failure (detector running beside the wake word)",
             notice == "", notice)

        got = type_phrase(page, wire, "Good morning, how are you today?")
        ps = pairs(page)
        step("typed text is translated and shown as a pair (AC-835)",
             bool(got) and got.get("type") == "translation" and len(ps) == 1
             and ps[0]["text"] == got.get("text") and ps[0]["orig"].startswith("Good morning"),
             json.dumps(ps)[:200])
        spoke = [m for m in wire.got if m.get("type") == "speak_start"]
        step("typed text is not spoken", not spoke, f"{len(spoke)} speak_start")
        try:
            wait_listening(page)
            step("the view re-arms after a typed phrase", True)
        except Exception as e:
            step("the view re-arms after a typed phrase", False, str(e)[:120])

        # Side button: the NEXT phrase only (AC-831), painted from the daemon.
        since = wire.mark()
        page.click("#trSideB")
        st = wire.wait(page, lambda m: m.get("type") == "translator_state", since=since, timeout=10)
        pressed = page.get_attribute("#trSideB", "aria-pressed")
        b_lang = page.evaluate("() => document.querySelector('#trSideB .l').textContent")
        step("a side button is painted from translator_state", bool(st) and pressed == "true",
             f"next={st and st.get('next')} pressed={pressed} label={b_lang}")
        forced = (st or {}).get("next")
        got = type_phrase(page, wire, "Obrigado pela ajuda.")
        step("the forced side decides that phrase's source",
             bool(got) and got.get("src") == forced, json.dumps(got)[:200])
        page.wait_for_timeout(500)
        after = page.get_attribute("#trSideB", "aria-pressed")
        step("the forced side lasts one phrase only", after == "false", f"pressed={after}")
        try:
            wait_listening(page)
        except Exception:
            pass

        # Redo the last pair the other way (AC-832).
        before = pairs(page)
        since = wire.mark()
        page.click("#trRedo")
        redo = wire.wait(page, lambda m: m.get("type") == "translation" and m.get("redoes"),
                         since=since, timeout=40)
        page.wait_for_timeout(600)
        after_p = pairs(page)
        step("redo replaces the last pair's translation",
             bool(redo) and redo.get("redoes") == before[-1]["msg"] and len(after_p) == len(before)
             and after_p[-1]["text"] == redo.get("text"),
             json.dumps({"before": before[-1], "redo": redo and redo.get("text")})[:240])
        try:
            wait_listening(page, timeout=60000)
            step("the view re-arms after redo (spoken)", True)
        except Exception as e:
            step("the view re-arms after redo (spoken)", False, str(e)[:120])

        # Memory switch (AC-834).
        page.click("#trRemember")
        page.wait_for_function(
            "() => document.getElementById('trRemember').getAttribute('aria-checked') === 'true'",
            timeout=10000)
        rec = d.get(f"/api/chats/{chat}")
        step("the memory switch writes origin.memory and paints the answer",
             (rec.get("origin") or {}).get("memory") is True, json.dumps(rec.get("origin")))

        # Screenshots, phone and desk, both styles, both themes (AC-847).
        SHOTS.mkdir(parents=True, exist_ok=True)
        for w, h in ((390, 844), (1440, 900)):
            page.set_viewport_size({"width": w, "height": h})
            for style in ("lantern", "caption"):
                for theme in ("dark", "light"):
                    look(d, page, style, theme)
                    page.screenshot(path=str(SHOTS / f"tr-{w}-{style}-{theme}.png"))
        look(d, page, "lantern", "dark")
        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(300)

        # Flip view (AC-846).
        page.click("#trFlip")
        page.wait_for_timeout(400)
        flip = page.evaluate(
            "() => ({top: getComputedStyle(document.getElementById('trTop')).transform,"
            " shown: getComputedStyle(document.getElementById('trTop')).display,"
            " list: getComputedStyle(document.getElementById('trList')).display,"
            " lines: document.querySelectorAll('#trTop .trfline').length})")
        step("flip view turns the top half for the person across",
             flip["shown"] != "none" and flip["list"] == "none"
             and flip["top"].startswith("matrix(-1") and flip["lines"] > 0, json.dumps(flip))
        page.screenshot(path=str(SHOTS / "tr-390-lantern-dark-flipped.png"))
        page.set_viewport_size({"width": 1440, "height": 900})
        page.wait_for_timeout(300)
        page.screenshot(path=str(SHOTS / "tr-1440-lantern-dark-flipped.png"))
        page.set_viewport_size({"width": 390, "height": 844})
        page.click("#trFlip")

        # Close (AC-833): exit sent, ended broadcast, the current chat back.
        sent_mark, got_mark = wire.mark("sent"), wire.mark()
        page.click("#trClose")
        ex = wire.wait(page, lambda m: m.get("type") == "translator_exit", where="sent",
                       since=sent_mark, timeout=5)
        ended = wire.wait(page, lambda m: m.get("type") == "translator_ended", since=got_mark,
                          timeout=10)
        back = wire.wait(page, lambda m: m.get("type") == "showing" and m.get("chat") != chat,
                         where="sent", since=sent_mark, timeout=10)
        hidden = page.evaluate("() => document.getElementById('trView').hidden")
        step("close sends translator_exit, the view leaves, the current chat is shown",
             bool(ex) and bool(ended) and bool(back) and hidden,
             f"ended={ended and ended.get('why')} showing={back and back.get('chat')}")

        # Opening the translator chat from the list opens the view; Escape closes it.
        row_sel = f"#chatList [data-chat-id='{chat}']"
        open_drawer_for(page, row_sel)
        clicked = visible(page, row_sel)
        if clicked:
            page.click(row_sel)
        try:
            page.wait_for_function("() => !document.getElementById('trView').hidden", timeout=10000)
            reopened = len(pairs(page))
            step("a translator chat opened from the list opens the view with its pairs",
                 clicked and reopened >= 2, f"pairs={reopened} selector={row_sel}")
        except Exception as e:
            step("a translator chat opened from the list opens the view with its pairs",
                 False, f"clicked={clicked} {str(e)[:100]}")
        page.keyboard.press("Escape")
        page.wait_for_timeout(1000)
        step("Escape closes the view (the Tasks page's place)",
             page.evaluate("() => document.getElementById('trView').hidden"))

        # Device mode (AC-842): the page translates.
        got_mark = wire.mark()
        d.post("/api/settings", {"translator_where": "device"})
        dev = wire.wait(page, lambda m: m.get("type") == "translator" and m.get("where") == "device",
                        since=got_mark, timeout=15)
        step("device mode is served with an engine bundle",
             bool(dev) and bool(dev.get("engine")), json.dumps((dev or {}).get("engine")))
        open_entry(page)
        page.wait_for_function("() => !document.getElementById('trView').hidden", timeout=15000)
        try:
            page.wait_for_function(
                "() => /Translated on this device|Not loaded/.test(document.getElementById('trWhere').textContent)",
                timeout=90000)
        except Exception:
            pass
        where = page.evaluate("() => document.getElementById('trWhere').textContent")
        step("the device engine loads", where == "Translated on this device", where)
        sent_mark = wire.mark("sent")
        got = type_phrase(page, wire, "Where is the train station?", timeout=60)
        req = next((m for m in wire.got if m.get("type") == "translate_request"), None)
        res = wire.wait(page, lambda m: m.get("type") == "translate_result", where="sent",
                        since=sent_mark, timeout=5)
        step("device mode: request answered by the page, pair shown",
             bool(req) and bool(res) and "text" in res and not res.get("error")
             and bool(got) and got.get("type") == "translation"
             and got.get("text") == res.get("text"),
             json.dumps({"result": res, "pair": got and got.get("text")})[:240])
        page.screenshot(path=str(SHOTS / "tr-390-lantern-dark-device.png"))
        page.click("#trClose")
        page.wait_for_timeout(800)
        d.post("/api/settings", {"translator_where": "desk"})
        no_errors("no page error in phase A", errs)
        ctx.close()
    finally:
        browser.close()


# --------------------------------------------------------------------------- #
# phase B: a spoken phrase, no wake word
# --------------------------------------------------------------------------- #
def phase_b(d, p):
    if not (REPO / "web" / "models" / "silero_vad_v5.onnx").exists():
        step("spoken phrase (vad.js model present)", False, "web/models/silero_vad_v5.onnx missing")
        return
    browser = launch(p, SPOKEN_WAV)
    try:
        ctx, page, wire, errs = new_page(browser, 390, 844)
        page.goto(URL, wait_until="load")
        wire.wait(page, lambda m: m.get("type") == "ready", timeout=30)
        page.wait_for_function("() => !document.getElementById('translatorBtn').hidden",
                               timeout=30000)
        open_entry(page)
        page.wait_for_function("() => !document.getElementById('trView').hidden", timeout=15000)
        fire = wire.wait(page, lambda m: m.get("type") == "translator_speech", where="sent",
                         timeout=40)
        step("speech starts a capture with no wake word (AC-843)", bool(fire),
             json.dumps(fire) if fire else "no translator_speech in 40 s")
        start = wire.wait(page, lambda m: m.get("type") == "capture_start", timeout=10)
        tr = wire.wait(page, lambda m: m.get("type") in ("translation", "translator_failed"),
                       timeout=60)
        spoke = wire.wait(page, lambda m: m.get("type") == "speak_start", timeout=30)
        step("the phrase is translated and spoken",
             bool(start) and bool(tr) and tr.get("type") == "translation" and bool(spoke),
             json.dumps({"capture": bool(start), "pair": tr and {k: tr.get(k) for k in
                         ("original", "text", "src", "tgt")}, "voice": spoke and spoke.get("lang")})[:300])
        caps = [m for m in wire.got if m.get("type") == "translator_caption"]
        step("captions arrived while hearing (AC-836)", len(caps) > 0, f"{len(caps)} captions")
        page.wait_for_timeout(1500)
        page.screenshot(path=str(SHOTS / "tr-390-lantern-dark-spoken.png"))
        no_errors("no page error in phase B", errs)
        ctx.close()
    finally:
        browser.close()


# --------------------------------------------------------------------------- #
# phase D: a speech start the daemon never answers; the Tasks page over the view
# --------------------------------------------------------------------------- #
def count_sent(wire, kind, since):
    return sum(1 for m in wire.sent[since:] if m.get("type") == kind)


def phase_d(d, p):
    """Review findings 1 and 4. The recording loops every 14.8 s and speaks
    from 5.0 s to 10.8 s of it, so every 15 s window holds a speech start."""
    browser = launch(p, SPOKEN_WAV)
    try:
        ctx, page, wire, errs = new_page(browser, 1440, 900)
        page.goto(URL, wait_until="load")
        wire.wait(page, lambda m: m.get("type") == "ready", timeout=30)
        page.wait_for_function("() => !document.getElementById('translatorBtn').hidden",
                               timeout=30000)
        open_entry(page)
        page.wait_for_function("() => !document.getElementById('trView').hidden", timeout=15000)
        # One whole phrase first: the detector is loaded and the view is back
        # to listening, so the next fire is the one under test.
        first = wire.wait(page, lambda m: m.get("type") == "translation", timeout=90)
        try:
            wait_listening(page, timeout=60000)
        except Exception:
            pass
        step("phase D: a first phrase completes", bool(first))

        # Finding 4: the Tasks page over the view; the speech goes on, and no
        # phrase starts under it.
        page.click("#acctBtn")
        settle(page)
        page.click("#tasksPageBtn")
        settle(page)
        since = wire.mark("sent")
        page.wait_for_timeout(8000)
        under = count_sent(wire, "translator_speech", since)
        step("no speech start while the Tasks page covers the view (finding 4)",
             under == 0, f"{under} translator_speech under the Tasks page")
        page.keyboard.press("Escape")
        settle(page)
        tasks_shut = page.evaluate("() => document.getElementById('tasksPage').hidden")
        view_up = page.evaluate("() => !document.getElementById('trView').hidden")
        step("Escape shuts the Tasks page first, the view stays", tasks_shut and view_up)
        # Back to listening with the detector armed before the next test.
        try:
            wait_listening(page, timeout=60000)
        except Exception:
            pass
        page.wait_for_timeout(1500)

        # Finding 1: the daemon is frozen, so a fire gets no capture_start and
        # no wake_reject; the page gives the pre-roll up after 2.5 s. A
        # re-armed detector fires AGAIN while the daemon is still frozen.
        # 15 s: the first fire may come late in a pause of the recording, and
        # the page's give-up (2.5 s) plus the re-arm delay (1 s) must fit.
        # The page is read just AFTER the suspend: a fire in the moment before
        # it may already have opened a capture, and the page then sits in
        # "hearing" for the whole freeze, which tests nothing (a full run,
        # 2026-11-25: 0 speech starts frozen, no capture_start 30 s after).
        # A frozen daemon sends nothing new, so only such a capture shows;
        # its phrase is let finish and the freeze is tried again.
        for attempt in range(1, 4):
            wait_listening(page, timeout=60000)
            since, got_mark = wire.mark("sent"), wire.mark()
            t0 = time.time() * 1000
            with d.frozen():
                page.wait_for_timeout(300)
                tr = page.evaluate("() => document.getElementById('trView').dataset.tr")
                opened = any(m.get("type") == "capture_start" for m in wire.got[got_mark:])
                clean = tr == "listening" and not opened
                if clean:
                    page.wait_for_timeout(14700)
                at = [round((m.get("ts_ms", 0) - t0) / 1000, 1) for m in wire.sent[since:]
                      if m.get("type") == "translator_speech"]
            if clean:
                break
            print(f"freeze attempt {attempt}: the page was {tr!r} (capture_start {opened}); "
                  "again after its phrase", flush=True)
            wire.wait(page, lambda m: m.get("type") in ("translation", "translator_failed"),
                      since=got_mark, timeout=90)
        step("phase D: the freeze found the page listening", clean,
             f"attempt {attempt}, page {tr!r}, capture_start before the freeze {opened}")
        step("a speech start nobody answered leaves the detector armed (finding 1)",
             len(at) >= 2, f"{len(at)} translator_speech while the daemon was frozen, at {at} s")
        later = wire.wait(page, lambda m: m.get("type") == "capture_start",
                          since=got_mark, timeout=30)
        step("a later phrase still starts a capture (finding 1)", bool(later))
        wire.wait(page, lambda m: m.get("type") in ("translation", "translator_failed"),
                  since=got_mark, timeout=60)
        try:
            wait_listening(page, timeout=60000)
        except Exception:
            pass

        page.click("#trClose")
        page.wait_for_timeout(800)
        no_errors("no page error in phase D", errs)
        ctx.close()
    finally:
        browser.close()


# --------------------------------------------------------------------------- #
# phase C: a translator chat opened as an ordinary chat (served `on` false)
# --------------------------------------------------------------------------- #
def phase_c(d, p, silent):
    """Review finding 2. An English-only recognizer is a STATIC problem, so
    the served block says `on: false` while the desk engine still runs: the
    chat opens as an ordinary chat, and a typed phrase there is translated,
    shown and not spoken -- its `translation` is the turn's last frame."""
    chat = SEEN.get("chat")
    if not chat:
        step("phase C has phase A's translator chat", False)
        return
    d.restart_with({"asr_model": "parakeet-unified-en-0.6b"})
    browser = launch(p, silent)
    try:
        ctx, page, wire, errs = new_page(browser, 1440, 900)
        page.goto(URL, wait_until="load")
        ready = wire.wait(page, lambda m: m.get("type") == "ready", timeout=60)
        tr = (ready or {}).get("translator") or {}
        if tr.get("state") != "ready":
            wire.wait(page, lambda m: m.get("type") == "translator"
                      and m.get("state") in ("ready", "failed"), timeout=120)
        step("phase C: served off by a static problem",
             tr.get("on") is False and bool(tr.get("problem")), str(tr.get("problem"))[:120])
        page.wait_for_function(
            "() => /Listening/.test(document.getElementById('stateKicker').textContent)",
            timeout=30000)
        page.click(f"#chatList [data-chat-id='{chat}']")
        page.wait_for_timeout(1500)
        step("the translator chat opens as an ordinary chat",
             page.evaluate("() => document.getElementById('trView').hidden"))
        since = wire.mark()
        page.fill("#input", "See you tomorrow morning.")
        page.press("#input", "Enter")
        got = wire.wait(page, lambda m: m.get("type") in ("translation", "translator_failed"),
                        since=since, timeout=40)
        try:
            page.wait_for_function(
                "() => /Listening/.test(document.getElementById('stateKicker').textContent)",
                timeout=10000)
            back = True
        except Exception:
            back = False
        word = page.evaluate("() => document.getElementById('stateKicker').textContent")
        step("a typed translation there re-arms the page (finding 2)",
             bool(got) and got.get("type") == "translation" and back,
             f"frame={got and got.get('type')} pill={word}")
        no_errors("no page error in phase C", errs)
        ctx.close()
    finally:
        browser.close()


def main() -> int:
    from patchright.sync_api import sync_playwright
    d = Daemon()
    silent = d.dir / "silent.wav"
    silent_wav(silent)
    try:
        d.start()
        with sync_playwright() as p:
            try:
                if "A" in ONLY:
                    phase_a(d, p, silent)
            except Exception as e:                                 # noqa: BLE001
                step("phase A ran to its end", False, repr(e)[:300])
            try:
                if "B" in ONLY:
                    phase_b(d, p)
            except Exception as e:                                 # noqa: BLE001
                step("phase B ran to its end", False, repr(e)[:300])
            try:
                if "D" in ONLY:
                    phase_d(d, p)
            except Exception as e:                                 # noqa: BLE001
                step("phase D ran to its end", False, repr(e)[:300])
            try:
                if "C" in ONLY:
                    phase_c(d, p, silent)
            except Exception as e:                                 # noqa: BLE001
                step("phase C ran to its end", False, repr(e)[:300])
    finally:
        d.stop()
    failed = [n for n, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)} of {len(results)} steps passed")
    for n in failed:
        print("FAILED:", n)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
