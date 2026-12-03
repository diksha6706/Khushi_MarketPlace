"use client";

import Image from "next/image";
import Link from "next/link";
import { formatCurrencyAmount, formatLabel } from "@/lib/formatters";

// Temporary local fallback asset when a published diamond has no reachable presigned media URL.
const FALLBACK_STONE_IMAGE = "/images/placeholders/hero-solitaire.jpg";

export default function PublicDiamondCard({
  stone,
  isImageFailed = false,
  onImageError,
}) {
  const primaryImage =
    stone.media?.find(
      (m) => m.media_type === "image" && m.is_primary && m.access_url
    ) || stone.media?.find((m) => m.media_type === "image" && m.access_url);

  const imageUrl =
    primaryImage?.access_url && !isImageFailed
      ? primaryImage.access_url
      : FALLBACK_STONE_IMAGE;
  const isFallbackImage = imageUrl === FALLBACK_STONE_IMAGE;

  return (
    <article className="flex flex-col border border-khushi-beige bg-khushi-white transition-colors duration-300 hover:border-khushi-gold motion-reduce:transition-none">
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
          onError={() => {
            if (primaryImage?.id && onImageError) {
              onImageError(primaryImage.id);
            }
          }}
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
            <Link
              href={`/diamonds/${stone.id}`}
              className="transition-colors hover:text-khushi-gold"
            >
              {stone.title}
            </Link>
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

        <div className="mt-5 flex items-end justify-between gap-3 pt-2">
          <div>
            <p className="text-[10px] uppercase tracking-wider text-khushi-charcoal/60">
              Total Price
            </p>
            <p className="font-serif text-xl font-semibold text-khushi-charcoal">
              {formatCurrencyAmount(stone.total_price, stone.currency)}
            </p>
          </div>
          <div className="flex flex-col items-end gap-1.5">
            <span className="text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/70">
              SKU {stone.sku}
            </span>
            <Link
              href={`/diamonds/${stone.id}`}
              className="border border-khushi-charcoal px-3 py-1.5 text-[10px] uppercase tracking-[0.16em] text-khushi-charcoal transition-colors hover:bg-khushi-charcoal hover:text-khushi-ivory"
            >
              View Details
            </Link>
          </div>
        </div>
      </div>
    </article>
  );
}
