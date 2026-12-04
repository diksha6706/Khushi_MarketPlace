const INTERNAL_API_BASE =
  process.env.INTERNAL_API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_BASE_URL ||
  "http://127.0.0.1:8000/api/v1";

export async function generateMetadata({ params }) {
  const { id } = await params;
  const fallback = {
    title: "Diamond Dossier & Certification | KHUSHI Diamond Exchange",
    description:
      "Inspect certified natural or lab-grown diamond specifications, provenance, lab certificates, and insured acquisition options on KHUSHI.",
  };

  if (!id) return fallback;

  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 1500);
    try {
      const res = await fetch(
        `${INTERNAL_API_BASE}/diamonds/${encodeURIComponent(id)}`,
        { signal: controller.signal, cache: "no-store" }
      );
      if (!res.ok) return fallback;
      const d = await res.json();
      const title = `${d.carat} Carat ${d.shape} ${d.color}/${d.clarity} (${d.origin_type === "lab_grown" ? "Lab-Grown" : "Natural"})`;
      const description = `Certified ${d.carat} carat ${d.shape} diamond (${d.color} color, ${d.clarity} clarity) from ${d.supplier_display_name || "KHUSHI verified supplier"}.`;
      return {
        title,
        description,
        openGraph: {
          title,
          description,
          type: "website",
        },
      };
    } finally {
      clearTimeout(timer);
    }
  } catch {
    return fallback;
  }
}

export default function DiamondDetailLayout({ children }) {
  return children;
}
