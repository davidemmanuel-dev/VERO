// Voice mode in the browser: record (PCM -> 16 kHz WAV), detect speech by its energy,
// cut replies into sentences, and speak them one after another so the first sentence plays
// while the rest is still being written. Nothing here keeps audio: recordings live in memory
// until they are sent for transcription.

const TARGET_RATE = 16_000;

/** Little-endian 16-bit mono WAV. */
export function encodeWav(samples: Float32Array, rate = TARGET_RATE): Blob {
  const buf = new ArrayBuffer(44 + samples.length * 2);
  const v = new DataView(buf);
  const str = (o: number, s: string) => [...s].forEach((c, i) => v.setUint8(o + i, c.charCodeAt(0)));
  str(0, "RIFF");
  v.setUint32(4, 36 + samples.length * 2, true);
  str(8, "WAVE");
  str(12, "fmt ");
  v.setUint32(16, 16, true);
  v.setUint16(20, 1, true);
  v.setUint16(22, 1, true);
  v.setUint32(24, rate, true);
  v.setUint32(28, rate * 2, true);
  v.setUint16(32, 2, true);
  v.setUint16(34, 16, true);
  str(36, "data");
  v.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    v.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  return new Blob([buf], { type: "audio/wav" });
}

export function downsample(input: Float32Array, from: number, to = TARGET_RATE): Float32Array {
  if (from === to) return input;
  const ratio = from / to;
  const out = new Float32Array(Math.floor(input.length / ratio));
  for (let i = 0; i < out.length; i++) {
    const start = Math.floor(i * ratio);
    const end = Math.min(input.length, Math.floor((i + 1) * ratio));
    let sum = 0;
    for (let j = start; j < end; j++) sum += input[j];
    out[i] = sum / Math.max(1, end - start);
  }
  return out;
}

export function rms(frame: Float32Array): number {
  let s = 0;
  for (let i = 0; i < frame.length; i++) s += frame[i] * frame[i];
  return Math.sqrt(s / Math.max(1, frame.length));
}

/**
 * Energy-based voice activity detection with an adaptive noise floor: speech starts when the
 * level stays well above the room's background for a short while, and ends after a pause.
 */
export class Vad {
  noise = 0.005;
  speaking = false;
  private above = 0;
  private below = 0;
  private peak = 0; // the loudest the current utterance has been, slowly fading
  constructor(
    private readonly startMs = 120,
    private readonly endMs = 900,
    public sensitivity = 3.0,
  ) {}
  /** Feed one frame; returns "start", "end" or null. */
  push(level: number, frameMs: number): "start" | "end" | null {
    const threshold = Math.max(0.012, this.noise * this.sensitivity);
    if (!this.speaking) this.noise = this.noise * 0.97 + Math.min(level, 0.05) * 0.03; // learn the room
    // Once someone is talking, "quiet" is also relative to how loud they were: the noise
    // floor is frozen then, so a fan or TV above it would otherwise never count as a pause.
    this.peak = this.speaking || level > threshold ? Math.max(level, this.peak * 0.99) : 0;
    const bar = this.speaking ? Math.max(threshold, this.peak * 0.2) : threshold;
    if (level > bar) {
      this.above += frameMs;
      this.below = 0;
      if (!this.speaking && this.above >= this.startMs) {
        this.speaking = true;
        return "start";
      }
    } else {
      this.above = 0;
      if (this.speaking) {
        this.below += frameMs;
        if (this.below >= this.endMs) {
          this.speaking = false;
          this.below = 0;
          // What is left is the room: learn it at once, or it would start a new turn.
          this.noise = Math.max(this.noise, Math.min(level, 0.05));
          return "end";
        }
      }
    }
    return null;
  }
}

/** Streaming version of downsample(): frame after frame, nothing lost between frames. */
export class Resampler {
  private carry = new Float32Array(0);
  constructor(private readonly from: number, private readonly to = TARGET_RATE) {}
  push(frame: Float32Array): Int16Array {
    const input = new Float32Array(this.carry.length + frame.length);
    input.set(this.carry);
    input.set(frame, this.carry.length);
    const ratio = this.from / this.to;
    const n = Math.floor(input.length / ratio);
    const out = new Int16Array(n);
    for (let i = 0; i < n; i++) {
      const start = Math.floor(i * ratio);
      const end = Math.min(input.length, Math.floor((i + 1) * ratio));
      let sum = 0;
      for (let j = start; j < end; j++) sum += input[j];
      const v = Math.max(-1, Math.min(1, sum / Math.max(1, end - start)));
      out[i] = v < 0 ? v * 0x8000 : v * 0x7fff;
    }
    this.carry = input.slice(Math.floor(n * ratio));
    return out;
  }
}

