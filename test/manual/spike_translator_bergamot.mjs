/* Offline translation bake-off, engine "bergamot" on Node (docs/live-translator.md 9.3).

Not a test -- nothing asserts, and `manual/` is excluded by `pytest.ini`.

    node test/manual/spike_translator_bergamot.mjs --data E:/Butler-Spike/translator
        --out E:/Butler-Spike/translator/bake/bergamot-node.json [--latency-only]

Runs Mozilla's Firefox Translations models (Bergamot, Marian, int8) through the
SAME WebAssembly engine the browser page uses
(`spike_translator_bergamot.html`): `@browsermt/bergamot-translator` 0.4.9
`worker/translator-worker.js` + `bergamot-translator-worker.wasm`, copied
to `<data>/models/bergamot/engine/` with ONE Node-only patch (readFile(url.pathname) -> fileURLToPath(url), Windows paths) plus a package.json that says
`commonjs`, because the npm package declares ESM and the worker uses require.
The worker is driven as a worker_threads Worker; one translate call per phrase.

Reads `<data>/audio.json`, writes the contract JSON of
`<data>/bake/CONTRACT.md`. `--latency-only` rewrites only `latency` of an
existing out file. `--threads` is accepted and ignored: this build is single
threaded (no pthreads, no SIMD intgemm; the gemm is the in-wasm fallback).
Standalone: no daemon import.

    node test/manual/spike_translator_bergamot.mjs --data E:/Butler-Spike/translator --serve

`--serve` is the try-it app's child process (`spike_translator_app.py`): it
loads both directions once, writes `{"ready": true}` on stdout, then reads one
JSON request per line on stdin, `{"id":..,"text":..,"src":"en"|"pt","tgt":..}`,
and answers one line each, in order: `{"id":..,"text":..,"ms":..,"error":null|".."}`.
Diagnostics go to stderr. The engine is single threaded, so requests run one
at a time.
*/
import { Worker } from "node:worker_threads";
import { readFileSync, writeFileSync, existsSync } from "node:fs";
import { join } from "node:path";
import { createInterface } from "node:readline";

const args = process.argv.slice(2);
const opt = (name, def) => {
  const i = args.indexOf(name);
  return i < 0 ? def : args[i + 1];
};
const DATA = opt("--data", "E:/Butler-Spike/translator");
const OUT = opt("--out", join(DATA, "bake", "bergamot-node.json"));
const LATENCY_ONLY = args.includes("--latency-only");
const SERVE = args.includes("--serve");
const MODELS = join(DATA, "models", "bergamot");
const PAIRS = {
  en: { from: "en", to: "pt", dir: "en-pt", tag: "enpt" },
  pt: { from: "pt", to: "en", dir: "pt-en", tag: "pten" },
};

const worker = new Worker(join(MODELS, "engine", "translator-worker.js"));
let nextId = 1;
const pending = new Map();
worker.on("message", ({ id, result, error }) => {
  const p = pending.get(id);
  pending.delete(id);
  if (error) p.reject(new Error(error.message));
  else p.resolve(result);
});
worker.on("error", (e) => { console.error("worker error", e); process.exit(2); });
const rpc = (name, ...a) => new Promise((resolve, reject) => {
  const id = nextId++;
  pending.set(id, { resolve, reject });
  worker.postMessage({ id, name, args: a });
});

const buf = (p) => {
  const b = readFileSync(p);
  return b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength);
};

let modelBytes = 0;
async function loadModels() {
  const t0 = performance.now();
  await rpc("initialize", { useNativeIntGemm: false, cacheSize: 0 });
  for (const p of Object.values(PAIRS)) {
    const d = join(MODELS, p.dir);
    const vocab = buf(join(d, `vocab.${p.tag}.spm`));
    const files = { model: buf(join(d, `model.${p.tag}.intgemm.alphas.bin`)),
      shortlist: buf(join(d, `lex.50.50.${p.tag}.s2t.bin`)), vocabs: [vocab, vocab] };
    modelBytes += files.model.byteLength + files.shortlist.byteLength + vocab.byteLength;
    await rpc("loadTranslationModel", { from: p.from, to: p.to }, files);
  }
  return performance.now() - t0;
}

