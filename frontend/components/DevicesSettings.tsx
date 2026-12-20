"use client";

import { useCallback, useEffect, useState } from "react";
import { api, ApiError, type Device, type DevicesOverview, type LaunchItem } from "@/lib/api";

const field =
  "w-full rounded-lg border border-zinc-300 bg-transparent px-3 py-2 text-sm outline-none focus:border-blue-500 dark:border-zinc-700";
const btn = "rounded-lg border border-zinc-300 px-3 py-1.5 text-sm dark:border-zinc-700 disabled:opacity-50";
const primary = "rounded-lg vero-primary px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50";
const errText = (e: unknown) => (e instanceof ApiError ? e.message : "Something went wrong");

const STATUS: Record<string, string> = {
  queued: "waiting",
  sent: "running",
  done: "done",
  failed: "failed",
  expired: "PC didn't answer",
};

function seen(d: Device): string {
  if (d.paused) return "paused";
  if (d.online) return "online";
  if (!d.last_seen_at) return "never seen";
  return `last seen ${new Date(d.last_seen_at).toLocaleString([], { dateStyle: "short", timeStyle: "short" })}`;
}

/** Vero Helper: pair a PC, choose what Vero may do there, pause it, remove it. */
export function DevicesSettings() {
  const [info, setInfo] = useState<DevicesOverview | null>(null);
  const [code, setCode] = useState<{ code: string; expires_at: string } | null>(null);
  const [msg, setMsg] = useState<{ ok?: string; error?: string }>({});
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setInfo(await api.devices());
    } catch (e) {
      setMsg({ error: errText(e) });
    }
  }, []);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  async function run(fn: () => Promise<string | void>) {
    setBusy(true);
    setMsg({});
    try {
      const ok = await fn();
      if (ok) setMsg({ ok });
      await load();
    } catch (e) {
      setMsg({ error: errText(e) });
    } finally {
      setBusy(false);
    }
  }

  if (!info) return msg.error ? <p className="text-sm text-red-600">{msg.error}</p> : null;

  return (
    <div className="space-y-3 text-sm" aria-label="Devices settings">
      <p className="text-xs text-zinc-500">
        The Vero Helper lets Vero do a few jobs on your own PCs: only the ones you switch on below, and only after
        you approve each request in the chat. On each PC, double-click <strong>Vero Helper</strong> in the Vero folder
        and type the code from <em>Pair a PC</em>. Everything Vero asks a PC to do is in the audit log.
      </p>
      {msg.error && (
        <p role="alert" className="text-sm text-red-600">
          {msg.error}
        </p>
      )}
      {msg.ok && (
        <p role="status" className="text-sm text-emerald-500">
          {msg.ok}
        </p>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          className={primary}
          disabled={busy}
          onClick={() =>
            void run(async () => {
              setCode(await api.devicePairingCode());
            })
          }
        >
          Pair a PC
        </button>
        {info.devices.length > 0 && (
          <button
            type="button"
            className={btn}
            disabled={busy}
            onClick={() => {
              if (!window.confirm("Disconnect every PC? Each one has to be paired again to work.")) return;
              void run(async () => {
                const r = await api.disconnectAllDevices();
                setCode(null);
                return `Disconnected ${r.removed} PC${r.removed === 1 ? "" : "s"}.`;
              });
            }}
          >
            Disconnect all
          </button>
        )}
      </div>

      {code && (
        <div className="rounded-lg border border-zinc-300 p-3 dark:border-zinc-700" role="status">
          <p>Type this code in the Vero Helper on the PC:</p>
          <p className="my-1 font-mono text-lg tracking-wider">{code.code}</p>
          <p className="text-xs text-zinc-500">
            It works once, until {new Date(code.expires_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}.
          </p>
        </div>
      )}

      {info.devices.length === 0 ? (
        <p className="text-zinc-500">No PCs paired yet.</p>
      ) : (
        <ul className="space-y-3">
          {info.devices.map((d) => (
            <DeviceRow key={d.id} device={d} jobs={info.jobs} busy={busy} run={run} />
          ))}
        </ul>
      )}

      {info.recent.length > 0 && (
        <details>
          <summary className="cursor-pointer text-xs text-zinc-500">Recent jobs</summary>
          <ul className="mt-2 space-y-1 text-xs text-zinc-500">
            {info.recent.slice(0, 15).map((a) => (
              <li key={a.id}>
                {new Date(a.created_at).toLocaleString([], { dateStyle: "short", timeStyle: "short" })} · {a.device} ·{" "}
                {info.jobs.find((j) => j.name === a.job)?.label ?? a.job} · {STATUS[a.status] ?? a.status}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

function DeviceRow({
  device: d,
  jobs,
  busy,
  run,
}: {
  device: Device;
  jobs: DevicesOverview["jobs"];
  busy: boolean;
  run: (fn: () => Promise<string | void>) => Promise<void>;
}) {
  const [list, setList] = useState<LaunchItem[]>(d.launch_list);
  const [newName, setNewName] = useState("");
  const [newTarget, setNewTarget] = useState("");

  function setJob(name: string, on: boolean) {
    const next = on ? [...d.jobs, name] : d.jobs.filter((j) => j !== name);
    void run(async () => {
      await api.changeDevice(d.id, { jobs: next });
    });
  }

  function saveList(next: LaunchItem[]) {
    void run(async () => {
      const saved = await api.changeDevice(d.id, { launch_list: next });
      setList(saved.launch_list);
      setNewName("");
      setNewTarget("");
      return "List saved.";
    });
  }

  return (
    <li className="space-y-2 rounded-lg border border-zinc-300 p-3 dark:border-zinc-700" aria-label={d.name}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-medium">
          {d.name} <span className="text-xs font-normal text-zinc-500">({seen(d)})</span>
        </span>
        <span className="flex gap-2">
          <button
            type="button"
            className="vero-chip min-h-9 rounded-full px-3 py-1.5"
            aria-pressed={d.paused}
            disabled={busy}
            onClick={() =>
              void run(async () => {
                await api.changeDevice(d.id, { paused: !d.paused });
                return d.paused ? `${d.name} is back on.` : `${d.name} is paused: Vero can't ask it for anything.`;
              })
            }
          >
            {d.paused ? "Resume" : "Pause"}
          </button>
          <button
            type="button"
            className={btn}
            disabled={busy}
            onClick={() => {
              if (!window.confirm(`Remove ${d.name}? Its key stops working at once.`)) return;
              void run(async () => {
                await api.removeDevice(d.id);
                return `${d.name} removed.`;
              });
            }}
          >
            Remove
          </button>
        </span>
      </div>

      <fieldset className="space-y-1">
        <legend className="text-xs text-zinc-500">What Vero may ask this PC to do (each one waits for your OK)</legend>
        {jobs.map((j) => (
          <label key={j.name} className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={d.jobs.includes(j.name)}
              disabled={busy}
              onChange={(e) => setJob(j.name, e.target.checked)}
            />
            {j.label}
          </label>
        ))}
      </fieldset>

      {d.jobs.includes("open") && (
        <div className="space-y-2">
          <p className="text-xs text-zinc-500">
            Apps and websites Vero may open here. Websites must start with https://; for an app, type its name (like
            notepad) or its full path.
          </p>
          {list.length > 0 && (
            <ul className="space-y-1">
              {list.map((i) => (
                <li key={i.name} className="flex items-center justify-between gap-2">
                  <span>
                    {i.name} <span className="text-xs text-zinc-500">{i.target}</span>
                  </span>
                  <button
                    type="button"
                    className={btn}
                    disabled={busy}
                    aria-label={`Remove ${i.name} from the list`}
                    onClick={() => saveList(list.filter((x) => x.name !== i.name))}
                  >
                    Remove
                  </button>
                </li>
              ))}
            </ul>
          )}
          <form
            className="flex flex-wrap gap-2"
            aria-label={`Add an app or website to ${d.name}`}
            onSubmit={(e) => {
              e.preventDefault();
              saveList([...list, { name: newName.trim(), target: newTarget.trim() }]);
            }}
          >
            <label className="min-w-32 flex-1">
              <span className="text-xs text-zinc-500">Name</span>
              <input className={field} placeholder="Spotify" value={newName} onChange={(e) => setNewName(e.target.value)} />
            </label>
            <label className="min-w-48 flex-[2]">
              <span className="text-xs text-zinc-500">App or https address</span>
              <input
                className={field}
                placeholder="spotify or https://…"
                value={newTarget}
                onChange={(e) => setNewTarget(e.target.value)}
              />
            </label>
            <button type="submit" className={`${btn} self-end`} disabled={busy || !newName.trim() || !newTarget.trim()}>
              Add
            </button>
          </form>
        </div>
      )}
    </li>
  );
}
