import Image from "next/image";
import Link from "next/link";

// Temporary local editorial placeholder photography until genuine house/studio assets are supplied.
const COLLECTION_IMAGE = "/images/placeholders/collection-solitaire.jpg";

const GENUINE_OFFERINGS = [
  {
    code: "01",
    title: "Multi-Certificate Provenance",
    detail:
      "Every stone supports multiple independent lab dossiers stored in private, access-controlled custody.",
  },
  {
    code: "02",
    title: "Direct Diamond House Pricing",
    detail:
      "Transparent INR-first pricing with exact decimal calculation and clear trade specifications.",
  },
  {
    code: "03",
    title: "Verified Business Onboarding",
    detail:
      "All B2B buyers and supplier organizations undergo document verification and admin audit review.",
  },
];

export default function CuratedCollections() {
  return (
    <section
      id="collections"
      className="border-b border-khushi-beige bg-khushi-ivory py-16 sm:py-24"
    >
      <div className="mx-auto grid max-w-7xl items-center gap-10 px-5 sm:px-8 lg:grid-cols-12 lg:gap-14">
        <div className="lg:col-span-6">
          <div className="relative aspect-[4/3] w-full overflow-hidden border border-khushi-beige bg-khushi-white">
            <Image
              src={COLLECTION_IMAGE}
              alt="Curated emerald and oval cut diamonds arranged on a cream suede atelier sorting tray"
              fill
              sizes="(max-width: 1024px) 100vw, 50vw"
              className="object-cover"
            />
          </div>
        </div>

        <div className="lg:col-span-6">
          <p className="text-[11px] uppercase tracking-[0.24em] text-khushi-gold">
            Curated Collections &amp; Exchange Standards
          </p>
          <h2 className="mt-2 font-serif text-3xl font-medium text-khushi-charcoal sm:text-4xl">
            Composed for Collectors &amp; Fine Houses
          </h2>
          <p className="mt-4 text-sm leading-relaxed text-khushi-charcoal/80">
            Rather than promotional flash sales, KHUSHI prioritizes enduring
            grading integrity, direct provenance, and structured trade access.
          </p>

          <div className="mt-8 space-y-5 border-t border-khushi-beige pt-6">
            {GENUINE_OFFERINGS.map((item) => (
              <div key={item.code} className="flex gap-4">
                <span className="font-serif text-xl text-khushi-gold">
                  {item.code}
                </span>
                <div>
                  <h3 className="font-serif text-xl font-medium text-khushi-charcoal">
                    {item.title}
                  </h3>
                  <p className="mt-1 text-sm leading-relaxed text-khushi-charcoal/75">
                    {item.detail}
                  </p>
                </div>
              </div>
            ))}
          </div>

          <div className="mt-8 flex flex-wrap gap-4">
            <Link
              href="/auth/register"
              className="border border-khushi-charcoal bg-khushi-charcoal px-6 py-3 text-xs uppercase tracking-[0.18em] text-khushi-ivory transition-colors hover:bg-khushi-charcoal/90"
            >
              Open an Account
            </Link>
            <Link
              href="/account/onboarding"
              className="border border-khushi-gold px-6 py-3 text-xs uppercase tracking-[0.18em] text-khushi-charcoal transition-colors hover:bg-khushi-white"
            >
              Start Business Onboarding
            </Link>
          </div>
        </div>
      </div>
    </section>
  );
}
