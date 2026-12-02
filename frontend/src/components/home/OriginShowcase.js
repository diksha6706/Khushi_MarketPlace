"use client";

import Image from "next/image";

// Temporary local editorial placeholder photography until genuine house/studio assets are supplied.
const ORIGINS = [
  {
    key: "natural",
    eyebrow: "Geological Heritage",
    title: "Natural Diamonds",
    description:
      "Earth-formed diamonds sourced from vetted diamond houses, accompanied by independent grading dossiers from GIA, IGI, and HRD.",
    highlights: [
      "Full 4Cs specification & fluorescence transparency",
      "Multiple independent lab certificates per stone",
    ],
    imageSrc: "/images/placeholders/origin-natural.jpg",
    imageAlt: "Natural cushion and round cut diamonds on warm travertine stone",
    ctaLabel: "Filter Natural Stones",
  },
  {
    key: "lab_grown",
    eyebrow: "Modern Precision",
    title: "Lab-Grown Diamonds",
    description:
      "Optically and chemically identical Type IIa diamonds grown via CVD and HPHT processes, graded by IGI and GCAL with clear origin disclosure.",
    highlights: [
      "High-clarity solitaires and matched trade parcels",
      "Strict separation between natural & lab-grown inventory",
    ],
    imageSrc: "/images/placeholders/origin-lab-grown.jpg",
    imageAlt: "Lab-grown oval, round brilliant, and emerald cut diamonds on warm alabaster stone",
    ctaLabel: "Filter Lab-Grown Stones",
  },
];

export default function OriginShowcase({ selectedOrigin, onSelectOrigin }) {
  return (
    <section
      id="origins"
      className="border-b border-khushi-beige bg-khushi-ivory py-16 sm:py-24"
    >
      <div className="mx-auto max-w-7xl px-5 sm:px-8">
        <div className="max-w-2xl">
          <p className="text-[11px] uppercase tracking-[0.24em] text-khushi-gold">
            Two Distinct Provenances
          </p>
          <h2 className="mt-2 font-serif text-3xl font-medium text-khushi-charcoal sm:text-4xl">
            Natural &amp; Lab-Grown Diamonds
          </h2>
        </div>

        <div className="mt-10 grid gap-8 lg:grid-cols-2">
          {ORIGINS.map((origin) => {
            const isSelected = selectedOrigin === origin.key;
            return (
              <article
                key={origin.key}
                className={`flex flex-col overflow-hidden border bg-khushi-white transition-colors duration-300 motion-reduce:transition-none ${
                  isSelected ? "border-khushi-charcoal" : "border-khushi-beige"
                }`}
              >
                <div className="relative aspect-[4/3] w-full overflow-hidden border-b border-khushi-beige bg-khushi-ivory">
                  <Image
                    src={origin.imageSrc}
                    alt={origin.imageAlt}
                    fill
                    sizes="(max-width: 1024px) 100vw, 50vw"
                    className="object-cover transition-transform duration-700 hover:scale-[1.02] motion-reduce:transition-none motion-reduce:hover:scale-100"
                  />
                </div>

                <div className="flex flex-1 flex-col justify-between p-7 sm:p-9">
                  <div>
                    <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                      {origin.eyebrow}
                    </p>
                    <h3 className="mt-2 font-serif text-2xl font-medium text-khushi-charcoal sm:text-3xl">
                      {origin.title}
                    </h3>
                    <p className="mt-3 text-sm leading-relaxed text-khushi-charcoal/80">
                      {origin.description}
                    </p>
                    <ul className="mt-5 space-y-2 border-t border-khushi-beige pt-4 text-xs text-khushi-charcoal/75">
                      {origin.highlights.map((point) => (
                        <li key={point} className="flex items-start gap-2">
                          <span className="text-khushi-gold" aria-hidden="true">
                            &#9670;
                          </span>
                          <span>{point}</span>
                        </li>
                      ))}
                    </ul>
                  </div>

                  <div className="mt-7">
                    <button
                      type="button"
                      onClick={() =>
                        onSelectOrigin(isSelected ? "" : origin.key)
                      }
                      className={`border px-5 py-3 text-xs uppercase tracking-[0.18em] transition-colors duration-300 motion-reduce:transition-none ${
                        isSelected
                          ? "border-khushi-charcoal bg-khushi-charcoal text-khushi-ivory"
                          : "border-khushi-gold text-khushi-charcoal hover:bg-khushi-ivory"
                      }`}
                    >
                      {isSelected ? "Showing Selected Origin" : origin.ctaLabel}
                    </button>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      </div>
    </section>
  );
}
