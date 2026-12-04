"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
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

export default function AdminFinancePage() {
  const router = useRouter();
  const { user, initializing, isAuthenticated, authFetch } = useAuth();

  const [reconciliation, setReconciliation] = useState(null);
  const [commissions, setCommissions] = useState([]);
  const [commissionReport, setCommissionReport] = useState([]);
  const [ledgerTx, setLedgerTx] = useState([]);
  const [settlements, setSettlements] = useState([]);
  const [suppliers, setSuppliers] = useState([]);

  // Commission form
  const [commScope, setCommScope] = useState("platform_default");
  const [commSupplierId, setCommSupplierId] = useState("");
  const [commRate, setCommRate] = useState("0.0250");
  const [commNotes, setCommNotes] = useState("");

  // Settlement builder
  const [settleSupplierId, setSettleSupplierId] = useState("");
  const [supplierEarnings, setSupplierEarnings] = useState(null);
  const [selectedAllocs, setSelectedAllocs] = useState({});
  const [payoutRefMap, setPayoutRefMap] = useState({});
  const batchIdempKeyRef = useRef({ signature: "", key: makeKey("setbatch") });

  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState("");
  const [errorMessage, setErrorMessage] = useState("");
  const [successMessage, setSuccessMessage] = useState("");

  useEffect(() => {
    if (!initializing && !isAuthenticated) {
      router.push("/auth/login");
    }
  }, [initializing, isAuthenticated, router]);

  const loadFinanceHub = useCallback(async () => {
    if (!isAuthenticated || user?.role !== "admin") {
      setLoading(false);
      return;
    }
    setLoading(true);
    setErrorMessage("");
    try {
      const [recRes, comRes, repRes, txRes, setRes, supRes] = await Promise.all([
        authFetch("/admin/finance/reconciliation?currency=INR"),
        authFetch("/admin/finance/commissions"),
        authFetch("/admin/finance/commissions/report"),
        authFetch("/admin/finance/ledger/transactions?page=1&page_size=20"),
        authFetch("/admin/finance/settlements?page=1&page_size=25"),
        authFetch("/admin/suppliers?verification_status=approved&page=1&page_size=50"),
      ]);
      setReconciliation(recRes);
      setCommissions(Array.isArray(comRes) ? comRes : []);
      setCommissionReport(Array.isArray(repRes) ? repRes : []);
      setLedgerTx(txRes?.items || []);
      setSettlements(setRes?.items || []);
      const supItems = supRes?.items || [];
      setSuppliers(supItems);
      if (supItems.length > 0) {
        setSettleSupplierId((prev) => prev || supItems[0].id);
        setCommSupplierId((prev) => prev || supItems[0].id);
      }
    } catch (err) {
      setErrorMessage(err.message || "Unable to load financial governance data.");
    } finally {
      setLoading(false);
    }
  }, [authFetch, isAuthenticated, user?.role]);

  const loadSelectedSupplierEarnings = useCallback(
    async (spId) => {
      if (!spId || user?.role !== "admin") {
        setSupplierEarnings(null);
        return;
      }
      try {
        const res = await authFetch(
          `/admin/finance/suppliers/${encodeURIComponent(spId)}/earnings?currency=INR`
        );
        setSupplierEarnings(res);
      } catch {
        setSupplierEarnings(null);
      }
    },
    [authFetch, user?.role]
  );

  useEffect(() => {
    if (isAuthenticated) {
      loadFinanceHub();
    }
  }, [isAuthenticated, loadFinanceHub]);

  useEffect(() => {
    if (isAuthenticated && settleSupplierId) {
      loadSelectedSupplierEarnings(settleSupplierId);
    }
  }, [isAuthenticated, settleSupplierId, loadSelectedSupplierEarnings]);

  async function handleSaveCommission(event) {
    event.preventDefault();
    setBusyAction("commission");
    setErrorMessage("");
    setSuccessMessage("");
    try {
      await authFetch("/admin/finance/commissions", {
        method: "POST",
        body: {
          scope: commScope,
          supplier_profile_id:
            commScope === "supplier_override" ? commSupplierId || null : null,
          commission_rate: commRate.trim(),
          notes: commNotes.trim() || null,
        },
      });
      setCommNotes("");
      setSuccessMessage("Commission configuration rule activated.");
      await loadFinanceHub();
    } catch (err) {
      setErrorMessage(err.message || "Unable to update commission config.");
    } finally {
      setBusyAction("");
    }
  }

  async function handleCreateSettlementBatch() {
    if (!settleSupplierId || !supplierEarnings) return;
    const allocations = (supplierEarnings.eligible_orders || [])
      .filter((eo) => selectedAllocs[eo.supplier_order_id])
      .map((eo) => ({
        supplier_order_id: eo.supplier_order_id,
      }));

    if (allocations.length === 0) {
      setErrorMessage("Select at least one eligible delivered sub-order to settle.");
      return;
    }

    const allocSignature = `${settleSupplierId}:${allocations
      .map((a) => a.supplier_order_id)
      .sort()
      .join(",")}`;
    if (batchIdempKeyRef.current.signature !== allocSignature) {
      batchIdempKeyRef.current = {
        signature: allocSignature,
        key: makeKey("setbatch"),
      };
    }

    setBusyAction("create_batch");
    setErrorMessage("");
    setSuccessMessage("");
    try {
      const batch = await authFetch("/admin/finance/settlements", {
        method: "POST",
        headers: { "Idempotency-Key": batchIdempKeyRef.current.key },
        body: {
          supplier_profile_id: settleSupplierId,
          currency: "INR",
          allocations,
          payout_method: "manual_bank_transfer_stub",
        },
      });
      setSelectedAllocs({});
      batchIdempKeyRef.current = { signature: "", key: makeKey("setbatch") };
      setSuccessMessage(`Created settlement batch ${batch.batch_number}.`);
      await loadFinanceHub();
      await loadSelectedSupplierEarnings(settleSupplierId);
    } catch (err) {
      setErrorMessage(err.message || "Unable to create settlement batch.");
    } finally {
      setBusyAction("");
    }
  }

  async function handleSettlementAction(batchId, action) {
    setBusyAction(`${action}:${batchId}`);
    setErrorMessage("");
    setSuccessMessage("");
    try {
      if (action === "approve") {
        await authFetch(
          `/admin/finance/settlements/${encodeURIComponent(batchId)}/approve`,
          { method: "POST" }
        );
        setSuccessMessage("Settlement batch approved.");
      } else if (action === "process") {
        const ref = payoutRefMap[batchId]?.trim() || `UTR-${Date.now()}`;
        await authFetch(
          `/admin/finance/settlements/${encodeURIComponent(batchId)}/process`,
          {
            method: "POST",
            body: { payout_reference: ref, simulate_failure: false },
          }
        );
        setSuccessMessage(`Settlement payout settled (${ref}).`);
      } else if (action === "cancel") {
        await authFetch(
          `/admin/finance/settlements/${encodeURIComponent(batchId)}/cancel`,
          {
            method: "POST",
            body: { reason: "Cancelled by marketplace finance administrator." },
          }
        );
        setSuccessMessage("Settlement batch cancelled cleanly.");
      }
      await loadFinanceHub();
      if (settleSupplierId) await loadSelectedSupplierEarnings(settleSupplierId);
    } catch (err) {
      setErrorMessage(err.message || `Unable to ${action} settlement batch.`);
    } finally {
      setBusyAction("");
    }
  }

  function sanitizeCsvCell(val) {
    const raw = String(val ?? "");
    const safe = /^[=+\-@\t\r]/.test(raw) ? `'${raw}` : raw;
    return `"${safe.replaceAll('"', '""')}"`;
  }

  function handleExportCsv() {
    if (!reconciliation?.accounts?.length) return;
    const rows = [
      ["Account Code", "Account Name", "Type", "Total Debits", "Total Credits", "Net Balance"],
      ...reconciliation.accounts.map((a) => [
        a.code,
        a.name,
        a.account_type,
        a.total_debits,
        a.total_credits,
        a.net_balance,
      ]),
    ];
    const csv = rows.map((r) => r.map(sanitizeCsvCell).join(",")).join("\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `khushi-trial-balance-${reconciliation.currency}.csv`;
    link.click();
    URL.revokeObjectURL(url);
  }

  if (initializing || !isAuthenticated || (loading && !reconciliation && user?.role === "admin")) {
    return (
      <div className="flex min-h-screen flex-col bg-khushi-ivory">
        <SiteHeader />
        <main className="flex flex-1 items-center justify-center px-6 py-16 text-sm text-khushi-charcoal/70">
          Loading double-entry finance controls...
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
      <main className="mx-auto w-full max-w-7xl flex-1 px-5 py-10 sm:px-8">
        <div className="space-y-6">
          <section className="flex flex-col justify-between gap-4 border border-khushi-beige bg-khushi-white p-7 sm:flex-row sm:items-center">
            <div>
              <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                Stage 5.2.3 Financial Governance
              </p>
              <h1 className="mt-1 font-serif text-3xl font-medium text-khushi-charcoal">
                Double-Entry Ledger, Commissions &amp; Settlements
              </h1>
            </div>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={handleExportCsv}
                className="border border-khushi-gold px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-charcoal"
              >
                Export Trial Balance CSV
              </button>
              <Link
                href="/admin"
                className="border border-khushi-beige px-4 py-2 text-[11px] uppercase tracking-[0.16em]"
              >
                Admin Hub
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

          {successMessage && (
            <div className="border border-emerald-300 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">
              {successMessage}
            </div>
          )}

          {reconciliation && (
            <section className="space-y-4 border border-khushi-beige bg-khushi-white p-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="font-serif text-2xl font-medium text-khushi-charcoal">
                  Trial Balance &amp; Reconciliation ({reconciliation.currency})
                </h2>
                <span
                  className={`border px-3 py-1 text-[11px] uppercase tracking-wider ${
                    reconciliation.is_balanced
                      ? "border-emerald-400 bg-emerald-50 text-emerald-900"
                      : "border-red-400 bg-red-50 text-red-900"
                  }`}
                >
                  {reconciliation.is_balanced
                    ? "Trial Balance Verified (Debits = Credits)"
                    : "Imbalance Detected"}
                </span>
              </div>

              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4 text-xs">
                <div className="border border-khushi-beige p-3">
                  <p className="text-[10px] uppercase text-khushi-gold">
                    Ledger Debits / Credits
                  </p>
                  <p className="mt-1 font-semibold">
                    {formatCurrencyAmount(reconciliation.total_ledger_debits)} /{" "}
                    {formatCurrencyAmount(reconciliation.total_ledger_credits)}
                  </p>
                </div>
                <div className="border border-khushi-beige p-3">
                  <p className="text-[10px] uppercase text-khushi-gold">
                    Captured Orders / Refunds
                  </p>
                  <p className="mt-1 font-semibold">
                    {formatCurrencyAmount(reconciliation.total_captured_orders)} /{" "}
                    {formatCurrencyAmount(reconciliation.total_refunds_succeeded)}
                  </p>
                </div>
                <div className="border border-khushi-beige p-3">
                  <p className="text-[10px] uppercase text-khushi-gold">
                    Commission Recognized
                  </p>
                  <p className="mt-1 font-semibold">
                    {formatCurrencyAmount(reconciliation.total_commission_recognized)}
                  </p>
                </div>
                <div className="border border-khushi-beige p-3">
                  <p className="text-[10px] uppercase text-khushi-gold">
                    Payable Remaining / Settled
                  </p>
                  <p className="mt-1 font-semibold">
                    {formatCurrencyAmount(
                      reconciliation.total_supplier_payable_remaining
                    )}{" "}
                    / {formatCurrencyAmount(reconciliation.total_settled_payouts)}
                  </p>
                </div>
              </div>
            </section>
          )}

          {/* Commission Management & Report */}
          <div className="grid gap-6 lg:grid-cols-2">
            <section className="space-y-4 border border-khushi-beige bg-khushi-white p-6">
              <h2 className="font-serif text-xl font-medium text-khushi-charcoal">
                Commission Rules
              </h2>
              <form onSubmit={handleSaveCommission} className="space-y-3 text-xs">
                <div className="grid gap-3 sm:grid-cols-2">
                  <select
                    value={commScope}
                    onChange={(e) => setCommScope(e.target.value)}
                    className="border border-khushi-beige bg-khushi-ivory/40 px-3 py-2"
                  >
                    <option value="platform_default">Global Default Commission</option>
                    <option value="supplier_override">Supplier Override</option>
                  </select>
                  <input
                    value={commRate}
                    onChange={(e) => setCommRate(e.target.value)}
                    placeholder="Decimal fraction e.g. 0.0250"
                    className="border border-khushi-beige bg-khushi-ivory/40 px-3 py-2"
                  />
                </div>
                {commScope === "supplier_override" && (
                  <select
                    value={commSupplierId}
                    onChange={(e) => setCommSupplierId(e.target.value)}
                    className="w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2"
                  >
                    {suppliers.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.display_name}
                      </option>
                    ))}
                  </select>
                )}
                <div className="flex flex-col gap-2 sm:flex-row">
                  <input
                    value={commNotes}
                    onChange={(e) => setCommNotes(e.target.value)}
                    placeholder="Governance notes..."
                    className="min-w-0 flex-1 border border-khushi-beige bg-khushi-ivory/40 px-3 py-2"
                  />
                  <button
                    type="submit"
                    disabled={busyAction === "commission"}
                    className="border border-khushi-charcoal bg-khushi-charcoal px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-ivory"
                  >
                    Save Rule
                  </button>
                </div>
              </form>

              <div className="space-y-1.5 border-t border-khushi-beige pt-3 text-xs">
                {commissions.slice(0, 6).map((c) => (
                  <div
                    key={c.id}
                    className="flex items-center justify-between border-b border-khushi-beige/50 py-1.5"
                  >
                    <span>
                      {formatLabel(c.scope)}
                      {c.supplier_display_name ? ` · ${c.supplier_display_name}` : ""}
                    </span>
                    <span className="font-semibold">
                      {(Number(c.commission_rate) * 100).toFixed(2)}%{" "}
                      {c.is_active ? "(Active)" : ""}
                    </span>
                  </div>
                ))}
              </div>
            </section>

            {/* Settlement Batch Builder */}
            <section className="space-y-4 border border-khushi-beige bg-khushi-white p-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="font-serif text-xl font-medium text-khushi-charcoal">
                  Create Supplier Settlement Batch
                </h2>
                <select
                  aria-label="Supplier for settlement"
                  value={settleSupplierId}
                  onChange={(e) => {
                    setSettleSupplierId(e.target.value);
                    setSelectedAllocs({});
                  }}
                  className="border border-khushi-beige bg-khushi-ivory px-3 py-1.5 text-xs"
                >
                  {suppliers.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.display_name}
                    </option>
                  ))}
                </select>
              </div>

              {supplierEarnings ? (
                <div className="space-y-3 text-xs">
                  <p className="text-khushi-charcoal/80">
                    Available Payable:{" "}
                    <strong>
                      {formatCurrencyAmount(supplierEarnings.available_payable_balance)}
                    </strong>{" "}
                    · Eligible Delivered:{" "}
                    <strong>
                      {formatCurrencyAmount(
                        supplierEarnings.eligible_for_settlement_amount
                      )}
                    </strong>
                  </p>
                  {(supplierEarnings.eligible_orders || []).length === 0 ? (
                    <p className="text-khushi-charcoal/70">
                      No delivered sub-orders available for settlement.
                    </p>
                  ) : (
                    <>
                      <div className="max-h-40 space-y-1.5 overflow-y-auto border border-khushi-beige p-3">
                        {supplierEarnings.eligible_orders.map((eo) => (
                          <label
                            key={eo.supplier_order_id}
                            className="flex items-center justify-between gap-2"
                          >
                            <span className="flex items-center gap-2">
                              <input
                                type="checkbox"
                                checked={Boolean(selectedAllocs[eo.supplier_order_id])}
                                onChange={(e) =>
                                  setSelectedAllocs((p) => ({
                                    ...p,
                                    [eo.supplier_order_id]: e.target.checked,
                                  }))
                                }
                              />
                              {eo.sub_order_number}
                            </span>
                            <span className="font-semibold">
                              {formatCurrencyAmount(eo.eligible_remaining)}
                            </span>
                          </label>
                        ))}
                      </div>
                      <button
                        type="button"
                        disabled={busyAction === "create_batch"}
                        onClick={handleCreateSettlementBatch}
                        className="border border-khushi-charcoal bg-khushi-charcoal px-4 py-2 text-[11px] uppercase tracking-[0.16em] text-khushi-ivory"
                      >
                        Create Settlement Batch
                      </button>
                    </>
                  )}
                </div>
              ) : (
                <p className="text-xs text-khushi-charcoal/70">
                  Approve a supplier profile to build settlement batches.
                </p>
              )}
            </section>
          </div>

          {/* Settlement Batches Lifecycle */}
          <section className="space-y-3 border border-khushi-beige bg-khushi-white p-6">
            <h2 className="font-serif text-xl font-medium text-khushi-charcoal">
              Settlement Batches ({settlements.length})
            </h2>
            {settlements.length === 0 ? (
              <p className="text-xs text-khushi-charcoal/70">
                No settlement batches recorded yet.
              </p>
            ) : (
              <div className="space-y-3">
                {settlements.map((b) => (
                  <div
                    key={b.id}
                    className="flex flex-col justify-between gap-3 border border-khushi-beige bg-khushi-ivory/50 p-4 text-xs sm:flex-row sm:items-center"
                  >
                    <div>
                      <p className="font-semibold text-khushi-charcoal">
                        {b.batch_number} · {b.supplier_display_name || "Supplier"} ·{" "}
                        {formatLabel(b.status)}
                      </p>
                      <p className="mt-0.5 text-[11px] text-khushi-charcoal/75">
                        Net:{" "}
                        <strong>{formatCurrencyAmount(b.total_net_amount, b.currency)}</strong>{" "}
                        · Ref: {b.payout_reference || "Pending"}
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      {(b.status === "pending_approval" || b.status === "failed") && (
                        <button
                          type="button"
                          disabled={busyAction !== ""}
                          onClick={() => handleSettlementAction(b.id, "approve")}
                          className="border border-khushi-charcoal bg-khushi-charcoal px-3 py-1.5 text-[10px] uppercase tracking-wider text-white"
                        >
                          Approve
                        </button>
                      )}
                      {b.status === "approved" && (
                        <>
                          <input
                            placeholder="Bank / UTR Ref"
                            value={payoutRefMap[b.id] || ""}
                            onChange={(e) =>
                              setPayoutRefMap((p) => ({
                                ...p,
                                [b.id]: e.target.value,
                              }))
                            }
                            className="border border-khushi-beige bg-white px-2.5 py-1 text-[11px]"
                          />
                          <button
                            type="button"
                            disabled={busyAction !== ""}
                            onClick={() => handleSettlementAction(b.id, "process")}
                            className="border border-emerald-700 bg-emerald-700 px-3 py-1.5 text-[10px] uppercase tracking-wider text-white"
                          >
                            Process Payout
                          </button>
                        </>
                      )}
                      {["pending_approval", "approved", "failed"].includes(b.status) && (
                        <button
                          type="button"
                          disabled={busyAction !== ""}
                          onClick={() => handleSettlementAction(b.id, "cancel")}
                          className="border border-red-700 px-3 py-1.5 text-[10px] uppercase tracking-wider text-red-700"
                        >
                          Cancel
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* Commission Report & Ledger Transactions */}
          <div className="grid gap-6 lg:grid-cols-2">
            <section className="space-y-3 border border-khushi-beige bg-khushi-white p-6">
              <h2 className="font-serif text-xl font-medium text-khushi-charcoal">
                Supplier Commission Report ({commissionReport.length})
              </h2>
              <div className="space-y-2 text-xs">
                {commissionReport.map((row) => (
                  <div
                    key={row.supplier_order_id}
                    className="flex flex-wrap items-center justify-between gap-2 border-b border-khushi-beige/60 py-2"
                  >
                    <span>
                      <strong>{row.supplier_display_name}</strong> ·{" "}
                      {row.sub_order_number} (
                      {(Number(row.commission_rate) * 100).toFixed(2)}%)
                    </span>
                    <span>
                      Gross {formatCurrencyAmount(row.gross_amount, row.currency)} ·
                      Comm{" "}
                      {formatCurrencyAmount(row.commission_amount, row.currency)}
                    </span>
                  </div>
                ))}
              </div>
            </section>

            <section className="space-y-3 border border-khushi-beige bg-khushi-white p-6">
              <h2 className="font-serif text-xl font-medium text-khushi-charcoal">
                Recent Immutable Ledger Postings ({ledgerTx.length})
              </h2>
              <div className="space-y-2 text-xs">
                {ledgerTx.map((tx) => (
                  <div
                    key={tx.id}
                    className="border border-khushi-beige bg-khushi-ivory/40 p-3"
                  >
                    <p className="font-semibold text-khushi-charcoal">
                      {formatLabel(tx.transaction_type)} ·{" "}
                      {new Date(tx.posted_at).toLocaleString()}
                    </p>
                    <p className="mt-0.5 text-[11px] text-khushi-charcoal/75">
                      {tx.description}
                    </p>
                  </div>
                ))}
              </div>
            </section>
          </div>
        </div>
      </main>
      <SiteFooter />
    </div>
  );
}
