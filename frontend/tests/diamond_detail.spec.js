import { expect, test } from "@playwright/test";
import { runTestDbAction } from "./helpers/dbSeed.mjs";

const BACKEND_API = "http://127.0.0.1:8001/api/v1";

test.describe("Stage 4.4: Public Diamond Detail Page", () => {
  test("navigates from catalogue card to /diamonds/[id], renders 4Cs/supplier/certs, and maintains responsive layout", async ({
    page,
  }) => {
    runTestDbAction("seed-catalogue");

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/");

    const natCard = page
      .locator("#featured-catalogue article")
      .filter({ hasText: "E2E-NAT-01" });
    await expect(natCard).toBeVisible();
    await natCard.getByRole("link", { name: "View Details" }).click();

    await expect(page).toHaveURL(/\/diamonds\/[0-9a-f-]+$/);
    await expect(
      page.getByRole("heading", { name: "1.52ct D VVS1 Round Brilliant" })
    ).toBeVisible();
    await expect(page.getByText(/Natural · SKU E2E-NAT-01/)).toBeVisible();
    await expect(page.getByText("Available · 1 unit")).toBeVisible();
    await expect(page.getByText("₹6,46,000.00")).toBeVisible();
    await expect(page.getByText("₹4,25,000.00")).toBeVisible();
    await expect(page.getByText("1.520 ct")).toBeVisible();
    await expect(page.getByText("Mehta Atelier").first()).toBeVisible();
    await expect(page.getByText("Mumbai BDB").first()).toBeVisible();
    await expect(page.getByText("GIA #GIA-E2E-1001")).toBeVisible();

    // Unsupported checkout/cart/enquiry workflows must not be invented
    await expect(page.getByRole("button", { name: /Buy Now|Add to Cart|Checkout/i })).toHaveCount(0);
    await expect(
      page.locator("main").getByRole("link", { name: "Register Account" })
    ).toBeVisible();
    await expect(
      page.locator("main").getByRole("link", { name: "Sign In" })
    ).toBeVisible();

    // Image preview loads cleanly and no horizontal overflow at 1440px and 375px
    const mainImages = page.locator("main img");
    const imgCount = await mainImages.count();
    expect(imgCount).toBeGreaterThan(0);
    for (let i = 0; i < imgCount; i += 1) {
      const ok = await mainImages
        .nth(i)
        .evaluate((img) => img.complete && img.naturalWidth > 0);
      expect(ok).toBe(true);
    }

    const desktopOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth
    );
    expect(desktopOverflow).toBe(false);

    await page.setViewportSize({ width: 375, height: 812 });
    const mobileOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth
    );
    expect(mobileOverflow).toBe(false);

    // Back to Catalogue link returns cleanly to homepage catalogue
    await page.getByRole("link", { name: "Back to Catalogue" }).click();
    await expect(page).toHaveURL(/\/#featured-catalogue$/);
  });

  test("opens signed assets on published detail, shows similar diamonds, and handles unavailable, 404, and 500 states", async ({
    page,
    request,
  }) => {
    runTestDbAction("seed-supplier-inventory");
    runTestDbAction("ensure-admin");

    // Sign in as pre-approved supplier & create two stones:
    // 1) A published Natural diamond with PDF cert + PNG media (so InMemoryS3Double serves real presigned URLs)
    // 2) A Draft diamond that remains hidden from public /diamonds/[id]
    const supLoginRes = await request.post(`${BACKEND_API}/auth/login`, {
      data: {
        email: "supplier.e2e@khushi.in",
        password: "SupE2EPass1",
      },
    });
    expect(supLoginRes.ok()).toBe(true);
    const supToken = (await supLoginRes.json()).access_token;

    const bizRes = await request.get(`${BACKEND_API}/businesses`, {
      headers: { Authorization: `Bearer ${supToken}` },
    });
    const bizId = (await bizRes.json())[0].id;

    const pubCreate = await request.post(
      `${BACKEND_API}/suppliers/businesses/${bizId}/diamonds`,
      {
        headers: { Authorization: `Bearer ${supToken}` },
        data: {
          sku: "E2E-DET-44",
          title: "1.95ct D VVS1 Detail Solitaire",
          description: "High-dispersion round brilliant with attached GIA dossier.",
          origin_type: "natural",
          shape: "round",
          carat: "1.950",
          color: "D",
          clarity: "VVS1",
          cut: "ideal",
          polish: "excellent",
          symmetry: "excellent",
          fluorescence: "none",
          measurements_mm: "8.01 x 8.04 x 4.92",
          table_pct: "57.0",
          depth_pct: "61.3",
          currency: "INR",
          price_per_carat: "490000.0000",
        },
      }
    );
    expect(pubCreate.status()).toBe(201);
    const pubId = (await pubCreate.json()).id;

    const certCreate = await request.post(
      `${BACKEND_API}/suppliers/businesses/${bizId}/diamonds/${pubId}/certifications`,
      {
        headers: { Authorization: `Bearer ${supToken}` },
        data: {
          lab_name: "GIA",
          certificate_number: "GIA-44-DET",
          issue_date: "2026-02-10",
          verification_url: "https://www.gia.edu/report-check?reportno=GIA-44-DET",
        },
      }
    );
    expect(certCreate.status()).toBe(201);
    const certId = (await certCreate.json()).id;

    const upCert = await request.post(
      `${BACKEND_API}/suppliers/businesses/${bizId}/diamonds/${pubId}/certifications/${certId}/file`,
      {
        headers: { Authorization: `Bearer ${supToken}` },
        multipart: {
          file: {
            name: "gia-44-det.pdf",
            mimeType: "application/pdf",
            buffer: Buffer.from("%PDF-1.4\n%detail-cert"),
          },
        },
      }
    );
    expect(upCert.status()).toBe(200);

    const upMedia = await request.post(
      `${BACKEND_API}/suppliers/businesses/${bizId}/diamonds/${pubId}/media`,
      {
        headers: { Authorization: `Bearer ${supToken}` },
        multipart: {
          media_type: "image",
          is_primary: "true",
          file: {
            name: "detail-stone.png",
            mimeType: "image/png",
            buffer: Buffer.concat([
              Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
              Buffer.alloc(32),
            ]),
          },
        },
      }
    );
    expect(upMedia.status()).toBe(201);

    expect(
      (
        await request.post(
          `${BACKEND_API}/suppliers/businesses/${bizId}/diamonds/${pubId}/submit`,
          { headers: { Authorization: `Bearer ${supToken}` } }
        )
      ).status()
    ).toBe(200);

    const draftCreate = await request.post(
      `${BACKEND_API}/suppliers/businesses/${bizId}/diamonds`,
      {
        headers: { Authorization: `Bearer ${supToken}` },
        data: {
          sku: "E2E-DRAFT-44",
          title: "Hidden Draft Diamond",
          origin_type: "natural",
          shape: "oval",
          carat: "1.400",
          color: "E",
          clarity: "VS1",
          polish: "excellent",
          symmetry: "excellent",
          fluorescence: "none",
          currency: "INR",
          price_per_carat: "250000.0000",
        },
      }
    );
    expect(draftCreate.status()).toBe(201);
    const draftId = (await draftCreate.json()).id;

    // Admin approves & publishes the first stone
    const admLoginRes = await request.post(`${BACKEND_API}/auth/login`, {
      data: {
        email: "admin.e2e@khushi.in",
        password: "AdminE2EPass1",
      },
    });
    expect(admLoginRes.ok()).toBe(true);
    const adminToken = (await admLoginRes.json()).access_token;

    const pubMod = await request.post(
      `${BACKEND_API}/admin/diamonds/${pubId}/moderate`,
      {
        headers: { Authorization: `Bearer ${adminToken}` },
        data: { decision: "published" },
      }
    );
    expect(pubMod.status()).toBe(200);

    // Visit published /diamonds/[pubId]
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.goto(`/diamonds/${pubId}`);

    await expect(
      page.getByRole("heading", { name: "1.95ct D VVS1 Detail Solitaire" })
    ).toBeVisible();
    await expect(page.getByText("8.01 x 8.04 x 4.92")).toBeVisible();
    await expect(
      page.getByRole("heading", { name: "Similar Natural Diamonds" })
    ).toBeVisible();
    await expect(
      page.getByText("1.52ct D VVS1 Round Brilliant")
    ).toBeVisible();

    // OnError fallback ensures even InMemoryS3Double localhost:9000 URL falls back cleanly to valid image
    const detailImg = page.locator("main img").first();
    await expect(detailImg).toBeVisible();
    await expect
      .poll(async () =>
        detailImg.evaluate((img) => img.complete && img.naturalWidth > 0)
      )
      .toBe(true);

    // Signed certificate & media links work on demand
    const certUrlPromise = page.waitForResponse(
      (res) =>
        res.url().includes(`/api/v1/diamonds/${pubId}/certifications/${certId}/url`) &&
        res.request().method() === "GET"
    );
    const certPopupPromise = page.waitForEvent("popup");
    await page.getByRole("button", { name: "View Signed Certificate" }).click();
    const certUrlRes = await certUrlPromise;
    expect(certUrlRes.status()).toBe(200);
    expect((await certUrlRes.json()).url).toContain("X-Amz-Algorithm=AWS4-HMAC-SHA256");
    await (await certPopupPromise).close();
    await expect(page.getByRole("link", { name: "Open Signed Link" })).toBeVisible();

    const mediaUrlPromise = page.waitForResponse(
      (res) =>
        res.url().includes(`/api/v1/diamonds/${pubId}/media/`) &&
        res.url().endsWith("/url") &&
        res.request().method() === "GET"
    );
    const mediaPopupPromise = page.waitForEvent("popup");
    await page.getByRole("button", { name: "Open Signed Preview" }).click();
    expect((await mediaUrlPromise).status()).toBe(200);
    await (await mediaPopupPromise).close();

    // Draft diamond returns clean Not Found state publicly
    await page.goto(`/diamonds/${draftId}`);
    await expect(
      page.getByRole("heading", { name: "Diamond Listing Not Found" })
    ).toBeVisible();

    // Nonexistent UUID returns clean Not Found state
    await page.goto("/diamonds/00000000-0000-0000-0000-000000000000");
    await expect(
      page.getByRole("heading", { name: "Diamond Listing Not Found" })
    ).toBeVisible();

    // Simulated backend 500 triggers Retry recovery
    let failOnce = true;
    await page.route(`**/api/v1/diamonds/${pubId}`, async (route) => {
      if (failOnce) {
        failOnce = false;
        await route.fulfill({
          status: 500,
          contentType: "application/json",
          body: JSON.stringify({ detail: "Simulated detail outage" }),
        });
      } else {
        await route.continue();
      }
    });

    await page.goto(`/diamonds/${pubId}`);
    await expect(
      page.getByRole("heading", { name: "Unable to Load Diamond Dossier" })
    ).toBeVisible();
    await page.getByRole("button", { name: "Retry" }).click();
    await expect(
      page.getByRole("heading", { name: "1.95ct D VVS1 Detail Solitaire" })
    ).toBeVisible();
  });
});