type RecorderEvents = {
  onLevel?: (level: number) => void;
  onSpeech?: (e: "start" | "end") => void;
};

/** 16 kHz 16-bit PCM of the recording as it happens (live transcription). */
export type PcmSink = (pcm: Int16Array) => void;

/** Microphone capture as raw PCM. Opened only from a user action (see VoiceControls). */
export class PcmRecorder {
  private ctx: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private node: ScriptProcessorNode | null = null;
  private chunks: Float32Array[] = [];
  private preroll: Float32Array[] = [];
  private recording = false;
  private sink: { push: PcmSink; resampler: Resampler } | null = null;
  readonly vad = new Vad();
  rate = 48_000;

  constructor(private readonly events: RecorderEvents = {}) {}

  async open(): Promise<void> {
    if (this.stream) return;
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
    this.ctx = new AudioContext();
    await this.ctx.resume();
    this.rate = this.ctx.sampleRate;
    const src = this.ctx.createMediaStreamSource(this.stream);
    // ScriptProcessor (not an AudioWorklet): a worklet module would need a script URL the
    // app's strict CSP doesn't allow. 4096 frames is ~85 ms at 48 kHz.
    this.node = this.ctx.createScriptProcessor(4096, 1, 1);
    this.node.onaudioprocess = (e) => {
      const frame = new Float32Array(e.inputBuffer.getChannelData(0));
      const level = rms(frame);
      this.events.onLevel?.(level);
      const ms = (frame.length / this.rate) * 1000;
      const ev = this.vad.push(level, ms);
      if (this.recording) {
        this.chunks.push(frame);
        this.feed(frame);
      } else {
        this.preroll.push(frame);
        if (this.preroll.length > 4) this.preroll.shift(); // ~350 ms kept before speech starts
      }
      if (ev) this.events.onSpeech?.(ev);
    };
    src.connect(this.node);
    this.node.connect(this.ctx.destination); // required for onaudioprocess to run; outputs silence
  }

  get isOpen(): boolean {
    return this.stream !== null;
  }

  /** Also hand the recording out as 16 kHz PCM while it goes on (from start() to stop()). */
  start(withPreroll = false, sink?: PcmSink): void {
    this.chunks = withPreroll ? [...this.preroll] : [];
    this.sink = sink ? { push: sink, resampler: new Resampler(this.rate) } : null;
    for (const c of this.chunks) this.feed(c);
    this.recording = true;
  }

  private feed(frame: Float32Array): void {
    if (!this.sink) return;
    const pcm = this.sink.resampler.push(frame);
    if (pcm.length) this.sink.push(pcm);
  }

  get seconds(): number {
    return this.chunks.reduce((n, c) => n + c.length, 0) / this.rate;
  }

  /** The recording so far (for a live transcript), without stopping. */
  snapshot(): Blob {
    return this.wav(this.chunks);
  }

  stop(): Blob {
    this.recording = false;
    this.sink = null;
    const out = this.wav(this.chunks);
    this.chunks = [];
    return out;
  }

  private wav(chunks: Float32Array[]): Blob {
    const total = chunks.reduce((n, c) => n + c.length, 0);
    const all = new Float32Array(total);
    let o = 0;
    for (const c of chunks) {
      all.set(c, o);
      o += c.length;
    }
    return encodeWav(downsample(all, this.rate));
  }

  /** Turns the microphone off completely (the browser's recording indicator goes away). */
  close(): void {
    this.recording = false;
    this.sink = null;
    this.chunks = [];
    this.preroll = [];
    this.node?.disconnect();
    this.stream?.getTracks().forEach((t) => t.stop());
    void this.ctx?.close();
    this.node = null;
    this.stream = null;
    this.ctx = null;
  }
}

