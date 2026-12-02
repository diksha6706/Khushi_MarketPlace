"use client";

import { useState } from "react";
import CategoryShowcase from "@/components/home/CategoryShowcase";
import CuratedCollections from "@/components/home/CuratedCollections";
import FeaturedCatalogue from "@/components/home/FeaturedCatalogue";
import HeroSlider from "@/components/home/HeroSlider";
import OriginShowcase from "@/components/home/OriginShowcase";
import TradeExchangeSection from "@/components/home/TradeExchangeSection";
import WhyKhushi from "@/components/home/WhyKhushi";

export default function HomeExperience() {
  const [originFilter, setOriginFilter] = useState("");
  const [shapeFilter, setShapeFilter] = useState("");

  function scrollToCatalogue() {
    const el = document.getElementById("featured-catalogue");
    if (el) {
      el.scrollIntoView({ behavior: "smooth" });
    }
  }

  function handleSelectShape(shape) {
    setShapeFilter(shape);
    if (shape) {
      scrollToCatalogue();
    }
  }

  function handleSelectOrigin(origin) {
    setOriginFilter(origin);
    if (origin) {
      scrollToCatalogue();
    }
  }

  function handleClearFilters() {
    setOriginFilter("");
    setShapeFilter("");
  }

  return (
    <>
      <HeroSlider />
      <CategoryShowcase
        selectedShape={shapeFilter}
        onSelectShape={handleSelectShape}
      />
      <OriginShowcase
        selectedOrigin={originFilter}
        onSelectOrigin={handleSelectOrigin}
      />
      <FeaturedCatalogue
        originFilter={originFilter}
        shapeFilter={shapeFilter}
        onOriginChange={setOriginFilter}
        onClearFilters={handleClearFilters}
      />
      <CuratedCollections />
      <WhyKhushi />
      <TradeExchangeSection />
    </>
  );
}
