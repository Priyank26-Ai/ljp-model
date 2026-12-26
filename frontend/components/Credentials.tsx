"use client";

export interface Credential { email: string; full_name: string; temp_password: string }

export default function Credentials({ items, onClose }: { items: Credential[]; onClose: () => void }) {
  function download() {
    const esc = (s: string) => `"${s.replace(/"/g, '""')}"`;
    const csv = "email,full_name,temp_password\n" + items.map((c) => [c.email, c.full_name, c.temp_password].map(esc).join(",")).join("\n");
    const url = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = "student-credentials.csv";
    a.click();
    URL.revokeObjectURL(url);
  }
  return (
    <div className="card mb-4 border-amber-300 bg-amber-50">
      <div className="mb-2 flex items-center justify-between">
        <p className="text-sm font-medium text-amber-900">Temporary passwords are shown only once. Save them now; students must change them at first login.</p>
        <div className="flex gap-2">
          <button className="btn-secondary" onClick={download}>Download CSV</button>
          <button className="btn-secondary" onClick={onClose}>Dismiss</button>
        </div>
      </div>
      <div className="max-h-48 overflow-auto rounded border border-amber-200 bg-white">
        <table className="w-full text-left text-xs">
          <tbody>
            {items.map((c) => (
              <tr key={c.email} className="border-b border-slate-100 last:border-0">
                <td className="px-3 py-1">{c.full_name}</td><td className="px-3 py-1">{c.email}</td>
                <td className="px-3 py-1 font-mono">{c.temp_password}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
