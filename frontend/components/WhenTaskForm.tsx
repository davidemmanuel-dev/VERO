"use client";

// "When Ada replies…" / "When this page changes…": a task that waits for something instead
// of a time. It runs like any scheduled task: reading only, and anything that would act
// waits for your approval. Nothing from the email or the page goes into its prompt.

import { type FormEvent, useState } from "react";
import { api } from "@/lib/api";

const field =
  "w-full rounded-xl border border-white/10 bg-white/[0.04] px-3 py-2 text-sm text-zinc-100 outline-none focus:border-violet-400/60";
const chip = "vero-chip rounded-full px-3 py-1 text-xs text-zinc-200 disabled:opacity-50";

export function WhenTaskForm({
  type,
  id,
  label,
  busy,
  act,
  onDone,
}: {
  type: "reply" | "watcher";
  id: string;
  /** "When Ada replies" */
  label: string;
  busy: boolean;
  act: (fn: () => Promise<unknown>) => Promise<boolean>;
  onDone: () => void;
}) {
  const [prompt, setPrompt] = useState("");
  const [repeat, setRepeat] = useState(false);
  async function save(e: FormEvent) {
    e.preventDefault();
    if (!prompt.trim()) return;
    const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
    const when = { type, id, ...(type === "watcher" ? { repeat } : {}) };
    if (await act(() => api.createTask({ prompt: prompt.trim(), timezone, when }))) onDone();
  }
  return (
    <form onSubmit={save} aria-label={`${label}, then`} className="w-full space-y-2 rounded-xl bg-white/[0.03] p-2">
      <label className="block text-xs text-zinc-400">
        {label}, Vero should…
        <textarea
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          maxLength={4000}
          rows={2}
          placeholder="draft a thank-you reply and remind me to file the contract"
          className={field}
        />
      </label>
      {type === "watcher" && (
        <label className="flex items-center gap-2 text-xs text-zinc-400">
          <input type="checkbox" checked={repeat} onChange={(e) => setRepeat(e.target.checked)} />
          Every time it changes (otherwise only the first time)
        </label>
      )}
      <p className="text-xs text-zinc-500">
        It runs on its own, so it only reads: anything it would send or change waits for your approval.
      </p>
      <div className="flex gap-2">
        <button type="submit" disabled={busy || !prompt.trim()} className={chip}>
          Save task
        </button>
        <button type="button" onClick={onDone} className={chip}>
          Cancel
        </button>
      </div>
    </form>
  );
}
