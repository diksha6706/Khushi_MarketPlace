"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { useAuth } from "@/context/AuthContext";
import {
  ENQUIRY_STATUS_OPTIONS,
  getEnquiryStatusLabel,
  getEnquiryStatusStyle,
  getQuotationStatusStyle,
} from "@/lib/diamondConstants";
import { formatCurrencyAmount, formatLabel } from "@/lib/formatters";

export default function AdminEnquiriesOversightPage() {
  const router = useRouter();
  const { user, initializing, isAuthenticated, authFetch } = useAuth();

  const [statusFilter, setStatusFilter] = useState("");
  const [searchInput, setSearchInput] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [page, setPage] = useState(1);

  const [queueData, setQueueData] = useState({
    items: [],
    total: 0,
    total_pages: 1,
  });
  const [loadingList, setLoadingList] = useState(true);

  const [selectedId, setSelectedId] = useState(null);
  const [detail, setDetail] = useState(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [errorMessage, setErrorMessage] = useState("");

  useEffect(() => {
    if (!initializing && !isAuthenticated) {
      router.replace("/auth/login");
    }
  }, [initializing, isAuthenticated, router]);

  const loadDetail = useCallback(
    async (enquiryId) => {
      if (!enquiryId) {
        setDetail(null);
        return;
      }
      setLoadingDetail(true);
      try {
        const res = await authFetch(`/admin/enquiries/${enquiryId}`);
        setDetail(res);
      } catch (err) {
        setErrorMessage(err.message || "Unable to load enquiry detail.");
      } finally {
        setLoadingDetail(false);
      }
    },
    [authFetch]
  );

  const loadEnquiries = useCallback(async () => {
    if (!isAuthenticated || user?.role !== "admin") return;
    setLoadingList(true);
    setErrorMessage("");
    try {
      const params = new URLSearchParams();
      if (statusFilter) params.set("status", statusFilter);
      if (appliedQuery.trim()) params.set("q", appliedQuery.trim());
      params.set("page", String(page));
      params.set("page_size", "12");

      const data = await authFetch(`/admin/enquiries?${params.toString()}`);
      const items = data.items || [];
      setQueueData({
        items,
        total: data.total ?? 0,
        total_pages: Math.max(1, data.total_pages ?? 1),
      });

      const nextId = items[0]?.id || null;
      setSelectedId(nextId);
      if (nextId) {
        await loadDetail(nextId);
      } else {
        setDetail(null);
      }
    } catch (err) {
      setErrorMessage(err.message || "Unable to load enquiries queue.");
    } finally {
      setLoadingList(false);
    }
  }, [
    isAuthenticated,
    user?.role,
    statusFilter,
    appliedQuery,
    page,
    authFetch,
    loadDetail,
  ]);

  useEffect(() => {
    if (isAuthenticated && user?.role === "admin") {
      loadEnquiries();
    }
  }, [isAuthenticated, user?.role, loadEnquiries]);

  if (initializing || !isAuthenticated) {
    return (
      <div className="min-h-screen bg-khushi-ivory">
        <SiteHeader />
        <main className="mx-auto max-w-6xl px-6 py-24 text-center text-sm text-khushi-charcoal/70">
          Checking administrator session...
        </main>
        <SiteFooter />
      </div>
    );
  }

  if (user?.role !== "admin") {
    return (
      <div className="min-h-screen bg-khushi-ivory">
        <SiteHeader />
        <main className="mx-auto max-w-2xl px-6 py-20 text-center">
          <div className="border border-khushi-beige bg-khushi-white p-10">
            <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
              Restricted
            </p>
            <h1 className="mt-2 font-serif text-3xl text-khushi-charcoal">
              Admin Access Required
            </h1>
            <p className="mt-3 text-sm text-khushi-charcoal/75">
              Only KHUSHI platform administrators can inspect enquiry and
              quotation audit records.
            </p>
            <Link
              href="/"
              className="mt-6 inline-block border border-khushi-charcoal px-6 py-2.5 text-xs uppercase tracking-[0.18em] text-khushi-charcoal hover:bg-khushi-charcoal hover:text-white"
            >
              Return Home
            </Link>
          </div>
        </main>
        <SiteFooter />
      </div>
    );
  }

  const enquiry = detail?.enquiry || null;
  const quotations = detail?.quotations || [];
  const auditHistory = detail?.audit_history || [];

  return (
    <div className="flex min-h-screen flex-col bg-khushi-ivory">
      <SiteHeader />
      <main className="mx-auto w-full max-w-7xl flex-1 px-5 py-10 sm:px-8">
        <div className="space-y-6">
          <section className="flex flex-col justify-between gap-4 border border-khushi-beige bg-khushi-white p-8 lg:flex-row lg:items-center">
            <div>
              <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                Admin Governance
              </p>
              <h1 className="mt-1 font-serif text-3xl font-medium text-khushi-charcoal">
                Enquiries &amp; Quotations Oversight
              </h1>
              <p className="mt-2 text-sm text-khushi-charcoal/75">
                Read-only oversight of buyer enquiries, supplier quote versions,
                and immutable audit logs.
              </p>
              <div className="mt-4 flex flex-wrap gap-2">
                <Link
                  href="/admin/verifications"
                  className="border border-khushi-beige px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal transition hover:border-khushi-charcoal"
                >
                  Business &amp; Supplier KYC
                </Link>
                <Link
                  href="/admin/diamonds"
                  className="border border-khushi-beige px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal transition hover:border-khushi-charcoal"
                >
                  Diamond Moderation
                </Link>
                <span className="border border-khushi-charcoal bg-khushi-charcoal px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-white">
                  Enquiries &amp; Quotes
                </span>
              </div>
            </div>
            <p className="text-xs uppercase tracking-[0.14em] text-khushi-charcoal/70">
              {queueData.total} {queueData.total === 1 ? "enquiry" : "enquiries"}{" "}
              matching filter
            </p>
          </section>

          <section className="flex flex-col justify-between gap-4 border border-khushi-beige bg-khushi-white p-5 lg:flex-row lg:items-center">
            <div className="flex flex-wrap gap-2">
              {ENQUIRY_STATUS_OPTIONS.map((opt) => (
                <button
                  key={opt.value || "all"}
                  type="button"
                  onClick={() => {
                    setStatusFilter(opt.value);
                    setPage(1);
                  }}
                  className={`px-3.5 py-2 text-[11px] uppercase tracking-[0.14em] transition ${
                    statusFilter === opt.value
                      ? "bg-khushi-charcoal text-white"
                      : "border border-khushi-beige bg-khushi-ivory text-khushi-charcoal hover:border-khushi-charcoal"
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                setPage(1);
                setAppliedQuery(searchInput.trim());
              }}
              className="flex gap-2"
            >
              <input
                type="text"
                aria-label="Search admin enquiries"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder="Search code, SKU, supplier, or subject..."
                className="border border-khushi-beige bg-khushi-ivory px-3 py-2 text-xs text-khushi-charcoal sm:w-64"
              />
              <button
                type="submit"
                className="bg-khushi-charcoal px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-white"
              >
                Search
              </button>
            </form>
          </section>

          {errorMessage && (
            <div
              role="alert"
              className="border border-red-200 bg-red-50 px-5 py-3 text-sm text-red-700"
            >
              {errorMessage}
            </div>
          )}

          <div className="grid gap-6 lg:grid-cols-12">
            <section className="space-y-3 lg:col-span-5">
              {loadingList ? (
                <div className="border border-khushi-beige bg-khushi-white p-8 text-center text-sm text-khushi-charcoal/70">
                  Loading enquiries...
                </div>
              ) : queueData.items.length === 0 ? (
                <div className="border border-khushi-beige bg-khushi-white p-8 text-center">
                  <p className="font-serif text-xl text-khushi-charcoal">
                    No enquiries recorded
                  </p>
                </div>
              ) : (
                <>
                  {queueData.items.map((item) => {
                    const isSelected = selectedId === item.id;
                    return (
                      <button
                        key={item.id}
                        type="button"
                        onClick={() => {
                          setSelectedId(item.id);
                          loadDetail(item.id);
                        }}
                        className={`w-full border p-5 text-left transition ${
                          isSelected
                            ? "border-khushi-charcoal bg-khushi-white shadow-sm"
                            : "border-khushi-beige bg-khushi-white hover:border-khushi-gold"
                        }`}
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div>
                            <p className="text-[11px] uppercase tracking-[0.16em] text-khushi-gold">
                              {item.enquiry_code} · {item.diamond.sku}
                            </p>
                            <h2 className="mt-1 font-serif text-lg text-khushi-charcoal">
                              {item.subject}
                            </h2>
                          </div>
                          <span
                            className={`shrink-0 border px-2.5 py-0.5 text-[10px] uppercase tracking-[0.14em] ${getEnquiryStatusStyle(
                              item.status
                            )}`}
                          >
                            {getEnquiryStatusLabel(item.status)}
                          </span>
                        </div>
                        <p className="mt-2 text-xs text-khushi-charcoal/80">
                          {item.buyer_display_name} &rarr;{" "}
                          {item.supplier_display_name}
                        </p>
                      </button>
                    );
                  })}

                  <div className="flex items-center justify-between border border-khushi-beige bg-khushi-white px-4 py-3 text-xs text-khushi-charcoal/75">
                    <span>
                      Page {page} of {queueData.total_pages}
                    </span>
                    <div className="flex gap-2">
                      <button
                        type="button"
                        disabled={page <= 1}
                        onClick={() => setPage((p) => Math.max(1, p - 1))}
                        className="border border-khushi-beige px-3 py-1.5 uppercase tracking-[0.14em] text-khushi-charcoal disabled:opacity-40"
                      >
                        Prev
                      </button>
                      <button
                        type="button"
                        disabled={page >= queueData.total_pages}
                        onClick={() =>
                          setPage((p) => Math.min(queueData.total_pages, p + 1))
                        }
                        className="border border-khushi-beige px-3 py-1.5 uppercase tracking-[0.14em] text-khushi-charcoal disabled:opacity-40"
                      >
                        Next
                      </button>
                    </div>
                  </div>
                </>
              )}
            </section>

            <section className="lg:col-span-7">
              {loadingDetail ? (
                <div className="border border-khushi-beige bg-khushi-white p-10 text-center text-sm text-khushi-charcoal/70">
                  Loading oversight detail...
                </div>
              ) : !enquiry ? (
                <div className="border border-khushi-beige bg-khushi-white p-10 text-center">
                  <p className="font-serif text-xl text-khushi-charcoal">
                    Select an enquiry to inspect quotations and audit history
                  </p>
                </div>
              ) : (
                <div className="space-y-6 border border-khushi-beige bg-khushi-white p-7">
                  <div className="flex flex-wrap items-start justify-between gap-4 border-b border-khushi-beige pb-5">
                    <div>
                      <p className="text-[11px] uppercase tracking-[0.2em] text-khushi-gold">
                        {enquiry.enquiry_code} · {enquiry.diamond.sku}
                      </p>
                      <h2 className="mt-1 font-serif text-2xl text-khushi-charcoal">
                        {enquiry.subject}
                      </h2>
                      <p className="mt-1 text-xs text-khushi-charcoal/75">
                        Buyer: {enquiry.buyer_display_name} ({enquiry.buyer_kind}) ·
                        Supplier: {enquiry.supplier_display_name}
                      </p>
                    </div>
                    <span
                      className={`border px-3 py-1 text-[11px] uppercase tracking-[0.16em] ${getEnquiryStatusStyle(
                        enquiry.status
                      )}`}
                    >
                      {getEnquiryStatusLabel(enquiry.status)}
                    </span>
                  </div>

                  <p className="text-sm text-khushi-charcoal">
                    {enquiry.buyer_notes}
                  </p>

                  <div className="space-y-3 border-t border-khushi-beige pt-5">
                    <h3 className="font-serif text-lg text-khushi-charcoal">
                      Quotation Versions ({quotations.length})
                    </h3>
                    {quotations.length === 0 ? (
                      <p className="text-xs text-khushi-charcoal/70">
                        No quotations recorded yet.
                      </p>
                    ) : (
                      <div className="space-y-2.5">
                        {quotations.map((q) => (
                          <div
                            key={q.id}
                            className="border border-khushi-beige bg-khushi-ivory p-4 text-xs"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <span className="font-semibold text-khushi-charcoal">
                                v{q.version} ·{" "}
                                {formatCurrencyAmount(
                                  q.quoted_total_price,
                                  q.currency
                                )}
                              </span>
                              <span
                                className={`border px-2 py-0.5 text-[10px] uppercase tracking-wider ${getQuotationStatusStyle(
                                  q.status
                                )}`}
                              >
                                {formatLabel(q.status)}
                              </span>
                            </div>
                            <p className="mt-1 text-khushi-charcoal/75">
                              Valid Until:{" "}
                              {new Date(q.valid_until).toLocaleString()}
                            </p>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  <div className="space-y-3 border-t border-khushi-beige pt-5">
                    <h3 className="font-serif text-lg text-khushi-charcoal">
                      Audit History ({auditHistory.length})
                    </h3>
                    <div className="space-y-2.5">
                      {auditHistory.map((entry) => (
                        <div
                          key={entry.id}
                          className="border border-khushi-beige bg-khushi-ivory px-4 py-3 text-xs"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="font-semibold uppercase tracking-[0.12em] text-khushi-charcoal">
                              {formatLabel(entry.action)}
                            </span>
                            <span className="text-khushi-charcoal/70">
                              {new Date(entry.created_at).toLocaleString()}
                            </span>
                          </div>
                          <p className="mt-1 text-khushi-charcoal/75">
                            Actor:{" "}
                            {entry.actor_email ||
                              entry.actor_user_id ||
                              "System"}
                          </p>
                          {entry.details &&
                            Object.keys(entry.details).length > 0 && (
                              <p className="mt-1 text-khushi-charcoal">
                                {Object.entries(entry.details)
                                  .map(([k, v]) => `${k}: ${String(v)}`)
                                  .join(" · ")}
                              </p>
                            )}
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              )}
            </section>
          </div>
        </div>
      </main>
      <SiteFooter />
    </div>
  );
}
