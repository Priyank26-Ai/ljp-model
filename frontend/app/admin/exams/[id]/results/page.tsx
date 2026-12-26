"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import Badge from "@/components/Badge";
import Shell from "@/components/Shell";
import { api } from "@/lib/api";
import type { AttemptResultRow, ExamResultsOut } from "@/lib/types";
import { useAuth } from "@/lib/useAuth";

const STATUS_COLOR = { not_started: "slate", in_progress: "amber", submitted: "green" } as const;
const GRADE_COLOR = { pending: "slate", partial: "amber", graded: "indigo" } as const;

function downloadCsv(data: ExamResultsOut) {
  // Prefix cells that a spreadsheet would execute as a formula (CSV injection).
  const esc = (v: string | number | null) => {
    let t = String(v ?? "");
    if (/^[=+\-@\t\r]/.test(t) && typeof v === "string") t = `'${t}`;
    return `"${t.replace(/"/g, '""')}"`;
  };
  const header = ["Name", "Email", "Batch", "Status", "Grading", "Score", "Max Score", "Percentage", "Submitted At"];
  const lines = [
    header.map(esc).join(","),
    ...data.attempts.map((r) =>
      [
        r.full_name,
        r.email,
        r.batch_name ?? "",
        r.attempt_status,
        r.grading_status,
        r.score ?? "",
        r.max_score ?? "",
        r.percentage !== null ? `${r.percentage}%` : "",
        r.submitted_at ?? "",
      ]
        .map(esc)
        .join(",")
    ),
  ];
  const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `exam-${data.exam_id}-results.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

export default function ExamResultsPage() {
  const { id } = useParams<{ id: string }>();
  const { user, loading, logout } = useAuth("admin");
  const [data, setData] = useState<ExamResultsOut | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    api<ExamResultsOut>(`/admin/exams/${id}/results`)
      .then(setData)
      .catch((e) => setError(e.message));
  }, [id]);

  useEffect(() => {
    if (user) load();
  }, [user, load]);

  if (loading || !user) return <p className="p-8 text-sm text-slate-500">Loading…</p>;

  return (
    <Shell user={user} onLogout={logout}>
      <Link href={`/admin/exams/${id}`} className="text-sm text-indigo-700 hover:underline">
        ← Back to exam
      </Link>

      {error && (
        <p role="alert" className="mt-3 rounded bg-red-50 px-3 py-2 text-sm text-red-700">
          {error}
        </p>
      )}

      {!data ? (
        <p className="mt-4 text-sm text-slate-500">Loading results…</p>
      ) : (
        <div className="mt-2 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h1 className="text-xl font-semibold">{data.title} — Results &amp; Grading</h1>
              <p className="text-sm text-slate-500">
                Total marks: {data.total_marks} · Negative marking:{" "}
                {data.negative_marking ? `${data.negative_marking * 100}%` : "none"}
              </p>
            </div>
            <div className="flex gap-2">
              <button className="btn-secondary" onClick={load}>
                Refresh
              </button>
              <button className="btn-secondary" onClick={() => downloadCsv(data)}>
                Export CSV
              </button>
            </div>
          </div>

          <div className="grid gap-3 sm:grid-cols-4">
            <div className="card">
              <p className="text-xs text-slate-500">Submitted</p>
              <p className="text-xl font-semibold">
                {data.submitted_count} / {data.assigned_count}
              </p>
            </div>
            <div className="card">
              <p className="text-xs text-slate-500">Fully Graded</p>
              <p className="text-xl font-semibold">
                {data.graded_count} / {data.submitted_count}
              </p>
            </div>
            <div className="card">
              <p className="text-xs text-slate-500">Average Score</p>
              <p className="text-xl font-semibold">
                {data.average_score !== null ? `${data.average_score} / ${data.total_marks}` : "—"}
              </p>
            </div>
            <div className="card">
              <p className="text-xs text-slate-500">Highest / Lowest</p>
              <p className="text-xl font-semibold">
                {data.highest_score !== null ? `${data.highest_score} / ${data.lowest_score}` : "—"}
              </p>
            </div>
          </div>

          <div className="card overflow-x-auto p-0">
            <table className="w-full text-left text-sm">
              <thead className="border-b bg-slate-50 text-xs uppercase text-slate-500">
                <tr>
                  <th className="px-4 py-3">Student</th>
                  <th className="px-4 py-3">Batch</th>
                  <th className="px-4 py-3">Attempt</th>
                  <th className="px-4 py-3">Grading</th>
                  <th className="px-4 py-3">Marks</th>
                  <th className="px-4 py-3">Submitted</th>
                  <th className="px-4 py-3 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {data.attempts.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="px-4 py-6 text-center text-slate-500">
                      No students assigned yet.
                    </td>
                  </tr>
                ) : (
                  data.attempts.map((r: AttemptResultRow) => (
                    <tr key={r.user_id} className="hover:bg-slate-50">
                      <td className="px-4 py-3">
                        <div className="font-medium text-slate-900">{r.full_name}</div>
                        <div className="text-xs text-slate-500">{r.email}</div>
                      </td>
                      <td className="px-4 py-3 text-slate-600">{r.batch_name ?? "—"}</td>
                      <td className="px-4 py-3">
                        <Badge color={STATUS_COLOR[r.attempt_status]}>{r.attempt_status.replace("_", " ")}</Badge>
                      </td>
                      <td className="px-4 py-3">
                        {r.attempt_status === "submitted" ? (
                          <Badge color={GRADE_COLOR[r.grading_status]}>{r.grading_status}</Badge>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td className="px-4 py-3 font-medium">
                        {r.attempt_status === "submitted" && r.score !== null ? (
                          <span>
                            {r.score} / {r.max_score}{" "}
                            {r.percentage !== null && (
                              <span className="text-xs text-slate-500">({r.percentage}%)</span>
                            )}
                          </span>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td className="px-4 py-3 text-xs text-slate-500">
                        {r.submitted_at ? new Date(r.submitted_at).toLocaleString() : "—"}
                      </td>
                      <td className="px-4 py-3 text-right">
                        {r.attempt_id && r.attempt_status === "submitted" ? (
                          <Link
                            href={`/admin/exams/${data.exam_id}/results/${r.attempt_id}`}
                            className="btn-secondary py-1 text-xs"
                          >
                            {r.grading_status === "partial" ? "Grade" : "View"}
                          </Link>
                        ) : (
                          <span className="text-xs text-slate-400">—</span>
                        )}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </Shell>
  );
}
