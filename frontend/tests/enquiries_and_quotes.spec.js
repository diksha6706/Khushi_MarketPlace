import { expect, test } from "@playwright/test";
import { runTestDbAction } from "./helpers/dbSeed.mjs";

test.describe("Stage 5.1: Enquiries & Quotes Workflow", () => {
  test("completes customer enquiry on /diamonds/[id], supplier quotation & revision, buyer acceptance, and admin oversight", async ({
    page,
  }) => {
    runTestDbAction("seed-supplier-inventory");
    runTestDbAction("ensure-admin");

    // 1. Register & sign in as customer
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.goto("/auth/register");
    await page.getByLabel("Full Name").fill("Ananya Mehta");
    await page.getByLabel("Email Address").fill("buyer.51@khushi.in");
    await page.getByLabel("Password", { exact: true }).fill("Buyer51Pass1");
    await page.getByLabel("Confirm Password").fill("Buyer51Pass1");
    await page.getByRole("button", { name: "Create Account" }).click();
    await expect(page).toHaveURL(/\/auth\/login\?registered=1/);

    await page.getByLabel("Email Address").fill("buyer.51@khushi.in");
    await page.getByLabel("Password").fill("Buyer51Pass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    // 2. Navigate from homepage card to /diamonds/[id] and submit an enquiry
    await page.goto("/");
    await page
      .locator("#featured-catalogue article")
      .filter({ hasText: "E2E-NAT-01" })
      .getByRole("link", { name: "View Details" })
      .click();
    await expect(page).toHaveURL(/\/diamonds\/[0-9a-f-]+$/);

    await page.getByRole("button", { name: "Request Enquiry / Quote" }).click();
    await page.getByLabel("Subject *").fill("Best collector quote for E2E-NAT-01");
    await page.getByLabel("Target Price / Carat (INR, Optional)").fill("410000");
    await page
      .getByLabel("Enquiry Message & Requirements *")
      .fill("Interested in immediate inspection at Mumbai BDB.");

    const createEnqPromise = page.waitForResponse(
      (res) =>
        res.url().endsWith("/api/v1/enquiries") &&
        res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Submit Enquiry" }).click();
    expect((await createEnqPromise).status()).toBe(201);
    await expect(page.getByText(/Enquiry Submitted · ENQ-/)).toBeVisible();

    await page.getByRole("link", { name: "View in My Enquiries" }).click();
    await expect(page).toHaveURL(/\/account\/enquiries/);
    await expect(
      page.getByText("Best collector quote for E2E-NAT-01").first()
    ).toBeVisible();

    // 3. Supplier logs in, navigates to /supplier/enquiries, issues v1 quote, then revises to v2
    await page.locator("header").getByRole("button", { name: "Sign Out" }).click();
    await expect(page).toHaveURL(/\/auth\/login/);

    await page.getByLabel("Email Address").fill("supplier.e2e@khushi.in");
    await page.getByLabel("Password").fill("SupE2EPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    await page.locator("header").getByRole("link", { name: "Enquiries" }).click();
    await expect(page).toHaveURL(/\/supplier\/enquiries/);
    await expect(
      page.getByText("Best collector quote for E2E-NAT-01").first()
    ).toBeVisible();

    await page.getByLabel("Quoted Price / Carat (INR) *").fill("415000");
    await page.getByLabel("Payment Terms (Optional)").fill("Wire upon inspection");
    await page
      .getByLabel("Delivery Timeline (Optional)")
      .fill("3-5 business days insured");
    await page.getByLabel("Supplier Notes (Optional)").fill("Initial quote v1.");
    await page.getByRole("button", { name: "Issue Quotation" }).click();
    await expect(page.getByText(/Quotation v1 issued/)).toBeVisible();

    // Revise to v2
    await page.getByLabel("Quoted Price / Carat (INR) *").fill("408000");
    await page
      .getByLabel("Supplier Notes (Optional)")
      .fill("Revised trade quote v2.");
    await page.getByRole("button", { name: "Issue Revised Quotation" }).click();
    await expect(page.getByText(/Quotation v2 issued/)).toBeVisible();
    await expect(page.getByText("Superseded").first()).toBeVisible();

    // 4. Customer views quote v2 on /account/enquiries and accepts it cleanly (no stock change)
    await page.locator("header").getByRole("button", { name: "Sign Out" }).click();
    await expect(page).toHaveURL(/\/auth\/login/);

    await page.getByLabel("Email Address").fill("buyer.51@khushi.in");
    await page.getByLabel("Password").fill("Buyer51Pass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    await page.locator("header").getByRole("link", { name: "Enquiries" }).click();
    await expect(page).toHaveURL(/\/account\/enquiries/);
    await expect(page.getByText("Active Supplier Quotation · v2")).toBeVisible();
    await expect(
      page.getByText(/does not reserve diamond inventory/i)
    ).toBeVisible();

    await page
      .getByLabel("Response Note (Optional)")
      .fill("Confirmed acceptance on v2 pricing.");
    const acceptPromise = page.waitForResponse(
      (res) => res.url().endsWith("/respond") && res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Accept Quotation" }).click();
    expect((await acceptPromise).status()).toBe(200);
    await expect(page.getByText(/Quotation accepted for ENQ-/)).toBeVisible();

    // Non-admin role guard check
    await page.goto("/admin/enquiries");
    await expect(
      page.getByRole("heading", { name: "Admin Access Required" })
    ).toBeVisible();

    // 5. Admin inspects /admin/enquiries and verifies quote history + audit log
    await page.locator("header").getByRole("button", { name: "Sign Out" }).click();
    await page.getByLabel("Email Address").fill("admin.e2e@khushi.in");
    await page.getByLabel("Password").fill("AdminE2EPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    await page.locator("header").getByRole("link", { name: "Enquiries" }).click();
    await expect(page).toHaveURL(/\/admin\/enquiries/);
    await expect(
      page.getByText("Best collector quote for E2E-NAT-01").first()
    ).toBeVisible();
    await expect(page.getByText("Enquiry Quotation Accepted").first()).toBeVisible();

    // Responsive check at 375px
    await page.setViewportSize({ width: 375, height: 812 });
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth
    );
    expect(overflow).toBe(false);
  });
});
