"use client";

import { useEffect, useState } from "react";
import Badge from "@/components/Badge";
import { api } from "@/lib/api";
import type { ProctoringReport } from "@/lib/types";

const LABEL: Record<string, string> = {
  tab_hidden: "Left the tab", window_blur: "Window lost focus", fullscreen_exit: "Left fullscreen",
  camera_lost: "Camera off/blocked", no_face: "No face visible", multiple_faces: "Multiple faces",
  copy_attempt: "Tried to copy (blocked)", paste_attempt: "Tried to paste (blocked)", cut_attempt: "Tried to cut (blocked)", context_menu: "Right-click (blocked)",
};

export default function ProctoringModal({ examId, userId, onClose }: { examId: number; userId: number; onClose: () => void }) {
  const [rep, setRep] = useState<ProctoringReport | null>(null);
  const [error, setError] = useState("");
  const [big, setBig] = useState<number | null>(null);

  useEffect(() => { api<ProctoringReport>(`/admin/exams/${examId}/attempts/${userId}/proctoring`).then(setRep).catch((e) => setError(e.message)); }, [examId, userId]);

  async function removeImages() {
    if (!window.confirm("Permanently delete this student's camera photos?")) return;
    try { await api(`/admin/exams/${examId}/attempts/${userId}/snapshots`, { method: "DELETE" }); setRep(rep && { ...rep, snapshots: [] }); }
    catch (e) { setError((e as Error).message); }
  }

  return (
    <div className="fixed inset-0 z-20 flex items-center justify-center bg-black/40 p-4" onClick={onClose}>
      <div className="card max-h-[85vh] w-full max-w-3xl space-y-4 overflow-auto" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-start justify-between">
          <div>
            <h2 className="font-semibold">Proctoring report</h2>
            {rep && <p className="text-sm text-slate-500">{rep.student_name} ({rep.student_email}) · mode {rep.proctoring_mode} · {rep.violation_count} counted violation(s){rep.max_violations > 0 ? ` of ${rep.max_violations} allowed` : ""}</p>}
          </div>
          <button className="text-slate-500" onClick={onClose}>Close</button>
        </div>
        {error && <p role="alert" className="rounded bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
        {rep && (
          <>
            {rep.submit_reason === "violations" && <p className="rounded bg-red-50 px-3 py-2 text-sm text-red-800">This exam was submitted automatically because the violation limit was reached.</p>}
            <section>
              <h3 className="mb-1 text-sm font-medium">Events</h3>
              {rep.events.length === 0 ? <p className="text-sm text-slate-500">No events recorded.</p> : (
                <table className="w-full text-left text-sm"><tbody>
                  {rep.events.map((e) => (
                    <tr key={e.id} className="border-t border-slate-100">
                      <td className="py-1 pr-3 text-xs text-slate-500">{new Date(e.occurred_at).toLocaleTimeString()}</td>
                      <td className="py-1 pr-3">{LABEL[e.type] ?? e.type}</td>
                      <td className="py-1">{e.counted ? <Badge color="red">counted</Badge> : <Badge color="slate">logged</Badge>}</td>
                    </tr>
                  ))}
                </tbody></table>
              )}
            </section>
            {rep.proctoring_mode === "strict" && (
              <section>
                <div className="mb-1 flex items-center justify-between">
                  <h3 className="text-sm font-medium">Camera photos ({rep.snapshots.length}){rep.consent_at && <span className="ml-2 text-xs font-normal text-slate-500">consent given {new Date(rep.consent_at).toLocaleString()}</span>}</h3>
                  {rep.snapshots.length > 0 && <button className="btn-danger py-1" onClick={removeImages}>Delete photos</button>}
                </div>
                {rep.snapshots.length === 0 ? <p className="text-sm text-slate-500">No photos were received.</p> : (
                  <div className="grid grid-cols-3 gap-2 sm:grid-cols-4">
                    {rep.snapshots.map((s) => (
                      <button key={s.id} onClick={() => setBig(s.id)} className="text-left">
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        <img src={`/api/admin/proctoring/snapshots/${s.id}/image`} alt={`Snapshot at ${new Date(s.taken_at).toLocaleTimeString()}`} loading="lazy" className="w-full rounded border border-slate-200" />
                        <span className="block text-[11px] text-slate-500">{new Date(s.taken_at).toLocaleTimeString()}{s.faces !== null && ` · ${s.faces} face${s.faces === 1 ? "" : "s"}`}</span>
                      </button>
                    ))}
                  </div>
                )}
              </section>
            )}
          </>
        )}
        {big !== null && (
          <div className="fixed inset-0 z-30 flex items-center justify-center bg-black/70 p-4" onClick={(e) => { e.stopPropagation(); setBig(null); }}>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={`/api/admin/proctoring/snapshots/${big}/image`} alt="Snapshot enlarged" className="max-h-full max-w-full rounded" />
          </div>
        )}
      </div>
    </div>
  );
}
