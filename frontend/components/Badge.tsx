const COLORS: Record<string, string> = {
  green: "bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20",
  amber: "bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-600/20",
  red: "bg-red-50 text-red-700 ring-1 ring-inset ring-red-600/20",
  slate: "bg-slate-100 text-slate-700 ring-1 ring-inset ring-slate-500/20",
  indigo: "bg-blue-50 text-blue-700 ring-1 ring-inset ring-blue-600/20",
};

export default function Badge({ color = "slate", children }: { color?: keyof typeof COLORS | string; children: React.ReactNode }) {
  return (
    <span className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ${COLORS[color] ?? COLORS.slate}`}>
      {children}
    </span>
  );
}
