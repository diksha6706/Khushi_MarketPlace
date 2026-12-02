"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { registerAccount } from "@/lib/apiClient";

const INITIAL_FORM = {
  full_name: "",
  email: "",
  phone: "",
  role: "customer",
  password: "",
  confirm_password: "",
};

function validateForm(values) {
  const errors = {};
  if (values.full_name.trim().length < 2) {
    errors.full_name = "Please enter your full name (at least 2 characters).";
  }
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(values.email.trim())) {
    errors.email = "Please enter a valid email address.";
  }
  if (values.password.length < 8) {
    errors.password = "Password must be at least 8 characters.";
  } else if (!/[A-Za-z]/.test(values.password) || !/[0-9]/.test(values.password)) {
    errors.password = "Password must include at least one letter and one number.";
  }
  if (values.password !== values.confirm_password) {
    errors.confirm_password = "Passwords do not match.";
  }
  return errors;
}

export default function RegisterPage() {
  const router = useRouter();
  const [form, setForm] = useState(INITIAL_FORM);
  const [fieldErrors, setFieldErrors] = useState({});
  const [submitError, setSubmitError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  function handleChange(event) {
    const { name, value } = event.target;
    setForm((prev) => ({ ...prev, [name]: value }));
    setFieldErrors((prev) => ({ ...prev, [name]: undefined }));
    setSubmitError("");
  }

  async function handleSubmit(event) {
    event.preventDefault();
    const errors = validateForm(form);
    if (Object.keys(errors).length > 0) {
      setFieldErrors(errors);
      return;
    }

    setSubmitting(true);
    setSubmitError("");
    try {
      await registerAccount({
        full_name: form.full_name.trim(),
        email: form.email.trim(),
        phone: form.phone.trim() || null,
        role: form.role,
        password: form.password,
      });
      router.push("/auth/login?registered=1");
    } catch (err) {
      setSubmitError(err.message || "Unable to create your account.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="flex min-h-screen flex-col">
      <SiteHeader />

      <main className="flex flex-1 items-center justify-center bg-khushi-ivory px-6 py-16">
        <div className="w-full max-w-lg border border-khushi-beige bg-khushi-white p-8 sm:p-10">
          <p className="text-[11px] uppercase tracking-[0.24em] text-khushi-gold">
            Membership Registration
          </p>
          <h1 className="mt-2 font-serif text-3xl font-medium text-khushi-charcoal">
            Create your KHUSHI account
          </h1>
          <p className="mt-2 text-sm text-khushi-charcoal/70">
            Register as a private or trade buyer, or as a diamond supplier.
          </p>

          {submitError && (
            <div
              role="alert"
              className="mt-6 border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-900"
            >
              {submitError}
            </div>
          )}

          <form onSubmit={handleSubmit} noValidate className="mt-6 space-y-5">
            <div>
              <label className="block text-xs uppercase tracking-[0.16em] text-khushi-charcoal/80">
                Account Type
              </label>
              <div className="mt-2 grid grid-cols-2 gap-3">
                {[
                  { value: "customer", label: "Customer / B2B Buyer" },
                  { value: "supplier", label: "Diamond Supplier" },
                ].map((option) => (
                  <button
                    key={option.value}
                    type="button"
                    onClick={() =>
                      setForm((prev) => ({ ...prev, role: option.value }))
                    }
                    className={`border px-3 py-2.5 text-xs uppercase tracking-[0.12em] transition ${
                      form.role === option.value
                        ? "border-khushi-charcoal bg-khushi-charcoal text-khushi-ivory"
                        : "border-khushi-beige bg-khushi-white text-khushi-charcoal hover:border-khushi-gold"
                    }`}
                  >
                    {option.label}
                  </button>
                ))}
              </div>
            </div>

            <div>
              <label
                htmlFor="full_name"
                className="block text-xs uppercase tracking-[0.16em] text-khushi-charcoal/80"
              >
                Full Name
              </label>
              <input
                id="full_name"
                name="full_name"
                type="text"
                autoComplete="name"
                value={form.full_name}
                onChange={handleChange}
                className="mt-1.5 w-full border border-khushi-beige bg-khushi-ivory/40 px-3.5 py-2.5 text-sm text-khushi-charcoal focus:border-khushi-gold focus:outline-none"
                placeholder="Aarav Mehta"
              />
              {fieldErrors.full_name && (
                <p className="mt-1 text-xs text-red-800">{fieldErrors.full_name}</p>
              )}
            </div>

            <div>
              <label
                htmlFor="email"
                className="block text-xs uppercase tracking-[0.16em] text-khushi-charcoal/80"
              >
                Email Address
              </label>
              <input
                id="email"
                name="email"
                type="email"
                autoComplete="email"
                value={form.email}
                onChange={handleChange}
                className="mt-1.5 w-full border border-khushi-beige bg-khushi-ivory/40 px-3.5 py-2.5 text-sm text-khushi-charcoal focus:border-khushi-gold focus:outline-none"
                placeholder="name@company.in"
              />
              {fieldErrors.email && (
                <p className="mt-1 text-xs text-red-800">{fieldErrors.email}</p>
              )}
            </div>

            <div>
              <label
                htmlFor="phone"
                className="block text-xs uppercase tracking-[0.16em] text-khushi-charcoal/80"
              >
                Phone (Optional)
              </label>
              <input
                id="phone"
                name="phone"
                type="tel"
                autoComplete="tel"
                value={form.phone}
                onChange={handleChange}
                className="mt-1.5 w-full border border-khushi-beige bg-khushi-ivory/40 px-3.5 py-2.5 text-sm text-khushi-charcoal focus:border-khushi-gold focus:outline-none"
                placeholder="+91 98200 00000"
              />
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label
                  htmlFor="password"
                  className="block text-xs uppercase tracking-[0.16em] text-khushi-charcoal/80"
                >
                  Password
                </label>
                <input
                  id="password"
                  name="password"
                  type="password"
                  autoComplete="new-password"
                  value={form.password}
                  onChange={handleChange}
                  className="mt-1.5 w-full border border-khushi-beige bg-khushi-ivory/40 px-3.5 py-2.5 text-sm text-khushi-charcoal focus:border-khushi-gold focus:outline-none"
                  placeholder="Min. 8 characters"
                />
                {fieldErrors.password && (
                  <p className="mt-1 text-xs text-red-800">{fieldErrors.password}</p>
                )}
              </div>

              <div>
                <label
                  htmlFor="confirm_password"
                  className="block text-xs uppercase tracking-[0.16em] text-khushi-charcoal/80"
                >
                  Confirm Password
                </label>
                <input
                  id="confirm_password"
                  name="confirm_password"
                  type="password"
                  autoComplete="new-password"
                  value={form.confirm_password}
                  onChange={handleChange}
                  className="mt-1.5 w-full border border-khushi-beige bg-khushi-ivory/40 px-3.5 py-2.5 text-sm text-khushi-charcoal focus:border-khushi-gold focus:outline-none"
                  placeholder="Repeat password"
                />
                {fieldErrors.confirm_password && (
                  <p className="mt-1 text-xs text-red-800">
                    {fieldErrors.confirm_password}
                  </p>
                )}
              </div>
            </div>

            <button
              type="submit"
              disabled={submitting}
              className="w-full border border-khushi-charcoal bg-khushi-charcoal px-6 py-3 text-xs uppercase tracking-[0.2em] text-khushi-ivory transition hover:bg-khushi-charcoal/90 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {submitting ? "Creating Account..." : "Create Account"}
            </button>
          </form>

          <p className="mt-6 border-t border-khushi-beige pt-5 text-center text-xs text-khushi-charcoal/75">
            Already have an account?{" "}
            <Link
              href="/auth/login"
              className="font-medium text-khushi-charcoal underline decoration-khushi-gold underline-offset-4"
            >
              Sign in here
            </Link>
          </p>
        </div>
      </main>

      <SiteFooter />
    </div>
  );
}
