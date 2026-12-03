"use client";

import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { useAuth } from "@/context/AuthContext";
import {
  DIAMOND_CLARITIES,
  DIAMOND_COLORS,
  DIAMOND_FLUORESCENCE,
  DIAMOND_GRADES,
  DIAMOND_ORIGINS,
  DIAMOND_SHAPES,
  getListingStatusLabel,
  getListingStatusStyle,
  LAB_NAMES,
} from "@/lib/diamondConstants";
import { formatCurrencyAmount, formatLabel } from "@/lib/formatters";

function DiamondManageWorkspace() {
  const params = useParams();
  const router = useRouter();
  const searchParams = useSearchParams();
  const diamondId = params?.diamondId;
  const requestedBizId = searchParams.get("businessId");

  const { initializing, isAuthenticated, authFetch } = useAuth();

  const [selectedBiz, setSelectedBiz] = useState(null);
  const [diamond, setDiamond] = useState(null);
  const [form, setForm] = useState(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [toggling, setToggling] = useState(false);

  // Add certification form
  const [certLab, setCertLab] = useState("GIA");
  const [certNumber, setCertNumber] = useState("");
  const [certUrl, setCertUrl] = useState("");
  const [addingCert, setAddingCert] = useState(false);
  const [certFiles, setCertFiles] = useState({});
  const [uploadingCertId, setUploadingCertId] = useState(null);

  // Add media form
  const [mediaType, setMediaType] = useState("image");
  const [isPrimary, setIsPrimary] = useState(true);
  const [mediaFile, setMediaFile] = useState(null);
  const [uploadingMedia, setUploadingMedia] = useState(false);

  const [errorMessage, setErrorMessage] = useState("");
  const [successMessage, setSuccessMessage] = useState("");
  const [warningMessage, setWarningMessage] = useState("");

  useEffect(() => {
    if (!initializing && !isAuthenticated) {
      router.push("/auth/login");
    }
  }, [initializing, isAuthenticated, router]);

  const hydrateDiamond = useCallback((d) => {
    setDiamond(d);
    setForm({
      title: d.title || "",
      description: d.description || "",
      origin_type: d.origin_type || "natural",
      shape: d.shape || "round",
      carat: d.carat !== undefined && d.carat !== null ? String(d.carat) : "",
      color: d.color || "D",
      clarity: d.clarity || "VVS1",
      cut: d.cut || "",
      polish: d.polish || "excellent",
      symmetry: d.symmetry || "excellent",
      fluorescence: d.fluorescence || "none",
      measurements_mm: d.measurements_mm || "",
      currency: d.currency || "INR",
      price_per_carat:
        d.price_per_carat !== undefined && d.price_per_carat !== null
          ? String(d.price_per_carat)
          : "",
      total_price:
        d.total_price !== undefined && d.total_price !== null
          ? String(d.total_price)
          : "",
      quantity_available: String(d.quantity_available ?? 1),
    });
  }, []);

  const loadWorkspace = useCallback(async () => {
    if (!diamondId) return;
    setLoading(true);
    setErrorMessage("");
    try {
      const list = await authFetch("/businesses");
      const suppliersOnly = list.filter((b) => b.account_type === "supplier");
      const biz =
        suppliersOnly.find((b) => b.id === requestedBizId) ||
        suppliersOnly[0] ||
        null;
      setSelectedBiz(biz);
      if (!biz) {
        setErrorMessage("No supplier business account found.");
        return;
      }
      const d = await authFetch(
        `/suppliers/businesses/${biz.id}/diamonds/${diamondId}`
      );
      hydrateDiamond(d);
    } catch (err) {
      setErrorMessage(err.message || "Unable to load diamond listing.");
    } finally {
      setLoading(false);
    }
  }, [authFetch, diamondId, requestedBizId, hydrateDiamond]);

  useEffect(() => {
    if (isAuthenticated) {
      loadWorkspace();
    }
  }, [isAuthenticated, loadWorkspace]);

  const reloadDiamond = useCallback(async () => {
    if (!selectedBiz || !diamondId) return;
    const d = await authFetch(
      `/suppliers/businesses/${selectedBiz.id}/diamonds/${diamondId}`
    );
    hydrateDiamond(d);
  }, [authFetch, selectedBiz, diamondId, hydrateDiamond]);

  const canManage =
    selectedBiz?.my_role === "owner" || selectedBiz?.my_role === "manager";
  const isEditable =
    diamond &&
    (diamond.listing_status === "draft" ||
      diamond.listing_status === "rejected");
  const canEdit = Boolean(canManage && isEditable);
  const canToggleAvailability =
    canManage &&
    diamond &&
    (diamond.listing_status === "published" ||
      diamond.listing_status === "unavailable");

  async function handleSaveSpecs(event) {
    event.preventDefault();
    if (!selectedBiz || !diamond || !form) return;
    setErrorMessage("");
    setSuccessMessage("");
    setWarningMessage("");

    if (form.shape === "round" && !form.cut) {
      setErrorMessage("Cut grade is required for round brilliant diamonds.");
      return;
    }

    setSaving(true);
    try {
      const updated = await authFetch(
        `/suppliers/businesses/${selectedBiz.id}/diamonds/${diamond.id}`,
        {
          method: "PATCH",
          body: {
            title: form.title.trim(),
            description: form.description.trim() || null,
            origin_type: form.origin_type,
            shape: form.shape,
            carat: form.carat.trim(),
            color: form.color,
            clarity: form.clarity,
            cut: form.cut || null,
            polish: form.polish,
            symmetry: form.symmetry,
            fluorescence: form.fluorescence,
            measurements_mm: form.measurements_mm.trim() || null,
            currency: form.currency.trim().toUpperCase(),
            price_per_carat: form.price_per_carat.trim(),
            quantity_available: Number(form.quantity_available || "1"),
          },
        }
      );
      hydrateDiamond(updated);
      setSuccessMessage("Diamond specifications and pricing updated.");
    } catch (err) {
      setErrorMessage(err.message || "Failed to update diamond listing.");
    } finally {
      setSaving(false);
    }
  }

  async function handleAddCertification(event) {
    event.preventDefault();
    if (!selectedBiz || !diamond) return;
    if (certNumber.trim().length < 3) {
      setErrorMessage("Certificate number must be at least 3 characters.");
      return;
    }
    setAddingCert(true);
    setErrorMessage("");
    setSuccessMessage("");
    try {
      await authFetch(
        `/suppliers/businesses/${selectedBiz.id}/diamonds/${diamond.id}/certifications`,
        {
          method: "POST",
          body: {
            lab_name: certLab,
            certificate_number: certNumber.trim(),
            verification_url: certUrl.trim() || null,
          },
        }
      );
      setCertNumber("");
      setCertUrl("");
      setSuccessMessage("Laboratory certification added.");
      await reloadDiamond();
    } catch (err) {
      setErrorMessage(err.message || "Unable to add certification.");
    } finally {
      setAddingCert(false);
    }
  }

  async function handleUploadCertFile(certId) {
    const file = certFiles[certId];
    if (!selectedBiz || !diamond || !file) {
      setErrorMessage("Select a PDF, PNG, or JPEG certificate file first.");
      return;
    }
    setUploadingCertId(certId);
    setErrorMessage("");
    setSuccessMessage("");
    try {
      const formData = new FormData();
      formData.append("file", file);
      await authFetch(
        `/suppliers/businesses/${selectedBiz.id}/diamonds/${diamond.id}/certifications/${certId}/file`,
        {
          method: "POST",
          body: formData,
        }
      );
      setCertFiles((prev) => ({ ...prev, [certId]: null }));
      setSuccessMessage("Certificate file stored privately.");
      await reloadDiamond();
    } catch (err) {
      setErrorMessage(err.message || "Certificate file upload failed.");
    } finally {
      setUploadingCertId(null);
    }
  }

  async function handleOpenCertSignedUrl(certId) {
    if (!selectedBiz || !diamond) return;
    setErrorMessage("");
    try {
      const res = await authFetch(
        `/suppliers/businesses/${selectedBiz.id}/diamonds/${diamond.id}/certifications/${certId}/url`
      );
      window.open(res.url, "_blank", "noopener,noreferrer");
    } catch (err) {
      setErrorMessage(err.message || "Unable to open certificate file.");
    }
  }

  async function handleDeleteCert(certId) {
    if (!selectedBiz || !diamond) return;
    setErrorMessage("");
    setSuccessMessage("");
    setWarningMessage("");
    try {
      const res = await authFetch(
        `/suppliers/businesses/${selectedBiz.id}/diamonds/${diamond.id}/certifications/${certId}`,
        { method: "DELETE" }
      );
      if (res && res.storage_deleted === false) {
        setWarningMessage(
          res.warning ||
            "Certification removed, but storage cleanup is pending."
        );
      } else {
        setSuccessMessage("Certification removed.");
      }
      await reloadDiamond();
    } catch (err) {
      setErrorMessage(err.message || "Unable to remove certification.");
    }
  }

  async function handleUploadMedia(event) {
    event.preventDefault();
    if (!selectedBiz || !diamond || !mediaFile) {
      setErrorMessage("Choose a PNG/JPEG/WEBP image or MP4/WebM video file.");
      return;
    }
    setUploadingMedia(true);
    setErrorMessage("");
    setSuccessMessage("");
    try {
      const formData = new FormData();
      formData.append("media_type", mediaType);
      formData.append("is_primary", String(isPrimary));
      formData.append("sort_order", "0");
      formData.append("file", mediaFile);

      await authFetch(
        `/suppliers/businesses/${selectedBiz.id}/diamonds/${diamond.id}/media`,
        {
          method: "POST",
          body: formData,
        }
      );
      setMediaFile(null);
      setSuccessMessage("Diamond media stored privately.");
      await reloadDiamond();
    } catch (err) {
      setErrorMessage(err.message || "Media upload failed.");
    } finally {
      setUploadingMedia(false);
    }
  }

  async function handleOpenMediaSignedUrl(mediaId) {
    if (!selectedBiz || !diamond) return;
    setErrorMessage("");
    try {
      const res = await authFetch(
        `/suppliers/businesses/${selectedBiz.id}/diamonds/${diamond.id}/media/${mediaId}/url`
      );
      window.open(res.url, "_blank", "noopener,noreferrer");
    } catch (err) {
      setErrorMessage(err.message || "Unable to open private media preview.");
    }
  }

  async function handleDeleteMedia(mediaId) {
    if (!selectedBiz || !diamond) return;
    setErrorMessage("");
    setSuccessMessage("");
    setWarningMessage("");
    try {
      const res = await authFetch(
        `/suppliers/businesses/${selectedBiz.id}/diamonds/${diamond.id}/media/${mediaId}`,
        { method: "DELETE" }
      );
      if (res && res.storage_deleted === false) {
        setWarningMessage(
          res.warning || "Media removed, but storage cleanup is pending."
        );
      } else {
        setSuccessMessage("Media item removed.");
      }
      await reloadDiamond();
    } catch (err) {
      setErrorMessage(err.message || "Unable to remove media.");
    }
  }

  async function handleSubmitForModeration() {
    if (!selectedBiz || !diamond) return;
    setSubmitting(true);
    setErrorMessage("");
    setSuccessMessage("");
    try {
      const updated = await authFetch(
        `/suppliers/businesses/${selectedBiz.id}/diamonds/${diamond.id}/submit`,
        { method: "POST" }
      );
      hydrateDiamond(updated);
      setSuccessMessage("Diamond listing submitted for admin moderation.");
    } catch (err) {
      setErrorMessage(err.message || "Unable to submit listing.");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleToggleAvailability() {
    if (!selectedBiz || !diamond) return;
    setToggling(true);
    setErrorMessage("");
    setSuccessMessage("");
    try {
      const nextState = !diamond.is_available;
      const updated = await authFetch(
        `/suppliers/businesses/${selectedBiz.id}/diamonds/${diamond.id}/availability`,
        {
          method: "POST",
          body: { is_available: nextState },
        }
      );
      hydrateDiamond(updated);
      setSuccessMessage(
        nextState
          ? "Listing restored to Published availability."
          : "Listing marked as Unavailable."
      );
    } catch (err) {
      setErrorMessage(err.message || "Unable to update availability.");
    } finally {
      setToggling(false);
    }
  }

  if (initializing || loading) {
    return (
      <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-khushi-charcoal/70">
        Loading diamond details...
      </div>
    );
  }

  if (!diamond || !form) {
    return (
      <div className="mx-auto max-w-3xl border border-khushi-beige bg-khushi-white p-10 text-center">
        <h1 className="font-serif text-3xl text-khushi-charcoal">
          Diamond Listing Unavailable
        </h1>
        <p className="mt-3 text-sm text-khushi-charcoal/75">
          {errorMessage || "Unable to locate this diamond listing."}
        </p>
        <Link
          href="/supplier/inventory"
          className="mt-6 inline-block border border-khushi-charcoal bg-khushi-charcoal px-6 py-3 text-xs uppercase tracking-[0.18em] text-khushi-ivory"
        >
          Back to Inventory
        </Link>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <section className="flex flex-col justify-between gap-4 border border-khushi-beige bg-khushi-white p-8 sm:flex-row sm:items-center">
        <div>
          <div className="flex flex-wrap items-center gap-2.5">
            <span
              className={`inline-block border px-2.5 py-0.5 text-[11px] uppercase tracking-[0.14em] ${getListingStatusStyle(
                diamond.listing_status
              )}`}
            >
              {getListingStatusLabel(diamond.listing_status)}
            </span>
            <span className="border border-khushi-beige px-2 py-0.5 text-[11px] uppercase tracking-[0.14em] text-khushi-gold">
              {diamond.origin_type === "lab_grown" ? "Lab-Grown" : "Natural"}
            </span>
            <span className="text-xs uppercase tracking-wider text-khushi-charcoal/65">
              SKU: {diamond.sku}
            </span>
          </div>
          <h1 className="mt-2 font-serif text-3xl font-medium text-khushi-charcoal">
            {diamond.title}
          </h1>
          <p className="mt-1 text-sm text-khushi-charcoal/75">
            Total:{" "}
            <strong className="text-khushi-charcoal">
              {formatCurrencyAmount(diamond.total_price, diamond.currency)}
            </strong>{" "}
            ({formatCurrencyAmount(diamond.price_per_carat, diamond.currency)}{" "}
            / ct)
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <Link
            href={`/supplier/inventory?businessId=${selectedBiz?.id}`}
            className="border border-khushi-beige px-4 py-2.5 text-xs uppercase tracking-[0.16em] text-khushi-charcoal hover:border-khushi-gold"
          >
            Back to Inventory
          </Link>
          {canEdit && (
            <button
              type="button"
              disabled={submitting || diamond.certifications.length < 1}
              onClick={handleSubmitForModeration}
              className="border border-khushi-charcoal bg-khushi-charcoal px-5 py-2.5 text-xs uppercase tracking-[0.18em] text-khushi-ivory transition hover:bg-khushi-charcoal/90 disabled:opacity-50"
            >
              {submitting
                ? "Submitting..."
                : diamond.listing_status === "rejected"
                  ? "Resubmit for Moderation"
                  : "Submit for Moderation"}
            </button>
          )}
          {canToggleAvailability && (
            <button
              type="button"
              disabled={toggling}
              onClick={handleToggleAvailability}
              className="border border-khushi-gold px-5 py-2.5 text-xs uppercase tracking-[0.16em] text-khushi-charcoal transition hover:bg-khushi-ivory disabled:opacity-50"
            >
              {toggling
                ? "Updating..."
                : diamond.is_available
                  ? "Mark Unavailable"
                  : "Restore Published"}
            </button>
          )}
        </div>
      </section>

      {diamond.listing_status === "rejected" && diamond.moderation_reason && (
        <div
          role="alert"
          className="border border-red-300 bg-red-50 px-5 py-4 text-sm text-red-950"
        >
          <p className="text-xs font-semibold uppercase tracking-wider">
            Moderation Rejected — Action Required
          </p>
          <p className="mt-1">{diamond.moderation_reason}</p>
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
          onSubmit={handleSaveSpecs}
          className="space-y-4 border border-khushi-beige bg-khushi-white p-6 lg:col-span-3"
        >
          <div className="flex items-center justify-between">
            <h2 className="font-serif text-2xl font-medium text-khushi-charcoal">
              Specifications &amp; Pricing
            </h2>
            {!canEdit && (
              <span className="text-[11px] uppercase tracking-[0.14em] text-khushi-gold">
                {canManage
                  ? `Read-Only (${formatLabel(diamond.listing_status)})`
                  : "Read-Only (Buyer)"}
              </span>
            )}
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <div className="sm:col-span-2">
              <label
                htmlFor="edit-title"
                className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
              >
                Listing Title *
              </label>
              <input
                id="edit-title"
                type="text"
                disabled={!canEdit}
                value={form.title}
                onChange={(e) => setForm({ ...form, title: e.target.value })}
                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm disabled:opacity-65"
              />
            </div>

            <div>
              <label
                htmlFor="edit-origin"
                className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
              >
                Origin Category *
              </label>
              <select
                id="edit-origin"
                disabled={!canEdit}
                value={form.origin_type}
                onChange={(e) =>
                  setForm({ ...form, origin_type: e.target.value })
                }
                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm disabled:opacity-65"
              >
                {DIAMOND_ORIGINS.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label
                htmlFor="edit-shape"
                className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
              >
                Shape *
              </label>
              <select
                id="edit-shape"
                disabled={!canEdit}
                value={form.shape}
                onChange={(e) => setForm({ ...form, shape: e.target.value })}
                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm disabled:opacity-65"
              >
                {DIAMOND_SHAPES.map((s) => (
                  <option key={s.value} value={s.value}>
                    {s.label}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label
                htmlFor="edit-carat"
                className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
              >
                Carat Weight *
              </label>
              <input
                id="edit-carat"
                type="text"
                disabled={!canEdit}
                value={form.carat}
                onChange={(e) => setForm({ ...form, carat: e.target.value })}
                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm disabled:opacity-65"
              />
            </div>

            <div>
              <label
                htmlFor="edit-ppc"
                className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
              >
                Price per Carat ({form.currency}) *
              </label>
              <input
                id="edit-ppc"
                type="text"
                disabled={!canEdit}
                value={form.price_per_carat}
                onChange={(e) =>
                  setForm({ ...form, price_per_carat: e.target.value })
                }
                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm disabled:opacity-65"
              />
            </div>

            <div>
              <label
                htmlFor="edit-color"
                className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
              >
                Color *
              </label>
              <select
                id="edit-color"
                disabled={!canEdit}
                value={form.color}
                onChange={(e) => setForm({ ...form, color: e.target.value })}
                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm disabled:opacity-65"
              >
                {DIAMOND_COLORS.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label
                htmlFor="edit-clarity"
                className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
              >
                Clarity *
              </label>
              <select
                id="edit-clarity"
                disabled={!canEdit}
                value={form.clarity}
                onChange={(e) => setForm({ ...form, clarity: e.target.value })}
                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm disabled:opacity-65"
              >
                {DIAMOND_CLARITIES.map((cl) => (
                  <option key={cl} value={cl}>
                    {cl}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label
                htmlFor="edit-cut"
                className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
              >
                Cut Grade
              </label>
              <select
                id="edit-cut"
                disabled={!canEdit}
                value={form.cut}
                onChange={(e) => setForm({ ...form, cut: e.target.value })}
                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm disabled:opacity-65"
              >
                <option value="">None / Not Graded</option>
                {DIAMOND_GRADES.map((g) => (
                  <option key={g.value} value={g.value}>
                    {g.label}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label
                htmlFor="edit-polish"
                className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
              >
                Polish *
              </label>
              <select
                id="edit-polish"
                disabled={!canEdit}
                value={form.polish}
                onChange={(e) => setForm({ ...form, polish: e.target.value })}
                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm disabled:opacity-65"
              >
                {DIAMOND_GRADES.map((g) => (
                  <option key={g.value} value={g.value}>
                    {g.label}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label
                htmlFor="edit-symmetry"
                className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
              >
                Symmetry *
              </label>
              <select
                id="edit-symmetry"
                disabled={!canEdit}
                value={form.symmetry}
                onChange={(e) => setForm({ ...form, symmetry: e.target.value })}
                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm disabled:opacity-65"
              >
                {DIAMOND_GRADES.map((g) => (
                  <option key={g.value} value={g.value}>
                    {g.label}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label
                htmlFor="edit-fluor"
                className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
              >
                Fluorescence *
              </label>
              <select
                id="edit-fluor"
                disabled={!canEdit}
                value={form.fluorescence}
                onChange={(e) =>
                  setForm({ ...form, fluorescence: e.target.value })
                }
                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm disabled:opacity-65"
              >
                {DIAMOND_FLUORESCENCE.map((f) => (
                  <option key={f.value} value={f.value}>
                    {f.label}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label
                htmlFor="edit-qty"
                className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
              >
                Quantity Available *
              </label>
              <input
                id="edit-qty"
                type="number"
                min="1"
                max="1000"
                disabled={!canEdit}
                value={form.quantity_available}
                onChange={(e) =>
                  setForm({ ...form, quantity_available: e.target.value })
                }
                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm disabled:opacity-65"
              />
            </div>

            <div>
              <label
                htmlFor="edit-meas"
                className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
              >
                Measurements (mm)
              </label>
              <input
                id="edit-meas"
                type="text"
                disabled={!canEdit}
                value={form.measurements_mm}
                onChange={(e) =>
                  setForm({ ...form, measurements_mm: e.target.value })
                }
                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm disabled:opacity-65"
              />
            </div>
          </div>

          <div>
            <label
              htmlFor="edit-desc"
              className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
            >
              Notes / Description
            </label>
            <textarea
              id="edit-desc"
              rows={3}
              disabled={!canEdit}
              value={form.description}
              onChange={(e) =>
                setForm({ ...form, description: e.target.value })
              }
              className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm disabled:opacity-65"
            />
          </div>

          {canEdit && (
            <button
              type="submit"
              disabled={saving}
              className="border border-khushi-charcoal bg-khushi-charcoal px-6 py-2.5 text-xs uppercase tracking-[0.18em] text-khushi-ivory transition hover:bg-khushi-charcoal/90 disabled:opacity-60"
            >
              {saving ? "Saving..." : "Save Changes"}
            </button>
          )}
        </form>

        <div className="space-y-6 lg:col-span-2">
          <section className="border border-khushi-beige bg-khushi-white p-6">
            <h2 className="font-serif text-2xl font-medium text-khushi-charcoal">
              Certifications ({diamond.certifications.length})
            </h2>
            <p className="mt-1 text-xs text-khushi-charcoal/70">
              At least one laboratory certificate is required before submitting
              for moderation.
            </p>

            {canEdit && (
              <form
                onSubmit={handleAddCertification}
                className="mt-4 space-y-3 border-b border-khushi-beige pb-5"
              >
                <div className="grid grid-cols-2 gap-2">
                  <select
                    aria-label="Certificate Lab"
                    value={certLab}
                    onChange={(e) => setCertLab(e.target.value)}
                    className="border border-khushi-beige bg-khushi-ivory/40 px-2.5 py-2 text-sm"
                  >
                    {LAB_NAMES.map((lab) => (
                      <option key={lab} value={lab}>
                        {lab}
                      </option>
                    ))}
                  </select>
                  <input
                    aria-label="Certificate Number"
                    type="text"
                    value={certNumber}
                    onChange={(e) => setCertNumber(e.target.value)}
                    placeholder="Cert # (e.g. GIA-101)"
                    className="border border-khushi-beige bg-khushi-ivory/40 px-2.5 py-2 text-sm"
                  />
                </div>
                <input
                  aria-label="Certificate Verification URL"
                  type="url"
                  value={certUrl}
                  onChange={(e) => setCertUrl(e.target.value)}
                  placeholder="https://... (optional)"
                  className="w-full border border-khushi-beige bg-khushi-ivory/40 px-2.5 py-2 text-sm"
                />
                <button
                  type="submit"
                  disabled={addingCert}
                  className="w-full border border-khushi-gold px-4 py-2 text-xs uppercase tracking-[0.16em] text-khushi-charcoal hover:bg-khushi-ivory disabled:opacity-60"
                >
                  {addingCert ? "Adding..." : "Add Certificate"}
                </button>
              </form>
            )}

            <ul className="mt-4 space-y-3">
              {diamond.certifications.length === 0 ? (
                <li className="text-sm text-khushi-charcoal/65">
                  No certificates attached yet.
                </li>
              ) : (
                diamond.certifications.map((cert) => (
                  <li
                    key={cert.id}
                    className="space-y-2 border border-khushi-beige bg-khushi-ivory/40 p-3 text-sm"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <p className="font-medium text-khushi-charcoal">
                          {cert.lab_name} #{cert.certificate_number}
                        </p>
                        <p className="text-xs text-khushi-charcoal/65">
                          {cert.has_file
                            ? cert.certificate_filename
                            : "No digital file uploaded yet"}
                        </p>
                      </div>
                      {canEdit && (
                        <button
                          type="button"
                          onClick={() => handleDeleteCert(cert.id)}
                          className="text-xs text-red-800 underline underline-offset-4"
                        >
                          Remove Cert
                        </button>
                      )}
                    </div>

                    {cert.has_file && canManage && (
                      <button
                        type="button"
                        onClick={() => handleOpenCertSignedUrl(cert.id)}
                        className="text-xs underline decoration-khushi-gold underline-offset-4 hover:text-khushi-gold"
                      >
                        Open Signed Certificate
                      </button>
                    )}

                    {canEdit && (
                      <div className="flex items-center gap-2 pt-1">
                        <input
                          aria-label={`Upload certificate file for ${cert.certificate_number}`}
                          type="file"
                          accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg"
                          onChange={(e) =>
                            setCertFiles((prev) => ({
                              ...prev,
                              [cert.id]: e.target.files?.[0] || null,
                            }))
                          }
                          className="w-full text-xs"
                        />
                        <button
                          type="button"
                          disabled={uploadingCertId === cert.id}
                          onClick={() => handleUploadCertFile(cert.id)}
                          className="shrink-0 border border-khushi-charcoal px-2.5 py-1 text-[11px] uppercase tracking-wider text-khushi-charcoal"
                        >
                          {uploadingCertId === cert.id
                            ? "Uploading..."
                            : "Upload File"}
                        </button>
                      </div>
                    )}
                  </li>
                ))
              )}
            </ul>
          </section>

          <section className="border border-khushi-beige bg-khushi-white p-6">
            <h2 className="font-serif text-2xl font-medium text-khushi-charcoal">
              Private Media ({diamond.media.length})
            </h2>
            <p className="mt-1 text-xs text-khushi-charcoal/70">
              Images (PNG, JPEG, WEBP) and Videos (MP4, WebM) stored privately
              via signed URLs.
            </p>

            {canEdit && (
              <form
                onSubmit={handleUploadMedia}
                className="mt-4 space-y-3 border-b border-khushi-beige pb-5"
              >
                <div className="flex items-center justify-between gap-2">
                  <select
                    aria-label="Media Type"
                    value={mediaType}
                    onChange={(e) => setMediaType(e.target.value)}
                    className="border border-khushi-beige bg-khushi-ivory/40 px-2.5 py-2 text-sm"
                  >
                    <option value="image">Image</option>
                    <option value="video">Video</option>
                  </select>
                  <label className="flex items-center gap-1.5 text-xs text-khushi-charcoal">
                    <input
                      type="checkbox"
                      checked={isPrimary}
                      onChange={(e) => setIsPrimary(e.target.checked)}
                    />
                    Primary
                  </label>
                </div>
                <input
                  aria-label="Diamond Media File"
                  type="file"
                  accept=".png,.jpg,.jpeg,.webp,.mp4,.webm,image/png,image/jpeg,image/webp,video/mp4,video/webm"
                  onChange={(e) => setMediaFile(e.target.files?.[0] || null)}
                  className="block w-full text-xs"
                />
                <button
                  type="submit"
                  disabled={uploadingMedia}
                  className="w-full border border-khushi-gold px-4 py-2 text-xs uppercase tracking-[0.16em] text-khushi-charcoal hover:bg-khushi-ivory disabled:opacity-60"
                >
                  {uploadingMedia ? "Uploading..." : "Upload Media"}
                </button>
              </form>
            )}

            <ul className="mt-4 space-y-2.5">
              {diamond.media.length === 0 ? (
                <li className="text-sm text-khushi-charcoal/65">
                  No media uploaded yet.
                </li>
              ) : (
                diamond.media.map((m) => (
                  <li
                    key={m.id}
                    className="border border-khushi-beige bg-khushi-ivory/40 p-3 text-sm"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <p className="font-medium text-khushi-charcoal">
                          {m.original_filename}
                        </p>
                        <p className="text-[11px] uppercase tracking-wider text-khushi-charcoal/65">
                          {m.media_type} · {Math.ceil(m.file_size_bytes / 1024)}{" "}
                          KB {m.is_primary ? "· Primary" : ""}
                        </p>
                      </div>
                      {canEdit && (
                        <button
                          type="button"
                          onClick={() => handleDeleteMedia(m.id)}
                          className="text-xs text-red-800 underline underline-offset-4"
                        >
                          Remove Media
                        </button>
                      )}
                    </div>
                    {canManage && (
                      <button
                        type="button"
                        onClick={() => handleOpenMediaSignedUrl(m.id)}
                        className="mt-2 text-xs underline decoration-khushi-gold underline-offset-4 hover:text-khushi-gold"
                      >
                        Open Signed Preview
                      </button>
                    )}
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

export default function ManageSupplierDiamondPage() {
  return (
    <div className="flex min-h-screen flex-col">
      <SiteHeader />
      <main className="flex-1 bg-khushi-ivory px-6 py-12">
        <Suspense
          fallback={
            <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-khushi-charcoal/70">
              Loading diamond...
            </div>
          }
        >
          <DiamondManageWorkspace />
        </Suspense>
      </main>
      <SiteFooter />
    </div>
  );
}
