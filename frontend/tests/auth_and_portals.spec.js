import { expect, test } from "@playwright/test";
import { runTestDbAction } from "./helpers/dbSeed.mjs";

test.describe("Authentication validation, portal access, and admin authorization", () => {
  test("validates registration and login forms, manages business account, and enforces admin access", async ({
    page,
  }) => {
    runTestDbAction("reset");

    await page.setViewportSize({ width: 1280, height: 900 });

    // Unauthenticated users are redirected from protected portals
    await page.goto("/account");
    await expect(page).toHaveURL(/\/auth\/login/);

    await page.goto("/account/onboarding");
    await expect(page).toHaveURL(/\/auth\/login/);

    // Registration validation
    await page.goto("/auth/register");
    await page.getByRole("button", { name: "Create Account" }).click();
    await expect(
      page.getByText("Please enter your full name (at least 2 characters).")
    ).toBeVisible();
    await expect(
      page.getByText("Please enter a valid email address.")
    ).toBeVisible();

    await page.getByLabel("Full Name").fill("Ananya Rao");
    await page.getByLabel("Email Address").fill("ananya.pw@khushi.in");
    await page.getByLabel("Password", { exact: true }).fill("Weak");
    await page.getByLabel("Confirm Password").fill("Mismatch1");
    await page.getByRole("button", { name: "Create Account" }).click();
    await expect(
      page.getByText("Password must be at least 8 characters.")
    ).toBeVisible();
    await expect(page.getByText("Passwords do not match.")).toBeVisible();

    // Valid registration redirects to /auth/login?registered=1
    await page.getByLabel("Password", { exact: true }).fill("DiamondPass1");
    await page.getByLabel("Confirm Password").fill("DiamondPass1");
    await page.getByRole("button", { name: "Create Account" }).click();
    await expect(page).toHaveURL(/\/auth\/login\?registered=1/);
    await expect(
      page.getByText("Your account has been created. Please sign in to continue.")
    ).toBeVisible();

    // Login validation & invalid credentials
    await page.getByLabel("Email Address").fill("ananya.pw@khushi.in");
    await page.getByLabel("Password").fill("WrongPassword9");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page.locator("main").getByRole("alert")).toContainText(
      /invalid email or password/i
    );

    // Valid login -> /account
    await page.getByLabel("Password").fill("DiamondPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);
    await expect(page.getByRole("heading", { name: "Ananya Rao" })).toBeVisible();

    // Session persistence: reload restores authenticated session via HttpOnly refresh cookie
    const hasSessionHint = await page.evaluate(() => ({
      hint: window.localStorage.getItem("khushi_has_session"),
      keys: Object.keys(window.localStorage),
    }));
    expect(hasSessionHint.hint).toBe("1");
    expect(hasSessionHint.keys).toEqual(["khushi_has_session"]);

    const refreshOnReloadPromise = page.waitForResponse(
      (res) =>
        res.url().endsWith("/api/v1/auth/refresh") &&
        res.request().method() === "POST"
    );
    await page.reload();
    const refreshOnReloadRes = await refreshOnReloadPromise;
    expect(refreshOnReloadRes.status()).toBe(200);
    await expect(page.getByRole("heading", { name: "Ananya Rao" })).toBeVisible();

    // Concurrent 401 calls share a single in-flight /auth/refresh request (never triggering false logout)
    let businessesForced401 = false;
    let enquiriesForced401 = false;
    let concurrentRefreshCalls = 0;
    const onRefreshReq = (req) => {
      if (req.url().endsWith("/api/v1/auth/refresh") && req.method() === "POST") {
        concurrentRefreshCalls += 1;
      }
    };
    page.on("request", onRefreshReq);

    await page.route("**/api/v1/businesses", async (route) => {
      if (!businessesForced401 && route.request().method() === "GET") {
        businessesForced401 = true;
        await route.fulfill({
          status: 401,
          contentType: "application/json",
          body: JSON.stringify({ detail: "Simulated expired JWT" }),
        });
        return;
      }
      await route.continue();
    });
    await page.route("**/api/v1/enquiries*", async (route) => {
      if (!enquiriesForced401 && route.request().method() === "GET") {
        enquiriesForced401 = true;
        await route.fulfill({
          status: 401,
          contentType: "application/json",
          body: JSON.stringify({ detail: "Simulated expired JWT" }),
        });
        return;
      }
      await route.continue();
    });

    await page.locator("header").getByRole("link", { name: "Enquiries" }).click();
    await expect(page).toHaveURL(/\/account\/enquiries/);
    await expect(
      page.getByRole("heading", { name: "My Enquiries & Quotations" })
    ).toBeVisible();
    expect(businessesForced401).toBe(true);
    expect(enquiriesForced401).toBe(true);
    expect(concurrentRefreshCalls).toBe(1);

    page.off("request", onRefreshReq);
    await page.unroute("**/api/v1/businesses");
    await page.unroute("**/api/v1/enquiries*");

    await page.locator("header").getByRole("link", { name: "Ananya Rao" }).click();
    await expect(page).toHaveURL(/\/account$/);

    // Backend Admin RBAC: non-admin receives HTTP 403 from /api/v1/admin/businesses
    const refreshPayload = await refreshOnReloadRes.json();
    const nonAdminApiRes = await page.request.get(
      "http://127.0.0.1:8001/api/v1/admin/businesses",
      {
        headers: {
          Authorization: `Bearer ${refreshPayload.access_token}`,
        },
      }
    );
    expect(nonAdminApiRes.status()).toBe(403);

    // Authenticated navigation shows Account, Onboarding, Sign Out, and hides Verifications
    const header = page.locator("header");
    await expect(header.getByRole("link", { name: "Ananya Rao" })).toBeVisible();
    await expect(header.getByRole("link", { name: "Onboarding" })).toBeVisible();
    await expect(header.getByRole("button", { name: "Sign Out" })).toBeVisible();
    await expect(
      header.getByRole("link", { name: "Verifications" })
    ).toBeHidden();

    // Create a B2B Buyer business on /account and exercise business membership operations
    await page.getByPlaceholder("Legal Business Name").fill("Rao Jewels Pvt Ltd");
    await page.getByRole("button", { name: "Create Business" }).click();
    await expect(
      page.getByText('Created business account "Rao Jewels Pvt Ltd".')
    ).toBeVisible();

    // Register a second user and add as Manager, update role to Buyer, and verify last-owner guard
    const regMemberRes = await page.request.post(
      "http://127.0.0.1:8001/api/v1/auth/register",
      {
        data: {
          email: "manager.pw@khushi.in",
          password: "ManagerPass1",
          full_name: "Meera Manager",
          role: "customer",
        },
      }
    );
    expect(regMemberRes.status()).toBe(201);

    await page.getByPlaceholder("Registered user email").fill("manager.pw@khushi.in");
    const addMemberForm = page
      .locator("form")
      .filter({ hasText: "Add Member" });
    await addMemberForm.locator("select").selectOption("manager");
    const addMemberPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/members") &&
        res.request().method() === "POST"
    );
    await addMemberForm.getByRole("button", { name: "Add Member" }).click();
    const addMemberRes = await addMemberPromise;
    expect(addMemberRes.status()).toBe(201);
    await expect(page.getByText("Meera Manager")).toBeVisible();

    // Last-owner guard: attempting to remove sole owner Ananya Rao returns 4xx and keeps row
    const ownerRow = page.locator("tr").filter({ hasText: "ananya.pw@khushi.in" });
    const removeOwnerPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/members/") &&
        res.request().method() === "DELETE"
    );
    await ownerRow.getByRole("button", { name: "Remove" }).click();
    const removeOwnerRes = await removeOwnerPromise;
    expect(removeOwnerRes.status()).toBeGreaterThanOrEqual(400);
    expect(removeOwnerRes.status()).toBeLessThan(500);
    await expect(page.locator("main").getByRole("alert")).toBeVisible();
    await expect(ownerRow).toBeVisible();

    // Demote Meera Manager -> Buyer and verify backend persistence
    const managerRow = page.locator("tr").filter({ hasText: "manager.pw@khushi.in" });
    const patchMemberPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/members/") &&
        res.request().method() === "PATCH"
    );
    await managerRow.locator("select").selectOption("buyer");
    const patchMemberRes = await patchMemberPromise;
    expect(patchMemberRes.status()).toBe(200);
    const patchMemberBody = await patchMemberRes.json();
    expect(patchMemberBody.member_role).toBe("buyer");

    await page
      .getByRole("link", { name: /Manage Onboarding & Documents/i })
      .click();
    await expect(page).toHaveURL(/\/account\/onboarding/);
    await expect(
      page.getByRole("heading", { name: "Rao Jewels Pvt Ltd" })
    ).toBeVisible();

    // Complete onboarding form and save profile
    const onboardingForm = page
      .locator("form")
      .filter({ hasText: "Business Details & Contact Information" });
    const fillOnboardingField = async (labelPattern, value) => {
      await onboardingForm
        .locator(".grid > div")
        .filter({
          has: page.locator("label", { hasText: labelPattern }),
        })
        .locator("input")
        .fill(value);
    };
    await fillOnboardingField(/^Registration Number \*$/, "CIN-U74999MH2024PTC123456");
    await fillOnboardingField(/^Tax ID \/ GSTIN \*$/, "27AABCR1234F1Z5");
    await fillOnboardingField(/^Contact Email \*$/, "compliance@raojewels.in");
    await fillOnboardingField(/^Contact Phone \*$/, "+919820012345");
    await fillOnboardingField(/^Address Line 1 \*$/, "Suite 402, Bharat Diamond Bourse");
    await fillOnboardingField(/^City \*$/, "Mumbai");
    await fillOnboardingField(/^Postal Code \*$/, "400051");

    const saveProfilePromise = page.waitForResponse(
      (res) =>
        res.url().includes("/onboarding") &&
        res.request().method() === "PATCH"
    );
    await onboardingForm.getByRole("button", { name: "Save Profile" }).click();
    const saveProfileRes = await saveProfilePromise;
    expect(saveProfileRes.status()).toBe(200);
    await expect(
      page.getByText("Business onboarding profile saved.")
    ).toBeVisible();

    // Upload a valid test PDF document via InMemoryS3Double
    const uploadSection = page
      .locator("section")
      .filter({ hasText: "Private Documents" });
    await uploadSection.locator('input[type="file"]').setInputFiles({
      name: "kyc-registration.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.from("%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"),
    });
    const uploadDocPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/documents") &&
        res.request().method() === "POST"
    );
    await uploadSection.getByRole("button", { name: "Upload Document" }).click();
    const uploadDocRes = await uploadDocPromise;
    expect(uploadDocRes.status()).toBe(201);
    await expect(
      page.getByText("Document encrypted and stored privately.")
    ).toBeVisible();
    await expect(uploadSection.getByText("kyc-registration.pdf")).toBeVisible();

    // Submit business for verification and confirm backend reflects submitted status
    const submitOnboardingPromise = page.waitForResponse(
      (res) =>
        res.url().endsWith("/onboarding/submit") &&
        res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Submit for Verification" }).click();
    const submitOnboardingRes = await submitOnboardingPromise;
    expect(submitOnboardingRes.status()).toBe(200);
    const submitPayload = await submitOnboardingRes.json();
    expect(submitPayload.onboarding_status).toBe("submitted");
    await expect(
      page.getByText("Application submitted for admin verification.")
    ).toBeVisible();

    // Non-admin is blocked on /admin/verifications
    await page.goto("/admin/verifications");
    await expect(
      page.getByRole("heading", { name: "Admin Access Required" })
    ).toBeVisible();
    await expect(
      page.getByRole("heading", { name: "Business Verification Queue" })
    ).toBeHidden();

    // Sign out revokes session (refresh cookie is invalidated)
    const logoutPromise = page.waitForResponse(
      (res) =>
        res.url().endsWith("/api/v1/auth/logout") &&
        res.request().method() === "POST"
    );
    await header.getByRole("button", { name: "Sign Out" }).click();
    const logoutRes = await logoutPromise;
    expect(logoutRes.status()).toBe(204);
    await expect(page).toHaveURL(/\/auth\/login/);

    const postLogoutRefresh = await page.request.post(
      "http://127.0.0.1:8001/api/v1/auth/refresh"
    );
    expect(postLogoutRefresh.status()).toBe(401);
    await page.goto("/account");
    await expect(page).toHaveURL(/\/auth\/login/);
  });

  test("grants admin access to /admin/verifications", async ({ page }) => {
    runTestDbAction("ensure-admin");

    await page.setViewportSize({ width: 1280, height: 900 });
    await page.goto("/auth/login");

    await page.getByLabel("Email Address").fill("admin.e2e@khushi.in");
    await page.getByLabel("Password").fill("AdminE2EPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    const header = page.locator("header");
    await expect(
      header.getByRole("link", { name: "Verifications" })
    ).toBeVisible();

    const adminListPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/admin/businesses") &&
        !res.url().includes("/review") &&
        res.request().method() === "GET"
    );
    await header.getByRole("link", { name: "Verifications" }).click();
    await expect(page).toHaveURL(/\/admin\/verifications/);
    const adminListRes = await adminListPromise;
    expect(adminListRes.status()).toBe(200);

    await expect(
      page.getByRole("heading", { name: "Business Verification Queue" })
    ).toBeVisible();

    // Submitted business from onboarding appears in queue with uploaded document
    const queueBtn = page
      .getByRole("button", { name: /Rao Jewels Pvt Ltd/i })
      .first();
    await expect(queueBtn).toBeVisible();
    await queueBtn.click();
    await expect(
      page.getByRole("heading", { name: "Rao Jewels Pvt Ltd" })
    ).toBeVisible();
    await expect(page.getByText("kyc-registration.pdf")).toBeVisible();

    // Exercise presigned document URL access via InMemoryS3Double
    const downloadUrlPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/documents/") &&
        res.url().endsWith("/download-url") &&
        res.request().method() === "GET"
    );
    const popupPromise = page.waitForEvent("popup");
    await page.getByRole("button", { name: "View Document" }).click();
    const downloadUrlRes = await downloadUrlPromise;
    expect(downloadUrlRes.status()).toBe(200);
    const downloadPayload = await downloadUrlRes.json();
    expect(downloadPayload.download_url).toContain("X-Amz-Algorithm=AWS4-HMAC-SHA256");
    const popup = await popupPromise;
    await popup.close();

    // Approve the business and verify resulting backend status
    const reviewPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/admin/businesses/") &&
        res.url().endsWith("/review") &&
        res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Approve", exact: true }).click();
    const reviewRes = await reviewPromise;
    expect(reviewRes.status()).toBe(200);
    const reviewPayload = await reviewRes.json();
    expect(reviewPayload.business.onboarding_status).toBe("approved");
    await expect(page.getByText("Application marked as approved.")).toBeVisible();

    // Filter queue by Approved to confirm persisted backend status
    const approvedListPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/admin/businesses?onboarding_status=approved") &&
        res.request().method() === "GET"
    );
    await page.getByRole("button", { name: "Approved", exact: true }).click();
    const approvedListRes = await approvedListPromise;
    expect(approvedListRes.status()).toBe(200);
    await expect(
      page.getByRole("button", { name: /Rao Jewels Pvt Ltd/i }).first()
    ).toBeVisible();
  });
});
