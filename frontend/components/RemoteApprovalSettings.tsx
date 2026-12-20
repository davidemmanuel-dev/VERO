"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, ApiError, type RemoteApprovalStatus } from "@/lib/api";

const field =
  "w-full rounded-lg border border-zinc-300 bg-transparent px-3 py-2 text-sm outline-none focus:border-blue-500 dark:border-zinc-700";
const btn = "rounded-lg border border-zinc-300 px-3 py-1.5 text-sm dark:border-zinc-700 disabled:opacity-50";
const primary = "rounded-lg vero-primary px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50";
const errText = (e: unknown) => (e instanceof ApiError ? e.message : "Something went wrong");

/** Approve a waiting tool call from a phone call: PIN first, then 1 to approve or 2 to deny. */
export function RemoteApprovalSettings({ needsCode }: { needsCode: boolean }) {
  const [info, setInfo] = useState<RemoteApprovalStatus | null>(null);
  const [pin, setPin] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [editing, setEditing] = useState(false);
  const [msg, setMsg] = useState<{ ok?: string; error?: string }>({});
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setInfo(await api.remoteApproval());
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

  function savePin(e: FormEvent) {
    e.preventDefault();
    void run(async () => {
      await api.setRemoteApprovalPin(pin, password, needsCode ? code : undefined);
      setPin("");
      setPassword("");
      setCode("");
      setEditing(false);
      return "PIN saved. Vero keeps only a hash of it.";
    });
  }

  if (!info) return msg.error ? <p className="text-sm text-red-600">{msg.error}</p> : null;
  const locked = info.locked_until ? new Date(info.locked_until) : null;
  const canEnable = info.available && info.pin_set && info.phone_verified;

  return (
    <div className="space-y-3 text-sm" aria-label="Remote approval settings">
      <p className="text-xs text-zinc-500">
        When a tool call waits for your approval and you haven&apos;t answered in Vero for a minute, Vero can phone your
        confirmed number. Enter your PIN, hear which tool is waiting, then press 1 to approve or 2 to deny. The
        details stay in Vero; the call never reads them out.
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

      {!info.available ? (
        <p className="text-zinc-500">
          Remote approval isn&apos;t set up on this server. The operator adds the Twilio settings and a public https
          address (VERO_REMOTE_APPROVAL_PUBLIC_URL in .env) to turn it on.
        </p>
      ) : (
        <>
          {locked && (
            <p role="alert" className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-2 text-amber-300">
              Locked after too many wrong PINs, until {locked.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}.
              If that wasn&apos;t you, change your PIN.
            </p>
          )}
          {!info.phone_verified && (
            <p className="text-zinc-500">Confirm your phone number under Notifications first.</p>
          )}

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              className="vero-chip min-h-9 rounded-full px-3 py-1.5"
              aria-pressed={info.enabled}
              disabled={busy || (!info.enabled && !canEnable)}
              onClick={() =>
                void run(async () => {
                  await api.setRemoteApproval(!info.enabled);
                  return info.enabled ? "Remote approval is off." : "Remote approval is on.";
                })
              }
            >
              {info.enabled ? "Phone approval on" : "Phone approval off"}
            </button>
            <span className="text-xs text-zinc-500">
              PIN: {info.pin_set ? "set" : "not set"}
            </span>
          </div>

          {editing || !info.pin_set ? (
            <form onSubmit={savePin} className="space-y-2" aria-label="Set approval PIN">
              <label className="block space-y-1">
                <span className="text-xs text-zinc-500">
                  New PIN ({info.pin_min} to {info.pin_max} digits, not 123456 or 111111)
                </span>
                <input
                  className={field}
                  type="password"
                  inputMode="numeric"
                  autoComplete="off"
                  pattern={`[0-9]{${info.pin_min},${info.pin_max}}`}
                  minLength={info.pin_min}
                  maxLength={info.pin_max}
                  value={pin}
                  onChange={(e) => setPin(e.target.value.replace(/\D/g, ""))}
                  required
                />
              </label>
              <label className="block space-y-1">
                <span className="text-xs text-zinc-500">Your Vero password, to confirm it&apos;s you</span>
                <input
                  className={field}
                  type="password"
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                />
              </label>
              {needsCode && (
                <label className="block space-y-1">
                  <span className="text-xs text-zinc-500">Two-factor code</span>
                  <input
                    className={field}
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    value={code}
                    onChange={(e) => setCode(e.target.value)}
                    required
                  />
                </label>
              )}
              <div className="flex gap-2">
                <button className={primary} type="submit" disabled={busy}>
                  Save PIN
                </button>
                {info.pin_set && (
                  <button type="button" className={btn} disabled={busy} onClick={() => setEditing(false)}>
                    Cancel
                  </button>
                )}
              </div>
            </form>
          ) : (
            <div className="flex flex-wrap gap-2">
              <button type="button" className={btn} disabled={busy} onClick={() => setEditing(true)}>
                Change PIN
              </button>
              <button
                type="button"
                className="rounded-lg border border-red-500/50 px-3 py-1.5 text-sm text-red-400 disabled:opacity-50"
                disabled={busy}
                onClick={() =>
                  void run(async () => {
                    if (!confirm("Remove your PIN? Phone approval turns off until you set a new one.")) return;
                    await api.clearRemoteApprovalPin();
                    return "PIN removed. Phone approval is off.";
                  })
                }
              >
                Remove PIN
              </button>
            </div>
          )}
          <p className="text-xs text-zinc-500">
            Three wrong PINs end a call; five in a row lock phone approval for 30 minutes. Each call covers one exact
            request and stops working after 5 minutes.
          </p>
        </>
      )}
    </div>
  );
}
