"use client";

import { ChangeEvent, FormEvent, useCallback, useEffect, useState } from "react";
import Credentials, { Credential } from "@/components/Credentials";
import Shell from "@/components/Shell";
import { api, json } from "@/lib/api";
import type { Batch, ImportResult, StudentList, User } from "@/lib/types";
import { useAuth } from "@/lib/useAuth";

const PAGE_SIZE = 20;

export default function StudentsPage() {
  const { user, loading, logout } = useAuth("admin");
  const [data, setData] = useState<StudentList>({ items: [], total: 0, page: 1, page_size: PAGE_SIZE });
  const [batches, setBatches] = useState<Batch[]>([]);
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [batchFilter, setBatchFilter] = useState("");
  const [page, setPage] = useState(1);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [creds, setCreds] = useState<Credential[]>([]);
  const [showAdd, setShowAdd] = useState(false);
  const [form, setForm] = useState({ email: "", full_name: "", batch_id: "" });
  const [importResult, setImportResult] = useState<ImportResult | null>(null);

  const load = useCallback(() => {
    const p = new URLSearchParams({ page: String(page), page_size: String(PAGE_SIZE) });
    if (query) p.set("search", query);
    if (batchFilter) p.set("batch_id", batchFilter);
    return api<StudentList>(`/admin/students?${p}`).then(setData).catch((e) => setError(e.message));
  }, [page, query, batchFilter]);

  const loadBatches = useCallback(() => api<Batch[]>("/admin/batches").then(setBatches).catch(() => {}), []);

  useEffect(() => { if (user) load(); }, [user, load]);
  useEffect(() => { if (user) loadBatches(); }, [user, loadBatches]);
  useEffect(() => {
    const t = setTimeout(() => { setQuery(search.trim()); setPage(1); }, 300);
    return () => clearTimeout(t);
  }, [search]);

  async function run(fn: () => Promise<void>) {
    setError(""); setNotice("");
    try { await fn(); } catch (e) { setError((e as Error).message); }
  }

  const addStudent = (e: FormEvent) => { e.preventDefault(); return run(async () => {
    const res = await api<{ student: User; temp_password: string | null }>("/admin/students", {
      method: "POST",
      ...json({ email: form.email, full_name: form.full_name, batch_id: form.batch_id ? Number(form.batch_id) : null }),
    });
    if (res.temp_password) setCreds([{ email: res.student.email, full_name: res.student.full_name, temp_password: res.temp_password }]);
    setForm({ email: "", full_name: "", batch_id: "" });
    setShowAdd(false);
    setNotice("Student created");
    await Promise.all([load(), loadBatches()]);
  }); };

  const importCsv = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    return run(async () => {
      const fd = new FormData();
      fd.append("file", file);
      const res = await api<ImportResult>("/admin/students/import", { method: "POST", body: fd });
      setImportResult(res);
      setCreds(res.created.filter((c) => c.temp_password).map((c) => ({ email: c.email, full_name: c.full_name, temp_password: c.temp_password as string })));
      setNotice(`Imported ${res.created.length} student(s), skipped ${res.skipped.length}`);
      await Promise.all([load(), loadBatches()]);
    });
  };

  const resetPw = (s: User) => {
    if (!window.confirm(`Reset password for ${s.email}?`)) return;
    return run(async () => {
      const r = await api<{ temp_password: string }>(`/admin/students/${s.id}/reset-password`, { method: "POST" });
      setCreds([{ email: s.email, full_name: s.full_name, temp_password: r.temp_password }]);
    });
  };

  const toggleActive = (s: User) => run(async () => {
    await api(`/admin/students/${s.id}`, { method: "PATCH", ...json({ is_active: !s.is_active }) });
    await load();
  });

  const changeBatch = (s: User, value: string) => run(async () => {
    await api(`/admin/students/${s.id}`, { method: "PATCH", ...json(value ? { batch_id: Number(value) } : { clear_batch: true }) });
    await Promise.all([load(), loadBatches()]);
  });

  if (loading || !user) return <p className="p-8 text-sm text-slate-500">Loading…</p>;
  const pages = Math.max(1, Math.ceil(data.total / PAGE_SIZE));

  return (
    <Shell user={user} onLogout={logout}>
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Students Directory</h1>
          <p className="text-sm text-slate-500">Manage student accounts, batch assignments, and credentials</p>
        </div>
        <div className="flex gap-2">
          <label className="btn-secondary cursor-pointer">
            Import CSV
            <input type="file" accept=".csv,text/csv" className="hidden" onChange={importCsv} />
          </label>
          <button className="btn-primary" onClick={() => setShowAdd((v) => !v)}>+ Add student</button>
        </div>
      </div>

      <div className="mb-5 grid gap-3 sm:grid-cols-3">
        <div className="card">
          <div className="text-xs font-medium text-slate-500">Total Students</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums text-slate-900">{data.total}</div>
        </div>
        <div className="card">
          <div className="text-xs font-medium text-slate-500">Batches</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums text-slate-900">{batches.length}</div>
        </div>
        <div className="card">
          <div className="text-xs font-medium text-slate-500">Active on Page</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums text-emerald-700">{data.items.filter((s) => s.is_active).length}</div>
        </div>
      </div>

      {error && <p role="alert" className="mb-3 rounded bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
      {notice && <p className="mb-3 rounded bg-green-50 px-3 py-2 text-sm text-green-700">{notice}</p>}
      {creds.length > 0 && <Credentials items={creds} onClose={() => setCreds([])} />}

      {showAdd && (
        <form onSubmit={addStudent} className="card mb-4 grid gap-3 sm:grid-cols-4">
          <input className="input" type="email" required placeholder="Email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
          <input className="input" required placeholder="Full name" maxLength={200} value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} />
          <select className="input" value={form.batch_id} onChange={(e) => setForm({ ...form, batch_id: e.target.value })}>
            <option value="">No batch</option>
            {batches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
          </select>
          <button className="btn-primary">Create</button>
        </form>
      )}

      {importResult && importResult.skipped.length > 0 && (
        <div className="card mb-4">
          <div className="mb-2 flex justify-between text-sm font-medium"><span>Skipped rows ({importResult.skipped.length})</span><button className="text-slate-500" onClick={() => setImportResult(null)}>Close</button></div>
          <ul className="max-h-40 overflow-auto text-xs text-slate-700">
            {importResult.skipped.map((s) => <li key={s.row}>Row {s.row}: {s.email || "(blank)"} — {s.reason}</li>)}
          </ul>
        </div>
      )}
      <p className="mb-3 text-xs text-slate-500">CSV columns: <code>email</code>, <code>full_name</code> (required); <code>batch</code>, <code>password</code> (optional). Max 500 rows.</p>

      <div className="mb-3 flex flex-wrap gap-2">
        <input className="input max-w-xs" placeholder="Search name or email" value={search} onChange={(e) => setSearch(e.target.value)} />
        <select className="input max-w-[12rem]" value={batchFilter} onChange={(e) => { setBatchFilter(e.target.value); setPage(1); }}>
          <option value="">All batches</option>
          {batches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
        </select>
      </div>

      <div className="card overflow-x-auto p-0">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-50 text-slate-600">
            <tr><th className="px-4 py-2">Name</th><th className="px-4 py-2">Email</th><th className="px-4 py-2">Batch</th><th className="px-4 py-2">Status</th><th className="px-4 py-2" /></tr>
          </thead>
          <tbody>
            {data.items.length === 0 && <tr><td colSpan={5} className="px-4 py-6 text-center text-slate-500">No students found</td></tr>}
            {data.items.map((s) => (
              <tr key={s.id} className="border-t border-slate-100">
                <td className="px-4 py-2">{s.full_name}</td>
                <td className="px-4 py-2">{s.email}</td>
                <td className="px-4 py-2">
                  <select className="input py-1" value={s.batch_id ?? ""} onChange={(e) => changeBatch(s, e.target.value)} aria-label={`Batch for ${s.email}`}>
                    <option value="">—</option>
                    {batches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
                  </select>
                </td>
                <td className="px-4 py-2">
                  <span className={`rounded-full px-2 py-0.5 text-xs ${s.is_active ? "bg-green-100 text-green-700" : "bg-slate-200 text-slate-600"}`}>{s.is_active ? "Active" : "Inactive"}</span>
                </td>
                <td className="px-4 py-2">
                  <div className="flex justify-end gap-2">
                    <button className="btn-secondary" onClick={() => resetPw(s)}>Reset password</button>
                    <button className={s.is_active ? "btn-danger" : "btn-secondary"} onClick={() => toggleActive(s)}>{s.is_active ? "Deactivate" : "Activate"}</button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="mt-3 flex items-center justify-end gap-2 text-sm">
        <button className="btn-secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
        <span>Page {page} of {pages}</span>
        <button className="btn-secondary" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</button>
      </div>
    </Shell>
  );
}
