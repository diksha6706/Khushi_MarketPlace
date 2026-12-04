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

async function createMultiUnitDiamondViaApi(request) {
  const supLogin = await request.post(`${API_BASE}/auth/login`, {
    data: { email: "supplier.e2e@khushi.in", password: "SupE2EPass1" },
  });
  expect(supLogin.status()).toBe(200);
  const supToken = (await supLogin.json()).access_token;

  const bizRes = await request.get(`${API_BASE}/businesses`, {
    headers: { Authorization: `Bearer ${supToken}` },
  });
  expect(bizRes.status()).toBe(200);
  const bizId = (await bizRes.json())[0].id;

  const sku = `E2E-PARCEL-${Date.now().toString().slice(-4)}`;
  const dRes = await request.post(`${API_BASE}/suppliers/businesses/${bizId}/diamonds`, {
    headers: { Authorization: `Bearer ${supToken}` },
    data: {
      sku,
      title: `1.20ct E VVS2 ${sku}`,
      origin_type: "natural",
      shape: "oval",
      carat: "1.200",
      color: "E",
      clarity: "VVS2",
      cut: "excellent",
      polish: "excellent",
      symmetry: "excellent",
      fluorescence: "none",
      currency: "INR",
      price_per_carat: "350000.0000",
      quantity_available: 3,
    },
  });
  expect(dRes.status()).toBe(201);
  const diamondId = (await dRes.json()).id;

  const certRes = await request.post(
    `${API_BASE}/suppliers/businesses/${bizId}/diamonds/${diamondId}/certifications`,
    {
      headers: { Authorization: `Bearer ${supToken}` },
      data: {
        lab_name: "GIA",
        certificate_number: `GIA-${sku}`,
        issue_date: "2026-02-01",
        verification_url: `https://www.gia.edu/report-check?reportno=${sku}`,
      },
    }
  );
  expect(certRes.status()).toBe(201);

  const subRes = await request.post(
    `${API_BASE}/suppliers/businesses/${bizId}/diamonds/${diamondId}/submit`,
    { headers: { Authorization: `Bearer ${supToken}` } }
  );
  expect(subRes.status()).toBe(200);

  const admLogin = await request.post(`${API_BASE}/auth/login`, {
    data: { email: "admin.e2e@khushi.in", password: "AdminE2EPass1" },
  });
  expect(admLogin.status()).toBe(200);
  const admToken = (await admLogin.json()).access_token;

  const pubRes = await request.post(`${API_BASE}/admin/diamonds/${diamondId}/moderate`, {
    headers: { Authorization: `Bearer ${admToken}` },
    data: { decision: "published" },
  });
  expect(pubRes.status()).toBe(200);
  return { diamondId, sku };
}

