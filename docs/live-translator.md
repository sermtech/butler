# Live translator: Butler interprets between Brazilian Portuguese and English

Status: PROPOSAL, 2026-11-06. Spike S1-S4 run on the desk (section 9); phone S5 and S6 owed. Criteria AC-824..AC-851 are a
proposal until the owner promotes them into `plan.md`; 852-859 reserved.
Every number below is a [TARGET] or [READ] until the spike measures it.

## 0. Owner rulings (interview, 2026-11-06)

- R1. Three scenes: face-to-face on the phone, face-to-face at the desk, and
  listen-only captions. The spike proves **phone face-to-face** first.
- R2. Online first. The phone stays the existing web page; it needs the desk
  or the internet. An offline native app is a later phase (backlog).
- R3. Hands-free with override: Butler listens continuously, decides
  pt-BR or English per phrase, translates at the pause, and does not hear
  itself. A tap forces the language of the next phrase or redoes the last.
- R4. Output: the translation is spoken in the target language's voice, and
  the screen shows a running transcript of original plus translation.
- R5. Pure translator: while the mode is on, nothing heard is a Butler
  command, except the exit phrase (TR-6). Exit also by a tap.
- R6. A session is saved as its own chat. Memory does NOT learn from it by
  default (owner, 2026-11-06, revising the first answer): the setting
  `translator_memory` (default false) lets memory learn from every
  translator chat, and a per-chat action "Let memory learn from this chat"
  opts in one chat. The owner may turn the setting on at the desk; the
  laptop keeps it off unless Sam chooses.
- R7. Photos: v1 returns the extracted text and its translation as text in
  the chat. Overlay on the image and live camera go to the backlog.
- R8. v1 extras: session summary on exit, tone/formality control, and
  translation of typed text and of a WhatsApp/Telegram message. Personal
  glossary goes to the backlog.
- R9. Pass mark: median wait from end of speech to the first translated
  audio on the phone under 2 s [TARGET]; report how close to 1 s each engine
  gets.
- R10. Quality is judged on a public parallel speech set with an automatic
  score, not by hand rating.
- R11. Machines: the desk and the laptop (`laptop-host`). Not the Mac
  mini. The setting ships OFF everywhere.

## 1. What already exists [READ from code, 2026-11-06]

- Recognition: the streaming recognizer runs unpinned and transcribes both
  languages (`docs/language-auto.md` 1.2). It reports no language; language
  comes from TEXT via py3langid, 0.02 ms per call, floor 0.60 (4.2 there).
- Short words abstain or misfire: `sim` is named `en` at 0.514, `yes` 0.576,
  `no` 0.500 (`docs/language-auto.md` 4.2 [MEASURED 2026-09-11]). The chat
  uses a LATCH (abstain keeps the current language). Translation cannot copy
  that rule as is: in a two-person exchange the NEXT phrase usually comes
  from the OTHER person, so an abstention more likely means "the other
  language". The spike measures which prior wins (S4).
- Voices: Pocket TTS speaks English and Portuguese (`pt_rafael` on the
  laptop); first audio 39 ms (en) / 104 ms (pt) warm (MEMORY.md
  [MEASURED 2026-10-30]). `Hub._voice_for(language)` is the one voice
  resolver (AC-212); the translator must ask it, not pick voices itself.
- End of turn: the smart-turn endpointer (`endpointer` setting, default
  `smartturn`); a no-endpointer fallback waits `no_endpointer_silence_ms`
  700. The pause detector is likely the largest single slice of the 1 s
  goal.
- Images: attachments go to the brain directly; there is no separate vision
  model (`docs/attachments.md`, AC-815..AC-818). Photo translation reuses it.
- Brain: the configured LLM through ocbridge; long-lived callers use a POOL
  id (`pool:deepseek-flash`, `pool:glm-flash`), never a bare model id.
- Settings are generated from the daemon's schema (`daemon/settings.py`
  `GROUPS`, AC-41); a new group appears on the page with no page work.
- Nothing translates today: no `translat*` module or setting exists.

## 2. The spike (S1..S6), before any feature code

Scripts live in `test/manual/spike_translator_*.py`; results are written into
section 9 of this spec with [MEASURED] tags and the commit they ran at.

- **S1 Corpus.** FLEURS `pt_br` and `en_us` test splits (Google, Hugging
  Face `google/fleurs`). From memory, FLEURS is n-way parallel (sentences
  from FLoRes), so English audio has a Portuguese reference and the reverse;
  S1 confirms this before anything else depends on it. Take 100 clips per
  direction. Add 20 short replies per language (`sim`, `nao`, `ok`, `yes`,
  `thanks`, `pode ser`) synthesized by Pocket TTS, for the language test.
- **S2 Recognition.** Run every clip through the real streaming recognizer,
  unpinned, on the desk. Record word error rate per language and time from
  last audio byte to final text.
- **S3 Translation engines.** Same recognized text into each engine:
  E1 the brain via an ocbridge pool (two pool ids), E2 Google's keyless
  endpoint `translate.googleapis.com/translate_a/single?client=gtx` (owner,
  2026-11-06: whatever needs no signup; no DeepL, Azure or Google key exists
  on the desk). One request answered 200 in 0.68 s, "Where is the nearest
  pharmacy?" to "Onde fica a farmacia mais proxima?" [MEASURED 2026-11-06,
  one sample]. It is UNOFFICIAL (no SLA, may rate-limit or change) and has
  no formality control; if it wins the spike, v1 needs the owner either to
  accept that or to sign up for an official key (DeepL Free 500K or Azure
  F0 2M chars/month [READ, third-party 2026 blogs]). Score chrF (sacrebleu) on all; COMET (`wmt22-comet-da`) if it
  fits beside the loaded models on the 1080 Ti, else on CPU offline. Record
  time to first token and to full text. Also run each engine on the
  reference text (no recognition errors) to separate ASR loss from MT loss.
- **S4 Language decision.** On the S1 short replies and on alternating
  pairs, compare: (a) py3langid alone, (b) the chat's latch, (c) the
  "other person" prior on abstain. Count wrong-direction translations.
- **S5 Latency end to end.** Phone satellite on the tailnet to the desk:
  end of speech, endpointer fire, final text, language, translation first
  sentence, first audio byte at the phone. Median and p90 per engine, 50
  phrases. Try streaming: speak the first translated sentence before the
  rest arrives.
- **S6 Self-hearing.** With the phone speaker playing the translation at
  normal volume, confirm the mic gate stops the translation being
  re-translated (zero loops in 20 exchanges).

**Spike passes when:** median S5 under 2 s for at least one engine, S4 has
zero wrong-direction translations on the alternating pairs, S6 has zero
loops, and the chosen engine's chrF is not worse than the other's by more
than 2 points on reference text. The owner picks the engine from section 9.

## 3. Design (after the spike)

- TR-1 **One setting group, `translator`**, off by default:
  `translator_enabled` (false), `translator_engine` (choices from S3),
  `translator_formality` (`casual` default / `formal`), `translator_memory`
  (false, R6). `casual` means casual but respectful (owner, 2026-11-06):
  pt-BR uses `voce`, never `tu`, slang or swearing unless the speaker used
  it; English is friendly and plain, never curt. `formal` uses `o senhor /
  a senhora` and polite English. Formality applies only to an engine that
  can follow it (the brain); the settings page says so. Languages are a pair setting
  fixed to `pt-BR` and `en` in v1, shaped so more pairs need no new code.
- TR-2 **A translator chat** is a chat with its own origin kind, filed in
  the project on screen like any chat; it holds both originals and
  translations; memory skips it unless `translator_memory` is on or the
  chat was opted in (R6).
