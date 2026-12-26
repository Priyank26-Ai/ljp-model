"use client";

import { FormEvent, useState } from "react";
import type { Difficulty, QType, Question } from "@/lib/types";

export interface QuestionDraft {
  type: QType;
  text: string;
  options: string[];
  correct_option: number | null;
  model_answer: string;
  explanation: string;
  difficulty: Difficulty;
  marks: number;
}

export const emptyDraft = (type: QType): QuestionDraft => ({
  type, text: "", options: type === "mcq" ? ["", "", "", ""] : ["True", "False"],
  correct_option: type === "mcq" || type === "true_false" ? 0 : null,
  model_answer: "", explanation: "", difficulty: "medium", marks: type === "short" ? 3 : type === "long" ? 5 : 1,
});

export const draftFrom = (q: Question): QuestionDraft => ({
  type: q.type, text: q.text, options: q.options ?? [], correct_option: q.correct_option,
  model_answer: q.model_answer ?? "", explanation: q.explanation ?? "", difficulty: q.difficulty, marks: q.marks,
});

export default function QuestionEditor({ initial, onSave, onCancel, lockType = true, vivaOnly = false }: {
  initial: QuestionDraft; onSave: (d: QuestionDraft) => Promise<void>; onCancel: () => void; lockType?: boolean; vivaOnly?: boolean;
}) {
  const [d, setD] = useState<QuestionDraft>(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const set = <K extends keyof QuestionDraft>(k: K, v: QuestionDraft[K]) => setD((p) => ({ ...p, [k]: v }));

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try { await onSave(d); } catch (err) { setError((err as Error).message); setBusy(false); }
  }

  return (
    <form onSubmit={submit} className="space-y-3 text-sm">
      {!lockType && (
        <select className="input max-w-xs" value={d.type} onChange={(e) => setD(emptyDraft(e.target.value as QType))}>
          {!vivaOnly && <><option value="mcq">MCQ</option><option value="true_false">True / False</option></>}<option value="short">{vivaOnly ? "Conceptual" : "Short answer"}</option><option value="long">{vivaOnly ? "Practical" : "Long answer"}</option>
        </select>
      )}
      <textarea className="input h-20" required placeholder="Question" value={d.text} onChange={(e) => set("text", e.target.value)} />
      {d.type === "mcq" && (
        <div className="space-y-2">
          {d.options.map((o, i) => (
            <div key={i} className="flex items-center gap-2">
              <input type="radio" name="correct" checked={d.correct_option === i} onChange={() => set("correct_option", i)} aria-label={`Option ${i + 1} is correct`} />
              <input className="input" required placeholder={`Option ${i + 1}`} value={o} onChange={(e) => set("options", d.options.map((x, j) => (j === i ? e.target.value : x)))} />
              {d.options.length > 2 && <button type="button" className="btn-secondary px-2" onClick={() => { const opts = d.options.filter((_, j) => j !== i); setD({ ...d, options: opts, correct_option: d.correct_option === null ? null : Math.min(d.correct_option > i ? d.correct_option - 1 : d.correct_option, opts.length - 1) }); }}>×</button>}
            </div>
          ))}
          {d.options.length < 6 && <button type="button" className="btn-secondary" onClick={() => set("options", [...d.options, ""])}>Add option</button>}
          <p className="text-xs text-slate-500">Select the radio button next to the correct option.</p>
        </div>
      )}
      {d.type === "true_false" && (
        <div className="flex gap-4">
          {["True", "False"].map((label, i) => (
            <label key={label} className="flex items-center gap-1"><input type="radio" name="tf" checked={d.correct_option === i} onChange={() => set("correct_option", i)} />Correct answer: {label}</label>
          ))}
        </div>
      )}
      {(d.type === "short" || d.type === "long") && (
        <textarea className="input h-24" required placeholder={d.type === "short" ? "Model answer" : "Marking guide / key points"} value={d.model_answer} onChange={(e) => set("model_answer", e.target.value)} />
      )}
      <textarea className="input h-14" placeholder="Explanation (optional)" value={d.explanation} onChange={(e) => set("explanation", e.target.value)} />
      <div className="flex flex-wrap items-center gap-3">
        <select className="input max-w-[9rem]" value={d.difficulty} onChange={(e) => set("difficulty", e.target.value as Difficulty)}>
          <option value="easy">Easy</option><option value="medium">Medium</option><option value="hard">Hard</option>
        </select>
        <label className="flex items-center gap-1">Marks <input className="input w-20" type="number" min={0.5} step={0.5} value={d.marks} onChange={(e) => set("marks", Number(e.target.value))} /></label>
      </div>
      {error && <p role="alert" className="rounded bg-red-50 px-3 py-2 text-red-700">{error}</p>}
      <div className="flex gap-2"><button className="btn-primary" disabled={busy}>{busy ? "Saving…" : "Save"}</button><button type="button" className="btn-secondary" onClick={onCancel}>Cancel</button></div>
    </form>
  );
}
