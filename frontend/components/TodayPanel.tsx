"use client";

// Today: the chief-of-staff view. The suggestions inbox, the morning check-in, a daily news
// briefing, what you're waiting on from other people, and goals.
// Vero proposes, you decide: accepting a suggestion only adds a to-do or moves a reminder,
// and nothing is ever sent from here.

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useDialog } from "@/lib/useDialog";
import {
  api,
  notifyApi,
  type FollowUp,
  type Goal,
  type NeedsYou,
  type PrefItem,
  type Reviews,
  type ScheduledTask,
  type Suggestion,
  type SuggestionKind,
} from "@/lib/api";
import { IconShield } from "./Icons";
import { errText } from "./KnowledgePanel";
import { WhenTaskForm } from "./WhenTaskForm";

const CALL_LABEL: Record<string, string> = {
  placed: "Vero called",
  answered: "You answered Vero's call",
  missed: "Missed call",
  unknown: "Vero called",
};

function NeedsYouSection({
  items,
  busy,
  act,
}: {
  items: NeedsYou[];
  busy: boolean;
  act: (fn: () => Promise<unknown>) => Promise<boolean>;
}) {
  if (items.length === 0) return null;
  return (
    <section aria-label="Needs you" className="space-y-2 rounded-2xl border border-red-400/30 bg-red-500/[0.06] p-3">
      <h3 className="text-sm font-semibold text-red-200">Needs you</h3>
      <ul className="space-y-2">
        {items.map((n) => (
          <li key={n.id} aria-label={n.title} className="space-y-1 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <span className="min-w-0 flex-1 font-medium text-white">{n.title}</span>
              {n.level === "urgent" && <span className="rounded-full bg-red-500/20 px-2 text-xs text-red-200">Urgent</span>}
              {n.call && <span className="rounded-full bg-white/10 px-2 text-xs text-zinc-300">{CALL_LABEL[n.call] ?? "Vero called"}</span>}
            </div>
            {n.body && <p className="text-xs text-zinc-400">{n.body}</p>}
            <div className="flex flex-wrap gap-2">
              <button type="button" disabled={busy} onClick={() => void act(() => notifyApi.ack(n.id))} className={chip}>
                Got it
              </button>
              {n.can_call_again && (
                <button type="button" disabled={busy} onClick={() => void act(() => notifyApi.callAgain(n.id))} className={chip}>
                  Call me again in 15 min
                </button>
              )}
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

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
    case "close_follow_up":
      return "Mark done";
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

type Agenda = { connected: boolean; events: { text: string; prep: string[] }[] };

function AgendaSection({ agenda }: { agenda: Agenda | null }) {
  return (
    <section aria-label="Agenda" className="space-y-2">
      <h3 className="text-sm font-semibold text-zinc-200">Agenda</h3>
      {agenda === null ? (
        <p className="text-sm text-zinc-500">Loading your day…</p>
      ) : !agenda.connected ? (
        <p className="text-sm text-zinc-500">
          Connect Google Calendar in Settings to see today&apos;s events here, with notes on who you&apos;re meeting.
        </p>
      ) : agenda.events.length === 0 ? (
        <p className="text-sm text-zinc-500">Nothing on your calendar today.</p>
      ) : (
        <ul className="space-y-1">
          {agenda.events.map((e, i) => (
            <li key={i} className="rounded-xl bg-white/[0.03] px-3 py-2 text-sm text-zinc-200">
              {e.text}
              {e.prep.length > 0 && (
                <ul aria-label="Prep" className="mt-1 space-y-0.5 text-xs text-zinc-400">
                  {e.prep.map((p, j) => (
                    <li key={j}>· {p}</li>
                  ))}
                </ul>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function MorningSetting({
  reviews,
  inbox,
  phone,
  busy,
  act,
}: {
  reviews: Reviews | null;
  /** The "unread email in the check-in" preference (off unless you turn it on). */
  inbox: PrefItem | null;
  /** The "phone messages in the check-in" preference (off unless you turn it on). */
  phone: PrefItem | null;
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
        Each morning: the few things that matter today, a short plan that moves your work and study goals forward,
        what&apos;s waiting for you and new suggestions. It only writes; it can&apos;t act.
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
      {inbox && (
        <label className="flex items-start gap-2 text-xs text-zinc-400">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={inbox.value === true}
            disabled={busy || !!inbox.locked_by}
            onChange={(e) => void act(() => api.setPref("review.inbox", e.target.checked))}
          />
          <span>
            <span className="text-zinc-200">Include unread email</span>: who wrote and the subject, from the last day
            (never the message itself). Needs Gmail connected.
            {inbox.locked_by && " Set by the owner."}
          </span>
        </label>
      )}
      {phone && (
        <label className="flex items-start gap-2 text-xs text-zinc-400">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={phone.value === true}
            disabled={busy || !!phone.locked_by}
            onChange={(e) => void act(() => api.setPref("review.phone", e.target.checked))}
          />
          <span>
            <span className="text-zinc-200">Include phone messages</span>: who wrote overnight and on which app. Needs a
            phone paired in Settings → Devices.
            {phone.locked_by && " Set by the owner."}
          </span>
        </label>
      )}
    </section>
  );
}

export const BRIEFING_NAME = "News briefing";

/** The briefing's prompt. The topics sit between the colon and the first full stop. */
export function briefingPrompt(topics: string): string {
  return (
    `Brief me on the news from the last 24 hours about: ${topics}. Search the web for each topic. ` +
    "For each, give up to 3 short bullet points, one sentence each, with the source link. Prefer " +
    "reputable sources and say when they disagree. Skip anything older than 2 days, and say " +
    '"nothing new" for a topic with nothing. End with one line: the single thing most worth my ' +
    "attention today."
  );
}
const topicsOf = (prompt: string) => /about: (.*?)\. Search the web/.exec(prompt)?.[1] ?? "";

function NewsBriefing({
  task,
  canSearch,
  busy,
  act,
  onOpenTasks,
}: {
  task: ScheduledTask | null;
  /** The server has a web search provider set up. */
  canSearch: boolean;
  busy: boolean;
  act: (fn: () => Promise<unknown>) => Promise<boolean>;
  onOpenTasks?: () => void;
}) {
  const [topics, setTopics] = useState(task ? topicsOf(task.prompt) : "");
  const [time, setTime] = useState(() => /(\d\d:\d\d)/.exec(task?.schedule ?? "")?.[1] ?? "07:00");
  const clean = topics
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean)
    .slice(0, 8)
    .join(", ");
  async function save(e: FormEvent) {
    e.preventDefault();
    if (!clean) return;
    const body = { schedule: `every day at ${time}`, prompt: briefingPrompt(clean), timezone: localZone() };
    await act(() =>
      task
        ? api.editTask(task.id, body)
        : api.createTask({ ...body, name: BRIEFING_NAME, tools: ["web_search", "web_fetch"] }),
    );
  }
  return (
    <section aria-label="News briefing" className="space-y-2 rounded-2xl border border-white/10 bg-white/[0.02] p-3">
      <h3 className="text-sm font-medium text-zinc-200">News briefing</h3>
      <p className="text-xs text-zinc-500">
        Instead of checking the news yourself: each day Vero searches the web for your topics and sends a short brief
        with links. It can only read the web; a cloud model writes it, so don&apos;t put anything private in the topics.
      </p>
      {!canSearch && !task && (
        <p className="rounded-xl border border-amber-400/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-100">
          Web search isn&apos;t set up on this server yet. The owner sets <code>VERO_SEARCH_PROVIDER</code> (searxng,
          brave or tavily) and its key; see the README.
        </p>
      )}
      <form onSubmit={save} className="space-y-2">
        <label className="block text-xs text-zinc-400">
          Topics, separated by commas
          <input
            value={topics}
            onChange={(e) => setTopics(e.target.value)}
            maxLength={400}
            placeholder="e.g. Nigerian economy, AI tools, Arsenal"
            className={field}
          />
        </label>
        <div className="flex flex-wrap items-center gap-2 text-sm text-zinc-200">
          <label className="flex items-center gap-2 text-xs text-zinc-400">
            Every day at
            <input
              type="time"
              aria-label="News briefing time"
              value={time}
              onChange={(e) => setTime(e.target.value)}
              className={small}
            />
          </label>
          <button type="submit" disabled={busy || !clean || (!canSearch && !task)} className={`${chip} ml-auto`}>
            {task ? "Save briefing" : "Start briefing"}
          </button>
          {task && onOpenTasks && (
            <button type="button" onClick={onOpenTasks} className={chip}>
              Results, pause or delete
            </button>
          )}
        </div>
      </form>
    </section>
  );
}

function daysSince(iso: string): number {
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  return Math.max(0, Math.floor((Date.now() - d.getTime()) / 86_400_000));
}

function FollowUps({
  items,
  busy,
  act,
}: {
  items: FollowUp[] | null;
  busy: boolean;
  act: (fn: () => Promise<unknown>) => Promise<boolean>;
}) {
  const [who, setWho] = useState("");
  const [what, setWhat] = useState("");
  const [days, setDays] = useState(3);
  const [email, setEmail] = useState("");
  const [checked, setChecked] = useState<string | null>(null);
  const [arming, setArming] = useState<string | null>(null);
  async function add(e: FormEvent) {
    e.preventDefault();
    if (!who.trim() || !what.trim()) return;
    const body = { who: who.trim(), what: what.trim(), nudge_after_days: days, email: email.trim() || undefined };
    if (await act(() => api.createFollowUp(body))) {
      setWho("");
      setWhat("");
      setEmail("");
    }
  }
  async function check() {
    setChecked(null);
    let res: { replied: number; connected: boolean } | null = null;
    const ok = await act(async () => {
      res = await api.checkFollowUpReplies();
    });
    const r = res as { replied: number; connected: boolean } | null;
    if (!ok || !r) return;
    setChecked(
      !r.connected
        ? "Connect Gmail in Settings to notice replies."
        : r.replied === 0
          ? "No new replies yet."
          : `${r.replied === 1 ? "1 reply" : `${r.replied} replies`} found. See Suggestions above.`,
    );
  }
  const open = (items ?? []).filter((f) => !f.done);
  const checkable = open.some((f) => f.email && !f.replied_at);
  return (
    <section aria-label="Waiting on" className="space-y-2">
      <h3 className="text-sm font-semibold text-zinc-200">Waiting on</h3>
      <p className="text-xs text-zinc-500">
        Replies and things you&apos;re owed. If nothing comes, Vero suggests a follow-up; it never contacts anyone.
        Add their email to notice a reply: Vero only checks that one arrived, it doesn&apos;t read it.
      </p>
      <form onSubmit={add} className="flex flex-wrap items-end gap-2">
        <label className="min-w-28 flex-1 text-xs text-zinc-400">
          Who
          <input value={who} onChange={(e) => setWho(e.target.value)} maxLength={120} placeholder="Ada" className={field} />
        </label>
        <label className="min-w-40 flex-[2] text-xs text-zinc-400">
          For what
          <input
            value={what}
            onChange={(e) => setWhat(e.target.value)}
            maxLength={300}
            placeholder="the signed contract"
            className={field}
          />
        </label>
        <label className="min-w-40 flex-1 text-xs text-zinc-400">
          Their email (optional)
          <input
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            maxLength={200}
            placeholder="ada@example.com"
            className={field}
          />
        </label>
        <label className="text-xs text-zinc-400">
          Nudge after
          <select
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
            aria-label="Nudge after"
            className={`${small} block py-2`}
          >
            {[1, 2, 3, 5, 7, 14].map((n) => (
              <option key={n} value={n}>
                {n === 1 ? "1 day" : `${n} days`}
              </option>
            ))}
          </select>
        </label>
        <button type="submit" disabled={busy || !who.trim() || !what.trim()} className={`${chip} mb-1`}>
          Add
        </button>
      </form>
      {items !== null && open.length === 0 ? (
        <p className="text-sm text-zinc-500">Not waiting on anyone.</p>
      ) : (
        <ul className="space-y-1">
          {open.map((f) => (
            <li key={f.id} aria-label={`${f.who}: ${f.what}`} className="flex flex-wrap items-center gap-2 rounded-xl bg-white/[0.03] px-3 py-2 text-sm">
              <span className="min-w-0 flex-1 text-zinc-200">
                <span className="font-medium text-white">{f.who}</span>: {f.what}
                <span className="text-xs text-zinc-500"> · {daysSince(f.created_at)} days</span>
                {f.replied_at && (
                  <span className="ml-2 rounded-full bg-emerald-500/15 px-2 py-0.5 text-xs text-emerald-300">Replied</span>
                )}
                {f.urgent && !f.replied_at && (
                  <span className="ml-2 rounded-full bg-red-500/15 px-2 py-0.5 text-xs text-red-300">Urgent</span>
                )}
              </span>
              {f.email && !f.replied_at && (
                <label className="flex items-center gap-1 text-xs text-zinc-400">
                  <input
                    type="checkbox"
                    checked={f.urgent}
                    disabled={busy}
                    onChange={(e) => void act(() => api.editFollowUp(f.id, { urgent: e.target.checked }))}
                  />
                  Urgent: call me
                </label>
              )}
              {f.email && !f.replied_at && arming !== f.id && (
                <button type="button" disabled={busy} onClick={() => setArming(f.id)} className={chip}>
                  When they reply…
                </button>
              )}
              <button type="button" disabled={busy} onClick={() => void act(() => api.editFollowUp(f.id, { done: true }))} className={chip}>
                Got it
              </button>
              <button type="button" disabled={busy} onClick={() => void act(() => api.deleteFollowUp(f.id))} className={dangerChip}>
                Delete
              </button>
              {arming === f.id && (
                <WhenTaskForm
                  type="reply"
                  id={f.id}
                  label={`When ${f.who} replies`}
                  busy={busy}
                  act={act}
                  onDone={() => setArming(null)}
                />
              )}
            </li>
          ))}
        </ul>
      )}
      {(checkable || checked) && (
        <div className="flex flex-wrap items-center gap-2">
          {checkable && (
            <button type="button" disabled={busy} onClick={() => void check()} className={chip}>
              Check for replies
            </button>
          )}
          {checked && (
            <p role="status" className="text-xs text-zinc-400">
              {checked}
            </p>
          )}
        </div>
      )}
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
  const dialogRef = useDialog(onClose);
  const [suggestions, setSuggestions] = useState<Suggestion[] | null>(null);
  const [goals, setGoals] = useState<Goal[] | null>(null);
  const [kinds, setKinds] = useState<SuggestionKind[]>([]);
  const [reviews, setReviews] = useState<Reviews | null>(null);
  const [followUps, setFollowUps] = useState<FollowUp[] | null>(null);
  const [briefing, setBriefing] = useState<ScheduledTask | null | undefined>(undefined);
  const [canSearch, setCanSearch] = useState(false);
  const [inboxPref, setInboxPref] = useState<PrefItem | null>(null);
  const [phonePref, setPhonePref] = useState<PrefItem | null>(null);
  const [agenda, setAgenda] = useState<Agenda | null>(null);
  const [needs, setNeeds] = useState<NeedsYou[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [title, setTitle] = useState("");
  const [why, setWhy] = useState("");
  const [target, setTarget] = useState("");
  const [sensitive, setSensitive] = useState(false);

  const load = useCallback(async () => {
    try {
      const [s, g, k, r, f, t] = await Promise.all([
        api.suggestions(),
        api.goals(),
        api.suggestionKinds(),
        api.reviews(),
        api.followUps(),
        api.tasks(),
      ]);
      api
        .toolSettings()
        .then((ts) => setCanSearch(ts.tools.some((x) => x.name === "web_search")))
        .catch(() => setCanSearch(false));
      notifyApi
        .needs()
        .then(setNeeds)
        .catch(() => setNeeds([]));
      api
        .prefs()
        .then((p) => {
          setInboxPref(p.items.find((x) => x.key === "review.inbox") ?? null);
          setPhonePref(p.items.find((x) => x.key === "review.phone") ?? null);
        })
        .catch(() => {
          setInboxPref(null);
          setPhonePref(null);
        });
      setSuggestions(s);
      setGoals(g);
      setKinds(k);
      setReviews(r);
      setFollowUps(f);
      setBriefing(t.find((x) => x.name === BRIEFING_NAME && !x.review) ?? null);
    } catch (e) {
      setError(errText(e));
    }
  }, []);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);
  useEffect(() => {
    // Once per opening: it asks Google, so not after every click.
    api
      .todayAgenda(localZone())
      .then(setAgenda)
      .catch(() => setAgenda({ connected: false, events: [] }));
  }, []);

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
      ref={dialogRef}
      role="dialog"
      aria-modal="true"
      aria-label="Today"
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

        <NeedsYouSection items={needs} busy={busy} act={act} />
        <AgendaSection agenda={agenda} />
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

        {reviews !== null && <MorningSetting inbox={inboxPref} phone={phonePref} key={`morning:${reviews.morning?.task_id ?? "new"}`} reviews={reviews} busy={busy} act={act} />}

        {briefing !== undefined && (
          <NewsBriefing
            key={briefing ? `briefing:${briefing.id}:${briefing.prompt}:${briefing.schedule}` : "briefing:new"}
            task={briefing}
            canSearch={canSearch}
            busy={busy}
            act={act}
            onOpenTasks={
              onOpenTasks
                ? () => {
                    onClose();
                    onOpenTasks();
                  }
                : undefined
            }
          />
        )}

        <FollowUps items={followUps} busy={busy} act={act} />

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
