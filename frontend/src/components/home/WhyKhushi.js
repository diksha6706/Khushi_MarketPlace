const ADVANTAGES = [
  {
    number: "I",
    title: "Multi-Certificate Verification",
    description:
      "Each listed stone supports multiple gemological certificates with private document storage and verifiable lab references.",
  },
  {
    number: "II",
    title: "Vetted Diamond Houses",
    description:
      "Suppliers complete business credential review and KYC verification before any inventory is eligible for moderation.",
  },
  {
    number: "III",
    title: "INR-First Precision",
    description:
      "Engineered around exact decimal arithmetic, single-currency checkout clarity, and transparent commission governance.",
  },
  {
    number: "IV",
    title: "Private Custody & Audit Trail",
    description:
      "Sensitive corporate filings and certificates stay in private object storage accessed only through short-lived signed URLs.",
  },
];

export default function WhyKhushi() {
  return (
    <section
      id="why-khushi"
      className="border-b border-khushi-beige bg-khushi-white py-16 sm:py-24"
    >
      <div className="mx-auto max-w-7xl px-5 sm:px-8">
        <div className="max-w-2xl">
          <p className="text-[11px] uppercase tracking-[0.24em] text-khushi-gold">
            Platform Foundations
          </p>
          <h2 className="mt-2 font-serif text-3xl font-medium text-khushi-charcoal sm:text-4xl">
            Why Choose KHUSHI
          </h2>
        </div>

        <div className="mt-10 grid gap-6 sm:grid-cols-2 lg:grid-cols-4">
          {ADVANTAGES.map((pillar) => (
            <article
              key={pillar.number}
              className="border border-khushi-beige bg-khushi-ivory/45 p-7 transition-colors duration-300 hover:border-khushi-gold motion-reduce:transition-none"
            >
              <span className="font-serif text-2xl text-khushi-gold">
                {pillar.number}
              </span>
              <h3 className="mt-4 font-serif text-2xl font-medium text-khushi-charcoal">
                {pillar.title}
              </h3>
              <p className="mt-3 text-sm leading-relaxed text-khushi-charcoal/75">
                {pillar.description}
              </p>
            </article>
          ))}
        </div>
      </div>
    </section>
  );
}
