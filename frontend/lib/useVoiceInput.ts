"use client";

// The microphone side of voice mode, shared by the composer's controls and the Call Vero
// screen. The microphone opens only when push-to-talk or hands-free starts, and closes as
// soon as it stops. Hands-free: speech is detected by its energy; talking while Vero
// speaks interrupts it.

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, voiceApi, type VoiceStatus } from "@/lib/api";
import { PcmRecorder } from "@/lib/voice";

export type VoiceInputOptions = {
  status: VoiceStatus;
  conversationId: string | null;
  speaking: boolean;
  /** Vero is speaking or still writing: speech from the user interrupts it. */
  interruptible: boolean;
  onTranscript: (text: string) => void;
  onInterrupt: () => void;
  onError: (message: string) => void;
};

const LIVE_EVERY_MS = 2500;

export function useVoiceInput({ status, conversationId, speaking, interruptible, onTranscript, onInterrupt, onError }: VoiceInputOptions) {
  const rec = useRef<PcmRecorder | null>(null);
  const [mode, setMode] = useState<"off" | "ptt" | "handsfree">("off");
  const [recording, setRecording] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const [live, setLive] = useState("");
  const [level, setLevel] = useState(0);
  const [interrupted, setInterrupted] = useState(false);
  const liveBusy = useRef(false);
  const lastLive = useRef(0);
  const modeRef = useRef(mode);
  const interruptRef = useRef(interruptible);
  const handlers = useRef({ onTranscript, onInterrupt, onError });
  useEffect(() => {
    modeRef.current = mode;
    interruptRef.current = interruptible;
    handlers.current = { onTranscript, onInterrupt, onError };
  });
  useEffect(() => {
    // A higher bar while Vero talks, so its own voice from the speaker isn't taken as speech.
    if (rec.current) rec.current.vad.sensitivity = speaking ? 6 : 3;
  }, [speaking]);

  const finish = useCallback(async () => {
    const r = rec.current;
    if (!r) return;
    const seconds = r.seconds;
    const audio = r.stop();
    setRecording(false);
    setLive("");
    if (modeRef.current === "ptt") {
      r.close(); // push to talk: the microphone is off between turns
      rec.current = null;
      setMode("off");
    }
    if (seconds < 0.3) return;
    setTranscribing(true);
    try {
      const { text } = await voiceApi.transcribe(audio, { conversationId });
      if (text.trim()) handlers.current.onTranscript(text.trim());
      else handlers.current.onError("I didn't catch that. Try again a little closer to the microphone.");
    } catch (err) {
      handlers.current.onError(err instanceof ApiError ? err.message : "Transcription failed");
    } finally {
      setTranscribing(false);
    }
  }, [conversationId]);

  const open = useCallback(async (): Promise<PcmRecorder | null> => {
    if (rec.current) return rec.current;
    const r = new PcmRecorder({
      onLevel: (l) => {
        setLevel(l);
        const now = Date.now();
        // Live transcript of what has been said so far (never kept on the server).
        if (r.seconds > 1.2 && !liveBusy.current && now - lastLive.current > LIVE_EVERY_MS) {
          liveBusy.current = true;
          lastLive.current = now;
          voiceApi
            .transcribe(r.snapshot(), { partial: true })
            .then((t) => rec.current === r && setLive(t.text))
            .catch(() => undefined)
            .finally(() => (liveBusy.current = false));
        }
        if (r.seconds > status.max_seconds - 1) void finish();
      },
      onSpeech: (ev) => {
        if (modeRef.current !== "handsfree") return;
        if (ev === "start") {
          // Talking over Vero stops it.
          const cut = interruptRef.current;
          if (cut) handlers.current.onInterrupt();
          setInterrupted(cut);
          r.start(true);
          lastLive.current = Date.now();
          setRecording(true);
        } else void finish();
      },
    });
    try {
      await r.open();
    } catch {
      handlers.current.onError("The microphone isn't available. Check the browser's permission for this site.");
      return null;
    }
    rec.current = r;
    return r;
  }, [finish, status.max_seconds]);

  const close = useCallback(() => {
    rec.current?.close();
    rec.current = null;
    setRecording(false);
    setLive("");
    setLevel(0);
    setMode("off");
  }, []);

  useEffect(() => () => rec.current?.close(), []);

  /** Push to talk: starts recording now. */
  const begin = useCallback(async () => {
    const r = await open();
    if (!r) return;
    if (interruptRef.current) handlers.current.onInterrupt();
    setMode("ptt");
    r.start(false);
    lastLive.current = Date.now();
    setRecording(true);
  }, [open]);

  /** Hands-free: listens until close(). Returns false if the microphone couldn't open. */
  const listen = useCallback(async (): Promise<boolean> => {
    const r = await open();
    if (!r) return false;
    setMode("handsfree");
    return true;
  }, [open]);

  return { mode, recording, transcribing, live, level, interrupted, begin, finish, listen, close };
}
