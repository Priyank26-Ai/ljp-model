"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { FormEvent, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { api, json } from "@/lib/api";
import type { Exam, Material, QType } from "@/lib/types";
import { useAuth } from "@/lib/useAuth";

const TYPES: { key: QType; label: string; marks: number }[] = [
  { key: "mcq", label: "Multiple choice (MCQ)", marks: 1 },
  { key: "true_false", label: "True / False", marks: 1 },
  { key: "short", label: "Short answer", marks: 3 },
  { key: "long", label: "Long answer", marks: 5 },
];

export default function NewExamPage() {
  const router = useRouter();
  const { user, loading, logout } = useAuth("admin");
  const [materials, setMaterials] = useState<Material[]>([]);
  const [selected, setSelected] = useState<number[]>([]);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [topics, setTopics] = useState("");
  const [duration, setDuration] = useState(60);
  const [negative, setNegative] = useState("0");
  const [proctoring, setProctoring] = useState("off");
  const [maxViolations, setMaxViolations] = useState(5);
  const [kind, setKind] = useState<"written" | "viva">("written");
  const [followups, setFollowups] = useState(1);
  const [allowVoice, setAllowVoice] = useState(true);
  const [counts, setCounts] = useState<Record<QType, number>>({ mcq: 10, true_false: 0, short: 0, long: 0 });
  const [marks, setMarks] = useState<Record<QType, number>>({ mcq: 1, true_false: 1, short: 3, long: 5 });
  const [diff, setDiff] = useState({ easy: 30, medium: 50, hard: 20 });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (user) api<Material[]>("/admin/materials").then((all) => setMaterials(all.filter((m) => m.status === "ready"))).catch((e) => setError(e.message));
  }, [user]);

  const viva = kind === "viva";
  const total = viva ? counts.short + counts.long : Object.values(counts).reduce((a, b) => a + b, 0);
  const shownTypes = viva ? TYPES.filter((t) => t.key === "short" || t.key === "long") : TYPES;
  const diffSum = diff.easy + diff.medium + diff.hard;

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError("");
    if (selected.length === 0) return setError("Select at least one material");
    if (total < 1) return setError("Choose at least one question");
    if (diffSum !== 100) return setError("Difficulty percentages must add up to 100");
    setBusy(true);
    try {
      const exam = await api<Exam>("/admin/exams", {
        method: "POST",
        ...json({
          kind, title, description: description || null, duration_minutes: duration,
          negative_marking: viva ? 0 : Number(negative), proctoring_mode: proctoring, max_violations: maxViolations,
          config: { material_ids: selected, topics: topics || null, counts: viva ? { mcq: 0, true_false: 0, short: counts.short, long: counts.long } : counts, difficulty: diff, marks, ...(viva ? { viva: { max_followups: followups, allow_voice: allowVoice } } : {}) },
        }),
      });
      router.push(`/admin/exams/${exam.id}`);
    } catch (err) { setError((err as Error).message); setBusy(false); }
  }

  if (loading || !user) return <p className="p-8 text-sm text-slate-500">Loading…</p>;
  const num = (v: string) => Math.max(0, Math.floor(Number(v) || 0));

  return (
    <Shell user={user} onLogout={logout}>
      <h1 className="mb-4 text-xl font-semibold">{viva ? "Create AI viva" : "Create exam"}</h1>
      <form onSubmit={submit} className="max-w-3xl space-y-5">
        <section className="card space-y-3">
          <h2 className="font-medium">Basics</h2>
          <label className="block text-sm"><span className="mb-1 block font-medium">Type</span>
            <select className="input max-w-xs" value={kind} onChange={(e) => { const k = e.target.value as "written" | "viva"; setKind(k); setCounts(k === "viva" ? { mcq: 0, true_false: 0, short: 4, long: 2 } : { mcq: 10, true_false: 0, short: 0, long: 0 }); setMarks({ mcq: 1, true_false: 1, short: k === "viva" ? 5 : 3, long: k === "viva" ? 10 : 5 }); }}>
              <option value="written">Written exam (MCQ, True/False, Short, Long)</option><option value="viva">AI viva (AI asks questions and follow-ups, then grades)</option>
            </select></label>
          <input className="input" required placeholder="Exam title" maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} />
          <textarea className="input h-16" placeholder="Description / instructions for students (optional)" maxLength={2000} value={description} onChange={(e) => setDescription(e.target.value)} />
          <div className="grid gap-3 sm:grid-cols-3">
            <label className="text-sm"><span className="mb-1 block font-medium">Duration (minutes)</span>
              <input className="input" type="number" min={1} max={600} value={duration} onChange={(e) => setDuration(Number(e.target.value))} /></label>
            {!viva && <label className="text-sm"><span className="mb-1 block font-medium">Negative marking</span>
              <select className="input" value={negative} onChange={(e) => setNegative(e.target.value)}>
                <option value="0">None</option><option value="0.25">¼ of marks</option><option value="0.33">⅓ of marks</option><option value="0.5">½ of marks</option><option value="1">Full marks</option>
              </select></label>}
            <label className="text-sm"><span className="mb-1 block font-medium">Proctoring</span>
              <select className="input" value={proctoring} onChange={(e) => setProctoring(e.target.value)}>
                <option value="off">Off</option><option value="basic">Basic (tab switch, fullscreen)</option><option value="strict">Strict (adds webcam)</option>
              </select></label>
          </div>
          {proctoring !== "off" && (
            <label className="block text-sm"><span className="mb-1 block font-medium">Auto-submit after this many violations (0 = never, only report)</span>
              <input className="input max-w-[8rem]" type="number" min={0} max={50} value={maxViolations} onChange={(e) => setMaxViolations(Math.max(0, Math.min(50, Number(e.target.value) || 0)))} /></label>
          )}
        </section>

        <section className="card space-y-2">
          <h2 className="font-medium">Source material</h2>
          {materials.length === 0 && <p className="text-sm text-slate-500">No ready materials. <Link className="text-indigo-700 underline" href="/admin/materials">Upload some first</Link>.</p>}
          {materials.map((m) => (
            <label key={m.id} className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={selected.includes(m.id)} onChange={(e) => setSelected(e.target.checked ? [...selected, m.id] : selected.filter((i) => i !== m.id))} />
              {m.title} <span className="text-xs text-slate-400">({m.char_count.toLocaleString()} chars)</span>
            </label>
          ))}
          <label className="block pt-2 text-sm"><span className="mb-1 block font-medium">Focus topics (optional)</span>
            <input className="input" maxLength={500} placeholder="e.g. photosynthesis, cell division" value={topics} onChange={(e) => setTopics(e.target.value)} /></label>
        </section>

        <section className="card space-y-3">
          <h2 className="font-medium">{viva ? "Viva questions" : "Question types"} <span className="text-sm font-normal text-slate-500">(total {total})</span></h2>
          {viva && <p className="text-xs text-slate-500">You review and edit these questions before publishing. During the viva the AI asks them one by one and may add follow-ups. Marks are for the whole question including follow-ups.</p>}
          <div className="grid grid-cols-[1fr_6rem_6rem] items-center gap-2 text-sm">
            <span className="text-xs text-slate-500">Type</span><span className="text-xs text-slate-500">How many</span><span className="text-xs text-slate-500">Marks each</span>
            {shownTypes.map((t) => (
              <div key={t.key} className="contents">
                <span>{viva ? (t.key === "long" ? "Practical / scenario questions" : "Conceptual questions") : t.label}</span>
                <input className="input" type="number" min={0} max={100} value={counts[t.key]} onChange={(e) => setCounts({ ...counts, [t.key]: num(e.target.value) })} aria-label={`${viva ? (t.key === "long" ? "Practical / scenario questions" : "Conceptual questions") : t.label} count`} />
                <input className="input" type="number" min={0.5} step={0.5} value={marks[t.key]} onChange={(e) => setMarks({ ...marks, [t.key]: Number(e.target.value) })} aria-label={`${viva ? (t.key === "long" ? "Practical / scenario questions" : "Conceptual questions") : t.label} marks`} />
              </div>
            ))}
          </div>
        </section>

        {viva && (
          <section className="card space-y-2">
            <h2 className="font-medium">Follow-ups</h2>
            <label className="block text-sm"><span className="mb-1 block font-medium">Max follow-up questions the AI may ask per question</span>
              <select className="input max-w-[10rem]" value={followups} onChange={(e) => setFollowups(Number(e.target.value))}>
                {[0, 1, 2, 3].map((n) => <option key={n} value={n}>{n}</option>)}
              </select></label>
            <label className="flex items-center gap-2 pt-2 text-sm"><input type="checkbox" checked={allowVoice} onChange={(e) => setAllowVoice(e.target.checked)} />
              Let students answer by voice (recorded, transcribed by AI; they can edit the text before sending)</label>
          </section>
        )}

        <section className="card space-y-2">
          <h2 className="font-medium">Difficulty mix <span className={`text-sm font-normal ${diffSum === 100 ? "text-slate-500" : "text-red-600"}`}>(total {diffSum}%, must be 100)</span></h2>
          <div className="grid grid-cols-3 gap-3 text-sm">
            {(["easy", "medium", "hard"] as const).map((d) => (
              <label key={d}><span className="mb-1 block font-medium capitalize">{d} %</span>
                <input className="input" type="number" min={0} max={100} value={diff[d]} onChange={(e) => setDiff({ ...diff, [d]: num(e.target.value) })} /></label>
            ))}
          </div>
        </section>

        {error && <p role="alert" className="rounded bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
        <button className="btn-primary" disabled={busy}>{busy ? "Creating…" : viva ? "Generate viva questions" : "Generate exam"}</button>
      </form>
    </Shell>
  );
}
