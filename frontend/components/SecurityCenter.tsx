"use client";

import { useCallback, useEffect, useState } from "react";
import {
  ApiError,
  securityApi,
  type AuditGroup,
  type AuditRow,
  type ConnectionRow,
  type ToolPolicyRow,
} from "@/lib/api";
import { toolLabel } from "./ToolSteps";

const errText = (e: unknown) => (e instanceof ApiError ? e.message : "Something went wrong");
const selectCls =
  "rounded-lg border border-white/10 bg-white/[0.04] px-2 py-1 text-xs text-zinc-200 outline-none focus:border-violet-400/60 disabled:opacity-60";

const ACTION: Record<string, string> = {
  send: "sends",
  delete: "deletes",
  pay: "pays",
  book: "books",
  write: "changes your data",
  run: "runs code",
  read: "reads",
};

/** Areas of work, for trust levels: the tools whose names start with these. */
export const AREAS: { name: string; prefixes: string[] }[] = [
  { name: "Email", prefixes: ["email_"] },
  { name: "Calendar", prefixes: ["calendar_"] },
  { name: "Notes", prefixes: ["notes_"] },
  { name: "To-dos", prefixes: ["todo_"] },
  { name: "Memory", prefixes: ["memory_"] },
  { name: "Web", prefixes: ["web_"] },
  { name: "Code", prefixes: ["python_run"] },
];
type Level = "default" | "ask" | "allow" | "deny";
const LEVELS: { value: Level; label: string }[] = [
  { value: "default", label: "Each person's settings" },
  { value: "ask", label: "Ask me first" },
  { value: "allow", label: "Go ahead" },
  { value: "deny", label: "Never" },
];

function areaLevel(rows: ToolPolicyRow[]): Level | "mixed" {
  const open = rows.filter((r) => !r.protected);
  const all = open.length ? open : rows;
  const first = (all[0]?.effect ?? "default") as Level;
  return all.every((r) => (r.effect ?? "default") === first) ? first : "mixed";
}

/** Trust levels: one setting per area, applied to each of its tools. Sending, deleting,
 * paying and booking still always ask (only "Never" changes them, to blocked). */
