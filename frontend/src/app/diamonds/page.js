"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import {
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import PublicDiamondCard from "@/components/catalogue/PublicDiamondCard";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { fetchPublicDiamonds } from "@/lib/apiClient";
import {
  DIAMOND_CLARITIES,
  DIAMOND_COLORS,
  DIAMOND_FLUORESCENCE,
  DIAMOND_GRADES,
  DIAMOND_ORIGINS,
  DIAMOND_SHAPES,
  LAB_NAMES,
} from "@/lib/diamondConstants";
import { formatLabel } from "@/lib/formatters";

const SORT_OPTIONS = [
  { value: "newest", label: "Newest Published" },
  { value: "price_asc", label: "Price: Low to High" },
  { value: "price_desc", label: "Price: High to Low" },
  { value: "carat_asc", label: "Carat: Low to High" },
  { value: "carat_desc", label: "Carat: High to Low" },
];

const PAGE_SIZE_OPTIONS = [12, 24, 36];

const VALID_ORIGINS = new Set(DIAMOND_ORIGINS.map((o) => o.value));
const VALID_SHAPES = new Set(DIAMOND_SHAPES.map((s) => s.value));
const VALID_COLORS = new Set(DIAMOND_COLORS);
const VALID_CLARITIES = new Set(DIAMOND_CLARITIES);
const VALID_GRADES = new Set(DIAMOND_GRADES.map((g) => g.value));
const VALID_FLUOR = new Set(DIAMOND_FLUORESCENCE.map((f) => f.value));
const VALID_LABS = new Set(LAB_NAMES);
const VALID_SORTS = new Set(SORT_OPTIONS.map((s) => s.value));

function readAllowedList(searchParams, key, allowedSet) {
  const unique = [];
  for (const raw of searchParams.getAll(key)) {
    const cleaned = raw.trim();
    if (allowedSet.has(cleaned) && !unique.includes(cleaned)) {
      unique.push(cleaned);
    }
  }
  return unique;
}

function readPositiveBound(searchParams, key) {
  const raw = searchParams.get(key);
  if (!raw) return "";
  const cleaned = raw.trim();
  const num = Number(cleaned);
  if (!Number.isFinite(num) || num <= 0) return "";
  return cleaned;
}

function parseCatalogueSearchParams(searchParams) {
  const rawOrigin = searchParams.get("origin_type") || "";
  const origin_type = VALID_ORIGINS.has(rawOrigin) ? rawOrigin : "";

  const rawSort = searchParams.get("sort_by") || "newest";
  const sort_by = VALID_SORTS.has(rawSort) ? rawSort : "newest";

  const rawPage = Number.parseInt(searchParams.get("page") || "1", 10);
  const page = Number.isFinite(rawPage) && rawPage >= 1 ? rawPage : 1;

  const rawPageSize = Number.parseInt(
    searchParams.get("page_size") || "12",
    10
  );
  const page_size = PAGE_SIZE_OPTIONS.includes(rawPageSize) ? rawPageSize : 12;

  return {
    q: (searchParams.get("q") || "").trim(),
    origin_type,
    shape: readAllowedList(searchParams, "shape", VALID_SHAPES),
    color: readAllowedList(searchParams, "color", VALID_COLORS),
    clarity: readAllowedList(searchParams, "clarity", VALID_CLARITIES),
    cut: readAllowedList(searchParams, "cut", VALID_GRADES),
    polish: readAllowedList(searchParams, "polish", VALID_GRADES),
    symmetry: readAllowedList(searchParams, "symmetry", VALID_GRADES),
    fluorescence: readAllowedList(searchParams, "fluorescence", VALID_FLUOR),
    lab_name: readAllowedList(searchParams, "lab_name", VALID_LABS),
    min_carat: readPositiveBound(searchParams, "min_carat"),
    max_carat: readPositiveBound(searchParams, "max_carat"),
    min_price: readPositiveBound(searchParams, "min_price"),
    max_price: readPositiveBound(searchParams, "max_price"),
    sort_by,
    page,
    page_size,
  };
}

