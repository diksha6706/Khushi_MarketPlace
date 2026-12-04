"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { useAuth } from "@/context/AuthContext";
import { formatCurrencyAmount, formatLabel } from "@/lib/formatters";

function makeKey(prefix) {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export default function BuyerOrderDetailPage() {
  const params = useParams();
  const orderId = Array.isArray(params?.id) ? params.id[0] : params?.id || "";
  const router = useRouter();
  const { user, initializing, isAuthenticated, authFetch } = useAuth();

  const [order, setOrder] = useState(null);
  const [paymentState, setPaymentState] = useState({ attempts: [], refunds: [] });
  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState("");
  const [cancelReason, setCancelReason] = useState("");
  const [errorMessage, setErrorMessage] = useState("");
  const [successMessage, setSuccessMessage] = useState("");
  const payInitKeyRef = useRef({ count: -1, key: makeKey("payinit") });

  useEffect(() => {
    if (!initializing && !isAuthenticated) {
      router.push("/auth/login");
    }
  }, [initializing, isAuthenticated, router]);

  const loadOrderAndPayments = useCallback(async () => {
    if (!isAuthenticated || !orderId) return;
    setLoading(true);
    setErrorMessage("");
    try {
      const [ord, pay] = await Promise.all([
        authFetch(`/orders/${encodeURIComponent(orderId)}`),
        authFetch(`/orders/${encodeURIComponent(orderId)}/payments`),
      ]);
      setOrder(ord);
      setPaymentState({
        attempts: pay?.attempts || [],
        refunds: pay?.refunds || [],
      });
    } catch (err) {
      setErrorMessage(err.message || "Unable to load order details.");
    } finally {
      setLoading(false);
    }
  }, [authFetch, isAuthenticated, orderId]);

  useEffect(() => {
    if (isAuthenticated && orderId) {
      loadOrderAndPayments();
    }
  }, [isAuthenticated, orderId, loadOrderAndPayments]);

  async function handleInitiatePayment() {
    const curCount = paymentState.attempts.length;
    if (payInitKeyRef.current.count !== curCount) {
      payInitKeyRef.current = { count: curCount, key: makeKey("payinit") };
    }
    setBusyAction("initiate");
    setErrorMessage("");
    setSuccessMessage("");
    try {
      const attempt = await authFetch(
        `/orders/${encodeURIComponent(orderId)}/payments/initiate`,
        {
          method: "POST",
          headers: { "Idempotency-Key": payInitKeyRef.current.key },
        }
      );
      payInitKeyRef.current = { count: curCount + 1, key: makeKey("payinit") };
      setSuccessMessage(
        `Payment attempt #${curCount + 1} (${formatLabel(
          attempt.status
        )}) prepared for ${formatLabel(attempt.provider)}.`
      );
      await loadOrderAndPayments();
    } catch (err) {
      setErrorMessage(err.message || "Unable to initiate payment.");
    } finally {
      setBusyAction("");
    }
  }

  async function handleReconcilePayment(attemptId = null) {
    setBusyAction("reconcile");
    setErrorMessage("");
    setSuccessMessage("");
    try {
      const res = await authFetch(
        `/orders/${encodeURIComponent(orderId)}/payments/reconcile`,
        {
          method: "POST",
          body: attemptId ? { attempt_id: attemptId } : {},
        }
      );
      setSuccessMessage(
        `Payment status checked with provider: ${formatLabel(
          res.attempt?.status || res.order_payment_status
        )}.`
      );
      await loadOrderAndPayments();
    } catch (err) {
      setErrorMessage(err.message || "Unable to reconcile payment status.");
    } finally {
      setBusyAction("");
    }
  }

  async function handleCancelOrder(event) {
    event.preventDefault();
    if (cancelReason.trim().length < 5) {
      setErrorMessage("Please provide a cancellation reason (at least 5 characters).");
      return;
    }
    setBusyAction("cancel");
    setErrorMessage("");
    setSuccessMessage("");
    try {
      await authFetch(`/orders/${encodeURIComponent(orderId)}/cancel`, {
        method: "POST",
        body: { reason: cancelReason.trim() },
      });
      setCancelReason("");
      setSuccessMessage("Unpaid order cancelled and reserved inventory released.");
      await loadOrderAndPayments();
    } catch (err) {
      setErrorMessage(err.message || "Unable to cancel order.");
    } finally {
      setBusyAction("");
    }
  }

  if (initializing || !isAuthenticated || (loading && user?.role === "customer")) {
    return (
      <div className="flex min-h-screen flex-col bg-khushi-ivory">
        <SiteHeader />
        <main className="flex flex-1 items-center justify-center px-6 py-16 text-sm text-khushi-charcoal/70">
          Loading order dossier...
        </main>
        <SiteFooter />
      </div>
    );
  }

  if (isAuthenticated && user?.role !== "customer") {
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

  if (!order) {
    return (
      <div className="flex min-h-screen flex-col bg-khushi-ivory">
        <SiteHeader />
        <main className="mx-auto max-w-3xl flex-1 px-6 py-16 text-center">
          <div className="border border-khushi-beige bg-khushi-white p-10">
            <p className="text-sm text-red-800">{errorMessage || "Order not found."}</p>
            <Link
              href="/orders"
              className="mt-4 inline-block border border-khushi-charcoal px-5 py-2 text-xs uppercase tracking-[0.16em]"
            >
              Back to My Orders
            </Link>
          </div>
        </main>
        <SiteFooter />
      </div>
    );
  }

  const latestAttempt = paymentState.attempts[0] || null;
  const canPay =
    order.order_status === "pending_payment" &&
    order.payment_status !== "captured" &&
    user?.role === "customer";

  return (
    <div className="flex min-h-screen flex-col bg-khushi-ivory">
      <SiteHeader />
      <main className="mx-auto w-full max-w-6xl flex-1 px-5 py-10 sm:px-8">
        <div className="space-y-6">
          <section className="flex flex-col justify-between gap-4 border border-khushi-beige bg-khushi-white p-7 sm:flex-row sm:items-center">
            <div>
              <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                Order {order.order_number}
              </p>
              <h1 className="mt-1 font-serif text-3xl font-medium text-khushi-charcoal">
                {formatCurrencyAmount(order.total_amount, order.currency)}
              </h1>
              <p className="mt-1 text-xs text-khushi-charcoal/75">
                Order Status: <strong>{formatLabel(order.order_status)}</strong> ·
                Payment: <strong>{formatLabel(order.payment_status)}</strong>
                {order.reservation_expires_at &&
                  order.order_status === "pending_payment" && (
                    <>
                      {" "}
                      · Reservation Expires:{" "}
                      {new Date(order.reservation_expires_at).toLocaleString()}
                    </>
                  )}
              </p>
            </div>
            <Link
              href="/orders"
              className="border border-khushi-beige px-4 py-2 text-xs uppercase tracking-[0.16em] text-khushi-charcoal hover:border-khushi-charcoal"
            >
              All Orders
            </Link>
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

          <div className="grid gap-6 lg:grid-cols-3">
            {/* Left column: Payment lifecycle & actions */}
            <section className="space-y-4 border border-khushi-beige bg-khushi-white p-6 lg:col-span-2">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h2 className="font-serif text-2xl font-medium text-khushi-charcoal">
                  Payment &amp; Verification Status
                </h2>
                <div className="flex flex-wrap gap-2">
                  {canPay && (
                    <button
                      type="button"
                      disabled={busyAction !== ""}
                      onClick={handleInitiatePayment}
                      className="border border-khushi-charcoal bg-khushi-charcoal px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-ivory transition hover:bg-khushi-charcoal/90 disabled:opacity-50"
                    >
                      {busyAction === "initiate"
                        ? "Preparing..."
                        : paymentState.attempts.length > 0
                          ? "Retry / Initiate Payment"
                          : "Initiate Payment"}
                    </button>
                  )}
                  {latestAttempt && (
                    <button
                      type="button"
                      disabled={busyAction !== ""}
                      onClick={() => handleReconcilePayment(latestAttempt.id)}
                      className="border border-khushi-gold px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal hover:bg-khushi-ivory disabled:opacity-50"
                    >
                      {busyAction === "reconcile"
                        ? "Checking..."
                        : "Reconcile Payment Status"}
                    </button>
                  )}
                </div>
              </div>

              {latestAttempt?.client_action_payload && (
                <div className="border border-khushi-gold/50 bg-khushi-ivory p-4 text-xs">
                  <p className="font-semibold uppercase tracking-[0.14em] text-khushi-charcoal">
                    Gateway Session Details ({formatLabel(latestAttempt.provider)})
                  </p>
                  <p className="mt-1 text-khushi-charcoal/80">
                    Provider Order ID:{" "}
                    <code>{latestAttempt.provider_order_id || "—"}</code> · Status:{" "}
                    <strong>{formatLabel(latestAttempt.status)}</strong>
                  </p>
                </div>
              )}

              <div className="space-y-2">
                <h3 className="text-xs font-semibold uppercase tracking-[0.16em] text-khushi-charcoal/70">
                  Payment Attempts ({paymentState.attempts.length})
                </h3>
                {paymentState.attempts.length === 0 ? (
                  <p className="text-xs text-khushi-charcoal/70">
                    No payment attempts initiated yet.
                  </p>
                ) : (
                  <div className="space-y-2">
                    {paymentState.attempts.map((att, idx, arr) => (
                      <div
                        key={att.id}
                        className="border border-khushi-beige bg-khushi-ivory/60 p-3 text-xs"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-semibold text-khushi-charcoal">
                            Attempt #{arr.length - idx} ·{" "}
                            {formatLabel(att.provider)} · {formatLabel(att.status)}
                          </span>
                          <span>
                            {formatCurrencyAmount(att.amount, att.currency)}
                          </span>
                        </div>
                        <p className="mt-1 text-[11px] text-khushi-charcoal/70">
                          Order Ref: {att.provider_order_id || "—"}
                          {att.captured_amount
                            ? ` · Captured: ${formatCurrencyAmount(
                                att.captured_amount,
                                att.captured_currency || att.currency
                              )}`
                            : ""}
                        </p>
                        {att.failure_reason && (
                          <p className="mt-1 text-[11px] text-red-800">
                            {att.failure_reason}
                          </p>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {paymentState.refunds.length > 0 && (
                <div className="space-y-2 border-t border-khushi-beige pt-4">
                  <h3 className="text-xs font-semibold uppercase tracking-[0.16em] text-khushi-charcoal/70">
                    Refund Records ({paymentState.refunds.length})
                  </h3>
                  {paymentState.refunds.map((ref) => (
                    <div
                      key={ref.id}
                      className="border border-amber-300 bg-amber-50 p-3 text-xs"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold">
                          Refund · {formatLabel(ref.status)}
                        </span>
                        <span>{formatCurrencyAmount(ref.amount, ref.currency)}</span>
                      </div>
                      <p className="mt-1 text-[11px] text-khushi-charcoal/80">
                        Reason: {ref.reason}
                      </p>
                    </div>
                  ))}
                </div>
              )}

              {canPay && (
                <form
                  onSubmit={handleCancelOrder}
                  className="space-y-2 border-t border-khushi-beige pt-4"
                >
                  <label
                    htmlFor="order-cancel-reason"
                    className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
                  >
                    Cancel Unpaid Order
                  </label>
                  <div className="flex flex-col gap-2 sm:flex-row">
                    <input
                      id="order-cancel-reason"
                      value={cancelReason}
                      onChange={(e) => setCancelReason(e.target.value)}
                      placeholder="Cancellation reason (min 5 chars)..."
                      className="flex-1 border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-xs"
                    />
                    <button
                      type="submit"
                      disabled={busyAction !== ""}
                      className="border border-red-700 px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-red-700 hover:bg-red-50 disabled:opacity-50"
                    >
                      {busyAction === "cancel" ? "Cancelling..." : "Cancel Order"}
                    </button>
                  </div>
                </form>
              )}
            </section>

            {/* Right column: Shipping snapshot */}
            <aside className="space-y-4 border border-khushi-beige bg-khushi-white p-6">
              <h2 className="font-serif text-xl font-medium text-khushi-charcoal">
                Delivery Snapshot
              </h2>
              <div className="space-y-1 text-xs text-khushi-charcoal/80">
                <p className="font-semibold text-khushi-charcoal">
                  {order.shipping_snapshot?.recipient_name}
                </p>
                <p>{order.shipping_snapshot?.phone}</p>
                <p>{order.shipping_snapshot?.address_line1}</p>
                {order.shipping_snapshot?.address_line2 && (
                  <p>{order.shipping_snapshot.address_line2}</p>
                )}
                <p>
                  {order.shipping_snapshot?.city}
                  {order.shipping_snapshot?.state
                    ? `, ${order.shipping_snapshot.state}`
                    : ""}{" "}
                  {order.shipping_snapshot?.postal_code}
                </p>
                <p>{order.shipping_snapshot?.country}</p>
              </div>
              {order.cancellation_reason && (
                <div className="border-t border-khushi-beige pt-3 text-xs text-amber-900">
                  <p className="font-semibold uppercase tracking-wider">
                    Cancellation Note
                  </p>
                  <p className="mt-1">{order.cancellation_reason}</p>
                </div>
              )}
            </aside>
          </div>

          {/* Supplier Sub-orders & Insured Fulfilment Tracking */}
          <section className="space-y-4">
            <h2 className="font-serif text-2xl font-medium text-khushi-charcoal">
              Supplier Sub-Orders &amp; Fulfilment Tracking (
              {(order.supplier_orders || []).length})
            </h2>
            {(order.supplier_orders || []).map((so) => (
              <div
                key={so.id}
                className="space-y-3 border border-khushi-beige bg-khushi-white p-6"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="text-xs font-semibold uppercase tracking-[0.16em] text-khushi-gold">
                      {so.sub_order_number} · {so.supplier_display_name}
                    </p>
                    <p className="mt-0.5 text-xs text-khushi-charcoal/75">
                      Fulfilment Stage:{" "}
                      <strong>{formatLabel(so.fulfilment_status)}</strong>
                    </p>
                  </div>
                  <p className="font-serif text-lg font-medium text-khushi-charcoal">
                    {formatCurrencyAmount(so.gross_amount, so.currency)}
                  </p>
                </div>

                {(so.carrier_name || so.tracking_number || so.fulfilment_notes) && (
                  <div className="border border-khushi-beige bg-khushi-ivory/70 p-3 text-xs text-khushi-charcoal/85">
                    {so.carrier_name && (
                      <p>
                        <strong>Carrier:</strong> {so.carrier_name}
                      </p>
                    )}
                    {so.tracking_number && (
                      <p>
                        <strong>Tracking Number:</strong> {so.tracking_number}
                      </p>
                    )}
                    {so.fulfilment_notes && (
                      <p>
                        <strong>Fulfilment Notes:</strong> {so.fulfilment_notes}
                      </p>
                    )}
                  </div>
                )}

                <div className="space-y-2">
                  {(so.items || []).map((item) => (
                    <div
                      key={item.id}
                      className="flex flex-wrap items-center justify-between gap-2 border-t border-khushi-beige pt-2 text-xs"
                    >
                      <span>
                        <strong>{item.sku_snapshot}</strong> ·{" "}
                        {item.carat_snapshot} ct{" "}
                        {formatLabel(item.shape_snapshot)} · Qty {item.quantity}{" "}
                        ({formatLabel(item.source_type)})
                      </span>
                      <span className="font-medium">
                        {formatCurrencyAmount(item.line_total, so.currency)}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </section>
        </div>
      </main>
      <SiteFooter />
    </div>
  );
}
