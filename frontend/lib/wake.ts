"use client";

// "Hey Vero": an on-device wake word detector. While it's on, the microphone audio stays in
// this tab: three small ONNX models (openWakeWord's melspectrogram and speech embedding, and
// the operator's own "Hey Vero" model) score it here, in WebAssembly. Nothing is sent
// anywhere until they hear the wake word; then only the last two seconds go to the server's
// speech service, to double-check that "Vero" was really said.
//
// The steps follow openWakeWord's streaming preprocessor: 16 kHz audio (16-bit scale) in
// 80 ms chunks of 1280 samples; each chunk (with 480 samples of context) gives 8 mel frames,
// transformed x / 10 + 2; every chunk, the last 76 mel frames give one 96-value embedding;
// the last 16 embeddings are the wake model's input, and its output is a score in 0..1.

import type { InferenceSession, Tensor } from "onnxruntime-web";
import { downsample, encodeWav } from "@/lib/voice";

const RATE = 16_000;
const CHUNK = 1280; // 80 ms
const CONTEXT = 480; // 3 hops of 160 samples before the chunk
const MEL_BINS = 32;
const MEL_WINDOW = 76;
const EMB = 96;
const FEATURES = 16;
const WARMUP = 5; // openWakeWord ignores the first predictions after a reset
const CLIP_SECONDS = 2;
export const THRESHOLD = 0.5;
// "High" sensitivity (Settings > Voice): for voices the model scores lower, such as accents
// its synthetic training voices didn't have. The server still checks each wake for "Vero".
export const HIGH_SENSITIVITY_THRESHOLD = 0.25;

type Ort = typeof import("onnxruntime-web");

type Sessions = { ort: Ort; mel: InferenceSession; emb: InferenceSession; wake: InferenceSession };

let loading: Promise<Sessions> | null = null;

/** Loads the runtime and the three models once per page (the wasm is ~15 MB, cached). */
async function load(): Promise<Sessions> {
  loading ??= (async () => {
    const ort = await import("onnxruntime-web/wasm");
    ort.env.wasm.wasmPaths = { wasm: "/vendor/ort/ort-wasm-simd-threaded.wasm" };
    ort.env.wasm.numThreads = 1; // no SharedArrayBuffer / cross-origin isolation needed
    ort.env.wasm.proxy = false;
    const model = async (url: string, init?: RequestInit) => {
      const res = await fetch(url, { credentials: "same-origin", ...init });
      if (!res.ok) throw new Error(`Couldn't load ${url} (${res.status})`);
      return ort.InferenceSession.create(new Uint8Array(await res.arrayBuffer()), { executionProviders: ["wasm"] });
    };
    const [mel, emb, wake] = await Promise.all([
      model("/wake/melspectrogram.onnx"),
      model("/wake/embedding_model.onnx"),
      model("/api/voice/wake-model", { cache: "no-cache" }),
    ]);
    return { ort, mel, emb, wake };
  })().catch((err) => {
    loading = null;
    throw err;
  });
  return loading;
}

/** The scoring pipeline, without the microphone: push 16 kHz audio, get scores. */
export class WakePipeline {
  private raw = new Float32Array(0); // the last CHUNK + CONTEXT samples
  private pending: number[] = [];
  private mel: Float32Array[] = Array.from({ length: MEL_WINDOW }, () => new Float32Array(MEL_BINS).fill(1));
  private emb: Float32Array[] = [];
  private predictions = 0;

  constructor(private readonly s: Sessions) {}

  reset(): void {
    this.raw = new Float32Array(0);
    this.pending = [];
    this.mel = Array.from({ length: MEL_WINDOW }, () => new Float32Array(MEL_BINS).fill(1));
    this.emb = [];
    this.predictions = 0;
  }

  /** `audio`: 16 kHz samples in -1..1. Returns the scores of the chunks it completed. */
  async push(audio: Float32Array): Promise<number[]> {
    for (let i = 0; i < audio.length; i++) this.pending.push(Math.max(-1, Math.min(1, audio[i])) * 32767);
    const scores: number[] = [];
    while (this.pending.length >= CHUNK) {
      const chunk = Float32Array.from(this.pending.splice(0, CHUNK));
      const score = await this.step(chunk);
      if (score !== null) scores.push(score);
    }
    return scores;
  }

  private async step(chunk: Float32Array): Promise<number | null> {
    const { ort, mel, emb, wake } = this.s;
    const joined = new Float32Array(this.raw.length + chunk.length);
    joined.set(this.raw);
    joined.set(chunk, this.raw.length);
    this.raw = joined.slice(-(CHUNK + CONTEXT));

    const melIn = new ort.Tensor("float32", this.raw, [1, this.raw.length]);
    const melOut = (await mel.run({ [mel.inputNames[0]]: melIn }))[mel.outputNames[0]] as Tensor;
    const spec = melOut.data as Float32Array; // [frames, 1, n, 32] -> n frames of 32
    for (let f = 0; f + MEL_BINS <= spec.length; f += MEL_BINS) {
      const row = new Float32Array(MEL_BINS);
      for (let b = 0; b < MEL_BINS; b++) row[b] = spec[f + b] / 10 + 2;
      this.mel.push(row);
    }
    this.mel = this.mel.slice(-MEL_WINDOW);

    const window = new Float32Array(MEL_WINDOW * MEL_BINS);
    this.mel.forEach((row, i) => window.set(row, i * MEL_BINS));
    const embIn = new ort.Tensor("float32", window, [1, MEL_WINDOW, MEL_BINS, 1]);
    const embOut = (await emb.run({ [emb.inputNames[0]]: embIn }))[emb.outputNames[0]] as Tensor;
    this.emb.push(Float32Array.from(embOut.data as Float32Array).slice(0, EMB));
    if (this.emb.length > FEATURES) this.emb.shift();
    if (this.emb.length < FEATURES) return null;

    const feats = new Float32Array(FEATURES * EMB);
    this.emb.forEach((e, i) => feats.set(e, i * EMB));
    const wakeIn = new ort.Tensor("float32", feats, [1, FEATURES, EMB]);
    const out = (await wake.run({ [wake.inputNames[0]]: wakeIn }))[wake.outputNames[0]] as Tensor;
    this.predictions += 1;
    if (this.predictions <= WARMUP) return 0;
    return Number((out.data as Float32Array)[0]) || 0;
  }
}

