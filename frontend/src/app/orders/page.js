"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { useAuth } from "@/context/AuthContext";
import { formatCurrencyAmount, formatLabel } from "@/lib/formatters";

const ORDER_STATUS_FILTERS = [
  { value: "", label: "All Orders" },
  { value: "pending_payment", label: "Pending Payment" },
  { value: "confirmed", label: "Confirmed" },
  { value: "partially_fulfilled", label: "Partially Fulfilled" },
  { value: "fulfilled", label: "Fulfilled" },
  { value: "completed", label: "Completed" },
  { value: "cancelled", label: "Cancelled" },
  { value: "requires_refund", label: "Requires Refund" },
];

export default function BuyerOrdersPage() {
  const router = useRouter();
  const { user, initializing, isAuthenticated, authFetch } = useAuth();

  const [statusFilter, setStatusFilter] = useState("");
  const [page, setPage] = useState(1);
  const [listData, setListData] = useState({
    items: [],
    total: 0,
    total_pages: 1,
  });
  const [loading, setLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState("");

  useEffect(() => {
    if (!initializing && !isAuthenticated) {
      router.push("/auth/login");
    }
  }, [initializing, isAuthenticated, router]);

  const loadOrders = useCallback(async () => {
    if (!isAuthenticated || user?.role !== "customer") {
      setLoading(false);
      return;
    }
    setLoading(true);
    setErrorMessage("");
    try {
      const params = new URLSearchParams();
      if (statusFilter) params.set("status", statusFilter);
      params.set("page", String(page));
      params.set("page_size", "20");
      const data = await authFetch(`/orders?${params.toString()}`);
      setListData({
        items: data.items || [],
        total: data.total ?? 0,
        total_pages: Math.max(1, data.total_pages ?? 1),
      });
    } catch (err) {
      setErrorMessage(err.message || "Unable to load your orders.");
    } finally {
      setLoading(false);
    }
  }, [authFetch, isAuthenticated, page, statusFilter, user?.role]);

  useEffect(() => {
    if (isAuthenticated) {
      loadOrders();
    }
  }, [isAuthenticated, loadOrders]);

  if (initializing || !isAuthenticated) {
    return (
      <div className="flex min-h-screen flex-col bg-khushi-ivory">
        <SiteHeader />
        <main className="flex flex-1 items-center justify-center px-6 py-16 text-sm text-khushi-charcoal/70">
          Restoring session...
        </main>
        <SiteFooter />
      </div>
    );
  }

  if (user?.role !== "customer") {
    return (
      <div className="flex min-h-screen flex-col bg-khushi-ivory">
        <SiteHeader />
        <main className="mx-auto max-w-2xl flex-1 px-6 py-16 text-center">
          <div className="border border-khushi-beige bg-khushi-white p-10">
            <h1 className="font-serif text-3xl text-khushi-charcoal">
              Customer Account Required
            </h1>
            <Link
              href="/account"
              className="mt-6 inline-block border border-khushi-charcoal px-5 py-2 text-xs uppercase tracking-[0.16em]"
            >
              Return to Account
            </Link>
          </div>
        </main>
        <SiteFooter />
      </div>
    );
  }

  return (
    <div className="flex min-h-screen flex-col bg-khushi-ivory">
      <SiteHeader />
      <main className="mx-auto w-full max-w-6xl flex-1 px-5 py-10 sm:px-8">
        <div className="space-y-6">
          <section className="flex flex-col justify-between gap-4 border border-khushi-beige bg-khushi-white p-7 sm:flex-row sm:items-center">
            <div>
              <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                Buyer Order Desk
              </p>
              <h1 className="mt-1 font-serif text-3xl font-medium text-khushi-charcoal">
                My Orders &amp; Payments
              </h1>
              <p className="mt-1 text-xs text-khushi-charcoal/75">
                Track reserved diamond orders, initiate or reconcile payments, and
                inspect insured fulfilment shipments.
              </p>
            </div>
            <div className="flex flex-wrap gap-3">
              <Link
                href="/diamonds"
                className="border border-khushi-charcoal bg-khushi-charcoal px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-ivory"
              >
                Explore Diamonds
              </Link>
              <Link
                href="/account/enquiries"
                className="border border-khushi-gold px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal"
              >
                My Enquiries
              </Link>
            </div>
          </section>

          <section className="flex flex-wrap gap-2 border border-khushi-beige bg-khushi-white p-4">
            {ORDER_STATUS_FILTERS.map((opt) => (
              <button
                key={opt.value || "all"}
                type="button"
                onClick={() => {
                  setStatusFilter(opt.value);
                  setPage(1);
                }}
                className={`px-3 py-1.5 text-[11px] uppercase tracking-[0.14em] transition ${
                  statusFilter === opt.value
                    ? "bg-khushi-charcoal text-white"
                    : "border border-khushi-beige bg-khushi-ivory text-khushi-charcoal hover:border-khushi-charcoal"
                }`}
              >
                {opt.label}
              </button>
            ))}
          </section>

          {errorMessage && (
            <div
              role="alert"
              className="border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-900"
            >
              {errorMessage}
            </div>
          )}

          {loading ? (
            <div className="border border-khushi-beige bg-khushi-white p-10 text-center text-sm text-khushi-charcoal/70">
              Loading orders...
            </div>
          ) : listData.items.length === 0 ? (
            <div className="border border-khushi-beige bg-khushi-white p-10 text-center text-sm text-khushi-charcoal/70">
              No orders found for the current filter.
            </div>
          ) : (
            <div className="space-y-4">
              {listData.items.map((order) => (
                <article
                  key={order.id}
                  className="border border-khushi-beige bg-khushi-white p-6"
                >
                  <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
                    <div>
                      <p className="text-xs font-semibold uppercase tracking-[0.16em] text-khushi-gold">
                        {order.order_number}
                      </p>
                      <h2 className="mt-1 font-serif text-2xl font-medium text-khushi-charcoal">
                        {formatCurrencyAmount(order.total_amount, order.currency)}
                      </h2>
                      <p className="mt-1 text-xs text-khushi-charcoal/70">
                        Placed {new Date(order.created_at).toLocaleString()} · Order:{" "}
                        <strong>{formatLabel(order.order_status)}</strong> · Payment:{" "}
                        <strong>{formatLabel(order.payment_status)}</strong>
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-3">
                      <Link
                        href={`/orders/${order.id}`}
                        className="border border-khushi-charcoal bg-khushi-charcoal px-5 py-2.5 text-xs uppercase tracking-[0.16em] text-khushi-ivory transition hover:bg-khushi-charcoal/90"
                      >
                        View Order &amp; Payments
                      </Link>
                    </div>
                  </div>
                </article>
              ))}
            </div>
          )}

          {listData.total_pages > 1 && (
            <div className="flex items-center justify-between border border-khushi-beige bg-khushi-white px-5 py-3 text-xs">
              <span>
                Page {page} of {listData.total_pages} ({listData.total} orders)
              </span>
              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={page <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  className="border border-khushi-beige px-3 py-1 disabled:opacity-40"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={page >= listData.total_pages}
                  onClick={() => setPage((p) => p + 1)}
                  className="border border-khushi-beige px-3 py-1 disabled:opacity-40"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>
      </main>
      <SiteFooter />
    </div>
  );
}
