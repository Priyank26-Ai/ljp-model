"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import Badge from "@/components/Badge";
import { api, json } from "@/lib/api";
import ProctoringModal from "@/components/ProctoringModal";
import type { AssignmentRow, Batch } from "@/lib/types";
import { usePoll } from "@/lib/usePoll";

const STATUS_COLOR = { not_started: "slate", in_progress: "amber", submitted: "green" } as const;
const iso = (v: string) => (v ? new Date(v).toISOString() : null);
const when = (s: string | null) => (s ? new Date(s).toLocaleString() : "—");

export default function AssignPanel({ examId }: { examId: number }) {
  const [batches, setBatches] = useState<Batch[]>([]);
  const [rows, setRows] = useState<AssignmentRow[]>([]);
  const [batchIds, setBatchIds] = useState<number[]>([]);
  const [all, setAll] = useState(false);
  const [emails, setEmails] = useState("");
  const [from, setFrom] = useState("");
  const [until, setUntil] = useState("");
  const [msg, setMsg] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [reviewing, setReviewing] = useState<AssignmentRow | null>(null);

  const load = useCallback(() => api<AssignmentRow[]>(`/admin/exams/${examId}/assignments`).then(setRows).catch((e) => setError(e.message)), [examId]);
  useEffect(() => { load(); api<Batch[]>("/admin/batches").then(setBatches).catch(() => {}); }, [load]);
  usePoll(load, rows.some((r) => r.attempt_status === "in_progress"), 10000);

  async function assign(e: FormEvent) {
    e.preventDefault();
    setError(""); setMsg(""); setBusy(true);
    try {
      const list = emails.split(/[\s,;]+/).map((x) => x.trim()).filter(Boolean);
      const r = await api<{ assigned: number; already_assigned: number; inactive_skipped: number; unknown_emails: string[] }>(`/admin/exams/${examId}/assign`, {
        method: "POST",
        ...json({ batch_ids: batchIds, emails: list, all_students: all, available_from: iso(from), available_until: iso(until) }),
      });
      setMsg(`Assigned ${r.assigned} new student(s). ${r.already_assigned} already assigned.${r.inactive_skipped ? ` ${r.inactive_skipped} inactive skipped.` : ""}${r.unknown_emails.length ? ` Unknown emails: ${r.unknown_emails.join(", ")}.` : ""}`);
      await load();
    } catch (err) { setError((err as Error).message); }
    setBusy(false);
  }

  async function unassign(r: AssignmentRow) {
    if (!window.confirm(`Remove ${r.full_name} from this exam?`)) return;
    try { await api(`/admin/exams/${examId}/assignments/${r.user_id}`, { method: "DELETE" }); await load(); }
    catch (err) { setError((err as Error).message); }
  }

  const counts = { total: rows.length, submitted: rows.filter((r) => r.attempt_status === "submitted").length, running: rows.filter((r) => r.attempt_status === "in_progress").length };

  return (
    <section className="card mb-6 space-y-4">
      <h2 className="font-medium">Assign to students</h2>
      <form onSubmit={assign} className="space-y-3 text-sm">
        <div className="flex flex-wrap gap-x-4 gap-y-1">
          <label className="flex items-center gap-1"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} />All students</label>
          {!all && batches.map((b) => (
            <label key={b.id} className="flex items-center gap-1">
              <input type="checkbox" checked={batchIds.includes(b.id)} onChange={(e) => setBatchIds(e.target.checked ? [...batchIds, b.id] : batchIds.filter((i) => i !== b.id))} />
              {b.name} <span className="text-xs text-slate-400">({b.student_count})</span>
            </label>
          ))}
        </div>
        <textarea className="input h-14" placeholder="Or individual student emails (comma or line separated)" value={emails} onChange={(e) => setEmails(e.target.value)} />
        <div className="grid gap-3 sm:grid-cols-2">
          <label><span className="mb-1 block font-medium">Opens at (optional)</span><input className="input" type="datetime-local" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
          <label><span className="mb-1 block font-medium">Closes at (optional)</span><input className="input" type="datetime-local" value={until} onChange={(e) => setUntil(e.target.value)} /></label>
        </div>
        <p className="text-xs text-slate-500">Each student gets the exam's full duration from the moment they start, but never beyond the closing time.</p>
        {error && <p role="alert" className="rounded bg-red-50 px-3 py-2 text-red-700">{error}</p>}
        {msg && <p className="rounded bg-green-50 px-3 py-2 text-green-700">{msg}</p>}
        <button className="btn-primary" disabled={busy || (!all && batchIds.length === 0 && !emails.trim())}>{busy ? "Assigning…" : "Assign"}</button>
      </form>

      {rows.length > 0 && (
        <div>
          <p className="mb-2 text-sm text-slate-600">{counts.total} assigned · {counts.running} in progress · {counts.submitted} submitted</p>
          <div className="max-h-96 overflow-auto rounded border border-slate-200">
            <table className="w-full text-left text-sm">
              <thead className="sticky top-0 bg-slate-50 text-slate-600"><tr><th className="px-3 py-2">Student</th><th className="px-3 py-2">Batch</th><th className="px-3 py-2">Status</th><th className="px-3 py-2">Started</th><th className="px-3 py-2">Submitted</th><th className="px-3 py-2">Proctoring</th><th className="px-3 py-2" /></tr></thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.user_id} className="border-t border-slate-100">
                    <td className="px-3 py-1.5"><div>{r.full_name}</div><div className="text-xs text-slate-500">{r.email}</div></td>
                    <td className="px-3 py-1.5">{r.batch_name ?? "—"}</td>
                    <td className="px-3 py-1.5"><Badge color={STATUS_COLOR[r.attempt_status]}>{r.attempt_status.replace("_", " ")}</Badge>{r.submit_reason === "timeout" && <span className="ml-1 text-xs text-amber-700">auto (time up)</span>}</td>
                    <td className="px-3 py-1.5 text-xs">{when(r.started_at)}</td>
                    <td className="px-3 py-1.5 text-xs">{when(r.submitted_at)}</td>
                    <td className="px-3 py-1.5 text-xs">
                      {r.attempt_status === "not_started" ? "—" : (
                        <button className="underline" onClick={() => setReviewing(r)}>
                          {r.violation_count} violation{r.violation_count === 1 ? "" : "s"}{r.snapshot_count > 0 && ` · ${r.snapshot_count} photos`}
                        </button>
                      )}
                      {r.submit_reason === "violations" && <span className="ml-1 text-red-700">auto (violations)</span>}
                    </td>
                    <td className="px-3 py-1.5 text-right">{r.attempt_status === "not_started" && <button className="text-xs text-red-600 underline" onClick={() => unassign(r)}>Remove</button>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      {reviewing && <ProctoringModal examId={examId} userId={reviewing.user_id} onClose={() => { setReviewing(null); load(); }} />}
    </section>
  );
}
