"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { useAuth } from "@/context/AuthContext";
import {
  DIAMOND_ORIGINS,
  getListingStatusLabel,
  getListingStatusStyle,
  LISTING_STATUS_OPTIONS,
} from "@/lib/diamondConstants";
import { formatCurrencyAmount, formatLabel } from "@/lib/formatters";

const STATUS_FILTER_TABS = [
  { value: "pending", label: "Pending Review" },
  { value: "", label: "All Statuses" },
  ...LISTING_STATUS_OPTIONS.filter(
    (opt) => opt.value !== "pending" && opt.value !== ""
  ).map((opt) => ({
    value: opt.value,
    label: opt.label,
  })),
];

const ALLOWED_DECISIONS_BY_STATUS = {
  pending: ["published", "unavailable", "rejected"],
  published: ["unavailable", "rejected"],
  unavailable: ["published", "rejected"],
};

function isSafeHttpUrl(url) {
  if (!url || typeof url !== "string") return false;
  return url.startsWith("https://") || url.startsWith("http://");
}

function formatBytes(bytes) {
  if (bytes == null) return "—";
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb.toFixed(1)} KB`;
  return `${(kb / 1024).toFixed(2)} MB`;
}

export default function AdminDiamondModerationPage() {
  const router = useRouter();
  const { user, initializing, isAuthenticated, authFetch } = useAuth();

  const [statusFilter, setStatusFilter] = useState("pending");
  const [originFilter, setOriginFilter] = useState("");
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

  const [moderationReason, setModerationReason] = useState("");
  const [submittingDecision, setSubmittingDecision] = useState(false);
  const [loadingAssetKey, setLoadingAssetKey] = useState("");
  const [signedPreview, setSignedPreview] = useState(null);

  const [errorMessage, setErrorMessage] = useState("");
  const [successMessage, setSuccessMessage] = useState("");

  useEffect(() => {
    if (!initializing && !isAuthenticated) {
      router.replace("/auth/login");
    }
  }, [initializing, isAuthenticated, router]);

  const loadDiamondDetail = useCallback(
    async (diamondId) => {
      if (!diamondId) {
        setDetail(null);
        return;
      }
      setLoadingDetail(true);
      setSignedPreview(null);
      try {
        const data = await authFetch(`/admin/diamonds/${diamondId}`);
        setDetail(data);
        setModerationReason("");
      } catch (err) {
        setErrorMessage(err.message || "Unable to load diamond inspection detail.");
      } finally {
        setLoadingDetail(false);
      }
    },
    [authFetch]
  );

  const loadQueue = useCallback(
    async (preferredSelectedId = null, preserveCurrentDetail = false) => {
      if (!isAuthenticated || user?.role !== "admin") return;
      setLoadingList(true);
      setErrorMessage("");
      try {
        const params = new URLSearchParams();
        if (statusFilter) params.set("listing_status", statusFilter);
        if (originFilter) params.set("origin_type", originFilter);
        if (appliedQuery.trim()) params.set("q", appliedQuery.trim());
        params.set("page", String(page));
        params.set("page_size", "12");

        const data = await authFetch(`/admin/diamonds?${params.toString()}`);
        const items = data.items || [];
        setQueueData({
          items,
          total: data.total ?? 0,
          total_pages: Math.max(1, data.total_pages ?? 1),
        });

        const preferredInList =
          preferredSelectedId && items.some((item) => item.id === preferredSelectedId);
        if (preferredInList) {
          setSelectedId(preferredSelectedId);
          if (!preserveCurrentDetail) {
            await loadDiamondDetail(preferredSelectedId);
          }
        } else if (preserveCurrentDetail) {
          setSelectedId(preferredSelectedId);
        } else {
          const nextId = items[0]?.id || null;
          setSelectedId(nextId);
          if (nextId) {
            await loadDiamondDetail(nextId);
          } else {
            setDetail(null);
          }
        }
      } catch (err) {
        setErrorMessage(err.message || "Unable to load diamond moderation queue.");
      } finally {
        setLoadingList(false);
      }
    },
    [
      isAuthenticated,
      user?.role,
      statusFilter,
      originFilter,
      appliedQuery,
      page,
      authFetch,
      loadDiamondDetail,
    ]
  );

  useEffect(() => {
    if (isAuthenticated && user?.role === "admin") {
      loadQueue();
    }
  }, [isAuthenticated, user?.role, loadQueue]);

  function handleSearchSubmit(e) {
    e.preventDefault();
    setSuccessMessage("");
    setPage(1);
    setAppliedQuery(searchInput.trim());
  }

  function handleClearSearch() {
    setSuccessMessage("");
    setSearchInput("");
    setAppliedQuery("");
    setPage(1);
  }

  async function handleSelectDiamond(diamondId) {
    setErrorMessage("");
    setSuccessMessage("");
    setSelectedId(diamondId);
    await loadDiamondDetail(diamondId);
  }

  async function handleOpenSignedAsset(kind, diamondId, assetId) {
    const key = `${kind}:${assetId}`;
    setLoadingAssetKey(key);
    setErrorMessage("");
    try {
      const endpoint =
        kind === "certification"
          ? `/admin/diamonds/${diamondId}/certifications/${assetId}/url`
          : `/admin/diamonds/${diamondId}/media/${assetId}/url`;
      const payload = await authFetch(endpoint);
      if (payload?.url) {
        setSignedPreview({
          kind,
          assetId,
          url: payload.url,
          expiresIn: payload.expires_in,
          filename: payload.filename,
          mimeType: payload.mime_type,
        });
        if (typeof window !== "undefined") {
          window.open(payload.url, "_blank", "noopener,noreferrer");
        }
      }
    } catch (err) {
      setErrorMessage(err.message || "Unable to generate signed asset URL.");
    } finally {
      setLoadingAssetKey("");
    }
  }

  async function handleModerate(decision) {
    const diamond = detail?.diamond;
    if (!diamond) return;

    setErrorMessage("");
    setSuccessMessage("");

    const trimmedReason = moderationReason.trim();
    if (decision === "rejected" && trimmedReason.length < 5) {
      setErrorMessage(
        "Please enter a clear rejection reason (at least 5 characters) before rejecting."
      );
      return;
    }

    setSubmittingDecision(true);
    try {
      const updatedDetail = await authFetch(`/admin/diamonds/${diamond.id}/moderate`, {
        method: "POST",
        body: {
          decision,
          moderation_reason: trimmedReason || null,
        },
      });
      setDetail(updatedDetail);
      setModerationReason("");

      const decisionLabel =
        decision === "published"
          ? "approved and published"
          : decision === "rejected"
            ? "rejected"
            : "marked unavailable";
      setSuccessMessage(
        `Listing ${updatedDetail.diamond.sku} (${updatedDetail.diamond.title}) has been ${decisionLabel}.`
      );
      await loadQueue(diamond.id, true);
    } catch (err) {
      setErrorMessage(err.message || "Unable to save moderation decision.");
    } finally {
      setSubmittingDecision(false);
    }
  }

  if (initializing || !isAuthenticated) {
    return (
      <div className="min-h-screen bg-khushi-ivory">
        <SiteHeader />
        <main className="mx-auto max-w-6xl px-6 py-24 text-center text-sm text-khushi-muted">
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
            <p className="mt-3 text-sm text-khushi-muted">
              Only KHUSHI platform administrators can review and moderate diamond listings.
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

  const diamond = detail?.diamond || null;
  const auditHistory = detail?.audit_history || [];
  const allowedDecisions = diamond
    ? ALLOWED_DECISIONS_BY_STATUS[diamond.listing_status] || []
    : [];

  return (
    <div className="min-h-screen bg-khushi-ivory">
      <SiteHeader />
      <main className="mx-auto max-w-7xl px-6 py-12">
        <div className="space-y-6">
          {/* Header & Governance Navigation */}
          <section className="flex flex-col justify-between gap-4 border border-khushi-beige bg-khushi-white p-8 lg:flex-row lg:items-center">
            <div>
              <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                Admin Governance
              </p>
              <h1 className="mt-1 font-serif text-3xl font-medium text-khushi-charcoal">
                Diamond Moderation Queue
              </h1>
              <p className="mt-2 text-sm text-khushi-muted">
                Inspect submitted natural and lab-grown stones, review private lab certificates
                and imagery, and publish or return listings to suppliers.
              </p>
              <div className="mt-4 flex flex-wrap gap-2">
                <Link
                  href="/admin/verifications"
                  className="border border-khushi-beige px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal transition hover:border-khushi-charcoal"
                >
                  Business &amp; Supplier KYC
                </Link>
                <span className="border border-khushi-charcoal bg-khushi-charcoal px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-white">
                  Diamond Moderation
                </span>
                <Link
                  href="/admin/enquiries"
                  className="border border-khushi-beige px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal transition hover:border-khushi-charcoal"
                >
                  Enquiries &amp; Quotes
                </Link>
              </div>
            </div>

            <div className="flex flex-col items-start gap-3 lg:items-end">
              <p className="text-xs uppercase tracking-[0.14em] text-khushi-muted">
                {queueData.total} {queueData.total === 1 ? "listing" : "listings"} matching filter
              </p>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() => {
                    setOriginFilter("");
                    setPage(1);
                  }}
                  className={`px-3 py-1.5 text-[11px] uppercase tracking-[0.14em] transition ${
                    originFilter === ""
                      ? "bg-khushi-gold text-white"
                      : "border border-khushi-beige bg-khushi-ivory text-khushi-charcoal"
                  }`}
                >
                  All Origins
                </button>
                {DIAMOND_ORIGINS.map((opt) => (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => {
                      setOriginFilter(opt.value);
                      setPage(1);
                    }}
                    className={`px-3 py-1.5 text-[11px] uppercase tracking-[0.14em] transition ${
                      originFilter === opt.value
                        ? "bg-khushi-gold text-white"
                        : "border border-khushi-beige bg-khushi-ivory text-khushi-charcoal"
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>
          </section>

          {/* Status Filters + Search */}
          <section className="flex flex-col justify-between gap-4 border border-khushi-beige bg-khushi-white p-5 lg:flex-row lg:items-center">
            <div className="flex flex-wrap gap-2">
              {STATUS_FILTER_TABS.map((tab) => (
                <button
                  key={tab.value || "all"}
                  type="button"
                  onClick={() => {
                    setStatusFilter(tab.value);
                    setPage(1);
                  }}
                  className={`px-3.5 py-2 text-[11px] uppercase tracking-[0.14em] transition ${
                    statusFilter === tab.value
                      ? "bg-khushi-charcoal text-white"
                      : "border border-khushi-beige bg-khushi-ivory text-khushi-charcoal hover:border-khushi-charcoal"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            <form
              onSubmit={handleSearchSubmit}
              className="flex w-full flex-col gap-2 sm:flex-row lg:w-auto"
            >
              <input
                type="text"
                aria-label="Search diamonds"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder="Search SKU, title, supplier, or cert #..."
                className="w-full border border-khushi-beige bg-khushi-ivory px-3.5 py-2 text-sm text-khushi-charcoal outline-none focus:border-khushi-charcoal sm:w-72"
              />
              <div className="flex gap-2">
                <button
                  type="submit"
                  className="bg-khushi-charcoal px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-white transition hover:bg-khushi-charcoal/90"
                >
                  Search
                </button>
                {(appliedQuery || searchInput) && (
                  <button
                    type="button"
                    onClick={handleClearSearch}
                    className="border border-khushi-beige px-3.5 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal hover:border-khushi-charcoal"
                  >
                    Clear
                  </button>
                )}
              </div>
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

          {/* Split Master-Detail Workspace */}
          <div className="grid gap-6 lg:grid-cols-12">
            {/* Queue List */}
            <section className="space-y-3 lg:col-span-5">
              {loadingList ? (
                <div className="border border-khushi-beige bg-khushi-white p-8 text-center text-sm text-khushi-muted">
                  Loading moderation queue...
                </div>
              ) : queueData.items.length === 0 ? (
                <div className="border border-khushi-beige bg-khushi-white p-8 text-center">
                  <p className="font-serif text-xl text-khushi-charcoal">
                    No diamond listings found
                  </p>
                  <p className="mt-2 text-sm text-khushi-muted">
                    Adjust your status, origin, or search filters to inspect other stones.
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
                        onClick={() => handleSelectDiamond(item.id)}
                        className={`w-full border p-5 text-left transition ${
                          isSelected
                            ? "border-khushi-charcoal bg-khushi-white shadow-sm"
                            : "border-khushi-beige bg-khushi-white hover:border-khushi-gold"
                        }`}
                      >
                        <div className="flex items-start justify-between gap-3">
                          <div>
                            <p className="text-[11px] uppercase tracking-[0.16em] text-khushi-gold">
                              {item.sku} · {formatLabel(item.origin_type)}
                            </p>
                            <h2 className="mt-1 font-serif text-lg text-khushi-charcoal">
                              {item.title}
                            </h2>
                          </div>
                          <span
                            className={`shrink-0 border px-2.5 py-0.5 text-[10px] uppercase tracking-[0.14em] ${getListingStatusStyle(
                              item.listing_status
                            )}`}
                          >
                            {getListingStatusLabel(item.listing_status)}
                          </span>
                        </div>

                        <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-khushi-muted">
                          <span>{formatLabel(item.shape)}</span>
                          <span>{item.carat} ct</span>
                          <span>
                            {item.color} / {item.clarity} / {formatLabel(item.cut)}
                          </span>
                          <span>
                            {formatCurrencyAmount(item.total_price, item.currency)}
                          </span>
                        </div>

                        <div className="mt-2 flex items-center justify-between text-[11px] text-khushi-muted">
                          <span>
                            Supplier: {item.supplier_display_name || "Verified Supplier"}
                          </span>
                          <span>
                            {item.certifications?.length || 0} cert · {item.media?.length || 0}{" "}
                            media
                          </span>
                        </div>
                      </button>
                    );
                  })}

                  {/* Pagination */}
                  <div className="flex items-center justify-between border border-khushi-beige bg-khushi-white px-4 py-3 text-xs text-khushi-muted">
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

            {/* Detail Inspection & Moderation Panel */}
            <section className="lg:col-span-7">
              {loadingDetail ? (
                <div className="border border-khushi-beige bg-khushi-white p-10 text-center text-sm text-khushi-muted">
                  Loading diamond inspection details...
                </div>
              ) : !diamond ? (
                <div className="border border-khushi-beige bg-khushi-white p-10 text-center">
                  <p className="font-serif text-xl text-khushi-charcoal">
                    Select a diamond listing to inspect
                  </p>
                  <p className="mt-2 text-sm text-khushi-muted">
                    Review full 4Cs grading specs, lab certificates, private media, and audit
                    history before recording a decision.
                  </p>
                </div>
              ) : (
                <div className="space-y-6 border border-khushi-beige bg-khushi-white p-7">
                  {/* Stone Summary Header */}
                  <div className="flex flex-wrap items-start justify-between gap-4 border-b border-khushi-beige pb-5">
                    <div>
                      <p className="text-[11px] uppercase tracking-[0.2em] text-khushi-gold">
                        SKU {diamond.sku} · {formatLabel(diamond.origin_type)}
                      </p>
                      <h2 className="mt-1 font-serif text-2xl text-khushi-charcoal">
                        {diamond.title}
                      </h2>
                      <p className="mt-1 text-xs text-khushi-muted">
                        Supplier:{" "}
                        <span className="font-medium text-khushi-charcoal">
                          {diamond.supplier_display_name || "Unknown Supplier"}
                        </span>
                        {diamond.supplier_origin_hub
                          ? ` (${diamond.supplier_origin_hub})`
                          : ""}
                      </p>
                    </div>

                    <span
                      className={`border px-3 py-1 text-[11px] uppercase tracking-[0.16em] ${getListingStatusStyle(
                        diamond.listing_status
                      )}`}
                    >
                      {getListingStatusLabel(diamond.listing_status)}
                    </span>
                  </div>

                  {diamond.moderation_reason && (
                    <div className="border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
                      <p className="text-[11px] font-semibold uppercase tracking-[0.14em]">
                        Current Moderation Note
                      </p>
                      <p className="mt-1">{diamond.moderation_reason}</p>
                    </div>
                  )}

                  {/* 4Cs, Geometry, Pricing */}
                  <div className="grid gap-4 border-b border-khushi-beige pb-5 text-sm sm:grid-cols-3">
                    <div>
                      <p className="text-[11px] uppercase tracking-[0.14em] text-khushi-muted">
                        Shape &amp; Carat
                      </p>
                      <p className="mt-1 font-medium text-khushi-charcoal">
                        {formatLabel(diamond.shape)} · {diamond.carat} ct
                      </p>
                    </div>
                    <div>
                      <p className="text-[11px] uppercase tracking-[0.14em] text-khushi-muted">
                        Color &amp; Clarity
                      </p>
                      <p className="mt-1 font-medium text-khushi-charcoal">
                        {diamond.color} / {diamond.clarity}
                      </p>
                    </div>
                    <div>
                      <p className="text-[11px] uppercase tracking-[0.14em] text-khushi-muted">
                        Cut / Polish / Symmetry
                      </p>
                      <p className="mt-1 font-medium text-khushi-charcoal">
                        {formatLabel(diamond.cut)} / {formatLabel(diamond.polish)} /{" "}
                        {formatLabel(diamond.symmetry)}
                      </p>
                    </div>
                    <div>
                      <p className="text-[11px] uppercase tracking-[0.14em] text-khushi-muted">
                        Fluorescence
                      </p>
                      <p className="mt-1 font-medium text-khushi-charcoal">
                        {formatLabel(diamond.fluorescence)}
                      </p>
                    </div>
                    <div>
                      <p className="text-[11px] uppercase tracking-[0.14em] text-khushi-muted">
                        Measurements / Table / Depth
                      </p>
                      <p className="mt-1 font-medium text-khushi-charcoal">
                        {diamond.measurements_mm || "—"} ·{" "}
                        {diamond.table_pct != null ? `${diamond.table_pct}%` : "—"} /{" "}
                        {diamond.depth_pct != null ? `${diamond.depth_pct}%` : "—"}
                      </p>
                    </div>
                    <div>
                      <p className="text-[11px] uppercase tracking-[0.14em] text-khushi-muted">
                        Quantity &amp; Visibility
                      </p>
                      <p className="mt-1 font-medium text-khushi-charcoal">
                        {diamond.quantity_available} unit(s) ·{" "}
                        {diamond.is_available ? "Available" : "Unavailable"}
                      </p>
                    </div>
                    <div>
                      <p className="text-[11px] uppercase tracking-[0.14em] text-khushi-muted">
                        Price Per Carat
                      </p>
                      <p className="mt-1 font-medium text-khushi-charcoal">
                        {formatCurrencyAmount(diamond.price_per_carat, diamond.currency)}
                      </p>
                    </div>
                    <div>
                      <p className="text-[11px] uppercase tracking-[0.14em] text-khushi-muted">
                        Total Price
                      </p>
                      <p className="mt-1 font-medium text-khushi-charcoal">
                        {formatCurrencyAmount(diamond.total_price, diamond.currency)}
                      </p>
                    </div>
                    <div>
                      <p className="text-[11px] uppercase tracking-[0.14em] text-khushi-muted">
                        Published At
                      </p>
                      <p className="mt-1 font-medium text-khushi-charcoal">
                        {diamond.published_at
                          ? new Date(diamond.published_at).toLocaleString()
                          : "Not published"}
                      </p>
                    </div>
                  </div>

                  {diamond.description && (
                    <div className="border-b border-khushi-beige pb-5">
                      <p className="text-[11px] uppercase tracking-[0.14em] text-khushi-muted">
                        Listing Description
                      </p>
                      <p className="mt-1.5 text-sm leading-relaxed text-khushi-charcoal">
                        {diamond.description}
                      </p>
                    </div>
                  )}

                  {/* Signed Asset Preview Box (on-demand only) */}
                  {signedPreview && (
                    <div className="border border-khushi-gold/50 bg-khushi-ivory p-4">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <p className="text-[11px] uppercase tracking-[0.14em] text-khushi-gold">
                            Short-Lived Signed{" "}
                            {signedPreview.kind === "certification"
                              ? "Certificate"
                              : "Media"}{" "}
                            URL (Expires in {signedPreview.expiresIn}s)
                          </p>
                          <p className="mt-0.5 text-sm font-medium text-khushi-charcoal">
                            {signedPreview.filename} ({signedPreview.mimeType})
                          </p>
                        </div>
                        <div className="flex gap-2">
                          <a
                            href={signedPreview.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="border border-khushi-charcoal px-3 py-1.5 text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal hover:bg-khushi-charcoal hover:text-white"
                          >
                            Open Signed Link
                          </a>
                          <button
                            type="button"
                            onClick={() => setSignedPreview(null)}
                            className="border border-khushi-beige px-3 py-1.5 text-[11px] uppercase tracking-[0.14em] text-khushi-muted hover:border-khushi-charcoal"
                          >
                            Close
                          </button>
                        </div>
                      </div>
                      {signedPreview.mimeType?.startsWith("image/") && (
                        <div className="mt-3 border border-khushi-beige bg-white p-2">
                          {/* eslint-disable-next-line @next/next/no-img-element */}
                          <img
                            src={signedPreview.url}
                            alt={signedPreview.filename || "Diamond signed preview"}
                            className="max-h-72 w-auto object-contain"
                          />
                        </div>
                      )}
                    </div>
                  )}

                  {/* Certifications */}
                  <div className="space-y-3 border-b border-khushi-beige pb-5">
                    <h3 className="font-serif text-lg text-khushi-charcoal">
                      Lab Certifications ({diamond.certifications?.length || 0})
                    </h3>
                    {!diamond.certifications?.length ? (
                      <p className="text-sm text-khushi-muted">
                        No grading certificates attached to this listing.
                      </p>
                    ) : (
                      <div className="space-y-2.5">
                        {diamond.certifications.map((cert) => {
                          const isLoadingCert =
                            loadingAssetKey === `certification:${cert.id}`;
                          return (
                            <div
                              key={cert.id}
                              className="flex flex-wrap items-center justify-between gap-3 border border-khushi-beige bg-khushi-ivory p-4"
                            >
                              <div className="space-y-1">
                                <p className="text-sm font-medium text-khushi-charcoal">
                                  {formatLabel(cert.lab_name)} · #{cert.certificate_number}
                                </p>
                                <p className="text-xs text-khushi-muted">
                                  Issued: {cert.issue_date || "—"}
                                  {cert.has_file && cert.certificate_filename
                                    ? ` · ${cert.certificate_filename} (${formatBytes(
                                        cert.certificate_size_bytes
                                      )})`
                                    : " · Metadata only (no PDF uploaded)"}
                                </p>
                                {isSafeHttpUrl(cert.verification_url) && (
                                  <a
                                    href={cert.verification_url}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    className="inline-block text-xs text-khushi-gold underline"
                                  >
                                    External Lab Verification Link
                                  </a>
                                )}
                              </div>

                              {cert.has_file && (
                                <button
                                  type="button"
                                  disabled={isLoadingCert}
                                  onClick={() =>
                                    handleOpenSignedAsset(
                                      "certification",
                                      diamond.id,
                                      cert.id
                                    )
                                  }
                                  className="border border-khushi-charcoal px-3.5 py-2 text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal transition hover:bg-khushi-charcoal hover:text-white disabled:opacity-50"
                                >
                                  {isLoadingCert
                                    ? "Signing..."
                                    : "Open Signed Certificate"}
                                </button>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>

                  {/* Private Media */}
                  <div className="space-y-3 border-b border-khushi-beige pb-5">
                    <h3 className="font-serif text-lg text-khushi-charcoal">
                      Media Assets ({diamond.media?.length || 0})
                    </h3>
                    {!diamond.media?.length ? (
                      <p className="text-sm text-khushi-muted">
                        No images or videos attached to this listing.
                      </p>
                    ) : (
                      <div className="space-y-2.5">
                        {diamond.media.map((mediaItem) => {
                          const isLoadingMedia = loadingAssetKey === `media:${mediaItem.id}`;
                          return (
                            <div
                              key={mediaItem.id}
                              className="flex flex-wrap items-center justify-between gap-3 border border-khushi-beige bg-khushi-ivory p-4"
                            >
                              <div>
                                <p className="text-sm font-medium text-khushi-charcoal">
                                  {mediaItem.original_filename}
                                  {mediaItem.is_primary ? " (Primary)" : ""}
                                </p>
                                <p className="text-xs text-khushi-muted">
                                  {formatLabel(mediaItem.media_type)} · {mediaItem.mime_type} ·{" "}
                                  {formatBytes(mediaItem.file_size_bytes)}
                                </p>
                              </div>
                              <button
                                type="button"
                                disabled={isLoadingMedia}
                                onClick={() =>
                                  handleOpenSignedAsset("media", diamond.id, mediaItem.id)
                                }
                                className="border border-khushi-charcoal px-3.5 py-2 text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal transition hover:bg-khushi-charcoal hover:text-white disabled:opacity-50"
                              >
                                {isLoadingMedia ? "Signing..." : "Open Signed Preview"}
                              </button>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>

                  {/* Moderation Actions */}
                  <div className="space-y-4 border-b border-khushi-beige pb-5">
                    <h3 className="font-serif text-lg text-khushi-charcoal">
                      Moderation Decision
                    </h3>

                    {diamond.listing_status === "draft" ? (
                      <p className="border border-khushi-beige bg-khushi-ivory px-4 py-3 text-sm text-khushi-muted">
                        Draft listings cannot be moderated until the supplier submits them for
                        review.
                      </p>
                    ) : diamond.listing_status === "rejected" ? (
                      <p className="border border-khushi-beige bg-khushi-ivory px-4 py-3 text-sm text-khushi-muted">
                        Rejected listings cannot be approved or re-moderated until the supplier
                        edits and resubmits the listing.
                      </p>
                    ) : (
                      <>
                        <div>
                          <label
                            htmlFor="moderation-reason"
                            className="block text-xs uppercase tracking-[0.14em] text-khushi-charcoal"
                          >
                            Moderation Reason / Decision Note
                          </label>
                          <textarea
                            id="moderation-reason"
                            rows={3}
                            value={moderationReason}
                            onChange={(e) => setModerationReason(e.target.value)}
                            placeholder="Optional when approving or pausing; required (min 5 characters) when rejecting."
                            className="mt-2 w-full border border-khushi-beige bg-khushi-ivory px-3.5 py-2.5 text-sm text-khushi-charcoal outline-none focus:border-khushi-charcoal"
                          />
                        </div>

                        <div className="flex flex-wrap gap-3">
                          {allowedDecisions.includes("published") && (
                            <button
                              type="button"
                              disabled={submittingDecision}
                              onClick={() => handleModerate("published")}
                              className="bg-emerald-700 px-5 py-2.5 text-xs uppercase tracking-[0.16em] text-white transition hover:bg-emerald-800 disabled:opacity-50"
                            >
                              {submittingDecision ? "Saving..." : "Approve & Publish"}
                            </button>
                          )}
                          {allowedDecisions.includes("unavailable") && (
                            <button
                              type="button"
                              disabled={submittingDecision}
                              onClick={() => handleModerate("unavailable")}
                              className="border border-khushi-charcoal px-5 py-2.5 text-xs uppercase tracking-[0.16em] text-khushi-charcoal transition hover:bg-khushi-charcoal hover:text-white disabled:opacity-50"
                            >
                              Mark Unavailable
                            </button>
                          )}
                          {allowedDecisions.includes("rejected") && (
                            <button
                              type="button"
                              disabled={submittingDecision}
                              onClick={() => handleModerate("rejected")}
                              className="bg-red-700 px-5 py-2.5 text-xs uppercase tracking-[0.16em] text-white transition hover:bg-red-800 disabled:opacity-50"
                            >
                              Reject Listing
                            </button>
                          )}
                        </div>
                      </>
                    )}
                  </div>

                  {/* Audit History Timeline */}
                  <div className="space-y-3">
                    <h3 className="font-serif text-lg text-khushi-charcoal">
                      Audit History ({auditHistory.length})
                    </h3>
                    {auditHistory.length === 0 ? (
                      <p className="text-sm text-khushi-muted">
                        No audit events recorded for this listing yet.
                      </p>
                    ) : (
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
                              <span className="text-khushi-muted">
                                {new Date(entry.created_at).toLocaleString()}
                              </span>
                            </div>
                            <p className="mt-1 text-khushi-muted">
                              Actor: {entry.actor_email || entry.actor_user_id || "System"}
                            </p>
                            {entry.details && Object.keys(entry.details).length > 0 && (
                              <p className="mt-1 text-khushi-charcoal">
                                {Object.entries(entry.details)
                                  .map(([k, v]) => `${k}: ${String(v)}`)
                                  .join(" · ")}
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
