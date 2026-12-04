"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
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

function BuyerEnquiriesWorkspace() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const requestedEnquiryId = searchParams.get("enquiryId");

  const { user, initializing, isAuthenticated, authFetch } = useAuth();

  const [b2bBusinesses, setB2bBusinesses] = useState([]);
  const [businessFilter, setBusinessFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [page, setPage] = useState(1);

  const [listData, setListData] = useState({
    items: [],
    total: 0,
    total_pages: 1,
  });
  const [loadingList, setLoadingList] = useState(true);

  const [selectedId, setSelectedId] = useState(requestedEnquiryId || null);
  const [detail, setDetail] = useState(null);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const [responseNotes, setResponseNotes] = useState("");
  const [closeReason, setCloseReason] = useState("");
  const [busyAction, setBusyAction] = useState(false);
  const [errorMessage, setErrorMessage] = useState("");
  const [successMessage, setSuccessMessage] = useState("");

  useEffect(() => {
    if (!initializing && !isAuthenticated) {
      router.replace("/auth/login");
    }
  }, [initializing, isAuthenticated, router]);

  useEffect(() => {
    if (isAuthenticated && user?.role === "customer") {
      authFetch("/businesses")
        .then((list) => {
          if (Array.isArray(list)) {
            setB2bBusinesses(
              list.filter(
                (b) =>
                  b.account_type === "b2b_buyer" &&
                  b.onboarding_status === "approved" &&
                  b.is_active
              )
            );
          }
        })
        .catch(() => setB2bBusinesses([]));
    }
  }, [isAuthenticated, user?.role, authFetch]);

  const loadDetail = useCallback(
    async (enquiryId) => {
      if (!enquiryId) {
        setDetail(null);
        return;
      }
      setLoadingDetail(true);
      try {
        const res = await authFetch(`/enquiries/${enquiryId}`);
        setDetail(res);
        setResponseNotes("");
        setCloseReason("");
      } catch (err) {
        setErrorMessage(err.message || "Unable to load enquiry details.");
      } finally {
        setLoadingDetail(false);
      }
    },
    [authFetch]
  );

  const loadEnquiries = useCallback(
    async (preferredId = null) => {
      if (!isAuthenticated || user?.role !== "customer") return;
      setLoadingList(true);
      setErrorMessage("");
      try {
        const params = new URLSearchParams();
        if (statusFilter) params.set("status", statusFilter);
        if (businessFilter) params.set("buyer_business_id", businessFilter);
        params.set("page", String(page));
        params.set("page_size", "12");

        const data = await authFetch(`/enquiries?${params.toString()}`);
        const items = data.items || [];
        setListData({
          items,
          total: data.total ?? 0,
          total_pages: Math.max(1, data.total_pages ?? 1),
        });

        const nextId =
          preferredId && items.some((item) => item.id === preferredId)
            ? preferredId
            : requestedEnquiryId &&
                items.some((item) => item.id === requestedEnquiryId)
              ? requestedEnquiryId
              : items[0]?.id || null;

        setSelectedId(nextId);
        if (nextId) {
          await loadDetail(nextId);
        } else {
          setDetail(null);
        }
      } catch (err) {
        setErrorMessage(err.message || "Unable to load your enquiries.");
      } finally {
        setLoadingList(false);
      }
    },
    [
      isAuthenticated,
      user?.role,
      statusFilter,
      businessFilter,
      page,
      requestedEnquiryId,
      authFetch,
      loadDetail,
    ]
  );

  useEffect(() => {
    if (isAuthenticated && user?.role === "customer") {
      loadEnquiries();
    }
  }, [isAuthenticated, user?.role, loadEnquiries]);

  async function handleRespond(decision) {
    if (!detail?.enquiry) return;
    setErrorMessage("");
    setSuccessMessage("");
    setBusyAction(true);
    try {
      const updated = await authFetch(
        `/enquiries/${detail.enquiry.id}/respond`,
        {
          method: "POST",
          body: {
            decision,
            response_notes: responseNotes.trim() || null,
          },
        }
      );
      setDetail(updated);
      setResponseNotes("");
      setSuccessMessage(
        decision === "accepted"
          ? `Quotation accepted for ${updated.enquiry.enquiry_code}. Pricing agreement recorded (inventory is not reserved).`
          : `Quotation declined for ${updated.enquiry.enquiry_code}.`
      );
      await loadEnquiries(updated.enquiry.id);
    } catch (err) {
      setErrorMessage(err.message || "Unable to submit quotation response.");
    } finally {
      setBusyAction(false);
    }
  }

  async function handleCloseEnquiry(event) {
    event.preventDefault();
    if (!detail?.enquiry) return;
    setErrorMessage("");
    setSuccessMessage("");

    if (closeReason.trim().length < 5) {
      setErrorMessage(
        "Please enter a closure reason of at least 5 characters."
      );
      return;
    }

    setBusyAction(true);
    try {
      const updated = await authFetch(
        `/enquiries/${detail.enquiry.id}/close`,
        {
          method: "POST",
          body: { reason: closeReason.trim() },
        }
      );
      setDetail(updated);
      setCloseReason("");
      setSuccessMessage(`Enquiry ${updated.enquiry.enquiry_code} has been closed.`);
      await loadEnquiries(updated.enquiry.id);
    } catch (err) {
      setErrorMessage(err.message || "Unable to close enquiry.");
    } finally {
      setBusyAction(false);
    }
  }

  if (initializing || !isAuthenticated) {
    return (
      <div className="min-h-screen bg-khushi-ivory">
        <SiteHeader />
        <main className="mx-auto max-w-6xl px-6 py-24 text-center text-sm text-khushi-charcoal/70">
          Checking buyer session...
        </main>
        <SiteFooter />
      </div>
    );
  }

  if (user?.role !== "customer") {
    return (
      <div className="min-h-screen bg-khushi-ivory">
        <SiteHeader />
        <main className="mx-auto max-w-2xl px-6 py-20 text-center">
          <div className="border border-khushi-beige bg-khushi-white p-10">
            <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
              Buyer Accounts Only
            </p>
            <h1 className="mt-2 font-serif text-3xl text-khushi-charcoal">
              Buyer Account Required
            </h1>
            <p className="mt-3 text-sm text-khushi-charcoal/75">
              Personal and B2B diamond enquiries can only be managed by customer
              accounts.
            </p>
            <Link
              href="/account"
              className="mt-6 inline-block border border-khushi-charcoal px-6 py-2.5 text-xs uppercase tracking-[0.18em] text-khushi-charcoal hover:bg-khushi-charcoal hover:text-white"
            >
              Return to Account
            </Link>
          </div>
        </main>
        <SiteFooter />
      </div>
    );
  }

  const enquiry = detail?.enquiry || null;
  const quotations = detail?.quotations || [];
  const activeQuote = enquiry?.active_quotation || null;
  const acceptedQuote =
    quotations.find((q) => q.status === "accepted") || activeQuote;
  const isTerminal =
    enquiry?.status === "accepted" || enquiry?.status === "closed";

  return (
    <div className="flex min-h-screen flex-col bg-khushi-ivory">
      <SiteHeader />
      <main className="mx-auto w-full max-w-7xl flex-1 px-5 py-10 sm:px-8">
        <div className="space-y-6">
          <section className="flex flex-col justify-between gap-4 border border-khushi-beige bg-khushi-white p-7 lg:flex-row lg:items-center">
            <div>
              <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                Buyer Sourcing Desk
              </p>
              <h1 className="mt-1 font-serif text-3xl font-medium text-khushi-charcoal">
                My Enquiries &amp; Quotations
              </h1>
              <p className="mt-2 text-sm text-khushi-charcoal/75">
                Track active stone enquiries, compare supplier quotations, and
                record acceptance or closure decisions.
              </p>
            </div>

            <div className="flex flex-wrap gap-3">
              <Link
                href="/diamonds"
                className="border border-khushi-charcoal bg-khushi-charcoal px-5 py-2.5 text-[11px] uppercase tracking-[0.16em] text-khushi-ivory"
              >
                Explore Diamonds
              </Link>
              <Link
                href="/account"
                className="border border-khushi-gold px-5 py-2.5 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal hover:bg-khushi-ivory"
              >
                Account Overview
              </Link>
            </div>
          </section>

          {/* Filters */}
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

            {b2bBusinesses.length > 0 && (
              <div className="flex items-center gap-2">
                <label
                  htmlFor="buyer-scope-filter"
                  className="text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/70"
                >
                  Account Scope
                </label>
                <select
                  id="buyer-scope-filter"
                  value={businessFilter}
                  onChange={(e) => {
                    setBusinessFilter(e.target.value);
                    setPage(1);
                  }}
                  className="border border-khushi-beige bg-khushi-ivory px-3 py-2 text-xs text-khushi-charcoal"
                >
                  <option value="">All Accessible Accounts</option>
                  {b2bBusinesses.map((b) => (
                    <option key={b.id} value={b.id}>
                      {b.trade_name || b.legal_name}
                    </option>
                  ))}
                </select>
              </div>
            )}
          </section>

          {errorMessage && (
            <div
              role="alert"
              className="border border-red-200 bg-red-50 px-5 py-3 text-sm text-red-700"
            >
              {errorMessage}
            </div>
          )}

          {successMessage && (
            <div
              role="status"
              className="border border-emerald-200 bg-emerald-50 px-5 py-3 text-sm text-emerald-800"
            >
              {successMessage}
            </div>
          )}

          <div className="grid gap-6 lg:grid-cols-12">
            {/* Queue List */}
            <section className="space-y-3 lg:col-span-5">
              {loadingList ? (
                <div className="border border-khushi-beige bg-khushi-white p-8 text-center text-sm text-khushi-charcoal/70">
                  Loading enquiries...
                </div>
              ) : listData.items.length === 0 ? (
                <div className="border border-khushi-beige bg-khushi-white p-8 text-center">
                  <p className="font-serif text-xl text-khushi-charcoal">
                    No enquiries found
                  </p>
                  <p className="mt-2 text-sm text-khushi-charcoal/75">
                    Open any published stone in the catalogue to request a
                    quotation or inspection.
                  </p>
                  <Link
                    href="/diamonds"
                    className="mt-5 inline-block border border-khushi-charcoal px-5 py-2 text-xs uppercase tracking-[0.16em] text-khushi-charcoal"
                  >
                    Browse Catalogue
                  </Link>
                </div>
              ) : (
                <>
                  {listData.items.map((item) => {
                    const isSelected = selectedId === item.id;
                    return (
                      <button
                        key={item.id}
                        type="button"
                        onClick={() => {
                          setErrorMessage("");
                          setSuccessMessage("");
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
                          {item.diamond.title} · Qty {item.requested_quantity}
                        </p>
                        <div className="mt-2 flex flex-wrap justify-between gap-2 text-[11px] text-khushi-charcoal/70">
                          <span>Supplier: {item.supplier_display_name}</span>
                          {item.active_quotation && (
                            <span className="font-medium text-khushi-charcoal">
                              Quoted:{" "}
                              {formatCurrencyAmount(
                                item.active_quotation.quoted_total_price,
                                item.active_quotation.currency
                              )}
                            </span>
                          )}
                        </div>
                      </button>
                    );
                  })}

                  <div className="flex items-center justify-between border border-khushi-beige bg-khushi-white px-4 py-3 text-xs text-khushi-charcoal/75">
                    <span>
                      Page {page} of {listData.total_pages}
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
                        disabled={page >= listData.total_pages}
                        onClick={() =>
                          setPage((p) => Math.min(listData.total_pages, p + 1))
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

            {/* Detail Panel */}
            <section className="lg:col-span-7">
              {loadingDetail ? (
                <div className="border border-khushi-beige bg-khushi-white p-10 text-center text-sm text-khushi-charcoal/70">
                  Loading enquiry dossier...
                </div>
              ) : !enquiry ? (
                <div className="border border-khushi-beige bg-khushi-white p-10 text-center">
                  <p className="font-serif text-xl text-khushi-charcoal">
                    Select an enquiry to view details
                  </p>
                </div>
              ) : (
                <div className="space-y-6 border border-khushi-beige bg-khushi-white p-7">
                  <div className="flex flex-wrap items-start justify-between gap-4 border-b border-khushi-beige pb-5">
                    <div>
                      <p className="text-[11px] uppercase tracking-[0.2em] text-khushi-gold">
                        {enquiry.enquiry_code} · {formatLabel(enquiry.enquiry_type)}
                      </p>
                      <h2 className="mt-1 font-serif text-2xl text-khushi-charcoal">
                        {enquiry.subject}
                      </h2>
                      <p className="mt-1 text-xs text-khushi-charcoal/75">
                        Buyer Account:{" "}
                        <span className="font-medium text-khushi-charcoal">
                          {enquiry.buyer_display_name}
                        </span>{" "}
                        ({enquiry.buyer_kind === "b2b_buyer" ? "B2B Buyer" : "Collector"}) ·
                        Supplier:{" "}
                        <span className="font-medium text-khushi-charcoal">
                          {enquiry.supplier_display_name}
                        </span>
                        {enquiry.supplier_origin_hub
                          ? ` (${enquiry.supplier_origin_hub})`
                          : ""}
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

                  {/* Diamond Reference */}
                  <div className="flex flex-wrap items-center justify-between gap-4 border border-khushi-beige bg-khushi-ivory p-4 text-xs">
                    <div>
                      <p className="text-[10px] uppercase tracking-wider text-khushi-gold">
                        {enquiry.diamond.sku} · {formatLabel(enquiry.diamond.origin_type)}
                      </p>
                      <p className="mt-0.5 font-serif text-lg text-khushi-charcoal">
                        {enquiry.diamond.title}
                      </p>
                      <p className="mt-0.5 text-khushi-charcoal/75">
                        {enquiry.diamond.carat} ct · {enquiry.diamond.color} /{" "}
                        {enquiry.diamond.clarity} · Listed:{" "}
                        {formatCurrencyAmount(
                          enquiry.diamond.total_price,
                          enquiry.diamond.currency
                        )}
                      </p>
                    </div>
                    <Link
                      href={`/diamonds/${enquiry.diamond.id}`}
                      className="border border-khushi-charcoal px-3.5 py-2 text-[10px] uppercase tracking-[0.16em] text-khushi-charcoal hover:bg-khushi-charcoal hover:text-khushi-ivory"
                    >
                      View Diamond
                    </Link>
                  </div>

                  <div className="grid gap-4 border-b border-khushi-beige pb-5 text-sm sm:grid-cols-3">
                    <div>
                      <p className="text-[10px] uppercase tracking-wider text-khushi-charcoal/60">
                        Requested Quantity
                      </p>
                      <p className="mt-1 font-medium text-khushi-charcoal">
                        {enquiry.requested_quantity} unit(s)
                      </p>
                    </div>
                    <div>
                      <p className="text-[10px] uppercase tracking-wider text-khushi-charcoal/60">
                        Target Price / Carat
                      </p>
                      <p className="mt-1 font-medium text-khushi-charcoal">
                        {enquiry.target_price_per_carat
                          ? formatCurrencyAmount(
                              enquiry.target_price_per_carat,
                              enquiry.diamond.currency
                            )
                          : "—"}
                      </p>
                    </div>
                    <div>
                      <p className="text-[10px] uppercase tracking-wider text-khushi-charcoal/60">
                        Submitted On
                      </p>
                      <p className="mt-1 font-medium text-khushi-charcoal">
                        {new Date(enquiry.created_at).toLocaleDateString()}
                      </p>
                    </div>
                  </div>

                  <div>
                    <p className="text-[10px] uppercase tracking-wider text-khushi-charcoal/60">
                      Your Enquiry Notes
                    </p>
                    <p className="mt-1.5 text-sm leading-relaxed text-khushi-charcoal">
                      {enquiry.buyer_notes}
                    </p>
                  </div>

                  {enquiry.closed_reason && (
                    <div className="border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-900">
                      <p className="font-semibold uppercase tracking-[0.14em]">
                        Closure Note
                      </p>
                      <p className="mt-1">{enquiry.closed_reason}</p>
                    </div>
                  )}

                  {/* Active Quotation Response */}
                  {activeQuote && enquiry.status === "quoted" && (
                    <div className="space-y-4 border border-blue-200 bg-blue-50/40 p-5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-blue-900">
                          Active Supplier Quotation · v{activeQuote.version}
                        </p>
                        <span className="text-xs text-blue-900">
                          Valid Until:{" "}
                          {new Date(activeQuote.valid_until).toLocaleString()}
                        </span>
                      </div>

                      <div className="grid gap-4 text-sm sm:grid-cols-2">
                        <div>
                          <p className="text-[10px] uppercase tracking-wider text-khushi-charcoal/60">
                            Quoted Total ({activeQuote.currency})
                          </p>
                          <p className="mt-1 font-serif text-2xl font-semibold text-khushi-charcoal">
                            {formatCurrencyAmount(
                              activeQuote.quoted_total_price,
                              activeQuote.currency
                            )}
                          </p>
                        </div>
                        <div>
                          <p className="text-[10px] uppercase tracking-wider text-khushi-charcoal/60">
                            Quoted Price / Carat
                          </p>
                          <p className="mt-1 font-serif text-xl font-medium text-khushi-charcoal">
                            {formatCurrencyAmount(
                              activeQuote.quoted_price_per_carat,
                              activeQuote.currency
                            )}
                          </p>
                        </div>
                      </div>

                      {(activeQuote.payment_terms ||
                        activeQuote.delivery_timeline ||
                        activeQuote.supplier_notes) && (
                        <div className="space-y-1 text-xs text-khushi-charcoal/85">
                          {activeQuote.payment_terms && (
                            <p>
                              <strong>Payment Terms:</strong>{" "}
                              {activeQuote.payment_terms}
                            </p>
                          )}
                          {activeQuote.delivery_timeline && (
                            <p>
                              <strong>Delivery Timeline:</strong>{" "}
                              {activeQuote.delivery_timeline}
                            </p>
                          )}
                          {activeQuote.supplier_notes && (
                            <p>
                              <strong>Supplier Notes:</strong>{" "}
                              {activeQuote.supplier_notes}
                            </p>
                          )}
                        </div>
                      )}

                      <p className="border border-blue-200 bg-white px-3 py-2 text-[11px] text-khushi-charcoal/80">
                        Accepting a quotation confirms pricing agreement intent
                        only — it does not reserve diamond inventory or create an
                        order.
                      </p>

                      <div>
                        <label
                          htmlFor="quote-response-notes"
                          className="block text-[10px] uppercase tracking-wider text-khushi-charcoal/70"
                        >
                          Response Note (Optional)
                        </label>
                        <textarea
                          id="quote-response-notes"
                          rows={2}
                          value={responseNotes}
                          onChange={(e) => setResponseNotes(e.target.value)}
                          placeholder="Optional acceptance or decline feedback..."
                          className="mt-1 w-full border border-khushi-beige bg-white px-3 py-2 text-xs text-khushi-charcoal"
                        />
                      </div>

                      <div className="flex flex-wrap gap-3">
                        <button
                          type="button"
                          disabled={busyAction}
                          onClick={() => handleRespond("accepted")}
                          className="bg-emerald-700 px-5 py-2.5 text-xs uppercase tracking-[0.16em] text-white transition hover:bg-emerald-800 disabled:opacity-50"
                        >
                          Accept Quotation
                        </button>
                        <button
                          type="button"
                          disabled={busyAction}
                          onClick={() => handleRespond("declined")}
                          className="border border-red-700 px-5 py-2.5 text-xs uppercase tracking-[0.16em] text-red-700 transition hover:bg-red-50 disabled:opacity-50"
                        >
                          Decline Quotation
                        </button>
                      </div>
                    </div>
                  )}

                  {/* Accepted Quotation Checkout Handoff */}
                  {acceptedQuote && enquiry.status === "accepted" && (
                    <div className="space-y-3 border border-emerald-300 bg-emerald-50/70 p-5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-emerald-900">
                          Accepted Quotation · v{acceptedQuote.version}
                        </p>
                        <span className="font-serif text-lg font-semibold text-khushi-charcoal">
                          {formatCurrencyAmount(
                            acceptedQuote.quoted_total_price,
                            acceptedQuote.currency
                          )}
                        </span>
                      </div>
                      <p className="text-xs text-khushi-charcoal/80">
                        Accepting a quotation does not reserve diamond inventory
                        until you place an order at checkout.
                      </p>
                      <div className="flex flex-wrap gap-3">
                        <Link
                          href={`/checkout?source=quotation&enquiryId=${encodeURIComponent(
                            enquiry.id
                          )}&quotationId=${encodeURIComponent(
                            acceptedQuote.id
                          )}&diamondId=${encodeURIComponent(enquiry.diamond_id)}${
                            enquiry.buyer_business_id
                              ? `&businessId=${encodeURIComponent(
                                  enquiry.buyer_business_id
                                )}`
                              : ""
                          }`}
                          className="border border-khushi-charcoal bg-khushi-charcoal px-5 py-2.5 text-xs uppercase tracking-[0.16em] text-khushi-ivory transition hover:bg-khushi-charcoal/90"
                        >
                          Proceed to Checkout
                        </Link>
                      </div>
                    </div>
                  )}

                  {/* Close Open/Non-terminal Enquiry */}
                  {!isTerminal && (
                    <form
                      onSubmit={handleCloseEnquiry}
                      className="space-y-3 border-t border-khushi-beige pt-5"
                    >
                      <label
                        htmlFor="buyer-close-reason"
                        className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal"
                      >
                        Close Enquiry (Optional if no longer pursuing)
                      </label>
                      <div className="flex flex-col gap-2 sm:flex-row">
                        <input
                          id="buyer-close-reason"
                          type="text"
                          value={closeReason}
                          onChange={(e) => setCloseReason(e.target.value)}
                          placeholder="Reason for closing enquiry (min 5 chars)..."
                          className="flex-1 border border-khushi-beige bg-khushi-ivory px-3 py-2 text-xs text-khushi-charcoal"
                        />
                        <button
                          type="submit"
                          disabled={busyAction}
                          className="border border-khushi-charcoal px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal hover:bg-khushi-charcoal hover:text-white disabled:opacity-50"
                        >
                          Close Enquiry
                        </button>
                      </div>
                    </form>
                  )}

                  {/* Historical Quotations */}
                  <div className="space-y-3 border-t border-khushi-beige pt-5">
                    <h3 className="font-serif text-lg text-khushi-charcoal">
                      Quotation History ({quotations.length})
                    </h3>
                    {quotations.length === 0 ? (
                      <p className="text-xs text-khushi-charcoal/70">
                        Awaiting initial quotation response from the supplier.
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
                                Version v{q.version} ·{" "}
                                {formatCurrencyAmount(
                                  q.quoted_total_price,
                                  q.currency
                                )}{" "}
                                (
                                {formatCurrencyAmount(
                                  q.quoted_price_per_carat,
                                  q.currency
                                )}
                                /ct)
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
                              {q.delivery_timeline
                                ? ` · Delivery: ${q.delivery_timeline}`
                                : ""}
                            </p>
                            {q.supplier_notes && (
                              <p className="mt-1 text-khushi-charcoal">
                                Supplier: {q.supplier_notes}
                              </p>
                            )}
                            {q.buyer_response_notes && (
                              <p className="mt-1 text-khushi-charcoal">
                                Your Response: {q.buyer_response_notes}
                              </p>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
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

export default function BuyerEnquiriesPage() {
  return (
    <Suspense
      fallback={
        <div className="min-h-screen bg-khushi-ivory">
          <SiteHeader />
          <main className="mx-auto max-w-6xl px-6 py-24 text-center text-sm text-khushi-charcoal/70">
            Loading enquiries...
          </main>
          <SiteFooter />
        </div>
      }
    >
      <BuyerEnquiriesWorkspace />
    </Suspense>
  );
}
