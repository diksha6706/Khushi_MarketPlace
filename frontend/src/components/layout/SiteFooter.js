import Link from "next/link";

export default function SiteFooter() {
  return (
    <footer className="bg-khushi-white text-khushi-charcoal">
      <div className="mx-auto grid max-w-7xl gap-10 px-5 py-14 sm:grid-cols-2 sm:px-8 lg:grid-cols-4">
        <div className="sm:col-span-2 lg:col-span-1">
          <p className="font-serif text-2xl font-semibold tracking-editorial text-khushi-charcoal">
            KHUSHI
          </p>
          <p className="mt-3 max-w-xs text-xs leading-relaxed text-khushi-charcoal/70">
            A curated exchange for certified natural and lab-grown diamonds,
            serving private collectors, jewellers, and verified diamond houses.
          </p>
        </div>

        <div>
          <p className="text-[11px] uppercase tracking-[0.2em] text-khushi-gold">
            Exchange
          </p>
          <ul className="mt-4 space-y-2.5 text-xs text-khushi-charcoal/80">
            <li>
              <Link href="/#categories" className="hover:text-khushi-charcoal">
                Shop by Cut
              </Link>
            </li>
            <li>
              <Link href="/#origins" className="hover:text-khushi-charcoal">
                Natural &amp; Lab-Grown
              </Link>
            </li>
            <li>
              <Link
                href="/#featured-catalogue"
                className="hover:text-khushi-charcoal"
              >
                Featured Catalogue
              </Link>
            </li>
            <li>
              <Link href="/#why-khushi" className="hover:text-khushi-charcoal">
                Why KHUSHI
              </Link>
            </li>
          </ul>
        </div>

        <div>
          <p className="text-[11px] uppercase tracking-[0.2em] text-khushi-gold">
            Client &amp; Trade Portals
          </p>
          <ul className="mt-4 space-y-2.5 text-xs text-khushi-charcoal/80">
            <li>
              <Link href="/auth/login" className="hover:text-khushi-charcoal">
                Sign In
              </Link>
            </li>
            <li>
              <Link
                href="/auth/register"
                className="hover:text-khushi-charcoal"
              >
                Create Account
              </Link>
            </li>
            <li>
              <Link href="/account" className="hover:text-khushi-charcoal">
                Account &amp; Memberships
              </Link>
            </li>
            <li>
              <Link
                href="/account/onboarding"
                className="hover:text-khushi-charcoal"
              >
                Business Onboarding
              </Link>
            </li>
          </ul>
        </div>

        <div>
          <p className="text-[11px] uppercase tracking-[0.2em] text-khushi-gold">
            Governance &amp; Provenance
          </p>
          <p className="mt-4 text-xs leading-relaxed text-khushi-charcoal/70">
            Private document custody via signed URLs. Exact INR-first decimal
            accounting.
          </p>
          <p className="mt-3 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal/65">
            Admin-Moderated Listings · Verified Suppliers
          </p>
        </div>
      </div>

      <div className="border-t border-khushi-beige">
        <div className="mx-auto flex max-w-7xl flex-col justify-between gap-2 px-5 py-5 text-[11px] text-khushi-charcoal/65 sm:flex-row sm:items-center sm:px-8">
          <p>&copy; {new Date().getFullYear()} KHUSHI Diamond Exchange.</p>
          <p>Certified Natural &amp; Lab-Grown Diamonds · B2C &amp; B2B</p>
        </div>
      </div>
    </footer>
  );
}
