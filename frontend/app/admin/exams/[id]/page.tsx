"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import AssignPanel from "@/components/AssignPanel";
import Badge from "@/components/Badge";
import QuestionEditor, { draftFrom, emptyDraft, QuestionDraft } from "@/components/QuestionEditor";
import Shell from "@/components/Shell";
import { api, json } from "@/lib/api";
import type { Exam, Question } from "@/lib/types";
import { useAuth } from "@/lib/useAuth";
import { usePoll } from "@/lib/usePoll";

const TYPE_LABEL = { mcq: "MCQ", true_false: "True/False", short: "Short", long: "Long" } as const;
const DIFF_COLOR = { easy: "green", medium: "amber", hard: "red" } as const;

function payload(d: QuestionDraft) {
  const base = { text: d.text, explanation: d.explanation || null, difficulty: d.difficulty, marks: d.marks };
  if (d.type === "mcq") return { ...base, options: d.options, correct_option: d.correct_option };
  if (d.type === "true_false") return { ...base, correct_option: d.correct_option };
  return { ...base, model_answer: d.model_answer };
}

function QuestionCard({ q, viva, editable, onEdit, onDelete, onRegen }: { q: Question; viva: boolean; editable: boolean; onEdit: () => void; onDelete: () => void; onRegen: () => void }) {
  return (
    <div className="card space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="font-semibold text-slate-700">Q{q.position}</span>
        <Badge color="indigo">{viva ? (q.type === "long" ? "Practical" : "Conceptual") : TYPE_LABEL[q.type]}</Badge>
        <Badge color={DIFF_COLOR[q.difficulty]}>{q.difficulty}</Badge>
        <span className="text-slate-500">{q.marks} mark{q.marks === 1 ? "" : "s"}</span>
        {q.topic && <span className="text-slate-400">· {q.topic}</span>}
        {!q.grounded && <Badge color="amber">source not verified, please check</Badge>}
        {editable && (
          <span className="ml-auto flex gap-2">
            <button className="btn-secondary py-1" onClick={onEdit}>Edit</button>
            <button className="btn-secondary py-1" onClick={onRegen}>Regenerate</button>
            <button className="btn-danger py-1" onClick={onDelete}>Delete</button>
          </span>
        )}
      </div>
      <p className="whitespace-pre-wrap text-sm font-medium">{q.text}</p>
      {q.options && (
        <ul className="space-y-1 text-sm">
          {q.options.map((o, i) => (
            <li key={i} className={`rounded px-2 py-1 ${q.correct_option === i ? "bg-green-50 text-green-800" : "text-slate-700"}`}>
              {String.fromCharCode(65 + i)}. {o} {q.correct_option === i && <span className="text-xs font-medium">✓ correct</span>}
            </li>
          ))}
        </ul>
      )}
      {q.model_answer && <p className="whitespace-pre-wrap rounded bg-slate-50 p-2 text-sm"><span className="font-medium">{viva ? "Key points (used by AI to follow up and grade): " : "Model answer: "}</span>{q.model_answer}</p>}
      {q.explanation && <p className="text-xs text-slate-600"><span className="font-medium">Explanation: </span>{q.explanation}</p>}
      {q.source_excerpt && <p className="text-xs italic text-slate-400">Source: “{q.source_excerpt}”</p>}
    </div>
  );
}

