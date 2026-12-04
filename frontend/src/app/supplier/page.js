"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { useAuth } from "@/context/AuthContext";

const KYC_DOCUMENT_TYPES = [
  { value: "trade_license", label: "Trade / Export License" },
  { value: "gem_association_membership", label: "Gem & Jewellery Association Membership (GJEPC / BDB)" },
  { value: "gst_pan_kyc", label: "GST / PAN Tax KYC" },
  { value: "beneficial_owner_id", label: "Beneficial Owner / Director ID" },
  { value: "bank_account_letter", label: "Bank Account Verification Letter" },
  { value: "other_kyc", label: "Other Supporting KYC Document" },
];

const INITIAL_FORM = {
  display_name: "",
  years_in_business: "",
  origin_hub: "",
  specialties: "",
  trade_membership_body: "",
  trade_membership_number: "",
  kyc_summary_notes: "",
  registration_number: "",
  tax_id: "",
  contact_email: "",
  contact_phone: "",
  address_line1: "",
  city: "",
  state: "",
  postal_code: "",
};

function StatusBadge({ status, submittedAt }) {
  const effectiveLabel =
    status === "not_created"
      ? "Profile Not Created"
      : status === "pending" && submittedAt
        ? "Submitted · Pending Review"
        : status === "pending"
          ? "Draft · Not Submitted"
          : status.replace("_", " ");

  const toneMap = {
    not_created: "border-khushi-beige bg-khushi-ivory text-khushi-charcoal/80",
    pending: submittedAt
      ? "border-khushi-gold bg-khushi-ivory text-khushi-charcoal"
      : "border-khushi-beige bg-khushi-ivory text-khushi-charcoal",
    approved: "border-emerald-500 bg-emerald-50 text-emerald-900",
    rejected: "border-red-400 bg-red-50 text-red-900",
    suspended: "border-red-600 bg-red-100 text-red-950",
  };

  return (
    <span
      className={`inline-block border px-2.5 py-0.5 text-[11px] uppercase tracking-[0.14em] ${
        toneMap[status] || toneMap.pending
      }`}
    >
      {effectiveLabel}
    </span>
  );
}

