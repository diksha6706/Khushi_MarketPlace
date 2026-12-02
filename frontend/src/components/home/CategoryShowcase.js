"use client";

const SHAPE_CATEGORIES = [
  {
    key: "round",
    label: "Round Brilliant",
    note: "Classic 58-facet fire",
    svgPath: "M24 6 A18 18 0 1 1 23.99 6 Z M24 11 L33 17 L33 31 L24 37 L15 31 L15 17 Z",
  },
  {
    key: "oval",
    label: "Oval",
    note: "Elongated luminous silhouette",
    svgPath: "M24 6 C33 6 38 14 38 24 C38 34 33 42 24 42 C15 42 10 34 10 24 C10 14 15 6 24 6 Z",
  },
  {
    key: "emerald",
    label: "Emerald",
    note: "Architectural step-cut clarity",
    svgPath: "M16 7 H32 L37 12 V36 L32 41 H16 L11 36 V12 Z M18 13 H30 V35 H18 Z",
  },
  {
    key: "princess",
    label: "Princess",
    note: "Crisp square brilliance",
    svgPath: "M10 10 H38 V38 H10 Z M10 10 L38 38 M38 10 L10 38",
  },
  {
    key: "cushion",
    label: "Cushion",
    note: "Soft pillowed corners",
    svgPath: "M14 9 Q24 6 34 9 Q40 14 39 24 Q40 34 34 39 Q24 42 14 39 Q8 34 9 24 Q8 14 14 9 Z",
  },
  {
    key: "pear",
    label: "Pear",
    note: "Tapered solitaire elegance",
    svgPath: "M24 6 C30 16 37 22 37 30 C37 37 31 42 24 42 C17 42 11 37 11 30 C11 22 18 16 24 6 Z",
  },
];

export default function CategoryShowcase({ selectedShape, onSelectShape }) {
  return (
    <section
      id="categories"
      className="border-b border-khushi-beige bg-khushi-white py-16 sm:py-20"
    >
      <div className="mx-auto max-w-7xl px-5 sm:px-8">
        <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-end">
          <div>
            <p className="text-[11px] uppercase tracking-[0.24em] text-khushi-gold">
              Shop by Cut &amp; Silhouette
            </p>
            <h2 className="mt-2 font-serif text-3xl font-medium text-khushi-charcoal sm:text-4xl">
              Explore Diamond Categories
            </h2>
          </div>
          {selectedShape && (
            <button
              type="button"
              onClick={() => onSelectShape("")}
              className="self-start text-xs uppercase tracking-[0.16em] text-khushi-charcoal underline decoration-khushi-gold underline-offset-4 hover:text-khushi-gold sm:self-auto"
            >
              Clear Shape Filter
            </button>
          )}
        </div>

        <div className="mt-10 grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-6">
          {SHAPE_CATEGORIES.map((item) => {
            const isActive = selectedShape === item.key;
            return (
              <button
                key={item.key}
                type="button"
                onClick={() => onSelectShape(isActive ? "" : item.key)}
                aria-pressed={isActive}
                className={`group flex flex-col items-center border p-6 text-center transition-all duration-300 motion-reduce:transition-none ${
                  isActive
                    ? "border-khushi-charcoal bg-khushi-ivory"
                    : "border-khushi-beige bg-khushi-white hover:-translate-y-0.5 hover:border-khushi-gold"
                }`}
              >
                <svg
                  width="48"
                  height="48"
                  viewBox="0 0 48 48"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.15"
                  aria-hidden="true"
                  className={`transition-colors duration-300 motion-reduce:transition-none ${
                    isActive
                      ? "text-khushi-charcoal"
                      : "text-khushi-gold group-hover:text-khushi-charcoal"
                  }`}
                >
                  <path d={item.svgPath} />
                </svg>
                <span className="mt-4 font-serif text-lg font-medium text-khushi-charcoal">
                  {item.label}
                </span>
                <span className="mt-1 text-[11px] text-khushi-charcoal/65">
                  {item.note}
                </span>
              </button>
            );
          })}
        </div>
      </div>
    </section>
  );
}
