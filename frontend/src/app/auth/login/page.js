"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { useAuth } from "@/context/AuthContext";

function LoginForm() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { signIn } = useAuth();

  const justRegistered = searchParams.get("registered") === "1";
  const rawNext = searchParams.get("next") || "";
  const safeNextPath =
    rawNext.startsWith("/") &&
    !rawNext.startsWith("//") &&
    !rawNext.includes("\\")
      ? rawNext
      : "/account";

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fieldErrors, setFieldErrors] = useState({});
  const [submitError, setSubmitError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(event) {
    event.preventDefault();
    const errors = {};
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) {
      errors.email = "Please enter a valid email address.";
    }
    if (!password) {
      errors.password = "Please enter your password.";
    }
    if (Object.keys(errors).length > 0) {
      setFieldErrors(errors);
      return;
    }

    setSubmitting(true);
    setSubmitError("");
    try {
      await signIn({ email: email.trim(), password });
      router.push(safeNextPath);
    } catch (err) {
      setSubmitError(err.message || "Invalid email or password.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="w-full max-w-md border border-khushi-beige bg-khushi-white p-8 sm:p-10">
      <p className="text-[11px] uppercase tracking-[0.24em] text-khushi-gold">
        Client &amp; Trade Access
      </p>
      <h1 className="mt-2 font-serif text-3xl font-medium text-khushi-charcoal">
        Sign in to KHUSHI
      </h1>
      <p className="mt-2 text-sm text-khushi-charcoal/70">
        Access your personal profile and business memberships.
      </p>

      {justRegistered && (
        <div className="mt-6 border border-khushi-gold/60 bg-khushi-ivory px-4 py-3 text-sm text-khushi-charcoal">
          Your account has been created. Please sign in to continue.
        </div>
      )}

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
          <label
            htmlFor="email"
            className="block text-xs uppercase tracking-[0.16em] text-khushi-charcoal/80"
          >
            Email Address
          </label>
          <input
            id="email"
            type="email"
            autoComplete="email"
            value={email}
            onChange={(e) => {
              setEmail(e.target.value);
              setFieldErrors((prev) => ({ ...prev, email: undefined }));
              setSubmitError("");
            }}
            className="mt-1.5 w-full border border-khushi-beige bg-khushi-ivory/40 px-3.5 py-2.5 text-sm text-khushi-charcoal focus:border-khushi-gold focus:outline-none"
            placeholder="name@company.in"
          />
          {fieldErrors.email && (
            <p className="mt-1 text-xs text-red-800">{fieldErrors.email}</p>
          )}
        </div>

        <div>
          <label
            htmlFor="password"
            className="block text-xs uppercase tracking-[0.16em] text-khushi-charcoal/80"
          >
            Password
          </label>
          <input
            id="password"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => {
              setPassword(e.target.value);
              setFieldErrors((prev) => ({ ...prev, password: undefined }));
              setSubmitError("");
            }}
            className="mt-1.5 w-full border border-khushi-beige bg-khushi-ivory/40 px-3.5 py-2.5 text-sm text-khushi-charcoal focus:border-khushi-gold focus:outline-none"
            placeholder="Enter your password"
          />
          {fieldErrors.password && (
            <p className="mt-1 text-xs text-red-800">{fieldErrors.password}</p>
          )}
        </div>

        <button
          type="submit"
          disabled={submitting}
          className="w-full border border-khushi-charcoal bg-khushi-charcoal px-6 py-3 text-xs uppercase tracking-[0.2em] text-khushi-ivory transition hover:bg-khushi-charcoal/90 disabled:cursor-not-allowed disabled:opacity-60"
        >
          {submitting ? "Signing In..." : "Sign In"}
        </button>
      </form>

      <p className="mt-6 border-t border-khushi-beige pt-5 text-center text-xs text-khushi-charcoal/75">
        New to KHUSHI?{" "}
        <Link
          href="/auth/register"
          className="font-medium text-khushi-charcoal underline decoration-khushi-gold underline-offset-4"
        >
          Create an account
        </Link>
      </p>
    </div>
  );
}

export default function LoginPage() {
  return (
    <div className="flex min-h-screen flex-col">
      <SiteHeader />

      <main className="flex flex-1 items-center justify-center bg-khushi-ivory px-6 py-16">
        <Suspense
          fallback={
            <div className="w-full max-w-md border border-khushi-beige bg-khushi-white p-10 text-center text-sm text-khushi-charcoal/70">
              Loading sign in...
            </div>
          }
        >
          <LoginForm />
        </Suspense>
      </main>

      <SiteFooter />
    </div>
  );
}
