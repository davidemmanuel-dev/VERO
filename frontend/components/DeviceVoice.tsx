"use client";

// Which of this device's own voices reads Vero's replies aloud (when the server uses device
// voices). Only voices that run on the device are offered: cloud voices would send the text
// to the vendor. The choice is kept on this device, since each device has its own voices.

import { useEffect, useState } from "react";
import { chosenDeviceVoice, DEVICE_VOICE_KEY, deviceVoices } from "@/lib/voice";

const btn =
  "vero-chip rounded-full px-3 py-1 text-xs text-zinc-200 disabled:opacity-50";
const SAMPLE =
  "Hi, I'm Vero. This is how I'll sound when I read my replies to you.";

export function DeviceVoice() {
  const [voices, setVoices] = useState<SpeechSynthesisVoice[]>([]);
  const [chosen, setChosen] = useState("");
  const [playing, setPlaying] = useState(false);
  const supported =
    typeof window !== "undefined" && "speechSynthesis" in window;

  useEffect(() => {
    if (!supported) return;
    // The list often arrives a moment after the page loads.
    const load = () => setVoices(deviceVoices());
    load();
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setChosen(chosenDeviceVoice() ?? "");
    speechSynthesis.addEventListener("voiceschanged", load);
    return () => {
      speechSynthesis.removeEventListener("voiceschanged", load);
      speechSynthesis.cancel();
    };
  }, [supported]);

  function choose(uri: string) {
    setChosen(uri);
    try {
      if (uri) localStorage.setItem(DEVICE_VOICE_KEY, uri);
      else localStorage.removeItem(DEVICE_VOICE_KEY);
    } catch {
      // private mode: the choice lasts for this page only
    }
  }

  function test() {
    speechSynthesis.cancel();
    const voice = voices.find((v) => v.voiceURI === chosen) ?? voices[0];
    if (!voice) return;
    const u = new SpeechSynthesisUtterance(SAMPLE);
    u.voice = voice;
    u.onend = u.onerror = () => setPlaying(false);
    setPlaying(true);
    speechSynthesis.speak(u);
  }

  const missing =
    chosen !== "" &&
    voices.length > 0 &&
    !voices.some((v) => v.voiceURI === chosen);
  return (
    <div
      role="group"
      aria-label="Voice on this device"
      className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1"
    >
      <div className="min-w-0 flex-1">
        <label htmlFor="device-voice" className="text-sm">
          Voice on this device
        </label>
        <div className="text-xs text-zinc-500">
          {!supported
            ? "This browser can't read aloud."
            : voices.length === 0
              ? "No voices that run on this device were found."
              : "Reads replies aloud when Vero uses this device's voices. Only voices that run on this device are listed, so the text stays here. Add more in your system's speech settings."}
        </div>
        {missing && (
          <div className="text-xs text-amber-300">
            That voice isn&apos;t on this device any more; the automatic one is
            used.
          </div>
        )}
      </div>
      {supported && voices.length > 0 && (
        <div className="flex items-center gap-2">
          <select
            id="device-voice"
            className="max-w-[16rem] rounded-xl border border-white/10 bg-white/[0.04] px-2 py-1.5 text-sm text-zinc-100"
            value={missing ? "" : chosen}
            onChange={(e) => choose(e.target.value)}
          >
            <option value="">Automatic (system default)</option>
            {voices.map((v) => (
              <option key={v.voiceURI} value={v.voiceURI}>
                {v.name} ({v.lang})
              </option>
            ))}
          </select>
          <button
            type="button"
            className={btn}
            onClick={playing ? () => speechSynthesis.cancel() : test}
          >
            {playing ? "Stop" : "Test"}
          </button>
        </div>
      )}
    </div>
  );
}
