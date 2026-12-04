"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { useAuth } from "@/context/AuthContext";
import { formatCurrencyAmount, formatLabel } from "@/lib/formatters";

export default function AdminOrdersPage() {
  const router = useRouter();
  const { user, initializing, isAuthenticated, authFetch } = useAuth();

  const [statusFilter, setStatusFilter] = useState("");
  const [orders, setOrders] = useState([]);
  const [refunds, setRefunds] = useState([]);
  const [selectedOrderId, setSelectedOrderId] = useState("");
  const [selectedPayments, setSelectedPayments] = useState(null);
  const [confirmAnomalyIds, setConfirmAnomalyIds] = useState({});
  const [loading, setLoading] = useState(true);
  const [busyRefundId, setBusyRefundId] = useState("");
  const [errorMessage, setErrorMessage] = useState("");
  const [successMessage, setSuccessMessage] = useState("");

  useEffect(() => {
    if (!initializing && !isAuthenticated) {
      router.push("/auth/login");
    }
  }, [initializing, isAuthenticated, router]);

  const loadData = useCallback(async () => {
    if (!isAuthenticated || user?.role !== "admin") {
      setLoading(false);
      return;
    }
    setLoading(true);
    setErrorMessage("");
    try {
      const params = new URLSearchParams({ page: "1", page_size: "25" });
      if (statusFilter) params.set("status", statusFilter);
      const [ordRes, refRes] = await Promise.all([
        authFetch(`/admin/orders?${params.toString()}`),
        authFetch("/admin/payments/refunds?page=1&page_size=25"),
      ]);
      const orderItems = ordRes?.items || [];
      setOrders(orderItems);
      setRefunds(refRes?.items || []);
      if (orderItems.length > 0 && !selectedOrderId) {
        setSelectedOrderId(orderItems[0].id);
      }
    } catch (err) {
      setErrorMessage(err.message || "Unable to load admin order data.");
    } finally {
      setLoading(false);
    }
  }, [authFetch, isAuthenticated, selectedOrderId, statusFilter, user?.role]);

  const loadOrderPayments = useCallback(
    async (orderId) => {
      if (!orderId || user?.role !== "admin") return;
      try {
        const pay = await authFetch(
          `/admin/orders/${encodeURIComponent(orderId)}/payments`
        );
        setSelectedPayments(pay);
      } catch {
        setSelectedPayments(null);
      }
    },
    [authFetch, user?.role]
  );

  useEffect(() => {
    if (isAuthenticated) {
      loadData();
    }
  }, [isAuthenticated, loadData]);

  useEffect(() => {
    if (isAuthenticated && selectedOrderId) {
      loadOrderPayments(selectedOrderId);
    }
  }, [isAuthenticated, selectedOrderId, loadOrderPayments]);

  async function handleDispatchRefund(refund) {
    setBusyRefundId(refund.id);
    setErrorMessage("");
    setSuccessMessage("");
    try {
      await authFetch(
        `/admin/payments/refunds/${encodeURIComponent(refund.id)}/dispatch`,
        {
          method: "POST",
          body: {
            confirm_anomaly_refund: Boolean(confirmAnomalyIds[refund.id]),
          },
        }
      );
      setSuccessMessage(`Refund ${refund.id} dispatched cleanly.`);
      await loadData();
      if (selectedOrderId) await loadOrderPayments(selectedOrderId);
    } catch (err) {
      setErrorMessage(err.message || "Unable to dispatch refund.");
    } finally {
      setBusyRefundId("");
    }
  }

  if (initializing || !isAuthenticated || (loading && orders.length === 0 && user?.role === "admin")) {
    return (
      <div className="flex min-h-screen flex-col bg-khushi-ivory">
        <SiteHeader />
        <main className="flex flex-1 items-center justify-center px-6 py-16 text-sm text-khushi-charcoal/70">
          Loading admin orders and refund desk...
        </main>
        <SiteFooter />
      </div>
    );
  }

  if (user?.role !== "admin") {
    return (
      <div className="flex min-h-screen flex-col bg-khushi-ivory">
        <SiteHeader />
        <main className="mx-auto max-w-2xl flex-1 px-6 py-16 text-center">
          <div className="border border-khushi-beige bg-khushi-white p-10">
            <h1 className="font-serif text-3xl text-khushi-charcoal">
              Administrator Access Required
            </h1>
            <Link
              href="/account"
              className="mt-6 inline-block border border-khushi-charcoal px-5 py-2 text-xs uppercase tracking-[0.16em]"
            >
              Account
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
      <main className="mx-auto w-full max-w-7xl flex-1 px-5 py-10 sm:px-8">
        <div className="space-y-6">
          <section className="flex flex-col justify-between gap-4 border border-khushi-beige bg-khushi-white p-7 sm:flex-row sm:items-center">
            <div>
              <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                Admin Order &amp; Refund Oversight
              </p>
              <h1 className="mt-1 font-serif text-3xl font-medium text-khushi-charcoal">
                Orders, Payment Attempts &amp; Refund Recovery
              </h1>
            </div>
            <div className="flex flex-wrap gap-2">
              <Link
                href="/admin"
                className="border border-khushi-beige px-4 py-2 text-[11px] uppercase tracking-[0.16em]"
              >
                Admin Hub
              </Link>
              <Link
                href="/admin/finance"
                className="border border-khushi-gold px-4 py-2 text-[11px] uppercase tracking-[0.16em]"
              >
                Ledger &amp; Settlements
              </Link>
            </div>
          </section>

          <section className="flex flex-wrap gap-2 border border-khushi-beige bg-khushi-white p-4">
            {[
              "",
              "pending_payment",
              "confirmed",
              "partially_fulfilled",
              "fulfilled",
              "completed",
              "cancelled",
              "requires_refund",
            ].map((st) => (
              <button
                key={st || "all"}
                type="button"
                onClick={() => setStatusFilter(st)}
                className={`px-3 py-1.5 text-[11px] uppercase tracking-[0.14em] ${
                  statusFilter === st
                    ? "bg-khushi-charcoal text-white"
                    : "border border-khushi-beige bg-khushi-ivory"
                }`}
              >
                {st ? formatLabel(st) : "All Orders"}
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

          {successMessage && (
            <div className="border border-emerald-300 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">
              {successMessage}
            </div>
          )}

          <div className="grid gap-6 lg:grid-cols-5">
            <section className="space-y-3 border border-khushi-beige bg-khushi-white p-6 lg:col-span-2">
              <h2 className="font-serif text-xl font-medium text-khushi-charcoal">
                Orders ({orders.length})
              </h2>
              {orders.length === 0 ? (
                <p className="text-xs text-khushi-charcoal/70">No orders found.</p>
              ) : (
                <div className="space-y-2">
                  {orders.map((ord) => (
                    <button
                      key={ord.id}
                      type="button"
                      onClick={() => setSelectedOrderId(ord.id)}
                      className={`w-full border p-3 text-left text-xs transition ${
                        selectedOrderId === ord.id
                          ? "border-khushi-charcoal bg-khushi-ivory"
                          : "border-khushi-beige bg-khushi-white hover:border-khushi-gold"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-khushi-gold">
                          {ord.order_number}
                        </span>
                        <span className="font-medium">
                          {formatCurrencyAmount(ord.total_amount, ord.currency)}
                        </span>
                      </div>
                      <p className="mt-1 text-[11px] text-khushi-charcoal/75">
                        Order: {formatLabel(ord.order_status)} · Payment:{" "}
                        {formatLabel(ord.payment_status)}
                      </p>
                    </button>
                  ))}
                </div>
              )}
            </section>

            <section className="space-y-4 border border-khushi-beige bg-khushi-white p-6 lg:col-span-3">
              <h2 className="font-serif text-xl font-medium text-khushi-charcoal">
                Selected Order Payment &amp; Sub-Order Detail
              </h2>
              {selectedPayments?.order_id ? (
                <div className="space-y-4 text-xs">
                  <div className="border border-khushi-beige bg-khushi-ivory/60 p-4">
                    <p className="font-semibold text-khushi-charcoal">
                      {selectedPayments.order_number} ·{" "}
                      {formatCurrencyAmount(
                        selectedPayments.total_amount,
                        selectedPayments.currency
                      )}
                    </p>
                    <p className="mt-1 text-[11px] text-khushi-charcoal/75">
                      Status: {formatLabel(selectedPayments.order_status)} ·
                      Payment: {formatLabel(selectedPayments.payment_status)}
                    </p>
                  </div>

                  <div>
                    <p className="font-semibold uppercase tracking-wider text-khushi-charcoal/70">
                      Payment Attempts ({(selectedPayments.attempts || []).length})
                    </p>
                    <div className="mt-2 space-y-2">
                      {(selectedPayments.attempts || []).map((att, idx, arr) => (
                        <div
                          key={att.id}
                          className="border border-khushi-beige p-3"
                        >
                          Attempt #{arr.length - idx} · {formatLabel(att.provider)}{" "}
                          · <strong>{formatLabel(att.status)}</strong> · Order Ref:{" "}
                          {att.provider_order_id || "—"}
                          {att.provider_payment_id
                            ? ` · Pay Ref: ${att.provider_payment_id}`
                            : ""}
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              ) : (
                <p className="text-xs text-khushi-charcoal/70">
                  Select an order to inspect payment attempts and anomalies.
                </p>
              )}

              <div className="space-y-3 border-t border-khushi-beige pt-4">
                <h3 className="font-serif text-lg font-medium text-khushi-charcoal">
                  Refund Queue ({refunds.length})
                </h3>
                {refunds.length === 0 ? (
                  <p className="text-xs text-khushi-charcoal/70">
                    No refund intents recorded.
                  </p>
                ) : (
                  refunds.map((rf) => {
                    const needsConfirm =
                      rf.status === "requires_manual_intervention";
                    const canDispatch = [
                      "pending",
                      "failed",
                      "requires_manual_intervention",
                    ].includes(rf.status);
                    return (
                      <div
                        key={rf.id}
                        className="space-y-2 border border-khushi-beige bg-khushi-ivory/50 p-4 text-xs"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-semibold">
                            Refund · {formatLabel(rf.status)}
                          </span>
                          <span className="font-medium">
                            {formatCurrencyAmount(rf.amount, rf.currency)}
                          </span>
                        </div>
                        <p className="text-[11px] text-khushi-charcoal/80">
                          Reason: {rf.reason}
                        </p>
                        {canDispatch && (
                          <div className="flex flex-wrap items-center gap-3 pt-1">
                            {needsConfirm && (
                              <label className="flex items-center gap-1.5 text-[11px]">
                                <input
                                  type="checkbox"
                                  checked={Boolean(confirmAnomalyIds[rf.id])}
                                  onChange={(e) =>
                                    setConfirmAnomalyIds((p) => ({
                                      ...p,
                                      [rf.id]: e.target.checked,
                                    }))
                                  }
                                />
                                Confirm manual anomaly refund dispatch
                              </label>
                            )}
                            <button
                              type="button"
                              disabled={busyRefundId === rf.id}
                              onClick={() => handleDispatchRefund(rf)}
                              className="border border-khushi-charcoal bg-khushi-charcoal px-4 py-1.5 text-[10px] uppercase tracking-[0.16em] text-khushi-ivory disabled:opacity-50"
                            >
                              {busyRefundId === rf.id
                                ? "Dispatching..."
                                : "Dispatch Refund"}
                            </button>
                          </div>
                        )}
                      </div>
                    );
                  })
                )}
              </div>
            </section>
          </div>
        </div>
      </main>
      <SiteFooter />
    </div>
  );
}
