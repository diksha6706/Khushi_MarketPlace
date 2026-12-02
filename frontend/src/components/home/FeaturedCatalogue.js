"use client";

import Image from "next/image";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { fetchPublicDiamonds } from "@/lib/apiClient";
import { formatCurrencyAmount, formatLabel } from "@/lib/formatters";

// Temporary local fallback asset when a published diamond has no presigned media URL yet.
const FALLBACK_STONE_IMAGE = "/images/placeholders/hero-solitaire.jpg";

export default function FeaturedCatalogue({
  originFilter,
  shapeFilter,
  onOriginChange,
  onClearFilters,
}) {
  const [state, setState] = useState({
    loading: true,
    items: [],
    total: 0,
    error: "",
  });

  const loadDiamonds = useCallback(async () => {
    setState((prev) => ({ ...prev, loading: true, error: "" }));
    try {
      const data = await fetchPublicDiamonds({
        origin_type: originFilter || undefined,
        shape: shapeFilter || undefined,
        sort_by: "newest",
        page: 1,
        page_size: 6,
      });
      setState({
        loading: false,
        items: Array.isArray(data.items) ? data.items : [],
        total: typeof data.total === "number" ? data.total : 0,
        error: "",
      });
    } catch (err) {
      setState({
        loading: false,
        items: [],
        total: 0,
        error: err.message || "Catalogue service is temporarily unavailable.",
      });
    }
  }, [originFilter, shapeFilter]);

  useEffect(() => {
    loadDiamonds();
  }, [loadDiamonds]);

  const hasActiveFilters = Boolean(originFilter || shapeFilter);

  return (
    <section
      id="featured-catalogue"
      className="border-b border-khushi-beige bg-khushi-white py-16 sm:py-24"
    >
      <div className="mx-auto max-w-7xl px-5 sm:px-8">
        <div className="flex flex-col justify-between gap-6 border-b border-khushi-beige pb-6 md:flex-row md:items-end">
          <div>
            <p className="text-[11px] uppercase tracking-[0.24em] text-khushi-gold">
              Live Moderated Inventory
            </p>
            <h2 className="mt-2 font-serif text-3xl font-medium text-khushi-charcoal sm:text-4xl">
              Featured Diamond Catalogue
            </h2>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {[
              { value: "", label: "All Origins" },
              { value: "natural", label: "Natural" },
              { value: "lab_grown", label: "Lab-Grown" },
            ].map((tab) => {
              const active = originFilter === tab.value;
              return (
                <button
                  key={tab.label}
                  type="button"
                  onClick={() => onOriginChange(tab.value)}
                  className={`border px-4 py-2 text-[11px] uppercase tracking-[0.16em] transition-colors ${
                    active
                      ? "border-khushi-charcoal bg-khushi-charcoal text-khushi-ivory"
                      : "border-khushi-beige bg-khushi-white text-khushi-charcoal hover:border-khushi-gold"
                  }`}
                >
                  {tab.label}
                </button>
              );
            })}
            {hasActiveFilters && (
              <button
                type="button"
                onClick={onClearFilters}
                className="px-3 py-2 text-[11px] uppercase tracking-[0.14em] text-khushi-gold underline underline-offset-4 hover:text-khushi-charcoal"
              >
                Reset
              </button>
            )}
          </div>
        </div>

        {state.loading ? (
          <div className="mt-10 grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
            {[1, 2, 3].map((slot) => (
              <div
                key={slot}
                className="border border-khushi-beige bg-khushi-ivory/50 p-5"
              >
                <div className="aspect-[4/3] w-full bg-khushi-beige/50" />
                <div className="mt-4 h-5 w-2/3 bg-khushi-beige/60" />
                <div className="mt-2 h-4 w-1/2 bg-khushi-beige/40" />
              </div>
            ))}
          </div>
        ) : state.error ? (
          <div className="mt-10 border border-khushi-beige bg-khushi-ivory p-8 text-center">
            <p className="font-serif text-2xl text-khushi-charcoal">
              Catalogue Connection Unavailable
            </p>
            <p className="mt-2 text-sm text-khushi-charcoal/75">
              {state.error}
            </p>
            <button
              type="button"
              onClick={loadDiamonds}
              className="mt-5 border border-khushi-charcoal px-5 py-2.5 text-xs uppercase tracking-[0.18em] text-khushi-charcoal transition-colors hover:bg-khushi-white"
            >
              Retry Catalogue Sync
            </button>
          </div>
        ) : state.items.length === 0 ? (
          <div className="mt-10 border border-khushi-beige bg-khushi-ivory p-10 text-center">
            <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
              Awaiting Approved Publications
            </p>
            <h3 className="mt-2 font-serif text-2xl font-medium text-khushi-charcoal sm:text-3xl">
              {hasActiveFilters
                ? "No published diamonds match the selected filters."
                : "Verified diamond listings will appear here once published."}
            </h3>
            <p className="mx-auto mt-3 max-w-xl text-sm leading-relaxed text-khushi-charcoal/75">
              KHUSHI displays only live, admin-moderated stones from verified
              suppliers—never placeholder inventory or synthetic pricing.
            </p>
            <div className="mt-7 flex flex-wrap justify-center gap-4">
              {hasActiveFilters ? (
                <button
                  type="button"
                  onClick={onClearFilters}
                  className="border border-khushi-charcoal bg-khushi-charcoal px-6 py-3 text-xs uppercase tracking-[0.18em] text-khushi-ivory"
                >
                  View All Published Stones
                </button>
              ) : (
                <>
                  <Link
                    href="/auth/register"
                    className="border border-khushi-charcoal bg-khushi-charcoal px-6 py-3 text-xs uppercase tracking-[0.18em] text-khushi-ivory"
                  >
                    Register as Buyer or Supplier
                  </Link>
                  <Link
                    href="/account/onboarding"
                    className="border border-khushi-gold px-6 py-3 text-xs uppercase tracking-[0.18em] text-khushi-charcoal hover:bg-khushi-white"
                  >
                    Complete Business Onboarding
                  </Link>
                </>
              )}
            </div>
          </div>
        ) : (
          <div className="mt-10 grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
            {state.items.map((stone) => {
              const primaryImage =
                stone.media?.find(
                  (m) => m.media_type === "image" && m.is_primary && m.access_url
                ) ||
                stone.media?.find(
                  (m) => m.media_type === "image" && m.access_url
                );
              const imageUrl = primaryImage?.access_url || FALLBACK_STONE_IMAGE;
              const isFallbackImage = !primaryImage?.access_url;

              return (
                <article
                  key={stone.id}
                  className="flex flex-col border border-khushi-beige bg-khushi-white transition-colors duration-300 hover:border-khushi-gold motion-reduce:transition-none"
                >
                  <div className="relative aspect-[4/3] w-full overflow-hidden border-b border-khushi-beige bg-khushi-ivory">
                    <Image
                      src={imageUrl}
                      alt={
                        isFallbackImage
                          ? `${stone.title} studio preview placeholder`
                          : stone.title
                      }
                      fill
                      unoptimized={!isFallbackImage}
                      sizes="(max-width: 640px) 100vw, (max-width: 1024px) 50vw, 33vw"
                      className="object-cover"
                    />
                    <span className="absolute left-3 top-3 border border-khushi-beige bg-khushi-white/95 px-2.5 py-1 text-[10px] uppercase tracking-[0.16em] text-khushi-charcoal">
                      {formatLabel(stone.origin_type)}
                    </span>
                  </div>

                  <div className="flex flex-1 flex-col justify-between p-6">
                    <div>
                      <p className="text-[11px] uppercase tracking-[0.16em] text-khushi-gold">
                        {stone.supplier_display_name}
                        {stone.supplier_origin_hub
                          ? ` · ${stone.supplier_origin_hub}`
                          : ""}
                      </p>
                      <h3 className="mt-1.5 font-serif text-2xl font-medium text-khushi-charcoal">
                        {stone.title}
                      </h3>

                      <dl className="mt-4 grid grid-cols-3 gap-2 border-y border-khushi-beige py-3 text-xs">
                        <div>
                          <dt className="text-[10px] uppercase tracking-wider text-khushi-charcoal/60">
                            Carat
                          </dt>
                          <dd className="mt-0.5 font-medium text-khushi-charcoal">
                            {stone.carat} ct
                          </dd>
                        </div>
                        <div>
                          <dt className="text-[10px] uppercase tracking-wider text-khushi-charcoal/60">
                            Color / Clarity
                          </dt>
                          <dd className="mt-0.5 font-medium text-khushi-charcoal">
                            {stone.color} · {stone.clarity}
                          </dd>
                        </div>
                        <div>
                          <dt className="text-[10px] uppercase tracking-wider text-khushi-charcoal/60">
                            Shape
                          </dt>
                          <dd className="mt-0.5 font-medium text-khushi-charcoal">
                            {formatLabel(stone.shape)}
                          </dd>
                        </div>
                      </dl>

                      {stone.certifications?.length > 0 && (
                        <div className="mt-3 flex flex-wrap gap-1.5">
                          {stone.certifications.map((cert) => (
                            <span
                              key={cert.id}
                              className="border border-khushi-beige bg-khushi-ivory px-2 py-0.5 text-[10px] uppercase tracking-wider text-khushi-charcoal"
                            >
                              {cert.lab_name} #{cert.certificate_number}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>

                    <div className="mt-5 flex items-baseline justify-between pt-2">
                      <div>
                        <p className="text-[10px] uppercase tracking-wider text-khushi-charcoal/60">
                          Total Price
                        </p>
                        <p className="font-serif text-xl font-semibold text-khushi-charcoal">
                          {formatCurrencyAmount(stone.total_price, stone.currency)}
                        </p>
                      </div>
                      <span className="text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/70">
                        SKU {stone.sku}
                      </span>
                    </div>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
}
