"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";
import { useAuth } from "@/context/AuthContext";

export default function AccountPage() {
  const router = useRouter();
  const { user, initializing, isAuthenticated, authFetch, signOut } = useAuth();

  const [businesses, setBusinesses] = useState([]);
  const [selectedBizId, setSelectedBizId] = useState(null);
  const [members, setMembers] = useState([]);
  const [loadingBusinesses, setLoadingBusinesses] = useState(false);
  const [errorMessage, setErrorMessage] = useState("");
  const [successMessage, setSuccessMessage] = useState("");

  // Active sessions & password change
  const [sessions, setSessions] = useState([]);
  const [loadingSessions, setLoadingSessions] = useState(false);
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [changingPassword, setChangingPassword] = useState(false);

  // Create business form
  const [legalName, setLegalName] = useState("");
  const [tradeName, setTradeName] = useState("");
  const [creatingBiz, setCreatingBiz] = useState(false);

  // Add member form
  const [memberEmail, setMemberEmail] = useState("");
  const [memberRole, setMemberRole] = useState("buyer");
  const [addingMember, setAddingMember] = useState(false);

  const loadBusinesses = useCallback(async () => {
    setLoadingBusinesses(true);
    setErrorMessage("");
    try {
      const list = await authFetch("/businesses");
      setBusinesses(list);
      if (list.length > 0 && !selectedBizId) {
        setSelectedBizId(list[0].id);
      }
    } catch (err) {
      setErrorMessage(err.message || "Could not load business accounts.");
    } finally {
      setLoadingBusinesses(false);
    }
  }, [authFetch, selectedBizId]);

  const loadMembers = useCallback(
    async (businessId) => {
      if (!businessId) {
        setMembers([]);
        return;
      }
      try {
        const list = await authFetch(`/businesses/${businessId}/members`);
        setMembers(list);
      } catch (err) {
        setErrorMessage(err.message || "Could not load business members.");
      }
    },
    [authFetch]
  );

  useEffect(() => {
    if (!initializing && !isAuthenticated) {
      router.push("/auth/login");
    }
  }, [initializing, isAuthenticated, router]);

  const loadSessions = useCallback(async () => {
    setLoadingSessions(true);
    try {
      const data = await authFetch("/auth/sessions");
      setSessions(Array.isArray(data) ? data : []);
    } catch {
      setSessions([]);
    } finally {
      setLoadingSessions(false);
    }
  }, [authFetch]);

  useEffect(() => {
    if (isAuthenticated) {
      loadBusinesses();
      loadSessions();
    }
  }, [isAuthenticated, loadBusinesses, loadSessions]);

  useEffect(() => {
    if (isAuthenticated && selectedBizId) {
      loadMembers(selectedBizId);
    }
  }, [isAuthenticated, selectedBizId, loadMembers]);

  async function handleRevokeSession(sessionId) {
    setErrorMessage("");
    setSuccessMessage("");
    try {
      await authFetch(`/auth/sessions/${encodeURIComponent(sessionId)}`, {
        method: "DELETE",
      });
      setSuccessMessage("Active refresh session revoked.");
      await loadSessions();
    } catch (err) {
      setErrorMessage(err.message || "Unable to revoke session.");
    }
  }

  async function handleChangePassword(event) {
    event.preventDefault();
    setErrorMessage("");
    setSuccessMessage("");
    if (newPassword.length < 8) {
      setErrorMessage("New password must be at least 8 characters with letters and digits.");
      return;
    }
    setChangingPassword(true);
    try {
      await authFetch("/auth/change-password", {
        method: "POST",
        body: {
          current_password: currentPassword,
          new_password: newPassword,
        },
      });
      setCurrentPassword("");
      setNewPassword("");
      setSuccessMessage("Password updated and active sessions rotated. Please sign in with your new password.");
      await signOut();
      router.push("/auth/login");
    } catch (err) {
      setErrorMessage(err.message || "Unable to update password.");
    } finally {
      setChangingPassword(false);
    }
  }

  const selectedBusiness = businesses.find((b) => b.id === selectedBizId) || null;
  const canCreateBusiness =
    user?.role === "customer" || user?.role === "supplier";
  const defaultBusinessType =
    user?.role === "supplier" ? "supplier" : "b2b_buyer";

  async function handleCreateBusiness(event) {
    event.preventDefault();
    if (legalName.trim().length < 2) {
      setErrorMessage("Please enter a valid legal business name.");
      return;
    }

    setCreatingBiz(true);
    setErrorMessage("");
    setSuccessMessage("");
    try {
      const created = await authFetch("/businesses", {
        method: "POST",
        body: {
          account_type: defaultBusinessType,
          legal_name: legalName.trim(),
          trade_name: tradeName.trim() || null,
          country: "IN",
          default_currency: "INR",
        },
      });
      setLegalName("");
      setTradeName("");
      setSuccessMessage(`Created business account "${created.legal_name}".`);
      setBusinesses((prev) => [created, ...prev]);
      setSelectedBizId(created.id);
    } catch (err) {
      setErrorMessage(err.message || "Unable to create business account.");
    } finally {
      setCreatingBiz(false);
    }
  }

  async function handleAddMember(event) {
    event.preventDefault();
    if (!selectedBusiness) return;
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(memberEmail.trim())) {
      setErrorMessage("Please enter a valid member email address.");
      return;
    }

    setAddingMember(true);
    setErrorMessage("");
    setSuccessMessage("");
    try {
      await authFetch(`/businesses/${selectedBusiness.id}/members`, {
        method: "POST",
        body: { email: memberEmail.trim(), member_role: memberRole },
      });
      setMemberEmail("");
      setSuccessMessage("Business member added.");
      await loadMembers(selectedBusiness.id);
    } catch (err) {
      setErrorMessage(err.message || "Unable to add member.");
    } finally {
      setAddingMember(false);
    }
  }

  async function handleRoleChange(membershipId, nextRole) {
    if (!selectedBusiness) return;
    setErrorMessage("");
    setSuccessMessage("");
    try {
      await authFetch(
        `/businesses/${selectedBusiness.id}/members/${membershipId}`,
        {
          method: "PATCH",
          body: { member_role: nextRole },
        }
      );
      setSuccessMessage("Member role updated.");
      await loadMembers(selectedBusiness.id);
    } catch (err) {
      setErrorMessage(err.message || "Unable to update member role.");
    }
  }

  async function handleRemoveMember(membershipId) {
    if (!selectedBusiness) return;
    setErrorMessage("");
    setSuccessMessage("");
    try {
      await authFetch(
        `/businesses/${selectedBusiness.id}/members/${membershipId}`,
        { method: "DELETE" }
      );
      setSuccessMessage("Member removed from business.");
      await loadMembers(selectedBusiness.id);
    } catch (err) {
      setErrorMessage(err.message || "Unable to remove member.");
    }
  }

  if (initializing) {
    return (
      <div className="flex min-h-screen flex-col">
        <SiteHeader />
        <main className="flex flex-1 items-center justify-center bg-khushi-ivory px-6 py-16 text-sm text-khushi-charcoal/70">
          Restoring session...
        </main>
        <SiteFooter />
      </div>
    );
  }

  if (!isAuthenticated) {
    return (
      <div className="flex min-h-screen flex-col">
        <SiteHeader />
        <main className="flex flex-1 items-center justify-center bg-khushi-ivory px-6 py-16 text-sm text-khushi-charcoal/75">
          Redirecting to{" "}
          <Link href="/auth/login" className="ml-1 underline">
            sign in
          </Link>
          ...
        </main>
        <SiteFooter />
      </div>
    );
  }

  return (
    <div className="flex min-h-screen flex-col">
      <SiteHeader />

      <main className="flex-1 bg-khushi-ivory px-6 py-12">
        <div className="mx-auto max-w-6xl space-y-8">
          <section className="flex flex-col justify-between gap-4 border border-khushi-beige bg-khushi-white p-8 sm:flex-row sm:items-center">
            <div>
              <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                Account Overview
              </p>
              <h1 className="mt-1 font-serif text-3xl font-medium text-khushi-charcoal">
                {user.full_name}
              </h1>
              <p className="mt-1 text-sm text-khushi-charcoal/75">
                {user.email} · Role:{" "}
                <span className="uppercase tracking-wider text-khushi-charcoal">
                  {user.role}
                </span>{" "}
                · Status:{" "}
                <span className="uppercase tracking-wider text-emerald-800">
                  {user.status}
                </span>
              </p>
            </div>

            <div className="flex flex-wrap gap-3">
              <Link
                href="/account/notifications"
                className="border border-khushi-beige px-4 py-2.5 text-xs uppercase tracking-[0.18em] text-khushi-charcoal transition hover:border-khushi-gold"
              >
                Notifications
              </Link>
              {user.role === "customer" && (
                <>
                  <Link
                    href="/orders"
                    className="border border-khushi-gold bg-khushi-gold px-5 py-2.5 text-xs uppercase tracking-[0.18em] text-khushi-white transition hover:bg-khushi-gold/90"
                  >
                    My Orders
                  </Link>
                  <Link
                    href="/account/enquiries"
                    className="border border-khushi-gold px-5 py-2.5 text-xs uppercase tracking-[0.18em] text-khushi-charcoal transition hover:bg-khushi-ivory"
                  >
                    My Enquiries &amp; Quotes
                  </Link>
                </>
              )}
              <button
                type="button"
                onClick={async () => {
                  await signOut();
                  router.push("/auth/login");
                }}
                className="border border-khushi-charcoal px-5 py-2.5 text-xs uppercase tracking-[0.18em] text-khushi-charcoal transition hover:bg-khushi-charcoal hover:text-khushi-ivory"
              >
                Sign Out
              </button>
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
            <div className="border border-khushi-gold/60 bg-khushi-white px-4 py-3 text-sm text-khushi-charcoal">
              {successMessage}
            </div>
          )}

          <div className="grid gap-8 lg:grid-cols-3">
            <section className="border border-khushi-beige bg-khushi-white p-6">
              <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                Organizations
              </p>
              <h2 className="mt-1 font-serif text-2xl font-medium text-khushi-charcoal">
                Business Accounts
              </h2>

              {loadingBusinesses ? (
                <p className="mt-4 text-sm text-khushi-charcoal/70">
                  Loading businesses...
                </p>
              ) : businesses.length === 0 ? (
                <p className="mt-4 text-sm text-khushi-charcoal/70">
                  You do not belong to any business account yet.
                </p>
              ) : (
                <ul className="mt-4 space-y-2">
                  {businesses.map((biz) => (
                    <li key={biz.id}>
                      <button
                        type="button"
                        onClick={() => setSelectedBizId(biz.id)}
                        className={`w-full border p-3 text-left transition ${
                          selectedBizId === biz.id
                            ? "border-khushi-charcoal bg-khushi-ivory"
                            : "border-khushi-beige bg-khushi-white hover:border-khushi-gold"
                        }`}
                      >
                        <p className="font-medium text-khushi-charcoal">
                          {biz.legal_name}
                        </p>
                        <p className="mt-0.5 text-xs uppercase tracking-wider text-khushi-charcoal/70">
                          {biz.account_type} · Role: {biz.my_role} ·{" "}
                          <span className="text-khushi-gold">
                            {biz.onboarding_status}
                          </span>
                        </p>
                      </button>
                    </li>
                  ))}
                </ul>
              )}

              {selectedBusiness && (
                <div className="mt-4 space-y-2">
                  <Link
                    href={`/account/onboarding?businessId=${selectedBusiness.id}`}
                    className="inline-block w-full border border-khushi-gold px-4 py-2.5 text-center text-xs uppercase tracking-[0.16em] text-khushi-charcoal transition hover:bg-khushi-ivory"
                  >
                    Manage Onboarding &amp; Documents
                  </Link>
                  {selectedBusiness.account_type === "supplier" && (
                    <>
                      <Link
                        href={`/supplier?businessId=${selectedBusiness.id}`}
                        className="inline-block w-full border border-khushi-charcoal bg-khushi-charcoal px-4 py-2.5 text-center text-xs uppercase tracking-[0.16em] text-khushi-ivory transition hover:bg-khushi-charcoal/90"
                      >
                        Supplier Verification Portal
                      </Link>
                      <Link
                        href={`/supplier/inventory?businessId=${selectedBusiness.id}`}
                        className="inline-block w-full border border-khushi-gold px-4 py-2.5 text-center text-xs uppercase tracking-[0.16em] text-khushi-charcoal transition hover:bg-khushi-ivory"
                      >
                        Manage Diamond Inventory
                      </Link>
                    </>
                  )}
                </div>
              )}

              {canCreateBusiness && (
                <form
                  onSubmit={handleCreateBusiness}
                  className="mt-6 space-y-3 border-t border-khushi-beige pt-5"
                >
                  <p className="text-xs uppercase tracking-[0.16em] text-khushi-charcoal/80">
                    New{" "}
                    {defaultBusinessType === "supplier"
                      ? "Supplier"
                      : "B2B Buyer"}{" "}
                    Business
                  </p>
                  <input
                    type="text"
                    value={legalName}
                    onChange={(e) => setLegalName(e.target.value)}
                    placeholder="Legal Business Name"
                    className="w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm focus:border-khushi-gold focus:outline-none"
                  />
                  <input
                    type="text"
                    value={tradeName}
                    onChange={(e) => setTradeName(e.target.value)}
                    placeholder="Trade Name (Optional)"
                    className="w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm focus:border-khushi-gold focus:outline-none"
                  />
                  <button
                    type="submit"
                    disabled={creatingBiz}
                    className="w-full border border-khushi-charcoal bg-khushi-charcoal px-4 py-2.5 text-xs uppercase tracking-[0.18em] text-khushi-ivory transition hover:bg-khushi-charcoal/90 disabled:opacity-60"
                  >
                    {creatingBiz ? "Creating..." : "Create Business"}
                  </button>
                </form>
              )}
            </section>

            <section className="border border-khushi-beige bg-khushi-white p-6 lg:col-span-2">
              <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                Team &amp; Permissions
              </p>
              <h2 className="mt-1 font-serif text-2xl font-medium text-khushi-charcoal">
                {selectedBusiness
                  ? `${selectedBusiness.legal_name} Members`
                  : "Select a Business Account"}
              </h2>

              {selectedBusiness ? (
                <>
                  <div className="mt-5 overflow-x-auto">
                    <table className="w-full border-collapse text-left text-sm">
                      <thead>
                        <tr className="border-b border-khushi-beige text-xs uppercase tracking-[0.14em] text-khushi-charcoal/70">
                          <th className="py-2 pr-4">Member</th>
                          <th className="py-2 pr-4">Role</th>
                          <th className="py-2 pr-4">Status</th>
                          {selectedBusiness.my_role === "owner" && (
                            <th className="py-2 text-right">Actions</th>
                          )}
                        </tr>
                      </thead>
                      <tbody>
                        {members.map((m) => (
                          <tr
                            key={m.id}
                            className="border-b border-khushi-beige/60"
                          >
                            <td className="py-3 pr-4">
                              <p className="font-medium text-khushi-charcoal">
                                {m.user_full_name}
                              </p>
                              <p className="text-xs text-khushi-charcoal/65">
                                {m.user_email}
                              </p>
                            </td>
                            <td className="py-3 pr-4">
                              {selectedBusiness.my_role === "owner" ? (
                                <select
                                  value={m.member_role}
                                  onChange={(e) =>
                                    handleRoleChange(m.id, e.target.value)
                                  }
                                  className="border border-khushi-beige bg-khushi-ivory/40 px-2 py-1 text-xs uppercase tracking-wider"
                                >
                                  <option value="owner">Owner</option>
                                  <option value="manager">Manager</option>
                                  <option value="buyer">Buyer</option>
                                </select>
                              ) : (
                                <span className="text-xs uppercase tracking-wider">
                                  {m.member_role}
                                </span>
                              )}
                            </td>
                            <td className="py-3 pr-4 text-xs uppercase tracking-wider text-khushi-charcoal/80">
                              {m.status}
                            </td>
                            {selectedBusiness.my_role === "owner" && (
                              <td className="py-3 text-right">
                                <button
                                  type="button"
                                  onClick={() => handleRemoveMember(m.id)}
                                  className="text-xs uppercase tracking-wider text-red-800 underline underline-offset-4 hover:text-red-950"
                                >
                                  Remove
                                </button>
                              </td>
                            )}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  {selectedBusiness.my_role === "owner" && (
                    <form
                      onSubmit={handleAddMember}
                      className="mt-6 grid gap-3 border-t border-khushi-beige pt-5 sm:grid-cols-4"
                    >
                      <input
                        type="email"
                        value={memberEmail}
                        onChange={(e) => setMemberEmail(e.target.value)}
                        placeholder="Registered user email"
                        className="border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm focus:border-khushi-gold focus:outline-none sm:col-span-2"
                      />
                      <select
                        value={memberRole}
                        onChange={(e) => setMemberRole(e.target.value)}
                        className="border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm focus:border-khushi-gold focus:outline-none"
                      >
                        <option value="buyer">Buyer</option>
                        <option value="manager">Manager</option>
                        <option value="owner">Owner</option>
                      </select>
                      <button
                        type="submit"
                        disabled={addingMember}
                        className="border border-khushi-charcoal bg-khushi-charcoal px-4 py-2 text-xs uppercase tracking-[0.16em] text-khushi-ivory transition hover:bg-khushi-charcoal/90 disabled:opacity-60"
                      >
                        {addingMember ? "Adding..." : "Add Member"}
                      </button>
                    </form>
                  )}
                </>
              ) : (
                <p className="mt-4 text-sm text-khushi-charcoal/70">
                  Create or select a business account on the left to view team
                  memberships.
                </p>
              )}
            </section>
          </div>

          {/* Account Security: Password Rotation & Active Sessions */}
          <div className="grid gap-8 lg:grid-cols-2">
            <section className="border border-khushi-beige bg-khushi-white p-6">
              <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                Account Security
              </p>
              <h2 className="mt-1 font-serif text-2xl font-medium text-khushi-charcoal">
                Change Password
              </h2>
              <form onSubmit={handleChangePassword} className="mt-4 space-y-3">
                <div>
                  <label
                    htmlFor="acc-cur-pw"
                    className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
                  >
                    Current Password
                  </label>
                  <input
                    id="acc-cur-pw"
                    type="password"
                    required
                    value={currentPassword}
                    onChange={(e) => setCurrentPassword(e.target.value)}
                    className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
                  />
                </div>
                <div>
                  <label
                    htmlFor="acc-new-pw"
                    className="block text-[11px] uppercase tracking-[0.14em] text-khushi-charcoal/75"
                  >
                    New Password
                  </label>
                  <input
                    id="acc-new-pw"
                    type="password"
                    required
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    className="mt-1 w-full border border-khushi-beige bg-khushi-ivory/40 px-3 py-2 text-sm"
                  />
                </div>
                <button
                  type="submit"
                  disabled={changingPassword}
                  className="border border-khushi-charcoal bg-khushi-charcoal px-5 py-2.5 text-xs uppercase tracking-[0.16em] text-khushi-ivory disabled:opacity-60"
                >
                  {changingPassword ? "Updating..." : "Update Password"}
                </button>
              </form>
            </section>

            <section className="border border-khushi-beige bg-khushi-white p-6">
              <p className="text-[11px] uppercase tracking-[0.22em] text-khushi-gold">
                Session Control
              </p>
              <h2 className="mt-1 font-serif text-2xl font-medium text-khushi-charcoal">
                Active Refresh Sessions ({sessions.length})
              </h2>
              {loadingSessions ? (
                <p className="mt-4 text-xs text-khushi-charcoal/70">
                  Loading sessions...
                </p>
              ) : sessions.length === 0 ? (
                <p className="mt-4 text-xs text-khushi-charcoal/70">
                  No active refresh sessions recorded.
                </p>
              ) : (
                <ul className="mt-4 space-y-2.5 text-xs">
                  {sessions.map((s) => (
                    <li
                      key={s.id}
                      className="flex flex-wrap items-center justify-between gap-2 border border-khushi-beige bg-khushi-ivory/50 p-3"
                    >
                      <div>
                        <p className="font-medium text-khushi-charcoal">
                          {s.is_current ? "Current Session" : "Signed-in Device"} ·{" "}
                          {s.ip_address || "Local Client"}
                        </p>
                        <p className="mt-0.5 text-[11px] text-khushi-charcoal/65">
                          {s.user_agent ? s.user_agent.slice(0, 60) : "Browser client"} ·
                          Expires {new Date(s.expires_at).toLocaleDateString()}
                        </p>
                      </div>
                      <button
                        type="button"
                        onClick={() => handleRevokeSession(s.id)}
                        className="border border-red-700 px-3 py-1 text-[10px] uppercase tracking-[0.14em] text-red-700 hover:bg-red-50"
                      >
                        Revoke
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
        </div>
      </main>

      <SiteFooter />
    </div>
  );
}
