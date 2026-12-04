"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { useAuth } from "@/context/AuthContext";

const BUSINESS_STATUS_FILTERS = [
  { value: "", label: "All" },
  { value: "submitted", label: "Submitted" },
  { value: "under_review", label: "Under Review" },
  { value: "approved", label: "Approved" },
  { value: "rejected", label: "Rejected" },
];

const SUPPLIER_STATUS_FILTERS = [
  { value: "", label: "All" },
  { value: "pending", label: "Pending" },
  { value: "approved", label: "Approved" },
  { value: "rejected", label: "Rejected" },
  { value: "suspended", label: "Suspended" },
];

export default function AdminVerificationsPage() {
  const router = useRouter();
  const { user, initializing, isAuthenticated, authFetch } = useAuth();

  const [activeQueue, setActiveQueue] = useState("businesses");

  // Business Verification Queue state
  const [statusFilter, setStatusFilter] = useState("submitted");
  const [bizPage, setBizPage] = useState(1);
  const [bizMeta, setBizMeta] = useState({ total: 0, page: 1, total_pages: 1 });
  const [applications, setApplications] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [detail, setDetail] = useState(null);
  const [rejectionReason, setRejectionReason] = useState("");

  // Supplier KYC Queue state
  const [supplierFilter, setSupplierFilter] = useState("pending");
  const [supPage, setSupPage] = useState(1);
  const [supMeta, setSupMeta] = useState({ total: 0, page: 1, total_pages: 1 });
  const [suppliers, setSuppliers] = useState([]);
  const [selectedSupplierId, setSelectedSupplierId] = useState(null);
  const [supplierDetail, setSupplierDetail] = useState(null);
  const [supplierReason, setSupplierReason] = useState("");

  const [loading, setLoading] = useState(true);
  const [reviewing, setReviewing] = useState(false);
  const [errorMessage, setErrorMessage] = useState("");
  const [successMessage, setSuccessMessage] = useState("");

  useEffect(() => {
    if (!initializing && !isAuthenticated) {
      router.push("/auth/login");
    }
  }, [initializing, isAuthenticated, router]);

  const loadApplications = useCallback(async () => {
    setLoading(true);
    setErrorMessage("");
    try {
      const params = new URLSearchParams();
      if (statusFilter) {
        params.set("onboarding_status", statusFilter);
      }
      params.set("page", String(bizPage));
      params.set("page_size", "20");
      const data = await authFetch(`/admin/businesses?${params.toString()}`);
      const list = Array.isArray(data) ? data : data?.items || [];
      setApplications(list);
      setBizMeta({
        total: typeof data?.total === "number" ? data.total : list.length,
        page: typeof data?.page === "number" ? data.page : bizPage,
        total_pages: typeof data?.total_pages === "number" ? data.total_pages : 1,
      });
      if (list.length > 0) {
        setSelectedId((prev) =>
          prev && list.some((b) => b.id === prev) ? prev : list[0].id
        );
      } else {
        setSelectedId(null);
        setDetail(null);
      }
    } catch (err) {
      setErrorMessage(err.message || "Failed to load applications.");
    } finally {
      setLoading(false);
    }
  }, [authFetch, statusFilter, bizPage]);

  const loadDetail = useCallback(
    async (businessId) => {
      if (!businessId) return;
      try {
        const data = await authFetch(`/admin/businesses/${businessId}`);
        setDetail(data);
        setRejectionReason("");
      } catch (err) {
        setErrorMessage(err.message || "Failed to load application details.");
      }
    },
    [authFetch]
  );

  const loadSuppliers = useCallback(async () => {
    setLoading(true);
    setErrorMessage("");
    try {
      const params = new URLSearchParams();
      if (supplierFilter) {
        params.set("verification_status", supplierFilter);
      }
      params.set("page", String(supPage));
      params.set("page_size", "20");
      const data = await authFetch(`/admin/suppliers?${params.toString()}`);
      const list = Array.isArray(data) ? data : data?.items || [];
      setSuppliers(list);
      setSupMeta({
        total: typeof data?.total === "number" ? data.total : list.length,
        page: typeof data?.page === "number" ? data.page : supPage,
        total_pages: typeof data?.total_pages === "number" ? data.total_pages : 1,
      });
      if (list.length > 0) {
        setSelectedSupplierId((prev) =>
          prev && list.some((s) => s.id === prev) ? prev : list[0].id
        );
      } else {
        setSelectedSupplierId(null);
        setSupplierDetail(null);
      }
    } catch (err) {
      setErrorMessage(err.message || "Failed to load supplier applications.");
    } finally {
      setLoading(false);
    }
  }, [authFetch, supplierFilter, supPage]);

  const loadSupplierDetail = useCallback(
    async (supplierProfileId) => {
      if (!supplierProfileId) return;
      try {
        const data = await authFetch(`/admin/suppliers/${supplierProfileId}`);
        setSupplierDetail(data);
        setSupplierReason("");
      } catch (err) {
        setErrorMessage(
          err.message || "Failed to load supplier verification details."
        );
      }
    },
    [authFetch]
  );

  useEffect(() => {
    if (isAuthenticated && user?.role === "admin") {
      if (activeQueue === "businesses") {
        loadApplications();
      } else {
        loadSuppliers();
      }
    } else if (!initializing) {
      setLoading(false);
    }
  }, [
    isAuthenticated,
    user,
    initializing,
    activeQueue,
    loadApplications,
    loadSuppliers,
  ]);

  useEffect(() => {
    if (
      activeQueue === "businesses" &&
      isAuthenticated &&
      user?.role === "admin" &&
      selectedId
    ) {
      loadDetail(selectedId);
    }
  }, [activeQueue, isAuthenticated, user, selectedId, loadDetail]);

  useEffect(() => {
    if (
      activeQueue === "suppliers" &&
      isAuthenticated &&
      user?.role === "admin" &&
      selectedSupplierId
    ) {
      loadSupplierDetail(selectedSupplierId);
    }
  }, [activeQueue, isAuthenticated, user, selectedSupplierId, loadSupplierDetail]);

  async function handleViewDocument(documentId) {
    setErrorMessage("");
    try {
      const res = await authFetch(`/documents/${documentId}/download-url`);
      window.open(res.download_url, "_blank", "noopener,noreferrer");
    } catch (err) {
      setErrorMessage(err.message || "Unable to open document.");
    }
  }

  async function handleViewSupplierDocument(documentId) {
    setErrorMessage("");
    try {
      const res = await authFetch(
        `/suppliers/documents/${documentId}/download-url`
      );
      window.open(res.download_url, "_blank", "noopener,noreferrer");
    } catch (err) {
      setErrorMessage(err.message || "Unable to open supplier KYC document.");
    }
  }

  async function handleReview(decision) {
    if (!detail?.business) return;
    if (decision === "rejected" && rejectionReason.trim().length < 5) {
      setErrorMessage(
        "Please provide a clear rejection reason (at least 5 characters)."
      );
      return;
    }

    setReviewing(true);
    setErrorMessage("");
    setSuccessMessage("");
    try {
      const updated = await authFetch(
        `/admin/businesses/${detail.business.id}/review`,
        {
          method: "POST",
          body: {
            decision,
            rejection_reason:
              decision === "rejected" ? rejectionReason.trim() : null,
          },
        }
      );
      setDetail(updated);
      setSuccessMessage(`Application marked as ${decision.replace("_", " ")}.`);
      await loadApplications();
    } catch (err) {
      setErrorMessage(err.message || "Review action failed.");
    } finally {
      setReviewing(false);
    }
  }

  async function handleSupplierReview(decision) {
    if (!supplierDetail?.supplier) return;
    if (
      (decision === "rejected" || decision === "suspended") &&
      supplierReason.trim().length < 5
    ) {
      setErrorMessage(
        "Please provide a clear status reason (at least 5 characters) when rejecting or suspending."
      );
      return;
    }

    setReviewing(true);
    setErrorMessage("");
    setSuccessMessage("");
    try {
      const updated = await authFetch(
        `/admin/suppliers/${supplierDetail.supplier.id}/review`,
        {
          method: "POST",
          body: {
            decision,
            status_reason:
              decision === "rejected" || decision === "suspended"
                ? supplierReason.trim()
                : null,
          },
        }
      );
      setSupplierDetail(updated);
      setSuccessMessage(`Supplier marked as ${decision}.`);
      await loadSuppliers();
    } catch (err) {
      setErrorMessage(err.message || "Supplier review action failed.");
    } finally {
      setReviewing(false);
    }
  }

  if (initializing || !isAuthenticated) {
    return (
      <div className="flex min-h-screen flex-col">
        <SiteHeader />
        <main className="flex-1 bg-khushi-ivory px-6 py-16 text-center text-sm text-khushi-charcoal/70">
          Checking permissions...
        </main>
        <SiteFooter />
      </div>
    );
  }

  if (isAuthenticated && user?.role !== "admin") {
    return (
      <div className="flex min-h-screen flex-col">
        <SiteHeader />
        <main className="flex flex-1 items-center justify-center bg-khushi-ivory px-6 py-16">
          <div className="max-w-md border border-khushi-beige bg-khushi-white p-8 text-center">
            <h1 className="font-serif text-2xl text-khushi-charcoal">
              Admin Access Required
            </h1>
            <p className="mt-2 text-sm text-khushi-charcoal/75">
              This verification workspace is restricted to KHUSHI platform
              administrators.
            </p>
            <Link
              href="/account"
              className="mt-6 inline-block border border-khushi-charcoal bg-khushi-charcoal px-5 py-2.5 text-xs uppercase tracking-[0.18em] text-khushi-ivory"
            >
              Return to Account
            </Link>
          </div>
        </main>
        <SiteFooter />
      </div>
    );
  }

  const business = detail?.business || null;
  const supplier = supplierDetail?.supplier || null;

  return (
    <div className="flex min-h-screen flex-col">
      <SiteHeader />

      <main className="flex-1 bg-khushi-ivory px-6 py-12">
        <div className="mx-auto max-w-6xl space-y-6">
          <section className="flex flex-col justify-between gap-4 border border-khushi-beige bg-khushi-white p-8 sm:flex-row sm:items-center">
            <div>
              <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                Admin Governance
              </p>
              <h1 className="mt-1 font-serif text-3xl font-medium text-khushi-charcoal">
                {activeQueue === "businesses"
                  ? "Business Verification Queue"
                  : "Supplier KYC Queue"}
              </h1>
              <div className="mt-4 flex flex-wrap gap-2">
                <Link
                  href="/admin"
                  className="border border-khushi-gold px-4 py-1.5 text-[11px] uppercase tracking-[0.16em] text-khushi-gold transition hover:bg-khushi-gold hover:text-white"
                >
                  Admin Hub
                </Link>
                <Link
                  href="/admin/diamonds"
                  className="border border-khushi-gold px-4 py-1.5 text-[11px] uppercase tracking-[0.16em] text-khushi-gold transition hover:bg-khushi-gold hover:text-white"
                >
                  Diamond Moderation Queue
                </Link>
                <Link
                  href="/admin/orders"
                  className="border border-khushi-gold px-4 py-1.5 text-[11px] uppercase tracking-[0.16em] text-khushi-gold transition hover:bg-khushi-gold hover:text-white"
                >
                  Orders &amp; Refunds
                </Link>
                <Link
                  href="/admin/finance"
                  className="border border-khushi-gold px-4 py-1.5 text-[11px] uppercase tracking-[0.16em] text-khushi-gold transition hover:bg-khushi-gold hover:text-white"
                >
                  Ledger &amp; Settlements
                </Link>
                <Link
                  href="/admin/enquiries"
                  className="border border-khushi-gold px-4 py-1.5 text-[11px] uppercase tracking-[0.16em] text-khushi-gold transition hover:bg-khushi-gold hover:text-white"
                >
                  Enquiries &amp; Quotes
                </Link>
                <button
                  type="button"
                  onClick={() => {
                    setErrorMessage("");
                    setSuccessMessage("");
                    setActiveQueue("businesses");
                  }}
                  className={`border px-3.5 py-1.5 text-xs uppercase tracking-[0.14em] transition ${
                    activeQueue === "businesses"
                      ? "border-khushi-charcoal bg-khushi-charcoal text-khushi-ivory"
                      : "border-khushi-beige bg-khushi-white text-khushi-charcoal hover:border-khushi-gold"
                  }`}
                >
                  Business Applications
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setErrorMessage("");
                    setSuccessMessage("");
                    setActiveQueue("suppliers");
                  }}
                  className={`border px-3.5 py-1.5 text-xs uppercase tracking-[0.14em] transition ${
                    activeQueue === "suppliers"
                      ? "border-khushi-charcoal bg-khushi-charcoal text-khushi-ivory"
                      : "border-khushi-beige bg-khushi-white text-khushi-charcoal hover:border-khushi-gold"
                  }`}
                >
                  Supplier KYC Queue
                </button>
              </div>
            </div>

            {activeQueue === "businesses" ? (
              <div className="flex flex-wrap gap-2">
                {BUSINESS_STATUS_FILTERS.map((f) => (
                  <button
                    key={f.label}
                    type="button"
                    onClick={() => {
                      setStatusFilter(f.value);
                      setBizPage(1);
                    }}
                    className={`border px-3 py-1.5 text-xs uppercase tracking-[0.14em] transition ${
                      statusFilter === f.value
                        ? "border-khushi-charcoal bg-khushi-charcoal text-khushi-ivory"
                        : "border-khushi-beige bg-khushi-white text-khushi-charcoal hover:border-khushi-gold"
                    }`}
                  >
                    {f.label}
                  </button>
                ))}
              </div>
            ) : (
              <div className="flex flex-wrap gap-2">
                {SUPPLIER_STATUS_FILTERS.map((f) => (
                  <button
                    key={f.label}
                    type="button"
                    onClick={() => {
                      setSupplierFilter(f.value);
                      setSupPage(1);
                    }}
                    className={`border px-3 py-1.5 text-xs uppercase tracking-[0.14em] transition ${
                      supplierFilter === f.value
                        ? "border-khushi-charcoal bg-khushi-charcoal text-khushi-ivory"
                        : "border-khushi-beige bg-khushi-white text-khushi-charcoal hover:border-khushi-gold"
                    }`}
                  >
                    {f.label}
                  </button>
                ))}
              </div>
            )}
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
            <div className="border border-khushi-gold/60 bg-khushi-white px-4 py-3 text-sm text-khushi-charcoal">
              {successMessage}
            </div>
          )}

          {activeQueue === "businesses" ? (
            <div className="grid gap-8 lg:grid-cols-3">
              <section className="border border-khushi-beige bg-khushi-white p-6">
                <h2 className="font-serif text-xl font-medium text-khushi-charcoal">
                  Applications ({bizMeta.total})
                </h2>
                {loading ? (
                  <p className="mt-4 text-sm text-khushi-charcoal/70">
                    Loading applications...
                  </p>
                ) : applications.length === 0 ? (
                  <p className="mt-4 text-sm text-khushi-charcoal/70">
                    No applications match this status filter.
                  </p>
                ) : (
                  <ul className="mt-4 space-y-2">
                    {applications.map((app) => (
                      <li key={app.id}>
                        <button
                          type="button"
                          onClick={() => setSelectedId(app.id)}
                          className={`w-full border p-3 text-left transition ${
                            selectedId === app.id
                              ? "border-khushi-charcoal bg-khushi-ivory"
                              : "border-khushi-beige bg-khushi-white hover:border-khushi-gold"
                          }`}
                        >
                          <p className="font-medium text-khushi-charcoal">
                            {app.legal_name}
                          </p>
                          <p className="mt-0.5 text-xs uppercase tracking-wider text-khushi-charcoal/70">
                            {app.account_type} · {app.onboarding_status} ·{" "}
                            {app.document_count ?? 0} docs
                          </p>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
                {bizMeta.total_pages > 1 && (
                  <div className="mt-4 flex items-center justify-between border-t border-khushi-beige pt-3 text-xs text-khushi-charcoal/75">
                    <span>
                      Page {bizMeta.page} of {bizMeta.total_pages}
                    </span>
                    <div className="flex gap-2">
                      <button
                        type="button"
                        disabled={bizMeta.page <= 1}
                        onClick={() => setBizPage((p) => Math.max(1, p - 1))}
                        className="border border-khushi-beige px-2.5 py-1 uppercase tracking-wider disabled:opacity-40"
                      >
                        Prev
                      </button>
                      <button
                        type="button"
                        disabled={bizMeta.page >= bizMeta.total_pages}
                        onClick={() =>
                          setBizPage((p) => Math.min(bizMeta.total_pages, p + 1))
                        }
                        className="border border-khushi-beige px-2.5 py-1 uppercase tracking-wider disabled:opacity-40"
                      >
                        Next
                      </button>
                    </div>
                  </div>
                )}
              </section>

              <section className="border border-khushi-beige bg-khushi-white p-6 lg:col-span-2">
                {business ? (
                  <div className="space-y-6">
                    <div className="border-b border-khushi-beige pb-4">
                      <p className="text-xs uppercase tracking-wider text-khushi-gold">
                        {business.account_type} · {business.onboarding_status}
                      </p>
                      <h2 className="mt-1 font-serif text-2xl font-medium text-khushi-charcoal">
                        {business.legal_name}
                      </h2>
                      <div className="mt-3 grid gap-2 text-xs text-khushi-charcoal/80 sm:grid-cols-2">
                        <p>Registration: {business.registration_number || "—"}</p>
                        <p>Tax ID / GSTIN: {business.tax_id || "—"}</p>
                        <p>Email: {business.contact_email || "—"}</p>
                        <p>Phone: {business.contact_phone || "—"}</p>
                        <p className="sm:col-span-2">
                          Address:{" "}
                          {[
                            business.address_line1,
                            business.address_line2,
                            business.city,
                            business.state,
                            business.postal_code,
                            business.country,
                          ]
                            .filter(Boolean)
                            .join(", ") || "—"}
                        </p>
                      </div>
                    </div>

                    <div>
                      <h3 className="font-serif text-xl text-khushi-charcoal">
                        Submitted Documents
                      </h3>
                      <ul className="mt-3 space-y-2">
                        {(detail.documents || []).map((doc) => (
                          <li
                            key={doc.id}
                            className="flex flex-wrap items-center justify-between gap-2 border border-khushi-beige bg-khushi-ivory/40 px-4 py-3 text-sm"
                          >
                            <div>
                              <p className="font-medium text-khushi-charcoal">
                                {doc.original_filename}
                              </p>
                              <p className="text-[11px] uppercase tracking-wider text-khushi-charcoal/65">
                                {doc.document_type.replace(/_/g, " ")} ·{" "}
                                {doc.review_status}
                              </p>
                            </div>
                            <button
                              type="button"
                              onClick={() => handleViewDocument(doc.id)}
                              className="border border-khushi-gold px-3 py-1.5 text-xs uppercase tracking-[0.14em] text-khushi-charcoal hover:bg-khushi-white"
                            >
                              View Document
                            </button>
                          </li>
                        ))}
                      </ul>
                    </div>

                    {(business.onboarding_status === "submitted" ||
                      business.onboarding_status === "under_review") && (
                      <div className="space-y-4 border-t border-khushi-beige pt-5">
                        <h3 className="font-serif text-xl text-khushi-charcoal">
                          Verification Decision
                        </h3>
                        <textarea
                          rows={3}
                          value={rejectionReason}
                          onChange={(e) => setRejectionReason(e.target.value)}
                          placeholder="Rejection reason (required if rejecting)"
                          className="w-full border border-khushi-beige bg-khushi-ivory/40 p-3 text-sm focus:border-khushi-gold focus:outline-none"
                        />
                        <div className="flex flex-wrap gap-3">
                          {business.onboarding_status === "submitted" && (
                            <button
                              type="button"
                              disabled={reviewing}
                              onClick={() => handleReview("under_review")}
                              className="border border-khushi-gold px-4 py-2 text-xs uppercase tracking-[0.16em] text-khushi-charcoal hover:bg-khushi-ivory disabled:opacity-60"
                            >
                              Mark Under Review
                            </button>
                          )}
                          <button
                            type="button"
                            disabled={reviewing}
                            onClick={() => handleReview("approved")}
                            className="border border-khushi-charcoal bg-khushi-charcoal px-5 py-2 text-xs uppercase tracking-[0.16em] text-khushi-ivory hover:bg-khushi-charcoal/90 disabled:opacity-60"
                          >
                            Approve
                          </button>
                          <button
                            type="button"
                            disabled={reviewing}
                            onClick={() => handleReview("rejected")}
                            className="border border-red-800 px-5 py-2 text-xs uppercase tracking-[0.16em] text-red-900 hover:bg-red-50 disabled:opacity-60"
                          >
                            Reject
                          </button>
                        </div>
                      </div>
                    )}

                    <div className="border-t border-khushi-beige pt-5">
                      <h3 className="font-serif text-xl text-khushi-charcoal">
                        Audit History
                      </h3>
                      <ul className="mt-3 space-y-2 text-xs">
                        {(detail.audit_history || []).map((entry) => (
                          <li
                            key={entry.id}
                            className="border-l-2 border-khushi-gold py-0.5 pl-3"
                          >
                            <span className="font-medium uppercase tracking-wider text-khushi-charcoal">
                              {entry.action.replace(/_/g, " ")}
                            </span>{" "}
                            — {entry.actor_email || "System"} (
                            {new Date(entry.created_at).toLocaleString()})
                          </li>
                        ))}
                      </ul>
                    </div>
                  </div>
                ) : (
                  <p className="text-sm text-khushi-charcoal/70">
                    Select an application to inspect its business profile,
                    documents, and audit trail.
                  </p>
                )}
              </section>
            </div>
          ) : (
            <div className="grid gap-8 lg:grid-cols-3">
              <section className="border border-khushi-beige bg-khushi-white p-6">
                <h2 className="font-serif text-xl font-medium text-khushi-charcoal">
                  Suppliers ({supMeta.total})
                </h2>
                {loading ? (
                  <p className="mt-4 text-sm text-khushi-charcoal/70">
                    Loading supplier profiles...
                  </p>
                ) : suppliers.length === 0 ? (
                  <p className="mt-4 text-sm text-khushi-charcoal/70">
                    No suppliers match this verification status.
                  </p>
                ) : (
                  <ul className="mt-4 space-y-2">
                    {suppliers.map((sup) => (
                      <li key={sup.id}>
                        <button
                          type="button"
                          onClick={() => setSelectedSupplierId(sup.id)}
                          className={`w-full border p-3 text-left transition ${
                            selectedSupplierId === sup.id
                              ? "border-khushi-charcoal bg-khushi-ivory"
                              : "border-khushi-beige bg-khushi-white hover:border-khushi-gold"
                          }`}
                        >
                          <p className="font-medium text-khushi-charcoal">
                            {sup.display_name}
                          </p>
                          <p className="mt-0.5 text-xs uppercase tracking-wider text-khushi-charcoal/70">
                            {sup.legal_name} · {sup.verification_status} ·{" "}
                            {sup.document_count ?? 0} docs
                          </p>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
                {supMeta.total_pages > 1 && (
                  <div className="mt-4 flex items-center justify-between border-t border-khushi-beige pt-3 text-xs text-khushi-charcoal/75">
                    <span>
                      Page {supMeta.page} of {supMeta.total_pages}
                    </span>
                    <div className="flex gap-2">
                      <button
                        type="button"
                        disabled={supMeta.page <= 1}
                        onClick={() => setSupPage((p) => Math.max(1, p - 1))}
                        className="border border-khushi-beige px-2.5 py-1 uppercase tracking-wider disabled:opacity-40"
                      >
                        Prev
                      </button>
                      <button
                        type="button"
                        disabled={supMeta.page >= supMeta.total_pages}
                        onClick={() =>
                          setSupPage((p) => Math.min(supMeta.total_pages, p + 1))
                        }
                        className="border border-khushi-beige px-2.5 py-1 uppercase tracking-wider disabled:opacity-40"
                      >
                        Next
                      </button>
                    </div>
                  </div>
                )}
              </section>

              <section className="border border-khushi-beige bg-khushi-white p-6 lg:col-span-2">
                {supplier ? (
                  <div className="space-y-6">
                    <div className="border-b border-khushi-beige pb-4">
                      <p className="text-xs uppercase tracking-wider text-khushi-gold">
                        {supplier.legal_name} · {supplier.verification_status}
                      </p>
                      <h2 className="mt-1 font-serif text-2xl font-medium text-khushi-charcoal">
                        {supplier.display_name}
                      </h2>
                      <div className="mt-3 grid gap-2 text-xs text-khushi-charcoal/80 sm:grid-cols-2">
                        <p>Registration: {supplier.registration_number || "—"}</p>
                        <p>Tax ID / GSTIN: {supplier.tax_id || "—"}</p>
                        <p>Email: {supplier.contact_email || "—"}</p>
                        <p>Phone: {supplier.contact_phone || "—"}</p>
                        <p>Hub / City: {supplier.origin_hub || supplier.city || "—"}</p>
                        <p>
                          Membership:{" "}
                          {[
                            supplier.trade_membership_body,
                            supplier.trade_membership_number,
                          ]
                            .filter(Boolean)
                            .join(" · ") || "—"}
                        </p>
                      </div>
                    </div>

                    <div>
                      <h3 className="font-serif text-xl text-khushi-charcoal">
                        Supplier KYC Documents
                      </h3>
                      <ul className="mt-3 space-y-2">
                        {(supplierDetail.documents || []).map((doc) => (
                          <li
                            key={doc.id}
                            className="flex flex-wrap items-center justify-between gap-2 border border-khushi-beige bg-khushi-ivory/40 px-4 py-3 text-sm"
                          >
                            <div>
                              <p className="font-medium text-khushi-charcoal">
                                {doc.original_filename}
                              </p>
                              <p className="text-[11px] uppercase tracking-wider text-khushi-charcoal/65">
                                {doc.document_type.replace(/_/g, " ")} ·{" "}
                                {doc.review_status}
                              </p>
                            </div>
                            <button
                              type="button"
                              onClick={() => handleViewSupplierDocument(doc.id)}
                              className="border border-khushi-gold px-3 py-1.5 text-xs uppercase tracking-[0.14em] text-khushi-charcoal hover:bg-khushi-white"
                            >
                              View KYC Document
                            </button>
                          </li>
                        ))}
                      </ul>
                    </div>

                    <div className="space-y-4 border-t border-khushi-beige pt-5">
                      <h3 className="font-serif text-xl text-khushi-charcoal">
                        Supplier Verification Decision
                      </h3>
                      <textarea
                        rows={3}
                        value={supplierReason}
                        onChange={(e) => setSupplierReason(e.target.value)}
                        placeholder="Status reason (required when rejecting or suspending)"
                        className="w-full border border-khushi-beige bg-khushi-ivory/40 p-3 text-sm focus:border-khushi-gold focus:outline-none"
                      />
                      <div className="flex flex-wrap gap-3">
                        <button
                          type="button"
                          disabled={reviewing}
                          onClick={() => handleSupplierReview("approved")}
                          className="border border-khushi-charcoal bg-khushi-charcoal px-5 py-2 text-xs uppercase tracking-[0.16em] text-khushi-ivory hover:bg-khushi-charcoal/90 disabled:opacity-60"
                        >
                          Approve Supplier
                        </button>
                        <button
                          type="button"
                          disabled={reviewing}
                          onClick={() => handleSupplierReview("rejected")}
                          className="border border-red-800 px-5 py-2 text-xs uppercase tracking-[0.16em] text-red-900 hover:bg-red-50 disabled:opacity-60"
                        >
                          Reject Supplier
                        </button>
                        <button
                          type="button"
                          disabled={reviewing}
                          onClick={() => handleSupplierReview("suspended")}
                          className="border border-amber-700 px-5 py-2 text-xs uppercase tracking-[0.16em] text-amber-900 hover:bg-amber-50 disabled:opacity-60"
                        >
                          Suspend Supplier
                        </button>
                      </div>
                    </div>

                    <div className="border-t border-khushi-beige pt-5">
                      <h3 className="font-serif text-xl text-khushi-charcoal">
                        Audit History
                      </h3>
                      <ul className="mt-3 space-y-2 text-xs">
                        {(supplierDetail.audit_history || []).map((entry) => (
                          <li
                            key={entry.id}
                            className="border-l-2 border-khushi-gold py-0.5 pl-3"
                          >
                            <span className="font-medium uppercase tracking-wider text-khushi-charcoal">
                              {entry.action.replace(/_/g, " ")}
                            </span>{" "}
                            — {entry.actor_email || "System"} (
                            {new Date(entry.created_at).toLocaleString()})
                          </li>
                        ))}
                      </ul>
                    </div>
                  </div>
                ) : (
                  <p className="text-sm text-khushi-charcoal/70">
                    Select a supplier application to inspect its profile, KYC
                    documents, and audit history.
                  </p>
                )}
              </section>
            </div>
          )}
        </div>
      </main>

      <SiteFooter />
    </div>
  );
}
