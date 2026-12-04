"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useAuth } from "@/context/AuthContext";

const SECTION_LINKS = [
  { href: "/#categories", label: "Categories" },
  { href: "/#origins", label: "Natural & Lab-Grown" },
  { href: "/diamonds", label: "Catalogue" },
  { href: "/#trade-exchange", label: "Trade & B2B" },
];

export default function SiteHeader() {
  const router = useRouter();
  const { user, isAuthenticated, initializing, signOut } = useAuth();
  const [mobileOpen, setMobileOpen] = useState(false);

  async function handleSignOut() {
    setMobileOpen(false);
    await signOut();
    router.push("/auth/login");
  }

  return (
    <header className="sticky top-0 z-40 border-b border-khushi-beige bg-khushi-white/90 backdrop-blur-md">
      <div className="mx-auto flex max-w-7xl items-center justify-between gap-4 px-5 py-4 sm:px-8">
        <Link
          href="/"
          className="flex items-baseline gap-2.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-khushi-gold"
        >
          <span className="font-serif text-2xl font-semibold tracking-editorial text-khushi-charcoal sm:text-[26px]">
            KHUSHI
          </span>
          <span className="hidden text-[10px] uppercase tracking-[0.26em] text-khushi-gold sm:inline">
            Diamond Exchange
          </span>
        </Link>

        {/* Desktop editorial navigation */}
        <nav
          aria-label="Primary sections"
          className="hidden items-center gap-7 text-[11px] uppercase tracking-[0.18em] text-khushi-charcoal/80 lg:flex"
        >
          {SECTION_LINKS.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              className="transition-colors duration-200 hover:text-khushi-charcoal motion-reduce:transition-none"
            >
              {item.label}
            </Link>
          ))}
        </nav>

        {/* Desktop account & auth navigation */}
        <div className="hidden flex-wrap items-center justify-end gap-4 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal/85 md:flex">
          {initializing ? (
            <span className="text-[10px] text-khushi-charcoal/50">...</span>
          ) : isAuthenticated ? (
            <>
              <Link
                href="/account"
                className="whitespace-nowrap transition-colors hover:text-khushi-charcoal"
              >
                {user?.full_name || "Account"}
              </Link>
              {user?.role !== "admin" && (
                <Link
                  href="/account/onboarding"
                  className="whitespace-nowrap transition-colors hover:text-khushi-charcoal"
                >
                  Onboarding
                </Link>
              )}
              <Link
                href="/account/notifications"
                className="transition-colors hover:text-khushi-charcoal"
              >
                Alerts
              </Link>
              {user?.role === "customer" && (
                <>
                  <Link
                    href="/orders"
                    className="text-khushi-gold transition-colors hover:text-khushi-charcoal"
                  >
                    Orders
                  </Link>
                  <Link
                    href="/account/enquiries"
                    className="text-khushi-gold transition-colors hover:text-khushi-charcoal"
                  >
                    Enquiries
                  </Link>
                </>
              )}
              {user?.role === "supplier" && (
                <>
                  <Link
                    href="/supplier"
                    className="text-khushi-gold transition-colors hover:text-khushi-charcoal"
                  >
                    Supplier Portal
                  </Link>
                  <Link
                    href="/supplier/inventory"
                    className="transition-colors hover:text-khushi-charcoal"
                  >
                    Inventory
                  </Link>
                  <Link
                    href="/supplier/orders"
                    className="transition-colors hover:text-khushi-charcoal"
                  >
                    Orders
                  </Link>
                  <Link
                    href="/supplier/settlements"
                    className="transition-colors hover:text-khushi-charcoal"
                  >
                    Settlements
                  </Link>
                  <Link
                    href="/supplier/enquiries"
                    className="transition-colors hover:text-khushi-charcoal"
                  >
                    Enquiries
                  </Link>
                </>
              )}
              {user?.role === "admin" && (
                <>
                  <Link
                    href="/admin"
                    className="text-khushi-gold transition-colors hover:text-khushi-charcoal"
                  >
                    Admin Hub
                  </Link>
                  <Link
                    href="/admin/verifications"
                    className="text-khushi-gold transition-colors hover:text-khushi-charcoal"
                  >
                    Verifications
                  </Link>
                  <Link
                    href="/admin/diamonds"
                    className="text-khushi-gold transition-colors hover:text-khushi-charcoal"
                  >
                    Diamond Moderation
                  </Link>
                  <Link
                    href="/admin/enquiries"
                    className="text-khushi-gold transition-colors hover:text-khushi-charcoal"
                  >
                    Enquiries
                  </Link>
                  <Link
                    href="/admin/orders"
                    className="text-khushi-gold transition-colors hover:text-khushi-charcoal"
                  >
                    Orders
                  </Link>
                  <Link
                    href="/admin/finance"
                    className="text-khushi-gold transition-colors hover:text-khushi-charcoal"
                  >
                    Finance
                  </Link>
                </>
              )}
              <button
                type="button"
                onClick={handleSignOut}
                className="border border-khushi-beige px-3.5 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal transition-colors hover:border-khushi-charcoal"
              >
                Sign Out
              </button>
            </>
          ) : (
            <>
              <Link
                href="/auth/login"
                className="px-2 py-1.5 transition-colors hover:text-khushi-charcoal"
              >
                Sign In
              </Link>
              <Link
                href="/auth/register"
                className="border border-khushi-charcoal bg-khushi-charcoal px-4 py-2 text-[11px] uppercase tracking-[0.18em] text-khushi-ivory transition-colors hover:bg-khushi-charcoal/90"
              >
                Register
              </Link>
            </>
          )}
        </div>

        {/* Mobile menu toggle */}
        <button
          type="button"
          onClick={() => setMobileOpen((prev) => !prev)}
          aria-expanded={mobileOpen}
          aria-controls="khushi-mobile-nav"
          aria-label={mobileOpen ? "Close navigation menu" : "Open navigation menu"}
          className="inline-flex h-10 w-10 items-center justify-center border border-khushi-beige text-khushi-charcoal transition-colors hover:border-khushi-charcoal md:hidden"
        >
          <span className="sr-only">Menu</span>
          <svg
            width="18"
            height="18"
            viewBox="0 0 18 18"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.4"
            aria-hidden="true"
          >
            {mobileOpen ? (
              <path d="M4 4L14 14M14 4L4 14" />
            ) : (
              <path d="M2 4.5H16M2 9H16M2 13.5H16" />
            )}
          </svg>
        </button>
      </div>

      {/* Tablet/Mobile expandable drawer */}
      {mobileOpen && (
        <div
          id="khushi-mobile-nav"
          className="border-t border-khushi-beige bg-khushi-white px-5 py-6 md:hidden"
        >
          <nav aria-label="Mobile navigation" className="flex flex-col gap-4">
            {SECTION_LINKS.map((item) => (
              <Link
                key={item.href}
                href={item.href}
                onClick={() => setMobileOpen(false)}
                className="text-xs uppercase tracking-[0.18em] text-khushi-charcoal/85"
              >
                {item.label}
              </Link>
            ))}

            <div className="my-1 border-t border-khushi-beige" />

            {initializing ? null : isAuthenticated ? (
              <div className="flex flex-col gap-3">
                <Link
                  href="/account"
                  onClick={() => setMobileOpen(false)}
                  className="text-xs uppercase tracking-[0.16em] text-khushi-charcoal"
                >
                  Account ({user?.full_name || "Profile"})
                </Link>
                {user?.role !== "admin" && (
                  <Link
                    href="/account/onboarding"
                    onClick={() => setMobileOpen(false)}
                    className="text-xs uppercase tracking-[0.16em] text-khushi-charcoal/85"
                  >
                    Business Onboarding
                  </Link>
                )}
                <Link
                  href="/account/notifications"
                  onClick={() => setMobileOpen(false)}
                  className="text-xs uppercase tracking-[0.16em] text-khushi-charcoal/85"
                >
                  Notifications
                </Link>
                {user?.role === "customer" && (
                  <>
                    <Link
                      href="/orders"
                      onClick={() => setMobileOpen(false)}
                      className="text-xs uppercase tracking-[0.16em] text-khushi-gold"
                    >
                      My Orders
                    </Link>
                    <Link
                      href="/account/enquiries"
                      onClick={() => setMobileOpen(false)}
                      className="text-xs uppercase tracking-[0.16em] text-khushi-gold"
                    >
                      My Enquiries &amp; Quotes
                    </Link>
                  </>
                )}
                {user?.role === "supplier" && (
                  <>
                    <Link
                      href="/supplier"
                      onClick={() => setMobileOpen(false)}
                      className="text-xs uppercase tracking-[0.16em] text-khushi-gold"
                    >
                      Supplier Portal
                    </Link>
                    <Link
                      href="/supplier/inventory"
                      onClick={() => setMobileOpen(false)}
                      className="text-xs uppercase tracking-[0.16em] text-khushi-charcoal/85"
                    >
                      Diamond Inventory
                    </Link>
                    <Link
                      href="/supplier/orders"
                      onClick={() => setMobileOpen(false)}
                      className="text-xs uppercase tracking-[0.16em] text-khushi-charcoal/85"
                    >
                      Orders &amp; Fulfilment
                    </Link>
                    <Link
                      href="/supplier/settlements"
                      onClick={() => setMobileOpen(false)}
                      className="text-xs uppercase tracking-[0.16em] text-khushi-charcoal/85"
                    >
                      Earnings &amp; Settlements
                    </Link>
                    <Link
                      href="/supplier/enquiries"
                      onClick={() => setMobileOpen(false)}
                      className="text-xs uppercase tracking-[0.16em] text-khushi-charcoal/85"
                    >
                      Enquiries &amp; Quotes
                    </Link>
                  </>
                )}
                {user?.role === "admin" && (
                  <>
                    <Link
                      href="/admin"
                      onClick={() => setMobileOpen(false)}
                      className="text-xs uppercase tracking-[0.16em] text-khushi-gold"
                    >
                      Admin Hub
                    </Link>
                    <Link
                      href="/admin/verifications"
                      onClick={() => setMobileOpen(false)}
                      className="text-xs uppercase tracking-[0.16em] text-khushi-gold"
                    >
                      Admin Verifications
                    </Link>
                    <Link
                      href="/admin/diamonds"
                      onClick={() => setMobileOpen(false)}
                      className="text-xs uppercase tracking-[0.16em] text-khushi-gold"
                    >
                      Diamond Moderation
                    </Link>
                    <Link
                      href="/admin/orders"
                      onClick={() => setMobileOpen(false)}
                      className="text-xs uppercase tracking-[0.16em] text-khushi-gold"
                    >
                      Orders &amp; Refunds
                    </Link>
                    <Link
                      href="/admin/finance"
                      onClick={() => setMobileOpen(false)}
                      className="text-xs uppercase tracking-[0.16em] text-khushi-gold"
                    >
                      Ledger &amp; Settlements
                    </Link>
                    <Link
                      href="/admin/enquiries"
                      onClick={() => setMobileOpen(false)}
                      className="text-xs uppercase tracking-[0.16em] text-khushi-gold"
                    >
                      Enquiries &amp; Quotes
                    </Link>
                  </>
                )}
                <button
                  type="button"
                  onClick={handleSignOut}
                  className="mt-2 w-full border border-khushi-charcoal px-4 py-2.5 text-xs uppercase tracking-[0.18em] text-khushi-charcoal"
                >
                  Sign Out
                </button>
              </div>
            ) : (
              <div className="grid grid-cols-2 gap-3 pt-1">
                <Link
                  href="/auth/login"
                  onClick={() => setMobileOpen(false)}
                  className="border border-khushi-beige px-4 py-2.5 text-center text-xs uppercase tracking-[0.16em] text-khushi-charcoal"
                >
                  Sign In
                </Link>
                <Link
                  href="/auth/register"
                  onClick={() => setMobileOpen(false)}
                  className="border border-khushi-charcoal bg-khushi-charcoal px-4 py-2.5 text-center text-xs uppercase tracking-[0.16em] text-khushi-ivory"
                >
                  Register
                </Link>
              </div>
            )}
          </nav>
        </div>
      )}
    </header>
  );
}
