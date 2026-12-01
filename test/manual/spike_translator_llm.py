"""SPIKE: small offline translation LLMs through llama.cpp, for the bake-off in
`E:/Butler-Spike/translator/bake/CONTRACT.md` (docs/live-translator.md 9.3, 11).

Not a test -- nothing asserts, and `manual/` is excluded by `pytest.ini`.

    uv run --no-project --with sacrebleu python -X utf8
        test\\manual\\spike_translator_llm.py --data E:/Butler-Spike/translator
        --engine hymt2 --device gpu --url http://127.0.0.1:8796
        --out E:/Butler-Spike/translator/bake/hymt2-gpu.json
        --model-file E:/Butler-Spike/translator/models/llm/Hy-MT2-1.8B-Q8_0.gguf
        --runtime "llama.cpp b12366 cuda124, Q8_0" --load-ms 4100
        --server-cmd "llama-server -m ... -ngl 99 ..."

It talks to an ALREADY RUNNING llama-server (`--parallel 1`, temperature 0);
it does not start one. Engines:
- `hymt2`  -- tencent/Hy-MT2-1.8B through /v1/chat/completions (the GGUF's own
  chat template), with the model card's English default prompt.
- `tgemma` -- google/translategemma-4b-it through a RAW /completion prompt in
  the Gemma turn format the GGUF's embedded template renders (llama.cpp's
  template engine drops the language codes, so the prompt is built here).

Writes the bake-off JSON (`results`: every clip x {ref, hyp}; `short`: the 40
short replies; `latency`: sequential, from `hyp`, first 25 clips per
direction, after 3 untimed warm-ups). `--latency-only` rewrites only
`latency` of an existing out file; `--skip-results` leaves `results` empty
(a CPU run too slow to score: say so with `--note`). Prints chrF per
direction when `results` is filled (sacrebleu from `uv --with`).
A failed call is recorded with `error` set and `text` "".
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import time
import urllib.request
from pathlib import Path

NAMES = {"en": "English", "pt": "Brazilian Portuguese"}
HYMT2_NAMES = {"en": "English", "pt": "Portuguese"}      # the card's table has no pt-BR
TG_NAMES = {"en": ("English", "en"), "pt": ("Portuguese", "pt-BR")}

HYMT2_PROMPT = ("Translate the following text into {tgt}. Note that you should only output "
                "the translated result without any additional explanation:\n\n{text}")
TG_PROMPT = (
    "<start_of_turn>user\n"
    "You are a professional {sn} ({sc}) to {tn} ({tc}) translator. Your goal is to accurately "
    "convey the meaning and nuances of the original {sn} text while adhering to {tn} grammar, "
    "vocabulary, and cultural sensitivities.\n"
    "Produce only the {tn} translation, without any additional explanations or commentary. "
    "Please translate the following {sn} text into {tn}:\n\n\n"
    "{text}<end_of_turn>\n<start_of_turn>model\n")

LAT_MARK = "latency-pass timings:"


def post(url: str, path: str, body: dict) -> dict:
    req = urllib.request.Request(url + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as resp:
        return json.loads(resp.read().decode("utf-8"))


def clean(text: str, source: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    if len(text) > 1 and text[0] in "\"'" and text[-1] == text[0] and text[0] not in source:
        text = text[1:-1].strip()
    return text


def translate(args, text: str, src: str, tgt: str) -> dict:
    """One call. Returns text, total_ms and the server's timings dict."""
    if args.engine == "hymt2":
        names = dict(HYMT2_NAMES, pt=args.hymt2_pt)
        body = {"messages": [{"role": "user", "content": HYMT2_PROMPT.format(
                    tgt=names[tgt], text=text)}],
                "temperature": 0, "max_tokens": 512, "stream": False}
        path = "/v1/chat/completions"
    else:
        sn, sc = TG_NAMES[src]
        tn, tc = TG_NAMES[tgt]
        body = {"prompt": TG_PROMPT.format(sn=sn, sc=sc, tn=tn, tc=tc, text=text),
                "temperature": 0, "n_predict": 512, "cache_prompt": False}
        path = "/completion"
    t0 = time.perf_counter()
    data = post(args.url, path, body)
    total = (time.perf_counter() - t0) * 1000
    raw = data["choices"][0]["message"]["content"] if args.engine == "hymt2" else data["content"]
    return {"text": clean(raw, text), "total_ms": round(total, 1),
            "timings": data.get("timings") or {}}


def call(args, text: str, src: str, tgt: str) -> dict:
    if not text.strip():
        return {"text": "", "error": "empty input", "total_ms": None, "timings": {}}
    try:
        return {**translate(args, text, src, tgt), "error": None}
    except Exception as ex:                                    # noqa: BLE001
        return {"text": "", "error": f"{type(ex).__name__}: {ex}", "total_ms": None, "timings": {}}


def other(lang: str) -> str:
    return "pt" if lang == "en" else "en"


