// Live transcription: the recording streams to Vero's server while you talk (16 kHz PCM
// over a WebSocket on this site), which passes it to the speech service and sends the
// words back as they are recognised. The full text is ready the moment you stop. Nothing
// is kept, and the speech service's key never reaches the browser. On any trouble the
// caller uploads the recording instead (the old way), so speech is never lost.

type Msg =
  | { type: "ready" }
  | { type: "partial"; text: string }
  | { type: "final"; text: string; kept?: boolean }
  | { type: "error"; message: string };

const MAX_QUEUED = 16_000 * 30; // samples held while connecting: 30 s

export class LiveTranscriber {
  private ws: WebSocket;
  private queue: Int16Array[] = [];
  private queued = 0;
  private ready = false;
  private commitAsked = false;
  private done = false;
  private failure: string | null = null;
  private result: Promise<string>;
  private settle!: { ok: (text: string) => void; fail: (why: string) => void };

  constructor(opts: { conversationId: string | null; onPartial: (text: string) => void }) {
    this.result = new Promise<string>((ok, fail) => {
      this.settle = { ok, fail: (why) => fail(new Error(why)) };
    });
    this.result.catch(() => undefined); // read through finish()
    const q = new URLSearchParams();
    if (opts.conversationId) q.set("conversation_id", opts.conversationId);
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    this.ws = new WebSocket(`${proto}//${location.host}/api/voice/live${q.size ? `?${q}` : ""}`);
    this.ws.binaryType = "arraybuffer";
    this.ws.onmessage = (e) => {
      if (typeof e.data !== "string") return;
      let m: Msg;
      try {
        m = JSON.parse(e.data) as Msg;
      } catch {
        return;
      }
      if (m.type === "ready") {
        this.ready = true;
        for (const pcm of this.queue) this.ws.send(pcm);
        this.queue = [];
        if (this.commitAsked) this.ws.send(JSON.stringify({ type: "commit" }));
      } else if (m.type === "partial") {
        if (!this.done) opts.onPartial(m.text);
      } else if (m.type === "final") {
        this.end(null, m.text);
      } else if (m.type === "error") {
        this.end(m.message || "Live transcription failed");
      }
    };
    this.ws.onerror = () => this.end("Live transcription isn't reachable");
    this.ws.onclose = () => this.end("Live transcription closed");
  }

  private end(failure: string | null, text = ""): void {
    if (this.done) return;
    this.done = true;
    this.queue = [];
    if (failure) {
      this.failure = failure;
      this.settle.fail(failure);
    } else this.settle.ok(text.trim());
    if (this.ws.readyState <= WebSocket.OPEN) this.ws.close();
  }

  get failed(): boolean {
    return this.failure !== null;
  }

  send(pcm: Int16Array): void {
    if (this.done || this.commitAsked) return;
    if (this.ready && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(pcm);
      return;
    }
    this.queued += pcm.length;
    if (this.queued > MAX_QUEUED) return this.end("Live transcription took too long to connect");
    this.queue.push(pcm);
  }

  /** You stopped talking: the full text, or an error (then upload the recording instead). */
  finish(timeoutMs = 6_000): Promise<string> {
    if (!this.done && !this.commitAsked) {
      this.commitAsked = true;
      if (this.ready && this.ws.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify({ type: "commit" }));
    }
    const timer = setTimeout(() => this.end("Live transcription took too long"), timeoutMs);
    return this.result.finally(() => clearTimeout(timer));
  }

  cancel(): void {
    if (this.done) return;
    if (this.ws.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify({ type: "cancel" }));
    this.end("cancelled");
  }
}
