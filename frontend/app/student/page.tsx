"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import Badge from "@/components/Badge";
import Shell from "@/components/Shell";
import { api } from "@/lib/api";
import type { StudentExamItem } from "@/lib/types";
import { useAuth } from "@/lib/useAuth";

const when = (s: string | null) => (s ? new Date(s).toLocaleString() : null);

export default function StudentHome() {
  const { user, loading, logout } = useAuth("student");
  const [exams, setExams] = useState<StudentExamItem[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (user) api<StudentExamItem[]>("/student/exams").then(setExams).catch((e) => setError(e.message));
  }, [user]);

  if (loading || !user) return <p className="p-8 text-sm text-slate-500">Loading…</p>;

  const activeCount = exams?.filter((e) => e.state === "available" || e.state === "in_progress").length ?? 0;
  const doneCount = exams?.filter((e) => e.state === "submitted").length ?? 0;

  return (
    <Shell user={user} onLogout={logout}>
      <div className="mb-6 rounded-2xl border border-blue-100 bg-gradient-to-r from-blue-600 to-indigo-600 p-6 text-white shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <p className="text-xs font-medium uppercase tracking-wider text-blue-100">
              {user.batch_name ? `Batch · ${user.batch_name}` : "Student Workspace"}
            </p>
            <h1 className="mt-1 text-2xl font-semibold tracking-tight">Welcome back, {user.full_name}</h1>
            <p className="mt-1 text-sm text-blue-100">
              {activeCount > 0
                ? `You have ${activeCount} active exam${activeCount === 1 ? "" : "s"} ready to take.`
                : "All caught up! Check below for your assigned exams."}
            </p>
          </div>
          <div className="flex gap-3">
            <div className="rounded-xl bg-white/15 px-4 py-2.5 text-center backdrop-blur-sm">
              <div className="text-xl font-bold tabular-nums">{activeCount}</div>
              <div className="text-[11px] text-blue-100">Available</div>
            </div>
            <div className="rounded-xl bg-white/15 px-4 py-2.5 text-center backdrop-blur-sm">
              <div className="text-xl font-bold tabular-nums">{doneCount}</div>
              <div className="text-[11px] text-blue-100">Completed</div>
            </div>
          </div>
        </div>
      </div>

      {error && (
        <p role="alert" className="mb-4 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
          {error}
        </p>
      )}

      {exams && exams.length === 0 && (
        <div className="card py-12 text-center">
          <p className="text-sm font-medium text-slate-700">No exams assigned yet</p>
          <p className="mt-1 text-xs text-slate-500">Exams will appear here as soon as your instructor assigns them to you.</p>
        </div>
      )}

      <div className="grid gap-3">
        {exams?.map((e) => (
          <div
            key={e.id}
            className="card flex flex-wrap items-center justify-between gap-4 transition hover:border-slate-300 hover:shadow-md"
          >
            <div className="space-y-1.5">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-base font-semibold text-slate-900">{e.title}</h2>
                {e.proctoring_mode !== "off" && (
                  <Badge color="amber">{e.proctoring_mode === "strict" ? "Camera proctored" : "Fullscreen proctored"}</Badge>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-3 text-xs text-slate-500">
                <span>{e.question_count} questions</span>
                <span>·</span>
                <span>{e.total_marks} marks</span>
                <span>·</span>
                <span>{e.duration_minutes} minutes</span>
              </div>
              {e.available_from && e.state === "upcoming" && (
                <div className="text-xs text-slate-500">Opens {when(e.available_from)}</div>
              )}
              {e.available_until && (e.state === "available" || e.state === "upcoming") && (
                <div className="text-xs text-slate-500">Closes {when(e.available_until)}</div>
              )}
            </div>

            <div className="flex items-center gap-3">
              {e.state === "submitted" && <Badge color="green">Submitted</Badge>}
              {e.state === "missed" && <Badge color="red">Closed</Badge>}
              {e.state === "upcoming" && <Badge color="slate">Not open yet</Badge>}
              {(e.state === "available" || e.state === "in_progress") && (
                <Link className="btn-primary px-5 py-2.5" href={`/student/${e.kind === "viva" ? "viva" : "exams"}/${e.id}`}>
                  {e.state === "in_progress" ? (e.kind === "viva" ? "Resume Viva →" : "Resume Exam →") : (e.kind === "viva" ? "Start Viva →" : "Start Exam →")}
                </Link>
              )}
            </div>
          </div>
        ))}
      </div>
    </Shell>
  );
}
