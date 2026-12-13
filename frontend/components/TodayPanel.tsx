"use client";

// Today: the chief-of-staff view. The morning check-in, the suggestions inbox and goals.
// Vero proposes, you decide: accepting a suggestion only adds a to-do or moves a reminder,
// and nothing is ever sent from here.

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, type Goal, type Reviews, type Suggestion, type SuggestionKind } from "@/lib/api";
import { IconShield } from "./Icons";
import { errText } from "./KnowledgePanel";

type Props = { onClose: () => void; onChanged?: () => void; onOpenTasks?: () => void };

const field =
  "w-full rounded-xl border border-white/10 bg-white/[0.04] px-3 py-2 text-sm text-zinc-100 outline-none focus:border-violet-400/60";
const small = "rounded-lg border border-white/10 bg-white/[0.04] px-2 py-1 text-xs text-zinc-100";
const chip = "vero-chip rounded-full px-3 py-1 text-xs text-zinc-200 disabled:opacity-50";
const dangerChip =
  "rounded-full border border-red-400/30 px-3 py-1 text-xs text-red-300 hover:bg-red-500/10 disabled:opacity-50";
const localZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";

/** The button text says exactly what accepting does. */
function acceptLabel(s: Suggestion): string {
  switch (s.action?.type) {
    case "add_todo":
      return "Add to-do";
    case "snooze_todo":
      return "Move to tomorrow";
    case "open":
      return s.action.panel === "tasks" ? "Open approvals" : "Show goal";
    default:
      return "Done";
  }
}

function LocalOnly() {
  return (
    <span className="inline-flex shrink-0 items-center gap-1 text-xs font-medium text-emerald-300">
      <IconShield className="h-3.5 w-3.5" />
      Local only
    </span>
  );
}

function ago(iso: string | null): string {
  if (!iso) return "no progress yet";
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  const days = Math.floor((Date.now() - d.getTime()) / 86_400_000);
  return days <= 0 ? "progress today" : days === 1 ? "progress yesterday" : `last progress ${days} days ago`;
}

function MorningSetting({
  reviews,
  busy,
  act,
}: {
  reviews: Reviews | null;
  busy: boolean;
  act: (fn: () => Promise<unknown>) => Promise<boolean>;
}) {
  const m = reviews?.morning;
  const [time, setTime] = useState(m?.time ?? "07:30");
  const on = !!m?.enabled;
  const save = (enabled: boolean, t: string) =>
    void act(() => api.setReview("morning", { enabled, time: t, timezone: m?.timezone ?? localZone() }));
  return (
    <section aria-label="Morning check-in" className="space-y-2 rounded-2xl border border-white/10 bg-white/[0.02] p-3">
      <div className="flex items-center gap-2">
        <h3 className="text-sm font-medium text-zinc-200">Morning check-in</h3>
        {m?.private && <LocalOnly />}
      </div>
      <p className="text-xs text-zinc-500">
        Each morning: the few things that matter today, a nudge on your goals, what&apos;s waiting for you and new
        suggestions. It only writes; it can&apos;t act.
        {m && !m.private && " A cloud model writes it; sensitive goals are left out."}
      </p>
      <div className="flex flex-wrap items-center gap-2 text-sm text-zinc-200">
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={on} disabled={busy} onChange={(e) => save(e.target.checked, time)} />
          Every day at
        </label>
        <input
          type="time"
          aria-label="Morning check-in time"
          value={time}
          disabled={busy}
          onChange={(e) => setTime(e.target.value)}
          onBlur={() => on && time !== m?.time && save(true, time)}
          className={small}
        />
      </div>
    </section>
  );
}

function SuggestionCard({
  s,
  busy,
  onAccept,
  onDismiss,
  onMute,
}: {
  s: Suggestion;
  busy: boolean;
  onAccept: () => void;
  onDismiss: () => void;
  onMute: () => void;
}) {
  return (
    <li className="space-y-2 rounded-2xl border border-white/10 bg-white/[0.03] p-3" aria-label={s.title}>
      <div className="flex items-start gap-2">
        <p className="min-w-0 flex-1 text-sm font-medium text-white">{s.title}</p>
        {s.sensitive && <LocalOnly />}
      </div>
      {s.body && <p className="text-xs text-zinc-400">{s.body}</p>}
      <div className="flex flex-wrap gap-2">
        <button type="button" disabled={busy} onClick={onAccept} className={chip}>
          {acceptLabel(s)}
        </button>
        <button type="button" disabled={busy} onClick={onDismiss} className={chip}>
          Dismiss
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={onMute}
          className="rounded-full px-2 py-1 text-xs text-zinc-500 hover:text-zinc-300 disabled:opacity-50"
        >
          Stop suggesting these
        </button>
      </div>
    </li>
  );
}

