import { expect, test } from "@playwright/test";
import crypto from "crypto";
import { runTestDbAction } from "./helpers/dbSeed.mjs";

const SANDBOX_WEBHOOK_SECRET = "khushi_dev_only_sandbox_webhook_secret_32chars";
const API_BASE = "http://127.0.0.1:8001/api/v1";

function signSandboxWebhook(payloadObj) {
  const rawBody = JSON.stringify(payloadObj);
  const ts = Math.floor(Date.now() / 1000);
  const digest = crypto
    .createHmac("sha256", SANDBOX_WEBHOOK_SECRET)
    .update(`${ts}.${rawBody}`, "utf8")
    .digest("hex");
  return {
    rawBody,
    headers: {
      "Content-Type": "application/json",
      "X-Khushi-Signature": `t=${ts},v1=${digest}`,
      "X-Khushi-Timestamp": String(ts),
    },
  };
}

test.describe("Stage 5.2.3: Supplier Fulfilment & Admin Finance Settlement Portals", () => {
  test("full lifecycle from capture -> supplier fulfilment -> admin trial balance -> settlement batch approval & payout -> supplier earnings update", async ({
    page,
    request,
  }) => {
    test.setTimeout(90000);
    runTestDbAction("seed-supplier-inventory");
    runTestDbAction("ensure-admin");

    await page.setViewportSize({ width: 1280, height: 900 });

    // 1. Register & checkout via browser, initiate payment & capture via verified webhook
    await page.goto("/auth/register");
    await page.getByLabel("Full Name").fill("Vikram Sett");
    await page.getByLabel("Email Address").fill("buyer.settle@khushi.in");
    await page.getByLabel("Password", { exact: true }).fill("BuyerSettle1");
    await page.getByLabel("Confirm Password").fill("BuyerSettle1");
    await page.getByRole("button", { name: "Create Account" }).click();
    await expect(page).toHaveURL(/\/auth\/login\?registered=1/);

    await page.getByLabel("Email Address").fill("buyer.settle@khushi.in");
    await page.getByLabel("Password").fill("BuyerSettle1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    await page.goto("/");
    await page
      .locator("#featured-catalogue article")
      .filter({ hasText: "E2E-NAT-01" })
      .getByRole("link", { name: "View Details" })
      .click();
    await page.getByRole("link", { name: "Order Now" }).click();

    await page.getByLabel("Phone *").fill("+91 98200 77777");
    await page.getByLabel("Address Line 1 *").fill("Bandra West Vault 9");
    await page.getByLabel("City *").fill("Mumbai");
    await page.getByLabel("Postal Code *").fill("400050");

    const createOrderPromise = page.waitForResponse(
      (res) => res.url().endsWith("/api/v1/orders") && res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Create Order & Reserve Inventory" }).click();
    const createdOrder = await (await createOrderPromise).json();

    const initPayPromise = page.waitForResponse(
      (res) =>
        res.url().endsWith(`/api/v1/orders/${createdOrder.id}/payments/initiate`) &&
        res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Initiate Payment" }).click();
    const attempt = await (await initPayPromise).json();

    const { rawBody, headers } = signSandboxWebhook({
      event_id: `evt_e2e_settle_${Date.now()}`,
      event_type: "payment.captured",
      attempt_id: attempt.id,
      provider_order_id: attempt.provider_order_id,
      provider_payment_id: `sbx_pay_e2e_s_${Date.now()}`,
      amount: String(createdOrder.total_amount),
      currency: createdOrder.currency,
    });
    expect(
      (
        await request.post(`${API_BASE}/payments/webhooks/sandbox`, {
          data: rawBody,
          headers,
        })
      ).status()
    ).toBe(200);

    // 2. Supplier advances sub-order through Confirmed -> Packed -> Shipped -> Delivered -> Completed
    await page.locator("header").getByRole("button", { name: "Sign Out" }).click();
    await page.getByLabel("Email Address").fill("supplier.e2e@khushi.in");
    await page.getByLabel("Password").fill("SupE2EPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    await page.locator("header").getByRole("link", { name: "Orders" }).click();
    await expect(page).toHaveURL(/\/supplier\/orders/);
    await expect(page.getByText(createdOrder.order_number)).toBeVisible();
    await expect(page.getByText(/E2E-NAT-01 · 1\.520 ct Round/i).first()).toBeVisible();

    await page.getByRole("button", { name: "Mark Confirmed" }).click();
    await expect(page.getByRole("button", { name: "Mark Packed" })).toBeVisible();

    await page.getByRole("button", { name: "Mark Packed" }).click();
    await expect(
      page.getByPlaceholder(/Armored Carrier/i)
    ).toBeVisible();

    await page.getByPlaceholder(/Armored Carrier/i).fill("Malca-Amit Armored");
    await page.getByPlaceholder(/Tracking Number/i).fill("MA-E2E-7788");
    await page.getByRole("button", { name: "Mark Shipped" }).click();
    await expect(page.getByRole("button", { name: "Mark Delivered" })).toBeVisible();

    await page.getByRole("button", { name: "Mark Delivered" }).click();
    await expect(page.getByRole("button", { name: "Mark Completed" })).toBeVisible();

    await page.getByRole("button", { name: "Mark Completed" }).click();
    await expect(page.getByText(/Fulfilment:\s*Completed/i)).toBeVisible();

    // Check supplier earnings & settlements before payout + non-admin RBAC guard
    await page.goto("/supplier/settlements");
    await expect(page.getByText(/Available Payable Balance/i)).toBeVisible();
    await expect(page.getByText(`${createdOrder.order_number}-01`)).toBeVisible();

    await page.goto("/admin/finance");
    await expect(page.getByText("Administrator Access Required")).toBeVisible();

    // 3. Admin checks /admin hub (role filter + emails), /admin/orders (detail panel), and settles payout in /admin/finance
    await page.locator("header").getByRole("button", { name: "Sign Out" }).click();
    await page.getByLabel("Email Address").fill("admin.e2e@khushi.in");
    await page.getByLabel("Password").fill("AdminE2EPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    await page.goto("/admin");
    await expect(page.getByText(/KHUSHI Admin Governance Hub/i)).toBeVisible();
    await expect(page.getByText(/Captured GMV/i)).toBeVisible();
    await page.getByRole("button", { name: /Users & B2B Customers/i }).click();
    const roleFilterPromise = page.waitForResponse(
      (res) => res.url().includes("/api/v1/admin/users") && res.url().includes("role=customer")
    );
    await page.getByRole("button", { name: /^customer$/i }).click();
    expect((await roleFilterPromise).status()).toBe(200);
    await page.getByRole("button", { name: /Email Delivery Audit/i }).click();
    await expect(page.getByText(/Email Delivery Audit Log/i)).toBeVisible();
    await page.getByRole("button", { name: /Audit Logs/i }).click();
    await expect(page.getByText(/Platform Audit Log Trail/i)).toBeVisible();

    await page.goto("/admin/orders");
    await expect(page.getByText(createdOrder.order_number).first()).toBeVisible();
    await page
      .locator("button")
      .filter({ hasText: createdOrder.order_number })
      .first()
      .click();
    await expect(page.getByText(/Selected Order Payment & Sub-Order Detail/i)).toBeVisible();
    await expect(page.getByText(/Payment:\s*Captured/i).first()).toBeVisible();
    await expect(page.getByText(/Attempt #1 · Sandbox · Captured/i)).toBeVisible();
    await expect(page.getByText(/Pay Ref:\s*sbx_pay_e2e_s_/i)).toBeVisible();

    await page.goto("/admin/finance");
    await expect(
      page.getByText(/Trial Balance Verified \(Debits = Credits\)/i)
    ).toBeVisible();
    await expect(page.getByText(`${createdOrder.order_number}-01`).first()).toBeVisible();
    await expect(page.getByText(/2\.50%/).first()).toBeVisible();
    await expect(page.getByText(/Gross ₹6,46,000\.00/).first()).toBeVisible();
    await expect(page.getByText(/Comm ₹16,150\.00/).first()).toBeVisible();

    // Update global default commission rule + export CSV
    await page.getByPlaceholder("Decimal fraction e.g. 0.0250").fill("0.0300");
    await page.getByPlaceholder("Governance notes...").fill("E2E global rate verification");
    const commPromise = page.waitForResponse(
      (res) =>
        res.url().endsWith("/api/v1/admin/finance/commissions") &&
        res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Save Rule" }).click();
    expect((await commPromise).status()).toBe(201);
    await expect(page.getByText("Commission configuration rule activated.")).toBeVisible();

    const downloadPromise = page.waitForEvent("download");
    await page.getByRole("button", { name: "Export Trial Balance CSV" }).click();
    const download = await downloadPromise;
    expect(download.suggestedFilename()).toMatch(/\.csv$/i);

    // Select eligible delivered sub-order & create settlement batch
    await page.locator('input[type="checkbox"]').first().check();
    await page.getByRole("button", { name: "Create Settlement Batch" }).click();
    await expect(page.getByRole("button", { name: "Approve" }).first()).toBeVisible();

    await page.getByRole("button", { name: "Approve" }).first().click();
    await expect(
      page.getByRole("button", { name: "Process Payout" }).first()
    ).toBeVisible();

    await page.getByPlaceholder("Bank / UTR Ref").first().fill("UTR-E2E-9001");
    await page.getByRole("button", { name: "Process Payout" }).first().click();
    await expect(page.getByText(/Settled/i).first()).toBeVisible();

    // 4. Supplier refreshes /supplier/settlements and confirms settled batch visible
    await page.locator("header").getByRole("button", { name: "Sign Out" }).click();
    await page.getByLabel("Email Address").fill("supplier.e2e@khushi.in");
    await page.getByLabel("Password").fill("SupE2EPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);
    await page.goto("/supplier/settlements");
    await expect(page.getByText(/UTR-E2E-9001/)).toBeVisible();
  });
});
