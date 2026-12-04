"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { useAuth } from "@/context/AuthContext";
import { formatCurrencyAmount, formatLabel } from "@/lib/formatters";

export default function AdminDashboardPage() {
  const router = useRouter();
  const { user, initializing, isAuthenticated, authFetch } = useAuth();

  const [tab, setTab] = useState("overview");
  const [metrics, setMetrics] = useState(null);
  const [usersData, setUsersData] = useState({ items: [], total: 0 });
  const [roleFilter, setRoleFilter] = useState("");
  const [auditLogs, setAuditLogs] = useState({ items: [], total: 0 });
  const [emails, setEmails] = useState([]);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState("");
  const [errorMessage, setErrorMessage] = useState("");
  const [successMessage, setSuccessMessage] = useState("");

  useEffect(() => {
    if (!initializing && !isAuthenticated) {
      router.push("/auth/login");
    }
  }, [initializing, isAuthenticated, router]);

  const loadDashboard = useCallback(async () => {
    if (!isAuthenticated || user?.role !== "admin") {
      setLoading(false);
      return;
    }
    setLoading(true);
    setErrorMessage("");
    try {
      const userParams = new URLSearchParams({ page: "1", page_size: "20" });
      if (roleFilter) userParams.set("role", roleFilter);
      const [mRes, uRes, aRes, eRes] = await Promise.all([
        authFetch("/admin/metrics"),
        authFetch(`/admin/users?${userParams.toString()}`),
        authFetch("/admin/audit-logs?page=1&page_size=20"),
        authFetch("/admin/notifications/emails?limit=50"),
      ]);
      setMetrics(mRes);
      setUsersData({ items: uRes?.items || [], total: uRes?.total ?? 0 });
      setAuditLogs({ items: aRes?.items || [], total: aRes?.total ?? 0 });
      setEmails(Array.isArray(eRes) ? eRes : eRes?.items || []);
    } catch (err) {
      setErrorMessage(err.message || "Unable to load admin governance dashboard.");
    } finally {
      setLoading(false);
    }
  }, [authFetch, isAuthenticated, roleFilter, user?.role]);

  useEffect(() => {
    if (isAuthenticated) {
      loadDashboard();
    }
  }, [isAuthenticated, loadDashboard]);

  async function handleUserStatus(userId, nextStatus) {
    setBusyId(userId);
    setErrorMessage("");
    setSuccessMessage("");
    try {
      await authFetch(`/admin/users/${encodeURIComponent(userId)}/status`, {
        method: "PATCH",
        body: { status: nextStatus },
      });
      setSuccessMessage(`User status updated to ${nextStatus}.`);
      await loadDashboard();
    } catch (err) {
      setErrorMessage(err.message || "Unable to update user status.");
    } finally {
      setBusyId("");
    }
  }

  async function handleRetryFailedEmails() {
    setBusyId("retry_emails");
    setErrorMessage("");
    setSuccessMessage("");
    try {
      const res = await authFetch("/admin/notifications/emails/retry-failed", {
        method: "POST",
      });
      setSuccessMessage(`Retried failed emails: ${res?.retried ?? 0}.`);
      await loadDashboard();
    } catch (err) {
      setErrorMessage(err.message || "Unable to retry failed emails.");
    } finally {
      setBusyId("");
    }
  }

  if (initializing || !isAuthenticated || (loading && !metrics && user?.role === "admin")) {
    return (
      <div className="flex min-h-screen flex-col bg-khushi-ivory">
        <SiteHeader />
        <main className="flex flex-1 items-center justify-center px-6 py-16 text-sm text-khushi-charcoal/70">
          Loading admin governance console...
        </main>
        <SiteFooter />
      </div>
    );
  }

  if (user?.role !== "admin") {
    return (
      <div className="flex min-h-screen flex-col bg-khushi-ivory">
        <SiteHeader />
        <main className="mx-auto max-w-2xl flex-1 px-6 py-16 text-center">
          <div className="border border-khushi-beige bg-khushi-white p-10">
            <h1 className="font-serif text-3xl text-khushi-charcoal">
              Administrator Access Required
            </h1>
            <Link
              href="/account"
              className="mt-6 inline-block border border-khushi-charcoal bg-khushi-charcoal px-5 py-2 text-xs uppercase tracking-[0.16em] text-khushi-ivory"
            >
              Return to Account
            </Link>
          </div>
        </main>
        <SiteFooter />
      </div>
    );
  }

  return (
    <div className="flex min-h-screen flex-col bg-khushi-ivory">
      <SiteHeader />
      <main className="mx-auto w-full max-w-7xl flex-1 px-5 py-10 sm:px-8">
        <div className="space-y-6">
          <section className="flex flex-col justify-between gap-4 border border-khushi-beige bg-khushi-white p-7 lg:flex-row lg:items-center">
            <div>
              <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                Marketplace Control Tower
              </p>
              <h1 className="mt-1 font-serif text-3xl font-medium text-khushi-charcoal">
                KHUSHI Admin Governance Hub
              </h1>
              <p className="mt-1 text-xs text-khushi-charcoal/75">
                Live operational metrics, KYC/B2B approvals, user lifecycle,
                orders, financial ledger reconciliation, and immutable audit
                inspection.
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              <Link
                href="/admin/verifications"
                className="border border-khushi-gold px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal"
              >
                Verifications
              </Link>
              <Link
                href="/admin/diamonds"
                className="border border-khushi-gold px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal"
              >
                Diamond Moderation
              </Link>
              <Link
                href="/admin/orders"
                className="border border-khushi-gold px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal"
              >
                Orders &amp; Refunds
              </Link>
              <Link
                href="/admin/finance"
                className="border border-khushi-charcoal bg-khushi-charcoal px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-ivory"
              >
                Ledger &amp; Settlements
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

          {successMessage && (
            <div className="border border-emerald-300 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">
              {successMessage}
            </div>
          )}

          {metrics && (
            <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              {[
                {
                  label: "Captured GMV (INR)",
                  value: formatCurrencyAmount(metrics.total_captured_gmv_inr, "INR"),
                },
                {
                  label: "Recognized Commission (INR)",
                  value: formatCurrencyAmount(
                    metrics.total_commission_recognized_inr,
                    "INR"
                  ),
                },
                {
                  label: "Total Orders / Confirmed",
                  value: `${metrics.orders_total} / ${metrics.confirmed_or_fulfilled_orders}`,
                },
                {
                  label: "Pending Refunds / Settlements",
                  value: `${metrics.pending_refunds_or_anomalies} / ${metrics.pending_settlements_count}`,
                },
                {
                  label: "Approved Suppliers (Pending)",
                  value: `${metrics.approved_suppliers} (${metrics.pending_suppliers})`,
                },
                {
                  label: "Approved B2B Buyers (Pending)",
                  value: `${metrics.approved_b2b_buyers} (${metrics.pending_b2b_buyers})`,
                },
                {
                  label: "Published Diamonds (Pending)",
                  value: `${metrics.published_diamonds} (${metrics.pending_diamond_reviews})`,
                },
                {
                  label: "Users / Enquiries",
                  value: `${metrics.users_total} / ${metrics.enquiries_total}`,
                },
              ].map((card) => (
                <div
                  key={card.label}
                  className="border border-khushi-beige bg-khushi-white p-5"
                >
                  <p className="text-[10px] uppercase tracking-[0.16em] text-khushi-gold">
                    {card.label}
                  </p>
                  <p className="mt-2 font-serif text-2xl font-medium text-khushi-charcoal">
                    {card.value}
                  </p>
                </div>
              ))}
            </section>
          )}

          <div className="flex flex-wrap gap-2 border border-khushi-beige bg-khushi-white p-4">
            {[
              { id: "overview", label: `Users & B2B Customers (${usersData.total})` },
              { id: "audit", label: `Audit Logs (${auditLogs.total})` },
              { id: "emails", label: `Email Delivery Audit (${emails.length})` },
            ].map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setTab(t.id)}
                className={`px-4 py-2 text-[11px] uppercase tracking-[0.16em] ${
                  tab === t.id
                    ? "bg-khushi-charcoal text-khushi-ivory"
                    : "border border-khushi-beige bg-khushi-ivory text-khushi-charcoal"
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>

          {tab === "overview" && (
            <section className="space-y-4 border border-khushi-beige bg-khushi-white p-6">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h2 className="font-serif text-2xl font-medium text-khushi-charcoal">
                  Users &amp; Customer Accounts
                </h2>
                <div className="flex flex-wrap gap-2">
                  {["", "customer", "supplier", "admin"].map((r) => (
                    <button
                      key={r || "all"}
                      type="button"
                      onClick={() => setRoleFilter(r)}
                      className={`border px-3 py-1 text-[11px] uppercase tracking-wider ${
                        roleFilter === r
                          ? "border-khushi-charcoal bg-khushi-charcoal text-white"
                          : "border-khushi-beige bg-khushi-ivory"
                      }`}
                    >
                      {r || "All Roles"}
                    </button>
                  ))}
                </div>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-khushi-beige text-[10px] uppercase tracking-wider text-khushi-charcoal/65">
                      <th className="py-2 pr-4">User</th>
                      <th className="py-2 pr-4">Role</th>
                      <th className="py-2 pr-4">Status</th>
                      <th className="py-2 pr-4">Joined</th>
                      <th className="py-2 text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {usersData.items.map((u) => (
                      <tr key={u.id} className="border-b border-khushi-beige/60">
                        <td className="py-2.5 pr-4">
                          <p className="font-medium text-khushi-charcoal">
                            {u.full_name}
                          </p>
                          <p className="text-[11px] text-khushi-charcoal/70">
                            {u.email}
                          </p>
                        </td>
                        <td className="py-2.5 pr-4 uppercase tracking-wider">
                          {u.role}
                        </td>
                        <td className="py-2.5 pr-4 uppercase tracking-wider">
                          {u.status}
                        </td>
                        <td className="py-2.5 pr-4">
                          {new Date(u.created_at).toLocaleDateString()}
                        </td>
                        <td className="py-2.5 text-right">
                          {u.role !== "admin" && (
                            <button
                              type="button"
                              disabled={busyId === u.id}
                              onClick={() =>
                                handleUserStatus(
                                  u.id,
                                  u.status === "active" ? "suspended" : "active"
                                )
                              }
                              className="border border-khushi-beige px-3 py-1 text-[10px] uppercase tracking-wider hover:border-khushi-charcoal disabled:opacity-50"
                            >
                              {u.status === "active" ? "Suspend" : "Activate"}
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {tab === "audit" && (
            <section className="space-y-3 border border-khushi-beige bg-khushi-white p-6">
              <h2 className="font-serif text-2xl font-medium text-khushi-charcoal">
                Platform Audit Log Trail
              </h2>
              <div className="space-y-2 text-xs">
                {auditLogs.items.map((log) => (
                  <div
                    key={log.id}
                    className="border border-khushi-beige bg-khushi-ivory/50 p-3"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-semibold text-khushi-charcoal">
                        {log.action} · {log.entity_type}
                      </span>
                      <span className="text-[11px] text-khushi-charcoal/65">
                        {new Date(log.created_at).toLocaleString()}
                      </span>
                    </div>
                    <p className="mt-1 font-mono text-[11px] text-khushi-charcoal/75">
                      Entity: {log.entity_id}
                    </p>
                  </div>
                ))}
              </div>
            </section>
          )}

          {tab === "emails" && (
            <section className="space-y-4 border border-khushi-beige bg-khushi-white p-6">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h2 className="font-serif text-2xl font-medium text-khushi-charcoal">
                  Email Delivery Audit Log
                </h2>
                <button
                  type="button"
                  disabled={busyId === "retry_emails"}
                  onClick={handleRetryFailedEmails}
                  className="border border-khushi-charcoal bg-khushi-charcoal px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-ivory disabled:opacity-50"
                >
                  Retry Failed Emails
                </button>
              </div>
              <div className="space-y-2 text-xs">
                {emails.length === 0 ? (
                  <p className="text-khushi-charcoal/70">
                    No outbound email audit records yet.
                  </p>
                ) : (
                  emails.map((em) => (
                    <div
                      key={em.id}
                      className="border border-khushi-beige bg-khushi-ivory/50 p-3"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold">
                          {em.recipient_email} · {em.subject}
                        </span>
                        <span className="uppercase tracking-wider text-khushi-gold">
                          {formatLabel(em.status)} ({em.provider})
                        </span>
                      </div>
                      {em.error_message && (
                        <p className="mt-1 text-[11px] text-red-800">
                          {em.error_message}
                        </p>
                      )}
                    </div>
                  ))
                )}
              </div>
            </section>
          )}
        </div>
      </main>
      <SiteFooter />
    </div>
  );
}