function AreaTrust({ rows, onChanged }: { rows: ToolPolicyRow[]; onChanged: (rows: ToolPolicyRow[]) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const areas = AREAS.map((a) => ({ ...a, rows: rows.filter((r) => a.prefixes.some((p) => r.tool.startsWith(p))) })).filter(
    (a) => a.rows.length > 0,
  );
  async function set(area: (typeof areas)[number], level: Level) {
    setBusy(true);
    setError(null);
    const next = new Map(rows.map((r) => [r.tool, r]));
    try {
      for (const r of area.rows) {
        // Protected tools can't be allowed: they keep asking unless the area is blocked.
        const effect: Level = r.protected ? (level === "deny" ? "deny" : "default") : level;
        if ((r.effect ?? "default") === effect) continue;
        next.set(r.tool, await securityApi.setToolPolicy(r.tool, effect));
      }
    } catch (e) {
      setError(errText(e));
    } finally {
      onChanged(rows.map((r) => next.get(r.tool) ?? r));
      setBusy(false);
    }
  }
  return (
    <div className="space-y-2" data-testid="trust-levels">
      <p className="text-sm font-medium text-zinc-200">Trust levels</p>
      <p className="text-xs text-zinc-500">
        How much Vero may do in each area without asking, for everyone on this server. &ldquo;Go ahead&rdquo; only
        skips the question for reading and everyday changes; sending, deleting, paying and booking always ask.
      </p>
      <ul aria-label="Trust levels" className="space-y-1">
        {areas.map((a) => {
          const level = areaLevel(a.rows);
          return (
            <li key={a.name} className="flex items-center gap-2 text-sm">
              <span className="min-w-0 flex-1">
                {a.name}{" "}
                <span className="text-xs text-zinc-500">
                  ({a.rows.length} tool{a.rows.length === 1 ? "" : "s"}
                  {a.rows.some((r) => r.protected) ? ", sending and deleting always ask" : ""})
                </span>
              </span>
              <select
                aria-label={`Trust level for ${a.name}`}
                value={level}
                disabled={busy}
                onChange={(e) => void set(a, e.target.value as Level)}
                className={selectCls}
              >
                {level === "mixed" && <option value="mixed">Mixed (set per tool below)</option>}
                {LEVELS.map((l) => (
                  <option key={l.value} value={l.value}>
                    {l.label}
                  </option>
                ))}
              </select>
            </li>
          );
        })}
      </ul>
      {error && (
        <p role="alert" className="text-sm text-red-400">
          {error}
        </p>
      )}
    </div>
  );
}

/** The approval policy: which tools always ask. The owner may change the others. */
export function ToolPolicy({ isOwner }: { isOwner: boolean }) {
  const [rows, setRows] = useState<ToolPolicyRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(async () => setRows(await securityApi.toolPolicy()), []);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load().catch((e) => setError(errText(e)));
  }, [load]);

  async function change(tool: string, effect: "ask" | "deny" | "allow" | "default") {
    setError(null);
    try {
      const row = await securityApi.setToolPolicy(tool, effect);
      setRows((rs) => rs?.map((r) => (r.tool === tool ? row : r)) ?? null);
    } catch (e) {
      setError(errText(e));
    }
  }

  if (!rows) return error ? <p className="text-sm text-red-400">{error}</p> : null;
  const locked = rows.filter((r) => r.protected);
  const others = rows.filter((r) => !r.protected);
  return (
    <div className="space-y-3" data-testid="tool-policy">
      {isOwner && <AreaTrust rows={rows} onChanged={setRows} />}
      <p className="text-xs text-zinc-500">
        Anything that sends, deletes, pays or books always asks you first, in every mode, and is only queued when
        nobody is watching. Nobody can switch that off.
      </p>
      <ul aria-label="Always asks" className="space-y-1">
        {locked.map((r) => (
          <li key={r.tool} className="flex items-center gap-2 text-sm">
            <span className="rounded bg-amber-400/15 px-1.5 py-0.5 text-[11px] font-medium text-amber-200">
              Always asks
            </span>
            <span className="min-w-0 flex-1 truncate" title={r.description}>
              {toolLabel(r.tool)} <span className="text-xs text-zinc-500">({ACTION[r.action] ?? r.action})</span>
            </span>
            {r.effect === "deny" && <span className="text-xs text-red-300">blocked</span>}
            {isOwner && (
              <select
                aria-label={`Policy for ${toolLabel(r.tool)}`}
                value={r.effect === "deny" ? "deny" : "default"}
                onChange={(e) => void change(r.tool, e.target.value as "deny" | "default")}
                className={selectCls}
              >
                <option value="default">Ask</option>
                <option value="deny">Block</option>
              </select>
            )}
          </li>
        ))}
      </ul>
      {isOwner && (
        <details>
          <summary className="cursor-pointer text-sm font-medium">Other tools ({others.length})</summary>
          <p className="mt-1 text-xs text-zinc-500">
            For everyone on this server. &ldquo;Ask&rdquo; and &ldquo;Block&rdquo; win over each person&apos;s mode and
            allow rules; &ldquo;Allow&rdquo; skips the question only where their mode would ask, never over their own
            ask rules, and never for web reads after outside content.
          </p>
          <ul aria-label="Tool policy" className="mt-2 space-y-1">
            {others.map((r) => (
              <li key={r.tool} className="flex items-center gap-2 text-sm">
                <span className="min-w-0 flex-1 truncate" title={r.description}>
                  {toolLabel(r.tool)} <span className="text-xs text-zinc-500">({ACTION[r.action] ?? r.action})</span>
                </span>
                <select
                  aria-label={`Policy for ${toolLabel(r.tool)}`}
                  value={r.effect ?? "default"}
                  onChange={(e) => void change(r.tool, e.target.value as "ask" | "deny" | "allow" | "default")}
                  className={selectCls}
                >
                  <option value="default">Each person&apos;s settings</option>
                  <option value="ask">Ask</option>
                  <option value="allow">Allow</option>
                  <option value="deny">Block</option>
                </select>
              </li>
            ))}
          </ul>
        </details>
      )}
      {error && (
        <p role="alert" className="text-sm text-red-400">
          {error}
        </p>
      )}
    </div>
  );
}