- TR-3 **Turn path.** In a translator chat, a finished utterance goes to the
  translator, never the brain's normal turn and never a tool. Language from
  text (S4's winning rule), translate, speak with `_voice_for(target)`,
  append both lines to the chat.
- TR-4 **Hearing itself.** The mic is gated while the translation plays
  (half-duplex); the gate re-arms on every terminal path, including a
  failed or cancelled synthesis (D-1).
- TR-5 **Overrides.** A tap sets the language of the next phrase; "redo"
  re-translates the last phrase in the opposite direction and replaces its
  line.
- TR-6 **Exit.** A tap, or the exit phrase, ends the session; nothing else
  is a command. The exit phrase is a wake word that is switched on
  (`wake_hey_butler` / `wake_hey_jarvis`, `docs/wake-words.md`) followed by
  "stop translating" or "parar traducao" (owner, 2026-11-06). The utterance
  after a wake fire is matched with case and accents ignored; if it is not
  an exit phrase it is translated like any other, and the wake does nothing.
- TR-7 **Session summary.** On exit the brain writes a short bilingual
  summary as the chat's last message.
- TR-8 **Text, messages and photos.** The same translator answers a typed
  or pasted text, a WhatsApp/Telegram message picked in Butler, and a photo
  (text blocks plus translations, as text).
- TR-9 **Failure is loud.** An engine error or timeout shows and speaks a
  short failure line in the user's language and keeps listening; it never
  switches engine silently (fail fast, no fallback).
- TR-10 **Help table.** `daemon/guide_features.py` gains the translator row
  in the build commit (BH-3).

## 4. Acceptance criteria (SUPERSEDED)

The first proposal's AC-824..AC-851 are replaced by section 18.3
(approved 2026-11-24, promoted to `plan.md` section 2): AC-824..AC-847
there, AC-848..AC-851 reserved for listen-only captions (T3). The old
list is deleted so each number means one criterion.

## 5. Scenarios

```gherkin
Feature: Live translator

  Background:
    Given translator_enabled is true
    And a translator chat is open on the phone

  Scenario: English to Portuguese
    When the guest says "Where is the nearest pharmacy?"
    And pauses
    Then Butler speaks the Portuguese translation in a Portuguese voice
    And the transcript shows the English line and the Portuguese line

  Scenario: A short reply after the other language
    Given the last phrase was English
    When the owner says "sim"
    Then it is translated to English as "yes"

  Scenario: Butler does not translate itself
    When Butler is speaking a translation
    Then nothing it says is transcribed as a new phrase

  Scenario: Butler's name is not a command here
    When someone says "Butler, open my email"
    Then the phrase is translated and no tool runs

  Scenario: Forced language
    When the owner taps "next is English"
    And says a phrase the detector would call Portuguese
    Then that one phrase is treated as English
    And the phrase after it is detected normally

  Scenario: Exit with summary
    When the owner says "Hey Butler, parar traducao"
    Then the session ends
    And a bilingual summary is the chat's last message

  Scenario: A wake without the exit phrase
    When the owner says "Hey Butler, where is the station?"
    Then the phrase is translated
    And the session continues

  Scenario: Engine down
    Given the translation engine is unreachable
    When the guest finishes a phrase
    Then Butler says the translation failed
    And keeps listening
    And no other engine is called

  Scenario: Disabled
    Given translator_enabled is false
    Then no Translator control is shown
    And starting a translator chat by API is refused

  Scenario: Photo of a menu
    When the owner attaches a photo of a Portuguese menu
    Then the chat shows each text block with its English translation
```

## 6. Build order

- T0 Spike S1..S6, results into section 9; owner picks the engine.
- T1 Settings group, translator chat, turn path, mic gate, overrides, exit,
  summary (AC-824..AC-833, AC-838..AC-841). Phone and desk.
- T2 Formality, text, messages, photos (AC-834..AC-837).
- T3 Listen-only captions (AC-842..; its own interview: continuous speech,
  whisper vs text, no turn-taking).
- Rollout: desk, then the laptop by the normal update procedure, setting
  left off there until the owner turns it on.

## 7. Open decisions

- OD-1 DECIDED: E2 is Google's keyless endpoint (S3).
- OD-2 DECIDED: memory off by default, setting plus per-chat opt-in (R6).
- OD-3 DECIDED: wake word plus "stop translating" / "parar traducao" (TR-6).
- OD-4 DECIDED: `casual` but respectful (TR-1).

## 8. What this could have wrong

- The pause detector may already spend most of the 1 s goal; reaching it may
  need a shorter pause in translator chats, which cuts long speakers mid-
  sentence. S5 decides.
- Phone speaker to phone mic echo may beat a simple gate if the page's echo
  cancellation is off; S6 decides.
- Memory learning from a guest's speech stores a third party's words (R6 is
  the owner's call; noted, not reopened).
- FLEURS is read speech; real conversation is messier, so its chrF
  overstates live quality.

## 9. Spike results (2026-11-06, desk, S1-S4 and the desk half of S5)

Scripts: `test/manual/spike_translator_audio.py` (S1, S2, speech timing),
`spike_translator_mt.py` (S3, translation timing), `spike_translator_langid.py`
(S4). Data and raw JSON outside the repo: `E:/Butler-Spike/translator/`.
NOT RUN: S5 on the real phone over the tailnet, S6 (self-hearing), COMET.
Try-it app for those runs: `test/manual/spike_translator_app.py` (usage in
its docstring; HTTPS on the desk's tailnet address, port 8788) serving
`spike_translator_app.html`: hands-free energy detection, mic gated while
speaking, one-shot language taps, redo, and per-phrase timing chips.

### 9.1 S1 corpus

FLEURS test splits, SHA256 checked against the Hugging Face `lfs.oid`. 349
sentence ids are shared by `pt_br` and `en_us` with matching translations, so
the set IS parallel [MEASURED]. Sample: 100 ids, seed 7, both directions
(200 clips), plus 20 short replies per language synthesized by Pocket
(`pt_rafael`, `en_alba`), padded 300 ms / 600 ms with silence.

### 9.2 S2 recognition [MEASURED, nemotron-3.5-asr-streaming-0.6b, cpu, accurate, unpinned]

| | WER mean | finalize_ms median / p90 | real-time factor |
|---|---|---|---|
| English (100) | 0.116 | 156 / 190 | 0.2 |
| Portuguese (100) | 0.091 | 147 / 181 | 0.2 |

- **The desk recognizer today is `parakeet-unified-en-0.6b`, English only**
  (`config/models.json`). The translator needs nemotron (already on disk
  in `models/`); T1 must decide how a translator chat gets it.
- Short replies: 40 of 40 produced text once padded; unpadded, `nao`, `ok`
  and `onde fica` came back empty. "nao" is heard as "No." and "see you" as
  "CU".

### 9.3 S3 translation quality [MEASURED, chrF, sacrebleu, 100 clips per direction]

| engine | en->pt from ref / from ASR | pt->en from ref / from ASR | errors |
|---|---|---|---|
| google (keyless) | 74.5 / 68.3 | 74.6 / 69.5 | 0 |
| brain `pool:glm-flash` | 73.5 / 67.8 | 72.9 / 69.3 | 0 |
| brain `pool:deepseek-flash` | 71.8 / 65.2 | 72.2 / 68.4 | 0 |

Recognition costs about 4-6 chrF points; the engines are within 2.7 of
each other. Read by hand, the brain repairs some recognition errors from
context ("lead great distances" -> "saltar") where Google translates the
error ("liderar"); chrF does not reward that.

### 9.4 S4 language decision [MEASURED, `dialogue.detect_language`, recognizer text]

- Long phrases: 200 of 200 right, none abstained; lowest confidence 0.997.
- Short replies at today's floor 0.60, wrong directions out of 40:

| rule on abstain | alternating | continuation |
|---|---|---|
| latch (keep previous) | 8 | 3 |
| other (flip to the other language) | 3 | 8 |

  The 3 that defeat both rules are confident misfires just over the floor:
  "Ok." (pt) -> en 0.643, "CU" -> pt 0.629, "No problem." -> pt 0.638.
- Floor 0.70 with the "other" rule: 0 of 40 wrong alternating, 8 of 40
  continuation (and latch at 0.70: 0 continuation, 8 alternating). **The
  0.70 was chosen on these same 40 phrases**, so it is a candidate, not a
  result, until a held-out set confirms it.
- Google's own detection (`sl=auto`) is worse: 5 of 40 wrong, naming
  "De nada" and "Por favor" Spanish.
- So short replies cannot be decided from text alone in both contexts; the
  override tap and "redo" (TR-5) carry the continuation case.

### 9.5 S5 latency, desk stages [MEASURED unless tagged]

| stage | median | source |
|---|---|---|
| end of speech to turn end (silence) | 608 ms | desk `voice-trace.log`, only 5 silence-ended turns, p90 640 |
| recognizer tail (`finalize_ms`) | ~150 ms | S2 |
| language decision | 0.02 ms | `docs/language-auto.md` 4.2 |
| translation, google (full text) | 118 ms (p90 166) | S3 sequential, 50 |
| translation, glm-flash (full / first token) | 2220 / 1820 ms (p90 4382) | S3 sequential, 50 |
| translation, deepseek-flash (full) | 3418 ms (p90 5830) | S3 sequential, 50 |
| first audio, Pocket warm | 129 ms en / 164 ms pt | S2 run, 25 each |
| phone to desk over the tailnet | NOT MEASURED | S5 phone half |

Stage sums (estimate, not an end-to-end run): **google about 1.0-1.05 s**,
glm-flash about 3.1 s, deepseek-flash about 4.3 s, before the phone hop.
Only Google is under the 2 s pass mark, and it is near the 1 s stretch
goal; the silence wait is then the largest slice.

### 9.6 Verdict against the spike's pass rule

- Latency under 2 s for one engine: PASS on the desk stage sum (google);
  the phone end-to-end run is still owed.
- Zero wrong directions on alternating pairs: FAIL at the daemon's floor;
  PASS at a tuned 0.70 with the "other" rule, pending a held-out set.
- Zero self-hearing loops: NOT RUN (needs the owner's phone).
- Chosen engine within 2 chrF of the other: PASS (google is highest).
- Owner's call: google (fast, best chrF, unofficial endpoint, no formality
  control) vs the brain (context repair and formality, 2-3x over budget).

## 10. Prior art and suggestions (research 2026-11-06)

Three Sonnet research passes (consumer phone apps, dedicated devices and pro
apps, research systems). Claims are [READ] from the cited pages; two were
re-checked at source (Silero VAD defaults in `utils_vad.py`; Hibiki-Zero
translates fr/es/pt/de INTO English only, 8-12 GB VRAM). No product documents
a silence-length setting, a mic gain knob, half-duplex vs barge-in, or a
short-phrase override; those were "not found", not "absent".

What the field does [READ]:
- Manual sides beside auto-detect: Google Conversation (one language at a
  time by default, a middle button for both), Samsung Interpreter (one mic
  per side), DeepL Voice (manual or automatic speaker detection); a
  Microsoft Translator reviewer says removing the per-language buttons cost
  accuracy. iTranslate detects only between the two chosen languages.
- Flipped or split screen for the other person: Microsoft ("Flip"), DeepL,
  iTranslate (used upside down), Samsung Fold dual screen.
- Speech speed: Google (Normal/Slow/Slower), Vasco, SayHi. Starred phrases
  (Google). History kept 24 h (Samsung). Transcript export (iTranslate).
- Latency: Timekettle claims 0.5 s (a reviewer measured 0.5-3 s); Google's
  Meet speech translation about 2 s; OpenAI `gpt-realtime-translate` 2.65 s
  and Gemini Live 1.51 s median lag, both measured by a competitor
  (LiveLingo). Our google path, about 1.0 s on the desk, is competitive.

Suggestions, ranked for this project (each is a candidate, not a ruling):
1. **Audio language ID beside text ID** for short replies:
   SpeechBrain `lang-id-voxlingua107-ecapa` (about 16M parameters), 6.54%
   error on clips under 3 s per its card. Restrict to {pt, en}, combine with
   py3langid and the direction prior. Spike S4b: truncated FLEURS clips plus
   the 40 short replies.
2. **A "manual sides" mode** beside hands-free: two persistent buttons, one
   per person, for noisy rooms. Every major app keeps one.
3. **Silero VAD instead of the energy gate**: hysteresis (`neg_threshold`
   = threshold - 0.15) and no noise calibration, which is what cut our quiet
   onsets. Butler's server already runs Smart Turn for end of turn.
4. **Hybrid translation**: speak google's text at once, ask the brain for a
   context-aware correction in the background (the last 2-3 turns as
   context), and show "improved" when it differs. Keeps 1 s and gains the
   brain's ASR repair (9.3).
5. **Phrase cache** for frequent short replies (translation plus voice
   audio): near-zero latency on "sim", "obrigado", "no problem".
6. **Flip view** for the person across the table; **speech speed** is not
   possible with Pocket (it refuses any speed but 1.0), so it would need
   resampling or another engine.
7. **Sentence streaming** for long turns: translate and speak each committed
   sentence while the speaker continues (needs stable partials).
8. Keep half-duplex with the unmute tail; test barge-in on the real phone
   before considering it.
9. Watch, do not adopt: OpenAI realtime translation (paid, cloud audio,
   2.65 s), Hibiki-Zero (one direction only), SeamlessStreaming (16 GB).

Sources: support.google.com/translate/answer/6142468;
microsoft.com/en-us/translator/help/ios; support.deepl.com/hc/en-us/articles/17090280797596;
samsung.com/au/support/mobile-devices/how-to-use-interpreter-setting;
itranslate.com/converse; huggingface.co/speechbrain/lang-id-voxlingua107-ecapa;
github.com/snakers4/silero-vad; github.com/kyutai-labs/hibiki-zero;
research.google/blog/real-time-speech-to-speech-translation;
developers.openai.com/api/docs/guides/realtime-translation;
livelingo.io/guides/gpt-live-translation; thefabryk.com/blog/timekettle-m3-review.

## 11. Suggestions built into the try-it app (2026-11-06)

All of section 10's suggestions 1-7 are in `spike_translator_app.py` /
`.html`, each switchable on the page. Measured in headless Chrome with a
fake microphone playing FLEURS clips at real time (NOT a phone, NOT a room).

- **Streaming recognition** (`/api/stream/start|feed|end|cancel`): audio
  goes up in 250 ms pieces while the person talks; recognizer tail after the
  end 118-261 ms.
- **Streamed speech**: Pocket's output is sent as raw 24 kHz PCM pieces (150
  ms first, then 500 ms) and scheduled back to back. Before this, a long
  sentence spent 860-990 ms in full synthesis before any sound; after, the
  first piece arrives 165-257 ms after the text.
- **End of speech to first audio [MEASURED, fake mic, n=7]**: 1128-1234 ms
  uncached (Silero 1128, 1234; energy 1138), 780-1052 ms when the
  translation and voice were cached. The detector's own wait is 571-611 ms
  of that (silence set to 600 ms).
- **Phrase cache**: translations and voice audio, LRU 2000; prewarmed at
  start with the 40 short replies both ways (15 s). A cached turn shows
  "cached" chips.
- **Silero VAD** (vad-web 0.0.31 v5 model, onnxruntime-web 1.31.1, served
  from `<data>/vendor/`, npm integrity checked) beside the energy gate.
- **Manual sides**: tap a side, talk, tap again or pause; the side forces
  the language.
- **Flip view**: top half rotated for the person across; "Across the table
  speaks" picks which language goes on top.
- **Hybrid correction** (`/api/refine`, `pool:glm-flash`, last turns as
  context): 1.0-2.7 s after the text. It fixed the recognizer's
  "aesthetic" to "acido" from context. A correction in the wrong language is
  shown as ignored (found on a forced-wrong redo).
- **Audio language ID (S4b)** [MEASURED, `spike_translator_lid.py`,
  SpeechBrain VoxLingua107 ECAPA restricted to {pt, en}, CPU]: full FLEURS
  clips 200/200, first 2 s 184/200, first 1 s 129/200, synthetic short
  replies 32/40; about 60 ms per short clip, 200-350 ms per sentence.
  Combined with text it did WORSE on short replies (alternating 4 wrong vs
  0 for text with the "other" rule), so it is off by default; it may differ
  on human voices.

## 12. Mid-sentence pauses: turn-taking options 1-7 (built 2026-11-06)

Owner's report: a breath mid-sentence ended the phrase; the app translated
half and, with the mic muted while speaking, never heard the rest. Plan
approved 2026-11-06 (all seven options, tunable, persistent, resettable).
Page look: the Sonnet mock `E:/Butler-Spike/translator/mock/translator-ux.html`.

### 12.1 What the page does

The page decides when a phrase ends. Silence (from the detector's
per-frame speech probability, with 0.15 hysteresis) raises a candidate end
after option 1's silence; then holds and Smart Turn decide. Every value is a
setting saved in localStorage (`tl-spike-settings-v1`), with per-setting,
per-group and full reset, presets (Quick, Balanced default, Patient; they set
turn-taking and the grace window) and "Copy settings as JSON". Defaults:

| # | Option | Default |
|---|---|---|
| 1 | silence before a candidate end | 300 ms with Smart Turn; 600 ms silence-only |
| 2 | manual sides | end on tap only; safety cap 3000 ms |
| 3 | Smart Turn (daemon's v3.2, `/api/stream/check`) | on, 0.60, recheck 450 ms, give up 2000 ms |
| 4 | text clues (connector word lists per language, editable) | on, +600 ms; "no closing punctuation" OFF |
| 5 | adaptive pause | short fragment (< 1500 ms speech) +400 ms; learning off |
| 6 | grace window and merge | on, 500 ms, and until the translation starts playing |
| 7 | barge-in | off; stop and join, 0.80, 250 ms, ignore first 300 ms |

A joined phrase is sent again with `prefix=<earlier parts>` and translated
as one sentence; the card shows the parts and the gap.

### 12.2 What the measurements changed [MEASURED 2026-11-06]

- **Smart Turn cannot tell a mid-sentence pause from an end on this data**:
  FLEURS sentences cut in half score 0.96-0.99, the same as whole ones
  (0.94-0.99, flat from 100 to 2000 ms of trailing silence). In the page it
  fell to 0.03 as silence grew; the page now scores the speech plus 300 ms
  of silence only. It still decides the ends; it rescues no pauses.
- **The recognizer's partial text has no closing punctuation** until the
  final ("...the chemical is" then "...the chemical is."), so the
  punctuation clue held every phrase; it defaults off.
- **A 500 ms grace window missed a 1 s pause by 39 ms** while the
  translation was still being prepared; continuation is now accepted until
  playback starts.

### 12.3 S7 [MEASURED, `test/manual/spike_translator_pauses.py`, headless Chrome, fake mic]

60 FLEURS sentences (10 per language, 5-12 s), the longest quiet run in the
middle 30-70% widened by 400 / 700 / 1000 ms. Kept = one turn covering at
least 80% of the reference words (WHOLE or JOINED). LOST = one turn missing
the end (spoken while the mic was muted). Three servers ran in parallel, so
latency here is not representative; it is in 11 and below.

| config | 400 ms | 700 ms | 1000 ms |
|---|---|---|---|
| control (all off, 400 ms silence, no grace) | 5% | 0% | 0% |
| defaults | 100% | 75% | 60% |
| defaults, grace 800 ms | 100% | 90% | 65% |
| Patient preset | 100% | 100% | 70% |
| defaults + barge-in (stop and join) | 100% | 100% | 100% |

- Barge-in's first run showed 22 error cards on 2 of 60 clips (no text
  captured); the page now reports a broken stream once and the harness
  records error text; the rerun had 0 errors. The cause was not confirmed.
- Barge-in ran with a fake microphone: no speaker echo. On a phone speaker
  it may fire on Butler's own voice; that is the open phone test.
- One "lost" clip (`pt_1934`) had the pause exactly between two sentences:
  ending there is right; the loss is the muted mic, which only barge-in
  covers.
- End of speech to first audio with defaults (single server, earlier walks):
  0.93-1.30 s; joined phrases 1.22-1.28 s; Patient 1.43-1.90 s.

### 12.4 Open

- The phone: echo against barge-in, real breaths, room noise.
- Whether barge-in should become the default once the phone test passes;
  it is the only option that kept every 1 s pause.

## 13. Translating while they speak (options 1 and 4, built 2026-11-06)

Owner's ask: start translating long phrases sentence by sentence instead of
waiting for the end, even if the result is adjusted once the whole is known.
Chosen: option 1 (captions now, voice at the end) and option 4 (one
full-context check, shown, spoken only on tap). Not built: speaking each
sentence while the person still talks (needs earbuds) and retranslating the
growing text on every update (flicker, cost).

- **The trigger** [MEASURED, nemotron, real-time feed]: partial text has no
  full stop on the sentence being spoken, but a sentence is COMMITTED with
  its full stop once the next one starts ("...e vendedores." at 5.7 s of an
  8.5 s clip, the rest still tentative). The page sends each committed
  sentence to `/api/pre`; it is translated (and, if `prevoice_on`, voiced)
  into the caches and shown at once in the live box and in flip view.
- **The end of the phrase** (`pre=1`, more than one sentence): the final
  text is split the same way and streamed sentence by sentence (`seg`, then
  its voice), so a prepared sentence costs nothing and the first plays while
  later ones are still being translated. `revise=1` then translates the whole
  paragraph once; below `revise_ratio` (default 0.90 word similarity) the
  card shows "Revised with the whole paragraph" and a Speak button.
- **Measured** [headless Chrome, fake mic, one en and one pt three-sentence
  paragraph with 150 ms gaps, fresh server per run, n=2 each]:

  | setting | first audio after speech | recognizer tail |
  |---|---|---|
  | sentences off | 1529, 1294 ms | 350, 474 ms |
  | sentences on, voice prepared too | 1427, 1367 ms | 854, 760 ms |
  | sentences on, translation only (default) | 914, 960 ms | 210, 211 ms |

  Preparing the voice during speech competes with the recognizer for the
  desk's CPU and cancels its gain, so `prevoice_on` defaults off. Captions
  appeared during speech in every run (10-91 s into the file), but only for
  1-3 of 3-4 sentences: the recognizer does not always commit a full stop
  before the next sentence begins.
- **Revision**: with google, the whole-paragraph translation equalled the
  sentence translations (similarity 1.00) in every run. With `glm`, "I went
  to the bank yesterday. The water was very cold. ... watched the boats."
  went from "banco" (sentence by sentence) to "margem do rio" (whole
  paragraph), similarity 0.73: the case option 4 exists for.

## 14. The recognizer queue (fix, 2026-11-06)

Owner's report: pausing on purpose mid-sentence and going on gave error
cards "stream: another phrase is still being heard", and the first half of
the sentence was never translated.

- **Cause** [READ from `app.log`, REPRODUCED]: the server holds one phrase at
  a time. When the speaker went on inside the grace window, the page opened
  the next phrase (`/api/stream/start`) while the previous phrase's end was
  still queued behind its uploads and behind the earlier part's translation
  text. Over the tailnet the start won the race and was refused (409); the
  earlier part, waiting to become the new phrase's prefix, was dropped. On the
  desk (about 10 ms round trips) the end almost always arrived first, which is
  why the walks in 12 missed it; the unexplained error cards of the first
  barge-in run in 12.3 fit the same race. Reproduced by delaying only the end
  request by 700 ms in headless Chrome: 4 error cards, first halves lost.
- **Fix, two layers, each owning one scope:**
  - The page sends every recognizer call (start, feed, check, finish,
    cancel, of any phrase) through ONE FIFO queue, so a phrase's start cannot
    overtake the previous phrase's finish. The queue never rejects; each call
    has a 20 s deadline; a phrase that fails reports once, cancels its stream
    on the queue and puts what was already heard on the error card with
    Retry.
  - Ending a phrase is split: `/api/stream/finish` (on the queue) frees the
    recognizer and returns the part's words; `/api/turn?id=&prefix=` (off the
    queue) translates and speaks. The finish waits for nothing but the
    phrase's own uploads, and a continuation knows its prefix as soon as the
    finish returns.
  - The server queues a start behind another page's or device's phrase
    (`UTTER_WAIT_S` 15 s) instead of refusing at once, and takes over a
    phrase whose page sent nothing for `STALE_UTTER_S` 5 s (a reload).
- **Verified** [headless Chrome, separate server on 8791]: finish delayed
  700 ms and 1500 ms, and every recognizer call delayed 200 ms: 0 refusals,
  paused sentences joined whole. Two pages talking at once, 3 s apart: both
  completed, every sentence joined, 0 refusals. S7 first 9 clips with
  defaults: 7 kept (6 before, within run-to-run variation), 0 error cards.
  Paragraph mode (13) unchanged: first audio 0.95-1.05 s.
- **Testing rule learned**: walks and stress runs go to their own server
  port, never the owner's 8788; a test page and the owner's tab on one
  server collided during this fix (14 refused starts from the second client).

## 15. Bounded joins (fix, 2026-11-06)

Owner's report: after a while every translation carried words from early
turns that were never spoken again.

- **Cause** [READ from `app.log`]: the `prefix` sent with each `/api/turn`
  grew 156, 586, 605, 689, 926 characters, the owner's first Portuguese
  sentence riding along after switching to English and back. Barge-in was on
  in "stop and join" mode: each time the owner talked over the voice, the new
  speech was joined to the WHOLE heard text of the turn being spoken, which
  was itself a join. The page decided to join on the event alone (speech in
  the grace window, while translating, or over the voice), with no bound on
  time, language or chaining; one join direction was also forced on mixed
  languages.
- **Fix, one rule**: `mayJoin(T)`: a phrase may continue the previous one
  only if it starts within `join_ms` (default 1500 ms, a setting) of that
  phrase's last speech. It bounds every join path (grace, waiting for the
  translation, barge-in join), so a chain cannot grow across turns.
  Barge-in defaults to "stop, new phrase". On the server, a join whose two
  parts are confidently in different languages becomes two turns in one
  reply, each in its own direction (the other person answered inside the
  window); the page shows two cards. The recognizer's literal `<unk>` token
  is stripped.
