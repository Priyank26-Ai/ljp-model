"use client";

import { useRouter } from "next/navigation";
import { FormEvent, useState } from "react";
import { api, json } from "@/lib/api";
import { useAuth } from "@/lib/useAuth";

export default function ChangePasswordPage() {
  const router = useRouter();
  const { user, loading, logout } = useAuth(undefined, { allowMustChange: true });
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError("");
    if (next !== confirm) return setError("New passwords do not match");
    setBusy(true);
    try {
      await api("/auth/change-password", { method: "POST", ...json({ current_password: current, new_password: next }) });
      router.replace(user?.role === "admin" ? "/admin" : "/student");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed");
      setBusy(false);
    }
  }

  if (loading || !user) return <p className="p-8 text-sm text-slate-500">Loading…</p>;

  return (
    <div className="flex min-h-screen items-center justify-center p-4">
      <form onSubmit={submit} className="card w-full max-w-sm space-y-4">
        <div>
          <h1 className="text-xl font-semibold">Change password</h1>
          {user.must_change_password && <p className="text-sm text-slate-500">You must set a new password before continuing.</p>}
        </div>
        <label className="block text-sm">
          <span className="mb-1 block font-medium">Current password</span>
          <input className="input" type="password" required value={current} onChange={(e) => setCurrent(e.target.value)} />
        </label>
        <label className="block text-sm">
          <span className="mb-1 block font-medium">New password (8-72 characters)</span>
          <input className="input" type="password" required minLength={8} maxLength={72} value={next} onChange={(e) => setNext(e.target.value)} />
        </label>
        <label className="block text-sm">
          <span className="mb-1 block font-medium">Confirm new password</span>
          <input className="input" type="password" required value={confirm} onChange={(e) => setConfirm(e.target.value)} />
        </label>
        {error && <p role="alert" className="rounded bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
        <div className="flex gap-2">
          <button className="btn-primary flex-1" disabled={busy}>{busy ? "Saving…" : "Save password"}</button>
          <button type="button" className="btn-secondary" onClick={logout}>Log out</button>
        </div>
      </form>
    </div>
  );
}