def latency_pass(args, clips) -> tuple[list, str]:
    for c in clips[:3]:                                        # untimed warm-up
        call(args, c["hyp"], c["lang"], other(c["lang"]))
    rows, gen, pre = [], [], []
    for lang in ("en", "pt"):
        for c in [c for c in clips if c["lang"] == lang][:25]:
            r = call(args, c["hyp"], lang, other(lang))
            rows.append({"lang": lang, "total_ms": r["total_ms"],
                         "chars_out": len(r["text"]), "error": r["error"]})
            t = r["timings"]
            if t.get("predicted_per_second"):
                gen.append(t["predicted_per_second"])
                pre.append(t.get("prompt_per_second") or 0)
    line = (f"{LAT_MARK} generation {statistics.median(gen):.1f} tok/s median "
            f"(min {min(gen):.1f}, max {max(gen):.1f}), prompt eval "
            f"{statistics.median(pre):.1f} tok/s median, {len(gen)} calls"
            if gen else f"{LAT_MARK} none")
    return rows, line


def med(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 1) if xs else None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--latency-only", action="store_true")
    ap.add_argument("--skip-results", action="store_true")
    ap.add_argument("--threads", type=int, default=None, help="recorded; the server sets it")
    ap.add_argument("--engine", required=True, choices=("hymt2", "tgemma"))
    ap.add_argument("--device", required=True, choices=("cpu", "gpu"))
    ap.add_argument("--url", required=True)
    ap.add_argument("--hymt2-pt", default="Portuguese", help="target name in the Hy-MT2 prompt")
    ap.add_argument("--model-file", default="")
    ap.add_argument("--runtime", default="")
    ap.add_argument("--load-ms", type=int, default=None)
    ap.add_argument("--server-cmd", default="")
    ap.add_argument("--note", default="", help="free text appended to notes")
    args = ap.parse_args()
    root, out = Path(args.data), Path(args.out)
    audio = json.loads((root / "audio.json").read_text(encoding="utf-8"))
    clips, shorts = audio["clips"], audio["short"]

    if args.latency_only:
        doc = json.loads(out.read_text(encoding="utf-8"))
        doc["latency"], line = latency_pass(args, clips)
        keep = [ln for ln in doc["notes"].split("\n") if not ln.startswith(LAT_MARK)]
        doc["notes"] = "\n".join(keep + [line])
        out.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"latency rewritten in {out}: median {med([r['total_ms'] for r in doc['latency']])} ms")
        return 0

    props = json.loads(urllib.request.urlopen(args.url + "/props", timeout=30).read())
    results = []
    if not args.skip_results:
        for i, c in enumerate(clips, 1):
            for kind in ("ref", "hyp"):
                r = call(args, c[kind], c["lang"], other(c["lang"]))
                results.append({"id": c["id"], "lang": c["lang"], "input": kind,
                                "text": r["text"], "total_ms": r["total_ms"], "error": r["error"]})
            if i % 20 == 0:
                print(f"[results] {i}/{len(clips)} clips", flush=True)
    short = []
    for s in shorts:
        r = call(args, s["hyp"], s["lang"], other(s["lang"]))
        short.append({"lang": s["lang"], "in": s["hyp"], "text": r["text"], "error": r["error"]})
    latency, line = latency_pass(args, clips)

    if args.engine == "hymt2":
        prompt_note = ("prompt (model card tencent/Hy-MT2-1.8B, English default; one user message, "
                       "no system prompt, GGUF's own chat template via /v1/chat/completions): "
                       + json.dumps(HYMT2_PROMPT.replace("{tgt}", "<" + args.hymt2_pt + ">")))
        model = "tencent/Hy-MT2-1.8B-GGUF"
    else:
        prompt_note = ("prompt (RAW /completion, no literal BOS: the server adds it; the text is "
                       "what the GGUF's embedded chat template renders for source_lang_code "
                       "en|pt-BR and target_lang_code pt-BR|en; /apply-template drops the codes "
                       "and falls back to en-GB, hence raw; google/translategemma-4b-it is gated, "
                       "so the embedded template is the reference): " + json.dumps(TG_PROMPT))
        model = "mradermacher/translategemma-4b-it-GGUF (from google/translategemma-4b-it)"
    notes = "\n".join(x for x in [
        prompt_note, f"temperature 0, max 512 new tokens, --parallel 1, one call at a time",
        f"server command: {args.server_cmd}" if args.server_cmd else "",
        f"/props model_path: {props.get('model_path')}; n_ctx: "
        f"{(props.get('default_generation_settings') or {}).get('n_ctx')}",
        args.note, line] if x)
    doc = {"engine": f"{args.engine}-llamacpp", "model": model, "device": args.device,
           "runtime": args.runtime,
           "threads": args.threads if args.device == "cpu" else None,
           "model_bytes": Path(args.model_file).stat().st_size if args.model_file else None,
           "load_ms": args.load_ms, "notes": notes,
           "results": results, "short": short, "latency": latency}
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {out}: {len(results)} results, {len(short)} short, {len(latency)} latency; "
          f"latency median {med([r['total_ms'] for r in latency])} ms; {line}")
    if results:
        import sacrebleu       # scoring only
        for lang in ("en", "pt"):
            cs = [c for c in clips if c["lang"] == lang]
            sc = {}
            for kind in ("ref", "hyp"):
                by = {(r["id"], r["lang"], r["input"]): r["text"] for r in results}
                sc[kind] = sacrebleu.corpus_chrf([by[(c["id"], lang, kind)] for c in cs],
                                                 [[c["target_ref"] for c in cs]]).score
            print(f"chrF {lang}->{other(lang)}: input=ref {sc['ref']:.1f}  input=hyp {sc['hyp']:.1f}")
    errs = sum(1 for r in results + short + latency if r["error"])
    print(f"errors: {errs}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
