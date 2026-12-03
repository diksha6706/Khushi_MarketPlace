import { expect, test } from "@playwright/test";
import { runTestDbAction } from "./helpers/dbSeed.mjs";

test.describe("Stage 4.2: Supplier Diamond Inventory Management", () => {
  test("enforces auth and approved-supplier gate on /supplier/inventory", async ({
    page,
  }) => {
    runTestDbAction("reset");
    await page.setViewportSize({ width: 1280, height: 900 });

    await page.goto("/supplier/inventory");
    await expect(page).toHaveURL(/\/auth\/login/);

    // Register unverified supplier -> create supplier business -> blocked on inventory
    await page.goto("/auth/register");
    await page.getByRole("button", { name: "Diamond Supplier" }).click();
    await page.getByLabel("Full Name").fill("Karan Unverified");
    await page.getByLabel("Email Address").fill("unverified.42@khushi.in");
    await page.getByLabel("Password", { exact: true }).fill("SupplierPass1");
    await page.getByLabel("Confirm Password").fill("SupplierPass1");
    await page.getByRole("button", { name: "Create Account" }).click();
    await expect(page).toHaveURL(/\/auth\/login\?registered=1/);

    await page.getByLabel("Email Address").fill("unverified.42@khushi.in");
    await page.getByLabel("Password").fill("SupplierPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    await page
      .getByPlaceholder("Legal Business Name")
      .fill("Unverified Jewels LLP");
    await page.getByRole("button", { name: "Create Business" }).click();
    await expect(
      page.getByText('Created business account "Unverified Jewels LLP".')
    ).toBeVisible();

    await page.getByRole("link", { name: "Manage Diamond Inventory" }).click();
    await expect(page).toHaveURL(/\/supplier\/inventory/);
    await expect(page.getByText("Supplier Verification Required")).toBeVisible();
  });

  test("manages draft creation, editing, private media/cert uploads, rejection resubmit, and published availability toggle", async ({
    page,
  }) => {
    runTestDbAction("seed-supplier-inventory");
    await page.setViewportSize({ width: 1280, height: 900 });

    // 1. Log in as pre-approved supplier (Mehta Atelier)
    await page.goto("/auth/login");
    await page.getByLabel("Email Address").fill("supplier.e2e@khushi.in");
    await page.getByLabel("Password").fill("SupE2EPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    // Navigate to Inventory via SiteHeader
    await page.locator("header").getByRole("link", { name: "Inventory" }).click();
    await expect(page).toHaveURL(/\/supplier\/inventory/);
    await expect(page.getByText("1.52ct D VVS1 Round Brilliant")).toBeVisible();
    await expect(page.getByText("2.10ct E IF Emerald Cut")).toBeVisible();

    // Verify Natural vs Lab-Grown separation
    await page.getByRole("button", { name: "Lab-Grown", exact: true }).click();
    await expect(page.getByText("2.10ct E IF Emerald Cut")).toBeVisible();
    await expect(page.getByText("1.52ct D VVS1 Round Brilliant")).toBeHidden();

    await page.getByRole("button", { name: "Natural", exact: true }).click();
    await expect(page.getByText("1.52ct D VVS1 Round Brilliant")).toBeVisible();
    await expect(page.getByText("2.10ct E IF Emerald Cut")).toBeHidden();

    await page.getByRole("button", { name: "All Categories", exact: true }).click();

    // 2. Create a new Draft listing
    await page.getByRole("link", { name: "Add Diamond Listing" }).click();
    await expect(page).toHaveURL(/\/supplier\/inventory\/new/);

    await page.getByLabel("SKU *").fill("KH-42-NEW");
    await page.getByLabel("Diamond Category (Origin) *").selectOption("natural");
    await page.getByLabel("Listing Title *").fill("1.80ct E VVS2 Cushion");
    await page.getByLabel("Shape *").selectOption("cushion");
    await page.getByLabel("Carat Weight *").fill("1.800");
    await page.getByLabel("Price per Carat (INR) *").fill("450000.00");

    const createPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/suppliers/businesses/") &&
        res.url().endsWith("/diamonds") &&
        res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Save as Draft" }).click();
    const createRes = await createPromise;
    expect(createRes.status()).toBe(201);
    await expect(page).toHaveURL(/\/supplier\/inventory\/[0-9a-f-]+/);
    await expect(page.getByText("1.80ct E VVS2 Cushion")).toBeVisible();

    // 3. Edit title/price in Draft
    await page.getByLabel("Listing Title *").fill("1.80ct E VVS2 Cushion Cut");
    const patchPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/diamonds/") && res.request().method() === "PATCH"
    );
    await page.getByRole("button", { name: "Save Changes" }).click();
    expect((await patchPromise).status()).toBe(200);
    await expect(
      page.getByText("Diamond specifications and pricing updated.")
    ).toBeVisible();

    // 4. Add certificate + upload PDF cert + open signed cert link
    await page.getByLabel("Certificate Number").fill("GIA-42-NEW");
    const addCertPromise = page.waitForResponse(
      (res) =>
        res.url().endsWith("/certifications") &&
        res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Add Certificate" }).click();
    expect((await addCertPromise).status()).toBe(201);
    await expect(page.getByText("GIA #GIA-42-NEW")).toBeVisible();

    await page
      .getByLabel("Upload certificate file for GIA-42-NEW")
      .setInputFiles({
        name: "gia-42-new.pdf",
        mimeType: "application/pdf",
        buffer: Buffer.from("%PDF-1.4\n%gia-42-new"),
      });
    const upCertPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/certifications/") &&
        res.url().endsWith("/file") &&
        res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Upload File" }).click();
    expect((await upCertPromise).status()).toBe(200);
    await expect(page.getByText("gia-42-new.pdf")).toBeVisible();

    const certUrlPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/certifications/") &&
        res.url().endsWith("/url") &&
        res.request().method() === "GET"
    );
    const certPopupPromise = page.waitForEvent("popup");
    await page.getByRole("button", { name: "Open Signed Certificate" }).click();
    expect((await certUrlPromise).status()).toBe(200);
    const certPopup = await certPopupPromise;
    await certPopup.close();

    // 5. Upload PNG media, open signed preview, remove media, re-upload, and submit
    await page.getByLabel("Diamond Media File").setInputFiles({
      name: "stone-temp.png",
      mimeType: "image/png",
      buffer: Buffer.concat([
        Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
        Buffer.alloc(32),
      ]),
    });
    await page.getByRole("button", { name: "Upload Media" }).click();
    await expect(page.getByText("stone-temp.png")).toBeVisible();

    const delMediaPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/media/") && res.request().method() === "DELETE"
    );
    await page.getByRole("button", { name: "Remove Media" }).click();
    expect((await delMediaPromise).status()).toBe(200);
    await expect(page.getByText("Media item removed.")).toBeVisible();

    await page.getByLabel("Diamond Media File").setInputFiles({
      name: "stone-final.png",
      mimeType: "image/png",
      buffer: Buffer.concat([
        Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
        Buffer.alloc(32),
      ]),
    });
    await page.getByRole("button", { name: "Upload Media" }).click();
    await expect(page.getByText("stone-final.png")).toBeVisible();

    const mediaUrlPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/media/") &&
        res.url().endsWith("/url") &&
        res.request().method() === "GET"
    );
    const mediaPopupPromise = page.waitForEvent("popup");
    await page.getByRole("button", { name: "Open Signed Preview" }).click();
    expect((await mediaUrlPromise).status()).toBe(200);
    const mediaPopup = await mediaPopupPromise;
    await mediaPopup.close();

    const submitPromise = page.waitForResponse(
      (res) => res.url().endsWith("/submit") && res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Submit for Moderation" }).click();
    expect((await submitPromise).status()).toBe(200);
    await expect(page.getByText("Pending Review").first()).toBeVisible();
    await expect(page.getByLabel("Listing Title *")).toBeDisabled();

    // 6. Verify Rejected stone shows rejection reason and supports edit + resubmit
    await page.getByRole("link", { name: "Back to Inventory" }).click();
    await expect(
      page.getByText("Please attach higher-resolution IGI certificate PDF.")
    ).toBeVisible();
    const rejCard = page
      .locator("article")
      .filter({ hasText: "E2E-LAB-02" });
    await rejCard.getByRole("link", { name: "Edit & Manage Assets" }).click();
    await expect(
      page.getByText("Moderation Rejected — Action Required")
    ).toBeVisible();
    await page.getByRole("button", { name: "Resubmit for Moderation" }).click();
    await expect(
      page.getByText("Diamond listing submitted for admin moderation.")
    ).toBeVisible();

    // 7. Toggle availability on pre-seeded Published diamond and verify public catalogue
    await page.getByRole("link", { name: "Back to Inventory" }).click();
    const pubCard = page
      .locator("article")
      .filter({ hasText: "E2E-NAT-01" });
    const unavailPromise = page.waitForResponse(
      (res) =>
        res.url().endsWith("/availability") &&
        res.request().method() === "POST"
    );
    await pubCard.getByRole("button", { name: "Mark Unavailable" }).click();
    expect((await unavailPromise).status()).toBe(200);

    await page.goto("/");
    await expect(
      page
        .locator("#featured-catalogue")
        .getByText("1.52ct D VVS1 Round Brilliant")
    ).toBeHidden();

    await page.goto("/supplier/inventory");
    const unavailCard = page
      .locator("article")
      .filter({ hasText: "E2E-NAT-01" });
    const restorePromise = page.waitForResponse(
      (res) =>
        res.url().endsWith("/availability") &&
        res.request().method() === "POST"
    );
    await unavailCard.getByRole("button", { name: "Restore Available" }).click();
    expect((await restorePromise).status()).toBe(200);

    await page.goto("/");
    await expect(
      page
        .locator("#featured-catalogue")
        .getByText("1.52ct D VVS1 Round Brilliant")
    ).toBeVisible();
  });
});
