"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api, json } from "./api";

type Mode = "off" | "basic" | "strict";
type VType = "tab_hidden" | "window_blur" | "fullscreen_exit" | "camera_lost" | "no_face" | "multiple_faces" | "copy_attempt" | "paste_attempt" | "cut_attempt" | "context_menu";

interface Options {
  examId: string;
  mode: Mode;
  active: boolean; // true only while the student is taking the exam
  snapshotInterval: number; // seconds
  onAutoSubmit: () => void; // server ended the exam (violation limit)
  onWarning: (w: { count: number; max: number; message: string }) => void;
}

const MESSAGES: Partial<Record<VType, string>> = {
  tab_hidden: "You left the exam tab.",
  window_blur: "The exam window lost focus.",
  fullscreen_exit: "You left fullscreen mode.",
  camera_lost: "Your camera was turned off or blocked.",
  no_face: "We could not see your face in the camera.",
  multiple_faces: "More than one person was visible in the camera.",
};

// Minimal typing for the experimental browser FaceDetector API (Chrome/Edge); absent elsewhere.
type FaceDetectorCtor = new (o?: { fastMode?: boolean; maxDetectedFaces?: number }) => { detect: (i: CanvasImageSource) => Promise<unknown[]> };

export const fullscreenSupported = () => typeof document !== "undefined" && !!document.documentElement.requestFullscreen;

export async function openCamera(): Promise<MediaStream> {
  if (!navigator.mediaDevices?.getUserMedia) throw new Error("This browser does not support camera access.");
  try {
    return await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: "user" }, audio: false });
  } catch {
    throw new Error("Camera access was blocked. Allow the camera in your browser settings and try again.");
  }
}