/** Was the wake word in this transcript? Lenient on how a speech service spells "Vero". */
export function heardVero(text: string): boolean {
  return /\b(vero|veroh|vera|viro|varo|bero|vehro|veero|verro|verra|vira|virro|vearo|viero|vairo|veru|verou|vehru|viru|beero|bureau)\b/i.test(text);
}

type ListenerEvents = {
  /** The model heard the wake word: `clip` is the last two seconds (16 kHz WAV). */
  onWake: (clip: Blob) => void;
  onError: (message: string) => void;
};

/** The microphone side: open while listening, closed (indicator off) when stopped. */
export class WakeListener {
  private stream: MediaStream | null = null;
  private ctx: AudioContext | null = null;
  private node: ScriptProcessorNode | null = null;
  private pipeline: WakePipeline | null = null;
  private queue: Float32Array[] = [];
  private busy = false;
  private recent: Float32Array[] = [];
  private quietUntil = 0;
  private stopped = true;
  /** The score that counts as a wake: THRESHOLD, or lower for "High" sensitivity. */
  threshold = THRESHOLD;

  constructor(private readonly events: ListenerEvents) {}

  get listening(): boolean {
    return !this.stopped;
  }

  async start(): Promise<boolean> {
    if (!this.stopped) return true;
    this.stopped = false;
    try {
      const sessions = await load();
      if (this.stopped) return false;
      this.pipeline ??= new WakePipeline(sessions);
      this.pipeline.reset();
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
      });
      if (this.stopped) {
        this.stream.getTracks().forEach((t) => t.stop());
        this.stream = null;
        return false;
      }
      this.ctx = new AudioContext();
      await this.ctx.resume();
      const rate = this.ctx.sampleRate;
      const src = this.ctx.createMediaStreamSource(this.stream);
      // ScriptProcessor, as in lib/voice.ts: an AudioWorklet module needs a script URL the
      // strict CSP doesn't allow.
      this.node = this.ctx.createScriptProcessor(4096, 1, 1);
      this.node.onaudioprocess = (e) => {
        const audio = downsample(new Float32Array(e.inputBuffer.getChannelData(0)), rate, RATE);
        this.recent.push(audio);
        let n = this.recent.reduce((a, c) => a + c.length, 0);
        while (n - this.recent[0].length >= CLIP_SECONDS * RATE) n -= this.recent.shift()!.length;
        this.queue.push(audio);
        if (this.queue.length > 12) this.queue.shift(); // a slow device drops old audio, never lags
        void this.drain();
      };
      src.connect(this.node);
      this.node.connect(this.ctx.destination); // outputs silence; needed for onaudioprocess
      this.quietUntil = Date.now() + 1000;
      return true;
    } catch (err) {
      const denied = err instanceof DOMException && (err.name === "NotAllowedError" || err.name === "NotFoundError");
      this.stop();
      this.events.onError(
        denied
          ? "The microphone isn't available. Check the browser's permission for this site."
          : "“Hey Vero” couldn't start on this device.",
      );
      return false;
    }
  }

  private async drain(): Promise<void> {
    if (this.busy || !this.pipeline) return;
    this.busy = true;
    try {
      while (this.queue.length && !this.stopped) {
        const scores = await this.pipeline.push(this.queue.shift()!);
        if (this.stopped) break;
        if (Date.now() >= this.quietUntil && scores.some((s) => s >= this.threshold)) {
          this.quietUntil = Date.now() + 2500;
          const total = this.recent.reduce((a, c) => a + c.length, 0);
          const clip = new Float32Array(total);
          let o = 0;
          for (const c of this.recent) {
            clip.set(c, o);
            o += c.length;
          }
          this.pipeline.reset();
          this.events.onWake(encodeWav(clip, RATE));
        }
      }
    } catch {
      this.stop();
      this.events.onError("“Hey Vero” stopped: the detector failed on this device.");
    } finally {
      this.busy = false;
    }
  }

  /** Closes the microphone completely. */
  stop(): void {
    this.stopped = true;
    this.queue = [];
    this.recent = [];
    this.node?.disconnect();
    this.stream?.getTracks().forEach((t) => t.stop());
    void this.ctx?.close();
    this.node = null;
    this.stream = null;
    this.ctx = null;
  }
}

/** A short two-note chime: Vero heard you. */
export function chime(): void {
  try {
    const ctx = new AudioContext();
    const t = ctx.currentTime;
    [660, 880].forEach((f, i) => {
      const o = ctx.createOscillator();
      const g = ctx.createGain();
      o.frequency.value = f;
      g.gain.setValueAtTime(0.0001, t + i * 0.12);
      g.gain.exponentialRampToValueAtTime(0.15, t + i * 0.12 + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t + i * 0.12 + 0.18);
      o.connect(g).connect(ctx.destination);
      o.start(t + i * 0.12);
      o.stop(t + i * 0.12 + 0.2);
    });
    setTimeout(() => void ctx.close(), 600);
  } catch {
    /* no sound available: the call screen still opens */
  }
}
