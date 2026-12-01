// Speech detector for the translator view -- Silero VAD v5 on the page's
// onnxruntime-web 1.18 (docs/live-translator.md 18.6.7; interface frozen in
// 18.6.12). It says only "speech has started": it decides no end (AC-111).
//
// The model call is vad-web 0.0.31's (models/silero.js), the copy the spike
// measured:
//   - 16 kHz mono, 512-sample (32 ms) windows; each window is prefixed with
//     the last 64 samples of the previous one, so the input is [1, 576].
//   - inputs `input` (float32), `state` (float32 [2, 1, 128]) and `sr`
//     (int64 16000); outputs `output` (the speech score) and `stateN`.
// Measured on 1.18 in headless Chrome, 2026-11-24: loads on ort-wasm.wasm
// and ort-wasm-simd.wasm; max score 0.012 on 2 s of digital silence, 0.999 on
// a FLEURS clip; about 0.25 ms per window [MEASURED-SPIKE].
//
// `ort` is the page's global, passed in: this module imports no runtime and
// never touches `ort.env` (index.html configures it). ONE session per detector;
// the caller creates detectors one after another, as wake.js does (iOS).

const SAMPLE_RATE = 16000;
const WINDOW = 512;
const CONTEXT = 64;
const STATE_DIMS = [2, 1, 128];
const STATE_SIZE = 2 * 1 * 128;
const SAMPLES_PER_MS = SAMPLE_RATE / 1000;
const INPUTS = ['input', 'state', 'sr'];
const OUTPUTS = ['output', 'stateN'];

function concat(a, b) {
  const out = new Float32Array(a.length + b.length);
  out.set(a, 0);
  out.set(b, a.length);
  return out;
}

export async function createSpeechDetector({ ort, modelUrl, threshold, minSpeechMs, onFire }) {
  if (!ort || !ort.InferenceSession || !ort.Tensor) {
    throw new Error('speech detector: no onnxruntime (`ort`) was passed in');
  }
  if (typeof modelUrl !== 'string' || modelUrl === '') {
    throw new Error('speech detector: modelUrl must be a non-empty string');
  }
  if (!(typeof threshold === 'number' && threshold > 0 && threshold <= 1)) {
    throw new Error(`speech detector: threshold (${threshold}) must be in (0, 1]`);
  }
  if (!(typeof minSpeechMs === 'number' && minSpeechMs >= 0)) {
    throw new Error(`speech detector: minSpeechMs (${minSpeechMs}) must be a number >= 0`);
  }
  if (typeof onFire !== 'function') {
    throw new Error('speech detector: onFire must be a function');
  }

  const session = await ort.InferenceSession.create(modelUrl, { executionProviders: ['wasm'] });
  const names = (list) => list.slice().sort().join(',');
  if (names(session.inputNames) !== names(INPUTS) || names(session.outputNames) !== names(OUTPUTS)) {
    await session.release();
    throw new Error(`speech detector: ${modelUrl} is not Silero v5 (inputs ${session.inputNames}, `
      + `outputs ${session.outputNames}; expected ${INPUTS} -> ${OUTPUTS})`);
  }

  const minSpeechSamples = minSpeechMs * SAMPLES_PER_MS;
  const sr = new ort.Tensor('int64', BigInt64Array.from([BigInt(SAMPLE_RATE)]), []);
  let state = new ort.Tensor('float32', new Float32Array(STATE_SIZE), STATE_DIMS);
  let context = new Float32Array(CONTEXT);
  let pending = new Float32Array(0);
  let speechSamples = 0;   // consecutive samples whose window scored >= threshold
  let armed = true;
  let released = false;

  async function scoreWindow(win) {
    const input = new Float32Array(CONTEXT + WINDOW);
    input.set(context, 0);
    input.set(win, CONTEXT);
    context = win.slice(WINDOW - CONTEXT);
    const out = await session.run({
      input: new ort.Tensor('float32', input, [1, CONTEXT + WINDOW]),
      state,
      sr,
    });
    if (!out.stateN || !out.output || out.output.data.length < 1) {
      throw new Error('speech detector: the model returned no score or state');
    }
    state = out.stateN;
    return out.output.data[0];
  }

  async function pushImpl(frame) {
    pending = pending.length === 0 ? frame.slice() : concat(pending, frame);
    let offset = 0;
    while (pending.length - offset >= WINDOW) {
      const score = await scoreWindow(pending.subarray(offset, offset + WINDOW));
      offset += WINDOW;
      speechSamples = score >= threshold ? speechSamples + WINDOW : 0;
      if (armed && speechSamples > 0 && speechSamples >= minSpeechSamples) {
        armed = false;
        onFire(score);
      }
    }
    pending = offset > 0 ? pending.slice(offset) : pending;
  }

  // Serialize overlapping pushes (the microphone emits frames continuously).
  let chain = Promise.resolve();
  function push(frame) {
    if (released) return Promise.reject(new Error('speech detector: push after release'));
    if (!(frame instanceof Float32Array)) {
      return Promise.reject(new TypeError('speech detector: frame must be a Float32Array'));
    }
    const run = chain.then(() => pushImpl(frame));
    chain = run.catch(() => {});
    return run;
  }

  // A new fire needs a fresh minSpeechMs of speech counted from here.
  function rearm() {
    armed = true;
    speechSamples = 0;
  }

  // Frees the session once the push in flight has finished with it (iOS memory).
  function release() {
    released = true;
    return chain.then(() => session.release());
  }

  return { push, rearm, release };
}