export function useProctoring(o: Options) {
  const { examId, mode, active, snapshotInterval, onAutoSubmit, onWarning } = o;
  const proctored = mode !== "off";
  const strict = mode === "strict";

  const [inFullscreen, setInFullscreen] = useState(true);
  const [cameraOk, setCameraOk] = useState(true);
  const [stream, setStreamState] = useState<MediaStream | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const queue = useRef<{ type: VType; detail?: string }[]>([]);
  const sending = useRef(false);
  const noFaceStreak = useRef(0);
  const cb = useRef({ onAutoSubmit, onWarning });
  cb.current = { onAutoSubmit, onWarning };

  const setStream = useCallback((s: MediaStream | null) => { streamRef.current = s; setStreamState(s); }, []);

  const drain = useCallback(async () => {
    if (sending.current) return;
    sending.current = true;
    try {
      while (queue.current.length) {
        const ev = queue.current[0];
        try {
          const r = await api<{ counted: boolean; violation_count: number; max_violations: number; status: string }>(`/student/exams/${examId}/attempt/violations`, { method: "POST", ...json(ev) });
          queue.current.shift();
          if (r.status === "submitted") { cb.current.onAutoSubmit(); queue.current = []; break; }
          if (r.counted) cb.current.onWarning({ count: r.violation_count, max: r.max_violations, message: MESSAGES[ev.type] ?? "Suspicious activity was detected." });
        } catch (e) {
          const status = (e as { status?: number }).status;
          if (status && status >= 400 && status < 500) { queue.current.shift(); if (status === 409) { cb.current.onAutoSubmit(); queue.current = []; break; } continue; }
          break; // network error: keep the event and retry later
        }
      }
    } finally { sending.current = false; }
  }, [examId]);

  const report = useCallback((type: VType, detail?: string) => { queue.current.push({ type, detail }); void drain(); }, [drain]);

  // retry queued events if the network was down
  useEffect(() => {
    if (!active || !proctored) return;
    const t = setInterval(() => { if (queue.current.length) void drain(); }, 5000);
    return () => clearInterval(t);
  }, [active, proctored, drain]);

  // tab / focus / fullscreen / clipboard
  useEffect(() => {
    if (!active || !proctored) return;
    const fsOk = fullscreenSupported();
    const syncFs = () => setInFullscreen(!fsOk || !!document.fullscreenElement);
    syncFs();
    const onVis = () => { if (document.visibilityState === "hidden") report("tab_hidden"); };
    const onBlur = () => report("window_blur");
    const onFs = () => { syncFs(); if (fsOk && !document.fullscreenElement) report("fullscreen_exit"); };
    const block = (type: VType) => (e: Event) => { e.preventDefault(); report(type); };
    const onCopy = block("copy_attempt"), onCut = block("cut_attempt"), onPaste = block("paste_attempt"), onCtx = block("context_menu");
    document.addEventListener("visibilitychange", onVis);
    window.addEventListener("blur", onBlur);
    document.addEventListener("fullscreenchange", onFs);
    document.addEventListener("copy", onCopy);
    document.addEventListener("cut", onCut);
    document.addEventListener("paste", onPaste);
    document.addEventListener("contextmenu", onCtx);
    return () => {
      document.removeEventListener("visibilitychange", onVis);
      window.removeEventListener("blur", onBlur);
      document.removeEventListener("fullscreenchange", onFs);
      document.removeEventListener("copy", onCopy);
      document.removeEventListener("cut", onCut);
      document.removeEventListener("paste", onPaste);
      document.removeEventListener("contextmenu", onCtx);
    };
  }, [active, proctored, report]);

  // webcam: reacquire after a page reload, detect loss, take periodic snapshots
  useEffect(() => {
    if (!active || !strict) return;
    let cancelled = false;
    let timer: ReturnType<typeof setInterval> | undefined;
    let first: ReturnType<typeof setTimeout> | undefined;
    const video = document.createElement("video");
    video.muted = true; video.playsInline = true;
    const canvas = document.createElement("canvas");
    canvas.width = 320; canvas.height = 240;
    const Detector = (window as unknown as { FaceDetector?: FaceDetectorCtor }).FaceDetector;
    const detector = Detector ? new Detector({ fastMode: true, maxDetectedFaces: 3 }) : null;

    const watch = (s: MediaStream) => {
      s.getVideoTracks().forEach((t) => { t.onended = () => { if (!cancelled) { setCameraOk(false); report("camera_lost"); } }; });
    };

    const snapshot = async () => {
      const s = streamRef.current;
      if (!s || !s.active || video.readyState < 2) return;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
      let faces: number | null = null;
      if (detector) {
        try { faces = (await detector.detect(canvas)).length; } catch { faces = null; }
      }
      if (faces === 0) { noFaceStreak.current += 1; if (noFaceStreak.current >= 2) { noFaceStreak.current = 0; report("no_face"); } }
      else if (faces !== null) { noFaceStreak.current = 0; if (faces > 1) report("multiple_faces"); }
      const blob: Blob | null = await new Promise((res) => canvas.toBlob(res, "image/jpeg", 0.6));
      if (!blob) return;
      const fd = new FormData();
      fd.append("image", blob, "snapshot.jpg");
      if (faces !== null) fd.append("faces", String(faces));
      try { await api(`/student/exams/${examId}/attempt/snapshots`, { method: "POST", body: fd }); } catch { /* a missed snapshot is not a violation */ }
    };

    (async () => {
      let s = streamRef.current;
      if (!s || !s.active) {
        try { s = await openCamera(); if (cancelled) { s.getTracks().forEach((t) => t.stop()); return; } setStream(s); }
        catch { setCameraOk(false); report("camera_lost"); return; }
      }
      setCameraOk(true);
      watch(s);
      video.srcObject = s;
      await video.play().catch(() => {});
      first = setTimeout(snapshot, 2000);
      timer = setInterval(snapshot, Math.max(10, snapshotInterval) * 1000);
    })();

    return () => { cancelled = true; if (timer) clearInterval(timer); if (first) clearTimeout(first); video.srcObject = null; };
    void stream; // re-run when the student re-enables a blocked camera
  }, [active, strict, examId, snapshotInterval, report, setStream, stream]);

  // stop the camera when the exam ends
  useEffect(() => { if (!active) { streamRef.current?.getTracks().forEach((t) => t.stop()); } }, [active]);

  const enterFullscreen = useCallback(async () => {
    try { await document.documentElement.requestFullscreen(); } catch { /* user can retry */ }
  }, []);

  const retryCamera = useCallback(async () => {
    try { const s = await openCamera(); setStream(s); setCameraOk(true); s.getVideoTracks().forEach((t) => { t.onended = () => { setCameraOk(false); report("camera_lost"); }; }); } catch { setCameraOk(false); }
  }, [report, setStream]);

  return { proctored, strict, inFullscreen, cameraOk, stream, setStream, enterFullscreen, retryCamera };
}
