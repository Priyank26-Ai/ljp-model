"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { api } from "@/lib/api";
import type { User } from "@/lib/types";

export default function Home() {
  const router = useRouter();
  useEffect(() => {
    api<User>("/auth/me")
      .then((u) => router.replace(u.must_change_password ? "/change-password" : u.role === "admin" ? "/admin" : "/student"))
      .catch(() => router.replace("/login"));
  }, [router]);
  return <p className="p-8 text-sm text-slate-500">Loading…</p>;
}
