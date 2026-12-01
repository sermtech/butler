"""SPIKE for the offline translation bake-off (`docs/live-translator.md` 9.3).

Not a test -- nothing asserts, and `manual/` is excluded by `pytest.ini`.

    uv run --no-project --with ctranslate2 --with sentencepiece --with sacrebleu
        python -X utf8 test\\manual\\spike_translator_opus.py
        --data E:/Butler-Spike/translator
        --out E:/Butler-Spike/translator/bake/opus-ct2.json [--threads 8]
        [--latency-only] [--thread-test]

Helsinki-NLP Opus-MT through CTranslate2 int8 on the CPU. en->pt is
`opus-mt-tc-big-en-pt` with the target token `>>pob<<` (Brazilian). pt->en has
no tc-big model, so three candidates are scored on the 100 pt clips' `ref`
input by chrF and the best is kept; the losers' chrF goes in `notes`.

Models are converted once (see the log in `notes`) with
`ct2-transformers-converter --quantization int8` into `--models`
(default E:/Butler-Spike/translator/models/opus/ct2), from the Hugging Face
checkouts in `.../opus/hf` (SHA256 checked against the Hub's `lfs.oid`).
Tokenizing is the model's own SentencePiece files, no transformers or torch.

`--latency-only` reruns only the sequential latency pass of an existing out
file. `--thread-test` prints a smoke comparison of threads 4 vs 8 on 10
phrases and writes nothing. Standalone: no daemon import.
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path

import ctranslate2
import sentencepiece as spm

EN_PT = "opus-mt-tc-big-en-pt"
PT_EN = ("opus-mt-tc-bible-big-roa-en", "opus-mt-ROMANCE-en", "opus-mt-itc-en")
TARGET_TOKEN = ">>pob<<"
REVISIONS = {
    "opus-mt-tc-big-en-pt": "9f2863d807ecf91a374bdbecb8d01e402e90622e",
    "opus-mt-tc-bible-big-roa-en": "4d4757865ab116b39daa3b4ca3cfe1e7daf43cbe",
    "opus-mt-ROMANCE-en": "e9ca9975e3972afd80732f08ce01d3a1339f47f8",
    "opus-mt-itc-en": "ce67164f0490e7b701825524982d4cc8f5188212",
}
BEAM = 4


class Model:
    def __init__(self, root: Path, name: str, threads: int, prefix: str | None):
        self.name, self.prefix = name, prefix
        self.src = spm.SentencePieceProcessor(
            model_file=str(root / "hf" / name / "source.spm"))
        self.tgt = spm.SentencePieceProcessor(
            model_file=str(root / "hf" / name / "target.spm"))
        self.tr = ctranslate2.Translator(
            str(root / "ct2" / name), device="cpu", compute_type="int8",
            intra_threads=threads, inter_threads=1)

    def _pieces(self, text: str) -> list[str]:
        pieces = self.src.encode(text, out_type=str)
        if self.prefix:
            pieces = [self.prefix] + pieces
        return pieces + ["</s>"]

    def translate(self, texts: list[str]) -> list[str]:
        res = self.tr.translate_batch(
            [self._pieces(t) for t in texts], beam_size=BEAM,
            max_decoding_length=256)
        return [self.tgt.decode(r.hypotheses[0]).strip() for r in res]


def dir_bytes(root: Path, name: str) -> int:
    return sum(f.stat().st_size for f in (root / "ct2" / name).rglob("*") if f.is_file())


def chrf(hyps: list[str], refs: list[str]) -> float:
    import sacrebleu
    return round(sacrebleu.corpus_chrf(hyps, [refs]).score, 1)


def batched(model: Model, texts: list[str], size: int = 16) -> tuple[list[str], float]:
    out: list[str] = []
    t0 = time.perf_counter()
    for i in range(0, len(texts), size):
        out += model.translate(texts[i:i + size])
    return out, (time.perf_counter() - t0) * 1000 / max(len(texts), 1)


def latency_pass(models: dict[str, Model], clips: list[dict]) -> list[dict]:
    rows = []
    for lang in ("en", "pt"):
        group = [c for c in clips if c["lang"] == lang][:25]
        m = models[lang]
        for c in group[:3]:
            m.translate([c["hyp"]])
        for c in group:
            row = {"lang": lang, "total_ms": None, "chars_out": 0, "error": None}
            try:
                t0 = time.perf_counter()
                text = m.translate([c["hyp"]])[0]
                row["total_ms"] = round((time.perf_counter() - t0) * 1000, 1)
                row["chars_out"] = len(text)
            except Exception as exc:  # recorded, never retried
                row["error"] = repr(exc)
            rows.append(row)
    return rows


def med(rows: list[dict], lang: str) -> float:
    return round(statistics.median(r["total_ms"] for r in rows
                                   if r["lang"] == lang and r["error"] is None), 1)


def thread_test(root: Path, clips: list[dict], pt_en: str) -> None:
    for threads in (4, 8):
        models = {"en": Model(root, EN_PT, threads, TARGET_TOKEN),
                  "pt": Model(root, pt_en, threads, None)}
        rows = latency_pass(models, [c for lang in ("en", "pt")
                                     for c in [x for x in clips if x["lang"] == lang][:13]])
        print(f"threads={threads} (10 timed phrases/dir after warm-up) "
              f"median ms en->pt {med(rows, 'en')} pt->en {med(rows, 'pt')}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--models", default="E:/Butler-Spike/translator/models/opus")
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--latency-only", action="store_true")
    ap.add_argument("--thread-test", action="store_true")
    ap.add_argument("--pt-en", choices=PT_EN, help="skip the selection, use this one")
    args = ap.parse_args()
    root = Path(args.models)
    data = json.loads((Path(args.data) / "audio.json").read_text(encoding="utf8"))
    clips, short = data["clips"], data["short"]
    out_path = Path(args.out)

    pt_clips = [c for c in clips if c["lang"] == "pt"]
    chosen, losers = args.pt_en, {}
    if args.latency_only:
        chosen = chosen or json.loads(out_path.read_text(encoding="utf8"))["model"].split(" + ")[1].split("/")[-1]
    if not chosen:
        scores = {}
        for name in PT_EN:
            m = Model(root, name, args.threads, None)
            hyps, _ = batched(m, [c["ref"] for c in pt_clips])
            scores[name] = chrf(hyps, [c["target_ref"] for c in pt_clips])
            print("candidate", name, "chrF pt->en ref", scores[name])
        chosen = max(scores, key=scores.get)
        losers = {k: v for k, v in scores.items() if k != chosen}
    if args.thread_test:
        thread_test(root, clips, chosen)
        return

    t0 = time.perf_counter()
    models = {"en": Model(root, EN_PT, args.threads, TARGET_TOKEN),
              "pt": Model(root, chosen, args.threads, None)}
    load_ms = round((time.perf_counter() - t0) * 1000)

    if args.latency_only:
        doc = json.loads(out_path.read_text(encoding="utf8"))
        doc["latency"] = latency_pass(models, clips)
        out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf8")
        print("latency rewritten:", len(doc["latency"]), "rows")
        return

    results = []
    for lang in ("en", "pt"):
        group = [c for c in clips if c["lang"] == lang]
        for field in ("ref", "hyp"):
            try:
                texts, per = batched(models[lang], [c[field] for c in group])
                err = None
            except Exception as exc:
                texts, per, err = [""] * len(group), None, repr(exc)
            for c, t in zip(group, texts):
                results.append({"id": c["id"], "lang": lang, "input": field, "text": t,
                                "total_ms": None if per is None else round(per, 1), "error": err})
    short_rows = []
    for item in short:
        row = {"lang": item["lang"], "in": item["hyp"], "text": "", "error": None}
        try:
            row["text"] = models[item["lang"]].translate([item["hyp"]])[0]
        except Exception as exc:
            row["error"] = repr(exc)
        short_rows.append(row)

    by_id = {(c["id"], c["lang"]): c for c in clips}
    table = {}
    for lang in ("en", "pt"):
        for field in ("ref", "hyp"):
            rows = [r for r in results if r["lang"] == lang and r["input"] == field]
            table[(lang, field)] = chrf([r["text"] for r in rows],
                                        [by_id[(r["id"], r["lang"])]["target_ref"] for r in rows])
    print("chrF vs target_ref")
    print("direction  input  chrF")
    for (lang, field), v in table.items():
        print(f"{lang}->{'pt' if lang == 'en' else 'en'}  {field}  {v}")

    notes = (
        f"Beam {BEAM}, max_decoding_length 256, intra_threads={args.threads}, inter_threads=1, "
        f"batch 16 in the results pass. en->pt prefix token {TARGET_TOKEN} (model card: valid "
        "labels >>pob<< >>por<<). Tokenizing with each model's source.spm/target.spm, </s> appended. "
        f"pt->en chosen {chosen} by chrF on pt ref; losers chrF: {json.dumps(losers)}. "
        f"Hub revisions: {json.dumps(REVISIONS)}; weights SHA256 matched Hub lfs.oid. "
        "Converted with ct2-transformers-converter --quantization int8.")
    doc = {
        "engine": "opus-mt-tc-big",
        "model": f"Helsinki-NLP/{EN_PT} + Helsinki-NLP/{chosen}",
        "device": "cpu",
        "runtime": f"ctranslate2 {ctranslate2.__version__} int8",
        "threads": args.threads,
        "model_bytes": dir_bytes(root, EN_PT) + dir_bytes(root, chosen),
        "load_ms": load_ms,
        "notes": notes,
        "results": results,
        "short": short_rows,
        "latency": latency_pass(models, clips),
    }
    out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf8")
    print("rows: results", len(results), "short", len(short_rows), "latency", len(doc["latency"]))
    print("latency median ms en->pt", med(doc["latency"], "en"), "pt->en", med(doc["latency"], "pt"))


if __name__ == "__main__":
    main()
