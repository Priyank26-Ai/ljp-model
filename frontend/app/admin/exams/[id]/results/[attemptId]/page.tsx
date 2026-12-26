"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import Badge from "@/components/Badge";
import Shell from "@/components/Shell";
import { api, json } from "@/lib/api";
import type { AttemptResultDetail, GradedQuestionOut } from "@/lib/types";
import { useAuth } from "@/lib/useAuth";

function QuestionGradeRow({
  q,
  viva,
  onSave,
}: {
  q: GradedQuestionOut;
  viva: boolean;
  onSave: (questionId: number, score: number, feedback: string) => Promise<void>;
}) {
  const [score, setScore] = useState(q.score !== null ? String(q.score) : "");
  const [feedback, setFeedback] = useState(q.feedback ?? "");
  const [saving, setSaving] = useState(false);
  const [savedMsg, setSavedMsg] = useState("");
  const [err, setErr] = useState("");

  useEffect(() => {
    setScore(q.score !== null ? String(q.score) : "");
    setFeedback(q.feedback ?? "");
  }, [q.score, q.feedback]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const num = Number(score);
    if (Number.isNaN(num)) {
      setErr("Enter a valid number");
      return;
    }
    setErr("");
    setSavedMsg("");
    setSaving(true);
    try {
      await onSave(q.question_id, num, feedback);
      setSavedMsg("Saved");
    } catch (ex) {
      setErr((ex as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="card space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-2">
          <span className="font-semibold text-slate-700">Q{q.position}</span>
          <Badge color="indigo">{viva ? (q.type === "long" ? "PRACTICAL" : "CONCEPTUAL") : q.type.toUpperCase()}</Badge>
          <span className="text-slate-500">Max: {q.marks}</span>
          {q.score === null ? (
            <Badge color="amber">Needs grading</Badge>
          ) : q.is_correct ? (
            <Badge color="green">+{q.score}</Badge>
          ) : (
            <Badge color="red">{q.score}</Badge>
          )}
        </div>
      </div>

      <p className="whitespace-pre-wrap text-sm font-medium">{q.text}</p>

      {q.options && (
        <ul className="space-y-1 text-sm">
          {q.options.map((opt, idx) => {
            const isCorrect = q.correct_option === idx;
            const isSelected = q.selected_option === idx;
            let cls = "text-slate-700";
            if (isCorrect) cls = "bg-green-50 text-green-800 font-medium";
            else if (isSelected) cls = "bg-red-50 text-red-800";
            return (
              <li key={idx} className={`rounded px-2 py-1 ${cls}`}>
                {String.fromCharCode(65 + idx)}. {opt}
                {isSelected && <span className="ml-2 text-xs">(Student selected)</span>}
                {isCorrect && <span className="ml-2 text-xs">✓ Correct</span>}
              </li>
            );
          })}
        </ul>
      )}

      {!q.options && (
        <div className="space-y-2 text-sm">
          <div className="rounded bg-slate-50 p-2">
            <span className="font-medium text-slate-700">{viva ? "Viva conversation:" : "Student answer:"} </span>
            {q.text_answer ? (
              <span className="whitespace-pre-wrap">{q.text_answer}</span>
            ) : (
              <span className="italic text-slate-400">(No answer)</span>
            )}
          </div>
          {q.model_answer && (
            <div className="rounded bg-indigo-50 p-2 text-indigo-950">
              <span className="font-medium">{viva ? "Key points: " : "Model answer: "}</span>
              <span className="whitespace-pre-wrap">{q.model_answer}</span>
            </div>
          )}
        </div>
      )}

      <form onSubmit={submit} className="flex flex-wrap items-center gap-2 border-t pt-2 text-sm">
        <label className="flex items-center gap-1 text-xs text-slate-600">
          Marks:
          <input
            type="number"
            step="0.25"
            className="input w-24 py-1 text-sm"
            value={score}
            onChange={(e) => setScore(e.target.value)}
            required
          />
        </label>
        <input
          type="text"
          placeholder={viva ? "Feedback (AI wrote this; edit if you change marks)" : "Optional feedback…"}
          className="input flex-1 py-1 text-sm"
          value={feedback}
          onChange={(e) => setFeedback(e.target.value)}
        />
        <button type="submit" className="btn-secondary py-1 text-xs" disabled={saving}>
          {saving ? "Saving…" : "Save grade"}
        </button>
        {savedMsg && <span className="text-xs text-green-700">{savedMsg}</span>}
        {err && <span className="text-xs text-red-700">{err}</span>}
      </form>
    </div>
  );
}

export default function AttemptResultDetailPage() {
  const { id, attemptId } = useParams<{ id: string; attemptId: string }>();
  const { user, loading, logout } = useAuth("admin");
  const [detail, setDetail] = useState<AttemptResultDetail | null>(null);
  const [error, setError] = useState("");
  const [regrading, setRegrading] = useState(false);

  const load = useCallback(() => {
    api<AttemptResultDetail>(`/admin/exams/${id}/results/${attemptId}`)
      .then(setDetail)
      .catch((e) => setError(e.message));
  }, [id, attemptId]);

  useEffect(() => {
    if (user) load();
  }, [user, load]);

  async function saveGrade(questionId: number, score: number, feedback: string) {
    const updated = await api<AttemptResultDetail>(
      `/admin/exams/${id}/results/${attemptId}/answers/${questionId}`,
      { method: "PATCH", ...json({ score, feedback: feedback || null }) }
    );
    setDetail(updated);
  }

  async function regrade(force: boolean) {
    if (force && !window.confirm("Re-grade EVERY question with AI? Marks you changed by hand will be replaced.")) return;
    setRegrading(true); setError("");
    try { setDetail(await api<AttemptResultDetail>(`/admin/exams/${id}/results/${attemptId}/regrade${force ? "?force=true" : ""}`, { method: "POST" })); }
    catch (e) { setError((e as Error).message); }
    setRegrading(false);
  }

  if (loading || !user) return <p className="p-8 text-sm text-slate-500">Loading…</p>;

  return (
    <Shell user={user} onLogout={logout}>
      <Link href={`/admin/exams/${id}/results`} className="text-sm text-indigo-700 hover:underline">
        ← All results
      </Link>

      {error && (
        <p role="alert" className="mt-3 rounded bg-red-50 px-3 py-2 text-sm text-red-700">
          {error}
        </p>
      )}

      {!detail ? (
        <p className="mt-4 text-sm text-slate-500">Loading attempt…</p>
      ) : (
        <div className="mt-2 space-y-4">
          <div className="card flex flex-wrap items-center justify-between gap-3">
            <div>
              <h1 className="text-lg font-semibold">
                {detail.full_name} <span className="text-sm font-normal text-slate-500">({detail.email})</span>
              </h1>
              <p className="text-xs text-slate-500">
                {detail.exam_title} · {detail.batch_name ?? "No batch"} · Submitted{" "}
                {detail.submitted_at ? new Date(detail.submitted_at).toLocaleString() : "—"}
              </p>
            </div>
            <div className="text-right">
              <div className="text-2xl font-bold text-slate-900">
                {detail.score ?? "—"} / {detail.max_score ?? "—"}
                {detail.percentage !== null && (
                  <span className="ml-2 text-sm font-medium text-slate-500">({detail.percentage}%)</span>
                )}
              </div>
              <Badge color={detail.grading_status === "graded" ? "green" : "amber"}>
                {detail.grading_status}
              </Badge>
            </div>
          </div>

          {detail.exam_kind === "viva" && (
            <div className="card flex flex-wrap items-center gap-2 text-sm">
              <span className="text-slate-600">AI graded this viva against the key points. Edit any mark below; it overrides the AI.</span>
              <button className="btn-secondary ml-auto py-1 text-xs" disabled={regrading} onClick={() => regrade(false)}>{regrading ? "Grading…" : "Grade pending with AI"}</button>
              <button className="btn-secondary py-1 text-xs" disabled={regrading} onClick={() => regrade(true)}>Re-grade all with AI</button>
            </div>
          )}

          <div className="space-y-3">
            {detail.questions.map((q) => (
              <QuestionGradeRow key={q.question_id} q={q} viva={detail.exam_kind === "viva"} onSave={saveGrade} />
            ))}
          </div>
        </div>
      )}
    </Shell>
  );
}
