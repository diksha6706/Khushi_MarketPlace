"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { useAuth } from "@/context/AuthContext";
import { fetchPublicDiamondDetail } from "@/lib/apiClient";
import { formatCurrencyAmount, formatLabel } from "@/lib/formatters";

const INITIAL_ADDRESS = {
  recipient_name: "",
  phone: "",
  address_line1: "",
  address_line2: "",
  city: "",
  state: "",
  postal_code: "",
  country: "IN",
};

function generateIdempotencyKey() {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `chk-${crypto.randomUUID()}`;
  }
  return `chk-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function CheckoutWorkspace() {
  const router = useRouter();
  const searchParams = useSearchParams();

  const source = searchParams.get("source") === "quotation" ? "quotation" : "catalogue";
  const diamondId = searchParams.get("diamondId") || "";
  const enquiryId = searchParams.get("enquiryId") || "";
  const quotationId = searchParams.get("quotationId") || "";
  const requestedBusinessId = searchParams.get("businessId") || "";

  const { user, initializing, isAuthenticated, authFetch } = useAuth();

  const [diamond, setDiamond] = useState(null);
  const [enquiryDetail, setEnquiryDetail] = useState(null);
  const [approvedBusinesses, setApprovedBusinesses] = useState([]);
  const [buyerBusinessId, setBuyerBusinessId] = useState(requestedBusinessId);
  const [quantity, setQuantity] = useState(1);
  const [address, setAddress] = useState(INITIAL_ADDRESS);

  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState("");
  const idempotencyKeyRef = useRef(generateIdempotencyKey());
  const lastPayloadSigRef = useRef("");

  useEffect(() => {
    if (!initializing && !isAuthenticated) {
      const nextUrl =
        typeof window !== "undefined"
          ? window.location.pathname + window.location.search
          : "/checkout";
      router.push(`/auth/login?next=${encodeURIComponent(nextUrl)}`);
    }
  }, [initializing, isAuthenticated, router]);

  const loadCheckoutContext = useCallback(async () => {
    if (!isAuthenticated) return;
    if (user?.role !== "customer") {
      setLoading(false);
      return;
    }

    setLoading(true);
    setErrorMessage("");
    try {
      const tasks = [authFetch("/businesses")];
      if (diamondId) {
        tasks.push(fetchPublicDiamondDetail(diamondId));
      } else {
        tasks.push(Promise.resolve(null));
      }
      if (source === "quotation" && enquiryId) {
        tasks.push(authFetch(`/enquiries/${encodeURIComponent(enquiryId)}`));
      } else {
        tasks.push(Promise.resolve(null));
      }

      const [bizList, diamondData, enqData] = await Promise.all(tasks);
      const b2bApproved = (Array.isArray(bizList) ? bizList : []).filter(
        (b) =>
          b.account_type === "b2b_buyer" &&
          b.onboarding_status === "approved"
      );
      setApprovedBusinesses(b2bApproved);
      if (requestedBusinessId && b2bApproved.some((b) => b.id === requestedBusinessId)) {
        setBuyerBusinessId(requestedBusinessId);
      }
      setDiamond(diamondData);
      setEnquiryDetail(enqData);
      if (source === "quotation" && enqData?.enquiry?.requested_quantity) {
        setQuantity(
          Math.max(1, Number(enqData.enquiry.requested_quantity) || 1)
        );
      }
      setAddress((prev) => ({
        ...prev,
        recipient_name: prev.recipient_name || user?.full_name || "",
      }));
    } catch (err) {
      setErrorMessage(err.message || "Unable to load checkout details.");
    } finally {
      setLoading(false);
    }
  }, [authFetch, diamondId, enquiryId, isAuthenticated, requestedBusinessId, source, user]);

  useEffect(() => {
    if (isAuthenticated) {
      loadCheckoutContext();
    }
  }, [isAuthenticated, loadCheckoutContext]);

  const activeQuote = useMemo(() => {
    if (!enquiryDetail?.enquiry) return null;
    const candidate = enquiryDetail.enquiry.active_quotation;
    if (candidate && (!quotationId || candidate.id === quotationId)) {
      return candidate;
    }
    return (
      (enquiryDetail.quotations || []).find(
        (q) => (quotationId && q.id === quotationId) || q.status === "accepted"
      ) ||
      candidate ||
      null
    );
  }, [enquiryDetail, quotationId]);

  const orderSummary = useMemo(() => {
    if (source === "quotation" && activeQuote) {
      return {
        currency: activeQuote.currency || diamond?.currency || "INR",
        totalAmount: activeQuote.quoted_total_price,
        label: `Accepted Quotation v${activeQuote.version}`,
      };
    }
    if (diamond) {
      const unitPrice = Number(diamond.total_price || 0);
      return {
        currency: diamond.currency || "INR",
        totalAmount: Number.isFinite(unitPrice)
          ? (unitPrice * quantity).toFixed(2)
          : diamond.total_price,
        label: "Catalogue Direct Order",
      };
    }
    return null;
  }, [activeQuote, diamond, quantity, source]);

  async function handlePlaceOrder(event) {
    event.preventDefault();
    setErrorMessage("");

    if (!diamondId) {
      setErrorMessage("Missing diamond selection. Return to the catalogue.");
      return;
    }
    if (source === "quotation" && (!enquiryId || !quotationId)) {
      setErrorMessage("Missing quotation details. Return to My Enquiries.");
      return;
    }

    setSubmitting(true);
    try {
      const effectiveQuantity =
        source === "quotation" && enquiryDetail?.enquiry?.requested_quantity
          ? Math.max(1, Number(enquiryDetail.enquiry.requested_quantity) || 1)
          : quantity;
      const payload = {
        buyer_business_id: buyerBusinessId || null,
        items: [
          {
            source_type: source,
            diamond_id: diamondId,
            quotation_id: source === "quotation" ? quotationId : null,
            quantity: effectiveQuantity,
          },
        ],
        shipping_address: {
          recipient_name: address.recipient_name.trim(),
          phone: address.phone.trim(),
          address_line1: address.address_line1.trim(),
          address_line2: address.address_line2.trim() || null,
          city: address.city.trim(),
          state: address.state.trim() || null,
          postal_code: address.postal_code.trim(),
          country: (address.country.trim() || "IN").toUpperCase().slice(0, 2),
        },
      };

      const payloadSig = JSON.stringify(payload);
      if (
        lastPayloadSigRef.current &&
        lastPayloadSigRef.current !== payloadSig
      ) {
        idempotencyKeyRef.current = generateIdempotencyKey();
      }
      lastPayloadSigRef.current = payloadSig;

      const created = await authFetch("/orders", {
        method: "POST",
        headers: {
          "Idempotency-Key": idempotencyKeyRef.current,
        },
        body: payload,
      });

      router.push(`/orders/${created.id}`);
    } catch (err) {
      if (err?.status && err.status >= 400 && err.status < 500 && err.status !== 409) {
        idempotencyKeyRef.current = generateIdempotencyKey();
        lastPayloadSigRef.current = "";
      }
      setErrorMessage(err.message || "Unable to create order.");
    } finally {
      setSubmitting(false);
    }
  }

  if (initializing || !isAuthenticated || loading) {
    return (
      <main className="mx-auto max-w-5xl flex-1 px-6 py-16 text-center text-sm text-khushi-charcoal/70">
        Preparing secure checkout...
      </main>
    );
  }

  if (user?.role !== "customer") {
    return (
      <main className="mx-auto max-w-2xl flex-1 px-6 py-20 text-center">
        <div className="border border-khushi-beige bg-khushi-white p-10">
          <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
            Buyer Accounts Only
          </p>
          <h1 className="mt-2 font-serif text-3xl text-khushi-charcoal">
            Customer Account Required
          </h1>
          <p className="mt-3 text-sm text-khushi-charcoal/75">
            Orders can only be placed by verified collector or B2B buyer accounts.
          </p>
          <Link
            href="/account"
            className="mt-6 inline-block border border-khushi-charcoal bg-khushi-charcoal px-5 py-2.5 text-xs uppercase tracking-[0.16em] text-khushi-ivory"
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
              Protected Reservation Checkout
            </p>
            <h1 className="mt-1 font-serif text-3xl font-medium text-khushi-charcoal">
              Review &amp; Place Order
            </h1>
            <p className="mt-1 text-xs text-khushi-charcoal/75">
              Placing your order atomically reserves stone inventory so you can
              complete payment securely.
            </p>
          </div>
          <Link
            href="/diamonds"
            className="border border-khushi-beige px-4 py-2 text-xs uppercase tracking-[0.16em] text-khushi-charcoal hover:border-khushi-charcoal"
          >
            Back to Catalogue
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

        <div className="grid gap-8 lg:grid-cols-3">
          <form
            onSubmit={handlePlaceOrder}
            className="space-y-5 border border-khushi-beige bg-khushi-white p-7 lg:col-span-2"
          >
            <div>
              <h2 className="font-serif text-2xl font-medium text-khushi-charcoal">
                Buyer Account &amp; Insured Delivery Details
              </h2>
              <p className="mt-1 text-xs text-khushi-charcoal/70">
                Enter insured delivery contact information. Snapshot is locked on
                order creation.
              </p>
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              {approvedBusinesses.length > 0 && (
                <div className="sm:col-span-2">
                  <label
                    htmlFor="checkout-business"
                    className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
                  >
                    Order Purchasing Entity
                  </label>
                  <select
                    id="checkout-business"
                    value={buyerBusinessId}
                    onChange={(e) => setBuyerBusinessId(e.target.value)}
                    className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
                  >
                    <option value="">Personal Collector Account</option>
                    {approvedBusinesses.map((biz) => (
                      <option key={biz.id} value={biz.id}>
                        B2B: {biz.legal_name} ({biz.my_role})
                      </option>
                    ))}
                  </select>
                </div>
              )}

              <div>
                <label
                  htmlFor="chk-recipient"
                  className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
                >
                  Recipient Name *
                </label>
                <input
                  id="chk-recipient"
                  required
                  value={address.recipient_name}
                  onChange={(e) =>
                    setAddress((p) => ({ ...p, recipient_name: e.target.value }))
                  }
                  className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
                />
              </div>

              <div>
                <label
                  htmlFor="chk-phone"
                  className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
                >
                  Phone *
                </label>
                <input
                  id="chk-phone"
                  required
                  value={address.phone}
                  onChange={(e) =>
                    setAddress((p) => ({ ...p, phone: e.target.value }))
                  }
                  placeholder="+91 98200 00000"
                  className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
                />
              </div>

              <div className="sm:col-span-2">
                <label
                  htmlFor="chk-line1"
                  className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
                >
                  Address Line 1 *
                </label>
                <input
                  id="chk-line1"
                  required
                  value={address.address_line1}
                  onChange={(e) =>
                    setAddress((p) => ({ ...p, address_line1: e.target.value }))
                  }
                  placeholder="Vault / Office / Residence Street"
                  className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
                />
              </div>

              <div className="sm:col-span-2">
                <label
                  htmlFor="chk-line2"
                  className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
                >
                  Address Line 2 (Optional)
                </label>
                <input
                  id="chk-line2"
                  value={address.address_line2}
                  onChange={(e) =>
                    setAddress((p) => ({ ...p, address_line2: e.target.value }))
                  }
                  className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
                />
              </div>

              <div>
                <label
                  htmlFor="chk-city"
                  className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
                >
                  City *
                </label>
                <input
                  id="chk-city"
                  required
                  value={address.city}
                  onChange={(e) =>
                    setAddress((p) => ({ ...p, city: e.target.value }))
                  }
                  className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
                />
              </div>

              <div>
                <label
                  htmlFor="chk-state"
                  className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
                >
                  State / Province
                </label>
                <input
                  id="chk-state"
                  value={address.state}
                  onChange={(e) =>
                    setAddress((p) => ({ ...p, state: e.target.value }))
                  }
                  className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
                />
              </div>

              <div>
                <label
                  htmlFor="chk-postal"
                  className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
                >
                  Postal Code *
                </label>
                <input
                  id="chk-postal"
                  required
                  value={address.postal_code}
                  onChange={(e) =>
                    setAddress((p) => ({ ...p, postal_code: e.target.value }))
                  }
                  className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
                />
              </div>

              <div>
                <label
                  htmlFor="chk-country"
                  className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
                >
                  Country Code (ISO 2-letter) *
                </label>
                <input
                  id="chk-country"
                  required
                  maxLength={2}
                  value={address.country}
                  onChange={(e) =>
                    setAddress((p) => ({
                      ...p,
                      country: e.target.value.toUpperCase(),
                    }))
                  }
                  placeholder="IN"
                  className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm uppercase"
                />
              </div>

              {source === "catalogue" && diamond && diamond.quantity_available > 1 && (
                <div>
                  <label
                    htmlFor="chk-qty"
                    className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
                  >
                    Quantity (Max {diamond.quantity_available})
                  </label>
                  <input
                    id="chk-qty"
                    type="number"
                    min={1}
                    max={diamond.quantity_available}
                    value={quantity}
                    onChange={(e) =>
                      setQuantity(
                        Math.max(
                          1,
                          Math.min(
                            diamond.quantity_available,
                            Number(e.target.value) || 1
                          )
                        )
                      )
                    }
                    className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
                  />
                </div>
              )}
            </div>

            <button
              type="submit"
              disabled={submitting || !diamondId}
              className="w-full border border-khushi-charcoal bg-khushi-charcoal px-6 py-3 text-xs font-medium uppercase tracking-[0.18em] text-khushi-ivory transition hover:bg-khushi-charcoal/90 disabled:opacity-50"
            >
              {submitting ? "Reserving & Creating Order..." : "Create Order & Reserve Inventory"}
            </button>
          </form>

          <aside className="space-y-4 border border-khushi-beige bg-khushi-white p-6">
            <p className="text-[11px] uppercase tracking-[0.2em] text-khushi-gold">
              Order Summary
            </p>
            {diamond ? (
              <div className="space-y-3 text-xs text-khushi-charcoal/85">
                <div>
                  <p className="font-serif text-xl font-medium text-khushi-charcoal">
                    {diamond.carat} ct {formatLabel(diamond.shape)}
                  </p>
                  <p className="text-khushi-charcoal/70">
                    SKU: {diamond.sku} · {diamond.color} / {diamond.clarity} ·{" "}
                    {formatLabel(diamond.origin_type)}
                  </p>
                  <p className="mt-1 text-khushi-charcoal/70">
                    Supplier: {diamond.supplier_display_name}
                  </p>
                </div>

                {orderSummary && (
                  <div className="border-t border-khushi-beige pt-3">
                    <p className="text-[10px] uppercase tracking-wider text-khushi-charcoal/60">
                      {orderSummary.label}
                    </p>
                    <p className="mt-1 font-serif text-2xl font-semibold text-khushi-charcoal">
                      {formatCurrencyAmount(
                        orderSummary.totalAmount,
                        orderSummary.currency
                      )}
                    </p>
                    <p className="mt-1 text-[11px] text-khushi-charcoal/65">
                      Quantity: {quantity}
                    </p>
                  </div>
                )}
              </div>
            ) : (
              <p className="text-xs text-khushi-charcoal/70">
                No diamond selected for checkout. Select a diamond from the
                catalogue or an accepted quotation.
              </p>
            )}
          </aside>
        </div>
      </div>
    </main>
  );
}

export default function CheckoutPage() {
  return (
    <div className="flex min-h-screen flex-col bg-khushi-ivory">
      <SiteHeader />
      <Suspense
        fallback={
          <main className="flex flex-1 items-center justify-center px-6 py-16 text-sm text-khushi-charcoal/70">
            Loading checkout...
          </main>
        }
      >
        <CheckoutWorkspace />
      </Suspense>
      <SiteFooter />
    </div>
  );
}
