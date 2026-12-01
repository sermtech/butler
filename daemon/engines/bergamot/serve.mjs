/* The live translator's engine child (docs/live-translator.md 18.6.5).

    node daemon/engines/bergamot/serve.mjs --models <dir>

Ported from `test/manual/spike_translator_bergamot.mjs --serve`; no bake
code. Runs Mozilla's Firefox Translations models (Bergamot, Marian, int8)
through `@browsermt/bergamot-translator` 0.4.9's WebAssembly worker, driven
as a worker_threads Worker. `<dir>` is what `scripts/fetch-bergamot.py`
writes (`models/bergamot/`): `engine/` (the worker with ONE Node patch,
readFile(url.pathname) -> fileURLToPath(url) for Windows paths, plus a
package.json that says `commonjs`), `en-pt/` and `pt-en/`.

Protocol (JSON lines; `daemon/translator.py` `Engine` is the other side):
- stdout `{"ready": true}` once, after both directions load;
- then one request per stdin line `{"id", "text", "src", "tgt"}` and one
  answer per request, IN ORDER: `{"id", "text", "ms", "error": null|".."}`;
- diagnostics on stderr only. The worker's own console output goes to
  stderr too, so nothing but protocol lines ever reaches stdout.
The engine is single threaded: requests run one at a time. Stdin closing
ends the process; a worker error or a missing file exits non-zero.
*/
import { Worker } from "node:worker_threads";
import { readFileSync, existsSync } from "node:fs";
import { join, resolve } from "node:path";
import { createInterface } from "node:readline";

const args = process.argv.slice(2);
const at = args.indexOf("--models");
if (at < 0 || !args[at + 1]) {
  console.error("usage: serve.mjs --models <dir>");
  process.exit(2);
}
const MODELS = resolve(args[at + 1]);           // Worker refuses a bare relative path
const PAIRS = {
  en: { from: "en", to: "pt", dir: "en-pt", tag: "enpt" },
  pt: { from: "pt", to: "en", dir: "pt-en", tag: "pten" },
};

const WORKER = join(MODELS, "engine", "translator-worker.js");
const pairFiles = (p) => {
  const d = join(MODELS, p.dir);
  return { vocab: join(d, `vocab.${p.tag}.spm`), model: join(d, `model.${p.tag}.intgemm.alphas.bin`),
    lex: join(d, `lex.50.50.${p.tag}.s2t.bin`) };
};
const needed = [WORKER, ...Object.values(PAIRS).flatMap((p) => Object.values(pairFiles(p)))];
const missing = needed.filter((p) => !existsSync(p));
if (missing.length) {
  console.error(`missing ${missing.join(", ")}; run python -X utf8 scripts/fetch-bergamot.py`);
  process.exit(2);
}

const worker = new Worker(WORKER, { stdout: true, stderr: true });
worker.stdout.pipe(process.stderr);
worker.stderr.pipe(process.stderr);
let nextId = 1;
const pending = new Map();
worker.on("message", ({ id, result, error }) => {
  const p = pending.get(id);
  if (!p) {
    console.error(`the worker answered unknown call ${id}`);
    process.exit(2);
  }
  pending.delete(id);
  if (error) p.reject(new Error(error.message));
  else p.resolve(result);
});
worker.on("error", (e) => { console.error("worker error", e); process.exit(2); });
worker.on("exit", (code) => { console.error(`worker exited with code ${code}`); process.exit(code || 2); });
const rpc = (name, ...a) => new Promise((resolve, reject) => {
  const id = nextId++;
  pending.set(id, { resolve, reject });
  worker.postMessage({ id, name, args: a });
});

const buf = (p) => {
  const b = readFileSync(p);
  return b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength);
};

const t0 = performance.now();
let modelBytes = 0;
await rpc("initialize", { useNativeIntGemm: false, cacheSize: 0 });
for (const p of Object.values(PAIRS)) {
  const f = pairFiles(p);
  const vocab = buf(f.vocab);
  const files = { model: buf(f.model), shortlist: buf(f.lex), vocabs: [vocab, vocab] };
  modelBytes += files.model.byteLength + files.shortlist.byteLength + vocab.byteLength;
  await rpc("loadTranslationModel", { from: p.from, to: p.to }, files);
}
console.error(`bergamot loaded in ${(performance.now() - t0).toFixed(0)} ms, ${modelBytes} bytes`);

async function tr(lang, text) {
  const p = PAIRS[lang];
  const start = performance.now();
  try {
    const r = await rpc("translate", { models: [{ from: p.from, to: p.to }], texts: [{ text, html: false }] });
    return { text: r[0].target.text, ms: performance.now() - start, error: null };
  } catch (e) {
    return { text: "", ms: performance.now() - start, error: String(e.message || e) };
  }
}

const reply = (o) => process.stdout.write(JSON.stringify(o) + "\n");
reply({ ready: true });
let chain = Promise.resolve();                   // one request at a time, in order
const handle = async (line) => {
  let req;
  try { req = JSON.parse(line); } catch (e) { return reply({ id: null, text: "", ms: 0, error: `bad request: ${e.message}` }); }
  if (!Object.hasOwn(PAIRS, req.src) || PAIRS[req.src].to !== req.tgt) {
    return reply({ id: req.id, text: "", ms: 0, error: `unsupported pair ${req.src}->${req.tgt}` });
  }
  const r = await tr(req.src, String(req.text));
  reply({ id: req.id, text: r.text, ms: Math.round(r.ms * 10) / 10, error: r.error });
};
const rl = createInterface({ input: process.stdin });
rl.on("line", (line) => { if (line.trim()) chain = chain.then(() => handle(line)); });
rl.on("close", () => chain.then(() => { worker.removeAllListeners("exit"); return worker.terminate(); }));
