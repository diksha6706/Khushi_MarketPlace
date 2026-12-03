"use client";

import Image from "next/image";
import Link from "next/link";
import { useEffect, useState } from "react";

// Temporary local editorial placeholder photography until genuine house/studio assets are supplied.
const HERO_SLIDES = [
  {
    id: "solitaire",
    eyebrow: "Natural & Lab-Grown Exchange",
    headline: "Quiet brilliance, sourced directly from verified diamond houses.",
    description:
      "KHUSHI connects private collectors, jewellers, and diamond traders with certified stones, transparent quotations, and verified provenance.",
    imageSrc: "/images/placeholders/hero-solitaire.jpg",
    imageAlt:
      "Macro photograph of a brilliant-cut solitaire diamond on warm ivory linen",
    primaryCta: { label: "Explore Catalogue", href: "#featured-catalogue" },
    secondaryCta: { label: "Create Account", href: "/auth/register" },
  },
  {
    id: "atelier",
    eyebrow: "B2B & Trade Provenance",
    headline: "Built for fine jewellers and discerning diamond houses.",
    description:
      "Manage multi-user trade teams, review independent laboratory certifications, and source verified inventory with institutional clarity.",
    imageSrc: "/images/placeholders/hero-atelier.jpg",
    imageAlt:
      "Fine diamond atelier sorting tray with emerald and oval cut diamonds and jeweller tweezers",
    primaryCta: { label: "Register Trade Account", href: "/auth/register" },
    secondaryCta: { label: "Client & Trade Sign In", href: "/auth/login" },
  },
  {
    id: "lab-grown",
    eyebrow: "Certified Precision",
    headline: "Every diamond backed by multi-certificate custody.",
    description:
      "Compare natural and lab-grown stones graded across cut, color, clarity, polish, symmetry, and fluorescence with exact INR transparency.",
    imageSrc: "/images/placeholders/hero-lab-grown.jpg",
    imageAlt:
      "Precision-faceted diamonds arranged on alabaster stone with muted gold reflections",
    primaryCta: { label: "View Categories", href: "#categories" },
    secondaryCta: { label: "Why KHUSHI", href: "#why-khushi" },
  },
];

