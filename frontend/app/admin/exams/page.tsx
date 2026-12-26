"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import Badge from "@/components/Badge";
import Shell from "@/components/Shell";
import { api } from "@/lib/api";
import type { ExamListItem } from "@/lib/types";
import { useAuth } from "@/lib/useAuth";
import { usePoll } from "@/lib/usePoll";

export default function ExamsPage() {
  const { user, loading, logout } = useAuth("admin");
  const [items, setItems] = useState<ExamListItem[]>([]);
  const [error, setError] = useState("");
  const load = useCallback(() => api<ExamListItem[]>("/admin/exams").then(setItems).catch((e) => setError(e.message)), []);
  useEffect(() => { if (user) load(); }, [user, load]);
  usePoll(load, items.some((e) => e.generation_status === "queued" || e.generation_status === "running"));

  if (loading || !user) return <p className="p-8 text-sm text-slate-500">Loading…</p>;
  return (
    <Shell user={user} onLogout={logout}>
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Exams &amp; Results</h1>
          <p className="text-sm text-slate-500">Create AI-powered exams, publish assignments, and review student marks</p>
        </div>
        <Link href="/admin/exams/new" className="btn-primary">+ Create exam</Link>
      </div>
      {error && <p role="alert" className="mb-3 rounded bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
      <div className="card overflow-x-auto p-0">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-50 text-slate-600"><tr><th className="px-4 py-2">Title</th><th className="px-4 py-2">Questions</th><th className="px-4 py-2">Marks</th><th className="px-4 py-2">Duration</th><th className="px-4 py-2">Status</th><th className="px-4 py-2 text-right">Results</th></tr></thead>
          <tbody>
            {items.length === 0 && <tr><td colSpan={6} className="px-4 py-6 text-center text-slate-500">No exams yet. Upload some material, then create an exam.</td></tr>}
            {items.map((e) => (
              <tr key={e.id} className="border-t border-slate-100">
                <td className="px-4 py-2"><Link className="font-medium text-indigo-700 hover:underline" href={`/admin/exams/${e.id}`}>{e.title}</Link></td>
                <td className="px-4 py-2">{e.question_count}</td>
                <td className="px-4 py-2">{e.total_marks}</td>
                <td className="px-4 py-2">{e.duration_minutes} min</td>
                <td className="px-4 py-2 space-x-1">
                  <Badge color={e.status === "published" ? "green" : "slate"}>{e.status}</Badge>
                  {(e.generation_status === "queued" || e.generation_status === "running") && <Badge color="amber">generating…</Badge>}
                  {e.generation_status === "failed" && <Badge color="red">generation failed</Badge>}
                </td>
                <td className="px-4 py-2 text-right">
                  {e.status === "published" ? (
                    <Link href={`/admin/exams/${e.id}/results`} className="btn-secondary py-1 text-xs">Results</Link>
                  ) : (
                    <span className="text-xs text-slate-400">—</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Shell>
  );
}
