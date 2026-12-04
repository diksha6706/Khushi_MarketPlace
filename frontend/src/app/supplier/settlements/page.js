"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { useAuth } from "@/context/AuthContext";
import { formatCurrencyAmount, formatLabel } from "@/lib/formatters";

function SupplierSettlementsWorkspace() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const requestedBizId = searchParams.get("businessId") || "";
  const { user, initializing, isAuthenticated, authFetch } = useAuth();

  const [businesses, setBusinesses] = useState([]);
  const [selectedBizId, setSelectedBizId] = useState(requestedBizId);
  const [earnings, setEarnings] = useState(null);
  const [batches, setBatches] = useState([]);
  const [loading, setLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState("");

  useEffect(() => {
    if (!initializing && !isAuthenticated) {
      router.push("/auth/login");
    }
  }, [initializing, isAuthenticated, router]);

  const loadBusinesses = useCallback(async () => {
    if (!isAuthenticated) return;
    setLoading(true);
    try {
      const bizList = await authFetch("/businesses");
      const supBiz = (Array.isArray(bizList) ? bizList : []).filter(
        (b) => b.account_type === "supplier"
      );
      setBusinesses(supBiz);
      if (supBiz.length > 0) {
        setSelectedBizId((prev) =>
          prev && supBiz.some((b) => b.id === prev) ? prev : supBiz[0].id
        );
      } else {
        setLoading(false);
      }
    } catch (err) {
      setErrorMessage(err.message || "Unable to load supplier businesses.");
      setLoading(false);
    }
  }, [authFetch, isAuthenticated]);

  const loadFinanceData = useCallback(async () => {
    if (!isAuthenticated || !selectedBizId) return;
    setLoading(true);
    setErrorMessage("");
    try {
      const [earnData, batchData] = await Promise.all([
        authFetch(
          `/suppliers/businesses/${encodeURIComponent(
            selectedBizId
          )}/earnings?currency=INR`
        ),
        authFetch(
          `/suppliers/businesses/${encodeURIComponent(
            selectedBizId
          )}/settlements?page=1&page_size=20`
        ),
      ]);
      setEarnings(earnData);
      setBatches(batchData?.items || []);
    } catch (err) {
      setErrorMessage(err.message || "Unable to load earnings and settlements.");
    } finally {
      setLoading(false);
    }
  }, [authFetch, isAuthenticated, selectedBizId]);

  useEffect(() => {
    if (isAuthenticated) {
      loadBusinesses();
    }
  }, [isAuthenticated, loadBusinesses]);

  useEffect(() => {
    if (isAuthenticated && selectedBizId) {
      loadFinanceData();
    }
  }, [isAuthenticated, selectedBizId, loadFinanceData]);

  if (initializing || (loading && !earnings && businesses.length === 0)) {
    return (
      <main className="mx-auto max-w-6xl flex-1 px-6 py-16 text-sm text-khushi-charcoal/70">
        Loading supplier settlements...
      </main>
    );
  }

  if (user?.role !== "supplier" && businesses.length === 0) {
    return (
      <main className="mx-auto max-w-3xl flex-1 px-6 py-16 text-center">
        <div className="border border-khushi-beige bg-khushi-white p-10">
          <h1 className="font-serif text-3xl text-khushi-charcoal">
            Supplier Account Required
          </h1>
          <Link
            href="/account"
            className="mt-6 inline-block border border-khushi-charcoal bg-khushi-charcoal px-5 py-2 text-xs uppercase tracking-[0.16em] text-khushi-ivory"
          >
            Return to Account
          </Link>
        </div>
      </main>
    );
  }

  return (
    <main className="mx-auto w-full max-w-6xl flex-1 px-5 py-10 sm:px-8">
      <div className="space-y-6">
        <section className="flex flex-col justify-between gap-4 border border-khushi-beige bg-khushi-white p-7 sm:flex-row sm:items-center">
          <div>
            <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
              Supplier Financial Ledger View
            </p>
            <h1 className="mt-1 font-serif text-3xl font-medium text-khushi-charcoal">
              Earnings, Commissions &amp; Settlements
            </h1>
            <p className="mt-1 text-xs text-khushi-charcoal/75">
              Verified PostgreSQL double-entry payable balances, deducted
              marketplace commissions, and payout batch history.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            {businesses.length > 1 && (
              <select
                aria-label="Supplier business"
                value={selectedBizId}
                onChange={(e) => setSelectedBizId(e.target.value)}
                className="border border-khushi-beige bg-khushi-ivory px-3 py-2 text-sm"
              >
                {businesses.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.legal_name}
                  </option>
                ))}
              </select>
            )}
            <Link
              href={`/supplier/orders?businessId=${selectedBizId}`}
              className="border border-khushi-gold px-4 py-2 text-xs uppercase tracking-[0.16em] text-khushi-charcoal"
            >
              Orders &amp; Fulfilment
            </Link>
          </div>
        </section>

        {errorMessage && (
          <div
            role="alert"
            className="border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-900"
          >
            {errorMessage}
          </div>
        )}

        {earnings && (
          <>
            <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              {[
                {
                  label: "Total Gross Captured",
                  value: formatCurrencyAmount(
                    earnings.total_gross_captured,
                    earnings.currency
                  ),
                },
                {
                  label: `Commission Deducted (${(
                    Number(earnings.active_commission_rate) * 100
                  ).toFixed(2)}%)`,
                  value: formatCurrencyAmount(
                    earnings.total_commission_deducted,
                    earnings.currency
                  ),
                },
                {
                  label: "Available Payable Balance",
                  value: formatCurrencyAmount(
                    earnings.available_payable_balance,
                    earnings.currency
                  ),
                },
                {
                  label: "Settled Payouts",
                  value: formatCurrencyAmount(
                    earnings.total_settled_payouts,
                    earnings.currency
                  ),
                },
              ].map((card) => (
                <div
                  key={card.label}
                  className="border border-khushi-beige bg-khushi-white p-5"
                >
                  <p className="text-[10px] uppercase tracking-[0.18em] text-khushi-gold">
                    {card.label}
                  </p>
                  <p className="mt-2 font-serif text-2xl font-medium text-khushi-charcoal">
                    {card.value}
                  </p>
                </div>
              ))}
            </section>

            <section className="border border-khushi-beige bg-khushi-white p-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="font-serif text-2xl font-medium text-khushi-charcoal">
                  Eligible Delivered Sub-Orders for Settlement (
                  {(earnings.eligible_orders || []).length})
                </h2>
                <span className="text-xs font-medium text-khushi-charcoal">
                  Total Eligible:{" "}
                  {formatCurrencyAmount(
                    earnings.eligible_for_settlement_amount,
                    earnings.currency
                  )}
                </span>
              </div>

              {(earnings.eligible_orders || []).length === 0 ? (
                <p className="mt-3 text-xs text-khushi-charcoal/70">
                  No unallocated delivered sub-orders remaining for settlement.
                </p>
              ) : (
                <div className="mt-4 overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-khushi-beige text-[10px] uppercase tracking-wider text-khushi-charcoal/65">
                        <th className="py-2 pr-4">Sub-Order</th>
                        <th className="py-2 pr-4">Gross</th>
                        <th className="py-2 pr-4">Commission</th>
                        <th className="py-2 pr-4">Net Earned</th>
                        <th className="py-2 pr-4">Already Settled / Pending</th>
                        <th className="py-2">Remaining Eligible</th>
                      </tr>
                    </thead>
                    <tbody>
                      {earnings.eligible_orders.map((eo) => (
                        <tr key={eo.supplier_order_id} className="border-b border-khushi-beige/60">
                          <td className="py-2.5 pr-4 font-semibold">
                            {eo.sub_order_number}
                          </td>
                          <td className="py-2.5 pr-4">
                            {formatCurrencyAmount(eo.gross_amount, eo.currency)}
                          </td>
                          <td className="py-2.5 pr-4">
                            {formatCurrencyAmount(eo.commission_amount, eo.currency)}
                          </td>
                          <td className="py-2.5 pr-4">
                            {formatCurrencyAmount(eo.supplier_net_amount, eo.currency)}
                          </td>
                          <td className="py-2.5 pr-4">
                            {formatCurrencyAmount(
                              eo.already_allocated_or_settled,
                              eo.currency
                            )}
                          </td>
                          <td className="py-2.5 font-semibold text-emerald-900">
                            {formatCurrencyAmount(eo.eligible_remaining, eo.currency)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </>
        )}

        <section className="space-y-3 border border-khushi-beige bg-khushi-white p-6">
          <h2 className="font-serif text-2xl font-medium text-khushi-charcoal">
            Settlement Batches ({batches.length})
          </h2>
          {batches.length === 0 ? (
            <p className="text-xs text-khushi-charcoal/70">
              No settlement batches have been issued yet.
            </p>
          ) : (
            <div className="space-y-3">
              {batches.map((b) => (
                <article
                  key={b.id}
                  className="border border-khushi-beige bg-khushi-ivory/50 p-4 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-khushi-charcoal">
                      {b.batch_number} · {formatLabel(b.status)}
                    </span>
                    <span className="font-serif text-lg font-medium">
                      {formatCurrencyAmount(b.total_net_amount, b.currency)}
                    </span>
                  </div>
                  <p className="mt-1 text-[11px] text-khushi-charcoal/75">
                    Method: {formatLabel(b.payout_method)} · Reference:{" "}
                    {b.payout_reference || "Pending"} · Created{" "}
                    {new Date(b.created_at).toLocaleString()}
                  </p>
                  {b.failure_reason && (
                    <p className="mt-1 text-[11px] text-red-800">
                      Failure Reason: {b.failure_reason}
                    </p>
                  )}
                </article>
              ))}
            </div>
          )}
        </section>
      </div>
    </main>
  );
}

export default function SupplierSettlementsPage() {
  return (
    <div className="flex min-h-screen flex-col bg-khushi-ivory">
      <SiteHeader />
      <Suspense
        fallback={
          <main className="flex flex-1 items-center justify-center px-6 py-16 text-sm text-khushi-charcoal/70">
            Loading supplier settlements...
          </main>
        }
      >
        <SupplierSettlementsWorkspace />
      </Suspense>
      <SiteFooter />
    </div>
  );
}
