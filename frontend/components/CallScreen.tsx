"use client";

// Call Vero: a full-screen, hands-free conversation in the current chat. The microphone is
// open while the call is (and only then); what you say is sent when you pause, Vero's reply
// is spoken, and talking over it interrupts. The screen is kept awake during the call;
// sending, deleting, paying and booking still wait for your approval on the screen, as in
// any chat. It ends with End call, Escape, or the media "stop" control.

import { useCallback, useEffect, useRef, useState } from "react";
import { type VoiceStatus } from "@/lib/api";
import { useVoiceInput } from "@/lib/useVoiceInput";
import Orb from "./Orb";

type Props = {
  status: VoiceStatus;
  conversationId: string | null;
  speaking: boolean;
  /** How loud Vero's voice is right now (read every frame by the orb). */
  speakingLevel?: () => number;
  /** Vero is writing a reply. */
  busy: boolean;
  /** Something waits for the user's approval on the screen. */
  waiting: boolean;
  lastHeard: string;
  lastReply: string;
  /** Started by a tap (sound and the microphone may start at once); else ask for one. */
  started: boolean;
  onStart: () => void;
  onTranscript: (text: string) => void;
  onInterrupt: () => void;
  onEnd: () => void;
  /** Hang up by itself after this many quiet seconds (a call "Hey Vero" started). */
  idleEnd?: number;
  /** A problem outside the call screen (e.g. Vero couldn't speak), shown here too. */
  problem?: string | null;
};