/** Markdown to something worth saying: no code, links read as their text, no symbols. */
export function toSpeakable(md: string): string {
  return md
    .replace(/```[\s\S]*?(```|$)/g, " ")
    .replace(/`([^`]*)`/g, "$1")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, " ")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/https?:\/\/\S+/g, " ")
    .replace(/^\s{0,3}(#{1,6}|>|[-*+]|\d+\.)\s+/gm, "")
    .replace(/[*_~#|]+/g, "")
    .replace(/\s+/g, " ");
}

/** Collects streamed text and hands out whole sentences as soon as they end. */
export class SentenceChunker {
  private buf = "";
  private inCode = false;
  push(text: string): string[] {
    this.buf += text;
    const out: string[] = [];
    for (;;) {
      // Don't cut inside a code block: wait for it to close (it's skipped when spoken).
      const fences = (this.buf.match(/```/g) ?? []).length;
      this.inCode = fences % 2 === 1;
      if (this.inCode) break;
      const m = /[\s\S]*?(?:[.!?](?=\s)|\n\n)/.exec(this.buf);
      const cut = m ? m[0].length : this.buf.length > 240 ? this.softCut() : 0;
      if (!cut) break;
      const piece = toSpeakable(this.buf.slice(0, cut)).trim();
      this.buf = this.buf.slice(cut);
      if (piece) out.push(piece);
    }
    return out;
  }
  private softCut(): number {
    const i = this.buf.lastIndexOf(", ", 220);
    return i > 40 ? i + 1 : this.buf.lastIndexOf(" ", 240) + 1 || 240;
  }
  flush(): string[] {
    const piece = toSpeakable(this.buf).trim();
    this.buf = "";
    return piece ? [piece] : [];
  }
}

type SpeakerMode = "server" | "browser";

/**
 * Speaks sentences in order. Server mode fetches each sentence's audio (the next one is
 * fetched while the current one plays) and plays it with Web Audio; browser mode uses
 * speechSynthesis with on-device voices only. stop() empties the queue at once.
 */
export class Speaker {
  private queue: string[] = [];
  private ctx: AudioContext | null = null;
  private source: AudioBufferSourceNode | null = null;
  private pending: Map<string, Promise<AudioBuffer | null>> = new Map();
  private ctrl = new AbortController();
  private playing = false;
  private generation = 0;
  // Loudness of what is playing, for the orb: server audio goes through an analyser;
  // speechSynthesis gives no audio, only word boundaries, so each word is a short swell.
  private analyser: AnalyserNode | null = null;
  private samples: Float32Array<ArrayBuffer> | null = null;
  private wordAt = 0;
  private wordSize = 0;

  private reported = -1;

  constructor(
    private readonly mode: SpeakerMode,
    private readonly fetchAudio: (text: string, signal: AbortSignal) => Promise<ArrayBuffer>,
    private readonly onSpeaking: (on: boolean) => void,
    /** Why Vero couldn't be heard (once per reply), so it never fails in silence. */
    private readonly onError: (message: string) => void = () => undefined,
  ) {}

  /** Call from a click or key press: browsers only allow sound after one. */
  unlock(): void {
    if (this.mode !== "server") return;
    this.ctx ??= new AudioContext();
    void this.ctx.resume();
  }

  private fail(message: string): void {
    if (this.reported === this.generation) return;
    this.reported = this.generation;
    this.onError(message);
  }

  /** Sound is allowed: the audio context runs (it starts suspended without a tap). */
  private async ready(): Promise<boolean> {
    this.ctx ??= new AudioContext();
    if (this.ctx.state === "running") return true;
    await Promise.race([this.ctx.resume().catch(() => undefined), new Promise((r) => setTimeout(r, 800))]);
    return (this.ctx.state as string) === "running";
  }

  say(sentences: string[]): void {
    if (!sentences.length) return;
    this.queue.push(...sentences);
    if (this.mode === "server") this.prefetch();
    if (!this.playing) void this.next();
  }

  /** How loud Vero is right now, about 0 to 0.3 (0 when silent). Cheap: call it per frame. */
  level(): number {
    if (!this.playing) return 0;
    if (this.mode === "server") {
      if (!this.analyser || !this.samples) return 0;
      this.analyser.getFloatTimeDomainData(this.samples);
      return rms(this.samples);
    }
    const now = performance.now();
    const since = now - this.wordAt;
    // Voices that report no word boundaries still get a speech-like flutter.
    if (since > 700) return 0.07 + 0.06 * Math.abs(Math.sin(now / 95) * Math.sin(now / 230));
    return this.wordSize * Math.exp(-since / 170) + 0.04;
  }

  get active(): boolean {
    return this.playing || this.queue.length > 0;
  }

  stop(): void {
    this.generation++;
    this.queue = [];
    this.pending.clear();
    this.ctrl.abort();
    this.ctrl = new AbortController();
    try {
      this.source?.stop();
    } catch {
      /* already stopped */
    }
    this.source = null;
    if (this.mode === "browser" && typeof speechSynthesis !== "undefined") speechSynthesis.cancel();
    if (this.playing) {
      this.playing = false;
      this.onSpeaking(false);
    }
  }

