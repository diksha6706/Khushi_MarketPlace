import Image from "next/image";
import Link from "next/link";

// Temporary local editorial placeholder photography until genuine house/studio assets are supplied.
const TRADE_IMAGE = "/images/placeholders/trade-b2b.jpg";

export default function TradeExchangeSection() {
  return (
    <section
      id="trade-exchange"
      className="border-b border-khushi-beige bg-khushi-ivory py-16 sm:py-24"
    >
      <div className="mx-auto grid max-w-7xl items-center gap-10 px-5 sm:px-8 lg:grid-cols-12 lg:gap-14">
        <div className="order-2 lg:order-1 lg:col-span-6">
          <p className="text-[11px] uppercase tracking-[0.24em] text-khushi-gold">
            B2B Buyers &amp; Diamond Suppliers
          </p>
          <h2 className="mt-2 font-serif text-3xl font-medium text-khushi-charcoal sm:text-4xl">
            Built for Jewellers, Traders &amp; Verified Suppliers
          </h2>
          <p className="mt-4 text-sm leading-relaxed text-khushi-charcoal/80">
            Operate as a single collector or an entire organization. KHUSHI
            supports multi-user business accounts with role-based permissions for
            Owners, Managers, and Buyers, alongside structured KYB onboarding.
          </p>

          <div className="mt-7 grid gap-4 sm:grid-cols-2">
            <div className="border border-khushi-beige bg-khushi-white p-5">
              <p className="text-[10px] uppercase tracking-[0.2em] text-khushi-gold">
                For B2B Buyers
              </p>
              <h3 className="mt-1.5 font-serif text-xl font-medium text-khushi-charcoal">
                Trade &amp; Jewellery Houses
              </h3>
              <p className="mt-2 text-xs leading-relaxed text-khushi-charcoal/75">
                Register your company, invite team buyers and managers, and
                complete business verification in one portal.
              </p>
            </div>

            <div className="border border-khushi-beige bg-khushi-white p-5">
              <p className="text-[10px] uppercase tracking-[0.2em] text-khushi-gold">
                For Suppliers
              </p>
              <h3 className="mt-1.5 font-serif text-xl font-medium text-khushi-charcoal">
                Cutters &amp; Sightholders
              </h3>
              <p className="mt-2 text-xs leading-relaxed text-khushi-charcoal/75">
                Create your supplier business account, submit corporate KYB
                filings, and prepare for verified inventory publishing.
              </p>
            </div>
          </div>

          <div className="mt-8 flex flex-wrap gap-4">
            <Link
              href="/auth/register"
              className="border border-khushi-charcoal bg-khushi-charcoal px-6 py-3 text-xs uppercase tracking-[0.18em] text-khushi-ivory transition-colors hover:bg-khushi-charcoal/90"
            >
              Register Business Account
            </Link>
            <Link
              href="/account"
              className="border border-khushi-gold px-6 py-3 text-xs uppercase tracking-[0.18em] text-khushi-charcoal transition-colors hover:bg-khushi-white"
            >
              Manage Team &amp; Memberships
            </Link>
          </div>
        </div>

        <div className="order-1 lg:order-2 lg:col-span-6">
          <div className="relative aspect-[4/3] w-full overflow-hidden border border-khushi-beige bg-khushi-white">
            <Image
              src={TRADE_IMAGE}
              alt="Gemologist inspection desk with jeweller loupe, parcel paper, and graded diamonds"
              fill
              sizes="(max-width: 1024px) 100vw, 50vw"
              className="object-cover"
            />
          </div>
        </div>
      </div>
    </section>
  );
}
