"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "./api";
import type { Role, User } from "./types";

/** Loads the current user and redirects when unauthenticated or on the wrong role. */
export function useAuth(requiredRole?: Role, opts: { allowMustChange?: boolean } = {}) {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    api<User>("/auth/me")
      .then((u) => {
        if (cancelled) return;
        if (u.must_change_password && !opts.allowMustChange) return router.replace("/change-password");
        if (requiredRole && u.role !== requiredRole) {
          return router.replace(u.role === "admin" ? "/admin" : "/student");
        }
        setUser(u);
        setLoading(false);
      })
      .catch((e) => {
        if (cancelled) return;
        if (e instanceof ApiError && e.status === 401) router.replace("/login");
        else setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [router, requiredRole, opts.allowMustChange]);

  const logout = useCallback(async () => {
    await api("/auth/logout", { method: "POST" }).catch(() => {});
    router.replace("/login");
  }, [router]);

  return { user, loading, logout };
}
