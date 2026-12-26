"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { api, json } from "@/lib/api";
import type { Batch } from "@/lib/types";
import { useAuth } from "@/lib/useAuth";

export default function BatchesPage() {
  const { user, loading, logout } = useAuth("admin");
  const [batches, setBatches] = useState<Batch[]>([]);
  const [name, setName] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(() => api<Batch[]>("/admin/batches").then(setBatches).catch((e) => setError(e.message)), []);
  useEffect(() => { if (user) load(); }, [user, load]);

  async function add(e: FormEvent) {
    e.preventDefault();
    setError("");
    try {
      await api("/admin/batches", { method: "POST", ...json({ name }) });
      setName("");
      load();
    } catch (err) { setError((err as Error).message); }
  }

  async function rename(b: Batch) {
    const next = window.prompt("New batch name", b.name);
    if (!next || next.trim() === b.name) return;
    setError("");
    try { await api(`/admin/batches/${b.id}`, { method: "PATCH", ...json({ name: next }) }); load(); }
    catch (err) { setError((err as Error).message); }
  }

  async function remove(b: Batch) {
    if (!window.confirm(`Delete batch "${b.name}"?`)) return;
    setError("");
    try { await api(`/admin/batches/${b.id}`, { method: "DELETE" }); load(); }
    catch (err) { setError((err as Error).message); }
  }

  if (loading || !user) return <p className="p-8 text-sm text-slate-500">Loading…</p>;
  return (
    <Shell user={user} onLogout={logout}>
      <h1 className="mb-4 text-xl font-semibold">Batches</h1>
      <form onSubmit={add} className="mb-4 flex max-w-md gap-2">
        <input className="input" placeholder="New batch name" required maxLength={100} value={name} onChange={(e) => setName(e.target.value)} />
        <button className="btn-primary">Add</button>
      </form>
      {error && <p role="alert" className="mb-3 rounded bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
      <div className="card overflow-hidden p-0">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-50 text-slate-600"><tr><th className="px-4 py-2">Name</th><th className="px-4 py-2">Students</th><th className="px-4 py-2" /></tr></thead>
          <tbody>
            {batches.length === 0 && <tr><td colSpan={3} className="px-4 py-6 text-center text-slate-500">No batches yet</td></tr>}
            {batches.map((b) => (
              <tr key={b.id} className="border-t border-slate-100">
                <td className="px-4 py-2">{b.name}</td>
                <td className="px-4 py-2">{b.student_count}</td>
                <td className="flex justify-end gap-2 px-4 py-2">
                  <button className="btn-secondary" onClick={() => rename(b)}>Rename</button>
                  <button className="btn-danger" onClick={() => remove(b)}>Delete</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Shell>
  );
}
