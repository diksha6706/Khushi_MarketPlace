"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { useAuth } from "@/context/AuthContext";
import {
  DIAMOND_CLARITIES,
  DIAMOND_COLORS,
  DIAMOND_FLUORESCENCE,
  DIAMOND_GRADES,
  DIAMOND_ORIGINS,
  DIAMOND_SHAPES,
  LAB_NAMES,
} from "@/lib/diamondConstants";

function CreateDiamondWorkspace() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const requestedBizId = searchParams.get("businessId");

  const { initializing, isAuthenticated, authFetch } = useAuth();

  const [businesses, setBusinesses] = useState([]);
  const [selectedBizId, setSelectedBizId] = useState(requestedBizId || "");
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState("");

  const [form, setForm] = useState({
    sku: "",
    title: "",
    description: "",
    origin_type: "natural",
    shape: "round",
    carat: "",
    color: "D",
    clarity: "VVS1",
    cut: "ideal",
    polish: "excellent",
    symmetry: "excellent",
    fluorescence: "none",
    measurements_mm: "",
    table_pct: "",
    depth_pct: "",
    currency: "INR",
    price_per_carat: "",
    total_price: "",
    quantity_available: "1",
    include_cert: false,
    cert_lab_name: "GIA",
    cert_number: "",
    cert_verification_url: "",
  });

  useEffect(() => {
    if (!initializing && !isAuthenticated) {
      router.push("/auth/login");
    }
  }, [initializing, isAuthenticated, router]);

  const loadBusinesses = useCallback(async () => {
    setLoading(true);
    try {
      const list = await authFetch("/businesses");
      const suppliersOnly = list.filter((b) => b.account_type === "supplier");
      setBusinesses(suppliersOnly);
      if (suppliersOnly.length > 0) {
        const match =
          suppliersOnly.find((b) => b.id === requestedBizId) ||
          suppliersOnly[0];
        setSelectedBizId(match.id);
      }
    } catch (err) {
      setErrorMessage(err.message || "Unable to load supplier accounts.");
    } finally {
      setLoading(false);
    }
  }, [authFetch, requestedBizId]);

  useEffect(() => {
    if (isAuthenticated) {
      loadBusinesses();
    }
  }, [isAuthenticated, loadBusinesses]);

  const selectedBiz = businesses.find((b) => b.id === selectedBizId) || null;
  const canCreate =
    selectedBiz?.my_role === "owner" || selectedBiz?.my_role === "manager";

  async function handleSubmit(event) {
    event.preventDefault();
    if (!selectedBiz) return;
    setErrorMessage("");

    if (form.sku.trim().length < 2) {
      setErrorMessage("SKU must be at least 2 characters.");
      return;
    }
    if (form.title.trim().length < 3) {
      setErrorMessage("Title must be at least 3 characters.");
      return;
    }
    if (!form.carat || Number(form.carat) <= 0) {
      setErrorMessage("Carat weight must be greater than 0.");
      return;
    }
    if (!form.price_per_carat || Number(form.price_per_carat) <= 0) {
      setErrorMessage("Price per carat must be greater than 0.");
      return;
    }
    if (form.shape === "round" && !form.cut) {
      setErrorMessage("Cut grade is required for round brilliant diamonds.");
      return;
    }

    const certifications = [];
    if (form.include_cert) {
      if (form.cert_number.trim().length < 3) {
        setErrorMessage(
          "Certificate number must be at least 3 characters when attaching a certificate."
        );
        return;
      }
      certifications.push({
        lab_name: form.cert_lab_name,
        certificate_number: form.cert_number.trim(),
        verification_url: form.cert_verification_url.trim() || null,
      });
    }

    setSubmitting(true);
    try {
      const created = await authFetch(
        `/suppliers/businesses/${selectedBiz.id}/diamonds`,
        {
          method: "POST",
          body: {
            sku: form.sku.trim(),
            title: form.title.trim(),
            description: form.description.trim() || null,
            origin_type: form.origin_type,
            shape: form.shape,
            carat: form.carat.trim(),
            color: form.color,
            clarity: form.clarity,
            cut: form.cut || null,
            polish: form.polish,
            symmetry: form.symmetry,
            fluorescence: form.fluorescence,
            measurements_mm: form.measurements_mm.trim() || null,
            table_pct: form.table_pct.trim() || null,
            depth_pct: form.depth_pct.trim() || null,
            currency: form.currency.trim().toUpperCase() || "INR",
            price_per_carat: form.price_per_carat.trim(),
            total_price: form.total_price.trim() || null,
            quantity_available: Number(form.quantity_available || "1"),
            certifications,
          },
        }
      );
      router.push(
        `/supplier/inventory/${created.id}?businessId=${selectedBiz.id}`
      );
    } catch (err) {
      setErrorMessage(err.message || "Failed to create draft diamond listing.");
    } finally {
      setSubmitting(false);
    }
  }

  if (initializing || loading) {
    return (
      <div className="mx-auto max-w-4xl px-6 py-16 text-sm text-khushi-charcoal/70">
        Loading diamond creation form...
      </div>
    );
  }

  if (!selectedBiz) {
    return (
      <div className="mx-auto max-w-3xl border border-khushi-beige bg-khushi-white p-10 text-center">
        <h1 className="font-serif text-3xl text-khushi-charcoal">
          Supplier Business Required
        </h1>
        <Link
          href="/supplier/inventory"
          className="mt-6 inline-block border border-khushi-charcoal bg-khushi-charcoal px-6 py-3 text-xs uppercase tracking-[0.18em] text-khushi-ivory"
        >
          Back to Inventory
        </Link>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <div className="flex items-center justify-between border border-khushi-beige bg-khushi-white p-6">
        <div>
          <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
            Draft Inventory Creation
          </p>
          <h1 className="mt-1 font-serif text-3xl font-medium text-khushi-charcoal">
            Add Diamond Listing
          </h1>
          <p className="mt-1 text-xs uppercase tracking-wider text-khushi-charcoal/70">
            {selectedBiz.legal_name} · Starts in Draft status
          </p>
        </div>
        <Link
          href={`/supplier/inventory?businessId=${selectedBiz.id}`}
          className="border border-khushi-beige px-4 py-2 text-xs uppercase tracking-[0.16em] text-khushi-charcoal hover:border-khushi-gold"
        >
          Back to Inventory
        </Link>
      </div>

      {!canCreate && (
        <div
          role="alert"
          className="border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-900"
        >
          Only supplier Owners and Managers can create diamond listings.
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

      <form
        onSubmit={handleSubmit}
        className="space-y-6 border border-khushi-beige bg-khushi-white p-8"
      >
        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <label
              htmlFor="d-sku"
              className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
            >
              SKU *
            </label>
            <input
              id="d-sku"
              type="text"
              value={form.sku}
              onChange={(e) => setForm({ ...form, sku: e.target.value })}
              className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
            />
          </div>

          <div>
            <label
              htmlFor="d-origin"
              className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
            >
              Diamond Category (Origin) *
            </label>
            <select
              id="d-origin"
              value={form.origin_type}
              onChange={(e) =>
                setForm({ ...form, origin_type: e.target.value })
              }
              className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
            >
              {DIAMOND_ORIGINS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </div>

          <div className="sm:col-span-2">
            <label
              htmlFor="d-title"
              className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
            >
              Listing Title *
            </label>
            <input
              id="d-title"
              type="text"
              value={form.title}
              onChange={(e) => setForm({ ...form, title: e.target.value })}
              placeholder="e.g., 1.52ct D VVS1 Round Brilliant"
              className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
            />
          </div>

          <div>
            <label
              htmlFor="d-shape"
              className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
            >
              Shape *
            </label>
            <select
              id="d-shape"
              value={form.shape}
              onChange={(e) => setForm({ ...form, shape: e.target.value })}
              className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
            >
              {DIAMOND_SHAPES.map((s) => (
                <option key={s.value} value={s.value}>
                  {s.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label
              htmlFor="d-carat"
              className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
            >
              Carat Weight *
            </label>
            <input
              id="d-carat"
              type="text"
              inputMode="decimal"
              value={form.carat}
              onChange={(e) => setForm({ ...form, carat: e.target.value })}
              placeholder="1.500"
              className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
            />
          </div>

          <div>
            <label
              htmlFor="d-color"
              className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
            >
              Color *
            </label>
            <select
              id="d-color"
              value={form.color}
              onChange={(e) => setForm({ ...form, color: e.target.value })}
              className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
            >
              {DIAMOND_COLORS.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label
              htmlFor="d-clarity"
              className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
            >
              Clarity *
            </label>
            <select
              id="d-clarity"
              value={form.clarity}
              onChange={(e) => setForm({ ...form, clarity: e.target.value })}
              className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
            >
              {DIAMOND_CLARITIES.map((cl) => (
                <option key={cl} value={cl}>
                  {cl}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label
              htmlFor="d-cut"
              className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
            >
              Cut Grade {form.shape === "round" ? "*" : "(Optional)"}
            </label>
            <select
              id="d-cut"
              value={form.cut}
              onChange={(e) => setForm({ ...form, cut: e.target.value })}
              className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
            >
              <option value="">None / Not Graded</option>
              {DIAMOND_GRADES.map((g) => (
                <option key={g.value} value={g.value}>
                  {g.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label
              htmlFor="d-polish"
              className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
            >
              Polish *
            </label>
            <select
              id="d-polish"
              value={form.polish}
              onChange={(e) => setForm({ ...form, polish: e.target.value })}
              className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
            >
              {DIAMOND_GRADES.map((g) => (
                <option key={g.value} value={g.value}>
                  {g.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label
              htmlFor="d-symmetry"
              className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
            >
              Symmetry *
            </label>
            <select
              id="d-symmetry"
              value={form.symmetry}
              onChange={(e) => setForm({ ...form, symmetry: e.target.value })}
              className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
            >
              {DIAMOND_GRADES.map((g) => (
                <option key={g.value} value={g.value}>
                  {g.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label
              htmlFor="d-fluor"
              className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
            >
              Fluorescence *
            </label>
            <select
              id="d-fluor"
              value={form.fluorescence}
              onChange={(e) =>
                setForm({ ...form, fluorescence: e.target.value })
              }
              className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
            >
              {DIAMOND_FLUORESCENCE.map((f) => (
                <option key={f.value} value={f.value}>
                  {f.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label
              htmlFor="d-ppc"
              className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
            >
              Price per Carat ({form.currency}) *
            </label>
            <input
              id="d-ppc"
              type="text"
              inputMode="decimal"
              value={form.price_per_carat}
              onChange={(e) =>
                setForm({ ...form, price_per_carat: e.target.value })
              }
              placeholder="400000.00"
              className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
            />
          </div>

          <div>
            <label
              htmlFor="d-total"
              className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
            >
              Total Price (Optional, auto-calculated)
            </label>
            <input
              id="d-total"
              type="text"
              inputMode="decimal"
              value={form.total_price}
              onChange={(e) =>
                setForm({ ...form, total_price: e.target.value })
              }
              className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
            />
          </div>

          <div>
            <label
              htmlFor="d-qty"
              className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
            >
              Quantity Available *
            </label>
            <input
              id="d-qty"
              type="number"
              min="1"
              max="1000"
              value={form.quantity_available}
              onChange={(e) =>
                setForm({ ...form, quantity_available: e.target.value })
              }
              className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
            />
          </div>

          <div>
            <label
              htmlFor="d-meas"
              className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
            >
              Measurements (mm)
            </label>
            <input
              id="d-meas"
              type="text"
              value={form.measurements_mm}
              onChange={(e) =>
                setForm({ ...form, measurements_mm: e.target.value })
              }
              placeholder="7.35 x 7.38 x 4.55"
              className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
            />
          </div>
        </div>

        <div>
          <label
            htmlFor="d-desc"
            className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
          >
            Notes / Description
          </label>
          <textarea
            id="d-desc"
            rows={3}
            value={form.description}
            onChange={(e) => setForm({ ...form, description: e.target.value })}
            className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
          />
        </div>

        <div className="border-t border-khushi-beige pt-5">
          <label className="flex items-center gap-2 text-xs uppercase tracking-[0.14em] text-khushi-charcoal">
            <input
              type="checkbox"
              checked={form.include_cert}
              onChange={(e) =>
                setForm({ ...form, include_cert: e.target.checked })
              }
            />
            Attach Initial Laboratory Certificate Details Now
          </label>

          {form.include_cert && (
            <div className="mt-4 grid gap-4 sm:grid-cols-3">
              <div>
                <label
                  htmlFor="d-cert-lab"
                  className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
                >
                  Lab *
                </label>
                <select
                  id="d-cert-lab"
                  value={form.cert_lab_name}
                  onChange={(e) =>
                    setForm({ ...form, cert_lab_name: e.target.value })
                  }
                  className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
                >
                  {LAB_NAMES.map((lab) => (
                    <option key={lab} value={lab}>
                      {lab}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label
                  htmlFor="d-cert-num"
                  className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
                >
                  Certificate Number *
                </label>
                <input
                  id="d-cert-num"
                  type="text"
                  value={form.cert_number}
                  onChange={(e) =>
                    setForm({ ...form, cert_number: e.target.value })
                  }
                  className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label
                  htmlFor="d-cert-url"
                  className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
                >
                  Verification URL
                </label>
                <input
                  id="d-cert-url"
                  type="url"
                  value={form.cert_verification_url}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      cert_verification_url: e.target.value,
                    })
                  }
                  placeholder="https://..."
                  className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
                />
              </div>
            </div>
          )}
        </div>

        <button
          type="submit"
          disabled={submitting || !canCreate}
          className="border border-khushi-charcoal bg-khushi-charcoal px-6 py-3 text-xs uppercase tracking-[0.18em] text-khushi-ivory transition hover:bg-khushi-charcoal/90 disabled:opacity-60"
        >
          {submitting ? "Creating Draft..." : "Save as Draft"}
        </button>
      </form>
    </div>
  );
}

export default function NewSupplierDiamondPage() {
  return (
    <div className="flex min-h-screen flex-col">
      <SiteHeader />
      <main className="flex-1 bg-khushi-ivory px-6 py-12">
        <Suspense
          fallback={
            <div className="mx-auto max-w-4xl px-6 py-16 text-sm text-khushi-charcoal/70">
              Loading form...
            </div>
          }
        >
          <CreateDiamondWorkspace />
        </Suspense>
      </main>
      <SiteFooter />
    </div>
  );
}
