import { expect, test } from "@playwright/test";
import { runTestDbAction } from "./helpers/dbSeed.mjs";

test.describe("Stage 4.3: Admin Diamond Moderation UI", () => {
  test("enforces auth redirect and Admin Access Required guard on /admin/diamonds", async ({
    page,
  }) => {
    runTestDbAction("seed-supplier-inventory");
    await page.setViewportSize({ width: 1280, height: 900 });

    // Unauthenticated visitor redirects to login
    await page.goto("/admin/diamonds");
    await expect(page).toHaveURL(/\/auth\/login/);

    // Authenticated non-admin (supplier) is blocked from moderation queue
    await page.getByLabel("Email Address").fill("supplier.e2e@khushi.in");
    await page.getByLabel("Password").fill("SupE2EPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    await page.goto("/admin/diamonds");
    await expect(
      page.getByRole("heading", { name: "Admin Access Required" })
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Approve & Publish" })
    ).toBeHidden();
  });

  test("reviews submitted diamond with signed assets, enforces reject validation, supports supplier resubmit, and publishes to public catalogue", async ({
    page,
  }) => {
    runTestDbAction("seed-supplier-inventory");
    runTestDbAction("ensure-admin");
    await page.setViewportSize({ width: 1280, height: 900 });

    // 1. Supplier logs in, creates a diamond, attaches private cert + media, and submits for moderation
    await page.goto("/auth/login");
    await page.getByLabel("Email Address").fill("supplier.e2e@khushi.in");
    await page.getByLabel("Password").fill("SupE2EPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    await page.goto("/supplier/inventory/new");
    await page.getByLabel("SKU *").fill("E2E-MOD-43");
    await page.getByLabel("Diamond Category (Origin) *").selectOption("natural");
    await page
      .getByLabel("Listing Title *")
      .fill("1.90ct D IF Moderation Solitaire");
    await page.getByLabel("Shape *").selectOption("round");
    await page.getByLabel("Carat Weight *").fill("1.900");
    await page.getByLabel("Price per Carat (INR) *").fill("510000.00");

    const createPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/suppliers/businesses/") &&
        res.url().endsWith("/diamonds") &&
        res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Save as Draft" }).click();
    expect((await createPromise).status()).toBe(201);
    await expect(page).toHaveURL(/\/supplier\/inventory\/[0-9a-f-]+/);

    await page.getByLabel("Certificate Number").fill("GIA-MOD-43");
    await page.getByRole("button", { name: "Add Certificate" }).click();
    await expect(page.getByText("GIA #GIA-MOD-43")).toBeVisible();

    await page
      .getByLabel("Upload certificate file for GIA-MOD-43")
      .setInputFiles({
        name: "gia-mod-43.pdf",
        mimeType: "application/pdf",
        buffer: Buffer.from("%PDF-1.4\n%gia-mod-43"),
      });
    await page.getByRole("button", { name: "Upload File" }).click();
    await expect(page.getByText("gia-mod-43.pdf")).toBeVisible();

    await page.getByLabel("Diamond Media File").setInputFiles({
      name: "mod-stone.png",
      mimeType: "image/png",
      buffer: Buffer.concat([
        Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
        Buffer.alloc(32),
      ]),
    });
    await page.getByRole("button", { name: "Upload Media" }).click();
    await expect(page.getByText("mod-stone.png")).toBeVisible();

    const submitPromise = page.waitForResponse(
      (res) => res.url().endsWith("/submit") && res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Submit for Moderation" }).click();
    expect((await submitPromise).status()).toBe(200);
    await expect(page.getByText("Pending Review").first()).toBeVisible();

    // 2. Sign out and sign in as Admin -> inspect /admin/diamonds
    await page.locator("header").getByRole("button", { name: "Sign Out" }).click();
    await expect(page).toHaveURL(/\/auth\/login/);

    await page.getByLabel("Email Address").fill("admin.e2e@khushi.in");
    await page.getByLabel("Password").fill("AdminE2EPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    await page
      .locator("header")
      .getByRole("link", { name: "Diamond Moderation" })
      .click();
    await expect(page).toHaveURL(/\/admin\/diamonds/);
    await expect(
      page.getByRole("heading", { name: "Diamond Moderation Queue" })
    ).toBeVisible();

    // Default Pending Review queue shows the submitted diamond
    await expect(
      page.getByText("1.90ct D IF Moderation Solitaire").first()
    ).toBeVisible();

    // Test Origin tabs & Search bar
    await page
      .getByRole("button", { name: "Lab-Grown Diamond", exact: true })
      .click();
    await expect(page.getByText("No diamond listings found")).toBeVisible();

    await page
      .getByRole("button", { name: "Natural Diamond", exact: true })
      .click();
    await page.getByLabel("Search diamonds").fill("GIA-MOD-43");
    await page.getByRole("button", { name: "Search", exact: true }).click();
    await expect(
      page.getByText("1.90ct D IF Moderation Solitaire").first()
    ).toBeVisible();
    await expect(page.getByText("Supplier: Mehta Atelier").first()).toBeVisible();

    // 3. Open short-lived signed certificate & media preview URLs
    const certUrlPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/admin/diamonds/") &&
        res.url().includes("/certifications/") &&
        res.url().endsWith("/url")
    );
    const certPopupPromise = page.waitForEvent("popup");
    await page
      .getByRole("button", { name: "Open Signed Certificate" })
      .click();
    const certUrlRes = await certUrlPromise;
    expect(certUrlRes.status()).toBe(200);
    const certJson = await certUrlRes.json();
    expect(certJson.url).toContain("X-Amz-Algorithm=AWS4-HMAC-SHA256");
    await (await certPopupPromise).close();
    await expect(page.getByRole("link", { name: "Open Signed Link" })).toBeVisible();

    const mediaUrlPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/admin/diamonds/") &&
        res.url().includes("/media/") &&
        res.url().endsWith("/url")
    );
    const mediaPopupPromise = page.waitForEvent("popup");
    await page.getByRole("button", { name: "Open Signed Preview" }).click();
    const mediaUrlRes = await mediaUrlPromise;
    expect(mediaUrlRes.status()).toBe(200);
    const mediaJson = await mediaUrlRes.json();
    expect(mediaJson.url).toContain("X-Amz-Algorithm=AWS4-HMAC-SHA256");
    await (await mediaPopupPromise).close();

    // 4. Reject without reason triggers client validation, then reject with clear reason
    await page.getByRole("button", { name: "Reject Listing" }).click();
    await expect(
      page.getByText(
        "Please enter a clear rejection reason (at least 5 characters) before rejecting."
      )
    ).toBeVisible();

    await page
      .getByLabel("Moderation Reason / Decision Note")
      .fill("Please verify pavilion angle measurement and re-upload.");
    const rejectPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/admin/diamonds/") &&
        res.url().endsWith("/moderate") &&
        res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Reject Listing" }).click();
    expect((await rejectPromise).status()).toBe(200);
    await expect(page.getByText(/has been rejected/i)).toBeVisible();

    // Verify rejected stone stays hidden from public catalogue
    await page.goto("/");
    await expect(
      page
        .locator("#featured-catalogue")
        .getByText("1.90ct D IF Moderation Solitaire")
    ).toBeHidden();

    // 5. Supplier sees rejection reason, edits, and resubmits
    await page.locator("header").getByRole("button", { name: "Sign Out" }).click();
    await expect(page).toHaveURL(/\/auth\/login/);

    await page.getByLabel("Email Address").fill("supplier.e2e@khushi.in");
    await page.getByLabel("Password").fill("SupE2EPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    await page.goto("/supplier/inventory");
    const modCard = page
      .locator("article")
      .filter({ hasText: "E2E-MOD-43" });
    await modCard.getByRole("link", { name: "Edit & Manage Assets" }).click();
    await expect(
      page.getByText("Please verify pavilion angle measurement and re-upload.")
    ).toBeVisible();

    await page
      .getByLabel("Listing Title *")
      .fill("1.90ct D IF Moderation Solitaire Verified");
    const patchPromise = page.waitForResponse(
      (res) => res.url().includes("/diamonds/") && res.request().method() === "PATCH"
    );
    await page.getByRole("button", { name: "Save Changes" }).click();
    expect((await patchPromise).status()).toBe(200);

    const resubmitPromise = page.waitForResponse(
      (res) => res.url().endsWith("/submit") && res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Resubmit for Moderation" }).click();
    expect((await resubmitPromise).status()).toBe(200);

    // 6. Admin approves resubmitted listing and confirms public catalogue visibility
    await page.locator("header").getByRole("button", { name: "Sign Out" }).click();
    await expect(page).toHaveURL(/\/auth\/login/);

    await page.getByLabel("Email Address").fill("admin.e2e@khushi.in");
    await page.getByLabel("Password").fill("AdminE2EPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    await page
      .locator("header")
      .getByRole("link", { name: "Diamond Moderation" })
      .click();
    await expect(
      page.getByText("1.90ct D IF Moderation Solitaire Verified").first()
    ).toBeVisible();

    const approvePromise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/admin/diamonds/") &&
        res.url().endsWith("/moderate") &&
        res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Approve & Publish" }).click();
    const approveRes = await approvePromise;
    expect(approveRes.status()).toBe(200);
    await expect(
      page.getByText(/has been approved and published/i)
    ).toBeVisible();

    // Audit history shows admin moderation entry
    await expect(page.getByText("admin.e2e@khushi.in").first()).toBeVisible();

    // Public homepage featured catalogue now renders the newly approved stone
    await page.goto("/");
    await expect(
      page
        .locator("#featured-catalogue")
        .getByText("1.90ct D IF Moderation Solitaire Verified")
    ).toBeVisible();
  });
});
