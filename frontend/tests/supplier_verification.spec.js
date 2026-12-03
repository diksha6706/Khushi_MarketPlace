import { expect, test } from "@playwright/test";
import { runTestDbAction } from "./helpers/dbSeed.mjs";

test.describe("Stage 4.1: Supplier Verification Portal and Admin KYC Queue", () => {
  test("enforces authentication and non-supplier restrictions on /supplier", async ({
    page,
  }) => {
    runTestDbAction("reset");
    await page.setViewportSize({ width: 1280, height: 900 });

    // Unauthenticated redirect
    await page.goto("/supplier");
    await expect(page).toHaveURL(/\/auth\/login/);

    // Register a customer (non-supplier) and verify access notice on /supplier
    await page.goto("/auth/register");
    await page.getByLabel("Full Name").fill("Meera Customer");
    await page.getByLabel("Email Address").fill("customer.41@khushi.in");
    await page.getByLabel("Password", { exact: true }).fill("DiamondPass1");
    await page.getByLabel("Confirm Password").fill("DiamondPass1");
    await page.getByRole("button", { name: "Create Account" }).click();
    await expect(page).toHaveURL(/\/auth\/login\?registered=1/);

    await page.getByLabel("Email Address").fill("customer.41@khushi.in");
    await page.getByLabel("Password").fill("DiamondPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    await page.goto("/supplier");
    await expect(
      page.getByRole("heading", { name: "Supplier Account Required" })
    ).toBeVisible();
  });

  test("completes supplier verification submit, admin rejection, resubmission, and approval lifecycle", async ({
    page,
  }) => {
    runTestDbAction("reset");
    await page.setViewportSize({ width: 1280, height: 900 });

    // 1. Register as Supplier and sign in
    await page.goto("/auth/register");
    await page.getByRole("button", { name: "Diamond Supplier" }).click();
    await page.getByLabel("Full Name").fill("Harshil Zaveri");
    await page.getByLabel("Email Address").fill("supplier.41@khushi.in");
    await page.getByLabel("Password", { exact: true }).fill("SupplierPass1");
    await page.getByLabel("Confirm Password").fill("SupplierPass1");
    await page.getByRole("button", { name: "Create Account" }).click();
    await expect(page).toHaveURL(/\/auth\/login\?registered=1/);

    await page.getByLabel("Email Address").fill("supplier.41@khushi.in");
    await page.getByLabel("Password").fill("SupplierPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    // 2. Create Supplier business on /account and navigate to /supplier
    await page
      .getByPlaceholder("Legal Business Name")
      .fill("Surat Crown Diamonds LLP");
    await page.getByRole("button", { name: "Create Business" }).click();
    await expect(
      page.getByText('Created business account "Surat Crown Diamonds LLP".')
    ).toBeVisible();

    await page
      .getByRole("link", { name: "Supplier Verification Portal" })
      .click();
    await expect(page).toHaveURL(/\/supplier\?businessId=/);
    await expect(page.getByText("Profile Not Created")).toBeVisible();

    // 3. Save Supplier Profile
    await page.getByLabel("Display Name *").fill("Surat Crown Diamonds");
    await page.getByLabel("Years in Business").fill("15");
    await page.getByLabel("Diamond Trading Hub").fill("Surat & Mumbai BDB");
    await page.getByLabel("Registration Number *").fill("LLP-AAK-4100");
    await page.getByLabel("Tax ID / GSTIN *").fill("24AABCS4100D1Z5");
    await page.getByLabel("Contact Email *").fill("compliance@suratcrown.in");
    await page.getByLabel("Contact Phone *").fill("+919825041000");
    await page.getByLabel("Address Line 1").fill("Plot 18, Mini Bazar");
    await page.getByLabel("City *").fill("Surat");

    const savePromise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/suppliers/businesses/") &&
        res.url().endsWith("/profile") &&
        res.request().method() === "PUT"
    );
    await page.getByRole("button", { name: "Save Supplier Profile" }).click();
    expect((await savePromise).status()).toBe(200);
    await expect(
      page.getByText("Supplier verification profile saved.")
    ).toBeVisible();

    // 4. Upload a KYC document, remove it, upload replacement, and submit
    const kycInput = page.getByLabel("KYC document file");
    await kycInput.setInputFiles({
      name: "draft-license.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.from("%PDF-1.4\n%draft-license"),
    });
    const up1Promise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/suppliers/businesses/") &&
        res.url().endsWith("/documents") &&
        res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Upload KYC Document" }).click();
    expect((await up1Promise).status()).toBe(201);
    await expect(page.getByText("draft-license.pdf")).toBeVisible();

    const delPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/suppliers/businesses/") &&
        res.url().includes("/documents/") &&
        res.request().method() === "DELETE"
    );
    await page.getByRole("button", { name: "Remove" }).click();
    expect((await delPromise).status()).toBe(200);
    await expect(page.getByText("KYC document removed.")).toBeVisible();

    await kycInput.setInputFiles({
      name: "trade-license-scan.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.from("%PDF-1.4\n%trade-license-v1"),
    });
    const up2Promise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/suppliers/businesses/") &&
        res.url().endsWith("/documents") &&
        res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Upload KYC Document" }).click();
    expect((await up2Promise).status()).toBe(201);

    const submitPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/suppliers/businesses/") &&
        res.url().endsWith("/submit") &&
        res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Submit for Verification" }).click();
    expect((await submitPromise).status()).toBe(200);
    await expect(page.getByText("Submitted · Pending Review")).toBeVisible();
    await expect(page.getByLabel("Display Name *")).toBeDisabled();

    // Sign out as supplier
    await page.locator("header").getByRole("button", { name: "Sign Out" }).click();
    await expect(page).toHaveURL(/\/auth\/login/);

    // 5. Admin logs in, opens Supplier KYC Queue, views KYC doc, and rejects with reason
    runTestDbAction("ensure-admin");
    await page.getByLabel("Email Address").fill("admin.e2e@khushi.in");
    await page.getByLabel("Password").fill("AdminE2EPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    await page.locator("header").getByRole("link", { name: "Verifications" }).click();
    await expect(page).toHaveURL(/\/admin\/verifications/);

    const supplierQueuePromise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/admin/suppliers") &&
        res.request().method() === "GET"
    );
    await page.getByRole("button", { name: "Supplier KYC Queue" }).click();
    expect((await supplierQueuePromise).status()).toBe(200);

    await expect(
      page.getByRole("button", { name: /Surat Crown Diamonds/i }).first()
    ).toBeVisible();
    await expect(page.getByText("trade-license-scan.pdf")).toBeVisible();

    // Exercise signed KYC URL access as admin
    const adminKycUrlPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/suppliers/documents/") &&
        res.url().endsWith("/download-url") &&
        res.request().method() === "GET"
    );
    const popupPromise = page.waitForEvent("popup");
    await page.getByRole("button", { name: "View KYC Document" }).click();
    const adminKycUrlRes = await adminKycUrlPromise;
    expect(adminKycUrlRes.status()).toBe(200);
    expect((await adminKycUrlRes.json()).download_url).toContain(
      "X-Amz-Algorithm=AWS4-HMAC-SHA256"
    );
    const popup = await popupPromise;
    await popup.close();

    // Reject requires a clear reason
    await page.getByRole("button", { name: "Reject Supplier" }).click();
    await expect(
      page.getByText(/at least 5 characters/i)
    ).toBeVisible();

    await page
      .getByPlaceholder("Status reason (required when rejecting or suspending)")
      .fill("Please upload a clearer trade license scan.");
    const rejectPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/admin/suppliers/") &&
        res.url().endsWith("/review") &&
        res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Reject Supplier" }).click();
    const rejectRes = await rejectPromise;
    expect(rejectRes.status()).toBe(200);
    expect((await rejectRes.json()).supplier.verification_status).toBe("rejected");
    await expect(page.getByText("Supplier marked as rejected.")).toBeVisible();

    await page.locator("header").getByRole("button", { name: "Sign Out" }).click();
    await expect(page).toHaveURL(/\/auth\/login/);

    // 6. Supplier sees rejection reason, updates profile + uploads new KYC, resubmits
    await page.getByLabel("Email Address").fill("supplier.41@khushi.in");
    await page.getByLabel("Password").fill("SupplierPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    await page.locator("header").getByRole("link", { name: "Supplier Portal" }).click();
    await expect(page).toHaveURL(/\/supplier/);
    await expect(
      page.getByText("Supplier Verification Rejected — Action Required")
    ).toBeVisible();
    await expect(
      page.getByText("Please upload a clearer trade license scan.")
    ).toBeVisible();

    await page.getByLabel("Display Name *").fill("Surat Crown Diamonds House");
    await page.getByRole("button", { name: "Save Supplier Profile" }).click();
    await expect(
      page.getByText("Supplier verification profile saved.")
    ).toBeVisible();

    await page.getByLabel("KYC document file").setInputFiles({
      name: "trade-license-clear.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.from("%PDF-1.4\n%trade-license-v2-clear"),
    });
    await page.getByRole("button", { name: "Upload KYC Document" }).click();
    await expect(page.getByText("trade-license-clear.pdf")).toBeVisible();

    const resubmitPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/suppliers/businesses/") &&
        res.url().endsWith("/submit") &&
        res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Resubmit for Verification" }).click();
    expect((await resubmitPromise).status()).toBe(200);
    await expect(page.getByText("Submitted · Pending Review")).toBeVisible();

    await page.locator("header").getByRole("button", { name: "Sign Out" }).click();
    await expect(page).toHaveURL(/\/auth\/login/);

    // 7. Admin approves resubmitted supplier -> supplier sees Approved locked status
    await page.getByLabel("Email Address").fill("admin.e2e@khushi.in");
    await page.getByLabel("Password").fill("AdminE2EPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    await page.locator("header").getByRole("link", { name: "Verifications" }).click();
    await page.getByRole("button", { name: "Supplier KYC Queue" }).click();
    await expect(
      page.getByRole("button", { name: /Surat Crown Diamonds House/i }).first()
    ).toBeVisible();

    const approvePromise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/admin/suppliers/") &&
        res.url().endsWith("/review") &&
        res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Approve Supplier" }).click();
    const approveRes = await approvePromise;
    expect(approveRes.status()).toBe(200);
    expect((await approveRes.json()).supplier.verification_status).toBe("approved");
    await expect(page.getByText("Supplier marked as approved.")).toBeVisible();

    await page.locator("header").getByRole("button", { name: "Sign Out" }).click();
    await expect(page).toHaveURL(/\/auth\/login/);

    await page.getByLabel("Email Address").fill("supplier.41@khushi.in");
    await page.getByLabel("Password").fill("SupplierPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await page.locator("header").getByRole("link", { name: "Supplier Portal" }).click();
    await expect(page.getByText("Locked (approved)")).toBeVisible();
    await expect(page.getByLabel("Display Name *")).toBeDisabled();
  });
});
