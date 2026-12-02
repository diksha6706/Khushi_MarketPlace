"use client";

import { useEffect, useState } from "react";
import { fetchApiHealth } from "@/lib/apiClient";

export default function SystemHealthBadge() {
  const [state, setState] = useState({ loading: true, data: null, error: false });

  useEffect(() => {
    let active = true;

    fetchApiHealth()
      .then((data) => {
        if (active) {
          setState({ loading: false, data, error: !data.ok });
        }
      })
      .catch(() => {
        if (active) {
          setState({ loading: false, data: null, error: true });
        }
      });

    return () => {
      active = false;
    };
  }, []);

  if (state.loading) {
    return (
      <span className="inline-flex items-center gap-2 border border-khushi-beige bg-khushi-white px-3 py-1 text-xs tracking-wide text-khushi-charcoal/70">
        <span className="h-2 w-2 rounded-full bg-khushi-gold/60" />
        Checking API &amp; PostgreSQL...
      </span>
    );
  }

  if (state.error || !state.data?.ok) {
    return (
      <span className="inline-flex items-center gap-2 border border-khushi-beige bg-khushi-white px-3 py-1 text-xs tracking-wide text-khushi-charcoal/80">
        <span className="h-2 w-2 rounded-full bg-red-700" />
        Backend Offline ({state.data?.database || "unreachable"})
      </span>
    );
  }

  return (
    <span className="inline-flex items-center gap-2 border border-khushi-beige bg-khushi-white px-3 py-1 text-xs tracking-wide text-khushi-charcoal">
      <span className="h-2 w-2 rounded-full bg-emerald-700" />
      API Healthy · PostgreSQL {state.data.database} · {state.data.default_currency}
    </span>
  );
}