function buildSearchQueryString(filters) {
  const params = new URLSearchParams();
  if (filters.q && filters.q.trim()) params.set("q", filters.q.trim());
  if (filters.origin_type) params.set("origin_type", filters.origin_type);

  for (const key of [
    "shape",
    "color",
    "clarity",
    "cut",
    "polish",
    "symmetry",
    "fluorescence",
    "lab_name",
  ]) {
    for (const val of filters[key] || []) {
      params.append(key, val);
    }
  }

  for (const rangeKey of ["min_carat", "max_carat", "min_price", "max_price"]) {
    if (filters[rangeKey] && String(filters[rangeKey]).trim() !== "") {
      params.set(rangeKey, String(filters[rangeKey]).trim());
    }
  }

  if (filters.sort_by && filters.sort_by !== "newest") {
    params.set("sort_by", filters.sort_by);
  }
  if (filters.page && filters.page > 1) {
    params.set("page", String(filters.page));
  }
  if (filters.page_size && filters.page_size !== 12) {
    params.set("page_size", String(filters.page_size));
  }
  return params.toString();
}

function MultiFilterSection({ title, groupKey, options, selectedValues, onToggle }) {
  return (
    <fieldset className="border-b border-khushi-beige pb-4">
      <legend className="text-[11px] font-medium uppercase tracking-[0.16em] text-khushi-charcoal">
        {title}
      </legend>
      <div className="mt-2.5 flex flex-wrap gap-1.5">
        {options.map((opt) => {
          const val = typeof opt === "string" ? opt : opt.value;
          const label = typeof opt === "string" ? opt : opt.label;
          const active = selectedValues.includes(val);
          return (
            <button
              key={`${groupKey}-${val}`}
              type="button"
              aria-pressed={active}
              onClick={() => onToggle(groupKey, val)}
              className={`border px-2.5 py-1 text-[11px] transition-colors ${
                active
                  ? "border-khushi-charcoal bg-khushi-charcoal text-khushi-ivory"
                  : "border-khushi-beige bg-khushi-ivory text-khushi-charcoal hover:border-khushi-gold"
              }`}
            >
              {label}
            </button>
          );
        })}
      </div>
    </fieldset>
  );
}

function DiamondsExplorerContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const searchKey = searchParams.toString();

  const filters = useMemo(
    () => parseCatalogueSearchParams(new URLSearchParams(searchKey)),
    [searchKey]
  );

  // Sync draft text & range inputs whenever URL search params change (including Back/Forward).
  const [searchInput, setSearchInput] = useState(filters.q);
  const [minCaratInput, setMinCaratInput] = useState(filters.min_carat);
  const [maxCaratInput, setMaxCaratInput] = useState(filters.max_carat);
  const [minPriceInput, setMinPriceInput] = useState(filters.min_price);
  const [maxPriceInput, setMaxPriceInput] = useState(filters.max_price);
  const [validationError, setValidationError] = useState("");
  const [mobileFiltersOpen, setMobileFiltersOpen] = useState(false);

  // Track URL search strings pushed locally so async Next.js transitions don't wipe active draft inputs.
  const localNavTargetRef = useRef(null);

  useEffect(() => {
    if (localNavTargetRef.current === searchKey) {
      localNavTargetRef.current = null;
      return;
    }
    setSearchInput(filters.q);
    setMinCaratInput(filters.min_carat);
    setMaxCaratInput(filters.max_carat);
    setMinPriceInput(filters.min_price);
    setMaxPriceInput(filters.max_price);
    setValidationError("");
  }, [filters, searchKey]);

  const [catalogueState, setCatalogueState] = useState({
    loading: true,
    items: [],
    total: 0,
    total_pages: 1,
    error: "",
  });
  const [failedMediaIds, setFailedMediaIds] = useState({});
  const [retryNonce, setRetryNonce] = useState(0);
  const requestSeqRef = useRef(0);

  const navigateWithFilters = useCallback(
    (nextFilters, { preserveDrafts = false } = {}) => {
      const qs = buildSearchQueryString(nextFilters);
      const target = qs ? `/diamonds?${qs}` : "/diamonds";
      const current = searchKey ? `/diamonds?${searchKey}` : "/diamonds";
      if (target !== current) {
        if (preserveDrafts) {
          localNavTargetRef.current = qs;
        } else {
          localNavTargetRef.current = null;
        }
        router.push(target, { scroll: false });
      }
    },
    [router, searchKey]
  );

  useEffect(() => {
    const controller = new AbortController();
    const currentSeq = ++requestSeqRef.current;

    setCatalogueState((prev) => ({
      ...prev,
      loading: true,
      error: "",
    }));

    fetchPublicDiamonds(filters, { signal: controller.signal })
      .then((data) => {
        if (currentSeq !== requestSeqRef.current) return;
        setCatalogueState({
          loading: false,
          items: Array.isArray(data.items) ? data.items : [],
          total: typeof data.total === "number" ? data.total : 0,
          total_pages: Math.max(1, data.total_pages ?? 1),
          error: "",
        });
      })
      .catch((err) => {
        if (err?.isAbort || currentSeq !== requestSeqRef.current) {
          return;
        }
        setCatalogueState({
          loading: false,
          items: [],
          total: 0,
          total_pages: 1,
          error:
            err.message || "Unable to load published diamonds right now.",
        });
      });

    return () => {
      controller.abort();
    };
  }, [filters, retryNonce]);

  function handleOriginChange(nextOrigin) {
    navigateWithFilters(
      {
        ...filters,
        origin_type: nextOrigin,
        page: 1,
      },
      { preserveDrafts: true }
    );
  }

  function handleToggleMulti(groupKey, value) {
    const current = filters[groupKey] || [];
    const updated = current.includes(value)
      ? current.filter((v) => v !== value)
      : [...current, value];
    navigateWithFilters(
      {
        ...filters,
        [groupKey]: updated,
        page: 1,
      },
      { preserveDrafts: true }
    );
  }

  function handleSearchAndRangesSubmit(e) {
    e.preventDefault();
    setValidationError("");

    const minC = minCaratInput.trim();
    const maxC = maxCaratInput.trim();
    const minP = minPriceInput.trim();
    const maxP = maxPriceInput.trim();

    for (const [label, val] of [
      ["Min Carat", minC],
      ["Max Carat", maxC],
      ["Min Price", minP],
      ["Max Price", maxP],
    ]) {
      if (val !== "" && (!Number.isFinite(Number(val)) || Number(val) <= 0)) {
        setValidationError(`${label} must be a positive number greater than 0.`);
        return;
      }
    }

    if (minC && maxC && Number(minC) > Number(maxC)) {
      setValidationError("Minimum carat cannot exceed maximum carat.");
      return;
    }
    if (minP && maxP && Number(minP) > Number(maxP)) {
      setValidationError("Minimum price cannot exceed maximum price.");
      return;
    }

    navigateWithFilters({
      ...filters,
      q: searchInput.trim(),
      min_carat: minC,
      max_carat: maxC,
      min_price: minP,
      max_price: maxP,
      page: 1,
    });
  }

  function handleSortChange(nextSort) {
    navigateWithFilters({
      ...filters,
      sort_by: nextSort,
      page: 1,
    });
  }

  function handlePageSizeChange(nextSize) {
    navigateWithFilters({
      ...filters,
      page_size: Number(nextSize),
      page: 1,
    });
  }

  function handlePageChange(nextPage) {
    navigateWithFilters({
      ...filters,
      page: Math.max(1, nextPage),
    });
  }

  function handleResetAll() {
    setSearchInput("");
    setMinCaratInput("");
    setMaxCaratInput("");
    setMinPriceInput("");
    setMaxPriceInput("");
    setValidationError("");
    router.push("/diamonds", { scroll: false });
  }

  const activeChips = useMemo(() => {
    const chips = [];
    if (filters.q) {
      chips.push({
        id: "q",
        label: `Search: "${filters.q}"`,
        onRemove: () =>
          navigateWithFilters({ ...filters, q: "", page: 1 }),
      });
    }
    if (filters.origin_type) {
      chips.push({
        id: "origin_type",
        label: `Origin: ${formatLabel(filters.origin_type)}`,
        onRemove: () =>
          navigateWithFilters({ ...filters, origin_type: "", page: 1 }),
      });
    }
    for (const [key, title] of [
      ["shape", "Shape"],
      ["color", "Color"],
      ["clarity", "Clarity"],
      ["cut", "Cut"],
      ["polish", "Polish"],
      ["symmetry", "Symmetry"],
      ["fluorescence", "Fluorescence"],
      ["lab_name", "Lab"],
    ]) {
      for (const val of filters[key]) {
        chips.push({
          id: `${key}-${val}`,
          label: `${title}: ${key === "color" || key === "clarity" || key === "lab_name" ? val : formatLabel(val)}`,
          onRemove: () => handleToggleMulti(key, val),
        });
      }
    }
    if (filters.min_carat || filters.max_carat) {
      chips.push({
        id: "carat-range",
        label: `Carat: ${filters.min_carat || "0"} - ${filters.max_carat || "Any"} ct`,
        onRemove: () =>
          navigateWithFilters({
            ...filters,
            min_carat: "",
            max_carat: "",
            page: 1,
          }),
      });
    }
    if (filters.min_price || filters.max_price) {
      chips.push({
        id: "price-range",
        label: `Price: ${filters.min_price || "0"} - ${filters.max_price || "Any"} INR`,
        onRemove: () =>
          navigateWithFilters({
            ...filters,
            min_price: "",
            max_price: "",
            page: 1,
          }),
      });
    }
    return chips;
  }, [filters]); // eslint-disable-line react-hooks/exhaustive-deps

  const hasActiveFilters = activeChips.length > 0;

  return (
    <div className="flex min-h-screen flex-col bg-khushi-ivory">
      <SiteHeader />
      <main className="flex-1">
        <div className="mx-auto max-w-7xl px-5 py-10 sm:px-8 sm:py-12">
          {/* Header Banner */}
          <section className="flex flex-col justify-between gap-6 border border-khushi-beige bg-khushi-white p-7 sm:p-9 lg:flex-row lg:items-end">
            <div>
              <p className="text-[11px] uppercase tracking-[0.24em] text-khushi-gold">
                KHUSHI Exchange Inventory
              </p>
              <h1 className="mt-2 font-serif text-3xl font-medium text-khushi-charcoal sm:text-4xl">
                Diamond Search &amp; Catalogue Explorer
              </h1>
              <p className="mt-2 max-w-2xl text-sm leading-relaxed text-khushi-charcoal/75">
                Filter live, admin-moderated natural and lab-grown stones across 4Cs,
                proportions, independent labs, and exact INR pricing.
              </p>
            </div>

            <div className="flex flex-wrap gap-2">
              {[
                { value: "", label: "All Origins" },
                ...DIAMOND_ORIGINS,
              ].map((opt) => {
                const active = filters.origin_type === opt.value;
                return (
                  <button
                    key={opt.value || "all"}
                    type="button"
                    aria-pressed={active}
                    onClick={() => handleOriginChange(opt.value)}
                    className={`border px-4 py-2 text-[11px] uppercase tracking-[0.16em] transition-colors ${
                      active
                        ? "border-khushi-charcoal bg-khushi-charcoal text-khushi-ivory"
                        : "border-khushi-beige bg-khushi-ivory text-khushi-charcoal hover:border-khushi-gold"
                    }`}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
          </section>

          {/* Search & Controls Bar */}
          <section className="mt-6 border border-khushi-beige bg-khushi-white p-5">
            <form
              onSubmit={handleSearchAndRangesSubmit}
              className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between"
            >
              <div className="flex min-w-0 flex-1 flex-col gap-2 sm:flex-row">
                <input
                  type="text"
                  aria-label="Search diamonds"
                  value={searchInput}
                  onChange={(e) => setSearchInput(e.target.value)}
                  placeholder="Search SKU, title, supplier, or certificate #..."
                  className="min-w-0 flex-1 border border-khushi-beige bg-khushi-ivory px-3.5 py-2.5 text-sm text-khushi-charcoal outline-none focus:border-khushi-charcoal"
                />
                <div className="flex gap-2">
                  <button
                    type="submit"
                    className="bg-khushi-charcoal px-5 py-2.5 text-[11px] uppercase tracking-[0.16em] text-khushi-ivory transition hover:bg-khushi-charcoal/90"
                  >
                    Search
                  </button>
                  {hasActiveFilters && (
                    <button
                      type="button"
                      onClick={handleResetAll}
                      className="border border-khushi-beige px-4 py-2.5 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal hover:border-khushi-charcoal"
                    >
                      Reset All
                    </button>
                  )}
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-3">
                <div className="flex items-center gap-2">
                  <label
                    htmlFor="catalogue-sort"
                    className="text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/70"
                  >
                    Sort By
                  </label>
                  <select
                    id="catalogue-sort"
                    value={filters.sort_by}
                    onChange={(e) => handleSortChange(e.target.value)}
                    className="border border-khushi-beige bg-khushi-ivory px-3 py-2 text-xs text-khushi-charcoal outline-none focus:border-khushi-charcoal"
                  >
                    {SORT_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="flex items-center gap-2">
                  <label
                    htmlFor="catalogue-page-size"
                    className="text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/70"
                  >
                    Per Page
                  </label>
                  <select
                    id="catalogue-page-size"
                    value={String(filters.page_size)}
                    onChange={(e) => handlePageSizeChange(e.target.value)}
                    className="border border-khushi-beige bg-khushi-ivory px-3 py-2 text-xs text-khushi-charcoal outline-none focus:border-khushi-charcoal"
                  >
                    {PAGE_SIZE_OPTIONS.map((size) => (
                      <option key={size} value={String(size)}>
                        {size}
                      </option>
                    ))}
                  </select>
                </div>

                <button
                  type="button"
                  aria-expanded={mobileFiltersOpen}
                  onClick={() => setMobileFiltersOpen((prev) => !prev)}
                  className="border border-khushi-gold px-3.5 py-2 text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal lg:hidden"
                >
                  {mobileFiltersOpen ? "Hide Filters" : "Show Filters"}
                </button>
              </div>
            </form>

            {validationError && (
              <div
                role="alert"
                className="mt-3 border border-red-200 bg-red-50 px-4 py-2.5 text-xs text-red-700"
              >
                {validationError}
              </div>
            )}

            {hasActiveFilters && (
              <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-khushi-beige pt-3">
                <span className="text-[10px] uppercase tracking-[0.16em] text-khushi-charcoal/60">
                  Active Filters:
                </span>
                {activeChips.map((chip) => (
                  <button
                    key={chip.id}
                    type="button"
                    onClick={chip.onRemove}
                    className="inline-flex items-center gap-1.5 border border-khushi-gold/60 bg-khushi-ivory px-2.5 py-1 text-[11px] text-khushi-charcoal hover:border-khushi-charcoal"
                  >
                    <span>{chip.label}</span>
                    <span aria-hidden="true">&times;</span>
                  </button>
                ))}
              </div>
            )}
          </section>

          {/* Split Filter Rail + Results Grid */}
          <div className="mt-6 grid gap-6 lg:grid-cols-12">
            {/* Sidebar Filters */}
            <aside
              aria-label="Diamond specification filters"
              className={`min-w-0 space-y-4 border border-khushi-beige bg-khushi-white p-5 lg:col-span-3 lg:block ${
                mobileFiltersOpen ? "block" : "hidden"
              }`}
            >
              <div className="flex items-center justify-between border-b border-khushi-beige pb-3">
                <h2 className="font-serif text-xl font-medium text-khushi-charcoal">
                  Specifications
                </h2>
                {hasActiveFilters && (
                  <button
                    type="button"
                    onClick={handleResetAll}
                    className="text-[11px] uppercase tracking-[0.14em] text-khushi-gold underline underline-offset-4 hover:text-khushi-charcoal"
                  >
                    Clear All
                  </button>
                )}
              </div>

              {/* Numeric Ranges Form */}
              <form
                onSubmit={handleSearchAndRangesSubmit}
                className="space-y-3 border-b border-khushi-beige pb-4"
              >
                <div>
                  <p className="text-[11px] font-medium uppercase tracking-[0.16em] text-khushi-charcoal">
                    Carat Weight Range
                  </p>
                  <div className="mt-2 grid grid-cols-2 gap-2">
                    <div>
                      <label
                        htmlFor="min-carat-input"
                        className="block text-[10px] uppercase tracking-wider text-khushi-charcoal/65"
                      >
                        Min Carat
                      </label>
                      <input
                        id="min-carat-input"
                        type="number"
                        step="0.01"
                        min="0.01"
                        value={minCaratInput}
                        onChange={(e) => setMinCaratInput(e.target.value)}
                        placeholder="0.50"
                        className="mt-1 w-full border border-khushi-beige bg-khushi-ivory px-2.5 py-1.5 text-xs text-khushi-charcoal outline-none focus:border-khushi-charcoal"
                      />
                    </div>
                    <div>
                      <label
                        htmlFor="max-carat-input"
                        className="block text-[10px] uppercase tracking-wider text-khushi-charcoal/65"
                      >
                        Max Carat
                      </label>
                      <input
                        id="max-carat-input"
                        type="number"
                        step="0.01"
                        min="0.01"
                        value={maxCaratInput}
                        onChange={(e) => setMaxCaratInput(e.target.value)}
                        placeholder="5.00"
                        className="mt-1 w-full border border-khushi-beige bg-khushi-ivory px-2.5 py-1.5 text-xs text-khushi-charcoal outline-none focus:border-khushi-charcoal"
                      />
                    </div>
                  </div>
                </div>

                <div>
                  <p className="text-[11px] font-medium uppercase tracking-[0.16em] text-khushi-charcoal">
                    Total Price Range (INR)
                  </p>
                  <div className="mt-2 grid grid-cols-2 gap-2">
                    <div>
                      <label
                        htmlFor="min-price-input"
                        className="block text-[10px] uppercase tracking-wider text-khushi-charcoal/65"
                      >
                        Min Price
                      </label>
                      <input
                        id="min-price-input"
                        type="number"
                        step="1"
                        min="1"
                        value={minPriceInput}
                        onChange={(e) => setMinPriceInput(e.target.value)}
                        placeholder="50000"
                        className="mt-1 w-full border border-khushi-beige bg-khushi-ivory px-2.5 py-1.5 text-xs text-khushi-charcoal outline-none focus:border-khushi-charcoal"
                      />
                    </div>
                    <div>
                      <label
                        htmlFor="max-price-input"
                        className="block text-[10px] uppercase tracking-wider text-khushi-charcoal/65"
                      >
                        Max Price
                      </label>
                      <input
                        id="max-price-input"
                        type="number"
                        step="1"
                        min="1"
                        value={maxPriceInput}
                        onChange={(e) => setMaxPriceInput(e.target.value)}
                        placeholder="1500000"
                        className="mt-1 w-full border border-khushi-beige bg-khushi-ivory px-2.5 py-1.5 text-xs text-khushi-charcoal outline-none focus:border-khushi-charcoal"
                      />
                    </div>
                  </div>
                </div>

                <button
                  type="submit"
                  className="w-full border border-khushi-charcoal bg-khushi-charcoal py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-ivory transition hover:bg-khushi-charcoal/90"
                >
                  Apply Ranges
                </button>
              </form>

              <MultiFilterSection
                title="Shape"
                groupKey="shape"
                options={DIAMOND_SHAPES}
                selectedValues={filters.shape}
                onToggle={handleToggleMulti}
              />
              <MultiFilterSection
                title="Color"
                groupKey="color"
                options={DIAMOND_COLORS}
                selectedValues={filters.color}
                onToggle={handleToggleMulti}
              />
              <MultiFilterSection
                title="Clarity"
                groupKey="clarity"
                options={DIAMOND_CLARITIES}
                selectedValues={filters.clarity}
                onToggle={handleToggleMulti}
              />
              <MultiFilterSection
                title="Cut Grade"
                groupKey="cut"
                options={DIAMOND_GRADES}
                selectedValues={filters.cut}
                onToggle={handleToggleMulti}
              />
              <MultiFilterSection
                title="Polish"
                groupKey="polish"
                options={DIAMOND_GRADES}
                selectedValues={filters.polish}
                onToggle={handleToggleMulti}
              />
              <MultiFilterSection
                title="Symmetry"
                groupKey="symmetry"
                options={DIAMOND_GRADES}
                selectedValues={filters.symmetry}
                onToggle={handleToggleMulti}
              />
              <MultiFilterSection
                title="Fluorescence"
                groupKey="fluorescence"
                options={DIAMOND_FLUORESCENCE}
                selectedValues={filters.fluorescence}
                onToggle={handleToggleMulti}
              />
              <MultiFilterSection
                title="Laboratory"
                groupKey="lab_name"
                options={LAB_NAMES}
                selectedValues={filters.lab_name}
                onToggle={handleToggleMulti}
              />
            </aside>

            {/* Results Column */}
            <section
              aria-label="Published diamond search results"
              className="min-w-0 space-y-6 lg:col-span-9"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 border border-khushi-beige bg-khushi-white px-5 py-3.5 text-xs text-khushi-charcoal/75">
                <span>
                  {catalogueState.loading
                    ? "Synchronizing live exchange inventory..."
                    : `${catalogueState.total} published ${
                        catalogueState.total === 1 ? "diamond" : "diamonds"
                      } found`}
                </span>
                <span>
                  Page {filters.page} of {catalogueState.total_pages}
                </span>
              </div>

              {catalogueState.loading ? (
                <div
                  aria-label="Loading diamond catalogue"
                  className="grid gap-6 sm:grid-cols-2 xl:grid-cols-3"
                >
                  {[1, 2, 3, 4, 5, 6].map((slot) => (
                    <div
                      key={slot}
                      className="border border-khushi-beige bg-khushi-white p-5"
                    >
                      <div className="aspect-[4/3] w-full bg-khushi-beige/50" />
                      <div className="mt-4 h-5 w-2/3 bg-khushi-beige/60" />
                      <div className="mt-2 h-4 w-1/2 bg-khushi-beige/40" />
                    </div>
                  ))}
                </div>
              ) : catalogueState.error ? (
                <div className="border border-khushi-beige bg-khushi-white p-10 text-center">
                  <p className="font-serif text-2xl text-khushi-charcoal">
                    Catalogue Connection Unavailable
                  </p>
                  <p className="mt-2 text-sm text-khushi-charcoal/75">
                    {catalogueState.error}
                  </p>
                  <button
                    type="button"
                    onClick={() => setRetryNonce((n) => n + 1)}
                    className="mt-5 border border-khushi-charcoal px-6 py-2.5 text-xs uppercase tracking-[0.18em] text-khushi-charcoal transition-colors hover:bg-khushi-ivory"
                  >
                    Retry
                  </button>
                </div>
              ) : catalogueState.items.length === 0 ? (
                <div className="border border-khushi-beige bg-khushi-white p-10 text-center">
                  <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                    No Matching Inventory
                  </p>
                  <h2 className="mt-2 font-serif text-2xl font-medium text-khushi-charcoal">
                    {hasActiveFilters
                      ? "No published diamonds match the selected filters."
                      : "Verified diamond listings will appear here once published."}
                  </h2>
                  <p className="mx-auto mt-3 max-w-xl text-sm text-khushi-charcoal/75">
                    KHUSHI displays only live, admin-moderated stones from verified
                    suppliers.
                  </p>
                  <div className="mt-6 flex flex-wrap justify-center gap-3">
                    {hasActiveFilters ? (
                      <button
                        type="button"
                        onClick={handleResetAll}
                        className="border border-khushi-charcoal bg-khushi-charcoal px-6 py-3 text-xs uppercase tracking-[0.18em] text-khushi-ivory"
                      >
                        Clear All Filters
                      </button>
                    ) : (
                      <Link
                        href="/"
                        className="border border-khushi-charcoal px-6 py-3 text-xs uppercase tracking-[0.18em] text-khushi-charcoal"
                      >
                        Return Home
                      </Link>
                    )}
                  </div>
                </div>
              ) : (
                <>
                  <div className="grid gap-6 sm:grid-cols-2 xl:grid-cols-3">
                    {catalogueState.items.map((stone) => {
                      const primaryImage =
                        stone.media?.find(
                          (m) =>
                            m.media_type === "image" &&
                            m.is_primary &&
                            m.access_url
                        ) ||
                        stone.media?.find(
                          (m) => m.media_type === "image" && m.access_url
                        );

                      return (
                        <PublicDiamondCard
                          key={stone.id}
                          stone={stone}
                          isImageFailed={Boolean(
                            primaryImage?.id &&
                              failedMediaIds[primaryImage.id]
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

                  {/* Pagination Controls */}
                  <div className="flex flex-wrap items-center justify-between gap-4 border border-khushi-beige bg-khushi-white px-5 py-4 text-xs">
                    <span className="text-khushi-charcoal/75">
                      Showing page {filters.page} of {catalogueState.total_pages} (
                      {catalogueState.total} total)
                    </span>
                    <div className="flex gap-2">
                      <button
                        type="button"
                        disabled={filters.page <= 1}
                        onClick={() => handlePageChange(filters.page - 1)}
                        className="border border-khushi-beige px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal transition hover:border-khushi-charcoal disabled:opacity-40"
                      >
                        Previous
                      </button>
                      <button
                        type="button"
                        disabled={filters.page >= catalogueState.total_pages}
                        onClick={() => handlePageChange(filters.page + 1)}
                        className="border border-khushi-beige px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal transition hover:border-khushi-charcoal disabled:opacity-40"
                      >
                        Next
                      </button>
                    </div>
                  </div>
                </>
              )}
            </section>
          </div>
        </div>
      </main>
      <SiteFooter />
    </div>
  );
}

export default function DiamondsExplorerPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-screen flex-col bg-khushi-ivory">
          <SiteHeader />
          <main className="mx-auto max-w-7xl flex-1 px-5 py-16 text-center text-sm text-khushi-charcoal/70 sm:px-8">
            Loading diamond catalogue...
          </main>
          <SiteFooter />
        </div>
      }
    >
      <DiamondsExplorerContent />
    </Suspense>
  );
}
