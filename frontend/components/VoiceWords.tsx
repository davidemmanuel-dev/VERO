"use client";

// Words speech-to-text keeps getting wrong: "heard → meant" is fixed in every transcript,
// and the right spelling is given to the speech service as a hint.

import { type FormEvent, useCallback, useEffect, useState } from "react";
import { voiceApi, type VoiceWord } from "@/lib/api";
import { errText } from "./KnowledgePanel";

const field =
  "min-w-0 flex-1 rounded-xl border border-white/10 bg-white/[0.04] px-3 py-2 text-sm text-zinc-100 outline-none focus:border-violet-400/60";
const btn = "vero-chip rounded-full px-3 py-1 text-xs text-zinc-200 disabled:opacity-50";

export function VoiceWords() {
  const [items, setItems] = useState<VoiceWord[] | null>(null);
  const [heard, setHeard] = useState("");
  const [meant, setMeant] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => setItems(await voiceApi.words()), []);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load().catch((e) => setMsg(errText(e)));
  }, [load]);
  async function run(fn: () => Promise<unknown>) {
    setBusy(true);
    setMsg(null);
    try {
      await fn();
      await load();
      return true;
    } catch (e) {
      setMsg(errText(e));
      return false;
    } finally {
      setBusy(false);
    }
  }
  async function add(e: FormEvent) {
    e.preventDefault();
    if (await run(() => voiceApi.addWord(heard.trim(), meant.trim()))) {
      setHeard("");
      setMeant("");
    }
  }
  return (
    <div className="space-y-2" role="group" aria-label="Words Vero mishears">
      <div className="text-sm">Words Vero mishears</div>
      <div className="text-xs text-zinc-500">
        When a name keeps coming out wrong, add what Vero wrote and what you said. It&apos;s fixed in every transcript.
      </div>
      <form onSubmit={add} className="flex flex-wrap gap-2">
        <input className={field} aria-label="Vero wrote" placeholder="Vero wrote: a daisy" maxLength={60} value={heard} onChange={(e) => setHeard(e.target.value)} />
        <input className={field} aria-label="You said" placeholder="You said: Adaeze" maxLength={60} value={meant} onChange={(e) => setMeant(e.target.value)} />
        <button type="submit" className={btn} disabled={busy || !heard.trim() || !meant.trim()}>
          Add
        </button>
      </form>
      {items && items.length > 0 && (
        <ul className="space-y-1">
          {items.map((w) => (
            <li key={w.id} className="flex items-center gap-2 text-sm text-zinc-300">
              <span className="min-w-0 flex-1">
                {w.heard} → <span className="text-white">{w.meant}</span>
              </span>
              <button type="button" className={btn} disabled={busy} aria-label={`Remove ${w.heard}`} onClick={() => void run(() => voiceApi.deleteWord(w.id))}>
                Remove
              </button>
            </li>
          ))}
        </ul>
      )}
      {msg && (
        <p role="alert" className="text-xs text-red-300">
          {msg}
        </p>
      )}
    </div>
  );
}