export default function ExamReviewPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { user, loading, logout } = useAuth("admin");
  const [exam, setExam] = useState<Exam | null>(null);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => api<Exam>(`/admin/exams/${id}`).then(setExam).catch((e) => setError(e.message)), [id]);
  useEffect(() => { if (user) load(); }, [user, load]);
  const generating = exam?.generation_status === "queued" || exam?.generation_status === "running";
  usePoll(load, generating, 2000);

  async function run(fn: () => Promise<Exam | void>) {
    setError(""); setBusy(true);
    try { const r = await fn(); if (r) setExam(r); } catch (e) { setError((e as Error).message); }
    setBusy(false);
  }

  if (loading || !user) return <p className="p-8 text-sm text-slate-500">Loading…</p>;
  if (!exam) return <Shell user={user} onLogout={logout}>{error ? <p role="alert" className="text-red-700">{error}</p> : <p className="text-sm text-slate-500">Loading…</p>}</Shell>;

  const published = exam.status === "published";
  const editable = !published && !generating;
  const post = (path: string, body?: unknown) => api<Exam>(`/admin/exams/${exam.id}${path}`, { method: "POST", ...(body ? json(body) : {}) });

  return (
    <Shell user={user} onLogout={logout}>
      <Link href="/admin/exams" className="text-sm text-indigo-700 hover:underline">← All exams</Link>
      <div className="mb-4 mt-2 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">{exam.title} <Badge color={published ? "green" : "slate"}>{exam.status}</Badge></h1>
          <p className="text-sm text-slate-500">{exam.questions.length} questions · {exam.total_marks} marks · {exam.duration_minutes} min · negative marking {exam.negative_marking ? `${exam.negative_marking * 100}%` : "none"} · proctoring {exam.proctoring_mode}{exam.proctoring_mode !== "off" && ` (auto-submit at ${exam.max_violations || "never"} violations)`}</p>
          {exam.description && <p className="mt-1 text-sm text-slate-600">{exam.description}</p>}
        </div>
        <div className="flex flex-wrap gap-2">
          {published && <Link href={`/admin/exams/${exam.id}/results`} className="btn-primary">Results &amp; Grading</Link>}
          {!published && <button className="btn-primary" disabled={busy || generating || exam.questions.length === 0} onClick={() => { if (window.confirm("Publish this exam? You will not be able to edit questions unless you unpublish it.")) run(() => post("/publish")); }}>Publish</button>}
          {published && <button className="btn-secondary" disabled={busy} onClick={() => run(() => post("/unpublish"))}>Unpublish to edit</button>}
          {!published && <button className="btn-danger" disabled={busy} onClick={() => { if (window.confirm("Delete this exam and all its questions?")) run(async () => { await api(`/admin/exams/${exam.id}`, { method: "DELETE" }); router.replace("/admin/exams"); }); }}>Delete</button>}
        </div>
      </div>

      {error && <p role="alert" className="mb-3 rounded bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
      {generating && <p className="mb-3 rounded bg-amber-50 px-3 py-2 text-sm text-amber-800">Generating questions from your material… this page updates automatically.</p>}
      {exam.generation_status === "failed" && (
        <div className="mb-3 rounded bg-red-50 px-3 py-2 text-sm text-red-700">
          <p><span className="font-medium">Generation failed:</span> {exam.generation_error}</p>
          <div className="mt-2 flex gap-2">
            <button className="btn-secondary" disabled={busy} onClick={() => run(() => post("/regenerate", { mode: "missing" }))}>Generate missing</button>
            <button className="btn-secondary" disabled={busy} onClick={() => { if (window.confirm("Replace all questions with a new set?")) run(() => post("/regenerate", { mode: "all" })); }}>Regenerate all</button>
          </div>
        </div>
      )}
      {exam.generation_warning && exam.generation_status === "done" && <p className="mb-3 rounded bg-amber-50 px-3 py-2 text-sm text-amber-800">{exam.generation_warning}</p>}
      {published && <p className="mb-3 rounded bg-green-50 px-3 py-2 text-sm text-green-800">This exam is published. Assign it to students below. Students never see their results; only admins can.</p>}
      {published && <AssignPanel examId={exam.id} />}

      {editable && (
        <div className="mb-4 flex flex-wrap gap-2">
          <button className="btn-secondary" onClick={() => setEditing("new")}>Add question manually</button>
          <button className="btn-secondary" disabled={busy} onClick={() => { if (window.confirm("Replace all questions (including your edits) with a new set?")) run(() => post("/regenerate", { mode: "all" })); }}>Regenerate all</button>
          <button className="btn-secondary" disabled={busy} onClick={() => run(() => post("/regenerate", { mode: "missing" }))}>Generate missing</button>
        </div>
      )}

      {editing === "new" && (
        <div className="card mb-4">
          <h2 className="mb-2 font-medium">New question</h2>
          <QuestionEditor lockType={false} initial={emptyDraft(exam.kind === "viva" ? "short" : "mcq")} vivaOnly={exam.kind === "viva"} onCancel={() => setEditing(null)}
            onSave={async (d) => { const r = await post("/questions", { type: d.type, ...payload(d) }); setExam(r); setEditing(null); }} />
        </div>
      )}

      <div className="space-y-3">
        {exam.questions.length === 0 && !generating && <p className="card text-sm text-slate-500">No questions yet.</p>}
        {exam.questions.map((q) =>
          editing === q.id ? (
            <div key={q.id} className="card">
              <h2 className="mb-2 font-medium">Edit Q{q.position}</h2>
              <QuestionEditor initial={draftFrom(q)} onCancel={() => setEditing(null)}
                onSave={async (d) => { const r = await api<Exam>(`/admin/exams/${exam.id}/questions/${q.id}`, { method: "PATCH", ...json(payload(d)) }); setExam(r); setEditing(null); }} />
            </div>
          ) : (
            <QuestionCard key={q.id} q={q} viva={exam.kind === "viva"} editable={editable}
              onEdit={() => setEditing(q.id)}
              onDelete={() => { if (window.confirm(`Delete Q${q.position}?`)) run(() => api<Exam>(`/admin/exams/${exam.id}/questions/${q.id}`, { method: "DELETE" })); }}
              onRegen={() => run(() => post(`/questions/${q.id}/regenerate`))} />
          )
        )}
      </div>
    </Shell>
  );
}