function SupplierVerificationWorkspace() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const requestedBizId = searchParams.get("businessId");

  const { user, initializing, isAuthenticated, authFetch } = useAuth();

  const [supplierBusinesses, setSupplierBusinesses] = useState([]);
  const [selectedBizId, setSelectedBizId] = useState(requestedBizId || "");
  const [detail, setDetail] = useState(null);
  const [profileMissing, setProfileMissing] = useState(false);
  const [form, setForm] = useState(INITIAL_FORM);

  const [docType, setDocType] = useState("trade_license");
  const [selectedFile, setSelectedFile] = useState(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState("");
  const [successMessage, setSuccessMessage] = useState("");
  const [warningMessage, setWarningMessage] = useState("");

  useEffect(() => {
    if (!initializing && !isAuthenticated) {
      router.push("/auth/login");
    }
  }, [initializing, isAuthenticated, router]);

  const loadBusinesses = useCallback(async () => {
    setLoading(true);
    setErrorMessage("");
    try {
      const list = await authFetch("/businesses");
      const suppliersOnly = list.filter((b) => b.account_type === "supplier");
      setSupplierBusinesses(suppliersOnly);
      if (suppliersOnly.length > 0) {
        const match =
          suppliersOnly.find((b) => b.id === requestedBizId) ||
          suppliersOnly.find((b) => b.id === selectedBizId) ||
          suppliersOnly[0];
        setSelectedBizId(match.id);
      } else {
        setDetail(null);
        setProfileMissing(false);
      }
    } catch (err) {
      setErrorMessage(err.message || "Unable to load supplier businesses.");
    } finally {
      setLoading(false);
    }
  }, [authFetch, requestedBizId, selectedBizId]);

  const loadSupplierDetail = useCallback(
    async (business) => {
      if (!business) return;
      setErrorMessage("");
      try {
        const data = await authFetch(
          `/suppliers/businesses/${business.id}/profile`
        );
        setDetail(data);
        setProfileMissing(false);
        const s = data.supplier;
        setForm({
          display_name: s.display_name || "",
          years_in_business:
            s.years_in_business !== null && s.years_in_business !== undefined
              ? String(s.years_in_business)
              : "",
          origin_hub: s.origin_hub || "",
          specialties: s.specialties || "",
          trade_membership_body: s.trade_membership_body || "",
          trade_membership_number: s.trade_membership_number || "",
          kyc_summary_notes: s.kyc_summary_notes || "",
          registration_number: s.registration_number || "",
          tax_id: s.tax_id || "",
          contact_email: s.contact_email || "",
          contact_phone: s.contact_phone || "",
          address_line1: s.address_line1 || "",
          city: s.city || "",
          state: s.state || "",
          postal_code: s.postal_code || "",
        });
      } catch (err) {
        if (err.status === 404) {
          setDetail(null);
          setProfileMissing(true);
          setForm({
            ...INITIAL_FORM,
            display_name: business.trade_name || business.legal_name || "",
            registration_number: business.registration_number || "",
            tax_id: business.tax_id || "",
            contact_email: business.contact_email || "",
            contact_phone: business.contact_phone || "",
            address_line1: business.address_line1 || "",
            city: business.city || "",
            state: business.state || "",
            postal_code: business.postal_code || "",
          });
        } else {
          setErrorMessage(err.message || "Failed to load supplier profile.");
        }
      }
    },
    [authFetch]
  );

  useEffect(() => {
    if (isAuthenticated) {
      loadBusinesses();
    }
  }, [isAuthenticated, loadBusinesses]);

  const selectedBiz =
    supplierBusinesses.find((b) => b.id === selectedBizId) || null;

  useEffect(() => {
    if (isAuthenticated && selectedBiz) {
      loadSupplierDetail(selectedBiz);
    }
  }, [isAuthenticated, selectedBiz, loadSupplierDetail]);

  const supplier = detail?.supplier || null;
  const isLocked =
    supplier !== null &&
    (supplier.verification_status === "approved" ||
      supplier.verification_status === "suspended" ||
      (supplier.verification_status === "pending" &&
        Boolean(supplier.submitted_at)));

  const canEdit =
    Boolean(selectedBiz) &&
    !isLocked &&
    (selectedBiz?.my_role === "owner" || selectedBiz?.my_role === "manager");
  const canSubmit =
    Boolean(selectedBiz) &&
    supplier !== null &&
    !isLocked &&
    selectedBiz?.my_role === "owner";
  const canAccessDocs =
    Boolean(selectedBiz) &&
    (selectedBiz?.my_role === "owner" || selectedBiz?.my_role === "manager") &&
    supplier?.verification_status !== "suspended";

  async function handleSaveProfile(event) {
    event.preventDefault();
    if (!selectedBiz) return;
    if (form.display_name.trim().length < 2) {
      setErrorMessage("Supplier display name must be at least 2 characters.");
      return;
    }

    setSaving(true);
    setErrorMessage("");
    setSuccessMessage("");
    setWarningMessage("");
    try {
      const yearsVal = form.years_in_business.trim();
      await authFetch(`/suppliers/businesses/${selectedBiz.id}/profile`, {
        method: "PUT",
        body: {
          display_name: form.display_name.trim(),
          years_in_business: yearsVal ? Number(yearsVal) : null,
          origin_hub: form.origin_hub.trim() || null,
          specialties: form.specialties.trim() || null,
          trade_membership_body: form.trade_membership_body.trim() || null,
          trade_membership_number: form.trade_membership_number.trim() || null,
          kyc_summary_notes: form.kyc_summary_notes.trim() || null,
          registration_number: form.registration_number.trim() || null,
          tax_id: form.tax_id.trim() || null,
          contact_email: form.contact_email.trim() || null,
          contact_phone: form.contact_phone.trim() || null,
          address_line1: form.address_line1.trim() || null,
          city: form.city.trim() || null,
          state: form.state.trim() || null,
          postal_code: form.postal_code.trim() || null,
        },
      });
      setSuccessMessage("Supplier verification profile saved.");
      await loadSupplierDetail(selectedBiz);
    } catch (err) {
      setErrorMessage(err.message || "Failed to save supplier profile.");
    } finally {
      setSaving(false);
    }
  }

  async function handleUploadKyc(event) {
    event.preventDefault();
    if (!selectedBiz || !selectedFile) {
      setErrorMessage("Please choose a PDF, PNG, or JPEG file to upload.");
      return;
    }

    setUploading(true);
    setErrorMessage("");
    setSuccessMessage("");
    setWarningMessage("");
    try {
      const formData = new FormData();
      formData.append("document_type", docType);
      formData.append("file", selectedFile);

      await authFetch(`/suppliers/businesses/${selectedBiz.id}/documents`, {
        method: "POST",
        body: formData,
      });
      setSelectedFile(null);
      setSuccessMessage("KYC document encrypted and stored privately.");
      await loadSupplierDetail(selectedBiz);
    } catch (err) {
      setErrorMessage(err.message || "Failed to upload KYC document.");
    } finally {
      setUploading(false);
    }
  }

  async function handleViewKyc(documentId) {
    setErrorMessage("");
    try {
      const res = await authFetch(
        `/suppliers/documents/${documentId}/download-url`
      );
      window.open(res.download_url, "_blank", "noopener,noreferrer");
    } catch (err) {
      setErrorMessage(err.message || "Unable to open KYC document link.");
    }
  }

  async function handleDeleteKyc(documentId) {
    if (!selectedBiz) return;
    setErrorMessage("");
    setSuccessMessage("");
    setWarningMessage("");
    try {
      const res = await authFetch(
        `/suppliers/businesses/${selectedBiz.id}/documents/${documentId}`,
        { method: "DELETE" }
      );
      if (res && res.storage_deleted === false) {
        setWarningMessage(
          res.warning ||
            "Document removed from database, but storage cleanup is pending."
        );
      } else {
        setSuccessMessage("KYC document removed.");
      }
      await loadSupplierDetail(selectedBiz);
    } catch (err) {
      setErrorMessage(err.message || "Unable to delete KYC document.");
    }
  }

  async function handleSubmitVerification() {
    if (!selectedBiz) return;
    setSubmitting(true);
    setErrorMessage("");
    setSuccessMessage("");
    setWarningMessage("");
    try {
      await authFetch(`/suppliers/businesses/${selectedBiz.id}/submit`, {
        method: "POST",
      });
      setSuccessMessage(
        "Supplier verification submitted for administrator review."
      );
      await loadSupplierDetail(selectedBiz);
    } catch (err) {
      setErrorMessage(
        err.message || "Unable to submit supplier verification."
      );
    } finally {
      setSubmitting(false);
    }
  }

  if (initializing || loading) {
    return (
      <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-khushi-charcoal/70">
        Loading supplier verification portal...
      </div>
    );
  }

  if (isAuthenticated && user?.role !== "supplier" && supplierBusinesses.length === 0) {
    return (
      <div className="mx-auto max-w-3xl border border-khushi-beige bg-khushi-white p-10 text-center">
        <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
          Supplier Access Only
        </p>
        <h1 className="mt-2 font-serif text-3xl text-khushi-charcoal">
          Supplier Account Required
        </h1>
        <p className="mt-3 text-sm text-khushi-charcoal/75">
          The Supplier Verification Portal is restricted to registered supplier
          houses and authorized team members.
        </p>
        <Link
          href="/account"
          className="mt-6 inline-block border border-khushi-charcoal bg-khushi-charcoal px-6 py-3 text-xs uppercase tracking-[0.18em] text-khushi-ivory"
        >
          Return to Account
        </Link>
      </div>
    );
  }

  if (supplierBusinesses.length === 0) {
    return (
      <div className="mx-auto max-w-3xl border border-khushi-beige bg-khushi-white p-10 text-center">
        <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
          Supplier Portal
        </p>
        <h1 className="mt-2 font-serif text-3xl text-khushi-charcoal">
          No Supplier Business Account Found
        </h1>
        <p className="mt-3 text-sm text-khushi-charcoal/75">
          Create a supplier business account from your Account Overview first,
          then return here to complete supplier KYC verification.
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
            Supplier Governance &amp; KYC
          </p>
          <h1 className="mt-1 font-serif text-3xl font-medium text-khushi-charcoal">
            {supplier?.display_name || selectedBiz?.legal_name}
          </h1>
          <div className="mt-2 flex flex-wrap items-center gap-3 text-xs text-khushi-charcoal/75">
            <StatusBadge
              status={supplier?.verification_status || "not_created"}
              submittedAt={supplier?.submitted_at}
            />
            <span className="uppercase tracking-wider">
              {selectedBiz?.legal_name} · Role: {selectedBiz?.my_role}
            </span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          {supplierBusinesses.length > 1 && (
            <select
              aria-label="Select supplier business"
              value={selectedBizId}
              onChange={(e) => setSelectedBizId(e.target.value)}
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
            href={`/supplier/inventory?businessId=${selectedBiz?.id}`}
            className="border border-khushi-gold px-4 py-2.5 text-xs uppercase tracking-[0.16em] text-khushi-charcoal transition hover:bg-khushi-ivory"
          >
            Manage Diamond Inventory
          </Link>
          <Link
            href={`/supplier/enquiries?businessId=${selectedBiz?.id}`}
            className="border border-khushi-gold px-4 py-2.5 text-xs uppercase tracking-[0.16em] text-khushi-charcoal transition hover:bg-khushi-ivory"
          >
            Enquiries &amp; Quotes
          </Link>
          <Link
            href={`/supplier/orders?businessId=${selectedBiz?.id}`}
            className="border border-khushi-gold px-4 py-2.5 text-xs uppercase tracking-[0.16em] text-khushi-charcoal transition hover:bg-khushi-ivory"
          >
            Orders &amp; Fulfilment
          </Link>
          <Link
            href={`/supplier/settlements?businessId=${selectedBiz?.id}`}
            className="border border-khushi-gold px-4 py-2.5 text-xs uppercase tracking-[0.16em] text-khushi-charcoal transition hover:bg-khushi-ivory"
          >
            Earnings &amp; Settlements
          </Link>
          {canSubmit && (
            <button
              type="button"
              disabled={submitting}
              onClick={handleSubmitVerification}
              className="border border-khushi-charcoal bg-khushi-charcoal px-5 py-2.5 text-xs uppercase tracking-[0.18em] text-khushi-ivory transition hover:bg-khushi-charcoal/90 disabled:opacity-60"
            >
              {submitting
                ? "Submitting..."
                : supplier?.verification_status === "rejected"
                  ? "Resubmit for Verification"
                  : "Submit for Verification"}
            </button>
          )}
        </div>
      </section>

      {supplier?.verification_status === "rejected" && supplier.status_reason && (
        <div
          role="alert"
          className="border border-red-300 bg-red-50 px-5 py-4 text-sm text-red-950"
        >
          <p className="text-xs font-semibold uppercase tracking-wider">
            Supplier Verification Rejected — Action Required
          </p>
          <p className="mt-1">{supplier.status_reason}</p>
        </div>
      )}

      {supplier?.verification_status === "suspended" && (
        <div
          role="alert"
          className="border border-red-400 bg-red-100 px-5 py-4 text-sm text-red-950"
        >
          <p className="text-xs font-semibold uppercase tracking-wider">
            Supplier Account Suspended
          </p>
          <p className="mt-1">
            {supplier.status_reason ||
              "Supplier verification is currently suspended. Contact KHUSHI administration."}
          </p>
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

      {warningMessage && (
        <div
          role="status"
          className="border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-950"
        >
          {warningMessage}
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
          <div className="flex items-center justify-between">
            <h2 className="font-serif text-2xl font-medium text-khushi-charcoal">
              Supplier Profile &amp; Trade Credentials
            </h2>
            {isLocked && (
              <span className="text-[11px] uppercase tracking-[0.14em] text-khushi-gold">
                Locked ({supplier?.verification_status})
              </span>
            )}
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            {[
              { id: "sup-display-name", name: "display_name", label: "Display Name *" },
              { id: "sup-years", name: "years_in_business", label: "Years in Business", type: "number" },
              { id: "sup-hub", name: "origin_hub", label: "Diamond Trading Hub" },
              { id: "sup-specialties", name: "specialties", label: "Specialties" },
              { id: "sup-member-body", name: "trade_membership_body", label: "Trade Body (GJEPC / BDB / RJC)" },
              { id: "sup-member-num", name: "trade_membership_number", label: "Membership Number" },
              { id: "sup-reg", name: "registration_number", label: "Registration Number *" },
              { id: "sup-tax", name: "tax_id", label: "Tax ID / GSTIN *" },
              { id: "sup-email", name: "contact_email", label: "Contact Email *" },
              { id: "sup-phone", name: "contact_phone", label: "Contact Phone *" },
              { id: "sup-addr", name: "address_line1", label: "Address Line 1" },
              { id: "sup-city", name: "city", label: "City *" },
              { id: "sup-state", name: "state", label: "State / Province" },
              { id: "sup-postal", name: "postal_code", label: "Postal Code" },
            ].map((field) => (
              <div key={field.name}>
                <label
                  htmlFor={field.id}
                  className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
                >
                  {field.label}
                </label>
                <input
                  id={field.id}
                  type={field.type || "text"}
                  disabled={!canEdit}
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

          <div>
            <label
              htmlFor="sup-kyc-notes"
              className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
            >
              KYC &amp; Provenance Notes
            </label>
            <textarea
              id="sup-kyc-notes"
              rows={3}
              disabled={!canEdit}
              value={form.kyc_summary_notes}
              onChange={(e) =>
                setForm((prev) => ({
                  ...prev,
                  kyc_summary_notes: e.target.value,
                }))
              }
              className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm text-khushi-charcoal focus:border-khushi-gold focus:outline-none disabled:opacity-65"
            />
          </div>

          {canEdit && (
            <button
              type="submit"
              disabled={saving}
              className="border border-khushi-charcoal bg-khushi-charcoal px-6 py-2.5 text-xs uppercase tracking-[0.18em] text-khushi-ivory transition hover:bg-khushi-charcoal/90 disabled:opacity-60"
            >
              {saving ? "Saving..." : "Save Supplier Profile"}
            </button>
          )}
        </form>

        <div className="space-y-6 lg:col-span-2">
          <section className="border border-khushi-beige bg-khushi-white p-6">
            <h2 className="font-serif text-2xl font-medium text-khushi-charcoal">
              Private KYC Documents
            </h2>
            <p className="mt-1 text-xs text-khushi-charcoal/70">
              Accepted formats: PDF, PNG, JPEG (max 10 MB). Stored privately and
              accessed via short-lived signed URLs.
            </p>

            {profileMissing && (
              <p className="mt-3 border border-khushi-beige bg-khushi-ivory/60 px-3 py-2 text-xs text-khushi-charcoal/80">
                Save your supplier profile first to unlock private KYC document
                uploads.
              </p>
            )}

            {canEdit && !profileMissing && (
              <form
                onSubmit={handleUploadKyc}
                className="mt-4 space-y-3 border-b border-khushi-beige pb-5"
              >
                <label
                  htmlFor="kyc-doc-type"
                  className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
                >
                  Document Type
                </label>
                <select
                  id="kyc-doc-type"
                  value={docType}
                  onChange={(e) => setDocType(e.target.value)}
                  className="w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
                >
                  {KYC_DOCUMENT_TYPES.map((dt) => (
                    <option key={dt.value} value={dt.value}>
                      {dt.label}
                    </option>
                  ))}
                </select>
                <input
                  aria-label="KYC document file"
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
                  {uploading ? "Uploading..." : "Upload KYC Document"}
                </button>
              </form>
            )}

            <ul className="mt-4 space-y-3">
              {(detail?.documents || []).length === 0 ? (
                <li className="text-sm text-khushi-charcoal/65">
                  No KYC documents uploaded yet.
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
                          {Math.ceil(doc.file_size_bytes / 1024)} KB ·{" "}
                          {doc.review_status}
                        </p>
                      </div>
                    </div>
                    <div className="mt-2 flex items-center gap-4 text-xs">
                      {canAccessDocs ? (
                        <button
                          type="button"
                          onClick={() => handleViewKyc(doc.id)}
                          className="underline decoration-khushi-gold underline-offset-4 hover:text-khushi-gold"
                        >
                          Open Signed Link
                        </button>
                      ) : (
                        <span className="text-khushi-charcoal/55">
                          Signed access restricted
                        </span>
                      )}
                      {canEdit && (
                        <button
                          type="button"
                          onClick={() => handleDeleteKyc(doc.id)}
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
              Verification Audit History
            </h2>
            <ul className="mt-3 space-y-2.5 text-xs">
              {(detail?.audit_history || []).length === 0 ? (
                <li className="text-khushi-charcoal/65">
                  No verification events recorded yet.
                </li>
              ) : (
                detail.audit_history.map((entry) => (
                  <li
                    key={entry.id}
                    className="border-l-2 border-khushi-gold py-0.5 pl-3"
                  >
                    <p className="font-medium uppercase tracking-wider text-khushi-charcoal">
                      {entry.action.replace(/_/g, " ")}
                    </p>
                    <p className="text-khushi-charcoal/65">
                      {entry.actor_email || "System"} ·{" "}
                      {new Date(entry.created_at).toLocaleString()}
                    </p>
                  </li>
                ))
              )}
            </ul>
          </section>
        </div>
      </div>
    </div>
  );
}

export default function SupplierPortalPage() {
  return (
    <div className="flex min-h-screen flex-col">
      <SiteHeader />
      <main className="flex-1 bg-khushi-ivory px-6 py-12">
        <Suspense
          fallback={
            <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-khushi-charcoal/70">
              Loading supplier portal...
            </div>
          }
        >
          <SupplierVerificationWorkspace />
        </Suspense>
      </main>
      <SiteFooter />
    </div>
  );
}