  private prefetch(): void {
    for (const s of this.queue.slice(0, 2)) {
      if (this.pending.has(s)) continue;
      const signal = this.ctrl.signal;
      this.pending.set(
        s,
        this.fetchAudio(s, signal)
          .then((buf) => {
            this.ctx ??= new AudioContext();
            return this.ctx.decodeAudioData(buf);
          })
          .catch((err: unknown) => {
            if (!signal.aborted) {
              const why = err instanceof Error && err.message ? err.message : "the speech service didn't answer";
              this.fail(`Vero couldn't speak: ${why}`);
            }
            return null;
          }),
      );
    }
  }

  private async next(): Promise<void> {
    const gen = this.generation;
    const text = this.queue.shift();
    if (text === undefined) {
      if (this.playing) {
        this.playing = false;
        this.onSpeaking(false);
      }
      return;
    }
    if (!this.playing) {
      this.playing = true;
      this.onSpeaking(true);
    }
    if (this.mode === "browser") await this.speakBrowser(text);
    else {
      this.prefetch();
      const audio = await this.pending.get(text);
      this.pending.delete(text);
      if (gen !== this.generation) return;
      if (audio && (await this.ready())) await this.play(audio);
      else if (audio) {
        // The browser is holding sound back until a tap: say so rather than hang.
        this.fail("Tap the screen once so Vero can speak (the browser blocked sound).");
        this.queue = [];
      }
    }
    if (gen === this.generation) void this.next();
  }

  private play(buffer: AudioBuffer): Promise<void> {
    return new Promise((resolve) => {
      const ctx = this.ctx!;
      const src = ctx.createBufferSource();
      src.buffer = buffer;
      if (!this.analyser) {
        this.analyser = ctx.createAnalyser();
        this.analyser.fftSize = 1024;
        this.analyser.connect(ctx.destination);
        this.samples = new Float32Array(this.analyser.fftSize);
      }
      src.connect(this.analyser);
      // onended can be lost (a context closed mid-play): never let the queue stall.
      const guard = setTimeout(() => resolve(), (buffer.duration + 1.5) * 1000);
      src.onended = () => {
        clearTimeout(guard);
        resolve();
      };
      this.source = src;
      src.start();
    });
  }

  private speakBrowser(text: string): Promise<void> {
    return new Promise((resolve) => {
      if (typeof speechSynthesis === "undefined") return resolve();
      const voice = localVoice();
      if (!voice) {
        this.fail("This device has no built-in voice for your language, so Vero can't read aloud here.");
        this.queue = [];
        return resolve();
      }
      const u = new SpeechSynthesisUtterance(text);
      u.voice = voice;
      u.onboundary = (e) => {
        if (e.name && e.name !== "word") return;
        this.wordAt = performance.now();
        this.wordSize = 0.12 + Math.random() * 0.1;
      };
      u.onend = () => resolve();
      u.onerror = () => resolve();
      speechSynthesis.speak(u);
    });
  }
}

/** Where this device's chosen voice is kept: voices differ from device to device. */
export const DEVICE_VOICE_KEY = "vero.deviceVoice";

/** The on-device voices, those in the page's language first. Some browsers also offer
 * cloud voices that send the text to the vendor; those are never listed or used. */
export function deviceVoices(): SpeechSynthesisVoice[] {
  if (typeof speechSynthesis === "undefined") return [];
  const lang = (navigator.language || "en").slice(0, 2).toLowerCase();
  const mine = (v: SpeechSynthesisVoice) => (v.lang.toLowerCase().startsWith(lang) ? 0 : 1);
  return speechSynthesis
    .getVoices()
    .filter((v) => v.localService)
    .sort((a, b) => mine(a) - mine(b) || a.name.localeCompare(b.name));
}

export function chosenDeviceVoice(): string | null {
  try {
    return localStorage.getItem(DEVICE_VOICE_KEY);
  } catch {
    return null;
  }
}

/** The voice picked in Settings (if it's still on this device), else an on-device voice
 * in the page's language, or none (then Vero doesn't speak). */
export function localVoice(): SpeechSynthesisVoice | null {
  const local = deviceVoices();
  const chosen = chosenDeviceVoice();
  const picked = chosen ? local.find((v) => v.voiceURI === chosen) : undefined;
  if (picked) return picked;
  const lang = (navigator.language || "en").slice(0, 2).toLowerCase();
  return local.find((v) => v.default && v.lang.toLowerCase().startsWith(lang)) ?? local.find((v) => v.lang.toLowerCase().startsWith(lang)) ?? null;
}
