"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import PublicDiamondCard from "@/components/catalogue/PublicDiamondCard";
import { fetchPublicDiamonds } from "@/lib/apiClient";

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
  const [failedMediaIds, setFailedMediaIds] = useState({});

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
            <Link
              href="/diamonds"
              className="border border-khushi-gold px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal transition-colors hover:bg-khushi-ivory"
            >
              Explore Full Catalogue
            </Link>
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

              return (
                <PublicDiamondCard
                  key={stone.id}
                  stone={stone}
                  isImageFailed={Boolean(
                    primaryImage?.id && failedMediaIds[primaryImage.id]
                  )}
                  onImageError={(mediaId) =>
                    setFailedMediaIds((prev) => ({
                      ...prev,
                      [mediaId]: true,
                    }))
                  }
                />
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
}
