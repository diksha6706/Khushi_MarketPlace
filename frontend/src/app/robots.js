export default function robots() {
  const baseUrl = process.env.NEXT_PUBLIC_SITE_URL || "https://khushidiamonds.example";
  return {
    rules: [
      {
        userAgent: "*",
        allow: ["/", "/diamonds"],
        disallow: ["/admin", "/supplier", "/account", "/checkout", "/orders", "/auth"],
      },
    ],
    sitemap: `${baseUrl}/sitemap.xml`,
  };
}