test.describe("Buyer Orders, Checkout, Payments, Notifications & Sessions", () => {
  test("direct diamond Order Now -> Checkout idempotency & retry -> Payment Initiate & Reconcile -> Webhook Capture -> Order Detail, Notifications, RBAC & Password Rotation", async ({
    page,
    request,
  }) => {
    runTestDbAction("seed-supplier-inventory");
    runTestDbAction("ensure-admin");

    await page.setViewportSize({ width: 1280, height: 900 });

    // 1. Register & sign in buyer via safe ?next=/orders redirect flow
    await page.goto("/auth/register");
    await page.getByLabel("Full Name").fill("Rhea Kapoor");
    await page.getByLabel("Email Address").fill("buyer.order1@khushi.in");
    await page.getByLabel("Password", { exact: true }).fill("BuyerOrd1Pass");
    await page.getByLabel("Confirm Password").fill("BuyerOrd1Pass");
    await page.getByRole("button", { name: "Create Account" }).click();
    await expect(page).toHaveURL(/\/auth\/login\?registered=1/);

    await page.goto("/auth/login?next=%2Forders");
    await page.getByLabel("Email Address").fill("buyer.order1@khushi.in");
    await page.getByLabel("Password").fill("BuyerOrd1Pass");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/orders$/);

    await page.goto("/account");
    await expect(page.getByText(/Active Refresh Sessions/i)).toBeVisible();

    // 2. Navigate to diamond detail & click Order Now
    await page.goto("/");
    await page
      .locator("#featured-catalogue article")
      .filter({ hasText: "E2E-NAT-01" })
      .getByRole("link", { name: "View Details" })
      .click();
    await expect(page).toHaveURL(/\/diamonds\/[0-9a-f-]+$/);

    await page.getByRole("link", { name: "Order Now" }).click();
    await expect(page).toHaveURL(/\/checkout\?source=catalogue/);

    // 3. Verify checkout Idempotency-Key rotates on payload edits and stays identical across retries
    await page.getByLabel("Phone *").fill("+91 98200 12345");
    await page.getByLabel("Address Line 1 *").fill("Suite 402, Bharat Diamond Bourse");
    await page.getByLabel("City *").fill("Surat");
    await page.getByLabel("Postal Code *").fill("400051");

    const capturedIdempKeys = [];
    let failAttemptsRemaining = 2;
    await page.route("**/api/v1/orders", async (route) => {
      if (route.request().method() === "POST") {
        capturedIdempKeys.push(route.request().headers()["idempotency-key"]);
        if (failAttemptsRemaining > 0) {
          failAttemptsRemaining -= 1;
          await route.fulfill({
            status: 503,
            contentType: "application/json",
            body: JSON.stringify({ detail: "Simulated transient network outage" }),
          });
          return;
        }
      }
      await route.continue();
    });

    await page.getByRole("button", { name: "Create Order & Reserve Inventory" }).click();
    await expect(page.getByText(/Simulated transient network outage/i)).toBeVisible();

    await page.getByLabel("City *").fill("Mumbai");
    await page.getByRole("button", { name: "Create Order & Reserve Inventory" }).click();
    await expect(page.getByText(/Simulated transient network outage/i)).toBeVisible();

    const createOrderPromise = page.waitForResponse(
      (res) => res.url().endsWith("/api/v1/orders") && res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Create Order & Reserve Inventory" }).click();
    const createOrderRes = await createOrderPromise;
    expect(createOrderRes.status()).toBe(201);
    const createdOrder = await createOrderRes.json();
    await page.unroute("**/api/v1/orders");

    expect(capturedIdempKeys.length).toBe(3);
    expect(capturedIdempKeys[0]).not.toBe(capturedIdempKeys[1]);
    expect(capturedIdempKeys[1]).toBe(capturedIdempKeys[2]);

    await expect(page).toHaveURL(new RegExp(`/orders/${createdOrder.id}$`));
    await expect(page.getByText(createdOrder.order_number).first()).toBeVisible();
    await expect(page.getByText("E2E-NAT-01").first()).toBeVisible();
    await expect(page.getByText(/1\.520 ct Round/i).first()).toBeVisible();

    // 4. Initiate payment & exercise Reconcile Payment Status
    const initPayPromise = page.waitForResponse(
      (res) =>
        res.url().endsWith(`/api/v1/orders/${createdOrder.id}/payments/initiate`) &&
        res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Initiate Payment" }).click();
    const initPayRes = await initPayPromise;
    expect(initPayRes.status()).toBe(201);
    const attempt = await initPayRes.json();
    await expect(page.getByText(/Attempt #1 · Sandbox/i)).toBeVisible();

    const recPromise = page.waitForResponse(
      (res) =>
        res.url().endsWith(`/api/v1/orders/${createdOrder.id}/payments/reconcile`) &&
        res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Reconcile Payment Status" }).click();
    expect((await recPromise).status()).toBe(200);

    // 5. Simulate verified provider capture webhook -> refresh UI -> Confirm Paid state
    const { rawBody, headers } = signSandboxWebhook({
      event_id: `evt_e2e_cap_${Date.now()}`,
      event_type: "payment.captured",
      attempt_id: attempt.id,
      provider_order_id: attempt.provider_order_id,
      provider_payment_id: `sbx_pay_e2e_${Date.now()}`,
      amount: String(createdOrder.total_amount),
      currency: createdOrder.currency,
    });
    const whRes = await request.post(`${API_BASE}/payments/webhooks/sandbox`, {
      data: rawBody,
      headers,
    });
    expect(whRes.status()).toBe(200);

    await page.reload();
    await expect(page.getByText(/Order Status:\s*Confirmed/i)).toBeVisible();
    await expect(page.getByText(/Payment:\s*Captured/i)).toBeVisible();

    // 6. Verify /orders list shows order & /account/notifications shows buyer notification
    await page.goto("/orders");
    await expect(page.getByText(createdOrder.order_number)).toBeVisible();

    await page.goto("/account/notifications");
    await expect(page.getByRole("heading", { name: /Notifications/i })).toBeVisible();
    await expect(page.getByText(createdOrder.order_number).first()).toBeVisible();

    // 7. Non-customer role RBAC guard on /orders and /orders/[id]
    await page.locator("header").getByRole("button", { name: "Sign Out" }).click();
    await page.getByLabel("Email Address").fill("supplier.e2e@khushi.in");
    await page.getByLabel("Password").fill("SupE2EPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    await page.goto("/orders");
    await expect(page.getByText("Customer Account Required")).toBeVisible();
    await page.goto(`/orders/${createdOrder.id}`);
    await expect(page.getByText("Customer Account Required")).toBeVisible();

    // 8. Password rotation on /account invalidates previously issued Bearer access token
    await page.locator("header").getByRole("button", { name: "Sign Out" }).click();
    await page.goto("/auth/register");
    await page.getByLabel("Full Name").fill("Meera PwRot");
    await page.getByLabel("Email Address").fill("buyer.pwrot@khushi.in");
    await page.getByLabel("Password", { exact: true }).fill("PwRotOld1");
    await page.getByLabel("Confirm Password").fill("PwRotOld1");
    await page.getByRole("button", { name: "Create Account" }).click();
    await expect(page).toHaveURL(/\/auth\/login\?registered=1/);

    const loginPromise = page.waitForResponse(
      (res) => res.url().endsWith("/api/v1/auth/login") && res.request().method() === "POST"
    );
    await page.getByLabel("Email Address").fill("buyer.pwrot@khushi.in");
    await page.getByLabel("Password").fill("PwRotOld1");
    await page.getByRole("button", { name: "Sign In" }).click();
    const oldToken = (await (await loginPromise).json()).access_token;
    await expect(page).toHaveURL(/\/account$/);

    await page.getByLabel("Current Password").fill("PwRotOld1");
    await page.getByLabel("New Password").fill("PwRotNew2!");
    await page.getByRole("button", { name: "Update Password" }).click();
    await expect(page).toHaveURL(/\/auth\/login$/);

    const oldMeRes = await request.get(`${API_BASE}/auth/me`, {
      headers: { Authorization: `Bearer ${oldToken}` },
    });
    expect(oldMeRes.status()).toBe(401);
  });

  test("multi-quantity quotation Proceed to Checkout -> syncs quantity -> unpaid order cancellation releases reservation", async ({
    page,
    request,
  }) => {
    runTestDbAction("seed-supplier-inventory");
    runTestDbAction("ensure-admin");

    await page.setViewportSize({ width: 1280, height: 900 });
    const parcel = await createMultiUnitDiamondViaApi(request);

    // 1. Register buyer and submit enquiry with quantity 2 on E2E-PARCEL
    await page.goto("/auth/register");
    await page.getByLabel("Full Name").fill("Kabir Shah");
    await page.getByLabel("Email Address").fill("buyer.quote@khushi.in");
    await page.getByLabel("Password", { exact: true }).fill("BuyerQuote1");
    await page.getByLabel("Confirm Password").fill("BuyerQuote1");
    await page.getByRole("button", { name: "Create Account" }).click();
    await expect(page).toHaveURL(/\/auth\/login\?registered=1/);

    await page.getByLabel("Email Address").fill("buyer.quote@khushi.in");
    await page.getByLabel("Password").fill("BuyerQuote1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(page).toHaveURL(/\/account$/);

    await page.goto(`/diamonds/${parcel.diamondId}`);
    await page.getByRole("button", { name: "Request Enquiry / Quote" }).click();
    await page.getByLabel(/Requested Quantity/i).fill("2");
    await page.getByLabel("Subject *").fill("Multi-Unit Quote Checkout Test");
    await page
      .getByLabel("Enquiry Message & Requirements *")
      .fill("Requesting trade quotation for 2 parcel stones before checkout.");
    await page.getByRole("button", { name: "Submit Enquiry" }).click();
    await expect(page.getByText(/Enquiry Submitted · ENQ-/)).toBeVisible();

    // 2. Supplier quotes
    await page.locator("header").getByRole("button", { name: "Sign Out" }).click();
    await page.getByLabel("Email Address").fill("supplier.e2e@khushi.in");
    await page.getByLabel("Password").fill("SupE2EPass1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await page.locator("header").getByRole("link", { name: "Enquiries" }).click();
    await expect(page.getByText("Multi-Unit Quote Checkout Test").first()).toBeVisible();
    await page.getByLabel("Quoted Price / Carat (INR) *").fill("340000");
    await page.getByRole("button", { name: "Issue Quotation" }).click();
    await expect(page.getByText(/Quotation v1 issued/)).toBeVisible();

    // 3. Buyer accepts quotation and clicks Proceed to Checkout
    await page.locator("header").getByRole("button", { name: "Sign Out" }).click();
    await page.getByLabel("Email Address").fill("buyer.quote@khushi.in");
    await page.getByLabel("Password").fill("BuyerQuote1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await page.locator("header").getByRole("link", { name: "Enquiries" }).click();
    await page.getByRole("button", { name: "Accept Quotation" }).click();
    await expect(page.getByRole("link", { name: "Proceed to Checkout" })).toBeVisible();
    await page.getByRole("link", { name: "Proceed to Checkout" }).click();
    await expect(page).toHaveURL(/\/checkout\?source=quotation/);
    await expect(page.getByText("Quantity: 2")).toBeVisible();

    // 4. Create unpaid order with synced quantity=2 then cancel it
    await page.getByLabel("Phone *").fill("+91 98200 54321");
    await page.getByLabel("Address Line 1 *").fill("Opera House Suite 12");
    await page.getByLabel("City *").fill("Mumbai");
    await page.getByLabel("Postal Code *").fill("400004");
    const quoteOrderPromise = page.waitForResponse(
      (res) => res.url().endsWith("/api/v1/orders") && res.request().method() === "POST"
    );
    await page.getByRole("button", { name: "Create Order & Reserve Inventory" }).click();
    const quoteOrderRes = await quoteOrderPromise;
    expect(quoteOrderRes.status()).toBe(201);
    expect(quoteOrderRes.request().postDataJSON().items[0].quantity).toBe(2);
    await expect(page).toHaveURL(/\/orders\/[0-9a-f-]+$/);
    await expect(page.getByText(/Qty 2/i).first()).toBeVisible();

    await page.getByLabel("Cancel Unpaid Order").fill("Changed acquisition timeline.");
    await page.getByRole("button", { name: "Cancel Order" }).click();
    await expect(page.getByText(/Order Status:\s*Cancelled/i)).toBeVisible();
  });
});