export default function HeroSlider() {
  const [activeIndex, setActiveIndex] = useState(0);
  const [loadedSlides, setLoadedSlides] = useState([0]);
  const [isPaused, setIsPaused] = useState(false);
  const [prefersReducedMotion, setPrefersReducedMotion] = useState(false);

  useEffect(() => {
    setLoadedSlides((prev) =>
      prev.includes(activeIndex) ? prev : [...prev, activeIndex]
    );
  }, [activeIndex]);

  useEffect(() => {
    const mediaQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
    setPrefersReducedMotion(mediaQuery.matches);

    const handleChange = (event) => {
      setPrefersReducedMotion(event.matches);
    };
    mediaQuery.addEventListener("change", handleChange);
    return () => mediaQuery.removeEventListener("change", handleChange);
  }, []);

  useEffect(() => {
    if (prefersReducedMotion || isPaused) {
      return undefined;
    }
    const timer = window.setInterval(() => {
      setActiveIndex((prev) => (prev + 1) % HERO_SLIDES.length);
    }, 6500);
    return () => window.clearInterval(timer);
  }, [prefersReducedMotion, isPaused]);

  const currentSlide = HERO_SLIDES[activeIndex];

  function goToPrevious() {
    setActiveIndex((prev) => (prev - 1 + HERO_SLIDES.length) % HERO_SLIDES.length);
  }

  function goToNext() {
    setActiveIndex((prev) => (prev + 1) % HERO_SLIDES.length);
  }

  function handleKeyDown(event) {
    if (event.key === "ArrowLeft") {
      goToPrevious();
    } else if (event.key === "ArrowRight") {
      goToNext();
    }
  }

  return (
    <section
      id="hero"
      aria-roledescription="carousel"
      aria-label="KHUSHI editorial highlights"
      onMouseEnter={() => setIsPaused(true)}
      onMouseLeave={() => setIsPaused(false)}
      onFocusCapture={() => setIsPaused(true)}
      onBlurCapture={() => setIsPaused(false)}
      onKeyDown={handleKeyDown}
      className="border-b border-khushi-beige bg-khushi-ivory"
    >
      <div className="mx-auto grid max-w-7xl items-center gap-10 px-5 py-12 sm:px-8 sm:py-16 lg:grid-cols-12 lg:gap-12 lg:py-20">
        <div className="lg:col-span-6">
          <p className="text-[11px] uppercase tracking-[0.26em] text-khushi-gold">
            {currentSlide.eyebrow}
          </p>
          <h1 className="mt-4 font-serif text-4xl font-medium leading-[1.08] text-khushi-charcoal sm:text-5xl lg:text-6xl">
            {currentSlide.headline}
          </h1>
          <p className="mt-6 max-w-xl text-base leading-relaxed text-khushi-charcoal/80">
            {currentSlide.description}
          </p>

          <div className="mt-9 flex flex-wrap items-center gap-4">
            <Link
              href={currentSlide.primaryCta.href}
              className="inline-flex items-center border border-khushi-charcoal bg-khushi-charcoal px-6 py-3.5 text-xs uppercase tracking-[0.2em] text-khushi-ivory transition-colors duration-300 hover:bg-khushi-charcoal/90 motion-reduce:transition-none"
            >
              {currentSlide.primaryCta.label}
            </Link>
            <Link
              href={currentSlide.secondaryCta.href}
              className="inline-flex items-center border border-khushi-gold px-6 py-3.5 text-xs uppercase tracking-[0.2em] text-khushi-charcoal transition-colors duration-300 hover:bg-khushi-white motion-reduce:transition-none"
            >
              {currentSlide.secondaryCta.label}
            </Link>
          </div>

          {/* Accessible manual slide controls */}
          <div className="mt-10 flex items-center gap-5">
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={goToPrevious}
                aria-label="Previous editorial slide"
                className="inline-flex h-10 w-10 items-center justify-center border border-khushi-beige bg-khushi-white text-khushi-charcoal transition-colors hover:border-khushi-charcoal"
              >
                <span aria-hidden="true">&#8592;</span>
              </button>
              <button
                type="button"
                onClick={goToNext}
                aria-label="Next editorial slide"
                className="inline-flex h-10 w-10 items-center justify-center border border-khushi-beige bg-khushi-white text-khushi-charcoal transition-colors hover:border-khushi-charcoal"
              >
                <span aria-hidden="true">&#8594;</span>
              </button>
            </div>

            <div
              role="tablist"
              aria-label="Select editorial slide"
              className="flex items-center gap-2.5"
            >
              {HERO_SLIDES.map((slide, index) => {
                const isActive = index === activeIndex;
                return (
                  <button
                    key={slide.id}
                    type="button"
                    role="tab"
                    aria-selected={isActive}
                    aria-label={`Slide ${index + 1} of ${HERO_SLIDES.length}: ${slide.eyebrow}`}
                    onClick={() => setActiveIndex(index)}
                    className={`h-1.5 transition-all duration-300 motion-reduce:transition-none ${
                      isActive
                        ? "w-8 bg-khushi-charcoal"
                        : "w-4 bg-khushi-beige hover:bg-khushi-gold"
                    }`}
                  />
                );
              })}
            </div>
          </div>
        </div>

        <div className="lg:col-span-6">
          <div className="relative aspect-[4/3] w-full overflow-hidden border border-khushi-beige bg-khushi-white">
            {HERO_SLIDES.map((slide, index) => {
              if (!loadedSlides.includes(index)) {
                return null;
              }
              return (
                <div
                  key={slide.id}
                  aria-hidden={index !== activeIndex}
                  className={`absolute inset-0 transition-opacity duration-700 motion-reduce:transition-none motion-reduce:duration-0 ${
                    index === activeIndex
                      ? "opacity-100"
                      : "pointer-events-none opacity-0"
                  }`}
                >
                  <Image
                    src={slide.imageSrc}
                    alt={slide.imageAlt}
                    fill
                    priority={index === 0}
                    sizes="(max-width: 1024px) 100vw, 50vw"
                    className="object-cover"
                  />
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </section>
  );
}
