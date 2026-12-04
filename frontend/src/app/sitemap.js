export const dynamic = "force-dynamic";

export default async function sitemap() {
  const baseUrl = process.env.NEXT_PUBLIC_SITE_URL || "https://khushidiamonds.example";
  const entries = [
    { url: `${baseUrl}/`, changeFrequency: "daily", priority: 1.0 },
    { url: `${baseUrl}/diamonds`, changeFrequency: "hourly", priority: 0.9 },
  ];

  const apiBase =
    process.env.INTERNAL_API_BASE_URL ||
    process.env.NEXT_PUBLIC_API_BASE_URL ||
    "";
  if (apiBase) {
    try {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 1500);
      try {
        const res = await fetch(`${apiBase}/diamonds?page=1&page_size=50`, {
          signal: controller.signal,
          cache: "no-store",
        });
        if (res.ok) {
          const payload = await res.json();
          for (const d of payload?.items || []) {
            if (d?.id) {
              entries.push({
                url: `${baseUrl}/diamonds/${d.id}`,
                changeFrequency: "daily",
                priority: 0.8,
              });
            }
          }
        }
      } finally {
        clearTimeout(timer);
      }
    } catch {
      // Static entries remain intact when backend API is unreachable at build time
    }
  }
  return entries;
}
