"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { useAuth } from "@/context/AuthContext";
import { formatCurrencyAmount, formatLabel } from "@/lib/formatters";

const FULFILMENT_FILTERS = [
  { value: "", label: "All Sub-Orders" },
  { value: "pending_payment", label: "Pending Payment" },
  { value: "awaiting_confirmation", label: "Awaiting Confirmation" },
  { value: "confirmed", label: "Confirmed" },
  { value: "packed", label: "Packed" },
  { value: "shipped", label: "Shipped" },
  { value: "delivered", label: "Delivered" },
  { value: "completed", label: "Completed" },
  { value: "cancelled", label: "Cancelled" },
];

const NEXT_STAGE_MAP = {
  awaiting_confirmation: "confirmed",
  confirmed: "packed",
  packed: "shipped",
  shipped: "delivered",
  delivered: "completed",
};

function SupplierOrdersWorkspace() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const requestedBizId = searchParams.get("businessId") || "";
  const { user, initializing, isAuthenticated, authFetch } = useAuth();

  const [businesses, setBusinesses] = useState([]);
  const [selectedBizId, setSelectedBizId] = useState(requestedBizId);
  const [statusFilter, setStatusFilter] = useState("");
  const [page, setPage] = useState(1);
  const [listData, setListData] = useState({
    items: [],
    total: 0,
    total_pages: 1,
  });
  const [loading, setLoading] = useState(true);
  const [busyOrderId, setBusyOrderId] = useState("");
  const [trackingForms, setTrackingForms] = useState({});
  const [errorMessage, setErrorMessage] = useState("");
  const [successMessage, setSuccessMessage] = useState("");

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
      setErrorMessage(err.message || "Failed to load supplier businesses.");
      setLoading(false);
    }
  }, [authFetch, isAuthenticated]);

  const loadOrders = useCallback(async () => {
    if (!isAuthenticated || !selectedBizId) return;
    setLoading(true);
    setErrorMessage("");
    try {
      const params = new URLSearchParams();
      if (statusFilter) params.set("status", statusFilter);
      params.set("page", String(page));
      params.set("page_size", "20");
      const data = await authFetch(
        `/suppliers/businesses/${encodeURIComponent(
          selectedBizId
        )}/orders?${params.toString()}`
      );
      setListData({
        items: data.items || [],
        total: data.total ?? 0,
        total_pages: Math.max(1, data.total_pages ?? 1),
      });
    } catch (err) {
      setErrorMessage(err.message || "Unable to load supplier sub-orders.");
    } finally {
      setLoading(false);
    }
  }, [authFetch, isAuthenticated, page, selectedBizId, statusFilter]);

  useEffect(() => {
    if (isAuthenticated) {
      loadBusinesses();
    }
  }, [isAuthenticated, loadBusinesses]);

  useEffect(() => {
    if (isAuthenticated && selectedBizId) {
      loadOrders();
    }
  }, [isAuthenticated, selectedBizId, loadOrders]);

  async function handleAdvance(subOrder, targetStatus) {
    setBusyOrderId(subOrder.id);
    setErrorMessage("");
    setSuccessMessage("");
    const form = trackingForms[subOrder.id] || {};
    try {
      await authFetch(
        `/suppliers/businesses/${encodeURIComponent(
          selectedBizId
        )}/orders/${encodeURIComponent(subOrder.id)}/fulfilment`,
        {
          method: "POST",
          body: {
            target_status: targetStatus,
            carrier_name: form.carrier_name?.trim() || null,
            tracking_number: form.tracking_number?.trim() || null,
            fulfilment_notes: form.fulfilment_notes?.trim() || null,
          },
        }
      );
      setSuccessMessage(
        `Sub-order ${subOrder.sub_order_number} advanced to ${formatLabel(
          targetStatus
        )}.`
      );
      await loadOrders();
    } catch (err) {
      setErrorMessage(err.message || "Unable to advance fulfilment status.");
    } finally {
      setBusyOrderId("");
    }
  }

  if (initializing || (loading && businesses.length === 0)) {
    return (
      <main className="mx-auto max-w-6xl flex-1 px-6 py-16 text-sm text-khushi-charcoal/70">
        Loading supplier orders...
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
              Supplier Fulfilment Desk
            </p>
            <h1 className="mt-1 font-serif text-3xl font-medium text-khushi-charcoal">
              Orders &amp; Insured Logistics
            </h1>
            <p className="mt-1 text-xs text-khushi-charcoal/75">
              Confirm captured orders, record armored carrier dispatch details,
              and advance sub-orders through delivery completion.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            {businesses.length > 1 && (
              <select
                aria-label="Supplier business"
                value={selectedBizId}
                onChange={(e) => {
                  setSelectedBizId(e.target.value);
                  setPage(1);
                }}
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
              href={`/supplier?businessId=${selectedBizId}`}
              className="border border-khushi-beige px-4 py-2 text-xs uppercase tracking-[0.16em] text-khushi-charcoal"
            >
              KYC Profile
            </Link>
            <Link
              href={`/supplier/settlements?businessId=${selectedBizId}`}
              className="border border-khushi-gold px-4 py-2 text-xs uppercase tracking-[0.16em] text-khushi-charcoal"
            >
              Earnings &amp; Settlements
            </Link>
          </div>
        </section>

        <section className="flex flex-wrap gap-2 border border-khushi-beige bg-khushi-white p-4">
          {FULFILMENT_FILTERS.map((opt) => (
            <button
              key={opt.value || "all"}
              type="button"
              onClick={() => {
                setStatusFilter(opt.value);
                setPage(1);
              }}
              className={`px-3 py-1.5 text-[11px] uppercase tracking-[0.14em] ${
                statusFilter === opt.value
                  ? "bg-khushi-charcoal text-white"
                  : "border border-khushi-beige bg-khushi-ivory text-khushi-charcoal"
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

        {successMessage && (
          <div className="border border-emerald-300 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">
            {successMessage}
          </div>
        )}

        {loading ? (
          <div className="border border-khushi-beige bg-khushi-white p-10 text-center text-sm text-khushi-charcoal/70">
            Loading supplier sub-orders...
          </div>
        ) : listData.items.length === 0 ? (
          <div className="border border-khushi-beige bg-khushi-white p-10 text-center text-sm text-khushi-charcoal/70">
            No sub-orders found for this filter.
          </div>
        ) : (
          <div className="space-y-4">
            {listData.items.map((so) => {
              const nextStage = NEXT_STAGE_MAP[so.fulfilment_status] || null;
              const canAdvance =
                Boolean(nextStage) && so.payment_status === "captured";
              const formState = trackingForms[so.id] || {
                carrier_name: so.carrier_name || "",
                tracking_number: so.tracking_number || "",
                fulfilment_notes: so.fulfilment_notes || "",
              };

              return (
                <article
                  key={so.id}
                  className="space-y-4 border border-khushi-beige bg-khushi-white p-6"
                >
                  <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-start">
                    <div>
                      <p className="text-xs font-semibold uppercase tracking-[0.16em] text-khushi-gold">
                        {so.sub_order_number} · Parent Order {so.order_number}
                      </p>
                      <h2 className="mt-1 font-serif text-2xl font-medium text-khushi-charcoal">
                        {formatCurrencyAmount(so.gross_amount, so.currency)}
                      </h2>
                      <p className="mt-1 text-xs text-khushi-charcoal/75">
                        Fulfilment: <strong>{formatLabel(so.fulfilment_status)}</strong>{" "}
                        · Payment:{" "}
                        <strong>{formatLabel(so.payment_status)}</strong> · Net
                        Payout:{" "}
                        <strong>
                          {formatCurrencyAmount(so.supplier_net_amount, so.currency)}
                        </strong>{" "}
                        (Commission:{" "}
                        {formatCurrencyAmount(so.commission_amount, so.currency)})
                      </p>
                    </div>
                  </div>

                  <div className="grid gap-4 border-t border-khushi-beige pt-3 text-xs sm:grid-cols-2">
                    <div>
                      <p className="font-semibold uppercase tracking-wider text-khushi-charcoal/70">
                        Line Items ({(so.items || []).length})
                      </p>
                      <ul className="mt-1 space-y-1">
                        {(so.items || []).map((item) => (
                          <li key={item.id}>
                            {item.sku_snapshot} · {item.carat_snapshot} ct{" "}
                            {formatLabel(item.shape_snapshot)} · Qty{" "}
                            {item.quantity} ·{" "}
                            {formatCurrencyAmount(item.line_total, so.currency)}
                          </li>
                        ))}
                      </ul>
                    </div>

                    <div>
                      <p className="font-semibold uppercase tracking-wider text-khushi-charcoal/70">
                        Ship-To Snapshot
                      </p>
                      <p className="mt-1">
                        {so.shipping_snapshot?.recipient_name} ·{" "}
                        {so.shipping_snapshot?.phone}
                      </p>
                      <p>
                        {so.shipping_snapshot?.address_line1},{" "}
                        {so.shipping_snapshot?.city}{" "}
                        {so.shipping_snapshot?.postal_code}
                      </p>
                      {(so.carrier_name || so.tracking_number) && (
                        <p className="mt-1 text-khushi-gold">
                          Tracking: {so.carrier_name || "Carrier"} ·{" "}
                          {so.tracking_number}
                        </p>
                      )}
                    </div>
                  </div>

                  {nextStage && (
                    <div className="space-y-3 border-t border-khushi-beige pt-4 text-xs">
                      {nextStage === "shipped" && (
                        <div className="grid gap-3 sm:grid-cols-2">
                          <input
                            placeholder="Armored Carrier (e.g. Malca-Amit / Brinks) *"
                            value={formState.carrier_name}
                            onChange={(e) =>
                              setTrackingForms((p) => ({
                                ...p,
                                [so.id]: { ...formState, carrier_name: e.target.value },
                              }))
                            }
                            className="border border-khushi-beige bg-khushi-ivory/40 px-3 py-2"
                          />
                          <input
                            placeholder="Tracking Number *"
                            value={formState.tracking_number}
                            onChange={(e) =>
                              setTrackingForms((p) => ({
                                ...p,
                                [so.id]: {
                                  ...formState,
                                  tracking_number: e.target.value,
                                },
                              }))
                            }
                            className="border border-khushi-beige bg-khushi-ivory/40 px-3 py-2"
                          />
                        </div>
                      )}
                      <div className="flex flex-col gap-2 sm:flex-row">
                        <input
                          placeholder="Optional fulfilment notes..."
                          value={formState.fulfilment_notes}
                          onChange={(e) =>
                            setTrackingForms((p) => ({
                              ...p,
                              [so.id]: {
                                ...formState,
                                fulfilment_notes: e.target.value,
                              },
                            }))
                          }
                          className="flex-1 border border-khushi-beige bg-khushi-ivory/40 px-3 py-2"
                        />
                        <button
                          type="button"
                          disabled={!canAdvance || busyOrderId === so.id}
                          onClick={() => handleAdvance(so, nextStage)}
                          className="border border-khushi-charcoal bg-khushi-charcoal px-5 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-ivory disabled:opacity-40"
                        >
                          {busyOrderId === so.id
                            ? "Updating..."
                            : !canAdvance
                              ? "Awaiting Payment Capture"
                              : `Mark ${formatLabel(nextStage)}`}
                        </button>
                      </div>
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </div>
    </main>
  );
}

export default function SupplierOrdersPage() {
  return (
    <div className="flex min-h-screen flex-col bg-khushi-ivory">
      <SiteHeader />
      <Suspense
        fallback={
          <main className="flex flex-1 items-center justify-center px-6 py-16 text-sm text-khushi-charcoal/70">
            Loading supplier orders...
          </main>
        }
      >
        <SupplierOrdersWorkspace />
      </Suspense>
      <SiteFooter />
    </div>
  );
}
