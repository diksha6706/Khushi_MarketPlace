"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { useAuth } from "@/context/AuthContext";

const DOCUMENT_TYPES = [
  { value: "business_registration", label: "Business Registration Certificate" },
  { value: "tax_certificate", label: "Tax / GST Registration Certificate" },
  { value: "authorized_signatory_id", label: "Authorized Signatory ID Proof" },
  { value: "address_proof", label: "Registered Address Proof" },
  { value: "other", label: "Other Supporting Document" },
];

function StatusPill({ status }) {
  const styles = {
    draft: "border-khushi-beige bg-khushi-ivory text-khushi-charcoal",
    submitted: "border-khushi-gold bg-khushi-ivory text-khushi-charcoal",
    under_review: "border-amber-400 bg-amber-50 text-amber-900",
    approved: "border-emerald-500 bg-emerald-50 text-emerald-900",
    rejected: "border-red-400 bg-red-50 text-red-900",
    pending: "border-khushi-beige bg-khushi-ivory text-khushi-charcoal",
  };
  return (
    <span
      className={`inline-block border px-2.5 py-0.5 text-[11px] uppercase tracking-[0.14em] ${
        styles[status] || styles.draft
      }`}
    >
      {status.replace("_", " ")}
    </span>
  );
}

function OnboardingWorkspace() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const requestedBizId = searchParams.get("businessId");

  const { initializing, isAuthenticated, authFetch } = useAuth();

  const [businesses, setBusinesses] = useState([]);
  const [selectedBizId, setSelectedBizId] = useState(requestedBizId || "");
  const [detail, setDetail] = useState(null);
  const [form, setForm] = useState({
    legal_name: "",
    trade_name: "",
    registration_number: "",
    tax_id: "",
    contact_email: "",
    contact_phone: "",
    website: "",
    address_line1: "",
    address_line2: "",
    city: "",
    state: "",
    postal_code: "",
    country: "IN",
  });

  const [docType, setDocType] = useState("business_registration");
  const [selectedFile, setSelectedFile] = useState(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState("");
  const [successMessage, setSuccessMessage] = useState("");

  useEffect(() => {
    if (!initializing && !isAuthenticated) {
      router.push("/auth/login");
    }
  }, [initializing, isAuthenticated, router]);

  const loadBusinesses = useCallback(async () => {
    setLoading(true);
    try {
      const list = await authFetch("/businesses");
      setBusinesses(list);
      if (list.length > 0) {
        const match =
          list.find((b) => b.id === requestedBizId) ||
          list.find((b) => b.id === selectedBizId) ||
          list[0];
        setSelectedBizId(match.id);
      } else {
        setDetail(null);
      }
    } catch (err) {
      setErrorMessage(err.message || "Failed to load businesses.");
    } finally {
      setLoading(false);
    }
  }, [authFetch, requestedBizId, selectedBizId]);

  const loadDetail = useCallback(
    async (businessId) => {
      if (!businessId) return;
      try {
        const data = await authFetch(`/businesses/${businessId}/onboarding`);
        setDetail(data);
        const b = data.business;
        setForm({
          legal_name: b.legal_name || "",
          trade_name: b.trade_name || "",
          registration_number: b.registration_number || "",
          tax_id: b.tax_id || "",
          contact_email: b.contact_email || "",
          contact_phone: b.contact_phone || "",
          website: b.website || "",
          address_line1: b.address_line1 || "",
          address_line2: b.address_line2 || "",
          city: b.city || "",
          state: b.state || "",
          postal_code: b.postal_code || "",
          country: b.country || "IN",
        });
      } catch (err) {
        setErrorMessage(err.message || "Failed to load onboarding details.");
      }
    },
    [authFetch]
  );

  useEffect(() => {
    if (isAuthenticated) {
      loadBusinesses();
    }
  }, [isAuthenticated, loadBusinesses]);

  useEffect(() => {
    if (isAuthenticated && selectedBizId) {
      loadDetail(selectedBizId);
    }
  }, [isAuthenticated, selectedBizId, loadDetail]);

  const business = detail?.business || null;
  const isEditable =
    business &&
    (business.onboarding_status === "draft" ||
      business.onboarding_status === "rejected");
  const canEditFields =
    isEditable &&
    (business?.my_role === "owner" || business?.my_role === "manager");
  const canSubmit = isEditable && business?.my_role === "owner";

  async function handleSaveProfile(event) {
    event.preventDefault();
    if (!business) return;
    setSaving(true);
    setErrorMessage("");
    setSuccessMessage("");
    try {
      await authFetch(`/businesses/${business.id}/onboarding`, {
        method: "PATCH",
        body: {
          ...form,
          contact_email: form.contact_email || null,
        },
      });
      setSuccessMessage("Business onboarding profile saved.");
      await loadDetail(business.id);
    } catch (err) {
      setErrorMessage(err.message || "Failed to save onboarding details.");
    } finally {
      setSaving(false);
    }
  }

  async function handleUploadDocument(event) {
    event.preventDefault();
    if (!business || !selectedFile) {
      setErrorMessage("Please select a PDF, PNG, or JPEG file to upload.");
      return;
    }

    setUploading(true);
    setErrorMessage("");
    setSuccessMessage("");
    try {
      const formData = new FormData();
      formData.append("document_type", docType);
      formData.append("file", selectedFile);

      await authFetch(`/businesses/${business.id}/documents`, {
        method: "POST",
        body: formData,
      });
      setSelectedFile(null);
      setSuccessMessage("Document encrypted and stored privately.");
      await loadDetail(business.id);
    } catch (err) {
      setErrorMessage(err.message || "Document upload failed.");
    } finally {
      setUploading(false);
    }
  }

  async function handleViewDocument(documentId) {
    setErrorMessage("");
    try {
      const res = await authFetch(`/documents/${documentId}/download-url`);
      window.open(res.download_url, "_blank", "noopener,noreferrer");
    } catch (err) {
      setErrorMessage(err.message || "Unable to generate download link.");
    }
  }

  async function handleDeleteDocument(documentId) {
    if (!business) return;
    setErrorMessage("");
    setSuccessMessage("");
    try {
      await authFetch(`/businesses/${business.id}/documents/${documentId}`, {
        method: "DELETE",
      });
      setSuccessMessage("Document removed.");
      await loadDetail(business.id);
    } catch (err) {
      setErrorMessage(err.message || "Unable to remove document.");
    }
  }

  async function handleSubmitApplication() {
    if (!business) return;
    setSubmitting(true);
    setErrorMessage("");
    setSuccessMessage("");
    try {
      await authFetch(`/businesses/${business.id}/onboarding/submit`, {
        method: "POST",
      });
      setSuccessMessage("Application submitted for admin verification.");
      await loadDetail(business.id);
    } catch (err) {
      setErrorMessage(err.message || "Unable to submit onboarding application.");
    } finally {
      setSubmitting(false);
    }
  }

  if (initializing || loading) {
    return (
      <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-khushi-charcoal/70">
        Loading onboarding workspace...
      </div>
    );
  }

  if (businesses.length === 0) {
    return (
      <div className="mx-auto max-w-3xl border border-khushi-beige bg-khushi-white p-10 text-center">
        <h1 className="font-serif text-3xl text-khushi-charcoal">
          No Business Account Found
        </h1>
        <p className="mt-3 text-sm text-khushi-charcoal/75">
          Create a business account in your Account Overview first, then return
          here to complete onboarding and upload verification documents.
        </p>
        <Link
          href="/account"
          className="mt-6 inline-block border border-khushi-charcoal bg-khushi-charcoal px-6 py-3 text-xs uppercase tracking-[0.18em] text-khushi-ivory"
        >
          Go to Account Overview
        </Link>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-6xl space-y-8">
      <section className="flex flex-col justify-between gap-4 border border-khushi-beige bg-khushi-white p-8 sm:flex-row sm:items-center">
        <div>
          <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
            Business Onboarding &amp; KYC
          </p>
          <h1 className="mt-1 font-serif text-3xl font-medium text-khushi-charcoal">
            {business?.legal_name}
          </h1>
          <div className="mt-2 flex flex-wrap items-center gap-3 text-xs text-khushi-charcoal/75">
            {business && <StatusPill status={business.onboarding_status} />}
            <span className="uppercase tracking-wider">
              {business?.account_type} · Your role: {business?.my_role}
            </span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          {businesses.length > 1 && (
            <select
              value={selectedBizId}
              onChange={(e) => setSelectedBizId(e.target.value)}
              className="border border-khushi-beige bg-khushi-ivory px-3 py-2 text-sm"
            >
              {businesses.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.legal_name}
                </option>
              ))}
            </select>
          )}
          {canSubmit && (
            <button
              type="button"
              disabled={submitting}
              onClick={handleSubmitApplication}
              className="border border-khushi-charcoal bg-khushi-charcoal px-5 py-2.5 text-xs uppercase tracking-[0.18em] text-khushi-ivory transition hover:bg-khushi-charcoal/90 disabled:opacity-60"
            >
              {submitting ? "Submitting..." : "Submit for Verification"}
            </button>
          )}
        </div>
      </section>

      {business?.onboarding_status === "rejected" && business.rejection_reason && (
        <div
          role="alert"
          className="border border-red-300 bg-red-50 px-5 py-4 text-sm text-red-950"
        >
          <p className="text-xs font-semibold uppercase tracking-wider">
            Application Rejected — Action Required
          </p>
          <p className="mt-1">{business.rejection_reason}</p>
        </div>
      )}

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

      <div className="grid gap-8 lg:grid-cols-5">
        <form
          onSubmit={handleSaveProfile}
          className="space-y-4 border border-khushi-beige bg-khushi-white p-6 lg:col-span-3"
        >
          <h2 className="font-serif text-2xl font-medium text-khushi-charcoal">
            Business Details &amp; Contact Information
          </h2>

          <div className="grid gap-4 sm:grid-cols-2">
            {[
              { name: "legal_name", label: "Legal Business Name *" },
              { name: "trade_name", label: "Trade Name" },
              { name: "registration_number", label: "Registration Number *" },
              { name: "tax_id", label: "Tax ID / GSTIN *" },
              { name: "contact_email", label: "Contact Email *" },
              { name: "contact_phone", label: "Contact Phone *" },
              { name: "website", label: "Website" },
              { name: "country", label: "Country (2-letter ISO) *" },
              { name: "address_line1", label: "Address Line 1 *" },
              { name: "address_line2", label: "Address Line 2" },
              { name: "city", label: "City *" },
              { name: "state", label: "State / Province" },
              { name: "postal_code", label: "Postal Code *" },
            ].map((field) => (
              <div key={field.name}>
                <label className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75">
                  {field.label}
                </label>
                <input
                  type="text"
                  disabled={!canEditFields}
                  value={form[field.name]}
                  onChange={(e) =>
                    setForm((prev) => ({
                      ...prev,
                      [field.name]: e.target.value,
                    }))
                  }
                  className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm text-khushi-charcoal focus:border-khushi-gold focus:outline-none disabled:opacity-65"
                />
              </div>
            ))}
          </div>

          {canEditFields && (
            <button
              type="submit"
              disabled={saving}
              className="border border-khushi-charcoal bg-khushi-charcoal px-6 py-2.5 text-xs uppercase tracking-[0.18em] text-khushi-ivory transition hover:bg-khushi-charcoal/90 disabled:opacity-60"
            >
              {saving ? "Saving..." : "Save Profile"}
            </button>
          )}
        </form>

        <div className="space-y-6 lg:col-span-2">
          <section className="border border-khushi-beige bg-khushi-white p-6">
            <h2 className="font-serif text-2xl font-medium text-khushi-charcoal">
              Private Documents
            </h2>
            <p className="mt-1 text-xs text-khushi-charcoal/70">
              Accepted formats: PDF, PNG, JPEG (max 10 MB). Stored privately and
              accessed via time-limited signed URLs.
            </p>

            {canEditFields && (
              <form
                onSubmit={handleUploadDocument}
                className="mt-4 space-y-3 border-b border-khushi-beige pb-5"
              >
                <select
                  value={docType}
                  onChange={(e) => setDocType(e.target.value)}
                  className="w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
                >
                  {DOCUMENT_TYPES.map((dt) => (
                    <option key={dt.value} value={dt.value}>
                      {dt.label}
                    </option>
                  ))}
                </select>
                <input
                  type="file"
                  accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg"
                  onChange={(e) =>
                    setSelectedFile(e.target.files?.[0] || null)
                  }
                  className="block w-full text-xs text-khushi-charcoal"
                />
                <button
                  type="submit"
                  disabled={uploading}
                  className="w-full border border-khushi-gold px-4 py-2 text-xs uppercase tracking-[0.16em] text-khushi-charcoal transition hover:bg-khushi-ivory disabled:opacity-60"
                >
                  {uploading ? "Uploading..." : "Upload Document"}
                </button>
              </form>
            )}

            <ul className="mt-4 space-y-3">
              {(detail?.documents || []).length === 0 ? (
                <li className="text-sm text-khushi-charcoal/65">
                  No documents uploaded yet.
                </li>
              ) : (
                detail.documents.map((doc) => (
                  <li
                    key={doc.id}
                    className="border border-khushi-beige bg-khushi-ivory/40 p-3 text-sm"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <p className="font-medium text-khushi-charcoal">
                          {doc.original_filename}
                        </p>
                        <p className="text-[11px] uppercase tracking-wider text-khushi-charcoal/65">
                          {doc.document_type.replace(/_/g, " ")} ·{" "}
                          {Math.ceil(doc.file_size_bytes / 1024)} KB
                        </p>
                      </div>
                      <StatusPill status={doc.review_status} />
                    </div>
                    <div className="mt-2 flex items-center gap-4 text-xs">
                      <button
                        type="button"
                        onClick={() => handleViewDocument(doc.id)}
                        className="underline decoration-khushi-gold underline-offset-4 hover:text-khushi-gold"
                      >
                        Open Signed Link
                      </button>
                      {canEditFields && (
                        <button
                          type="button"
                          onClick={() => handleDeleteDocument(doc.id)}
                          className="text-red-800 underline underline-offset-4"
                        >
                          Remove
                        </button>
                      )}
                    </div>
                  </li>
                ))
              )}
            </ul>
          </section>

          <section className="border border-khushi-beige bg-khushi-white p-6">
            <h2 className="font-serif text-xl font-medium text-khushi-charcoal">
              Audit History
            </h2>
            <ul className="mt-3 space-y-2.5 text-xs">
              {(detail?.audit_history || []).map((entry) => (
                <li
                  key={entry.id}
                  className="border-l-2 border-khushi-gold pl-3 py-0.5"
                >
                  <p className="font-medium uppercase tracking-wider text-khushi-charcoal">
                    {entry.action.replace(/_/g, " ")}
                  </p>
                  <p className="text-khushi-charcoal/65">
                    {entry.actor_email || "System"} ·{" "}
                    {new Date(entry.created_at).toLocaleString()}
                  </p>
                </li>
              ))}
            </ul>
          </section>
        </div>
      </div>
    </div>
  );
}

export default function BusinessOnboardingPage() {
  return (
    <div className="flex min-h-screen flex-col">
      <SiteHeader />
      <main className="flex-1 bg-khushi-ivory px-6 py-12">
        <Suspense
          fallback={
            <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-khushi-charcoal/70">
              Loading onboarding...
            </div>
          }
        >
          <OnboardingWorkspace />
        </Suspense>
      </main>
      <SiteFooter />
    </div>
  );
}
