"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { useAuth } from "@/context/AuthContext";

const STATUS_FILTERS = [
  { value: "", label: "All" },
  { value: "submitted", label: "Submitted" },
  { value: "under_review", label: "Under Review" },
  { value: "approved", label: "Approved" },
  { value: "rejected", label: "Rejected" },
];

export default function AdminVerificationsPage() {
  const router = useRouter();
  const { user, initializing, isAuthenticated, authFetch } = useAuth();

  const [statusFilter, setStatusFilter] = useState("submitted");
  const [applications, setApplications] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [detail, setDetail] = useState(null);
  const [rejectionReason, setRejectionReason] = useState("");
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
      const qs = statusFilter
        ? `?onboarding_status=${encodeURIComponent(statusFilter)}`
        : "";
      const list = await authFetch(`/admin/businesses${qs}`);
      setApplications(list);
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
  }, [authFetch, statusFilter]);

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

  useEffect(() => {
    if (isAuthenticated && user?.role === "admin") {
      loadApplications();
    } else if (!initializing) {
      setLoading(false);
    }
  }, [isAuthenticated, user, initializing, loadApplications]);

  useEffect(() => {
    if (isAuthenticated && user?.role === "admin" && selectedId) {
      loadDetail(selectedId);
    }
  }, [isAuthenticated, user, selectedId, loadDetail]);

  async function handleViewDocument(documentId) {
    setErrorMessage("");
    try {
      const res = await authFetch(`/documents/${documentId}/download-url`);
      window.open(res.download_url, "_blank", "noopener,noreferrer");
    } catch (err) {
      setErrorMessage(err.message || "Unable to open document.");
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

  if (initializing) {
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
                Business Verification Queue
              </h1>
            </div>

            <div className="flex flex-wrap gap-2">
              {STATUS_FILTERS.map((f) => (
                <button
                  key={f.label}
                  type="button"
                  onClick={() => setStatusFilter(f.value)}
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

          <div className="grid gap-8 lg:grid-cols-3">
            <section className="border border-khushi-beige bg-khushi-white p-6">
              <h2 className="font-serif text-xl font-medium text-khushi-charcoal">
                Applications ({applications.length})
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
                          className="flex items-center justify-between border border-khushi-beige bg-khushi-ivory/40 px-4 py-3 text-sm"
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
                          className="border-l-2 border-khushi-gold pl-3 py-0.5"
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
        </div>
      </main>

      <SiteFooter />
    </div>
  );
}
