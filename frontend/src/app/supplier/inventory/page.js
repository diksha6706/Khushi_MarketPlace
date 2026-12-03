"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { useAuth } from "@/context/AuthContext";
import {
  getListingStatusLabel,
  getListingStatusStyle,
  LISTING_STATUS_OPTIONS,
} from "@/lib/diamondConstants";
import { formatCurrencyAmount, formatLabel } from "@/lib/formatters";

function SupplierInventoryWorkspace() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const requestedBizId = searchParams.get("businessId");

  const { user, initializing, isAuthenticated, authFetch } = useAuth();

  const [supplierBusinesses, setSupplierBusinesses] = useState([]);
  const [selectedBizId, setSelectedBizId] = useState(requestedBizId || "");
  const [supplierProfile, setSupplierProfile] = useState(null);
  const [verificationError, setVerificationError] = useState("");

  const [originFilter, setOriginFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [page, setPage] = useState(1);

  const [inventory, setInventory] = useState({
    items: [],
    total: 0,
    total_pages: 1,
  });
  const [loading, setLoading] = useState(true);
  const [loadingItems, setLoadingItems] = useState(false);
  const [busyId, setBusyId] = useState(null);
  const [errorMessage, setErrorMessage] = useState("");
  const [successMessage, setSuccessMessage] = useState("");

  useEffect(() => {
    if (!initializing && !isAuthenticated) {
      router.push("/auth/login");
    }
  }, [initializing, isAuthenticated, router]);

  const loadBusinesses = useCallback(async () => {
    setLoading(true);
    setErrorMessage("");
    try {
      const list = await authFetch("/businesses");
      const suppliersOnly = list.filter((b) => b.account_type === "supplier");
      setSupplierBusinesses(suppliersOnly);
      if (suppliersOnly.length > 0) {
        const match =
          suppliersOnly.find((b) => b.id === requestedBizId) ||
          suppliersOnly.find((b) => b.id === selectedBizId) ||
          suppliersOnly[0];
        setSelectedBizId(match.id);
      }
    } catch (err) {
      setErrorMessage(err.message || "Unable to load supplier accounts.");
    } finally {
      setLoading(false);
    }
  }, [authFetch, requestedBizId, selectedBizId]);

  useEffect(() => {
    if (isAuthenticated) {
      loadBusinesses();
    }
  }, [isAuthenticated, loadBusinesses]);

  const selectedBiz =
    supplierBusinesses.find((b) => b.id === selectedBizId) || null;

  const loadSupplierAndInventory = useCallback(async () => {
    if (!selectedBiz) return;
    setLoadingItems(true);
    setErrorMessage("");
    setVerificationError("");

    try {
      const detail = await authFetch(
        `/suppliers/businesses/${selectedBiz.id}/profile`
      );
      setSupplierProfile(detail.supplier);

      if (detail.supplier.verification_status !== "approved") {
        setVerificationError(
          `Supplier verification must be approved before managing diamond inventory (current status: ${detail.supplier.verification_status}).`
        );
        setInventory({ items: [], total: 0, total_pages: 1 });
        return;
      }

      const qs = new URLSearchParams();
      if (statusFilter) qs.set("listing_status", statusFilter);
      if (originFilter) qs.set("origin_type", originFilter);
      if (appliedQuery.trim()) qs.set("q", appliedQuery.trim());
      qs.set("page", String(page));
      qs.set("page_size", "12");

      const data = await authFetch(
        `/suppliers/businesses/${selectedBiz.id}/diamonds?${qs.toString()}`
      );
      setInventory({
        items: data.items || [],
        total: data.total ?? 0,
        total_pages: data.total_pages ?? 1,
      });
    } catch (err) {
      if (err.status === 404) {
        setSupplierProfile(null);
        setVerificationError(
          "Supplier verification profile has not been created yet. Complete verification before listing diamonds."
        );
      } else if (err.status === 403) {
        setVerificationError(
          err.message || "Supplier verification approval is required."
        );
      } else {
        setErrorMessage(err.message || "Unable to load diamond inventory.");
      }
      setInventory({ items: [], total: 0, total_pages: 1 });
    } finally {
      setLoadingItems(false);
    }
  }, [authFetch, selectedBiz, statusFilter, originFilter, appliedQuery, page]);

  useEffect(() => {
    if (isAuthenticated && selectedBiz) {
      loadSupplierAndInventory();
    }
  }, [isAuthenticated, selectedBiz, loadSupplierAndInventory]);

  const canManage =
    selectedBiz?.my_role === "owner" || selectedBiz?.my_role === "manager";
  const isApproved = supplierProfile?.verification_status === "approved";

  async function handleQuickSubmit(diamondId) {
    if (!selectedBiz) return;
    setBusyId(diamondId);
    setErrorMessage("");
    setSuccessMessage("");
    try {
      await authFetch(
        `/suppliers/businesses/${selectedBiz.id}/diamonds/${diamondId}/submit`,
        { method: "POST" }
      );
      setSuccessMessage("Diamond listing submitted for admin moderation.");
      await loadSupplierAndInventory();
    } catch (err) {
      setErrorMessage(err.message || "Unable to submit diamond listing.");
    } finally {
      setBusyId(null);
    }
  }

  async function handleToggleAvailability(diamond) {
    if (!selectedBiz) return;
    setBusyId(diamond.id);
    setErrorMessage("");
    setSuccessMessage("");
    try {
      const nextState = !diamond.is_available;
      await authFetch(
        `/suppliers/businesses/${selectedBiz.id}/diamonds/${diamond.id}/availability`,
        {
          method: "POST",
          body: { is_available: nextState },
        }
      );
      setSuccessMessage(
        nextState
          ? `Restored "${diamond.title}" to Published.`
          : `Marked "${diamond.title}" as Unavailable.`
      );
      await loadSupplierAndInventory();
    } catch (err) {
      setErrorMessage(err.message || "Unable to update availability.");
    } finally {
      setBusyId(null);
    }
  }

  if (initializing || loading) {
    return (
      <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-khushi-charcoal/70">
        Loading supplier diamond inventory...
      </div>
    );
  }

  if (
    isAuthenticated &&
    user?.role !== "supplier" &&
    supplierBusinesses.length === 0
  ) {
    return (
      <div className="mx-auto max-w-3xl border border-khushi-beige bg-khushi-white p-10 text-center">
        <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
          Supplier Access Only
        </p>
        <h1 className="mt-2 font-serif text-3xl text-khushi-charcoal">
          Supplier Account Required
        </h1>
        <p className="mt-3 text-sm text-khushi-charcoal/75">
          Supplier diamond inventory management is restricted to verified
          supplier businesses.
        </p>
        <Link
          href="/account"
          className="mt-6 inline-block border border-khushi-charcoal bg-khushi-charcoal px-6 py-3 text-xs uppercase tracking-[0.18em] text-khushi-ivory"
        >
          Return to Account
        </Link>
      </div>
    );
  }

  if (supplierBusinesses.length === 0) {
    return (
      <div className="mx-auto max-w-3xl border border-khushi-beige bg-khushi-white p-10 text-center">
        <h1 className="font-serif text-3xl text-khushi-charcoal">
          No Supplier Business Found
        </h1>
        <p className="mt-3 text-sm text-khushi-charcoal/75">
          Create a supplier business account from your Account Overview and
          complete verification before adding diamonds.
        </p>
        <Link
          href="/account"
          className="mt-6 inline-block border border-khushi-charcoal bg-khushi-charcoal px-6 py-3 text-xs uppercase tracking-[0.18em] text-khushi-ivory"
        >
          Go to Account Overview
        </Link>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <section className="flex flex-col justify-between gap-4 border border-khushi-beige bg-khushi-white p-8 sm:flex-row sm:items-center">
        <div>
          <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
            Supplier Inventory Vault
          </p>
          <h1 className="mt-1 font-serif text-3xl font-medium text-khushi-charcoal">
            Diamond Inventory Management
          </h1>
          <p className="mt-1 text-xs uppercase tracking-wider text-khushi-charcoal/70">
            {selectedBiz?.legal_name} · Role: {selectedBiz?.my_role} ·{" "}
            {inventory.total} listing{inventory.total === 1 ? "" : "s"}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          {supplierBusinesses.length > 1 && (
            <select
              aria-label="Select supplier business"
              value={selectedBizId}
              onChange={(e) => {
                setSelectedBizId(e.target.value);
                setPage(1);
              }}
              className="border border-khushi-beige bg-khushi-ivory px-3 py-2 text-sm"
            >
              {supplierBusinesses.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.legal_name}
                </option>
              ))}
            </select>
          )}
          <Link
            href={`/supplier?businessId=${selectedBiz?.id}`}
            className="border border-khushi-beige px-4 py-2.5 text-xs uppercase tracking-[0.16em] text-khushi-charcoal transition hover:border-khushi-gold"
          >
            Verification Status
          </Link>
          {isApproved && canManage && (
            <Link
              href={`/supplier/inventory/new?businessId=${selectedBiz?.id}`}
              className="border border-khushi-charcoal bg-khushi-charcoal px-5 py-2.5 text-xs uppercase tracking-[0.18em] text-khushi-ivory transition hover:bg-khushi-charcoal/90"
            >
              Add Diamond Listing
            </Link>
          )}
        </div>
      </section>

      {verificationError && (
        <div
          role="alert"
          className="border border-amber-300 bg-amber-50 p-6 text-sm text-amber-950"
        >
          <p className="font-serif text-xl text-khushi-charcoal">
            Supplier Verification Required
          </p>
          <p className="mt-1">{verificationError}</p>
          <Link
            href={`/supplier?businessId=${selectedBiz?.id}`}
            className="mt-4 inline-block border border-khushi-charcoal bg-khushi-charcoal px-5 py-2 text-xs uppercase tracking-[0.16em] text-khushi-ivory"
          >
            Open Supplier Verification Portal
          </Link>
        </div>
      )}

      {errorMessage && (
        <div
          role="alert"
          className="border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-900"
        >
          {errorMessage}
        </div>
      )}

      {successMessage && (
        <div className="border border-khushi-gold/60 bg-khushi-white px-4 py-3 text-sm text-khushi-charcoal">
          {successMessage}
        </div>
      )}

      {isApproved && (
        <>
          <section className="space-y-4 border border-khushi-beige bg-khushi-white p-6">
            <div className="flex flex-col justify-between gap-4 lg:flex-row lg:items-center">
              <div className="flex flex-wrap gap-2">
                {[
                  { value: "", label: "All Categories" },
                  { value: "natural", label: "Natural" },
                  { value: "lab_grown", label: "Lab-Grown" },
                ].map((tab) => (
                  <button
                    key={tab.label}
                    type="button"
                    onClick={() => {
                      setOriginFilter(tab.value);
                      setPage(1);
                    }}
                    className={`border px-3.5 py-1.5 text-xs uppercase tracking-[0.14em] transition ${
                      originFilter === tab.value
                        ? "border-khushi-charcoal bg-khushi-charcoal text-khushi-ivory"
                        : "border-khushi-beige bg-khushi-white text-khushi-charcoal hover:border-khushi-gold"
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>

              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  setAppliedQuery(searchQuery);
                  setPage(1);
                }}
                className="flex gap-2"
              >
                <input
                  aria-label="Search SKU or title"
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search SKU or title..."
                  className="border border-khushi-beige bg-khushi-ivory/40 px-3 py-1.5 text-sm text-khushi-charcoal focus:border-khushi-gold focus:outline-none"
                />
                <button
                  type="submit"
                  className="border border-khushi-gold px-4 py-1.5 text-xs uppercase tracking-[0.14em] text-khushi-charcoal hover:bg-khushi-ivory"
                >
                  Search
                </button>
              </form>
            </div>

            <div className="flex flex-wrap gap-2 border-t border-khushi-beige pt-4">
              {LISTING_STATUS_OPTIONS.map((opt) => (
                <button
                  key={opt.label}
                  type="button"
                  onClick={() => {
                    setStatusFilter(opt.value);
                    setPage(1);
                  }}
                  className={`border px-3 py-1 text-[11px] uppercase tracking-[0.14em] transition ${
                    statusFilter === opt.value
                      ? "border-khushi-gold bg-khushi-ivory text-khushi-charcoal"
                      : "border-khushi-beige bg-khushi-white text-khushi-charcoal/75 hover:border-khushi-gold"
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </section>

          {loadingItems ? (
            <div className="border border-khushi-beige bg-khushi-white p-10 text-center text-sm text-khushi-charcoal/70">
              Loading diamond inventory...
            </div>
          ) : inventory.items.length === 0 ? (
            <div className="border border-khushi-beige bg-khushi-white p-10 text-center">
              <h2 className="font-serif text-2xl text-khushi-charcoal">
                No Diamond Listings Found
              </h2>
              <p className="mt-2 text-sm text-khushi-charcoal/70">
                {originFilter || statusFilter || appliedQuery
                  ? "No listings match your selected category, status, or search filter."
                  : "Create your first draft diamond listing, attach a certificate and photography, and submit for moderation."}
              </p>
            </div>
          ) : (
            <div className="space-y-4">
              {inventory.items.map((stone) => {
                const isEditable =
                  stone.listing_status === "draft" ||
                  stone.listing_status === "rejected";
                const canToggle =
                  stone.listing_status === "published" ||
                  stone.listing_status === "unavailable";

                return (
                  <article
                    key={stone.id}
                    className="border border-khushi-beige bg-khushi-white p-6"
                  >
                    <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-start">
                      <div>
                        <div className="flex flex-wrap items-center gap-2.5">
                          <span
                            className={`inline-block border px-2.5 py-0.5 text-[11px] uppercase tracking-[0.14em] ${getListingStatusStyle(
                              stone.listing_status
                            )}`}
                          >
                            {getListingStatusLabel(stone.listing_status)}
                          </span>
                          <span className="border border-khushi-beige px-2 py-0.5 text-[11px] uppercase tracking-[0.14em] text-khushi-gold">
                            {stone.origin_type === "lab_grown"
                              ? "Lab-Grown"
                              : "Natural"}
                          </span>
                          <span className="text-xs uppercase tracking-wider text-khushi-charcoal/65">
                            SKU: {stone.sku}
                          </span>
                        </div>

                        <h2 className="mt-2 font-serif text-2xl font-medium text-khushi-charcoal">
                          {stone.title}
                        </h2>
                        <p className="mt-1 text-xs uppercase tracking-wider text-khushi-charcoal/75">
                          {stone.carat} ct · {formatLabel(stone.shape)} ·{" "}
                          {stone.color} · {stone.clarity} · Polish{" "}
                          {formatLabel(stone.polish)} · Sym{" "}
                          {formatLabel(stone.symmetry)}
                        </p>
                        <p className="mt-1 text-xs text-khushi-charcoal/65">
                          {stone.certifications.length} certificate
                          {stone.certifications.length === 1 ? "" : "s"} ·{" "}
                          {stone.media.length} media item
                          {stone.media.length === 1 ? "" : "s"} · Qty{" "}
                          {stone.quantity_available}
                        </p>
                      </div>

                      <div className="text-left sm:text-right">
                        <p className="font-serif text-2xl font-medium text-khushi-charcoal">
                          {formatCurrencyAmount(
                            stone.total_price,
                            stone.currency
                          )}
                        </p>
                        <p className="text-xs text-khushi-charcoal/65">
                          {formatCurrencyAmount(
                            stone.price_per_carat,
                            stone.currency
                          )}{" "}
                          / ct
                        </p>
                      </div>
                    </div>

                    {stone.listing_status === "rejected" &&
                      stone.moderation_reason && (
                        <div
                          role="alert"
                          className="mt-4 border border-red-300 bg-red-50 px-4 py-3 text-xs text-red-950"
                        >
                          <span className="font-semibold uppercase tracking-wider">
                            Moderation Rejection Reason:{" "}
                          </span>
                          {stone.moderation_reason}
                        </div>
                      )}

                    <div className="mt-5 flex flex-wrap items-center gap-3 border-t border-khushi-beige pt-4">
                      <Link
                        href={`/supplier/inventory/${stone.id}?businessId=${selectedBiz.id}`}
                        className="border border-khushi-gold px-4 py-2 text-xs uppercase tracking-[0.16em] text-khushi-charcoal transition hover:bg-khushi-ivory"
                      >
                        {isEditable && canManage
                          ? "Edit & Manage Assets"
                          : "View Listing Details"}
                      </Link>

                      {canManage && isEditable && (
                        <button
                          type="button"
                          disabled={
                            busyId === stone.id ||
                            stone.certifications.length < 1
                          }
                          onClick={() => handleQuickSubmit(stone.id)}
                          title={
                            stone.certifications.length < 1
                              ? "Attach at least one certificate before submitting"
                              : ""
                          }
                          className="border border-khushi-charcoal bg-khushi-charcoal px-4 py-2 text-xs uppercase tracking-[0.16em] text-khushi-ivory transition hover:bg-khushi-charcoal/90 disabled:opacity-50"
                        >
                          {busyId === stone.id
                            ? "Submitting..."
                            : stone.listing_status === "rejected"
                              ? "Resubmit for Review"
                              : "Submit for Review"}
                        </button>
                      )}

                      {canManage && canToggle && (
                        <button
                          type="button"
                          disabled={busyId === stone.id}
                          onClick={() => handleToggleAvailability(stone)}
                          className="border border-khushi-beige px-4 py-2 text-xs uppercase tracking-[0.16em] text-khushi-charcoal transition hover:border-khushi-charcoal disabled:opacity-50"
                        >
                          {busyId === stone.id
                            ? "Updating..."
                            : stone.is_available
                              ? "Mark Unavailable"
                              : "Restore Available"}
                        </button>
                      )}
                    </div>
                  </article>
                );
              })}

              {inventory.total_pages > 1 && (
                <div className="flex items-center justify-between border border-khushi-beige bg-khushi-white px-6 py-4 text-xs uppercase tracking-wider">
                  <button
                    type="button"
                    disabled={page <= 1}
                    onClick={() => setPage((p) => Math.max(1, p - 1))}
                    className="border border-khushi-beige px-4 py-2 disabled:opacity-40"
                  >
                    Previous
                  </button>
                  <span>
                    Page {page} of {inventory.total_pages}
                  </span>
                  <button
                    type="button"
                    disabled={page >= inventory.total_pages}
                    onClick={() => setPage((p) => p + 1)}
                    className="border border-khushi-beige px-4 py-2 disabled:opacity-40"
                  >
                    Next
                  </button>
                </div>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}

export default function SupplierInventoryPage() {
  return (
    <div className="flex min-h-screen flex-col">
      <SiteHeader />
      <main className="flex-1 bg-khushi-ivory px-6 py-12">
        <Suspense
          fallback={
            <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-khushi-charcoal/70">
              Loading inventory...
            </div>
          }
        >
          <SupplierInventoryWorkspace />
        </Suspense>
      </main>
      <SiteFooter />
    </div>
  );
}
