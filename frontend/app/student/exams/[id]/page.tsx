"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, json } from "@/lib/api";
import type { AttemptView, SavedAnswer, StudentExamItem } from "@/lib/types";
import { useAuth } from "@/lib/useAuth";
import { fullscreenSupported, openCamera, useProctoring } from "@/lib/useProctoring";

type AnswerMap = Record<number, { selected_option: number | null; text_answer: string | null }>;
type Phase = "loading" | "intro" | "running" | "submitted" | "error";

const AUTOSAVE_DEBOUNCE_MS = 1500;
const AUTOSAVE_INTERVAL_MS = 20000;

function CameraPreview({ stream }: { stream: MediaStream }) {
  const ref = useRef<HTMLVideoElement>(null);
  useEffect(() => { if (ref.current) ref.current.srcObject = stream; }, [stream]);
  return (
    <div className="mt-4 border-t border-slate-100 pt-3">
      <video ref={ref} autoPlay muted playsInline className="w-full rounded-lg border border-slate-200 bg-black" aria-label="Camera preview" />
      <p className="mt-1.5 flex items-center gap-1.5 text-[11px] text-slate-500">
        <span className="h-2 w-2 rounded-full bg-emerald-500" /> Camera monitoring active
      </p>
    </div>
  );
}

function fmt(sec: number) {
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  const p = (n: number) => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${p(m)}:${p(s)}` : `${p(m)}:${p(s)}`;
}

export default function TakeExamPage() {
  const { id } = useParams<{ id: string }>();
  const { user, loading } = useAuth("student");
  const router = useRouter();
  const [phase, setPhase] = useState<Phase>("loading");
  const [error, setError] = useState("");
  const [intro, setIntro] = useState<StudentExamItem | null>(null);
  const [view, setView] = useState<AttemptView | null>(null);
  const [answers, setAnswers] = useState<AnswerMap>({});
  const [current, setCurrent] = useState(0);
  const [remaining, setRemaining] = useState(0);
  const [saveState, setSaveState] = useState<"saved" | "saving" | "offline">("saved");
  const [confirming, setConfirming] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [consent, setConsent] = useState(false);
  const [warning, setWarning] = useState<{ count: number; max: number; message: string } | null>(null);
  const [submitNote, setSubmitNote] = useState("");

  const answersRef = useRef<AnswerMap>({});
  const dirty = useRef<Set<number>>(new Set());
  const offset = useRef(0);
  const deadline = useRef(0);
  const saving = useRef(false);
  const debounce = useRef<ReturnType<typeof setTimeout> | null>(null);
  const finished = useRef(false);

  const begin = useCallback((v: AttemptView) => {
    if (v.status === "submitted") { finished.current = true; setPhase("submitted"); return; }
    const map: AnswerMap = {};
    v.answers.forEach((a: SavedAnswer) => { map[a.question_id] = { selected_option: a.selected_option, text_answer: a.text_answer }; });
    answersRef.current = map;
    setAnswers(map);
    offset.current = new Date(v.server_time).getTime() - Date.now();
    deadline.current = new Date(v.deadline_at).getTime();
    setView(v);
    setPhase("running");
  }, []);

  useEffect(() => {
    if (!user) return;
    api<AttemptView>(`/student/exams/${id}/attempt`)
      .then(begin)
      .catch(async (e) => {
        if (e instanceof ApiError && e.status === 404) {
          try {
            const list = await api<StudentExamItem[]>("/student/exams");
            const item = list.find((x) => String(x.id) === id);
            if (!item) { setError("This exam is not available to you."); return setPhase("error"); }
            if (item.state === "submitted") { finished.current = true; return setPhase("submitted"); }
            setIntro(item);
            setPhase("intro");
          } catch (err) { setError((err as Error).message); setPhase("error"); }
        } else if (e instanceof ApiError && e.status === 409 && /viva/i.test(e.message)) { router.replace(`/student/viva/${id}`); }
        else { setError(e.message); setPhase("error"); }
      });
  }, [user, id, begin]);

  async function start() {
    setError("");
    const mode = intro?.proctoring_mode ?? "off";
    if (mode !== "off" && fullscreenSupported()) { try { await document.documentElement.requestFullscreen(); } catch { /* overlay asks again */ } }
    let cam: MediaStream | null = null;
    try {
      if (mode === "strict") { cam = await openCamera(); }
      const v = await api<AttemptView>(`/student/exams/${id}/start`, { method: "POST", ...json({ camera_consent: mode === "strict" ? consent : false }) });
      if (cam) proct.setStream(cam);
      begin(v);
    } catch (e) {
      cam?.getTracks().forEach((t) => t.stop());
      if (document.fullscreenElement) void document.exitFullscreen().catch(() => {});
      setError((e as Error).message);
    }
  }

  const flush = useCallback(async (): Promise<boolean> => {
    if (finished.current) return true;
    if (saving.current) return false;
    const ids = Array.from(dirty.current);
    if (ids.length === 0) { setSaveState("saved"); return true; }
    saving.current = true;
    setSaveState("saving");
    const payload = ids.map((qid) => ({ question_id: qid, selected_option: answersRef.current[qid]?.selected_option ?? null, text_answer: answersRef.current[qid]?.text_answer ?? null }));
    try {
      await api(`/student/exams/${id}/attempt/answers`, { method: "PUT", ...json({ answers: payload }) });
      ids.forEach((qid) => {
        const sent = payload.find((p) => p.question_id === qid)!;
        const now = answersRef.current[qid];
        if ((now?.selected_option ?? null) === sent.selected_option && (now?.text_answer ?? null) === sent.text_answer) dirty.current.delete(qid);
      });
      setSaveState(dirty.current.size ? "saving" : "saved");
      return dirty.current.size === 0;
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) { finished.current = true; setPhase("submitted"); return true; }
      setSaveState("offline");
      return false;
    } finally { saving.current = false; }
  }, [id]);

  const submit = useCallback(async () => {
    if (finished.current) return;
    setSubmitting(true);
    if (debounce.current) clearTimeout(debounce.current);
    await flush();
    try {
      await api(`/student/exams/${id}/attempt/submit`, { method: "POST" });
      finished.current = true;
      setPhase("submitted");
    } catch (e) {
      setError((e as Error).message + " Please try again.");
      setSubmitting(false);
    }
  }, [flush, id]);

  const proct = useProctoring({
    examId: id,
    mode: view?.proctoring_mode ?? "off",
    active: phase === "running",
    snapshotInterval: view?.snapshot_interval_seconds ?? 30,
    onAutoSubmit: () => { finished.current = true; setSubmitNote("Your exam was submitted automatically because the violation limit was reached."); setPhase("submitted"); },
    onWarning: setWarning,
  });

  useEffect(() => { if (phase === "submitted" && document.fullscreenElement) void document.exitFullscreen().catch(() => {}); }, [phase]);

  useEffect(() => {
    if (phase !== "running") return;
    const tick = () => {
      const left = Math.max(0, Math.round((deadline.current - (Date.now() + offset.current)) / 1000));
      setRemaining(left);
      if (left <= 0 && !finished.current) submit();
    };
    tick();
    const t = setInterval(tick, 1000);
    return () => clearInterval(t);
  }, [phase, submit]);

  useEffect(() => {
    if (phase !== "running") return;
    const iv = setInterval(() => { if (dirty.current.size) flush(); }, AUTOSAVE_INTERVAL_MS);
    const onVis = () => { if (document.visibilityState === "hidden") flush(); };
    const onUnload = (e: BeforeUnloadEvent) => { if (!finished.current) { e.preventDefault(); e.returnValue = ""; } };
    document.addEventListener("visibilitychange", onVis);
    window.addEventListener("beforeunload", onUnload);
    return () => { clearInterval(iv); document.removeEventListener("visibilitychange", onVis); window.removeEventListener("beforeunload", onUnload); };
  }, [phase, flush]);

  function setAnswer(qid: number, patch: Partial<AnswerMap[number]>) {
    const base = answersRef.current[qid] ?? { selected_option: null, text_answer: null };
    const next = { ...base, ...patch };
    answersRef.current = { ...answersRef.current, [qid]: next };
    setAnswers(answersRef.current);
    dirty.current.add(qid);
    setSaveState("saving");
    if (debounce.current) clearTimeout(debounce.current);
    debounce.current = setTimeout(() => flush(), AUTOSAVE_DEBOUNCE_MS);
  }

  const isAnswered = (qid: number) => { const a = answers[qid]; return !!a && (a.selected_option !== null || !!a.text_answer?.trim()); };
  const unanswered = useMemo(() => (view ? view.questions.filter((q) => !isAnswered(q.id)).length : 0), [view, answers]); // eslint-disable-line react-hooks/exhaustive-deps

  if (loading || !user || phase === "loading") return <p className="p-8 text-sm text-slate-500">Loading exam…</p>;

  if (phase === "error") return (
    <div className="flex min-h-screen items-center justify-center bg-[#f6f8fb] p-6">
      <div className="card w-full max-w-md space-y-4 text-center">
        <p className="text-sm text-red-700">{error}</p>
        <Link href="/student" className="btn-secondary">Back to my exams</Link>
      </div>
    </div>
  );

  if (phase === "submitted") return (
    <div className="flex min-h-screen items-center justify-center bg-[#f6f8fb] p-6">
      <div className="card w-full max-w-md space-y-4 p-8 text-center">
        <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-full bg-emerald-100 text-2xl text-emerald-700">✓</div>
        <h1 className="text-xl font-semibold text-slate-900">Exam submitted</h1>
        {submitNote && <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">{submitNote}</p>}
        <p className="text-sm text-slate-600">Your answers have been safely recorded. Your instructor will share the results with you.</p>
        <Link href="/student" className="btn-primary w-full py-2.5">Back to my exams</Link>
      </div>
    </div>
  );

  if (phase === "intro" && intro) return (
    <div className="flex min-h-screen items-center justify-center bg-[#f6f8fb] p-4 sm:p-8">
      <div className="card w-full max-w-2xl space-y-5 p-6 sm:p-8">
        <div>
          <span className="inline-block rounded-full bg-blue-50 px-2.5 py-0.5 text-xs font-medium text-blue-700">Exam Instructions</span>
          <h1 className="mt-2 text-2xl font-semibold tracking-tight text-slate-900">{intro.title}</h1>
          {intro.description && <p className="mt-1 whitespace-pre-wrap text-sm text-slate-600">{intro.description}</p>}
        </div>

        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3">
            <div className="text-xs text-slate-500">Questions</div>
            <div className="mt-0.5 text-lg font-semibold tabular-nums">{intro.question_count}</div>
          </div>
          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3">
            <div className="text-xs text-slate-500">Total Marks</div>
            <div className="mt-0.5 text-lg font-semibold tabular-nums">{intro.total_marks}</div>
          </div>
          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3">
            <div className="text-xs text-slate-500">Duration</div>
            <div className="mt-0.5 text-lg font-semibold tabular-nums">{intro.duration_minutes} min</div>
          </div>
          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3">
            <div className="text-xs text-slate-500">Proctoring</div>
            <div className="mt-0.5 text-lg font-semibold capitalize">{intro.proctoring_mode}</div>
          </div>
        </div>

        <ul className="space-y-2 rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-700">
          <li className="flex items-start gap-2"><span className="text-blue-600">•</span> The timer starts when you click Start and continues running if you close the page.</li>
          <li className="flex items-start gap-2"><span className="text-blue-600">•</span> Answers autosave continuously; you can resume if your connection drops.</li>
          <li className="flex items-start gap-2"><span className="text-blue-600">•</span> You can submit only once. When time expires, your attempt is submitted automatically.</li>
        </ul>

        {intro.proctoring_mode !== "off" && (
          <div className="space-y-2 rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-900">
            <p className="font-semibold">Proctored Exam{intro.proctoring_mode === "strict" ? " (Camera Required)" : ""}</p>
            <ul className="list-disc space-y-1 pl-5 text-xs sm:text-sm">
              <li>Runs in fullscreen. Leaving fullscreen or switching tabs is recorded as a violation.</li>
              <li>Copy, paste, and right-click are disabled.</li>
              {intro.max_violations > 0 ? <li>After {intro.max_violations} violations your exam is submitted automatically.</li> : <li>All violations are reported to your instructor.</li>}
              {intro.proctoring_mode === "strict" && <li>Your camera captures periodic snapshots for your instructor during the exam.</li>}
            </ul>
            {intro.proctoring_mode === "strict" && (
              <label className="flex items-start gap-2 pt-1 font-medium">
                <input type="checkbox" className="mt-1" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
                I agree to camera monitoring during this exam.
              </label>
            )}
          </div>
        )}

        {error && <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}

        <div className="flex items-center justify-between pt-2">
          <Link href="/student" className="btn-secondary">← Back</Link>
          <button className="btn-primary px-6 py-2.5" disabled={intro.proctoring_mode === "strict" && !consent} onClick={start}>
            Start Exam →
          </button>
        </div>
      </div>
    </div>
  );

  if (!view) return null;
  const q = view.questions[current];
  const a = answers[q.id];
  const low = remaining <= 300;
  const answeredCount = view.questions.length - unanswered;
  const progressPct = Math.round((answeredCount / Math.max(1, view.questions.length)) * 100);

  return (
    <div className="min-h-screen bg-[#f6f8fb]">
      <header className="sticky top-0 z-10 border-b border-slate-200/90 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-3 px-4 py-3">
          <div className="min-w-0">
            <div className="truncate text-sm font-semibold text-slate-900 sm:text-base">{view.title}</div>
            <div className="mt-1 hidden items-center gap-2 sm:flex">
              <div className="h-1.5 w-36 overflow-hidden rounded-full bg-slate-200">
                <div className="h-full rounded-full bg-blue-600 transition-all" style={{ width: `${progressPct}%` }} />
              </div>
              <span className="text-xs text-slate-500">{answeredCount}/{view.questions.length} answered</span>
            </div>
          </div>

          <div className="flex items-center gap-3 text-sm">
            <span className={`hidden items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium sm:inline-flex ${
              saveState === "offline"
                ? "bg-red-50 text-red-700"
                : saveState === "saving"
                ? "bg-amber-50 text-amber-800"
                : "bg-emerald-50 text-emerald-700"
            }`}>
              <span className={`h-1.5 w-1.5 rounded-full ${
                saveState === "offline" ? "bg-red-600" : saveState === "saving" ? "bg-amber-500" : "bg-emerald-500"
              }`} />
              {saveState === "saved" ? "Saved" : saveState === "saving" ? "Saving…" : "Offline"}
            </span>
            <span
              aria-label="Time remaining"
              className={`rounded-lg px-3 py-1.5 font-mono text-sm font-semibold tabular-nums ${
                low ? "animate-pulse bg-red-100 text-red-700 ring-1 ring-red-300" : "bg-slate-100 text-slate-800"
              }`}
            >
              {fmt(remaining)}
            </span>
            <button className="btn-primary" onClick={() => setConfirming(true)}>Submit</button>
          </div>
        </div>
      </header>

      {warning && (
        <div role="alert" className="border-b border-red-200 bg-red-50 px-4 py-2.5 text-center text-sm text-red-800">
          <strong>Warning:</strong> {warning.message} Violation {warning.count}{warning.max > 0 ? ` of ${warning.max}` : ""}.
          {warning.max > 0 && " The exam is submitted automatically when the limit is reached."}
          <button className="ml-3 font-medium underline" onClick={() => setWarning(null)}>Dismiss</button>
        </div>
      )}

      <main className="mx-auto grid max-w-6xl gap-5 px-4 py-6 md:grid-cols-[1fr_17rem]">
        <section className="card flex flex-col justify-between space-y-6 p-6">
          <div className="space-y-5">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
              <span className="rounded-full bg-blue-50 px-3 py-1 text-xs font-semibold text-blue-700">
                Question {q.number} of {view.total_questions}
              </span>
              <span className="text-xs font-medium text-slate-500">
                {q.marks} mark{q.marks === 1 ? "" : "s"}
                {view.negative_marking > 0 && (q.type === "mcq" || q.type === "true_false")
                  ? ` · −${+(q.marks * view.negative_marking).toFixed(2)} for wrong answer`
                  : ""}
              </span>
            </div>

            <p className={`whitespace-pre-wrap text-base font-medium leading-relaxed text-slate-900 ${proct.proctored ? "select-none" : ""}`}>
              {q.text}
            </p>

            {q.options && (
              <div className="space-y-2.5" role="radiogroup" aria-label="Answer options">
                {q.options.map((o, i) => {
                  const checked = a?.selected_option === o.id;
                  return (
                    <label
                      key={o.id}
                      className={`flex cursor-pointer items-center gap-3 rounded-xl border px-4 py-3 text-sm transition ${
                        checked
                          ? "border-blue-600 bg-blue-50/70 text-slate-900 shadow-sm ring-1 ring-blue-600/20"
                          : "border-slate-200 bg-white text-slate-700 hover:border-slate-300 hover:bg-slate-50"
                      }`}
                    >
                      <input type="radio" name={`q${q.id}`} className="sr-only" checked={checked} onChange={() => setAnswer(q.id, { selected_option: o.id })} />
                      <span
                        className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-xs font-semibold ${
                          checked ? "bg-blue-600 text-white" : "bg-slate-100 text-slate-600"
                        }`}
                      >
                        {q.type === "mcq" ? String.fromCharCode(65 + i) : i === 0 ? "T" : "F"}
                      </span>
                      <span className="leading-snug">{o.text}</span>
                    </label>
                  );
                })}
                {a?.selected_option != null && (
                  <button type="button" className="pt-1 text-xs font-medium text-slate-500 hover:text-slate-800 underline" onClick={() => setAnswer(q.id, { selected_option: null })}>
                    Clear my answer
                  </button>
                )}
              </div>
            )}

            {!q.options && (
              <textarea
                className="input h-52 leading-relaxed"
                maxLength={10000}
                placeholder="Type your detailed answer here…"
                value={a?.text_answer ?? ""}
                onChange={(e) => setAnswer(q.id, { text_answer: e.target.value })}
              />
            )}
          </div>

          <div className="flex items-center justify-between border-t border-slate-100 pt-4">
            <button className="btn-secondary" disabled={current === 0} onClick={() => setCurrent(current - 1)}>
              ← Previous
            </button>
            <button className="btn-primary" disabled={current === view.questions.length - 1} onClick={() => setCurrent(current + 1)}>
              Next →
            </button>
          </div>
        </section>

        <aside className="card h-fit p-5">
          <div className="mb-3 flex items-center justify-between">
            <span className="text-sm font-semibold text-slate-900">Question Palette</span>
            <span className="text-xs font-medium text-slate-500">{answeredCount}/{view.questions.length}</span>
          </div>
          <div className="grid grid-cols-5 gap-2">
            {view.questions.map((x, i) => (
              <button
                key={x.id}
                onClick={() => setCurrent(i)}
                aria-label={`Question ${x.number}${isAnswered(x.id) ? " answered" : ""}`}
                className={`h-9 rounded-lg text-xs font-semibold transition ${
                  i === current ? "ring-2 ring-blue-600 ring-offset-1" : ""
                } ${isAnswered(x.id) ? "bg-blue-600 text-white" : "bg-slate-100 text-slate-700 hover:bg-slate-200"}`}
              >
                {x.number}
              </button>
            ))}
          </div>
          <div className="mt-4 flex flex-wrap gap-3 border-t border-slate-100 pt-3 text-[11px] text-slate-500">
            <span className="flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded bg-blue-600" /> Answered</span>
            <span className="flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded bg-slate-200" /> Unanswered</span>
          </div>
          {proct.strict && proct.stream && <CameraPreview stream={proct.stream} />}
        </aside>
      </main>

      {proct.proctored && (!proct.inFullscreen || (proct.strict && !proct.cameraOk)) && (
        <div className="fixed inset-0 z-30 flex items-center justify-center bg-slate-900/90 p-4 backdrop-blur-sm" role="alertdialog" aria-label="Proctoring requirement">
          <div className="card w-full max-w-sm space-y-4 p-6 text-center">
            <h2 className="text-lg font-semibold">{!proct.inFullscreen ? "Return to fullscreen" : "Camera required"}</h2>
            <p className="text-sm text-slate-600">{!proct.inFullscreen ? "This exam must be taken in fullscreen. Your timer is still running." : "Your camera is off or blocked. Turn it on to continue. Your timer is still running."}</p>
            {!proct.inFullscreen
              ? <button className="btn-primary w-full" onClick={proct.enterFullscreen}>Continue in fullscreen</button>
              : <button className="btn-primary w-full" onClick={proct.retryCamera}>Turn camera on</button>}
          </div>
        </div>
      )}

      {confirming && (
        <div className="fixed inset-0 z-20 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-xs">
          <div className="card w-full max-w-sm space-y-4 p-6">
            <h2 className="text-lg font-semibold text-slate-900">Submit exam?</h2>
            <p className="text-sm text-slate-600">
              {unanswered > 0 ? `You have ${unanswered} unanswered question${unanswered === 1 ? "" : "s"}. ` : ""}
              You cannot change your answers after submitting.
            </p>
            {error && <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
            <div className="flex justify-end gap-2 pt-1">
              <button className="btn-secondary" disabled={submitting} onClick={() => setConfirming(false)}>Keep working</button>
              <button className="btn-primary" disabled={submitting} onClick={submit}>{submitting ? "Submitting…" : "Submit now"}</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
