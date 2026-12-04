"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { useAuth } from "@/context/AuthContext";
import { formatLabel } from "@/lib/formatters";

export default function NotificationsPage() {
  const router = useRouter();
  const { user, initializing, isAuthenticated, authFetch } = useAuth();

  const [unreadOnly, setUnreadOnly] = useState(false);
  const [page, setPage] = useState(1);
  const [data, setData] = useState({
    items: [],
    unread_count: 0,
    total: 0,
    total_pages: 1,
  });
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState("");
  const [errorMessage, setErrorMessage] = useState("");

  useEffect(() => {
    if (!initializing && !isAuthenticated) {
      router.push("/auth/login");
    }
  }, [initializing, isAuthenticated, router]);

  const loadNotifications = useCallback(async () => {
    if (!isAuthenticated) return;
    setLoading(true);
    setErrorMessage("");
    try {
      const params = new URLSearchParams();
      if (unreadOnly) params.set("unread_only", "true");
      params.set("page", String(page));
      params.set("page_size", "20");
      const res = await authFetch(`/notifications?${params.toString()}`);
      setData({
        items: res.items || [],
        unread_count: res.unread_count ?? 0,
        total: res.total ?? 0,
        total_pages: Math.max(1, res.total_pages ?? 1),
      });
    } catch (err) {
      setErrorMessage(err.message || "Unable to load notifications.");
    } finally {
      setLoading(false);
    }
  }, [authFetch, isAuthenticated, page, unreadOnly]);

  useEffect(() => {
    if (isAuthenticated) {
      loadNotifications();
    }
  }, [isAuthenticated, loadNotifications]);

  async function handleMarkRead(notificationId) {
    setBusyId(notificationId);
    setErrorMessage("");
    try {
      await authFetch(`/notifications/${notificationId}/read`, {
        method: "POST",
      });
      await loadNotifications();
    } catch (err) {
      setErrorMessage(err.message || "Failed to update notification.");
    } finally {
      setBusyId("");
    }
  }

  async function handleMarkAllRead() {
    setBusyId("all");
    setErrorMessage("");
    try {
      await authFetch("/notifications/read-all", { method: "POST" });
      await loadNotifications();
    } catch (err) {
      setErrorMessage(err.message || "Failed to mark all as read.");
    } finally {
      setBusyId("");
    }
  }

  if (initializing || !isAuthenticated) {
    return (
      <div className="flex min-h-screen flex-col bg-khushi-ivory">
        <SiteHeader />
        <main className="flex flex-1 items-center justify-center px-6 py-16 text-sm text-khushi-charcoal/70">
          Checking session...
        </main>
        <SiteFooter />
      </div>
    );
  }

  return (
    <div className="flex min-h-screen flex-col bg-khushi-ivory">
      <SiteHeader />
      <main className="mx-auto w-full max-w-5xl flex-1 px-5 py-10 sm:px-8">
        <div className="space-y-6">
          <section className="flex flex-col justify-between gap-4 border border-khushi-beige bg-khushi-white p-7 sm:flex-row sm:items-center">
            <div>
              <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                Activity Inbox
              </p>
              <h1 className="mt-1 font-serif text-3xl font-medium text-khushi-charcoal">
                Notifications ({data.unread_count} unread)
              </h1>
              <p className="mt-1 text-xs text-khushi-charcoal/75">
                Signed in as {user?.full_name || user?.email}
              </p>
            </div>

            <div className="flex flex-wrap gap-3">
              <button
                type="button"
                onClick={() => {
                  setUnreadOnly((v) => !v);
                  setPage(1);
                }}
                className={`border px-4 py-2 text-[11px] uppercase tracking-[0.16em] ${
                  unreadOnly
                    ? "border-khushi-charcoal bg-khushi-charcoal text-khushi-ivory"
                    : "border-khushi-beige bg-khushi-ivory text-khushi-charcoal"
                }`}
              >
                {unreadOnly ? "Showing Unread Only" : "Show Unread Only"}
              </button>
              <button
                type="button"
                disabled={busyId === "all" || data.unread_count === 0}
                onClick={handleMarkAllRead}
                className="border border-khushi-gold px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal hover:bg-khushi-ivory disabled:opacity-50"
              >
                {busyId === "all" ? "Updating..." : "Mark All Read"}
              </button>
              <Link
                href="/account"
                className="border border-khushi-beige px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal hover:border-khushi-charcoal"
              >
                Account
              </Link>
            </div>
          </section>

          {errorMessage && (
            <div
              role="alert"
              className="border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-900"
            >
              {errorMessage}
            </div>
          )}

          {loading ? (
            <div className="border border-khushi-beige bg-khushi-white p-10 text-center text-sm text-khushi-charcoal/70">
              Loading notifications...
            </div>
          ) : data.items.length === 0 ? (
            <div className="border border-khushi-beige bg-khushi-white p-10 text-center text-sm text-khushi-charcoal/70">
              No notifications found.
            </div>
          ) : (
            <div className="space-y-3">
              {data.items.map((item) => (
                <article
                  key={item.id}
                  className={`border p-5 transition ${
                    item.is_read
                      ? "border-khushi-beige bg-khushi-white"
                      : "border-khushi-gold bg-khushi-white shadow-sm"
                  }`}
                >
                  <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-start">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-[10px] uppercase tracking-[0.18em] text-khushi-gold">
                          {formatLabel(item.event_type)}
                        </span>
                        {!item.is_read && (
                          <span className="border border-khushi-gold bg-khushi-ivory px-2 py-0.5 text-[10px] uppercase tracking-[0.14em] text-khushi-charcoal">
                            Unread
                          </span>
                        )}
                      </div>
                      <h2 className="font-serif text-lg font-medium text-khushi-charcoal">
                        {item.title}
                      </h2>
                      <p className="text-sm text-khushi-charcoal/80">
                        {item.message}
                      </p>
                      <p className="text-[11px] text-khushi-charcoal/60">
                        {new Date(item.created_at).toLocaleString()}
                      </p>
                    </div>

                    <div className="flex shrink-0 flex-wrap gap-2">
                      {item.action_url && (
                        <Link
                          href={item.action_url}
                          className="border border-khushi-charcoal bg-khushi-charcoal px-3.5 py-2 text-[10px] uppercase tracking-[0.16em] text-khushi-ivory"
                        >
                          Open
                        </Link>
                      )}
                      {!item.is_read && (
                        <button
                          type="button"
                          disabled={busyId === item.id}
                          onClick={() => handleMarkRead(item.id)}
                          className="border border-khushi-gold px-3.5 py-2 text-[10px] uppercase tracking-[0.16em] text-khushi-charcoal hover:bg-khushi-ivory disabled:opacity-50"
                        >
                          Mark Read
                        </button>
                      )}
                    </div>
                  </div>
                </article>
              ))}
            </div>
          )}

          {data.total_pages > 1 && (
            <div className="flex items-center justify-between border border-khushi-beige bg-khushi-white px-5 py-3 text-xs">
              <span>
                Page {page} of {data.total_pages} ({data.total} total)
              </span>
              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={page <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  className="border border-khushi-beige px-3 py-1 disabled:opacity-40"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={page >= data.total_pages}
                  onClick={() => setPage((p) => p + 1)}
                  className="border border-khushi-beige px-3 py-1 disabled:opacity-40"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>
      </main>
      <SiteFooter />
    </div>
  );
}
