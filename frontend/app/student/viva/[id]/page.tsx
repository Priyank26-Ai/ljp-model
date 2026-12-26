"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, json } from "@/lib/api";
import type { StudentExamItem, VivaState } from "@/lib/types";
import { useAuth } from "@/lib/useAuth";
import { fullscreenSupported, openCamera, useProctoring } from "@/lib/useProctoring";

type Phase = "loading" | "intro" | "running" | "submitted" | "error";

function fmt(sec: number) {
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  const p = (n: number) => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${p(m)}:${p(s)}` : `${p(m)}:${p(s)}`;
}

function CameraPreview({ stream }: { stream: MediaStream }) {
  const ref = useRef<HTMLVideoElement>(null);
  useEffect(() => { if (ref.current) ref.current.srcObject = stream; }, [stream]);
  return <video ref={ref} autoPlay muted playsInline className="h-20 w-28 rounded-lg border border-slate-200 bg-black" aria-label="Camera preview" />;
}

export default function VivaPage() {
  const { id } = useParams<{ id: string }>();
  const { user, loading } = useAuth("student");
  const [phase, setPhase] = useState<Phase>("loading");
  const [error, setError] = useState("");
  const [intro, setIntro] = useState<StudentExamItem | null>(null);
  const [state, setState] = useState<VivaState | null>(null);
  const [remaining, setRemaining] = useState(0);
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [consent, setConsent] = useState(false);
  const [warning, setWarning] = useState<{ count: number; max: number; message: string } | null>(null);
  const [note, setNote] = useState("");
  const [recording, setRecording] = useState(false);
  const [recSeconds, setRecSeconds] = useState(0);
  const [transcribing, setTranscribing] = useState(false);
  const [voiceNote, setVoiceNote] = useState("");
  const [speak, setSpeak] = useState(false);

  const offset = useRef(0);
  const deadline = useRef(0);
  const finished = useRef(false);
  const bottom = useRef<HTMLDivElement>(null);
  const recorder = useRef<MediaRecorder | null>(null);
  const micStream = useRef<MediaStream | null>(null);
  const usedVoice = useRef(false);
  const spoken = useRef(0);
  const recTimer = useRef<ReturnType<typeof setInterval> | null>(null);
  const srRef = useRef<{ stop: () => void } | null>(null);

  const apply = useCallback((v: VivaState) => {
    if (v.status === "submitted") {
      finished.current = true;
      if (v.submit_reason === "violations") setNote("Your viva was ended automatically because the violation limit was reached.");
      else if (v.submit_reason === "timeout") setNote("Time ran out, so your viva was submitted automatically.");
      setPhase("submitted");
      return;
    }
    offset.current = new Date(v.server_time).getTime() - Date.now();
    deadline.current = Date.now() + offset.current + v.seconds_remaining * 1000;
    setState(v);
    setPhase("running");
  }, []);

  useEffect(() => {
    if (!user) return;
    api<VivaState>(`/student/viva/${id}`)
      .then(apply)
      .catch(async (e) => {
        if (e instanceof ApiError && e.status === 404) {
          try {
            const list = await api<StudentExamItem[]>("/student/exams");
            const item = list.find((x) => String(x.id) === id && x.kind === "viva");
            if (!item) { setError("This viva is not available to you."); return setPhase("error"); }
            if (item.state === "submitted") { finished.current = true; return setPhase("submitted"); }
            setIntro(item);
            setPhase("intro");
          } catch (err) { setError((err as Error).message); setPhase("error"); }
        } else { setError(e.message); setPhase("error"); }
      });
  }, [user, id, apply]);

  async function start() {
    setError("");
    const mode = intro?.proctoring_mode ?? "off";
    if (mode !== "off" && fullscreenSupported()) { try { await document.documentElement.requestFullscreen(); } catch { /* overlay asks again */ } }
    let cam: MediaStream | null = null;
    try {
      if (mode === "strict") cam = await openCamera();
      const v = await api<VivaState>(`/student/viva/${id}/start`, { method: "POST", ...json({ camera_consent: mode === "strict" ? consent : false }) });
      if (cam) proct.setStream(cam);
      apply(v);
    } catch (e) {
      cam?.getTracks().forEach((t) => t.stop());
      if (document.fullscreenElement) void document.exitFullscreen().catch(() => {});
      setError((e as Error).message);
    }
  }

  const finish = useCallback(async () => {
    if (finished.current) return;
    setSending(true);
    try { apply(await api<VivaState>(`/student/viva/${id}/finish`, { method: "POST" })); }
    catch (e) { setError((e as Error).message); setSending(false); setConfirming(false); }
  }, [id, apply]);

  async function send() {
    const t = text.trim();
    if (!t || sending || !state?.awaiting_answer) return;
    setSending(true); setError("");
    try {
      const v = await api<VivaState>(`/student/viva/${id}/answer`, { method: "POST", ...json({ text: t, via: usedVoice.current ? "voice" : "text" }) });
      setText(""); setVoiceNote(""); usedVoice.current = false;
      apply(v);
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) { finished.current = true; setNote("Your viva has ended."); setPhase("submitted"); }
      else setError((e as Error).message);
    }
    setSending(false);
  }

type SR = { lang: string; continuous: boolean; interimResults: boolean; start: () => void; stop: () => void; onresult: ((e: { resultIndex: number; results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal: boolean }> }) => void) | null; onend: (() => void) | null; onerror: ((e: { error: string }) => void) | null };
  const SpeechRec = (typeof window !== "undefined" ? ((window as unknown as { SpeechRecognition?: new () => SR; webkitSpeechRecognition?: new () => SR }).SpeechRecognition ?? (window as unknown as { webkitSpeechRecognition?: new () => SR }).webkitSpeechRecognition) : undefined);
  const browserEngine = state?.voice_engine === "browser";
  const voiceSupported = typeof window !== "undefined" && (browserEngine ? !!SpeechRec : !!navigator.mediaDevices?.getUserMedia && typeof MediaRecorder !== "undefined");

  function startBrowserRecognition() {
    if (!SpeechRec) return;
    setError(""); setVoiceNote("");
    window.speechSynthesis?.cancel();
    const rec = new SpeechRec();
    rec.lang = "en-IN"; rec.continuous = true; rec.interimResults = false;
    const base = text.trim();
    let heard = "";
    rec.onresult = (e) => {
      for (let i = e.resultIndex; i < e.results.length; i++) if (e.results[i].isFinal) heard += " " + e.results[i][0].transcript.trim();
      setText((base ? base + " " : "") + heard.trim());
      usedVoice.current = true;
    };
    rec.onerror = (e) => { if (e.error === "not-allowed") setError("Microphone access was blocked. Allow the microphone in your browser, or type your answer."); else if (e.error !== "no-speech" && e.error !== "aborted") setError("Speech recognition failed. You can type your answer."); };
    rec.onend = () => {
      if (recTimer.current) clearInterval(recTimer.current);
      setRecording(false);
      if (heard.trim()) setVoiceNote("Converted from your voice by your browser. Check it, fix any mistakes, then send.");
    };
    srRef.current = rec;
    rec.start();
    setRecSeconds(0); setRecording(true);
    recTimer.current = setInterval(() => setRecSeconds((s) => { if (s + 1 >= 120) srRef.current?.stop(); return s + 1; }), 1000);
  }

  function stopMicStream() { micStream.current?.getTracks().forEach((t) => t.stop()); micStream.current = null; }

  async function startRecording() {
    if (state?.voice_engine === "browser") return startBrowserRecognition();
    setError(""); setVoiceNote("");
    if (typeof window !== "undefined") window.speechSynthesis?.cancel();
    let stream: MediaStream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
    catch { return setError("Microphone access was blocked. Allow the microphone in your browser, or type your answer."); }
    micStream.current = stream;
    const type = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg"].find((m) => MediaRecorder.isTypeSupported(m));
    const rec = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
    const chunks: Blob[] = [];
    rec.ondataavailable = (e) => { if (e.data.size > 0) chunks.push(e.data); };
    rec.onstop = async () => {
      if (recTimer.current) clearInterval(recTimer.current);
      setRecording(false);
      stopMicStream();
      const blob = new Blob(chunks, { type: rec.mimeType || "audio/webm" });
      setTranscribing(true);
      try {
        const fd = new FormData();
        fd.append("audio", blob, "answer.webm");
        const r = await api<{ text: string }>(`/student/viva/${id}/transcribe`, { method: "POST", body: fd });
        setText((prev) => (prev.trim() ? prev.trim() + " " : "") + r.text);
        usedVoice.current = true;
        setVoiceNote("Transcribed from your voice. Check it, fix any mistakes, then send.");
      } catch (e) { setError((e as Error).message); }
      setTranscribing(false);
    };
    recorder.current = rec;
    rec.start();
    setRecSeconds(0); setRecording(true);
    recTimer.current = setInterval(() => setRecSeconds((s) => { if (s + 1 >= 120) rec.state === "recording" && rec.stop(); return s + 1; }), 1000);
  }

  function stopRecording() { if (srRef.current) { srRef.current.stop(); return; } if (recorder.current?.state === "recording") recorder.current.stop(); }

  const proct = useProctoring({
    examId: id,
    mode: state?.proctoring_mode ?? "off",
    active: phase === "running",
    snapshotInterval: state?.snapshot_interval_seconds ?? 30,
    onAutoSubmit: () => { finished.current = true; setNote("Your viva was ended automatically because the violation limit was reached."); setPhase("submitted"); },
    onWarning: setWarning,
  });

  useEffect(() => { if (phase === "submitted" && document.fullscreenElement) void document.exitFullscreen().catch(() => {}); }, [phase]);

  useEffect(() => {
    if (phase !== "running") return;
    const tick = () => {
      const left = Math.max(0, Math.round((deadline.current - (Date.now() + offset.current)) / 1000));
      setRemaining(left);
      if (left <= 0 && !finished.current) void finish();
    };
    tick();
    const t = setInterval(tick, 1000);
    return () => clearInterval(t);
  }, [phase, finish]);

  useEffect(() => { bottom.current?.scrollIntoView({ behavior: "smooth" }); }, [state?.messages.length, sending]);

  // read the examiner's newest message aloud (browser speech synthesis), only when the student turned it on
  useEffect(() => {
    if (!speak || !state || typeof window === "undefined" || !window.speechSynthesis) return;
    const n = state.messages.length;
    const last = state.messages[n - 1];
    if (n > spoken.current && last?.role === "ai") { window.speechSynthesis.cancel(); window.speechSynthesis.speak(new SpeechSynthesisUtterance(last.text)); }
    spoken.current = n;
  }, [speak, state]);

  useEffect(() => () => { stopMicStream(); if (recTimer.current) clearInterval(recTimer.current); if (typeof window !== "undefined") window.speechSynthesis?.cancel(); }, []);

  if (loading || !user || phase === "loading") return <p className="p-8 text-sm text-slate-500">Loading viva…</p>;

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
        <h1 className="text-xl font-semibold text-slate-900">Viva completed</h1>
        {note && <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">{note}</p>}
        <p className="text-sm text-slate-600">Your answers have been recorded. Your instructor will share the results with you.</p>
        <Link href="/student" className="btn-primary w-full py-2.5">Back to my exams</Link>
      </div>
    </div>
  );

  if (phase === "intro" && intro) return (
    <div className="flex min-h-screen items-center justify-center bg-[#f6f8fb] p-4 sm:p-8">
      <div className="card w-full max-w-2xl space-y-5 p-6 sm:p-8">
        <div>
          <span className="inline-block rounded-full bg-violet-50 px-2.5 py-0.5 text-xs font-medium text-violet-700">AI Viva</span>
          <h1 className="mt-2 text-2xl font-semibold tracking-tight text-slate-900">{intro.title}</h1>
          {intro.description && <p className="mt-1 whitespace-pre-wrap text-sm text-slate-600">{intro.description}</p>}
        </div>
        <div className="grid grid-cols-3 gap-3">
          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3"><div className="text-xs text-slate-500">Questions</div><div className="mt-0.5 text-lg font-semibold">{intro.question_count}</div></div>
          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3"><div className="text-xs text-slate-500">Duration</div><div className="mt-0.5 text-lg font-semibold">{intro.duration_minutes} min</div></div>
          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3"><div className="text-xs text-slate-500">Proctoring</div><div className="mt-0.5 text-lg font-semibold capitalize">{intro.proctoring_mode}</div></div>
        </div>
        <ul className="space-y-2 rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-700">
          <li className="flex gap-2"><span className="text-violet-600">•</span> An AI examiner asks you one question at a time. Type your answer and send it.</li>
          <li className="flex gap-2"><span className="text-violet-600">•</span> The examiner may ask a short follow-up. Some questions are practical: explain how you would apply the concept.</li>
          <li className="flex gap-2"><span className="text-violet-600">•</span> Once you send an answer you cannot change it. The timer starts now and keeps running if you close the page.</li>
          <li className="flex gap-2"><span className="text-violet-600">•</span> Your whole conversation is recorded and graded by AI; your instructor reviews the marks.</li>
        </ul>
        {intro.proctoring_mode !== "off" && (
          <div className="space-y-2 rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-900">
            <p className="font-semibold">Proctored viva{intro.proctoring_mode === "strict" ? " (camera required)" : ""}</p>
            <ul className="list-disc space-y-1 pl-5 text-xs sm:text-sm">
              <li>Runs in fullscreen. Leaving fullscreen or switching tabs is recorded as a violation.</li>
              <li>Copy, paste, and right-click are disabled.</li>
              {intro.max_violations > 0 ? <li>After {intro.max_violations} violations your viva ends automatically.</li> : <li>All violations are reported to your instructor.</li>}
              {intro.proctoring_mode === "strict" && <li>Your camera captures periodic snapshots for your instructor.</li>}
            </ul>
            {intro.proctoring_mode === "strict" && (
              <label className="flex items-start gap-2 pt-1 font-medium">
                <input type="checkbox" className="mt-1" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
                I agree to camera monitoring during this viva.
              </label>
            )}
          </div>
        )}
        {error && <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
        <div className="flex items-center justify-between pt-2">
          <Link href="/student" className="btn-secondary">← Back</Link>
          <button className="btn-primary px-6 py-2.5" disabled={intro.proctoring_mode === "strict" && !consent} onClick={start}>Start Viva →</button>
        </div>
      </div>
    </div>
  );

  if (!state) return null;
  const low = remaining <= 300;

  return (
    <div className="flex min-h-screen flex-col bg-[#f6f8fb]">
      <header className="sticky top-0 z-10 border-b border-slate-200/90 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-3xl items-center justify-between gap-3 px-4 py-3">
          <div className="min-w-0">
            <div className="truncate text-sm font-semibold text-slate-900 sm:text-base">{state.title}</div>
            <div className="text-xs text-slate-500">
              Question {Math.max(1, state.question_number)} of {state.total_questions}
              {state.question_kind && <span className="ml-2 rounded-full bg-violet-50 px-2 py-0.5 text-violet-700">{state.question_kind}</span>}
            </div>
          </div>
          <div className="flex items-center gap-3">
            {proct.strict && proct.stream && <CameraPreview stream={proct.stream} />}
            <div aria-label="Time remaining" className={`rounded-lg px-3 py-1.5 font-mono text-sm font-semibold tabular-nums ${low ? "bg-red-50 text-red-700" : "bg-slate-100 text-slate-800"}`}>{fmt(remaining)}</div>
            <button className="btn-secondary py-1.5 text-xs" onClick={() => setConfirming(true)}>End viva</button>
          </div>
        </div>
      </header>

      {warning && (
        <div role="status" className="border-b border-amber-300 bg-amber-50 px-4 py-2 text-center text-sm text-amber-900">
          Violation {warning.count}{warning.max > 0 ? ` of ${warning.max}` : ""}: {warning.message}
        </div>
      )}

      <main className="mx-auto w-full max-w-3xl flex-1 space-y-3 px-4 py-5 select-none" aria-live="polite">
        {state.messages.map((m, i) => (
          <div key={i} className={`flex ${m.role === "student" ? "justify-end" : "justify-start"}`}>
            <div className={`max-w-[85%] whitespace-pre-wrap rounded-2xl px-4 py-2.5 text-sm ${m.role === "student" ? "rounded-br-sm bg-blue-600 text-white" : "rounded-bl-sm border border-slate-200 bg-white text-slate-900"}`}>
              {m.role === "ai" && <div className="mb-0.5 text-[11px] font-medium text-violet-700">{m.kind === "followup" ? "Examiner · follow-up" : "Examiner"}</div>}
              {m.text}
            </div>
          </div>
        ))}
        {sending && <div className="text-xs text-slate-500">The examiner is thinking…</div>}
        <div ref={bottom} />
      </main>

      <footer className="sticky bottom-0 border-t border-slate-200 bg-white">
        <div className="mx-auto max-w-3xl space-y-2 px-4 py-3">
          {error && <p role="alert" className="rounded bg-red-50 px-3 py-1.5 text-sm text-red-700">{error}</p>}
          <textarea
            className="input h-28 w-full resize-none"
            placeholder={state.awaiting_answer ? "Type your answer…" : "Please wait…"}
            aria-label="Your answer"
            maxLength={state.max_answer_chars}
            disabled={!state.awaiting_answer || sending || recording}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); void send(); } }}
          />
          {voiceNote && <p className="text-xs text-violet-700">{voiceNote}</p>}
          {recording && <p role="status" className="text-xs font-medium text-red-600">● Recording… {fmt(recSeconds)} (max 2:00). Press Stop when you finish.</p>}
          {transcribing && <p role="status" className="text-xs text-slate-500">Turning your voice into text…</p>}
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500">
            <span>{text.length}/{state.max_answer_chars} · Ctrl+Enter to send</span>
            <div className="flex items-center gap-2">
              <label className="flex items-center gap-1"><input type="checkbox" checked={speak} onChange={(e) => { setSpeak(e.target.checked); if (!e.target.checked) window.speechSynthesis?.cancel(); }} /> Read questions aloud</label>
              {state.allow_voice && voiceSupported && (recording
                ? <button className="btn-secondary px-3 py-2 text-red-700" onClick={stopRecording}>■ Stop</button>
                : <button className="btn-secondary px-3 py-2" disabled={!state.awaiting_answer || sending || transcribing} onClick={startRecording}>🎤 Answer by voice</button>)}
              <button className="btn-primary px-5 py-2" disabled={!text.trim() || sending || !state.awaiting_answer || recording || transcribing} onClick={send}>{sending ? "Sending…" : "Send answer"}</button>
            </div>
          </div>
        </div>
      </footer>

      {proct.proctored && (!proct.inFullscreen || (proct.strict && !proct.cameraOk)) && (
        <div className="fixed inset-0 z-30 flex items-center justify-center bg-slate-900/90 p-4 backdrop-blur-sm" role="alertdialog" aria-label="Proctoring requirement">
          <div className="card w-full max-w-sm space-y-4 p-6 text-center">
            <h2 className="text-lg font-semibold">{!proct.inFullscreen ? "Return to fullscreen" : "Camera required"}</h2>
            <p className="text-sm text-slate-600">{!proct.inFullscreen ? "This viva must be taken in fullscreen. Your timer is still running." : "Your camera is off or blocked. Turn it on to continue. Your timer is still running."}</p>
            {!proct.inFullscreen
              ? <button className="btn-primary w-full" onClick={proct.enterFullscreen}>Continue in fullscreen</button>
              : <button className="btn-primary w-full" onClick={proct.retryCamera}>Turn camera on</button>}
          </div>
        </div>
      )}

      {confirming && (
        <div className="fixed inset-0 z-20 flex items-center justify-center bg-slate-900/50 p-4">
          <div className="card w-full max-w-sm space-y-4 p-6">
            <h2 className="text-lg font-semibold text-slate-900">End the viva now?</h2>
            <p className="text-sm text-slate-600">Questions you have not answered will get zero marks. You cannot continue afterwards.</p>
            <div className="flex justify-end gap-2 pt-1">
              <button className="btn-secondary" disabled={sending} onClick={() => setConfirming(false)}>Keep going</button>
              <button className="btn-primary" disabled={sending} onClick={finish}>{sending ? "Ending…" : "End viva"}</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