function when(iso: string | null, empty: string): string {
  if (!iso) return empty;
  const d = new Date(iso);
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

/** Every stored credential: what it may do, when it was last used, when it expires. */
export function ConnectionsList() {
  const [rows, setRows] = useState<ConnectionRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<string | null>(null);
  const load = useCallback(async () => setRows(await securityApi.connections()), []);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load().catch((e) => setError(errText(e)));
  }, [load]);

  async function revoke(r: ConnectionRow) {
    setError(null);
    try {
      await securityApi.revoke(r.kind, r.id);
      setConfirm(null);
      await load();
    } catch (e) {
      setError(errText(e));
    }
  }

  if (!rows) return error ? <p className="text-sm text-red-400">{error}</p> : null;
  return (
    <div className="space-y-2" data-testid="connections-list">
      <p className="text-xs text-zinc-500">
        Each service has its own access, limited to what it needs. Access expires and must be connected again;
        revoking stops it at once.
      </p>
      {rows.length === 0 ? (
        <p className="text-sm text-zinc-500">Nothing is connected.</p>
      ) : (
        <ul aria-label="Connections" className="space-y-2">
          {rows.map((r) => {
            const key = `${r.kind}:${r.id}`;
            return (
              <li key={key} className="rounded-xl border border-white/10 bg-white/[0.03] p-3 text-sm">
                <div className="flex items-center gap-2">
                  <span className="min-w-0 flex-1 truncate font-medium">{r.name}</span>
                  <span
                    className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${
                      r.status === "active" ? "bg-emerald-400/15 text-emerald-200" : "bg-red-400/15 text-red-200"
                    }`}
                  >
                    {r.status === "active" ? "Active" : r.status === "expired" ? "Expired" : "Revoked"}
                  </span>
                </div>
                <ul className="mt-1 list-disc pl-4 text-xs text-zinc-400">
                  {r.scopes.map((s) => (
                    <li key={s}>{s}</li>
                  ))}
                </ul>
                <p className="mt-1 text-xs text-zinc-500">
                  Last used: {when(r.last_used_at, "never")} · Expires: {when(r.expires_at, "never")}
                  {r.owner_only ? " · for everyone on this server" : ""}
                </p>
                {r.status !== "revoked" &&
                  (confirm === key ? (
                    <div className="mt-2 flex items-center gap-2 text-xs">
                      <span className="text-zinc-300">Revoke access now?</span>
                      <button
                        className="rounded-lg bg-red-600 px-2.5 py-1 font-medium text-white"
                        onClick={() => void revoke(r)}
                      >
                        Revoke
                      </button>
                      <button className="text-zinc-400 hover:underline" onClick={() => setConfirm(null)}>
                        Cancel
                      </button>
                    </div>
                  ) : (
                    <button
                      className="mt-2 text-xs text-red-300 hover:underline"
                      aria-label={`Revoke ${r.name}`}
                      onClick={() => setConfirm(key)}
                    >
                      Revoke…
                    </button>
                  ))}
              </li>
            );
          })}
        </ul>
      )}
      {error && (
        <p role="alert" className="text-sm text-red-400">
          {error}
        </p>
      )}
    </div>
  );
}

const GROUPS: { id: AuditGroup; label: string }[] = [
  { id: "all", label: "Everything" },
  { id: "signin", label: "Sign-ins" },
  { id: "approvals", label: "Approvals" },
  { id: "connections", label: "Connections" },
  { id: "settings", label: "Settings" },
  { id: "alerts", label: "Alerts" },
];

function detailText(d: Record<string, unknown>): string {
  return Object.entries(d)
    .filter(([, v]) => v !== null && v !== undefined && v !== "")
    .map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : String(v)}`)
    .join(" · ");
}

/** The audit log: sign-ins, approvals, connector changes, settings and alerts, newest first. */
export function AuditLogView() {
  const [group, setGroup] = useState<AuditGroup>("all");
  const [rows, setRows] = useState<AuditRow[] | null>(null);
  const [more, setMore] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    securityApi
      .audit(group)
      .then((r) => {
        if (!live) return;
        setRows(r);
        setMore(r.length === 50);
        setError(null);
      })
      .catch((e) => live && setError(errText(e)));
    return () => {
      live = false;
    };
  }, [group]);

  async function loadMore() {
    if (!rows?.length) return;
    try {
      const next = await securityApi.audit(group, rows[rows.length - 1].id);
      setRows([...rows, ...next]);
      setMore(next.length === 50);
    } catch (e) {
      setError(errText(e));
    }
  }

  return (
    <div className="space-y-2" data-testid="audit-log">
      <label className="flex items-center gap-2 text-xs text-zinc-400">
        Show
        <select className={selectCls} value={group} onChange={(e) => setGroup(e.target.value as AuditGroup)}>
          {GROUPS.map((g) => (
            <option key={g.id} value={g.id}>
              {g.label}
            </option>
          ))}
        </select>
      </label>
      {rows && rows.length === 0 && <p className="text-sm text-zinc-500">Nothing recorded yet.</p>}
      {rows && rows.length > 0 && (
        <ul aria-label="Audit log" className="max-h-80 space-y-1 overflow-y-auto pr-1">
          {rows.map((r) => (
            <li key={r.id} className="rounded-lg border border-white/5 bg-white/[0.02] px-2.5 py-1.5 text-xs">
              <div className="flex items-center gap-2">
                <span
                  className={`font-mono ${r.action.startsWith("alert.") || r.action.startsWith("injection.") ? "text-amber-300" : "text-zinc-200"}`}
                >
                  {r.action}
                </span>
                <span className="ml-auto shrink-0 text-zinc-500">
                  {new Date(r.at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}
                </span>
              </div>
              <p className="truncate text-zinc-500" title={detailText(r.detail)}>
                {r.user ?? "unknown user"}
                {Object.keys(r.detail).length > 0 ? ` · ${detailText(r.detail)}` : ""}
              </p>
            </li>
          ))}
        </ul>
      )}
      {more && (
        <button className="vero-chip" onClick={() => void loadMore()}>
          Load more
        </button>
      )}
      {error && (
        <p role="alert" className="text-sm text-red-400">
          {error}
        </p>
      )}
    </div>
  );
}
