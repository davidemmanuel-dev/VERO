"use client";

// Voice mode controls in the composer. The microphone opens only when the user presses the
// mic button or turns hands-free on, and closes as soon as they stop (the browser's
// recording indicator goes away). Push to talk: tap to start and tap to stop, or hold and
// release. Hands-free: speech is detected by its energy; talking while Vero speaks
// interrupts it.

import { useRef } from "react";
import { type VoiceStatus } from "@/lib/api";
import { useVoiceInput } from "@/lib/useVoiceInput";

type Props = {
  status: VoiceStatus;
  conversationId: string | null;
  disabled: boolean;
  speaking: boolean;
  /** Vero is speaking or still writing: speech from the user interrupts it. */
  interruptible: boolean;
  onTranscript: (text: string) => void;
  onInterrupt: () => void;
  onError: (message: string) => void;
  /** A tap on the mic or Hands-free: the moment the browser allows Vero to make sound. */
  onActivate?: () => void;
};

function MicIcon({ className = "h-5 w-5" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" className={className}>
      <rect x="9" y="3" width="6" height="11" rx="3" />
      <path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
    </svg>
  );
}

export default function VoiceControls({ status, conversationId, disabled, speaking, interruptible, onTranscript, onInterrupt, onError, onActivate }: Props) {
  const { mode, recording, transcribing, live, level, interrupted, begin: start, finish, listen, close } = useVoiceInput({
    status,
    conversationId,
    speaking,
    interruptible,
    onTranscript,
    onInterrupt,
    onError,
  });
  const pressedAt = useRef(0);

  async function begin() {
    if (disabled && !interruptible) return;
    onActivate?.();
    await start();
  }

  async function toggleHandsFree() {
    if (mode === "handsfree") return close();
    onActivate?.();
    await listen();
  }

  const bars = [0.02, 0.05, 0.1, 0.18];
  return (
    <>
      {(recording || transcribing || live || mode === "handsfree") && (
        <div role="status" aria-live="polite" data-testid="voice-live" className="absolute -top-12 left-3 right-3 z-10 flex items-center gap-2 rounded-xl border border-cyan-400/25 bg-[#0c1024]/95 px-3 py-2 text-xs text-zinc-200 shadow-lg backdrop-blur">
          <svg width="18" height="14" aria-hidden="true">
            {bars.map((b, i) => (
              <rect key={i} x={i * 5} y={level > b ? 0 : 9} width="3" height={level > b ? 14 : 5} rx="1.5" fill={level > b ? "#22d3ee" : "#475069"} />
            ))}
          </svg>
          <span className="min-w-0 flex-1 truncate" data-testid="voice-transcript">
            {transcribing ? "Turning your words into text…" : live ? (interrupted && recording ? `You interrupted Vero: ${live}` : live) : recording ? (interrupted ? "You interrupted Vero. Listening…" : "Listening…") : "Hands-free is on. Just start talking."}
          </span>
          {mode === "handsfree" && (
            <button type="button" onClick={close} className="rounded-lg px-2 py-0.5 text-zinc-300 hover:bg-white/10">
              Turn off
            </button>
          )}
        </div>
      )}
      <button
        type="button"
        onClick={() => void toggleHandsFree()}
        aria-pressed={mode === "handsfree"}
        aria-label="Hands-free"
        title="Hands-free: talk without pressing anything. Speaking interrupts Vero."
        className="vero-chip inline-flex h-9 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 text-sm text-zinc-300"
      >
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" aria-hidden="true" className="h-4 w-4">
          <path d="M3 12h2M7 8v8M11 5v14M15 8v8M19 10v4M21 12h0" />
        </svg>
        <span className="hidden sm:inline">Hands-free</span>
      </button>
      <button
        type="button"
        aria-label={recording && mode === "ptt" ? "Stop recording and send" : "Talk to Vero"}
        aria-pressed={recording}
        title="Tap to talk, tap again to send. Or hold while you talk."
        disabled={transcribing || mode === "handsfree"}
        onPointerDown={(e) => {
          if (e.button !== 0) return;
          pressedAt.current = Date.now();
          if (recording && mode === "ptt") void finish();
          else void begin();
        }}
        onPointerUp={() => {
          // Held and released: send. A short tap keeps recording until the next tap.
          if (recording && mode === "ptt" && Date.now() - pressedAt.current > 500) void finish();
        }}
        onClick={(e) => {
          if (e.detail !== 0) return; // pointer presses are handled above; this is the keyboard
          if (recording && mode === "ptt") void finish();
          else void begin();
        }}
        className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-full border transition disabled:opacity-40 ${
          recording ? "border-cyan-300/60 bg-cyan-400/20 text-cyan-100" : "border-white/10 bg-white/[0.04] text-zinc-300 hover:bg-white/10"
        }`}
      >
        <MicIcon />
      </button>
    </>
  );
}