function GoalCard({
  g,
  busy,
  act,
}: {
  g: Goal;
  busy: boolean;
  act: (fn: () => Promise<unknown>) => Promise<boolean>;
}) {
  const [note, setNote] = useState("");
  const [showLog, setShowLog] = useState(false);
  async function addProgress(e: FormEvent) {
    e.preventDefault();
    if (!note.trim()) return;
    if (await act(() => api.goalProgress(g.id, note.trim()))) setNote("");
  }
  const active = g.status === "active";
  return (
    <li id={`goal-${g.id}`} className="space-y-2 rounded-2xl border border-white/10 bg-white/[0.03] p-3" aria-label={g.title}>
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm font-medium text-white">{g.title}</span>
            {g.sensitive && <LocalOnly />}
            {!active && (
              <span className="rounded-full bg-white/10 px-2 text-xs text-zinc-400">
                {g.status === "done" ? "Done" : "Dropped"}
              </span>
            )}
          </div>
          {g.why && <p className="text-xs text-zinc-400">{g.why}</p>}
          <p className="text-xs text-zinc-500">
            {ago(g.last_progress_at)}
            {g.target_date && ` · target ${g.target_date}`}
          </p>
        </div>
      </div>
      {active && (
        <form onSubmit={addProgress} className="flex gap-2">
          <input
            value={note}
            onChange={(e) => setNote(e.target.value)}
            maxLength={500}
            aria-label={`Progress on ${g.title}`}
            placeholder="What did you do? e.g. ran 3 km"
            className={field}
          />
          <button type="submit" disabled={busy || !note.trim()} className={`${chip} shrink-0`}>
            Log progress
          </button>
        </form>
      )}
      <div className="flex flex-wrap gap-2">
        {g.progress.length > 0 && (
          <button type="button" onClick={() => setShowLog((v) => !v)} aria-expanded={showLog} className={chip}>
            {showLog ? "Hide progress" : `Progress (${g.progress.length})`}
          </button>
        )}
        {active ? (
          <button type="button" disabled={busy} onClick={() => void act(() => api.editGoal(g.id, { status: "done" }))} className={chip}>
            Mark done
          </button>
        ) : (
          <button type="button" disabled={busy} onClick={() => void act(() => api.editGoal(g.id, { status: "active" }))} className={chip}>
            Reopen
          </button>
        )}
        <button
          type="button"
          disabled={busy}
          aria-pressed={g.sensitive}
          title="Sensitive: only your local model sees this goal. Cloud check-ins leave it out."
          onClick={() => void act(() => api.editGoal(g.id, { sensitive: !g.sensitive }))}
          className={chip}
        >
          Sensitive
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => {
            if (confirm(`Delete the goal "${g.title}" and its progress?`)) void act(() => api.deleteGoal(g.id));
          }}
          className={dangerChip}
        >
          Delete
        </button>
      </div>
      {showLog && (
        <ul className="space-y-1 border-l border-white/10 pl-3" aria-label={`Progress on ${g.title}, newest first`}>
          {[...g.progress].reverse().map((p) => (
            <li key={p.at} className="text-xs text-zinc-300">
              <span className="text-zinc-500">{new Date(p.at).toLocaleDateString()}</span> {p.text}
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}

export default function TodayPanel({ onClose, onChanged, onOpenTasks }: Props) {
  const [suggestions, setSuggestions] = useState<Suggestion[] | null>(null);
  const [goals, setGoals] = useState<Goal[] | null>(null);
  const [kinds, setKinds] = useState<SuggestionKind[]>([]);
  const [reviews, setReviews] = useState<Reviews | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [title, setTitle] = useState("");
  const [why, setWhy] = useState("");
  const [target, setTarget] = useState("");
  const [sensitive, setSensitive] = useState(false);

  const load = useCallback(async () => {
    try {
      const [s, g, k, r] = await Promise.all([api.suggestions(), api.goals(), api.suggestionKinds(), api.reviews()]);
      setSuggestions(s);
      setGoals(g);
      setKinds(k);
      setReviews(r);
    } catch (e) {
      setError(errText(e));
    }
  }, []);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  const act = useCallback(
    async (fn: () => Promise<unknown>): Promise<boolean> => {
      setBusy(true);
      setError(null);
      setNotice(null);
      try {
        await fn();
        await load();
        onChanged?.();
        return true;
      } catch (e) {
        setError(errText(e));
        return false;
      } finally {
        setBusy(false);
      }
    },
    [load, onChanged],
  );

  async function accept(s: Suggestion) {
    let panel: string | null | undefined;
    const ok = await act(async () => {
      const r = await api.acceptSuggestion(s.id);
      panel = r.panel;
      setNotice(
        r.gone
          ? "That to-do is already done or gone, so there was nothing to move."
          : r.type === "add_todo"
            ? "Added to your to-dos."
            : r.type === "snooze_todo"
              ? "Moved to tomorrow."
              : null,
      );
    });
    if (!ok) return;
    if (panel === "tasks" && onOpenTasks) {
      onClose();
      onOpenTasks();
    } else if (panel === "goals") {
      document.getElementById("today-goals")?.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }

  async function addGoal(e: FormEvent) {
    e.preventDefault();
    if (!title.trim()) return;
    const ok = await act(() =>
      api.createGoal({ title: title.trim(), why: why.trim(), target_date: target || null, sensitive }),
    );
    if (ok) {
      setTitle("");
      setWhy("");
      setTarget("");
      setSensitive(false);
    }
  }

  const muted = kinds.filter((k) => k.muted);

  return (
    <div
      className="fixed inset-0 z-40 vero-backdrop flex items-end justify-center sm:items-center"
      role="dialog"
      aria-label="Today"
      onKeyDown={(e) => e.key === "Escape" && onClose()}
    >
      <div className="max-h-[92%] w-full max-w-2xl space-y-4 overflow-y-auto rounded-t-3xl p-5 vero-sheet sm:rounded-3xl">
        <div className="flex items-start gap-3">
          <div className="min-w-0 flex-1">
            <h2 className="text-lg font-semibold text-white">Today</h2>
            <p className="text-sm text-zinc-400">
              Vero keeps an eye on your reminders, goals and approvals and suggests next steps. You decide: nothing
              happens until you accept, and accepting only adds a to-do or moves a reminder.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close Today"
            className="rounded-xl p-2 text-zinc-400 hover:bg-white/5 hover:text-white"
          >
            ✕
          </button>
        </div>

        {error && (
          <p role="alert" className="rounded-xl border border-red-400/30 bg-red-500/10 px-3 py-2 text-sm text-red-200">
            {error}
          </p>
        )}
        {notice && (
          <p role="status" className="rounded-xl border border-emerald-400/30 bg-emerald-500/10 px-3 py-2 text-sm text-emerald-100">
            {notice}
          </p>
        )}

        <section aria-label="Suggestions" className="space-y-2">
          <h3 className="text-sm font-semibold text-zinc-200">
            Suggestions{suggestions && suggestions.length > 0 ? ` (${suggestions.length})` : ""}
          </h3>
          {suggestions === null ? (
            <div className="shimmer h-16 rounded-2xl" />
          ) : suggestions.length === 0 ? (
            <p className="text-sm text-zinc-500">Nothing to suggest right now. You&apos;re on top of things.</p>
          ) : (
            <ul className="space-y-2">
              {suggestions.map((s) => (
                <SuggestionCard
                  key={s.id}
                  s={s}
                  busy={busy}
                  onAccept={() => void accept(s)}
                  onDismiss={() => void act(() => api.dismissSuggestion(s.id))}
                  onMute={() => void act(() => api.muteSuggestionKind(s.kind, true))}
                />
              ))}
            </ul>
          )}
          {muted.length > 0 && (
            <div className="space-y-1 text-xs text-zinc-500">
              <p>Not suggesting:</p>
              <ul className="flex flex-wrap gap-2">
                {muted.map((k) => (
                  <li key={k.kind}>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void act(() => api.muteSuggestionKind(k.kind, false))}
                      className={chip}
                      aria-label={`Turn back on: ${k.label}`}
                    >
                      {k.label} · Turn back on
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>

        {reviews !== null && <MorningSetting key={reviews.morning?.task_id ?? "new"} reviews={reviews} busy={busy} act={act} />}

        <section id="today-goals" aria-label="Goals" className="space-y-2">
          <h3 className="text-sm font-semibold text-zinc-200">Goals</h3>
          <form onSubmit={addGoal} className="space-y-2 rounded-2xl border border-white/10 bg-white/[0.02] p-3">
            <label className="block text-xs text-zinc-400">
              New goal
              <input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                maxLength={200}
                placeholder="e.g. Run a 10k"
                className={field}
              />
            </label>
            <label className="block text-xs text-zinc-400">
              Why it matters (optional)
              <input value={why} onChange={(e) => setWhy(e.target.value)} maxLength={2000} className={field} />
            </label>
            <div className="flex flex-wrap items-center gap-3">
              <label className="flex items-center gap-2 text-xs text-zinc-400">
                Target date (optional)
                <input type="date" value={target} onChange={(e) => setTarget(e.target.value)} className={small} />
              </label>
              <label className="flex items-center gap-2 text-xs text-zinc-300">
                <input type="checkbox" checked={sensitive} onChange={(e) => setSensitive(e.target.checked)} />
                Sensitive (local model only)
              </label>
              <button
                type="submit"
                disabled={busy || !title.trim()}
                className="vero-primary ml-auto shrink-0 rounded-full px-4 py-1.5 text-sm disabled:opacity-50"
              >
                Add goal
              </button>
            </div>
          </form>
          {goals === null ? (
            <div className="shimmer h-16 rounded-2xl" />
          ) : goals.length === 0 ? (
            <p className="text-sm text-zinc-500">
              No goals yet. Add one and Vero will nudge you when it goes quiet or its date gets close.
            </p>
          ) : (
            <ul className="space-y-2">
              {goals.map((g) => (
                <GoalCard key={`${g.id}:${g.status}:${g.progress.length}:${g.sensitive}`} g={g} busy={busy} act={act} />
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}
