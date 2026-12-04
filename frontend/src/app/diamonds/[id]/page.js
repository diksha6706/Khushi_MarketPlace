"use client";

import Image from "next/image";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { useAuth } from "@/context/AuthContext";
import {
  fetchPublicDiamondCertUrl,
  fetchPublicDiamondDetail,
  fetchPublicDiamondMediaUrl,
  fetchPublicDiamonds,
} from "@/lib/apiClient";
import { ENQUIRY_TYPE_OPTIONS } from "@/lib/diamondConstants";
import { formatCurrencyAmount, formatLabel } from "@/lib/formatters";

const FALLBACK_STONE_IMAGE = "/images/placeholders/hero-solitaire.jpg";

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

export default function PublicDiamondDetailPage() {
  const params = useParams();
  const diamondId = Array.isArray(params?.id) ? params.id[0] : params?.id;
  const { user, isAuthenticated, authFetch } = useAuth();

  const [approvedB2bBusinesses, setApprovedB2bBusinesses] = useState([]);
  const [enquiryOpen, setEnquiryOpen] = useState(false);
  const [enquiryForm, setEnquiryForm] = useState({
    buyer_business_id: "",
    enquiry_type: "price_quote",
    requested_quantity: "1",
    target_price_per_carat: "",
    subject: "",
    buyer_notes: "",
  });
  const [submittingEnquiry, setSubmittingEnquiry] = useState(false);
  const [enquiryError, setEnquiryError] = useState("");
  const [createdEnquiry, setCreatedEnquiry] = useState(null);

  useEffect(() => {
    let active = true;
    if (isAuthenticated && user?.role === "customer") {
      authFetch("/businesses")
        .then((list) => {
          if (!active || !Array.isArray(list)) return;
          const eligible = list.filter(
            (b) =>
              b.account_type === "b2b_buyer" &&
              b.onboarding_status === "approved" &&
              b.is_active
          );
          setApprovedB2bBusinesses(eligible);
        })
        .catch(() => {
          if (active) setApprovedB2bBusinesses([]);
        });
    } else {
      setApprovedB2bBusinesses([]);
    }
    return () => {
      active = false;
    };
  }, [isAuthenticated, user?.role, authFetch]);

  const [state, setState] = useState({
    loading: true,
    diamond: null,
    notFound: false,
    error: "",
  });
  const [similarDiamonds, setSimilarDiamonds] = useState([]);
  const [selectedMediaId, setSelectedMediaId] = useState(null);
  const [failedMediaIds, setFailedMediaIds] = useState({});
  const [assetError, setAssetError] = useState("");
  const [loadingAssetKey, setLoadingAssetKey] = useState("");
  const [signedAsset, setSignedAsset] = useState(null);

  const loadDetail = useCallback(async () => {
    if (!diamondId) {
      setState({
        loading: false,
        diamond: null,
        notFound: true,
        error: "Diamond identifier is missing.",
      });
      return;
    }

    setState({ loading: true, diamond: null, notFound: false, error: "" });
    setSimilarDiamonds([]);
    setSelectedMediaId(null);
    setFailedMediaIds({});
    setSignedAsset(null);
    setAssetError("");
    setEnquiryError("");
    setCreatedEnquiry(null);

    try {
      const data = await fetchPublicDiamondDetail(diamondId);
      setState({
        loading: false,
        diamond: data,
        notFound: false,
        error: "",
      });

      const defaultMedia =
        data.media?.find((m) => m.media_type === "image" && m.is_primary) ||
        data.media?.find((m) => m.media_type === "image") ||
        data.media?.[0] ||
        null;
      setSelectedMediaId(defaultMedia?.id || null);

      try {
        const related = await fetchPublicDiamonds({
          origin_type: data.origin_type,
          sort_by: "newest",
          page: 1,
          page_size: 4,
        });
        const candidates = (related?.items || [])
          .filter((item) => item.id !== data.id)
          .slice(0, 3);
        setSimilarDiamonds(candidates);
      } catch {
        setSimilarDiamonds([]);
      }
    } catch (err) {
      const isMissing = err?.status === 404 || err?.status === 422;
      setState({
        loading: false,
        diamond: null,
        notFound: isMissing,
        error: isMissing
          ? err.message || "Diamond listing not found or unavailable."
          : err.message || "Unable to load diamond dossier right now.",
      });
    }
  }, [diamondId]);

  useEffect(() => {
    loadDetail();
  }, [loadDetail]);

  const diamond = state.diamond;
  const mediaList = useMemo(() => diamond?.media || [], [diamond]);
  const selectedMedia = useMemo(() => {
    if (!mediaList.length) return null;
    return mediaList.find((m) => m.id === selectedMediaId) || mediaList[0];
  }, [mediaList, selectedMediaId]);

  async function handleOpenSignedMedia(mediaItem) {
    if (!diamond || !mediaItem) return;
    setLoadingAssetKey(`media:${mediaItem.id}`);
    setAssetError("");
    try {
      const payload = await fetchPublicDiamondMediaUrl(diamond.id, mediaItem.id);
      if (payload?.url) {
        setSignedAsset({
          kind: "media",
          id: mediaItem.id,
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
      setAssetError(err.message || "Unable to generate signed media preview URL.");
    } finally {
      setLoadingAssetKey("");
    }
  }

  async function handleOpenSignedCert(cert) {
    if (!diamond || !cert) return;
    setLoadingAssetKey(`cert:${cert.id}`);
    setAssetError("");
    try {
      const payload = await fetchPublicDiamondCertUrl(diamond.id, cert.id);
      if (payload?.url) {
        setSignedAsset({
          kind: "certification",
          id: cert.id,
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
      setAssetError(
        err.message || "Unable to generate signed laboratory certificate URL."
      );
    } finally {
      setLoadingAssetKey("");
    }
  }

  async function handleSubmitEnquiry(event) {
    event.preventDefault();
    if (!diamond) return;
    setEnquiryError("");

    const qty = Number.parseInt(enquiryForm.requested_quantity, 10);
    if (!Number.isFinite(qty) || qty < 1 || qty > diamond.quantity_available) {
      setEnquiryError(
        `Requested quantity must be between 1 and ${diamond.quantity_available}.`
      );
      return;
    }

    const trimmedTarget = enquiryForm.target_price_per_carat.trim();
    if (
      trimmedTarget !== "" &&
      (!Number.isFinite(Number(trimmedTarget)) || Number(trimmedTarget) <= 0)
    ) {
      setEnquiryError("Target price per carat must be greater than 0.");
      return;
    }

    if (enquiryForm.subject.trim().length < 3) {
      setEnquiryError("Subject must be at least 3 characters.");
      return;
    }
    if (enquiryForm.buyer_notes.trim().length < 5) {
      setEnquiryError("Please enter at least 5 characters of enquiry notes.");
      return;
    }

    setSubmittingEnquiry(true);
    try {
      const created = await authFetch("/enquiries", {
        method: "POST",
        body: {
          diamond_id: diamond.id,
          buyer_business_id: enquiryForm.buyer_business_id || null,
          enquiry_type: enquiryForm.enquiry_type,
          requested_quantity: qty,
          subject: enquiryForm.subject.trim(),
          buyer_notes: enquiryForm.buyer_notes.trim(),
          target_price_per_carat: trimmedTarget || null,
        },
      });
      setCreatedEnquiry(created.enquiry);
      setEnquiryOpen(false);
    } catch (err) {
      setEnquiryError(err.message || "Unable to submit diamond enquiry.");
    } finally {
      setSubmittingEnquiry(false);
    }
  }

  const activeImageSrc =
    selectedMedia &&
    selectedMedia.media_type === "image" &&
    selectedMedia.access_url &&
    !failedMediaIds[selectedMedia.id]
      ? selectedMedia.access_url
      : FALLBACK_STONE_IMAGE;
  const usingFallbackPreview = activeImageSrc === FALLBACK_STONE_IMAGE;

  return (
    <div className="flex min-h-screen flex-col bg-khushi-ivory">
      <SiteHeader />
      <main className="flex-1">
        {state.loading ? (
          <section
            aria-label="Loading diamond dossier"
            className="mx-auto max-w-7xl px-5 py-14 sm:px-8"
          >
            <div className="mb-6 h-4 w-48 bg-khushi-beige/60" />
            <div className="grid gap-10 lg:grid-cols-12">
              <div className="aspect-[4/3] border border-khushi-beige bg-khushi-beige/40 lg:col-span-6" />
              <div className="space-y-4 border border-khushi-beige bg-khushi-white p-8 lg:col-span-6">
                <div className="h-4 w-1/3 bg-khushi-beige/60" />
                <div className="h-9 w-3/4 bg-khushi-beige/60" />
                <div className="h-24 w-full bg-khushi-beige/40" />
              </div>
            </div>
          </section>
        ) : state.notFound ? (
          <section className="mx-auto max-w-2xl px-6 py-20 text-center">
            <div className="border border-khushi-beige bg-khushi-white p-10">
              <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                Listing Unavailable
              </p>
              <h1 className="mt-2 font-serif text-3xl text-khushi-charcoal">
                Diamond Listing Not Found
              </h1>
              <p className="mt-3 text-sm leading-relaxed text-khushi-charcoal/75">
                This diamond is either unavailable, awaiting admin moderation, or no longer
                published on the KHUSHI exchange.
              </p>
              <Link
                href="/#featured-catalogue"
                className="mt-7 inline-block border border-khushi-charcoal bg-khushi-charcoal px-6 py-3 text-xs uppercase tracking-[0.18em] text-khushi-ivory transition-colors hover:bg-khushi-charcoal/90"
              >
                Browse Published Catalogue
              </Link>
            </div>
          </section>
        ) : state.error ? (
          <section className="mx-auto max-w-2xl px-6 py-20 text-center">
            <div className="border border-khushi-beige bg-khushi-white p-10">
              <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                Connection Issue
              </p>
              <h1 className="mt-2 font-serif text-3xl text-khushi-charcoal">
                Unable to Load Diamond Dossier
              </h1>
              <p className="mt-3 text-sm text-khushi-charcoal/75">{state.error}</p>
              <div className="mt-7 flex flex-wrap justify-center gap-3">
                <button
                  type="button"
                  onClick={loadDetail}
                  className="border border-khushi-charcoal bg-khushi-charcoal px-6 py-3 text-xs uppercase tracking-[0.18em] text-khushi-ivory"
                >
                  Retry
                </button>
                <Link
                  href="/#featured-catalogue"
                  className="border border-khushi-gold px-6 py-3 text-xs uppercase tracking-[0.18em] text-khushi-charcoal hover:bg-khushi-ivory"
                >
                  Return to Catalogue
                </Link>
              </div>
            </div>
          </section>
        ) : diamond ? (
          <div className="mx-auto max-w-7xl px-5 py-10 sm:px-8 sm:py-14">
            {/* Breadcrumb */}
            <nav
              aria-label="Breadcrumb"
              className="mb-8 flex flex-wrap items-center justify-between gap-4 border-b border-khushi-beige pb-4 text-xs"
            >
              <div className="flex flex-wrap items-center gap-2 text-khushi-charcoal/70">
                <Link
                  href="/#featured-catalogue"
                  className="uppercase tracking-[0.16em] hover:text-khushi-gold"
                >
                  Catalogue
                </Link>
                <span aria-hidden="true">/</span>
                <span className="uppercase tracking-[0.16em]">
                  {formatLabel(diamond.origin_type)}
                </span>
                <span aria-hidden="true">/</span>
                <span className="font-medium text-khushi-charcoal">
                  SKU {diamond.sku}
                </span>
              </div>

              <Link
                href="/#featured-catalogue"
                className="text-[11px] uppercase tracking-[0.16em] text-khushi-gold underline underline-offset-4 hover:text-khushi-charcoal"
              >
                Back to Catalogue
              </Link>
            </nav>

            {/* Primary Split Layout */}
            <div className="grid gap-10 lg:grid-cols-12">
              {/* Media Gallery */}
              <div className="space-y-4 lg:col-span-6">
                <div className="relative aspect-[4/3] w-full overflow-hidden border border-khushi-beige bg-khushi-white">
                  {selectedMedia?.media_type === "video" ? (
                    <div className="flex h-full flex-col items-center justify-center bg-khushi-ivory p-8 text-center">
                      <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                        Diamond Inspection Video
                      </p>
                      <h2 className="mt-2 font-serif text-2xl text-khushi-charcoal">
                        {selectedMedia.original_filename}
                      </h2>
                      <p className="mt-2 text-xs text-khushi-charcoal/75">
                        {selectedMedia.mime_type} ·{" "}
                        {formatBytes(selectedMedia.file_size_bytes)}
                      </p>
                      <button
                        type="button"
                        disabled={loadingAssetKey === `media:${selectedMedia.id}`}
                        onClick={() => handleOpenSignedMedia(selectedMedia)}
                        className="mt-5 border border-khushi-charcoal bg-khushi-charcoal px-5 py-2.5 text-xs uppercase tracking-[0.16em] text-khushi-ivory disabled:opacity-50"
                      >
                        {loadingAssetKey === `media:${selectedMedia.id}`
                          ? "Signing Video URL..."
                          : "Open Signed Video"}
                      </button>
                    </div>
                  ) : (
                    <Image
                      src={activeImageSrc}
                      alt={
                        usingFallbackPreview
                          ? `${diamond.title} studio preview placeholder`
                          : diamond.title
                      }
                      fill
                      unoptimized={!usingFallbackPreview}
                      sizes="(max-width: 1024px) 100vw, 50vw"
                      className="object-cover"
                      onError={() => {
                        if (selectedMedia?.id) {
                          setFailedMediaIds((prev) => ({
                            ...prev,
                            [selectedMedia.id]: true,
                          }));
                        }
                      }}
                    />
                  )}
                  <span className="absolute left-3 top-3 border border-khushi-beige bg-khushi-white/95 px-3 py-1 text-[10px] uppercase tracking-[0.16em] text-khushi-charcoal">
                    {formatLabel(diamond.origin_type)}
                  </span>
                </div>

                {mediaList.length > 0 && (
                  <div className="space-y-3 border border-khushi-beige bg-khushi-white p-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal/70">
                        Attached Media Assets ({mediaList.length})
                      </p>
                      {selectedMedia && (
                        <button
                          type="button"
                          disabled={loadingAssetKey === `media:${selectedMedia.id}`}
                          onClick={() => handleOpenSignedMedia(selectedMedia)}
                          className="border border-khushi-charcoal px-3 py-1.5 text-[10px] uppercase tracking-[0.16em] text-khushi-charcoal transition-colors hover:bg-khushi-charcoal hover:text-khushi-ivory disabled:opacity-50"
                        >
                          {loadingAssetKey === `media:${selectedMedia.id}`
                            ? "Generating URL..."
                            : "Open Signed Preview"}
                        </button>
                      )}
                    </div>

                    <div className="flex flex-wrap gap-2">
                      {mediaList.map((mediaItem, idx) => {
                        const isSelected = selectedMedia?.id === mediaItem.id;
                        return (
                          <button
                            key={mediaItem.id}
                            type="button"
                            onClick={() => setSelectedMediaId(mediaItem.id)}
                            className={`border px-3 py-2 text-left text-xs transition-colors ${
                              isSelected
                                ? "border-khushi-charcoal bg-khushi-charcoal text-khushi-ivory"
                                : "border-khushi-beige bg-khushi-ivory text-khushi-charcoal hover:border-khushi-gold"
                            }`}
                          >
                            <span className="block font-medium">
                              {formatLabel(mediaItem.media_type)} #{idx + 1}
                              {mediaItem.is_primary ? " · Primary" : ""}
                            </span>
                            <span className="block text-[10px] opacity-80">
                              {mediaItem.original_filename}
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                )}

                {assetError && (
                  <div
                    role="alert"
                    className="border border-red-200 bg-red-50 px-4 py-3 text-xs text-red-700"
                  >
                    {assetError}
                  </div>
                )}

                {signedAsset && (
                  <div className="border border-khushi-gold/60 bg-khushi-white p-4 text-xs">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <p className="text-[10px] uppercase tracking-[0.16em] text-khushi-gold">
                          Short-Lived Signed{" "}
                          {signedAsset.kind === "certification"
                            ? "Certificate"
                            : "Media"}{" "}
                          Link (Expires in {signedAsset.expiresIn}s)
                        </p>
                        <p className="mt-0.5 font-medium text-khushi-charcoal">
                          {signedAsset.filename} ({signedAsset.mimeType})
                        </p>
                      </div>
                      <a
                        href={signedAsset.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="border border-khushi-charcoal px-3 py-1.5 text-[10px] uppercase tracking-[0.16em] text-khushi-charcoal hover:bg-khushi-charcoal hover:text-khushi-ivory"
                      >
                        Open Signed Link
                      </a>
                    </div>
                  </div>
                )}
              </div>

              {/* Primary Information, Pricing, Supplier & Trade Info */}
              <div className="space-y-6 lg:col-span-6">
                <section className="border border-khushi-beige bg-khushi-white p-7 sm:p-8">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                      {formatLabel(diamond.origin_type)} · SKU {diamond.sku}
                    </p>
                    <span className="border border-emerald-200 bg-emerald-50 px-3 py-1 text-[10px] uppercase tracking-[0.16em] text-emerald-800">
                      Available · {diamond.quantity_available} unit
                      {diamond.quantity_available === 1 ? "" : "s"}
                    </span>
                  </div>

                  <h1 className="mt-3 font-serif text-3xl font-medium text-khushi-charcoal sm:text-4xl">
                    {diamond.title}
                  </h1>

                  <p className="mt-2 text-xs text-khushi-charcoal/75">
                    Supplied by{" "}
                    <span className="font-medium text-khushi-charcoal">
                      {diamond.supplier_display_name}
                    </span>
                    {diamond.supplier_origin_hub
                      ? ` · ${diamond.supplier_origin_hub}`
                      : ""}
                  </p>

                  {/* Pricing */}
                  <div className="mt-6 grid gap-4 border-y border-khushi-beige py-5 sm:grid-cols-2">
                    <div>
                      <p className="text-[10px] uppercase tracking-[0.18em] text-khushi-charcoal/60">
                        Total Price ({diamond.currency})
                      </p>
                      <p className="mt-1 font-serif text-3xl font-semibold text-khushi-charcoal">
                        {formatCurrencyAmount(diamond.total_price, diamond.currency)}
                      </p>
                    </div>
                    <div>
                      <p className="text-[10px] uppercase tracking-[0.18em] text-khushi-charcoal/60">
                        Price Per Carat
                      </p>
                      <p className="mt-1 font-serif text-2xl font-medium text-khushi-charcoal">
                        {formatCurrencyAmount(
                          diamond.price_per_carat,
                          diamond.currency
                        )}
                      </p>
                    </div>
                  </div>

                  {diamond.description && (
                    <p className="mt-5 text-sm leading-relaxed text-khushi-charcoal/85">
                      {diamond.description}
                    </p>
                  )}

                  {/* Quick 4Cs Highlights */}
                  <dl className="mt-6 grid grid-cols-2 gap-4 bg-khushi-ivory p-4 text-xs sm:grid-cols-4">
                    <div>
                      <dt className="text-[10px] uppercase tracking-wider text-khushi-charcoal/60">
                        Shape
                      </dt>
                      <dd className="mt-1 font-medium text-khushi-charcoal">
                        {formatLabel(diamond.shape)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-[10px] uppercase tracking-wider text-khushi-charcoal/60">
                        Carat
                      </dt>
                      <dd className="mt-1 font-medium text-khushi-charcoal">
                        {diamond.carat} ct
                      </dd>
                    </div>
                    <div>
                      <dt className="text-[10px] uppercase tracking-wider text-khushi-charcoal/60">
                        Color
                      </dt>
                      <dd className="mt-1 font-medium text-khushi-charcoal">
                        {diamond.color}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-[10px] uppercase tracking-wider text-khushi-charcoal/60">
                        Clarity
                      </dt>
                      <dd className="mt-1 font-medium text-khushi-charcoal">
                        {diamond.clarity}
                      </dd>
                    </div>
                  </dl>
                </section>

                {/* Verified Supplier Card (Public Info Only) */}
                <section className="border border-khushi-beige bg-khushi-white p-6">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <p className="text-[10px] uppercase tracking-[0.2em] text-khushi-gold">
                        Verified Supplier Attribution
                      </p>
                      <h2 className="mt-1 font-serif text-xl font-medium text-khushi-charcoal">
                        {diamond.supplier_display_name}
                      </h2>
                      <p className="mt-1 text-xs text-khushi-charcoal/70">
                        Origin Hub: {diamond.supplier_origin_hub || "Verified KHUSHI Hub"}
                      </p>
                    </div>
                    <span className="border border-khushi-gold/50 bg-khushi-ivory px-3 py-1 text-[10px] uppercase tracking-[0.16em] text-khushi-charcoal">
                      Approved KHUSHI Supplier
                    </span>
                  </div>
                </section>

                {/* Trade, Enquiry & Quotation Access (Non-reserving; no cart/checkout yet) */}
                <section className="border border-khushi-beige bg-khushi-white p-6">
                  <p className="text-[10px] uppercase tracking-[0.2em] text-khushi-gold">
                    Trade &amp; Enquiry Desk
                  </p>
                  <h2 className="mt-1 font-serif text-xl font-medium text-khushi-charcoal">
                    B2B &amp; Collector Sourcing
                  </h2>

                  {!isAuthenticated ? (
                    <>
                      <p className="mt-2 text-xs leading-relaxed text-khushi-charcoal/75">
                        Register or sign in with your KHUSHI collector or trade account
                        to submit an enquiry or request a supplier quotation on this
                        diamond.
                      </p>
                      <div className="mt-4 flex flex-wrap gap-3">
                        <Link
                          href="/auth/register"
                          className="border border-khushi-charcoal bg-khushi-charcoal px-5 py-2.5 text-[11px] uppercase tracking-[0.16em] text-khushi-ivory"
                        >
                          Register Account
                        </Link>
                        <Link
                          href="/auth/login"
                          className="border border-khushi-gold px-5 py-2.5 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal hover:bg-khushi-ivory"
                        >
                          Sign In
                        </Link>
                      </div>
                    </>
                  ) : user?.role !== "customer" ? (
                    <>
                      <p className="mt-2 text-xs leading-relaxed text-khushi-charcoal/75">
                        Signed in as {user?.full_name || user?.email} (
                        {formatLabel(user?.role)}). Buyer enquiries are restricted to
                        customer and B2B buyer accounts.
                      </p>
                      <div className="mt-4 flex flex-wrap gap-3">
                        <Link
                          href={
                            user?.role === "supplier"
                              ? "/supplier/enquiries"
                              : "/admin/enquiries"
                          }
                          className="border border-khushi-charcoal bg-khushi-charcoal px-5 py-2.5 text-[11px] uppercase tracking-[0.16em] text-khushi-ivory"
                        >
                          Open Enquiry Queue
                        </Link>
                      </div>
                    </>
                  ) : createdEnquiry ? (
                    <div className="mt-3 space-y-3 border border-emerald-200 bg-emerald-50 p-4 text-xs text-emerald-900">
                      <p className="font-semibold uppercase tracking-[0.14em]">
                        Enquiry Submitted · {createdEnquiry.enquiry_code}
                      </p>
                      <p>
                        Your enquiry has been routed privately to{" "}
                        {createdEnquiry.supplier_display_name}. Inventory is not
                        reserved until a future purchase checkout stage.
                      </p>
                      <Link
                        href={`/account/enquiries?enquiryId=${createdEnquiry.id}`}
                        className="inline-block border border-emerald-800 bg-emerald-800 px-4 py-2 text-[10px] uppercase tracking-[0.16em] text-white"
                      >
                        View in My Enquiries
                      </Link>
                    </div>
                  ) : (
                    <>
                      <p className="mt-2 text-xs leading-relaxed text-khushi-charcoal/75">
                        Request pricing, viewing appointments, or parcel specifications
                        from {diamond.supplier_display_name}. Submitting an enquiry or
                        accepting a quotation does not reserve inventory or place an
                        order.
                      </p>
                      {!enquiryOpen ? (
                        <div className="mt-4 flex flex-wrap gap-3">
                          {diamond.is_available ? (
                            <Link
                              href={`/checkout?source=catalogue&diamondId=${encodeURIComponent(
                                diamond.id
                              )}`}
                              className="border border-khushi-gold bg-khushi-gold px-5 py-2.5 text-[11px] font-medium uppercase tracking-[0.16em] text-khushi-white transition hover:bg-khushi-gold/90"
                            >
                              Order Now
                            </Link>
                          ) : (
                            <span className="border border-khushi-beige bg-khushi-ivory px-5 py-2.5 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal/50">
                              Currently Reserved / Sold
                            </span>
                          )}
                          <button
                            type="button"
                            onClick={() => {
                              setEnquiryError("");
                              setEnquiryForm((prev) => ({
                                ...prev,
                                subject:
                                  prev.subject || `Quote request for ${diamond.sku}`,
                              }));
                              setEnquiryOpen(true);
                            }}
                            className="border border-khushi-charcoal bg-khushi-charcoal px-5 py-2.5 text-[11px] uppercase tracking-[0.16em] text-khushi-ivory transition hover:bg-khushi-charcoal/90"
                          >
                            Request Enquiry / Quote
                          </button>
                          <Link
                            href="/account/enquiries"
                            className="border border-khushi-gold px-5 py-2.5 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal hover:bg-khushi-ivory"
                          >
                            My Enquiries &amp; Quotes
                          </Link>
                        </div>
                      ) : (
                        <form
                          onSubmit={handleSubmitEnquiry}
                          className="mt-4 space-y-3 border-t border-khushi-beige pt-4 text-xs"
                        >
                          {enquiryError && (
                            <div
                              role="alert"
                              className="border border-red-200 bg-red-50 px-3 py-2 text-red-700"
                            >
                              {enquiryError}
                            </div>
                          )}

                          {approvedB2bBusinesses.length > 0 && (
                            <div>
                              <label
                                htmlFor="enquiry-account"
                                className="block text-[10px] uppercase tracking-wider text-khushi-charcoal/70"
                              >
                                Enquiry Buyer Context
                              </label>
                              <select
                                id="enquiry-account"
                                value={enquiryForm.buyer_business_id}
                                onChange={(e) =>
                                  setEnquiryForm((prev) => ({
                                    ...prev,
                                    buyer_business_id: e.target.value,
                                  }))
                                }
                                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory px-3 py-2 text-xs text-khushi-charcoal"
                              >
                                <option value="">
                                  Personal Collector ({user?.full_name})
                                </option>
                                {approvedB2bBusinesses.map((biz) => (
                                  <option key={biz.id} value={biz.id}>
                                    B2B Buyer: {biz.trade_name || biz.legal_name}
                                  </option>
                                ))}
                              </select>
                            </div>
                          )}

                          <div className="grid gap-3 sm:grid-cols-2">
                            <div>
                              <label
                                htmlFor="enquiry-type"
                                className="block text-[10px] uppercase tracking-wider text-khushi-charcoal/70"
                              >
                                Enquiry Type
                              </label>
                              <select
                                id="enquiry-type"
                                value={enquiryForm.enquiry_type}
                                onChange={(e) =>
                                  setEnquiryForm((prev) => ({
                                    ...prev,
                                    enquiry_type: e.target.value,
                                  }))
                                }
                                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory px-3 py-2 text-xs text-khushi-charcoal"
                              >
                                {ENQUIRY_TYPE_OPTIONS.map((opt) => (
                                  <option key={opt.value} value={opt.value}>
                                    {opt.label}
                                  </option>
                                ))}
                              </select>
                            </div>
                            <div>
                              <label
                                htmlFor="enquiry-qty"
                                className="block text-[10px] uppercase tracking-wider text-khushi-charcoal/70"
                              >
                                Requested Quantity (Max {diamond.quantity_available})
                              </label>
                              <input
                                id="enquiry-qty"
                                type="number"
                                min="1"
                                max={diamond.quantity_available}
                                value={enquiryForm.requested_quantity}
                                onChange={(e) =>
                                  setEnquiryForm((prev) => ({
                                    ...prev,
                                    requested_quantity: e.target.value,
                                  }))
                                }
                                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory px-3 py-2 text-xs text-khushi-charcoal"
                              />
                            </div>
                          </div>

                          <div className="grid gap-3 sm:grid-cols-2">
                            <div>
                              <label
                                htmlFor="enquiry-subject"
                                className="block text-[10px] uppercase tracking-wider text-khushi-charcoal/70"
                              >
                                Subject *
                              </label>
                              <input
                                id="enquiry-subject"
                                type="text"
                                required
                                value={enquiryForm.subject}
                                onChange={(e) =>
                                  setEnquiryForm((prev) => ({
                                    ...prev,
                                    subject: e.target.value,
                                  }))
                                }
                                placeholder="e.g., Best trade quote for GIA stone"
                                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory px-3 py-2 text-xs text-khushi-charcoal"
                              />
                            </div>
                            <div>
                              <label
                                htmlFor="enquiry-target-price"
                                className="block text-[10px] uppercase tracking-wider text-khushi-charcoal/70"
                              >
                                Target Price / Carat ({diamond.currency}, Optional)
                              </label>
                              <input
                                id="enquiry-target-price"
                                type="number"
                                step="0.01"
                                min="0.01"
                                value={enquiryForm.target_price_per_carat}
                                onChange={(e) =>
                                  setEnquiryForm((prev) => ({
                                    ...prev,
                                    target_price_per_carat: e.target.value,
                                  }))
                                }
                                placeholder="e.g., 400000"
                                className="mt-1 w-full border border-khushi-beige bg-khushi-ivory px-3 py-2 text-xs text-khushi-charcoal"
                              />
                            </div>
                          </div>

                          <div>
                            <label
                              htmlFor="enquiry-notes"
                              className="block text-[10px] uppercase tracking-wider text-khushi-charcoal/70"
                            >
                              Enquiry Message &amp; Requirements *
                            </label>
                            <textarea
                              id="enquiry-notes"
                              rows={3}
                              required
                              value={enquiryForm.buyer_notes}
                              onChange={(e) =>
                                setEnquiryForm((prev) => ({
                                  ...prev,
                                  buyer_notes: e.target.value,
                                }))
                              }
                              placeholder="Share target terms, inspection preference, or delivery requirements..."
                              className="mt-1 w-full border border-khushi-beige bg-khushi-ivory px-3 py-2 text-xs text-khushi-charcoal"
                            />
                          </div>

                          <div className="flex flex-wrap gap-2 pt-1">
                            <button
                              type="submit"
                              disabled={submittingEnquiry}
                              className="border border-khushi-charcoal bg-khushi-charcoal px-5 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-ivory disabled:opacity-50"
                            >
                              {submittingEnquiry ? "Submitting..." : "Submit Enquiry"}
                            </button>
                            <button
                              type="button"
                              onClick={() => setEnquiryOpen(false)}
                              className="border border-khushi-beige px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal"
                            >
                              Cancel
                            </button>
                          </div>
                        </form>
                      )}
                    </>
                  )}
                </section>
              </div>
            </div>

            {/* Detailed Grading Specifications & Certifications */}
            <div className="mt-10 grid gap-8 lg:grid-cols-12">
              <section className="border border-khushi-beige bg-khushi-white p-7 lg:col-span-7">
                <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                  Technical Dossier
                </p>
                <h2 className="mt-1 font-serif text-2xl font-medium text-khushi-charcoal">
                  Complete Grading &amp; Proportions
                </h2>

                <dl className="mt-6 grid gap-4 border-t border-khushi-beige pt-5 text-sm sm:grid-cols-3">
                  <div>
                    <dt className="text-[10px] uppercase tracking-[0.16em] text-khushi-charcoal/60">
                      Provenance
                    </dt>
                    <dd className="mt-1 font-medium text-khushi-charcoal">
                      {formatLabel(diamond.origin_type)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[10px] uppercase tracking-[0.16em] text-khushi-charcoal/60">
                      Cut Grade
                    </dt>
                    <dd className="mt-1 font-medium text-khushi-charcoal">
                      {diamond.cut ? formatLabel(diamond.cut) : "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[10px] uppercase tracking-[0.16em] text-khushi-charcoal/60">
                      Polish
                    </dt>
                    <dd className="mt-1 font-medium text-khushi-charcoal">
                      {formatLabel(diamond.polish)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[10px] uppercase tracking-[0.16em] text-khushi-charcoal/60">
                      Symmetry
                    </dt>
                    <dd className="mt-1 font-medium text-khushi-charcoal">
                      {formatLabel(diamond.symmetry)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[10px] uppercase tracking-[0.16em] text-khushi-charcoal/60">
                      Fluorescence
                    </dt>
                    <dd className="mt-1 font-medium text-khushi-charcoal">
                      {formatLabel(diamond.fluorescence)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[10px] uppercase tracking-[0.16em] text-khushi-charcoal/60">
                      Measurements (mm)
                    </dt>
                    <dd className="mt-1 font-medium text-khushi-charcoal">
                      {diamond.measurements_mm || "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[10px] uppercase tracking-[0.16em] text-khushi-charcoal/60">
                      Table %
                    </dt>
                    <dd className="mt-1 font-medium text-khushi-charcoal">
                      {diamond.table_pct != null ? `${diamond.table_pct}%` : "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[10px] uppercase tracking-[0.16em] text-khushi-charcoal/60">
                      Depth %
                    </dt>
                    <dd className="mt-1 font-medium text-khushi-charcoal">
                      {diamond.depth_pct != null ? `${diamond.depth_pct}%` : "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[10px] uppercase tracking-[0.16em] text-khushi-charcoal/60">
                      Published On
                    </dt>
                    <dd className="mt-1 font-medium text-khushi-charcoal">
                      {diamond.published_at
                        ? new Date(diamond.published_at).toLocaleDateString()
                        : "—"}
                    </dd>
                  </div>
                </dl>
              </section>

              <section className="border border-khushi-beige bg-khushi-white p-7 lg:col-span-5">
                <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                  Gemological Reports
                </p>
                <h2 className="mt-1 font-serif text-2xl font-medium text-khushi-charcoal">
                  Certifications ({diamond.certifications?.length || 0})
                </h2>

                {!diamond.certifications?.length ? (
                  <p className="mt-5 border-t border-khushi-beige pt-4 text-sm text-khushi-charcoal/70">
                    No laboratory certificates recorded on this listing.
                  </p>
                ) : (
                  <div className="mt-5 space-y-3 border-t border-khushi-beige pt-5">
                    {diamond.certifications.map((cert) => {
                      const isSigning = loadingAssetKey === `cert:${cert.id}`;
                      return (
                        <div
                          key={cert.id}
                          className="border border-khushi-beige bg-khushi-ivory p-4"
                        >
                          <div className="flex flex-wrap items-start justify-between gap-2">
                            <div>
                              <p className="text-sm font-medium text-khushi-charcoal">
                                {cert.lab_name} #{cert.certificate_number}
                              </p>
                              <p className="mt-1 text-xs text-khushi-charcoal/70">
                                Issue Date: {cert.issue_date || "—"}
                                {cert.has_file && cert.certificate_filename
                                  ? ` · ${cert.certificate_filename}`
                                  : ""}
                              </p>
                            </div>
                            {cert.has_file && (
                              <button
                                type="button"
                                disabled={isSigning}
                                onClick={() => handleOpenSignedCert(cert)}
                                className="border border-khushi-charcoal px-3 py-1.5 text-[10px] uppercase tracking-[0.16em] text-khushi-charcoal hover:bg-khushi-charcoal hover:text-khushi-ivory disabled:opacity-50"
                              >
                                {isSigning ? "Signing..." : "View Signed Certificate"}
                              </button>
                            )}
                          </div>
                          {isSafeHttpUrl(cert.verification_url) && (
                            <a
                              href={cert.verification_url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="mt-2 inline-block text-xs text-khushi-gold underline underline-offset-4 hover:text-khushi-charcoal"
                            >
                              Verify on {cert.lab_name} Portal
                            </a>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>
            </div>

            {/* Related / Similar Published Diamonds (only shown when real matches exist) */}
            {similarDiamonds.length > 0 && (
              <section className="mt-12 border-t border-khushi-beige pt-10">
                <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                  Live Exchange Selection
                </p>
                <h2 className="mt-1 font-serif text-2xl font-medium text-khushi-charcoal sm:text-3xl">
                  Similar {formatLabel(diamond.origin_type)} Diamonds
                </h2>

                <div className="mt-6 grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
                  {similarDiamonds.map((item) => {
                    const simMedia =
                      item.media?.find(
                        (m) => m.media_type === "image" && m.is_primary && m.access_url
                      ) || item.media?.find((m) => m.media_type === "image" && m.access_url);
                    const simImg =
                      simMedia?.access_url && !failedMediaIds[simMedia.id]
                        ? simMedia.access_url
                        : FALLBACK_STONE_IMAGE;
                    const simFallback = simImg === FALLBACK_STONE_IMAGE;

                    return (
                      <article
                        key={item.id}
                        className="flex flex-col border border-khushi-beige bg-khushi-white transition-colors hover:border-khushi-gold"
                      >
                        <div className="relative aspect-[4/3] w-full overflow-hidden border-b border-khushi-beige bg-khushi-ivory">
                          <Image
                            src={simImg}
                            alt={
                              simFallback
                                ? `${item.title} studio preview placeholder`
                                : item.title
                            }
                            fill
                            unoptimized={!simFallback}
                            sizes="(max-width: 640px) 100vw, 33vw"
                            className="object-cover"
                            onError={() => {
                              if (simMedia?.id) {
                                setFailedMediaIds((prev) => ({
                                  ...prev,
                                  [simMedia.id]: true,
                                }));
                              }
                            }}
                          />
                        </div>
                        <div className="flex flex-1 flex-col justify-between p-5">
                          <div>
                            <p className="text-[10px] uppercase tracking-[0.16em] text-khushi-gold">
                              {item.supplier_display_name}
                            </p>
                            <h3 className="mt-1 font-serif text-xl font-medium text-khushi-charcoal">
                              <Link
                                href={`/diamonds/${item.id}`}
                                className="hover:text-khushi-gold"
                              >
                                {item.title}
                              </Link>
                            </h3>
                            <p className="mt-2 text-xs text-khushi-charcoal/70">
                              {item.carat} ct · {item.color} / {item.clarity} ·{" "}
                              {formatLabel(item.shape)}
                            </p>
                          </div>
                          <div className="mt-4 flex items-center justify-between border-t border-khushi-beige pt-3">
                            <span className="font-serif text-lg font-semibold text-khushi-charcoal">
                              {formatCurrencyAmount(item.total_price, item.currency)}
                            </span>
                            <Link
                              href={`/diamonds/${item.id}`}
                              className="text-[10px] uppercase tracking-[0.16em] text-khushi-charcoal underline underline-offset-4 hover:text-khushi-gold"
                            >
                              View Details
                            </Link>
                          </div>
                        </div>
                      </article>
                    );
                  })}
                </div>
              </section>
            )}
          </div>
        ) : null}
      </main>
      <SiteFooter />
    </div>
  );
}
