"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import Badge from "@/components/Badge";
import Shell from "@/components/Shell";
import { api, json } from "@/lib/api";
import type { Material } from "@/lib/types";
import { useAuth } from "@/lib/useAuth";
import { usePoll } from "@/lib/usePoll";

const STATUS_COLOR = { pending: "slate", processing: "amber", ready: "green", failed: "red" } as const;

function size(n: number) {
  return n > 1_000_000 ? `${(n / 1_000_000).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1000))} KB`;
}

export default function MaterialsPage() {
  const { user, loading, logout } = useAuth("admin");
  const [items, setItems] = useState<Material[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [title, setTitle] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [pasteTitle, setPasteTitle] = useState("");
  const [pasteText, setPasteText] = useState("");
  const [preview, setPreview] = useState<{ title: string; text: string } | null>(null);

  const load = useCallback(() => api<Material[]>("/admin/materials").then(setItems).catch((e) => setError(e.message)), []);
  useEffect(() => { if (user) load(); }, [user, load]);
  usePoll(load, items.some((m) => m.status === "pending" || m.status === "processing"));

  async function upload(e: FormEvent) {
    e.preventDefault();
    if (!file) return;
    setBusy(true); setError("");
    try {
      const fd = new FormData();
      fd.append("file", file);
      if (title.trim()) fd.append("title", title.trim());
      await api("/admin/materials", { method: "POST", body: fd });
      setFile(null); setTitle("");
      (document.getElementById("file-input") as HTMLInputElement | null)?.setAttribute("value", "");
      await load();
    } catch (err) { setError((err as Error).message); }
    setBusy(false);
  }

  async function addText(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try {
      await api("/admin/materials/text", { method: "POST", ...json({ title: pasteTitle, text: pasteText }) });
      setPasteTitle(""); setPasteText("");
      await load();
    } catch (err) { setError((err as Error).message); }
    setBusy(false);
  }

  async function act(fn: () => Promise<unknown>) {
    setError("");
    try { await fn(); await load(); } catch (err) { setError((err as Error).message); }
  }

  async function showPreview(m: Material) {
    try {
      const d = await api<{ preview: string }>(`/admin/materials/${m.id}`);
      setPreview({ title: m.title, text: d.preview });
    } catch (err) { setError((err as Error).message); }
  }

  if (loading || !user) return <p className="p-8 text-sm text-slate-500">Loading…</p>;
  return (
    <Shell user={user} onLogout={logout}>
      <h1 className="mb-1 text-xl font-semibold">Study materials</h1>
      <p className="mb-4 text-sm text-slate-500">Upload syllabus, notes or any study material. Exams are generated from the text in these files. Supported: PDF, DOCX, PPTX, TXT, MD, PNG, JPG, WEBP (max 20 MB).</p>
      {error && <p role="alert" className="mb-3 rounded bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}

      <div className="mb-6 grid gap-4 md:grid-cols-2">
        <form onSubmit={upload} className="card space-y-3">
          <h2 className="font-medium">Upload a file</h2>
          <input id="file-input" type="file" required accept=".pdf,.docx,.pptx,.txt,.md,.png,.jpg,.jpeg,.webp" onChange={(e) => setFile(e.target.files?.[0] ?? null)} className="block w-full text-sm" />
          <input className="input" placeholder="Title (optional, defaults to file name)" maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} />
          <button className="btn-primary" disabled={busy || !file}>{busy ? "Uploading…" : "Upload"}</button>
        </form>
        <form onSubmit={addText} className="card space-y-3">
          <h2 className="font-medium">Or paste text</h2>
          <input className="input" required placeholder="Title" maxLength={200} value={pasteTitle} onChange={(e) => setPasteTitle(e.target.value)} />
          <textarea className="input h-20" required minLength={50} placeholder="Paste syllabus or notes (at least 50 characters)" value={pasteText} onChange={(e) => setPasteText(e.target.value)} />
          <button className="btn-primary" disabled={busy}>Add text</button>
        </form>
      </div>

      <div className="card overflow-x-auto p-0">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-50 text-slate-600"><tr><th className="px-4 py-2">Title</th><th className="px-4 py-2">Type</th><th className="px-4 py-2">Size</th><th className="px-4 py-2">Status</th><th className="px-4 py-2" /></tr></thead>
          <tbody>
            {items.length === 0 && <tr><td colSpan={5} className="px-4 py-6 text-center text-slate-500">No materials yet</td></tr>}
            {items.map((m) => (
              <tr key={m.id} className="border-t border-slate-100 align-top">
                <td className="px-4 py-2"><div className="font-medium">{m.title}</div>{m.original_filename && <div className="text-xs text-slate-500">{m.original_filename}</div>}</td>
                <td className="px-4 py-2 uppercase text-slate-600">{m.kind ?? "text"}</td>
                <td className="px-4 py-2">{size(m.size_bytes)}{m.status === "ready" && <div className="text-xs text-slate-500">{m.char_count.toLocaleString()} chars</div>}</td>
                <td className="px-4 py-2"><Badge color={STATUS_COLOR[m.status]}>{m.status}</Badge>{m.error && <div className="mt-1 max-w-xs text-xs text-red-600">{m.error}</div>}</td>
                <td className="px-4 py-2"><div className="flex justify-end gap-2">
                  {m.status === "ready" && <button className="btn-secondary" onClick={() => showPreview(m)}>Preview</button>}
                  {m.status === "failed" && m.source_type === "file" && <button className="btn-secondary" onClick={() => act(() => api(`/admin/materials/${m.id}/reprocess`, { method: "POST" }))}>Retry</button>}
                  <button className="btn-danger" onClick={() => { if (window.confirm(`Delete "${m.title}"?`)) act(() => api(`/admin/materials/${m.id}`, { method: "DELETE" })); }}>Delete</button>
                </div></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {preview && (
        <div className="fixed inset-0 z-10 flex items-center justify-center bg-black/40 p-4" onClick={() => setPreview(null)}>
          <div className="card max-h-[80vh] w-full max-w-2xl overflow-auto" onClick={(e) => e.stopPropagation()}>
            <div className="mb-2 flex justify-between"><h2 className="font-medium">{preview.title}</h2><button className="text-slate-500" onClick={() => setPreview(null)}>Close</button></div>
            <p className="whitespace-pre-wrap text-sm text-slate-700">{preview.text}{preview.text.length >= 3000 && "…"}</p>
          </div>
        </div>
      )}
    </Shell>
  );
}