async function tr(lang, text) {
  const p = PAIRS[lang];
  const t0 = performance.now();
  try {
    const r = await rpc("translate", { models: [{ from: p.from, to: p.to }], texts: [{ text, html: false }] });
    return { text: r[0].target.text, total_ms: performance.now() - t0, error: null };
  } catch (e) {
    return { text: "", total_ms: performance.now() - t0, error: String(e.message || e) };
  }
}

async function latencyPass(clips) {
  for (const lang of ["en", "pt"]) for (const c of clips.filter((c) => c.lang === lang).slice(0, 3)) await tr(lang, c.hyp);
  const rows = [];
  for (const lang of ["en", "pt"]) {
    for (const c of clips.filter((c) => c.lang === lang).slice(0, 25)) {
      const r = await tr(lang, c.hyp);
      rows.push({ lang, total_ms: r.total_ms, chars_out: r.text.length, error: r.error });
    }
  }
  return rows;
}

const loadMs = await loadModels();
if (SERVE) {
  console.error(`bergamot loaded in ${loadMs.toFixed(0)} ms, ${modelBytes} bytes`);
  const reply = (o) => process.stdout.write(JSON.stringify(o) + "\n");
  reply({ ready: true });
  let chain = Promise.resolve();                 // one request at a time, in order
  const handle = async (line) => {
    let req;
    try { req = JSON.parse(line); } catch (e) { return reply({ id: null, text: "", ms: 0, error: `bad request: ${e.message}` }); }
    const dir = req.src === "en" && req.tgt === "pt" ? "en" : req.src === "pt" && req.tgt === "en" ? "pt" : null;
    if (!dir) return reply({ id: req.id, text: "", ms: 0, error: `unsupported pair ${req.src}->${req.tgt}` });
    const r = await tr(dir, String(req.text));
    reply({ id: req.id, text: r.text, ms: Math.round(r.total_ms * 10) / 10, error: r.error });
  };
  const rl = createInterface({ input: process.stdin });
  rl.on("line", (line) => { if (line.trim()) chain = chain.then(() => handle(line)); });
  rl.on("close", () => chain.then(() => worker.terminate()));
} else {
const audio = JSON.parse(readFileSync(join(DATA, "audio.json"), "utf8"));
console.log(`loaded in ${loadMs.toFixed(0)} ms, ${modelBytes} bytes`);

let out;
if (LATENCY_ONLY) {
  if (!existsSync(OUT)) throw new Error(`--latency-only needs an existing ${OUT}`);
  out = JSON.parse(readFileSync(OUT, "utf8"));
  out.latency = await latencyPass(audio.clips);
} else {
  const latency = await latencyPass(audio.clips);
  const short = [];
  for (const s of audio.short) {
    const r = await tr(s.lang, s.hyp);
    short.push({ lang: s.lang, in: s.hyp, text: r.text, error: r.error });
  }
  const results = [];
  for (const c of audio.clips) {
    for (const input of ["ref", "hyp"]) {
      const r = await tr(c.lang, c[input]);
      results.push({ id: c.id, lang: c.lang, input, text: r.text, total_ms: r.total_ms, error: r.error });
    }
  }
  out = {
    engine: "bergamot",
    model: "Mozilla Firefox Translations base-memory en-pt (retrain_hr_fix_names_Vnb0RUXTTd67hR-oLHM3eg) + pt-en (retrain_hr_drxrs5bGSsOWvfK9lyZISw)",
    device: "node-wasm",
    runtime: `@browsermt/bergamot-translator 0.4.9 wasm, node ${process.version}, int8shiftAlphaAll, in-wasm fallback gemm, single thread`,
    threads: 1,
    model_bytes: modelBytes,
    load_ms: Math.round(loadMs),
    notes: "beam-size 1 (engine default), shortlist lex.50.50, html false, one translate call per phrase, cacheSize 0.",
    results, short, latency,
  };
}
writeFileSync(OUT, JSON.stringify(out, null, 1));
const med = (a) => { const s = [...a].sort((x, y) => x - y); return s[s.length >> 1]; };
for (const lang of ["en", "pt"]) {
  const v = out.latency.filter((r) => r.lang === lang).map((r) => r.total_ms);
  console.log(`latency ${lang}: n=${v.length} median ${med(v).toFixed(1)} ms`);
}
console.log(`wrote ${OUT}: results=${out.results.length} short=${out.short.length} latency=${out.latency.length}`);
await worker.terminate();
}