- **Verified** [headless Chrome, separate server, level-matched clips]:
  four sentences each spoken over the previous translation, barge-in on:
  four cards, every interruption its own phrase, prefixes 60, 102, 0, 0
  (both non-zero ones are a sentence's own halves around an internal pause).
  A Portuguese sentence answered 700 ms later in English: two cards, each
  translated in its direction. S7 first 9 clips: same as before except one
  clip where Smart Turn ended at the pause this time (score 0.71), the
  limitation in 12.2; 0 error cards.
- **Test trap found**: FLEURS English clips can be about 200 times quieter
  than Portuguese ones; after a loud clip, Chrome's gain control left a quiet
  one at a Silero score of 0, which looked like a page bug. Test files now
  normalize every clip to the same RMS.

## 16. The live caption is the translation (built 2026-11-06)

Owner's ask: while someone talks, the other person must be able to follow
LIVE, so what streams on screen is the translation into the other language,
not the speaker's own words. Chosen: option 4 (hybrid) by default.

- **Modes** (`live_mode`): `hybrid` (default; sentences the recognizer has
  committed are translated once and stay fixed, only the text after the
  leading run of translated sentences is retranslated on each update),
  `retranslate` (the whole text each update, Google-captions style),
  `stable` (retranslate, show only the leading words that held still),
  `sentences` (committed sentences only, section 13), `off`. The live box
  shows the translation large and the speaker's words small (`live_src`);
  flip view follows the translation in every mode. Live calls always use
  Google, never ask for audio language ID (they carry no audio), and follow
  the phrase's direction once it is known: the tapped side, else the first
  confident reading (`lockDirection`). Updates every `live_poll_ms`
  (500 ms), while talking and during pauses.
- **Recognizer speed** (`asr_latency`, per phrase, default `low`) [MEASURED,
  S2 script `--latency`, 30 clips per language, fed faster than real time]:
  WER en/pt `low` 0.128/0.095, `balanced` 0.112/0.098, `accurate`
  0.124/0.094: no measurable accuracy cost. In the page, `low` roughly
  doubled caption updates (15 vs 7 over the English paragraph); the first
  caption still came about 2.5 s after speech began either way (the
  recognizer's first words). The server sets the preset through the
  session's private `_family`: spike code only.
- **Measured** [headless Chrome, fake mic, an English and a Portuguese
  three-sentence paragraph, level-matched]: English speech captioned in
  Portuguese and Portuguese in English, nearly word by word on the
  Portuguese paragraph (updates every 0.5-1.3 s); 34-40 caption updates
  per run; about 2 Google calls per second of speech (49-56 per run; the
  keyless endpoint's limit is unknown). No duplicate and no blank caption in
  hybrid, retranslate, stable, or hybrid with audio language ID on; 0 failed
  calls. S7 first 9 clips: 7 kept (6 before), 0 error cards; first audio
  945 ms after speech.
- **Review** (independent, read-only): nine findings, all fixed: audio
  language ID broke every live call; retranslate/stable blanked on each
  committed sentence; out-of-order sentence replies could cut or repeat
  words (now only the leading run is fixed); a short fragment could be
  captioned in the wrong direction (now locked per phrase); a failed or busy
  update was never retried; hybrid with sentence prep off used the slow
  engine; `off` stopped updating flip view; a stale hint; failed `/api/pre`
  calls were hidden from the log (frequent calls are now logged only when
  they fail). The out-of-order and direction fixes are verified by reading,
  not by a walk that produced those conditions.
- **Defects found on the way**: a live reply issued before a sentence was
  fixed could put that sentence on screen twice; fixed with a generation
  counter (`liveGen`), and a duplicate detector (validated on the observed
  duplicate) found none afterwards. An earlier fix blanked the caption
  between a sentence being committed and translated; now a sentence leaves
  the live part only when its fixed translation arrives.

## 17. Offline translation bake-off (2026-11-24)

Why: Google's keyless endpoint started answering every request from the
spike server with 429 and its "Sorry..." page (curl from the same desk still
got 200), so the owner asked for local engines, CPU preferred, no API.
Contract: `E:/Butler-Spike/translator/bake/CONTRACT.md`; scorer
`test/manual/spike_translator_bake.py`; engines `spike_translator_bergamot.mjs`
(+ `.html` and `_serve.py` for a phone browser), `spike_translator_opus.py`,
`spike_translator_llm.py`. Same 100 FLEURS clips per direction as 9.3.

[MEASURED, chrF from reference / from recognizer text; latency sequential,
from recognizer text, 25 per direction, median / p90 ms; desk i7-12700K with
4 unrelated busy workers, GTX 1080 Ti]

| engine | size | en->pt | pt->en | en->pt ms | pt->en ms |
|---|---|---|---|---|---|
| google (online, 9.3) | -- | 74.5 / 68.3 | 74.6 / 69.5 | 118 / 132 | 118 / 186 |
| brain glm-flash (online, 9.3) | -- | 73.5 / 67.8 | 72.9 / 69.3 | 2568 / 4477 | 1736 / 3490 |
| **Bergamot** (Firefox Translations, WASM, 1 thread, Node) | 73 MB both | 72.9 / 66.3 | 71.1 / 65.6 | 157 / 247 | 162 / 258 |
| Opus-MT tc-big en-pt `>>pob<<` + tc-bible-big roa-en, CTranslate2 int8, 8 threads, beam 4 | 477 MB | 73.2 / 66.1 | 72.1 / 67.4 | 841 / 1277 | 767 / 1454 |
| Hy-MT2-1.8B Q8_0, GPU | 1.9 GB | 68.3 / 63.0 | 65.4 / 62.0 | 599 / 865 | 479 / 549 |
| TranslateGemma-4B Q8_0, GPU | 4.1 GB | 67.9 / 62.0 | 68.2 / 64.4 | 902 / 1396 | 868 / 1207 |
| Hy-MT2-1.8B Q4_K_M, CPU | 1.1 GB | 69.7 / 63.7 | 66.7 / 62.8 | 5125 / 8287 | 4730 / 6902 |
| TranslateGemma-4B Q4_K_M, CPU | 2.5 GB | not run | not run | 8267 / 11625 (shared CPU) | 6439 / 8505 |

- **Bergamot wins**: within 1.6 / 3.5 chrF of Google, about 160 ms on one
  thread, and the SAME WASM engine runs in a browser (headless Chrome on the
  desk: same chrF, 195 / 156 ms measured on a shared CPU). Weak spot: very
  short pt->en replies repeat ("Sim." -> "Yeah. Yeah. Yeah.", "Obrigado." ->
  "Thank you. Thank you.", at least 4 of 40); the phrase cache (11) can hold
  checked translations for those. No pt-BR switch; output read as Brazilian.
- Opus-MT is about as good but 5x slower (beam 4, and its pt->en model was
  picked on the scored clips). The LLMs score 4-9 points lower and are not
  fast enough on CPU; on the GPU they never answered a phrase instead of
  translating it, and repeated nothing.
- Review (independent, read-only): no finding changes the ranking. Weak spots:
  CPU LLM latency is only good to about +/-50%; Hy-MT2 was asked for
  "Portuguese", not Brazilian; TranslateGemma ran without prompt caching
  (about 15% slower on GPU); CPU and GPU rows use different quantizations.
- NOT RUN: Bergamot on the owner's iPhone (page:
  `spike_translator_bergamot_serve.py --host <tailscale ip> --port 8794`).

## 18. Integration into Butler: v1 (APPROVED 2026-11-24)

### 18.0 Owner rulings (2026-11-24)

- R12. The engine is Bergamot (section 17). No API engine in v1.
- R13. Where translation runs is a setting: on the desk (default) or on the
  device (the phone's browser runs Bergamot itself).
- R14. v1 is everything Bergamot can do: spoken conversation, live
  captions, typed text. What needs the brain or other models goes to the
  backlog: the session summary (TR-7), formality (TR-1, old AC-834),
  WhatsApp/Telegram messages and photos (TR-8, old AC-836, AC-837).
- R15. A beautiful separate screen, mobile first; on and off in Settings.
- Recognizer: the desk ALREADY runs Nemotron with `language: auto`
  ([READ] `E:\Butler-Data\.butler\settings.json`; the setting wins over
  `config/models.json`, `butlerd.py` D-36). Section 9.2's "the desk is
  English only" read the config file and was wrong. The laptop's
  recognizer is unchecked (P4). The `asr_model` help text ("Nemotron ...
  refuses Automatic") contradicts `docs/language-auto.md` 7 and the desk's
  own settings: stale prose, fixed in P1 (D-12).

### 18.1 What does not carry over from the spike

The spike page decides when a phrase ends and keeps settings in
`localStorage`; `web/AGENTS.md` forbids both (AC-111: the page decides no
turn end; AC-8/D-2: no browser storage). So the daemon owns phrase ends,
joins and captions; settings live in the schema (AC-41); the screen is new
(the spike mock breaks the visual language: borders, monospace, coloured
edges). Carried over as MEASURED defaults: Bergamot, the language rule
(floor 0.70, abstain -> the other language), Smart Turn with 300 ms of
silence, join within 1500 ms, the hybrid caption rule, the repeat collapse.

### 18.2 Design

- Screen: an in-page view like the Tasks page (never a new URL: it would
  kill mic, socket and playback), `web/translator.js`. Phone: close,
  "English <-> Portugues", flip toggle; the conversation as pairs
  (translation large in `--read`, original small `--muted`); the live line
  streaming the translation; two large side buttons (next phrase is English
  / Portugues) around the state pill in the style's state hues; redo on the
  last pair. Flip view turns the top half 180 degrees for the person across.
  Desk: the same view in two aligned columns. Mocks first; the owner picks.
- Settings group `translator`: `translator_enabled` (false),
  `translator_where` (`desk` default / `device`), `translator_pause`
  (Short / Medium default / Long), `translator_talk_over` (false until the
  phone echo test), `translator_captions` (true), `translator_memory`
  (false, R6). The page learns "on" from a daemon-served block in `ready`,
  never a setting name.
- Daemon: `daemon/translator.py` holds the Bergamot node child (job-assigned,
  loud on failure; the final phrase outranks caption calls). Translation is
  one async callable on the Hub, like the end-of-turn model, not a seventh
  port. A translator chat is `origin.kind = "translator"`; in `_on_final` its
  utterance goes to the translator, disjoint by construction from the brain
  and every daemon-answered kind. The recognizer runs unpinned there.
- Device mode: the page loads the same WASM engine and models from the
  daemon, translates the final and the captions locally and returns the
  text; the daemon speaks and records it. A page that cannot load the engine
  says so; the daemon never translates in its place (fail fast). Only
  translation moves: recognition and the voice stay on the desk.
- Hands-free: in the translator view a speech detector on the page starts
  each capture (the translator's "wake"); the daemon ends it. It runs on the
  page's onnxruntime 1.18 (load-bearing on iOS), never a second runtime.

### 18.3 Acceptance criteria v1

These replace the first proposal's AC-824..AC-841 (section 4 now points
here); AC-848..AC-851 stay reserved for listen-only captions (T3).
Promoted to `plan.md` section 2 on 2026-11-24 as NOT BUILT.

- AC-824 Settings has a Translator group; `translator_enabled` is false by
  default; while false no translator entry shows and a translator birth is
  409.
- AC-825 `translator_where` is `desk` by default; `device` makes the page
  translate.
- AC-826 With it on, the page shows a Translator entry that opens the
  translator view and starts a translator chat in the current project.
- AC-827 English speech is spoken back in Portuguese and Portuguese in
  English, each with `_voice_for(target)`; both lines are in the view and
  the record.
- AC-828 No utterance in a translator chat reaches the brain or a tool,
  including one that names Butler or a tool.
- AC-829 An utterance the text detector abstains on (floor 0.70) is taken as
  the other language than the previous phrase.
- AC-830 The microphone re-arms after success, synthesis failure, engine
  failure and cancel.
- AC-831 A side button forces the language of the next phrase only.
- AC-832 Redo re-translates the last phrase in the other direction and
  replaces its line.
- AC-833 The close button ends the session; a wake word followed by "stop
  translating" or "parar traducao" (case and accents ignored) ends it; a
  wake followed by anything else is translated and the session continues.
- AC-834 A translator chat is listed, searchable and deletable like any
  chat; memory learns from it only when `translator_memory` is on or the
  chat was opted in.
- AC-835 Typed text in the translator view is translated and shown, not
  spoken.
- AC-836 With captions on, the live line shows the translation while the
  person speaks; a committed sentence is translated once and stays.
- AC-837 An engine failure shows and speaks a short failure line and the
  session keeps listening; no other engine is tried.
- AC-838 A one-sentence input answered with one sentence repeated keeps one
  copy.
- AC-839 Median end of speech to first translated audio on the phone is
  under 2 s [TARGET, measured on the build].
- AC-840 The desk scene uses the same path with the desk mic and speakers.
- AC-841 The help table names the translator (BH-3).
- AC-842 Device mode: the page computes the translation; a page that cannot
  load the engine says so and nothing is translated on the desk instead.
- AC-843 In the translator view, speech starts a capture with no wake word;
  `translator_pause` sets the silence before a phrase ends.
- AC-844 A phrase resumed within 1500 ms and before the voice starts is
  translated together with the previous one.
- AC-845 With `translator_talk_over` on, speech over the voice stops it and
  starts a new phrase; off, the mic is gated while the voice plays.
- AC-846 Flip view shows the other person's language upright to them.
- AC-847 The view follows the visual language in both styles, light and
  dark, reduced motion, at 390 and 1440 px (screenshots).

### 18.4 Planned tests (one per criterion)

- `test/test_translator_settings.py`: off by default and birth 409 (824),
  where defaults to desk (825), the served block names no setting (826).
- `test/test_translator_turn.py` (fake engine at the callable): spoken back
  in the other language and recorded (827), never reaches the brain (828),
  abstain flips direction (829), re-arm on each ending (830), forced side
  for one phrase (831), redo replaces (832), exit phrase vs other wake
  phrase (833), typed is not spoken (835), engine failure said and still
  listening (837), join window (844), talk-over off gates the mic (845).
- `test/test_translator_engine.py` (the real node child): both directions,
  repeat collapse (838), a dead child is a loud error.
- `test/test_translator_captions.py`: committed sentences translated once
  (836).
- `test/test_translator_chat.py` (with `test/test_chats.py` unchanged):
  listed, searchable; memory skips a translator chat unless the live
  `translator_memory` is on or the chat is opted in through
  `POST /api/chats/{cid}/memory` (owner-only; 404, 400, paired-device
  refusal) (834). Full per-criterion list: 18.6.9.
- `test/test_translator_page.py`: entry hidden unless served, no browser
  storage, no setting names, device-mode failure said (824, 826, 842).
- Walks: `test/manual/probe_translator.py` on a scratch daemon with a fake
  mic (826, 831, 843, 846, 847, device mode 842); by hand on the phone
  (839, 843, 845, the echo test).

### 18.5 Build order

- P0 (now): the owner's phone test of the spike app; a held-out short-reply
  set for the 0.70 floor; this section approved and promoted to `plan.md`.
- P1 daemon core (824, 825, 827-838, 840, 841, 844, 845).
- P2 screen: mocks, the owner's pick, `web/translator.js`, probes (826, 846,
  847).
- P3 device mode and hands-free capture, then phone measurements (839, 842,
  843, 845).
- P4 rollout: the desk, then the laptop (its recognizer and node checked
  first) by the normal update procedure with the owner present; setting off.

### 18.6 Contracts (frozen for the build)

Written 2026-11-24 for four parallel lanes (E engine, S settings/chat/routes,
T turn path, M mocks), revised the same day after an independent review
(findings 1-20, orchestrator rulings on 2 and 9). Every name below is the
one the code must use; a lane that needs to change one stops and asks. Hook
points cite `file:function` as read on 2026-11-24. ACs are 18.3's
(approved). Tags: [READ] from code, [MEASURED] from this spec's spike
sections, [SPIKE DEFAULT] a spike setting never measured on its own,
[DECIDED] chosen here.

#### 18.6.1 Settings (Lane S, `daemon/settings.py`)

Group, inserted in `GROUPS` right after `"tts"` (before `"look"`):

```
"translator": Group("Translator", None, None,
    "Butler as an interpreter between English and Portuguese, on its own "
    "screen: each phrase is spoken back in the other language and kept as "
    "a conversation. Nothing said there reaches the assistant or its tools.",
    section="voice")
```

No stage, no headline (`_validated_groups`); `test/test_seams.py`
`STAGE_ORDER` gains `"translator"` after `"tts"` (Lane S).

| key | kind | default | choices / labels | restart |
|---|---|---|---|---|
| `translator_enabled` | bool | False | -- | no |
| `translator_where` | choice | `"desk"` | `desk` "This computer", `device` "The phone or tablet" | no |
| `translator_pause` | choice | `"balanced"` | `quick` "Short", `balanced` "Medium", `patient` "Long" | no |
| `translator_talk_over` | bool | False | -- | no |
| `translator_captions` | bool | True | -- | no |
| `translator_memory` | bool | False | -- | no |

All `_s(...)`, group `"translator"`, none `quick`, none `advanced`, none
restart-flagged (all read per turn or per request, or applied live: the
engine child starts and stops on change, 18.6.5; `translator_memory` is
read at every memory search, 18.6.3). Labels and help (ASCII; no key, raw
value, "harness" or "patient" in any of them; no digits+ms in a first
sentence, `test_settings_wording.py`):

- `translator_enabled` "Translator": "Shows a Translator screen that
  interprets a spoken conversation between English and Portuguese: each
  phrase is spoken back in the other language. Off by default. Needs a
  recognition model that understands both languages (Nemotron)."
- `translator_where` "Where translation runs": "Where the translating is
  done. This computer is the default. The phone or tablet translates in its
  own browser, which loads the translation files first; if it cannot, it
  says so and nothing is translated here instead. Recognition and the voice
  stay on this computer either way."
- `translator_pause` "Translator pause length": "How long a speaker may
  pause before their phrase is translated. Short answers soonest; Long gives
  time to think mid-sentence. A phrase picked up again quickly, before the
  voice starts, is joined to the one before."
- `translator_talk_over` "Talk over the voice": "Lets a speaker interrupt
  the translated voice: speech over it stops it and starts a new phrase.
  Off, the microphone waits while the voice plays, which is safer when the
  microphone can hear the speaker."
- `translator_captions` "Live captions": "Shows the translation on screen
  while the person is still speaking. A finished sentence is translated once
  and stays; the rest is updated as they talk."
- `translator_memory` "Remember translations": "Lets Butler's memory search
  read every translator conversation, old and new. Off, they are still
  listed and searchable in the chat list, but used as memory only when a
  conversation is opted in on its own."

STATIC problem (finding 10, 19): ONE public pure method, Lane S:

```
TRANSLATOR_RECOGNIZER_PROBLEM = (
    "The recognition model running now does not understand both English and "
    "Portuguese, so the translator cannot hear one side. Choose Nemotron "
    "under Recognition, Recognition model.")
TRANSLATOR_VOICE_PROBLEM = "The speech engine has no voice for {label}."

def Settings.translator_problem(self, recognizer: list[str],
                                voices: list[str]) -> str
```

`recognizer` is the LOADED recognizer's `asr.info["languages"]` (locales;
the value `_speakable_language` reads, hub.py:1622), `voices` is
`ports.voice_languages(tts.info)` (primary subtags). Answer "" when both
`en` and `pt` are covered by each list, else the recognizer line first,
then the voice line ("English" / "Portuguese" as `{label}`). An EMPTY
`recognizer` list is trusted, not refused (the existing rule: "an adapter
that reports no `languages` at all is trusted", hub.py:1607); an empty
`voices` list is a problem. Static means: it changes only with the loaded
engines, i.e. after a restart, never with the translation engine's health.
It reads the loaded engines, NOT `catalog.json`, because `asr_model` is
restart-flagged and a pending model is not yet loaded.

- Served as `translator_enabled`'s `problem` in `Settings.describe`:
  `Settings.languages_in_use: Callable[[], tuple[list, list]] | None =
  None`, set by `build_hub` (Lane S) to `lambda: (asr.info.get("languages")
  or [], ports.voice_languages(tts.info))`; `_problem("translator_enabled")`
  answers `translator_problem(*languages_in_use())`, and "" when it is None
  (a store built without engines, every settings test).
- Callers: the birth route (18.6.3) and `Hub.translator_frame()` (18.6.2).
  Nobody else spells the check.

Inactive: a fourth pass in `Settings._inert`: under `brain_mode` `endpoint`
every `translator_*` key gets `Settings.TRANSLATOR_UNDER_ENDPOINT = "Chat
only keeps no conversations, so there is no translator screen"` (the
`WAKE_NEW_UNDER_ENDPOINT` precedent). Also Lane S: fix the stale
`asr_model` help ("needs a specific language chosen below: it refuses
Automatic", 18.0, D-12).

Spoken matchers (Lane S, `settings.py`, the one home of `spoken_*`
matchers, so the guide's `say` check can call them, `test_butler_help.py`):

```
SPOKEN_TRANSLATOR_EXIT = ("stop translating", "parar traducao")
def strip_wake_phrase(text: str) -> str
def spoken_translator_exit(text: str) -> bool
```

- Normalization for both: lower-cased, accents folded (NFKD, combining
  marks dropped), punctuation stripped, whitespace collapsed.
- `strip_wake_phrase`: removes ONE leading phrase of any `WAKE_WORDS` entry
  (settings.py:224, e.g. "hey butler"), on or off, and returns the rest as
  said (original casing); text without one comes back unchanged.
- `spoken_translator_exit` (finding 5): after `strip_wake_phrase`, the
  WHOLE rest equals one of `SPOKEN_TRANSLATOR_EXIT`; no fuzz. With or
  without the wake phrase, so it ends the session from ANY translator turn,
  including a capture the page's detector opened before the wake word fired
  (app.js:4421 drops a wake fire while capturing). "Hey Butler, parar
  tradu\u00e7\u00e3o." and "STOP translating!" match; "stop translating
  that" does not.

#### 18.6.2 What the page is served (Lane T)

`Hub.translator_frame() -> dict` (hub.py, Lane T) is the ONE builder of
`ready.translator` and of the `{type:"translator"}` broadcast (the
`Hub.wake_frame` precedent, hub.py:1768):

```
{"on": bool,            # translator_enabled and session_brain() is not None
                        # and problem == ""  (STATIC only, finding 1)
 "problem": str,        # settings.translator_problem(asr langs, voice langs)
 "where": "desk"|"device",
 "state": "off"|"starting"|"ready"|"failed"|"device",   # engine.state; "device"
                        # when where == device (no desk child). Never changes `on`.
 "state_text": str,     # "" or the engine's failure words (engine.problem)
 "pair": [{"lang": "en", "label": "English"},
          {"lang": "pt", "label": "Portugu\u00eas"}],      # JSON-escaped
 "listen_while_speaking": bool,   # translator_talk_over
 "detector": {"model": "models/silero_vad_v5.onnx",       # page-relative
              "threshold": 0.5, "min_speech_ms": 96},     # [SPIKE DEFAULT]
 "engine": null | {"worker": "vendor/bergamot/translator-worker.js",
                   "models": "/api/translator/model/"}}   # device only
```

- An engine failure (finding 1) shows in `state`/`state_text` and in each
  phrase's `translator_failed`; it never turns `on` off, never hides the
  entry and never refuses a birth or a capture: the session keeps listening
  (AC-837).
- `detector` (finding 16) is the daemon's, like `ready.wake`: the page has
  no default threshold or window of its own. Constants live in
  `translator_live.DETECTOR` (Lane T).
- `_hello` (hub.py:1972) adds `translator=self.translator_frame()` to
  `ready`; plan.md 4.3's `ready` line and a new `translator` line change in
  the same commit (Lane T).
- Broadcast on change, with NO butlerd involvement (finding 3):
  `Hub.__init__` registers `self._on_translator_setting(key, value)` with
  `settings.on_change` when a store is given; for a key in
  `Hub.TRANSLATOR_SETTINGS = frozenset({"translator_enabled",
  "translator_where", "translator_talk_over", "brain_mode"})` it schedules
  `translator_changed()` with `self._loop.call_soon_threadsafe` (the
  `whatsapp._on_setting` precedent, whatsapp.py:315). `self._loop` is
  captured in `Hub.handle` on the first socket; None means no page to tell.
  `Hub.translator_changed()` (coroutine) broadcasts `{type:"translator",
  **translator_frame()}`. The engine's `on_state` is wired to it too. No
  frame type is spelled in butlerd.py.
- The page shows the Translator entry only while `on` is true and names no
  setting (AC-41, AC-826).

#### 18.6.3 The chat: birth, origin, record, memory (Lane S)

Birth reuses THE ONE BIRTH (`butlerd.post_session_new`, butlerd.py:3313 ->
`Hub.new_conversation`, hub.py:3027 -> `ChatStore.rotate(origin=)`,
chats.py:1014), with one more body field, exactly as `agent` was added
(AP-1). A second route would be a second definition of a birth (D-18,
daemon/AGENTS.md "the ONE birth"); `rotate` already takes `origin` and
`focus` for scheduled runs.

```
POST /api/session/new  {"project": "<row id>"?, "kind": "translator"}
```

- `kind` absent or `""`: today's birth, unchanged. Any other value but
  `"translator"`: 400 `{"error": "unknown chat kind '<kind>'"}`. `agent`
  together with `kind`: 400 (a translator chat has no agent).
- Checked BEFORE the birth, after the endpoint-mode 404 (`NO_CONVERSATION`):
  `translator_enabled` false -> 409 `{"error": "The translator is off. Turn
  it on in Settings, Translator."}` (AC-824); `hub.settings.
  translator_problem(hub.asr.info.get("languages") or [],
  ports.voice_languages(hub.tts.info))` non-empty -> 409 `{"error":
  <problem>}`. The engine's state is NOT checked (finding 1). Nothing is
  minted on a refusal (assert by the record count).
- Born with `focus=False` (finding 4) in the named project, `origin =
  {"kind": "translator", "pair": ["en", "pt"]}` (no `memory` key: not opted
  in). The daemon's current conversation does not move and `hub.history` is
  not cleared; the page then declares `{type:"showing", chat}` for the new
  id and opens the view. Answer: today's `{"id", "project", "projectId"}`.
  No harness child is ever spawned for it.
- A translator chat NEVER becomes the daemon's current conversation, so the
  `chat_for` fallback (hub.py:3436: `showing`, else current) can never put
  a hands-free or other device's turn in one (finding 4):
  `ChatStore.open(chat_id, focus: bool = True)` gains `focus`, and
  `Hub.open_conversation` (Lane T) calls it with `focus=False` for a
  translator chat (held, readable, appendable; pointer unchanged).
  `POST /api/session/open` keeps its one shape. A turn is a translator turn
  only when the session SHOWS that chat (18.6.6).
- `chats.py`: `TRANSLATOR_ORIGIN = "translator"`,
  `is_translator_chat(row) -> bool` (the `is_guest_chat` shape,
  chats.py:209).

Record (daemon/AGENTS.md record contract: no new RECORD field; one
message-level key written only when present, the `stopped` / `artifacts`
precedent, chats.py:1312-1318):

- The original is a plain `user` message (`content` = cleaned recognizer
  text or typed text, wake phrase stripped). The translation is an
  `assistant` message with `"translation": {"src": "en"|"pt", "tgt":
  "pt"|"en", "of": "<user msg id>", "redoes": "<assistant msg id>"?}`.
- A redo never edits a message: it APPENDS a new assistant message with
  `redoes`; the page shows the newest translation of each original.
- `ChatStore.append(chat_id, role, content, stopped=False,
  translation: dict | None = None) -> str` returns the minted message id
  ("" when dropped as unknown); `translation` written only when not None.
- `ChatStore.origin_of(chat_id) -> dict | None`: the held dict's `origin`,
  else the one record found by id (the `find` id match, chats.py:679; never
  a path join). Blocking: callers use `asyncio.to_thread`.
- `ChatStore.last_translation(chat_id) -> dict | None`: the newest assistant
  message carrying `translation`, as `{"msg", "of", "original", "text",
  "src", "tgt"}`; blocking like the above.
- Pass-throughs on `_HarnessSessions` (adapters/brain_harness.py:2428, the
  `record_note` precedent): `record_translation(chat_id, original, text,
  src, tgt, redoes=None) -> dict` (the user line unless `redoes`, then the
  assistant line; answers `{"orig_msg", "msg"}`), `chat_origin(chat_id)`,
  `last_translation(chat_id)`, `set_translator_memory(chat_id, remember)`.
- Listed, searchable (`ChatStore.search`), deletable like any chat
  (AC-834). Title: the first user line; no `origin.title`, no `autoTitle`.
- `phone.py` (`_current`, phone.py:640; the root-chat pick, phone.py:632):
  a translator chat is skipped exactly like a guest chat (AC-828).

Memory (R6, AC-834; orchestrator ruling on finding 2):

- Per-chat opt-in, Lane S: `POST /api/chats/{cid}/memory {"remember":
  true|false}` -> `ChatStore.set_translator_memory(chat_id, remember) ->
  dict` writes `origin.memory` (the ONE origin key written after birth;
  `updatedAt` does not move, the `set_auto_title` precedent) and answers
  `{"id", "origin"}`. 404 unknown id; 400 a chat that is not a translator
  chat, or a non-bool. Owner-only: `("POST", "/api/chats/{cid}/memory")`
  joins `access.OWNER_ONLY` (access.py:64; a paired device is refused, the
  gate's `X-Butler-Gate: refused`).
- Index time (`memory_index._add`, memory_index.py:236-253): a translator
  chat is indexed WITH its body; its row kind is `"chat"` when
  `origin.memory` is true, else `"translator"`. The opt-in route rewrites
  the file, so `sync()`'s stat check (memory_index.py:209-212, mtime and
  size) sees it changed, drops the old row and re-adds it with the new kind:
  opt-in and opt-out both take effect at the next search.
- Search time (the LIVE setting): `MemoryIndex.search(query, limit,
  translator: bool = False)`; the chats query (memory_index.py:310, `d.kind
  = 'chat'`) becomes `d.kind IN ('chat', 'translator')` when `translator`
  is true. `MemoryStore.translator_memory: Callable[[], bool]` (default
  `lambda: False`), set by `build_hub` to `lambda:
  bool(settings.get("translator_memory"))`, is read by `MemoryStore.search`
  on every call. Toggling the setting therefore re-admits or drops EVERY
  translator chat, old and new, with no re-index and no row deleted
  (no file changed, so the stat check would not re-read anything).
- No schema bump: `SCHEMA` 3 has no translator rows yet [READ].
- The page's per-chat "remember this conversation" control is the page
  wave's (outside_needs of that wave, 18.6.9).

#### 18.6.4 Socket frames (Lane T, hub.py; plan.md 4.3 in the same commit)

Every daemon->page frame for a turn goes through `send_for_turn` (stamps
`turn` and `chat`, hub.py:648); broadcasts name `chat` themselves. All
senders live in hub.py (`test_protocol_doc.py` scans only hub.py and
butlerd.py, and butlerd.py sends none of these). New `Hub._handlers` keys:
`translator_speech`, `translator_side`, `translator_redo`,
`translator_exit`, `translate_result`.

Page -> daemon:

```
{type:"translator_speech", chat, score, ts_ms}
    # the view's speech detector fired (AC-843); answered like a wake fire:
    # capture_start, or wake_reject with reason not_translator | speaking |
    # busy (18.6.6 state table). The page then sends the ordinary preroll
    # {turn, bytes, ms, lookback} and binary PCM. lookback = the ring bytes
    # captured before (fire point - detector.min_speech_ms), so the speech
    # that made the detector fire is inside the turn (finding 16).
{type:"translator_side", chat, lang}      # "en" | "pt" | null: the NEXT
                                          # phrase's source language (AC-831)
{type:"translator_redo", chat, msg}       # msg = the last translation's id
                                          # (AC-832); any other id: error frame
{type:"translator_exit", chat}            # the close button (AC-833)
{type:"translate_result", rid, text}      # device mode (AC-842)
{type:"translate_result", rid, error}     # device mode: engine could not load
                                          # or failed; the words are said
{type:"typed", text}                      # unchanged; in a translator chat it
                                          # is translated, shown, not spoken
```

Daemon -> page:

```
{type:"translation", turn, chat, msg, orig_msg, original, text, src, tgt,
                     redoes}              # one finished pair, sent when the
                                          # record is written (redoes: id|null)
{type:"translator_caption", turn, chat, fixed, live, src, tgt}
                                          # the live line (AC-836); src/tgt ""
                                          # until known
{type:"translator_failed", turn, chat, stage, message}
                                          # stage: engine | device | speech;
                                          # message is said too (AC-837)
{type:"translate_request", turn, chat, rid, text, src, tgt, purpose}
                                          # device mode; purpose: final |
                                          # caption | typed | redo
{type:"translator_state", chat, next}     # BROADCAST: forced side for the
                                          # next phrase, "en" | "pt" | null
{type:"translator_ended", chat, why}      # BROADCAST: closed | spoken
{type:"translator", ...translator_frame()}  # BROADCAST, the ready block's shape
{type:"wake_reject", reason}              # gains not_translator | speaking | busy
```

Reused unchanged for a translator turn: `capture_start`, `preroll`, binary
PCM both ways, `partial`, `closing`, `final`, `speak_start` (voice and lang
of the TARGET), `speak_end`, `playback_done`, `stop`, `error`. No `reply`
frame for a translation (`_speak(..., keep=False)`, hub.py:4866; the
`translation` frame is the transcript line).

After `translator_ended` (finding 4) every page showing that chat leaves
the view and runs its ordinary `loadSession()`: `GET /api/session/current`
answers the daemon's current conversation, which a translator birth never
moved, and the page declares `showing` for it. The translator chat stays
in the list.

Device mode (finding 13): `rid` is minted by the daemon (`"tr-<n>"`) and
held on the SESSION: `SatelliteSession.translate_waits: dict[str, Future]`
plus `translate_ended: collections.deque(maxlen=64)` of rids whose wait
ended (answered, timed out, or its turn ended). A result for an ended rid
is dropped with ONE log line; any other unknown rid is an `error` frame;
nothing else happens on either. Timeouts [DECIDED]: final, typed, redo
`DEVICE_TRANSLATE_S = 10`; caption 3 s; a timeout is `TranslateError`.

#### 18.6.5 `daemon/translator.py` (Lane E)

Pure helpers (no I/O, no hub import):

```
LANGS = ("en", "pt")
LANGUAGE_FLOOR = 0.70                    # [MEASURED, S4 / section 9.4]
def other(lang: str) -> str
def clean(text: str) -> str              # drops the recognizer's literal <unk>,
                                         # collapses spaces (spike clean_asr)
def collapse_repeat(src_text: str, out: str) -> str     # AC-838, spike rule
def norm_key(text: str) -> str           # case, punctuation, accents ignored
def sentences(text: str) -> list[str]    # split after . ! ? or U+2026

@dataclass(frozen=True)
class Decision: src: str; tgt: str; confidence: float | None; how: str

def decide(text: str, previous: str | None, forced: str | None,
           floor: float = LANGUAGE_FLOOR) -> Decision
    # forced in LANGS -> it, confidence None. Else text ID over ("en","pt")
    # (`dialogue._identifier`, the spike's call): p = P(pt); conf = max(p,1-p);
    # conf >= floor -> that language; below it, previous known -> other(previous)
    # (AC-829); first phrase -> the guess. NOT `dialogue.detect_language`
    # (floor 0.60, abstains with None, latches).

class PhraseCache:                       # LRU, key (src, tgt, norm_key(text))
    def __init__(self, cap: int = 2000)
    def get(self, src, tgt, text) -> str | None
    def put(self, src, tgt, text, out) -> None
```

The engine (finding 11):

```
class TranslateError(RuntimeError)       # loud: engine down or starting past the
                                         # bound, child died, timeout, bad pair,
                                         # the engine's own error text
class Superseded(Exception)              # a caption replaced by a newer one
                                         # before it was sent; callers ignore it

class Engine:
    def __init__(self, models_dir: Path | None = None, on_state=None)
    state: str                           # off | starting | ready | failed
    problem: str                         # "" or the failure words (stderr tail)
    def attach(self, settings) -> None   # registers its on_change listener and
                                         # schedules the first switch; NEVER awaits
    async def switch(self) -> None       # start or stop to match the settings
    async def stop(self) -> None         # idempotent; childproc.kill_tree
    async def translate(self, text: str, src: str, tgt: str, *,
                        caption: bool = False) -> str
```

- Start and stop are serialized by `self._switch = asyncio.Lock()` (the
  `whatsapp._switch` precedent, whatsapp.py:268). The child runs while
  `translator_enabled` and `translator_where == "desk"`. `attach` (called
  by `build_hub`'s startup path, Lane S) only REGISTERS and schedules
  `switch()` as a background task: boot never waits on `READY_S`. A setting
  change schedules `switch()` the same way (`call_soon_threadsafe`).
- Spawn: `serve_argv()`, then `childproc.assign(proc)` at once (AC-36);
  stdout read by one reader thread (replies), stderr drained continuously
  by another into a bounded tail (`collections.deque(maxlen=40)`, the
  `whatsapp._drain` precedent, whatsapp.py:461), so the child never blocks
  on a full pipe. Ready = the first stdout line `{"ready": true}` within
  `READY_S = 60` [SPIKE DEFAULT]; else killed, `failed`.
- `translate()` while `starting`: waits at most `START_WAIT_S = 3`
  [DECIDED] for `ready`, then raises `TranslateError("the translation
  engine is still starting")`. While `off`: `TranslateError("the
  translation engine is off")`. So no turn holds the microphone more than
  `START_WAIT_S` plus one request timeout; the caller then says the failure
  line and re-arms.
- ONE request in flight (single-threaded engine). Finals are a FIFO served
  first; captions are one latest-wins slot served only when no final waits;
  a caption replaced before it was sent raises `Superseded`. A final waits
  at most one in-flight request (about 160-260 ms [MEASURED] 17).
- Per request `ENGINE_TIMEOUT_S = 5` [DECIDED; p90 258 ms MEASURED]: on
  expiry the child is killed. On child death or kill, EVERY queued and
  in-flight future gets `TranslateError("the translation engine stopped:
  <tail>")`, the caption slot is emptied, `state = failed`.
- Restart: lazy, from the next `translate()` call (never a timer), at most
  `MAX_RESTARTS = 3`; the counter resets when the translator is switched
  off and on again (either key). Every state change calls `on_state()`.
- Returns the engine's raw text; the HUB applies `clean` +
  `collapse_repeat` + the cache to desk and device results alike.
- `serve_argv() -> list[str]` (overridable, the `whatsapp.sidecar_argv`
  precedent): `[node, daemon/engines/bergamot/serve.mjs, "--models",
  <models_dir>]`; no node on PATH is `TranslateError` naming Node 22.
- Wiring (Lane S, butlerd.py): `build_hub` (butlerd.py:2374) builds ONE
  `Engine(on_state=<schedules hub.translator_changed() when T has landed,
  else a no-op>)`, sets `hub.translate = engine.translate` and
  `hub.translator_engine = engine`; the startup path calls
  `engine.attach(settings)`; `_restart_cleanup` (butlerd.py:2896) awaits
  `engine.stop()`.

THE ONE ASYNC CALLABLE on the Hub (no seventh port, daemon/AGENTS.md):
`Hub.translate: Callable[..., Awaitable[str]] | None`, signature `(text,
src, tgt, *, caption=False) -> str`, raising `TranslateError` /
`Superseded`; None on a Hub built without one (every existing test). Device
mode is `Hub._device_translate(s, turn, text, src, tgt, *, purpose)` with
the same return and errors; the hub picks per request from
`translator_where`, never both, never one after the other.

Node serve script: `daemon/engines/bergamot/serve.mjs`, ported from
`test/manual/spike_translator_bergamot.mjs --serve`, same JSON-lines
protocol: stdout `{"ready": true}` once both directions load, then one line
per request `{"id", "text", "src", "tgt"}` -> `{"id", "text", "ms",
"error": null|".."}`, in order; diagnostics on stderr. Takes `--models
<dir>`; no bake code. `daemon/engines/AGENTS.md` gains the `bergamot/`
boundary (Lane E).

Files not in git (`.gitignore` gains `models/bergamot/`), created by a new
`scripts/fetch-bergamot.py` (Lane E; `fetch-xterm.py`'s npm-integrity
pattern plus `fetch-models.py`'s SHA-256 rules: verify, never overwrite,
`.part` then rename, exit non-zero on any mismatch):

| path | sha256 of the spike's working copy [READ, 2026-11-24] |
|---|---|
| `models/bergamot/en-pt/model.enpt.intgemm.alphas.bin` | `07892fd2544ee79dcb643615d8f2debb9793fae16842e87c328e27a3dd26a770` |
| `models/bergamot/en-pt/lex.50.50.enpt.s2t.bin` | `ccb4c31c9e1899d77a200e71a86958e6ef6c8649627d0bbf3f873b57d9f236bd` |
| `models/bergamot/en-pt/vocab.enpt.spm` | `d9f46182823d5bbc84201252b2dfcac28f63e561f0ec827ed858f241864c9def` |
| `models/bergamot/pt-en/model.pten.intgemm.alphas.bin` | `7b854f1ec5a485dd33efd7c1bc01dd7d5a57f566957c5e47722af333f0ce9157` |
| `models/bergamot/pt-en/lex.50.50.pten.s2t.bin` | `2685d8b6530be92a4db4cc61f15a097eb114552be15cb6c1699e9d2d99d24470` |
| `models/bergamot/pt-en/vocab.pten.spm` | `d9f46182823d5bbc84201252b2dfcac28f63e561f0ec827ed858f241864c9def` |
| `models/bergamot/engine/bergamot-translator-worker.js` | `748b2418418a2ffc6e70721aeb10098d8e6fb589ea156b91f4ae8bc3490d8f7a` |
| `models/bergamot/engine/bergamot-translator-worker.wasm` | `95a2b58dd6773bf1b3f345d71f9149928b9f75f4ec9c9064c0b3e42c298671b2` |
| `models/bergamot/engine/translator-worker.js` (Node-patched) | `4a93b8cbf07b235fcda1ca274e0fc6878a4914ea2a66415099039283ccfa454a` |
| `models/bergamot/engine/package.json` (`{"type":"commonjs"}`) | `dbf8353f77358bc12169b7bb7301e1978d5b503e002ee927229a8993672818fc` |

The engine files come from `@browsermt/bergamot-translator@0.4.9`
(registry integrity checked); the script applies the ONE Node patch the
spike header names (`readFile(url.pathname)` -> `fileURLToPath(url)`) and
checks the patched hash above. For device mode it also writes the
UNPATCHED worker and wasm to `web/vendor/bergamot/` (gitignored). Model
download URLs are OPEN (18.6.10). The two vocab hashes are equal [READ];
keep both files.

#### 18.6.6 Hub integration (Lane T)

`daemon/translator_live.py` (Lane T) holds per-chat state so hub.py stays
thin (finding 17):

```
DETECTOR = {"model": "models/silero_vad_v5.onnx", "threshold": 0.5,
            "min_speech_ms": 96}           # served in ready.translator
JOIN_MS = 1500                             # [MEASURED] section 15, AC-844
GRACE_MS = {"quick": 300, "balanced": 500, "patient": 800}
                                           # quick [SPIKE DEFAULT]; balanced,
                                           # patient [MEASURED] S7 12.3

@dataclass
class Pending:                             # a phrase not yet recorded
    turn: int
    session: object                        # the SatelliteSession that owns it
    text: str                              # cleaned, wake phrase stripped
    last_voice_t: float                    # pipeline clock at its last voice
    clock: Callable[[], float]             # that pipeline's injectable clock

class Conversation:                        # one per translator chat, in memory
    chat: str
    previous: str | None                   # last phrase's src
    forced: str | None                     # next phrase only (AC-831)
    prefix: str                            # joined text waiting for the next
                                           # final; "" when none
    pending: Pending | None
    ending: str | None                     # "spoken" once the exit phrase heard
class Captions:                            # the hybrid rule, one per turn
    def __init__(self, translate, decide_dir, send, every_ms=500)
    async def update(self, committed: str, tentative: str) -> None
    def close(self) -> None                # idempotent
```

`Hub._translators: dict[str, Conversation | None]` caches every chat's kind
(an origin never changes after birth); `Hub._translator_for(chat_id) ->
Conversation | None` fills it once per chat via `await
asyncio.to_thread(brain.chat_origin, chat_id)`. A TURN is a translator turn
only when its chat is a translator chat AND `s.showing == chat` (finding
4); a turn in a translator chat that the session does not show cannot
arise (translator chats are never current, 18.6.3), and if one did it is
logged and re-armed, never answered or translated.

State answers for `translator_speech` (findings 6, 7), per session, in the
translator chat it shows:

| session state | answer |
|---|---|
| IDLE | `_start_capture(s, via="speech")` |
| CAPTURING | `wake_reject busy` (a capture is already open) |
| THINKING, `conv.pending` set for this session's turn, `pending.clock() - pending.last_voice_t <= JOIN_MS/1000` | JOIN: `conv.prefix = pending.text`, `await s.abandon(pending.turn if pending.turn != s.turn else None)`, then `_start_capture(s, via="speech")` |
| THINKING, otherwise (outside the window, or already recorded) | `wake_reject busy` |
| SPEAKING (or recorded and about to speak) | `translator_talk_over` on: `await s.abandon()` then `_start_capture(s, via="speech")` (never a join); off: `wake_reject speaking` |

Only the session's own `s.abandon(...)` is used, never `_barge_in()`
(finding 7): a phrase on one device never cuts another device's turn. No
arbitration (one device per view) [DECIDED]. A chat that is not a
translator chat, not shown by this session, or with `translator_enabled`
false: `wake_reject not_translator`. The engine state is not checked
(finding 1).

- **Where the branch sits** (AC-828): `_on_final` (hub.py:3662), right after
  the `final` frame and its trace, BEFORE `_turn_language` (hub.py:3704):
  `conv = await self._translator_for(s.chat_by_turn.get(turn, ""))`; if not
  None: `s.state = THINKING; s.reply_task =
  asyncio.create_task(self._translator_turn(s, turn, final, reason, conv));
  return`. Disjoint by construction (keyed on the chat's ORIGIN, never on
  text): no daemon-answered kind, `WORK_REASONS` or `_reply` is reachable in
  a translator chat. A `reason in WORK_REASONS` there is logged and
  re-armed, never answered.
- **`_translator_turn`** (one method; every exit goes through ONE `finally`
  that closes the turn's `Captions`, clears `conv.pending` if it is this
  turn's, runs `_end_speaking`, `_await_playback`, `s._rearm(turn)` (AC-830),
  and LAST, if `conv.ending == "spoken"`, `self._translator_end_state(chat,
  "spoken")`):
  1. `conv.pending = Pending(turn, s, ...)` FIRST (finding 6), so the
     window covers the whole THINKING span (translation and grace).
  2. failed final -> `s.language = conv.previous`, say `ASR_FAILED`; empty
     -> re-arm.
  3. `settings_mod.spoken_translator_exit(text)` -> `conv.ending =
     "spoken"`, return (finding 14: the turn ends through its own
     `finally`; `stop_conversation` is never called from inside its own
     task).
  4. `text = translator.clean(join(conv.prefix,
     settings_mod.strip_wake_phrase(text)))`, `conv.prefix = ""`,
     `d = translator.decide(text, conv.previous, conv.forced)`,
     `conv.forced = None` (broadcast `translator_state`).
  5. cache -> engine (`self.translate` or `_device_translate`) -> `clean` ->
     `collapse_repeat` (AC-838 is applied HERE, on the caller) -> cache put.
  6. wait until `GRACE_MS[translator_pause]` has passed since
     `pending.last_voice_t` (on `pending.clock`), the join window's grace
     [MEASURED, S7 defaults include it].
  7. `conv.pending = None`; record (`brain.record_translation` via
     `to_thread`); send `translation`; `conv.previous = d.src`;
     `s.language = d.tgt`; `_speak(s, turn, out, "translator", keep=False)`
     unless `reason == "typed"` (AC-835: shown, not spoken).
  `TranslateError` at 5 -> `s.language = d.src` (finding 19), send
  `translator_failed`, say `TRANSLATE_FAILED` (AC-837); no other engine is
  tried; the `finally` re-arms, the session keeps listening.
- **Split join** ([MEASURED] section 15): when a joined phrase's prefix and
  new part are each confidently (>= floor) in different languages, they are
  two phrases, translated and recorded in order, each in its own direction.
- **Unpinned recognizer** (18.2): `_start_capture` (hub.py:2296) builds the
  pipeline with `replace(self._asr_config(), language=None)` for a
  translator turn; nothing else changes `_asr_config`.
- **Voice** (AC-827): `_voice_for(language, chat="")` (hub.py:1653) skips
  the `voice` setting when `chat` is a translator chat (as under `auto`);
  `_begin_speaking` and `_speak_audio` pass `chat=s.chat_by_turn.get(turn,
  "")`. Still the ONE resolver (AC-212).
- **Endpointing** (`endpointing.py`, Lane T): `TRANSLATOR_PAUSE` maps
  `translator_pause` to SmartTurnEnd numbers `(first_check_ms, threshold,
  recheck_ms, max_wait_ms)`: `quick` (200, 0.50, 350, 1200) [SPIKE DEFAULT,
  Quick preset]; `balanced` (300, 0.60, 450, 2000) [MEASURED, S7
  "defaults", 12.3]; `patient` (500, 0.70, 600, 3000) [MEASURED, S7
  "Patient preset"]. `class TranslatorTurnEnd(SmartTurnEnd)` overrides
  `window()` to score the speech plus `SMART_TAIL_MS = 300` of silence only,
  cutting `max(0, silence_ms - 300) * BYTES_PER_MS` (rounded down to even)
  off the end ([MEASURED] 12.2: with all the silence Smart Turn fell to
  0.03). `translator_policy(pause, endpointer) -> EndPolicy`; with no
  endpointer it falls back loudly to `SilenceEnd(silence_ms=400|600|900)`
  (`build`'s existing loud fallback, endpointing.py:394). `_start_capture`
  uses it instead of `_policy_for_turn()` for a translator turn.
- **Join clock** (finding 17): `TurnPipeline.last_voice_at() -> float |
  None` (pipeline.py, Lane T): the pipeline's OWN injectable `clock`
  (pipeline.py:115) at the last voiced frame, set in `feed`. The hub stores
  that value and that clock in `Pending`; it never compares against
  `time.monotonic()` directly, so a test drives the window with a fake
  clock.
- **Captions** (AC-836): with `translator_captions` on, `_start_capture`'s
  `on_partial` (hub.py:2302) also feeds the turn's `Captions.update(
  committed, tentative)`. Captions are held in
  `SatelliteSession.captions: dict[int, Captions]` by turn and closed by
  `_translator_turn`'s `finally`, by `SatelliteSession.abandon()` for the
  abandoned turn, and by `_rearm` (finding 19), so an abandoned capture
  sends no further caption. Hybrid rule (section 16; spike
  `prepareCommitted` / `liveUpdate`): each committed sentence ending in . !
  ? or U+2026 is translated ONCE (`caption=True`) and fixed in order; only
  the words after the leading run of fixed sentences are retranslated, one
  request in flight, at most every 500 ms [SPIKE DEFAULT live_poll_ms]; a
  generation counter drops a live answer a newly fixed sentence made stale;
  the direction locks on the forced side, else the first decision with
  confidence >= floor. `Superseded` is ignored; a caption failure is logged
  once per turn and never spoken.
- **Speech-started capture** (AC-843): `Hub._translator_speech(s, m)` per
  the state table; `_start_capture(s, via="wake")` gains the `via` keyword
  (stored in `conv`-independent `s` state only for the trace).
- **Wake in a translator chat** (AC-833): the ordinary `_wake_candidate`
  (hub.py:2241); a word whose role is `new` is treated as `screen` there (no
  `_birth_here`), so the exit phrase or the phrase reaches the translator.
- **Ending**: `_translator_end_state(chat, why)` drops the `Conversation`'s
  runtime state (keeps the kind cache) and broadcasts `translator_ended`.
  `translator_exit` from the page (outside any turn task) first ends a turn
  in flight there with `stop_conversation` (hub.py:2445; `LookupError`
  ignored), then calls it with `"closed"`.
- **Redo** (AC-832, finding 15): `Hub._translator_redo(s, m)`: `msg` must be
  `last_translation(chat)["msg"]`, else an `error` frame. If the session is
  not IDLE, `await s.abandon()` (its own front door only). Then
  `_begin_turn(s)`, `s.state = THINKING`, `s.reply_task =
  asyncio.create_task(self._translator_redo_turn(s, turn, last, conv))`:
  translate `original` from `last.tgt` to `last.src`, record with
  `redoes`, send `translation` with `redoes`, set `conv.previous =
  last.tgt` (the new source), speak; the same single `finally` as
  `_translator_turn` (re-arm, D-1).
- **Unsolicited speech** (finding 19): `Hub.announce` (hub.py:3341-3350)
  treats the desk session as busy while it shows a translator chat (the
  same wait and the same drop after `ANNOUNCE_WAIT_S`), so no reminder or
  morning line is spoken into an interpreted conversation.
- **Navigation** (finding 4): `Hub.go_to_project` (hub.py:3187-3192) picks
  the newest NON-translator chat (lists the project and skips
  `chats.is_translator_chat` rows); none left -> the ordinary birth.
- **Memory**: nothing in the hub writes memory for a translator turn;
  `hub.history` is never appended (no `_reply`).
- **Fixed lines** (Lane T, `dialogue.LINES` + hub constants):
  `Hub.TRANSLATE_FAILED = "I could not translate that."` ->
  `"pt": "N\u00e3o consegui traduzir isso."`. `test/test_language_auto.py`
  is the test that reads `dialogue.LINES` (the comment in dialogue.py names
  a `test_fixed_lines.py` that does not exist [READ]); Lane T updates its
  line count there (finding 8).

#### 18.6.7 Page integration (P2/P3 wave, after the owner picks a mock)

Frozen now so Lane T's frames have a consumer; built in a later wave.

- `web/translator.js`, `export function mountTranslator(env)` returning
  `{open(chatId), close(), isOpen(), onFrame(m)}` (the `mountAutomations`
  shape, app.js:133). `env` carries `send`, `openChat`, `loadSession`,
  `toast`, `showError`, `isPhone`, `beginPreroll`, `stopPlayback`.
- In-page view `#trView` inside `.col`'s grid cell (the `#tasksPage`
  precedent); ids: `#trClose`, `#trPair`, `#trFlip`, `#trTop` (the flipped
  half), `#trList` (pairs: `.trpair` with `.trtext` large in `--read`,
  `.trorig` small `--muted`), `#trLive` (the live caption; ONE writer,
  `renderTrLive`), `#trSideA`, `#trSideB` (labels from
  `ready.translator.pair`), `#trPill`, `#trRedo` (last pair only),
  `#trInput` (typed text), `#trRemember` (the per-chat memory switch,
  `POST /api/chats/{cid}/memory`). Escape order: the view takes the Tasks
  page's first place.
- app.js: the entry (placement decided by the mock) calls `POST
  /api/session/new {project: currentProjectId(), kind: "translator"}`,
  sends `{type:"showing", chat: id}` through `setLiveChat`, then
  `translator.open(id)`. Opening a translator chat from the list does the
  same. `translator_ended` -> `translator.close()` then `loadSession()`.
  `onMessage` routes `translation`, `translator_caption`,
  `translator_failed`, `translate_request`, `translator_state`,
  `translator_ended`, `translator` to `translator.onFrame`.
- Speech detector: Silero VAD on the page's onnxruntime 1.18 (`web/ort18`,
  sequential sessions as in `wake.js`, never a second runtime), model and
  numbers from `ready.translator.detector` (finding 16), file
  `web/models/silero_vad_v5.onnx` (sha256
  `2623a2953f6ff3d2c1e61740c6cdb7168133479b267dfef114a4a3cc5bdd788f`, the
  spike's vad-web 0.0.31 copy [READ]) added to `scripts/fetch-models.py`
  ITEMS. Runs only while the view is open and nothing plays (unless
  `listen_while_speaking`); a score >= `threshold` for `min_speech_ms`
  calls `beginPreroll()` and sends `translator_speech`. It decides no end
  (AC-111).
- Device mode: with `ready.translator.engine` set, the page loads the
  worker from `engine.worker` and the six model files from `GET
  /api/translator/model/{pair}/{part}` (Lane S route: `pair` in `en-pt`,
  `pt-en`; `part` in `model`, `lex`, `vocab`; a closed table, 404
  otherwise; bytes from `models/bergamot/`, never a caller path); answers
  `translate_request` with `translate_result`; a load failure answers every
  request with `error` and shows it (AC-842). No browser storage.

#### 18.6.8 Fake engine and example payloads

`test/translator_fakes.py` (Lane E, importable, the `harness_replay.py`
precedent):

```
class FakeTranslate:
    """An async callable with Hub.translate's signature."""
    def __init__(self, table: dict[str, str] | None = None)
    calls: list[tuple[str, str, str, bool]]   # (text, src, tgt, caption)
    fail_next: Exception | None                # raised once, then cleared
    hold: asyncio.Event | None                 # set by the test to release
    async def __call__(self, text, src, tgt, *, caption=False) -> str
        # table.get(text) else f"<{src}>{tgt}: {text[::-1]}" -- reversed so
        # the output shares no word with the input (test/AGENTS.md)
```

Examples (ids illustrative):

```
POST /api/session/new {"project": "row-3", "kind": "translator"}
  200 {"id": "chat-8f2", "project": "E:/PROJECTS/butler", "projectId": "row-3"}
  409 {"error": "The translator is off. Turn it on in Settings, Translator."}
  400 {"error": "unknown chat kind 'interpreter'"}
POST /api/chats/chat-8f2/memory {"remember": true}
  200 {"id": "chat-8f2", "origin": {"kind": "translator", "pair": ["en", "pt"],
                                    "memory": true}}
  400 {"error": "chat-1a is not a translator conversation"}
record message: {"id": "msg-2", "role": "assistant", "content": "Bom dia.",
  "timestamp": 1764000000000,
  "translation": {"src": "en", "tgt": "pt", "of": "msg-1"}}
origin at birth: {"kind": "translator", "pair": ["en", "pt"]}
ready.translator: {"on": true, "problem": "", "where": "desk", "state": "ready",
  "state_text": "", "pair": [{"lang": "en", "label": "English"},
  {"lang": "pt", "label": "Portugu\u00eas"}], "listen_while_speaking": false,
  "detector": {"model": "models/silero_vad_v5.onnx", "threshold": 0.5,
               "min_speech_ms": 96}, "engine": null}
{"type": "translator", "on": true, "problem": "", "where": "desk",
  "state": "failed", "state_text": "the translation engine stopped: ...", ...}
{"type": "translator_speech", "chat": "chat-8f2", "score": 0.91, "ts_ms": 1764000000123}
{"type": "wake_reject", "reason": "speaking"}
{"type": "translator_side", "chat": "chat-8f2", "lang": "pt"}
{"type": "translator_state", "chat": "chat-8f2", "next": "pt"}
{"type": "translator_redo", "chat": "chat-8f2", "msg": "msg-2"}
{"type": "translator_exit", "chat": "chat-8f2"}
{"type": "translator_ended", "chat": "chat-8f2", "why": "spoken"}
{"type": "translator_caption", "turn": 41, "chat": "chat-8f2",
  "fixed": "Eu fui ao mercado.", "live": "e depois", "src": "en", "tgt": "pt"}
{"type": "translation", "turn": 41, "chat": "chat-8f2", "msg": "msg-2",
  "orig_msg": "msg-1", "original": "Good morning.", "text": "Bom dia.",
  "src": "en", "tgt": "pt", "redoes": null}
{"type": "translator_failed", "turn": 41, "chat": "chat-8f2", "stage": "engine",
  "message": "I could not translate that."}
{"type": "translate_request", "turn": 41, "chat": "chat-8f2", "rid": "tr-7",
  "text": "Good morning.", "src": "en", "tgt": "pt", "purpose": "final"}
{"type": "translate_result", "rid": "tr-7", "text": "Bom dia."}
{"type": "translate_result", "rid": "tr-7", "error": "the engine did not load"}
serve.mjs: in  {"id": 3, "text": "Sim.", "src": "pt", "tgt": "en"}
           out {"id": 3, "text": "Yeah. Yeah. Yeah.", "ms": 151.2, "error": null}
```

#### 18.6.9 Tests named per criterion (finding 12)

In addition to 18.4's files (same names):

- `test_translator_engine.py` (E): both directions on the real child
  (`slow`; skips only without node or the model files); `collapse_repeat`
  on "Sim." -> one copy; `decide` abstain flips and forced wins; a killed
  child fails every queued and in-flight request with `TranslateError` and
  `state == "failed"`; `translate()` while starting raises after
  `START_WAIT_S` (fake serve script that never prints ready); a final
  overtakes a queued caption; a replaced caption raises `Superseded`;
  restart counter resets on off/on; stderr flood does not block (fake
  script writes 1 MB to stderr before ready).
- `test_translator_settings.py` (S): defaults (824, 825);
  `translator_problem` for each of: parakeet-shaped `["en"]`, nemotron-shaped
  locales, empty recognizer list (trusted), no pt voice; `describe` serves
  it as `translator_enabled`'s `problem`; inactive under `endpoint`;
  `spoken_translator_exit` and `strip_wake_phrase` cases above; wording
  gates stay green.
- `test_translator_chat.py` (S): birth 409 off (no record minted), 409 on a
  static problem, 200 with a FAILED engine (finding 1); `focus=False`
  (current id unchanged, `hub.history` kept); origin stamped; `kind` + `agent`
  is 400; message key written only when given; redo appends with `redoes`;
  phone skips; memory: not indexed as `chat` when not opted in, found with
  the live setting on and gone with it off WITHOUT touching the file, found
  after `POST /api/chats/{cid}/memory {"remember": true}` with the setting
  off; the memory route 404 / 400 / owner-only refusal for a paired device
  (`test_listeners._Three.who("device")`, `X-Butler-Gate: refused`, record
  unchanged); the model route's closed table (404 on any other part).
- `test_translator_turn.py` (T): 827, 828, 829, 830 (turns 2..4 re-arm after
  success, synthesis failure, engine failure, cancel), 831, 832 (redo on
  `reply_task`, THINKING, re-arm, `previous` updated), 833 (exit with and
  without a leading wake phrase; ended through the turn's own `finally`; a
  `new` wake word births nothing in a translator chat), 835, 837 (failure
  said in `d.src`, the next phrase translates), 838 on the CALLER (the fake
  returns "Yeah. Yeah. Yeah." for "Sim."; the `translation` frame and the
  record hold one copy), 840 (the same path from a session that `is_desk`),
  842 daemon half (rid minted and answered; timeout -> failure line; `error`
  -> failure line and no desk call (`FakeTranslate.calls` empty); unknown
  rid -> `error` frame; late result for an ended rid dropped, no frame),
  843 daemon half (each `wake_reject` reason from the state table;
  `TRANSLATOR_PAUSE` values reach the policy; `TranslatorTurnEnd.window`
  cuts the trailing silence beyond 300 ms), 844 (join inside 1500 ms on the
  injected pipeline clock, `busy` outside it, never after the record), 845
  (talk-over on abandons only this session's turn: a second session's
  turn survives; off rejects `speaking`), no turn in a translator chat
  without `showing` (finding 4), `go_to_project` skips translator chats,
  `announce` waits while the desk shows a translator chat.
- `test_translator_captions.py` (T): 836 (committed sentences translated
  once; stale live answer dropped; captions off sends none; an abandoned
  capture sends none after the abandon).

#### 18.6.10 Lane plan (finding 3)

Step 0, SHIMS, before the parallel work (each a small commit by the lane
that owns the file; disjoint, so both can run at once):

- E-shim (`daemon/translator.py`, `test/translator_fakes.py`): the whole
  public API of 18.6.5 with the pure helpers implemented and `Engine` whose
  `switch()` leaves `state = "failed"`, `problem = "not built yet"` and
  whose `translate()` raises `TranslateError("not built yet")`; the full
  `FakeTranslate`.
- S-shim (`daemon/settings.py`, `daemon/chats.py`,
  `daemon/adapters/brain_harness.py`): the six keys and the group, the
  matchers, `translator_problem`, `TRANSLATOR_ORIGIN` /
  `is_translator_chat`, `ChatStore.open(focus=)`, `append(translation=)`,
  `origin_of`, `last_translation`, and the `_HarnessSessions`
  pass-throughs, each fully working (they are small); plus the
  `STAGE_ORDER` line in `test/test_seams.py` and a minimal guide row (BH-3
  would fail otherwise).

After step 0 all four lanes run in parallel and EACH lane's own check goes
green on its own: S needs nothing from T (butlerd spells no translator
frame and calls no hub translator method; `on_state` is a no-op until T
lands, then S's follow-up one-liner wires `hub.translator_changed`), T
needs only the two shims, E needs nothing. No lane runs git
stash/add/commit/reset/push or touches ports 8140-8142, 8765, 8788, 8794.
Every test lane starts red and validates its load-bearing tests by mutation
(D-13).

| Lane | Owns (only these files) | ACs | Check | Done when |
|---|---|---|---|---|
| E | `daemon/translator.py`, `daemon/engines/bergamot/serve.mjs` (new), `daemon/engines/AGENTS.md`, `scripts/fetch-bergamot.py` (new), `.gitignore`, `test/translator_fakes.py` (new), `test/test_translator_engine.py` (new), `test/assets/translator/` (fake serve scripts, new), `test/AGENTS.md` | 829 (decide), 837 (engine errors), 838 (pure), engine half of 827 | `node --check daemon\engines\bergamot\serve.mjs`; `.venv\Scripts\python.exe -X utf8 -m pytest test\test_translator_engine.py -q`; `python -X utf8 scripts\fetch-bergamot.py` | all three exit 0; 18.6.9's E list |
| S | `daemon/settings.py`, `daemon/chats.py`, `daemon/adapters/brain_harness.py` (pass-throughs only), `daemon/butlerd.py` (session/new `kind`, the memory route, the model route, `build_hub` / startup / `_restart_cleanup` engine wiring, `languages_in_use`, `MemoryStore.translator_memory` wiring), `daemon/access.py` (one `OWNER_ONLY` line), `daemon/memory.py` (`translator_memory` callable, `search` passes it), `daemon/memory_index.py`, `daemon/guide_features.py`, `daemon/phone.py`, `test/test_seams.py` (STAGE_ORDER line), `test/test_translator_settings.py` (new), `test/test_translator_chat.py` (new) | 824, 825, 834, 841, served half of 826 | `.venv\Scripts\python.exe -X utf8 -m pytest test\test_translator_settings.py test\test_translator_chat.py test\test_settings_wording.py test\test_seams.py test\test_butler_help.py test\test_settings_api.py test\test_chats.py test\test_memory_v2.py test\test_phone_robustness.py test\test_access_gate.py test\test_local_gate.py -q` | exit 0; 18.6.9's S lists; guide row `key="translator"`, `name="Translator"`, `groups=("translator",)`, `say=(("spoken_translator_exit", "stop translating"),)`, index and detail naming NO language word (finding 18: `test_butler_help.py:86` refuses "english", "portuguese"; say "the two languages" and "Settings, Translator"), detail limited to Settings, Translator and the spoken exit until the page wave |
| T | `daemon/hub.py`, `daemon/translator_live.py` (new), `daemon/endpointing.py`, `daemon/pipeline.py` (`last_voice_at` only), `daemon/dialogue.py` (`LINES` entry only), `plan.md` (4.3 block only), `daemon/AGENTS.md`, `test/test_translator_turn.py` (new), `test/test_translator_captions.py` (new), `test/test_language_auto.py` (its `LINES` count, finding 8) | 826 (ready block), 827, 828, 829, 830, 831, 832, 833, 835, 836, 837, 838 (caller), 840, 842 (daemon half), 843 (daemon half), 844, 845 | `.venv\Scripts\python.exe -X utf8 -m pytest test\test_translator_turn.py test\test_translator_captions.py test\test_protocol_doc.py test\test_endpointing_policies.py test\test_pipeline_endpointing.py test\test_language_auto.py test\test_wake_words.py test\test_typed_turn.py -q` | exit 0 after step 0; 18.6.9's T lists, each asserted on the CALLER (D-18) over several turns |
| M | `web/mocks/translator-a.html`, `web/mocks/translator-b.html`, `web/mocks/translator-c.html` (new), `web/mocks/index.html` (three cards) | 846, 847 (look only) | open each at 390 and 1440 px, both styles, light and dark, reduced motion; screenshots to the scratchpad | three distinct variants of 18.2's screen (phone pairs + live line + two side buttons around the pill + redo + flip + the per-chat remember switch; desk two columns), each saying on its face what the daemon does not serve yet and embedding 18.6.8's example frames; ASCII only (entities for accents); no import from shipped code |

outside_needs:

- E: none.
- S from E: the E-shim's `Engine` API. From T: nothing (the
  `on_state -> hub.translator_changed` one-liner is S's follow-up after T
  merges).
- T from E: the E-shim (`decide`, `clean`, `collapse_repeat`, `sentences`,
  `PhraseCache`, `TranslateError`, `Superseded`, `FakeTranslate`). From S:
  the S-shim (keys, `spoken_translator_exit`, `strip_wake_phrase`,
  `translator_problem`, `is_translator_chat`, `ChatStore.open(focus=)`, the
  pass-throughs). T's tests birth through `hub.new_conversation(
  focus=False, origin={...})`, not the route.
- Page wave (P2/P3) from this wave: every frame of 18.6.4, the served
  block of 18.6.2, the memory route (`#trRemember`), the model route, the
  Silero file in `fetch-models.py` ITEMS; it owns `web/translator.js`,
  `web/app.js`, `web/index.html`, `web/AGENTS.md`, `test/test_translator_page.py`.
- DOX: E and S put their DOX bullets for `daemon/AGENTS.md` (engine
  lifetime, record key, birth `kind` and `focus=False`, translator chats
  never current, memory route and the two-level memory filter, phone skip,
  the one post-birth origin write) in their reports; T writes them into
  `daemon/AGENTS.md` with its own.

#### 18.6.11 OPEN (not grounded in code or measurement)

- Bergamot model download URLs and the engine tarball's integrity string
  are not recorded anywhere in the spike; Lane E finds them (the bake
  contract names the model ids `retrain_hr_fix_names_Vnb0RUXTTd67hR-oLHM3eg`
  and `retrain_hr_drxrs5bGSsOWvfK9lyZISw`) and must reproduce 18.6.5's
  hashes or stop.
- Silero v5 on onnxruntime-web 1.18: the spike ran it on 1.31.1 only;
  whether v5 loads on 1.18's non-threaded wasm (and on iOS) is unmeasured.
  If not, `silero_vad_legacy.onnx` (sha256
  `a35ebf52fd3ce5f1469b2a36158dba761bc47b973ea3382b3186ca15b1f5af28`) is the
  candidate; the owner decides before the page wave, never a runtime
  upgrade. The served `detector` numbers (0.5, 96 ms) are the spike's for
  v5 and are re-checked on the chosen file.
- The spike's S7 "defaults" also had the short-fragment (+400 ms) and
  connector-word (+600 ms) holds on, and measured silence with Silero on the
  page; the daemon carries neither and measures silence with the pipeline's
  energy gate. 12.3's kept-pause numbers may not transfer; the build's own
  walk re-measures them.
- The phrase cache's prewarm list waits on P0's held-out short-reply set;
  v1 starts empty.
- After a session, the next ordinary turn under `auto` may start latched to
  the language of the translator's last spoken line (`s.language`), until a
  confident utterance moves it.
- A translator chat shown on two devices: each session joins and talks over
  only its own turns; a phrase on device B while device A's is pending is
  translated as B's own phrase (no join across devices). Not measured.
- Device-mode timeouts (10 s, 3 s), `START_WAIT_S`, `ENGINE_TIMEOUT_S` and
  `MAX_RESTARTS` are [DECIDED], not measured; the desk engine's load time
  inside Butler is unmeasured (spike `READY_S` 60 s).
- `Hub.announce` held while the desk shows a translator chat: a long
  session can drop a reminder after `ANNOUNCE_WAIT_S` (the existing drop
  rule, logged); whether reminders should instead wait for the session's end
  is the owner's call.
- AC-839 (phone, under 2 s) and the phone echo test for talk-over remain
  P3 walks.

#### 18.6.12 Contract change log (orchestrator, between waves)

- 2026-11-24 E: `serve_argv(models_dir: Path) -> list[str]` takes the
  engine's models folder (`Engine(models_dir=)` passes it); no module
  default reaches the child.
- 2026-11-24 S: `ChatStore._attach` (restart) never picks a translator chat
  as current; translator chats are skipped by automatic titles
  (`title_source`), or, if that decision lives in `hub._title_soon`, T skips
  them there.
- 2026-11-24 S: AC-642's 1,500-character cap is kept; existing index lines
  were tightened to fit the translator row (block 1,495).
- 2026-11-24 T (fix wave): `Conversation.prefix` became `prefixes: dict[int,
  str]` keyed by the taking turn; `_HarnessSessions.session_open(chat_id,
  limit, focus=True)`; captions keep ONE request in flight per capture,
  fixes first (the engine's single latest-wins caption slot otherwise
  superseded fixes); the state table applies only to a turn of THIS chat;
  `last_owner_chat` never moves to a translator chat; an unexpected error in
  a translator turn is said and re-arms; a failed origin lookup rejects with
  `busy` (no fitting reason exists in plan.md 4.3).
- 2026-11-24 E: `serve_argv(models_dir)`; the page's device-mode copy of the
  engine is `web/vendor/bergamot/` (unpatched worker, its hash pinned by
  `scripts/fetch-bergamot.py`); the model route serves `models/bergamot/`.
- 2026-11-25 Owner picked mock A (`web/mocks/translator-a.html`): stacked
  pairs, live line, two side buttons around the pill, typed input.
- 2026-11-25 Page wave split in two lanes. Frozen between them,
  `web/vad.js` (Lane VAD; the screen lane imports it, never edits it):
  `export async function createSpeechDetector({ort, modelUrl, threshold,
  minSpeechMs, onFire})` -> `{push(frame), rearm(), release()}`. `frame`
  is a Float32Array of 16 kHz mono samples of any length; the detector
  buffers to the model's window. `onFire(score)` is called ONCE when the
  score stays >= `threshold` for `minSpeechMs`, then not again until
  `rearm()`. `release()` frees the session (iOS memory). `ort` is the
  page's onnxruntime 1.18 global; sessions are created sequentially as in
  `wake.js`. It decides no end of speech (AC-111).
