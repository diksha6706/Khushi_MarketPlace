"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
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

function defaultValidUntilLocalValue() {
  const dt = new Date(Date.now() + 7 * 24 * 60 * 60 * 1000);
  const pad = (n) => String(n).padStart(2, "0");
  return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(
    dt.getDate()
  )}T${pad(dt.getHours())}:${pad(dt.getMinutes())}`;
}

function SupplierEnquiriesWorkspace() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const requestedBizId = searchParams.get("businessId");

  const { user, initializing, isAuthenticated, authFetch } = useAuth();

  const [supplierBusinesses, setSupplierBusinesses] = useState([]);
  const [selectedBizId, setSelectedBizId] = useState(requestedBizId || "");
  const [verificationError, setVerificationError] = useState("");
  const [loadingBusinesses, setLoadingBusinesses] = useState(true);

  const [statusFilter, setStatusFilter] = useState("");
  const [searchInput, setSearchInput] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [page, setPage] = useState(1);

  const [queueData, setQueueData] = useState({
    items: [],
    total: 0,
    total_pages: 1,
  });
  const [loadingQueue, setLoadingQueue] = useState(false);

  const [selectedEnquiryId, setSelectedEnquiryId] = useState(null);
  const [detail, setDetail] = useState(null);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const [quoteForm, setQuoteForm] = useState({
    quoted_price_per_carat: "",
    valid_until_local: defaultValidUntilLocalValue(),
    payment_terms: "",
    delivery_timeline: "",
    supplier_notes: "",
  });
  const [closeReason, setCloseReason] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState("");
  const [successMessage, setSuccessMessage] = useState("");

  useEffect(() => {
    if (!initializing && !isAuthenticated) {
      router.replace("/auth/login");
    }
  }, [initializing, isAuthenticated, router]);

  useEffect(() => {
    if (isAuthenticated) {
      setLoadingBusinesses(true);
      authFetch("/businesses")
        .then((list) => {
          const sups = (Array.isArray(list) ? list : []).filter(
            (b) => b.account_type === "supplier"
          );
          setSupplierBusinesses(sups);
          if (sups.length > 0) {
            const match = sups.find((b) => b.id === requestedBizId);
            setSelectedBizId(match ? match.id : sups[0].id);
          }
        })
        .catch((err) =>
          setErrorMessage(err.message || "Unable to load supplier businesses.")
        )
        .finally(() => setLoadingBusinesses(false));
    }
  }, [isAuthenticated, authFetch, requestedBizId]);

  const selectedBiz =
    supplierBusinesses.find((b) => b.id === selectedBizId) || null;
  const canManage =
    selectedBiz?.my_role === "owner" || selectedBiz?.my_role === "manager";

  const loadEnquiryDetail = useCallback(
    async (bizId, enquiryId) => {
      if (!bizId || !enquiryId) {
        setDetail(null);
        return;
      }
      setLoadingDetail(true);
      try {
        const res = await authFetch(
          `/suppliers/businesses/${bizId}/enquiries/${enquiryId}`
        );
        setDetail(res);
        setQuoteForm({
          quoted_price_per_carat: String(
            res.enquiry.active_quotation?.quoted_price_per_carat ||
              res.enquiry.diamond.price_per_carat ||
              ""
          ),
          valid_until_local: defaultValidUntilLocalValue(),
          payment_terms: res.enquiry.active_quotation?.payment_terms || "",
          delivery_timeline:
            res.enquiry.active_quotation?.delivery_timeline || "",
          supplier_notes: "",
        });
        setCloseReason("");
      } catch (err) {
        setErrorMessage(err.message || "Unable to load enquiry detail.");
      } finally {
        setLoadingDetail(false);
      }
    },
    [authFetch]
  );

  const loadSupplierEnquiries = useCallback(
    async (preferredEnquiryId = null) => {
      if (!isAuthenticated || !selectedBiz) return;
      setLoadingQueue(true);
      setVerificationError("");
      setErrorMessage("");
      try {
        const profileDetail = await authFetch(
          `/suppliers/businesses/${selectedBiz.id}/profile`
        );
        if (profileDetail.supplier?.verification_status !== "approved") {
          setVerificationError(
            `Supplier verification must be approved before managing enquiries (current status: ${profileDetail.supplier?.verification_status}).`
          );
          setQueueData({ items: [], total: 0, total_pages: 1 });
          setDetail(null);
          return;
        }

        const params = new URLSearchParams();
        if (statusFilter) params.set("status", statusFilter);
        if (appliedQuery.trim()) params.set("q", appliedQuery.trim());
        params.set("page", String(page));
        params.set("page_size", "12");

        const data = await authFetch(
          `/suppliers/businesses/${selectedBiz.id}/enquiries?${params.toString()}`
        );
        const items = data.items || [];
        setQueueData({
          items,
          total: data.total ?? 0,
          total_pages: Math.max(1, data.total_pages ?? 1),
        });

        const nextId =
          preferredEnquiryId && items.some((i) => i.id === preferredEnquiryId)
            ? preferredEnquiryId
            : items[0]?.id || null;
        setSelectedEnquiryId(nextId);
        if (nextId) {
          await loadEnquiryDetail(selectedBiz.id, nextId);
        } else {
          setDetail(null);
        }
      } catch (err) {
        if (err.status === 404) {
          setVerificationError(
            "Supplier verification profile has not been created yet."
          );
        } else if (err.status === 403) {
          setVerificationError(
            err.message || "Approved supplier access is required."
          );
        } else {
          setErrorMessage(
            err.message || "Unable to load supplier enquiry queue."
          );
        }
        setQueueData({ items: [], total: 0, total_pages: 1 });
      } finally {
        setLoadingQueue(false);
      }
    },
    [
      isAuthenticated,
      selectedBiz,
      statusFilter,
      appliedQuery,
      page,
      authFetch,
      loadEnquiryDetail,
    ]
  );

  useEffect(() => {
    if (isAuthenticated && selectedBiz) {
      loadSupplierEnquiries();
    }
  }, [isAuthenticated, selectedBiz, loadSupplierEnquiries]);

  const enquiry = detail?.enquiry || null;
  const quotations = detail?.quotations || [];

  const liveEstimatedTotal = useMemo(() => {
    if (!enquiry || !quoteForm.quoted_price_per_carat) return null;
    const p = Number(quoteForm.quoted_price_per_carat);
    const c = Number(enquiry.diamond.carat);
    const q = Number(enquiry.requested_quantity);
    if (!Number.isFinite(p) || p <= 0 || !Number.isFinite(c) || !Number.isFinite(q)) {
      return null;
    }
    return Math.round(p * c * q * 100) / 100;
  }, [enquiry, quoteForm.quoted_price_per_carat]);

  async function handleIssueQuotation(event) {
    event.preventDefault();
    if (!selectedBiz || !enquiry) return;
    setErrorMessage("");
    setSuccessMessage("");

    const ppc = Number(quoteForm.quoted_price_per_carat);
    if (!Number.isFinite(ppc) || ppc <= 0) {
      setErrorMessage("Quoted price per carat must be greater than 0.");
      return;
    }

    const parsedDate = new Date(quoteForm.valid_until_local);
    if (Number.isNaN(parsedDate.getTime()) || parsedDate.getTime() <= Date.now()) {
      setErrorMessage("Quotation expiry (Valid Until) must be in the future.");
      return;
    }

    setSubmitting(true);
    try {
      const updated = await authFetch(
        `/suppliers/businesses/${selectedBiz.id}/enquiries/${enquiry.id}/quotations`,
        {
          method: "POST",
          body: {
            quoted_price_per_carat: quoteForm.quoted_price_per_carat.trim(),
            currency: enquiry.diamond.currency,
            valid_until: parsedDate.toISOString(),
            payment_terms: quoteForm.payment_terms.trim() || null,
            delivery_timeline: quoteForm.delivery_timeline.trim() || null,
            supplier_notes: quoteForm.supplier_notes.trim() || null,
          },
        }
      );
      setDetail(updated);
      setSuccessMessage(
        `Quotation v${updated.enquiry.active_quotation?.version} issued for ${updated.enquiry.enquiry_code}.`
      );
      await loadSupplierEnquiries(updated.enquiry.id);
    } catch (err) {
      setErrorMessage(err.message || "Unable to issue quotation.");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleCloseEnquiry(event) {
    event.preventDefault();
    if (!selectedBiz || !enquiry) return;
    setErrorMessage("");
    setSuccessMessage("");

    if (closeReason.trim().length < 5) {
      setErrorMessage(
        "Please enter a closure reason of at least 5 characters."
      );
      return;
    }

    setSubmitting(true);
    try {
      const updated = await authFetch(
        `/suppliers/businesses/${selectedBiz.id}/enquiries/${enquiry.id}/close`,
        {
          method: "POST",
          body: { reason: closeReason.trim() },
        }
      );
      setDetail(updated);
      setCloseReason("");
      setSuccessMessage(`Enquiry ${updated.enquiry.enquiry_code} has been closed.`);
      await loadSupplierEnquiries(updated.enquiry.id);
    } catch (err) {
      setErrorMessage(err.message || "Unable to close enquiry.");
    } finally {
      setSubmitting(false);
    }
  }

  if (initializing || loadingBusinesses) {
    return (
      <div className="min-h-screen bg-khushi-ivory">
        <SiteHeader />
        <main className="mx-auto max-w-6xl px-6 py-24 text-center text-sm text-khushi-charcoal/70">
          Loading supplier enquiry desk...
        </main>
        <SiteFooter />
      </div>
    );
  }

  if (isAuthenticated && user?.role !== "supplier" && supplierBusinesses.length === 0) {
    return (
      <div className="min-h-screen bg-khushi-ivory">
        <SiteHeader />
        <main className="mx-auto max-w-2xl px-6 py-20 text-center">
          <div className="border border-khushi-beige bg-khushi-white p-10">
            <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
              Supplier Access Only
            </p>
            <h1 className="mt-2 font-serif text-3xl text-khushi-charcoal">
              Supplier Account Required
            </h1>
            <p className="mt-3 text-sm text-khushi-charcoal/75">
              Only authorized supplier house members can access the supplier
              enquiry and quotation desk.
            </p>
            <Link
              href="/account"
              className="mt-6 inline-block border border-khushi-charcoal px-6 py-2.5 text-xs uppercase tracking-[0.18em] text-khushi-charcoal"
            >
              Return to Account
            </Link>
          </div>
        </main>
        <SiteFooter />
      </div>
    );
  }

  const canQuote =
    canManage &&
    enquiry &&
    ["open", "quoted", "declined", "expired"].includes(enquiry.status);
  const canClose =
    canManage &&
    enquiry &&
    !["accepted", "closed"].includes(enquiry.status);

  return (
    <div className="flex min-h-screen flex-col bg-khushi-ivory">
      <SiteHeader />
      <main className="mx-auto w-full max-w-7xl flex-1 px-5 py-10 sm:px-8">
        <div className="space-y-6">
          <section className="flex flex-col justify-between gap-4 border border-khushi-beige bg-khushi-white p-7 lg:flex-row lg:items-center">
            <div>
              <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                Supplier Trade Desk
              </p>
              <h1 className="mt-1 font-serif text-3xl font-medium text-khushi-charcoal">
                Supplier Enquiries &amp; Quotations
              </h1>
              <p className="mt-2 text-sm text-khushi-charcoal/75">
                Review incoming buyer enquiries for your published listings and
                issue time-bounded INR quotations.
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-3">
              {supplierBusinesses.length > 1 && (
                <select
                  aria-label="Select supplier business"
                  value={selectedBizId}
                  onChange={(e) => {
                    setSelectedBizId(e.target.value);
                    setPage(1);
                  }}
                  className="border border-khushi-beige bg-khushi-ivory px-3 py-2 text-sm"
                >
                  {supplierBusinesses.map((b) => (
                    <option key={b.id} value={b.id}>
                      {b.legal_name}
                    </option>
                  ))}
                </select>
              )}
              <Link
                href={`/supplier/inventory?businessId=${selectedBiz?.id || ""}`}
                className="border border-khushi-gold px-4 py-2.5 text-xs uppercase tracking-[0.16em] text-khushi-charcoal hover:bg-khushi-ivory"
              >
                Diamond Inventory
              </Link>
              <Link
                href={`/supplier?businessId=${selectedBiz?.id || ""}`}
                className="border border-khushi-beige px-4 py-2.5 text-xs uppercase tracking-[0.16em] text-khushi-charcoal hover:border-khushi-charcoal"
              >
                Supplier KYC
              </Link>
            </div>
          </section>

          {verificationError ? (
            <div className="border border-amber-300 bg-amber-50 p-8 text-center">
              <p className="font-serif text-2xl text-khushi-charcoal">
                Supplier Verification Required
              </p>
              <p className="mt-2 text-sm text-amber-900">{verificationError}</p>
              <Link
                href={`/supplier?businessId=${selectedBiz?.id || ""}`}
                className="mt-5 inline-block border border-khushi-charcoal bg-khushi-charcoal px-6 py-2.5 text-xs uppercase tracking-[0.16em] text-white"
              >
                Open Supplier Verification
              </Link>
            </div>
          ) : (
            <>
              {!canManage && selectedBiz && (
                <div className="border border-khushi-beige bg-khushi-white px-5 py-3 text-xs text-khushi-charcoal/80">
                  Read-only access ({selectedBiz.my_role}): only Supplier Owners
                  or Managers can issue quotations or close enquiries.
                </div>
              )}

              {/* Filters & Search */}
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
                    aria-label="Search supplier enquiries"
                    value={searchInput}
                    onChange={(e) => setSearchInput(e.target.value)}
                    placeholder="Search code, SKU, or subject..."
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

              {successMessage && (
                <div
                  role="status"
                  className="border border-emerald-200 bg-emerald-50 px-5 py-3 text-sm text-emerald-800"
                >
                  {successMessage}
                </div>
              )}

              <div className="grid gap-6 lg:grid-cols-12">
                <section className="space-y-3 lg:col-span-5">
                  {loadingQueue ? (
                    <div className="border border-khushi-beige bg-khushi-white p-8 text-center text-sm text-khushi-charcoal/70">
                      Loading incoming enquiries...
                    </div>
                  ) : queueData.items.length === 0 ? (
                    <div className="border border-khushi-beige bg-khushi-white p-8 text-center">
                      <p className="font-serif text-xl text-khushi-charcoal">
                        No supplier enquiries found
                      </p>
                    </div>
                  ) : (
                    <>
                      {queueData.items.map((item) => {
                        const isSelected = selectedEnquiryId === item.id;
                        return (
                          <button
                            key={item.id}
                            type="button"
                            onClick={() => {
                              setErrorMessage("");
                              setSuccessMessage("");
                              setSelectedEnquiryId(item.id);
                              loadEnquiryDetail(selectedBiz.id, item.id);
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
                              Buyer: {item.buyer_display_name} (
                              {item.buyer_kind === "b2b_buyer"
                                ? "B2B Buyer"
                                : "Collector"}
                              ) · Qty {item.requested_quantity}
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
                              setPage((p) =>
                                Math.min(queueData.total_pages, p + 1)
                              )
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
                      Loading enquiry details...
                    </div>
                  ) : !enquiry ? (
                    <div className="border border-khushi-beige bg-khushi-white p-10 text-center">
                      <p className="font-serif text-xl text-khushi-charcoal">
                        Select an enquiry to manage quotations
                      </p>
                    </div>
                  ) : (
                    <div className="space-y-6 border border-khushi-beige bg-khushi-white p-7">
                      <div className="flex flex-wrap items-start justify-between gap-4 border-b border-khushi-beige pb-5">
                        <div>
                          <p className="text-[11px] uppercase tracking-[0.2em] text-khushi-gold">
                            {enquiry.enquiry_code} ·{" "}
                            {formatLabel(enquiry.enquiry_type)}
                          </p>
                          <h2 className="mt-1 font-serif text-2xl text-khushi-charcoal">
                            {enquiry.subject}
                          </h2>
                          <p className="mt-1 text-xs text-khushi-charcoal/75">
                            Buyer:{" "}
                            <span className="font-medium text-khushi-charcoal">
                              {enquiry.buyer_display_name}
                            </span>{" "}
                            ({enquiry.buyer_kind === "b2b_buyer" ? "B2B Buyer" : "Collector"})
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

                      <div className="border border-khushi-beige bg-khushi-ivory p-4 text-xs">
                        <p className="text-[10px] uppercase tracking-wider text-khushi-gold">
                          {enquiry.diamond.sku} · {enquiry.diamond.title}
                        </p>
                        <p className="mt-1 text-khushi-charcoal">
                          Carat: {enquiry.diamond.carat} ct · Listed:{" "}
                          {formatCurrencyAmount(
                            enquiry.diamond.price_per_carat,
                            enquiry.diamond.currency
                          )}
                          /ct · Available Stock:{" "}
                          <strong>{enquiry.diamond.quantity_available}</strong>{" "}
                          unit(s) · Requested:{" "}
                          <strong>{enquiry.requested_quantity}</strong> unit(s)
                        </p>
                        {enquiry.diamond.quantity_available <
                          enquiry.requested_quantity && (
                          <p className="mt-2 font-medium text-red-700">
                            Insufficient inventory available for the requested
                            quantity. Quotation issuance is blocked until stock
                            is sufficient.
                          </p>
                        )}
                      </div>

                      <div className="space-y-2 border-b border-khushi-beige pb-5 text-sm">
                        <p className="text-[10px] uppercase tracking-wider text-khushi-charcoal/60">
                          Buyer Message
                        </p>
                        <p className="text-khushi-charcoal">{enquiry.buyer_notes}</p>
                        {enquiry.target_price_per_carat && (
                          <p className="text-xs text-khushi-charcoal/75">
                            Target Price / Carat:{" "}
                            {formatCurrencyAmount(
                              enquiry.target_price_per_carat,
                              enquiry.diamond.currency
                            )}
                          </p>
                        )}
                      </div>

                      {canQuote && (
                        <form
                          onSubmit={handleIssueQuotation}
                          className="space-y-4 border-b border-khushi-beige pb-6"
                        >
                          <h3 className="font-serif text-lg text-khushi-charcoal">
                            {enquiry.status === "quoted"
                              ? "Revise Quotation (Supersedes Current Active Quote)"
                              : "Issue Formal Quotation"}
                          </h3>

                          <div className="grid gap-4 sm:grid-cols-2">
                            <div>
                              <label
                                htmlFor="quote-price-per-carat"
                                className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal"
                              >
                                Quoted Price / Carat ({enquiry.diamond.currency}) *
                              </label>
                              <input
                                id="quote-price-per-carat"
                                type="number"
                                step="0.01"
                                min="0.01"
                                required
                                value={quoteForm.quoted_price_per_carat}
                                onChange={(e) =>
                                  setQuoteForm((prev) => ({
                                    ...prev,
                                    quoted_price_per_carat: e.target.value,
                                  }))
                                }
                                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory px-3 py-2 text-sm text-khushi-charcoal"
                              />
                              {liveEstimatedTotal !== null && (
                                <p className="mt-1 text-xs text-khushi-gold">
                                  Computed Total:{" "}
                                  {formatCurrencyAmount(
                                    liveEstimatedTotal,
                                    enquiry.diamond.currency
                                  )}
                                </p>
                              )}
                            </div>

                            <div>
                              <label
                                htmlFor="quote-valid-until"
                                className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal"
                              >
                                Valid Until (Local Time, Stored UTC) *
                              </label>
                              <input
                                id="quote-valid-until"
                                type="datetime-local"
                                required
                                value={quoteForm.valid_until_local}
                                onChange={(e) =>
                                  setQuoteForm((prev) => ({
                                    ...prev,
                                    valid_until_local: e.target.value,
                                  }))
                                }
                                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory px-3 py-2 text-sm text-khushi-charcoal"
                              />
                            </div>

                            <div>
                              <label
                                htmlFor="quote-payment-terms"
                                className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal"
                              >
                                Payment Terms (Optional)
                              </label>
                              <input
                                id="quote-payment-terms"
                                type="text"
                                value={quoteForm.payment_terms}
                                onChange={(e) =>
                                  setQuoteForm((prev) => ({
                                    ...prev,
                                    payment_terms: e.target.value,
                                  }))
                                }
                                placeholder="e.g., 100% advance wire upon inspection"
                                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory px-3 py-2 text-xs text-khushi-charcoal"
                              />
                            </div>

                            <div>
                              <label
                                htmlFor="quote-delivery-timeline"
                                className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal"
                              >
                                Delivery Timeline (Optional)
                              </label>
                              <input
                                id="quote-delivery-timeline"
                                type="text"
                                value={quoteForm.delivery_timeline}
                                onChange={(e) =>
                                  setQuoteForm((prev) => ({
                                    ...prev,
                                    delivery_timeline: e.target.value,
                                  }))
                                }
                                placeholder="e.g., 3-5 business days insured transit"
                                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory px-3 py-2 text-xs text-khushi-charcoal"
                              />
                            </div>
                          </div>

                          <div>
                            <label
                              htmlFor="quote-supplier-notes"
                              className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal"
                            >
                              Supplier Notes (Optional)
                            </label>
                            <textarea
                              id="quote-supplier-notes"
                              rows={2}
                              value={quoteForm.supplier_notes}
                              onChange={(e) =>
                                setQuoteForm((prev) => ({
                                  ...prev,
                                  supplier_notes: e.target.value,
                                }))
                              }
                              className="mt-1 w-full border border-khushi-beige bg-khushi-ivory px-3 py-2 text-xs text-khushi-charcoal"
                            />
                          </div>

                          <button
                            type="submit"
                            disabled={submitting}
                            className="bg-khushi-charcoal px-5 py-2.5 text-xs uppercase tracking-[0.16em] text-white transition hover:bg-khushi-charcoal/90 disabled:opacity-50"
                          >
                            {submitting
                              ? "Saving..."
                              : enquiry.status === "quoted"
                                ? "Issue Revised Quotation"
                                : "Issue Quotation"}
                          </button>
                        </form>
                      )}

                      {canClose && (
                        <form
                          onSubmit={handleCloseEnquiry}
                          className="space-y-3 border-b border-khushi-beige pb-5"
                        >
                          <label
                            htmlFor="supplier-close-reason"
                            className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal"
                          >
                            Close / Decline Enquiry
                          </label>
                          <div className="flex flex-col gap-2 sm:flex-row">
                            <input
                              id="supplier-close-reason"
                              type="text"
                              value={closeReason}
                              onChange={(e) => setCloseReason(e.target.value)}
                              placeholder="Reason for closing enquiry (min 5 chars)..."
                              className="flex-1 border border-khushi-beige bg-khushi-ivory px-3 py-2 text-xs text-khushi-charcoal"
                            />
                            <button
                              type="submit"
                              disabled={submitting}
                              className="border border-red-700 px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-red-700 hover:bg-red-50 disabled:opacity-50"
                            >
                              Close Enquiry
                            </button>
                          </div>
                        </form>
                      )}

                      <div className="space-y-3">
                        <h3 className="font-serif text-lg text-khushi-charcoal">
                          Quotation History ({quotations.length})
                        </h3>
                        {quotations.length === 0 ? (
                          <p className="text-xs text-khushi-charcoal/70">
                            No quotations issued yet.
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
                                </p>
                                {q.buyer_response_notes && (
                                  <p className="mt-1 text-khushi-charcoal">
                                    Buyer Response: {q.buyer_response_notes}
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
            </>
          )}
        </div>
      </main>
      <SiteFooter />
    </div>
  );
}

export default function SupplierEnquiriesPage() {
  return (
    <Suspense
      fallback={
        <div className="min-h-screen bg-khushi-ivory">
          <SiteHeader />
          <main className="mx-auto max-w-6xl px-6 py-24 text-center text-sm text-khushi-charcoal/70">
            Loading supplier enquiries...
          </main>
          <SiteFooter />
        </div>
      }
    >
      <SupplierEnquiriesWorkspace />
    </Suspense>
  );
}
