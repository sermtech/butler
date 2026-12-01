"""SPIKE S4b input for `docs/live-translator.md`: the 40 short replies as WAVs.

Not a test -- nothing asserts, and `manual/` is excluded by `pytest.ini`.

    .venv\\Scripts\\python.exe -X utf8 test\\manual\\spike_translator_shortwavs.py
        --data E:/Butler-Spike/translator

Re-synthesizes `spike_translator_audio.SHORT_REPLIES` with the same Pocket
voices (`VOICE`), pads them the way a live turn arrives (`PAD_LEAD`,
`PAD_TAIL`), resamples to 16 kHz and writes `<data>/short/<lang>_<nn>.wav`
(16 kHz mono int16) plus `<data>/short/index.json` [{file, lang, text}].
The audio language-ID spike (`spike_translator_lid.py`) reads them, because it
runs in a separate uv environment that cannot import the daemon or Pocket.
Starts Pocket TTS loopback servers; touches no daemon port.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import wave
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "test" / "manual"))

from daemon import ports                                       # noqa: E402
from daemon.adapters import tts_pocket                         # noqa: E402,F401
from spike_language_id import resample_24k_to_16k              # noqa: E402
from spike_translator_audio import (                           # noqa: E402
    PAD_LEAD, PAD_TAIL, SHORT_REPLIES, VOICE, synth)


async def main_async(args) -> int:
    out_dir = Path(args.data) / "short"
    out_dir.mkdir(parents=True, exist_ok=True)
    tts = ports.build(ports.TTSS, "pocket")
    await tts.warm()
    for v in VOICE.values():                     # one server per language, warm
        await synth(tts, "ok", v)

    index = []
    for lang, texts in SHORT_REPLIES.items():
        for n, text in enumerate(texts):
            pcm24, _, _ = await synth(tts, text, VOICE[lang])
            pcm = PAD_LEAD + resample_24k_to_16k(pcm24) + PAD_TAIL
            name = f"{lang}_{n:02d}.wav"
            with wave.open(str(out_dir / name), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(pcm)
            index.append({"file": name, "lang": lang, "text": text})
    (out_dir / "index.json").write_text(
        json.dumps(index, ensure_ascii=True, indent=1), encoding="utf-8")
    print(f"wrote {len(index)} wavs and {out_dir / 'index.json'}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", required=True)
    return asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