/** "Bye Vero", "that's all", "thanks, goodbye": hang up instead of sending it. */
export function isGoodbye(text: string): boolean {
  const t = text.toLowerCase().replace(/[^a-z' ]+/g, " ").replace(/\s+/g, " ").trim();
  if (!t || t.split(" ").length > 6) return false;
  return /^(ok(ay)? |thanks? (you )?|thank you )?(bye|goodbye|bye bye|that'?s all|that is all|that'?s it|end (the )?call|hang up)( vero| for now| then)*$/.test(t);
}

function clock(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m}:${s.toString().padStart(2, "0")}`;
}

function tail(text: string, n: number): string {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length > n ? `…${flat.slice(-n)}` : flat;
}

export default function CallScreen(p: Props) {
  const [muted, setMuted] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [seconds, setSeconds] = useState(0);
  const endRef = useRef<HTMLButtonElement>(null);
  const voice = useVoiceInput({
    status: p.status,
    conversationId: p.conversationId,
    speaking: p.speaking,
    interruptible: p.speaking || p.busy,
    onTranscript: (t) => (isGoodbye(t) ? endRef.current?.click() : p.onTranscript(t)),
    onInterrupt: p.onInterrupt,
    onError: setError,
  });
  const { listen, close } = voice;
  // The orb reads loudness every frame: Vero's voice while it speaks, else the microphone.
  const micLevel = useRef(0);
  useEffect(() => {
    micLevel.current = voice.level;
  }, [voice.level]);
  const { speaking, speakingLevel } = p;
  const orbLevel = useCallback(
    () => (speaking ? Math.min(1, (speakingLevel?.() ?? 0) * 5) : Math.min(1, micLevel.current * 8)),
    [speaking, speakingLevel],
  );

  // The microphone follows the call: open while it's on and not muted.
  useEffect(() => {
    if (!p.started || muted) {
      close();
      return;
    }
    let live = true;
    void listen().then((ok) => {
      if (live && ok) setError(null);
    });
    return () => {
      live = false;
    };
  }, [p.started, muted, listen, close]);
  useEffect(() => () => close(), [close]);

  useEffect(() => {
    if (!p.started) return;
    const t = window.setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => window.clearInterval(t);
  }, [p.started]);

  const end = useCallback(() => {
    close();
    p.onInterrupt();
    p.onEnd();
  }, [close, p]);

  // A call "Hey Vero" started ends by itself after a quiet spell (nobody talking, nothing
  // being written or spoken), so the microphone goes back to waiting for the wake word.
  const active = voice.recording || voice.transcribing || p.speaking || p.busy;
  const lastActive = useRef(0);
  useEffect(() => {
    lastActive.current = Date.now();
  }, [active, p.started, muted]);
  useEffect(() => {
    if (!p.idleEnd || !p.started) return;
    const limit = p.idleEnd * 1000;
    const t = window.setInterval(() => {
      if (!active && Date.now() - lastActive.current > limit) end();
    }, 1000);
    return () => window.clearInterval(t);
  }, [p.idleEnd, p.started, active, end]);

  // Keep the screen on during the call (where the browser allows it).
  useEffect(() => {
    if (!p.started) return;
    let lock: WakeLockSentinel | null = null;
    const take = () => {
      if (document.visibilityState !== "visible" || !("wakeLock" in navigator)) return;
      navigator.wakeLock
        .request("screen")
        .then((l) => (lock = l))
        .catch(() => undefined);
    };
    take();
    document.addEventListener("visibilitychange", take);
    return () => {
      document.removeEventListener("visibilitychange", take);
      void lock?.release().catch(() => undefined);
    };
  }, [p.started]);

  // The phone's media controls (lock screen, headset button) can end or mute the call.
  useEffect(() => {
    if (!p.started || !("mediaSession" in navigator)) return;
    const ms = navigator.mediaSession;
    try {
      ms.metadata = new MediaMetadata({ title: "Call with Vero", artist: "Vero" });
      ms.setActionHandler("stop", end);
      ms.setActionHandler("pause", () => setMuted(true));
      ms.setActionHandler("play", () => setMuted(false));
    } catch {
      // Not every browser has every action.
    }
    return () => {
      try {
        ms.metadata = null;
        for (const a of ["stop", "pause", "play"] as const) ms.setActionHandler(a, null);
      } catch {
        // as above
      }
    };
  }, [p.started, end]);

  useEffect(() => {
    endRef.current?.focus();
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") end();
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [end]);

  const state = !p.started
    ? "Ready"
    : muted
      ? "Muted"
      : voice.transcribing
        ? "Thinking…"
        : p.speaking
          ? "Vero is speaking"
          : p.busy
            ? "Thinking…"
            : voice.recording
              ? voice.interrupted
                ? "You interrupted Vero. Listening…"
                : "Listening…"
              : "Go ahead, I'm listening";
  const heard = voice.live || p.lastHeard;
  const big = "flex h-14 min-w-14 items-center justify-center rounded-full px-5 text-sm font-medium disabled:opacity-40";

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Call with Vero"
      className="fixed inset-0 z-50 flex flex-col items-center justify-between bg-[#060814] px-6 pb-[max(1.5rem,env(safe-area-inset-bottom))] pt-[max(1.5rem,env(safe-area-inset-top))] text-zinc-100"
    >
      <div className="flex w-full max-w-md items-center justify-between text-xs text-zinc-400">
        <span>Call with Vero</span>
        <span data-testid="call-clock">{p.started ? clock(seconds) : ""}</span>
      </div>

      <div className="flex flex-col items-center gap-6">
        <Orb
          state={p.speaking ? "speaking" : p.busy || voice.transcribing ? "thinking" : p.started && !muted ? "listening" : "idle"}
          level={orbLevel}
          className="h-52 w-52 sm:h-64 sm:w-64"
        />
        <p role="status" aria-live="polite" data-testid="call-state" className="text-lg font-medium text-white">
          {state}
        </p>
        {p.waiting && (
          <p className="rounded-xl border border-amber-400/30 bg-amber-500/10 px-3 py-2 text-center text-sm text-amber-100">
            Something waits for your approval. End the call to look at it.
          </p>
        )}
        {(error || p.problem) && (
          <p role="alert" className="max-w-md text-center text-sm text-red-300">
            {error || p.problem}
          </p>
        )}
      </div>

      <div className="w-full max-w-md space-y-4">
        <div className="space-y-1 text-sm" aria-label="Transcript">
          {heard && (
            <p className="text-zinc-400" data-testid="call-heard">
              <span className="text-zinc-500">You: </span>
              {tail(heard, 140)}
            </p>
          )}
          {p.lastReply && (
            <p className="text-zinc-200" data-testid="call-reply">
              <span className="text-zinc-500">Vero: </span>
              {tail(p.lastReply, 200)}
            </p>
          )}
        </div>
        {p.started ? (
          <div className="flex items-center justify-center gap-3">
            <button type="button" aria-pressed={muted} onClick={() => setMuted((m) => !m)} className={`${big} border border-white/15 bg-white/[0.06]`}>
              {muted ? "Unmute" : "Mute"}
            </button>
            <button type="button" disabled={!p.speaking && !p.busy} onClick={p.onInterrupt} className={`${big} border border-white/15 bg-white/[0.06]`}>
              Interrupt
            </button>
            <button ref={endRef} type="button" onClick={end} className={`${big} bg-red-600 text-white hover:bg-red-500`}>
              End call
            </button>
          </div>
        ) : (
          <div className="flex items-center justify-center gap-3">
            <button type="button" onClick={p.onStart} className={`${big} bg-emerald-600 text-white hover:bg-emerald-500`}>
              Start call
            </button>
            <button ref={endRef} type="button" onClick={end} className={`${big} border border-white/15 bg-white/[0.06]`}>
              Cancel
            </button>
          </div>
        )}
        <p className="text-center text-xs text-zinc-500">
          The microphone is on only during the call. Sending, deleting, paying and booking still wait for your approval.
        </p>
      </div>
    </div>
  );
}
