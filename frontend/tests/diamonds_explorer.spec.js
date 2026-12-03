import { expect, test } from "@playwright/test";
import { runTestDbAction } from "./helpers/dbSeed.mjs";

const BACKEND_API = "http://127.0.0.1:8001/api/v1";

async function seedDiversePublishedCatalogue(request) {
  runTestDbAction("seed-supplier-inventory");
  runTestDbAction("ensure-admin");

  const supLogin = await request.post(`${BACKEND_API}/auth/login`, {
    data: { email: "supplier.e2e@khushi.in", password: "SupE2EPass1" },
  });
  expect(supLogin.ok()).toBe(true);
  const supToken = (await supLogin.json()).access_token;

  const bizRes = await request.get(`${BACKEND_API}/businesses`, {
    headers: { Authorization: `Bearer ${supToken}` },
  });
  const bizId = (await bizRes.json())[0].id;

  const admLogin = await request.post(`${BACKEND_API}/auth/login`, {
    data: { email: "admin.e2e@khushi.in", password: "AdminE2EPass1" },
  });
  expect(admLogin.ok()).toBe(true);
  const adminToken = (await admLogin.json()).access_token;

  // Create 1 unpublished Draft stone (must remain hidden on /diamonds)
  const draftRes = await request.post(
    `${BACKEND_API}/suppliers/businesses/${bizId}/diamonds`,
    {
      headers: { Authorization: `Bearer ${supToken}` },
      data: {
        sku: "EXP-DRAFT-99",
        title: "Hidden Explorer Draft Diamond",
        origin_type: "natural",
        shape: "round",
        carat: "1.500",
        color: "D",
        clarity: "IF",
        cut: "ideal",
        polish: "excellent",
        symmetry: "excellent",
        fluorescence: "none",
        currency: "INR",
        price_per_carat: "500000.0000",
      },
    }
  );
  expect(draftRes.status()).toBe(201);

  const specs = [
    {
      sku: "EXP-LAB-OVAL",
      title: "2.20ct E IF Lab-Grown Oval",
      origin_type: "lab_grown",
      shape: "oval",
      carat: "2.200",
      color: "E",
      clarity: "IF",
      cut: "excellent",
      polish: "excellent",
      symmetry: "excellent",
      fluorescence: "faint",
      price_per_carat: "100000.0000",
      certifications: [{ lab_name: "IGI", certificate_number: "IGI-EXP-OVAL" }],
    },
    {
      sku: "EXP-LAB-EMERALD",
      title: "2.50ct F VVS1 Lab Emerald",
      origin_type: "lab_grown",
      shape: "emerald",
      carat: "2.500",
      color: "F",
      clarity: "VVS1",
      cut: "excellent",
      polish: "excellent",
      symmetry: "very_good",
      fluorescence: "none",
      price_per_carat: "110000.0000",
      certifications: [{ lab_name: "IGI", certificate_number: "IGI-EXP-EMER" }],
    },
    {
      sku: "EXP-NAT-PRINCESS",
      title: "1.10ct G VS1 Natural Princess",
      origin_type: "natural",
      shape: "princess",
      carat: "1.100",
      color: "G",
      clarity: "VS1",
      cut: "very_good",
      polish: "excellent",
      symmetry: "excellent",
      fluorescence: "medium",
      price_per_carat: "280000.0000",
      certifications: [{ lab_name: "HRD", certificate_number: "HRD-EXP-PRIN" }],
    },
    {
      sku: "EXP-NAT-FL",
      title: "3.00ct D FL Natural Cushion",
      origin_type: "natural",
      shape: "cushion",
      carat: "3.000",
      color: "D",
      clarity: "FL",
      cut: "ideal",
      polish: "excellent",
      symmetry: "excellent",
      fluorescence: "none",
      price_per_carat: "700000.0000",
      certifications: [{ lab_name: "GIA", certificate_number: "GIA-EXP-CUSH" }],
    },
  ];

  // Add 9 more published stones so total published = 1 (seeded E2E-NAT-01) + 4 + 9 = 14 (2 pages at 12/page)
  for (let i = 1; i <= 9; i += 1) {
    specs.push({
      sku: `EXP-BATCH-${i}`,
      title: `0.${70 + i}ct H VS2 Round Parcel ${i}`,
      origin_type: i % 2 === 0 ? "lab_grown" : "natural",
      shape: "round",
      carat: `0.${70 + i}0`,
      color: "H",
      clarity: "VS2",
      cut: "excellent",
      polish: "excellent",
      symmetry: "excellent",
      fluorescence: "none",
      price_per_carat: `${100000 + i * 10000}.0000`,
      certifications: [{ lab_name: "GIA", certificate_number: `GIA-BATCH-${i}` }],
    });
  }

  for (const spec of specs) {
    const createRes = await request.post(
      `${BACKEND_API}/suppliers/businesses/${bizId}/diamonds`,
      {
        headers: { Authorization: `Bearer ${supToken}` },
        data: { currency: "INR", ...spec },
      }
    );
    expect(createRes.status()).toBe(201);
    const diamondId = (await createRes.json()).id;

    const subRes = await request.post(
      `${BACKEND_API}/suppliers/businesses/${bizId}/diamonds/${diamondId}/submit`,
      { headers: { Authorization: `Bearer ${supToken}` } }
    );
    expect(subRes.status()).toBe(200);

    const modRes = await request.post(
      `${BACKEND_API}/admin/diamonds/${diamondId}/moderate`,
      {
        headers: { Authorization: `Bearer ${adminToken}` },
        data: { decision: "published" },
      }
    );
    expect(modRes.status()).toBe(200);
  }
}

test.describe("Stage 4.5: Full Public Diamond Search & Filter Explorer", () => {
  test("supports combined 4Cs, lab, carat/price ranges, search, URL sync, reload, and browser Back/Forward", async ({
    page,
    request,
  }) => {
    await seedDiversePublishedCatalogue(request);
    await page.setViewportSize({ width: 1440, height: 900 });

    // Navigate from homepage FeaturedCatalogue CTA -> /diamonds
    await page.goto("/");
    await page.getByRole("link", { name: "Explore Full Catalogue" }).click();
    await expect(page).toHaveURL(/\/diamonds$/);

    await expect(page.getByText("14 published diamonds found")).toBeVisible();
    await expect(page.getByText("Hidden Explorer Draft Diamond")).toBeHidden();
    await expect(page.getByText("E2E-LAB-02")).toBeHidden();

    // 1. Origin filter -> Lab-Grown Diamond
    await page
      .getByRole("button", { name: "Lab-Grown Diamond", exact: true })
      .click();
    await expect(page).toHaveURL(/origin_type=lab_grown/);
    await expect(page.getByText("2.20ct E IF Lab-Grown Oval")).toBeVisible();
    await expect(page.getByText("3.00ct D FL Natural Cushion")).toBeHidden();

    // 2. Multi-shape selection (Oval + Emerald) + 4Cs + Fluorescence + Laboratory
    await page.getByRole("button", { name: "Oval", exact: true }).click();
    await page.getByRole("button", { name: "Emerald", exact: true }).click();
    await expect(page).toHaveURL(/shape=oval.*shape=emerald/);
    await expect(page.getByText("2.20ct E IF Lab-Grown Oval")).toBeVisible();
    await expect(page.getByText("2.50ct F VVS1 Lab Emerald")).toBeVisible();

    await page.getByRole("button", { name: "E", exact: true }).click();
    await page.getByRole("button", { name: "IF", exact: true }).click();
    await page.getByRole("button", { name: "Faint", exact: true }).click();
    await page.getByRole("button", { name: "IGI", exact: true }).click();
    await page
      .locator("fieldset", { hasText: "Cut Grade" })
      .getByRole("button", { name: "Excellent", exact: true })
      .click();
    await page
      .locator("fieldset", { hasText: "Polish" })
      .getByRole("button", { name: "Excellent", exact: true })
      .click();
    await page
      .locator("fieldset", { hasText: "Symmetry" })
      .getByRole("button", { name: "Excellent", exact: true })
      .click();

    await expect(page.getByText("1 published diamond found")).toBeVisible();
    await expect(page.getByText("2.20ct E IF Lab-Grown Oval")).toBeVisible();

    // 3. Invalid carat range validation
    await page.getByLabel("Min Carat").fill("4.00");
    await page.getByLabel("Max Carat").fill("1.00");
    await page.getByRole("button", { name: "Apply Ranges" }).click();
    await expect(
      page.getByText("Minimum carat cannot exceed maximum carat.")
    ).toBeVisible();

    // Valid carat & price bounds + certificate number search
    await page.getByLabel("Min Carat").fill("1.80");
    await page.getByLabel("Max Carat").fill("2.60");
    await page.getByLabel("Min Price").fill("150000");
    await page.getByLabel("Max Price").fill("300000");
    await page.getByLabel("Search diamonds").fill("IGI-EXP-OVAL");
    await page.getByRole("button", { name: "Apply Ranges" }).click();

    await expect(page).toHaveURL(/min_carat=1\.80/);
    await expect(page).toHaveURL(/q=IGI-EXP-OVAL/);
    await expect(page.getByText("2.20ct E IF Lab-Grown Oval")).toBeVisible();

    // 4. Reload preserves exact URL filter state & results
    await page.reload();
    await expect(page.getByText("1 published diamond found")).toBeVisible();
    await expect(page.getByText("2.20ct E IF Lab-Grown Oval")).toBeVisible();
    await expect(page.getByLabel("Search diamonds")).toHaveValue("IGI-EXP-OVAL");

    // 5. Clear all filters, then verify Browser Back restores filtered state and Forward restores unfiltered state
    await page.getByRole("button", { name: "Reset All" }).click();
    await expect(page).toHaveURL(/\/diamonds$/);
    await expect(page.getByText("14 published diamonds found")).toBeVisible();

    await page.goBack();
    await expect(page).toHaveURL(/q=IGI-EXP-OVAL/);
    await expect(page.getByText("1 published diamond found")).toBeVisible();
    await expect(page.getByText("2.20ct E IF Lab-Grown Oval")).toBeVisible();

    await page.goForward();
    await expect(page).toHaveURL(/\/diamonds$/);
    await expect(page.getByText("14 published diamonds found")).toBeVisible();
  });

  test("handles sorting, pagination, loading/empty/error states, card navigation, and responsive layout", async ({
    page,
    request,
  }) => {
    await seedDiversePublishedCatalogue(request);

    // 1. Loading skeleton + error + Retry recovery
    let failOnce = true;
    await page.route("**/api/v1/diamonds**", async (route) => {
      if (failOnce) {
        failOnce = false;
        await new Promise((r) => setTimeout(r, 300));
        await route.fulfill({
          status: 500,
          contentType: "application/json",
          body: JSON.stringify({ detail: "Simulated explorer outage" }),
        });
      } else {
        await route.continue();
      }
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/diamonds");

    await expect(
      page.getByText("Catalogue Connection Unavailable")
    ).toBeVisible();
    await page.getByRole("button", { name: "Retry" }).click();
    await expect(page.getByText("14 published diamonds found")).toBeVisible();
    await page.unroute("**/api/v1/diamonds**");

    // 2. Pagination: Page 1 of 2 -> Next -> Page 2 of 2
    await expect(page.getByText("Page 1 of 2", { exact: true })).toBeVisible();
    await expect(page.locator("article")).toHaveCount(12);
    await page.getByRole("button", { name: "Next", exact: true }).click();
    await expect(page).toHaveURL(/page=2/);
    await expect(page.getByText("Page 2 of 2", { exact: true })).toBeVisible();
    await expect(page.locator("article")).toHaveCount(2);

    // 3. Sorting resets page=1 and sorts accurately (price_desc puts 3.00ct D FL Cushion @ 21L first)
    await page.getByLabel("Sort By").selectOption("price_desc");
    await expect(page).toHaveURL(/sort_by=price_desc/);
    await expect(page).not.toHaveURL(/page=2/);
    await expect(page.locator("article").first()).toContainText(
      "3.00ct D FL Natural Cushion"
    );

    // 4. Empty state + clear filters
    await page.getByLabel("Search diamonds").fill("NO-MATCH-9999");
    await page.getByRole("button", { name: "Search", exact: true }).click();
    await expect(
      page.getByText("No published diamonds match the selected filters.")
    ).toBeVisible();
    await page.getByRole("button", { name: "Clear All Filters" }).click();
    await expect(page.getByText("14 published diamonds found")).toBeVisible();

    // 5. Responsive layout across 1440px, 768px, and 375px + valid images
    for (const vp of [
      { width: 1440, height: 900, expectToggle: false },
      { width: 768, height: 1024, expectToggle: true },
      { width: 375, height: 812, expectToggle: true },
    ]) {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      const hasOverflow = await page.evaluate(
        () => document.documentElement.scrollWidth > window.innerWidth
      );
      expect(hasOverflow).toBe(false);

      const filterToggle = page.getByRole("button", { name: /Filters/i });
      if (vp.expectToggle) {
        await expect(filterToggle).toBeVisible();
      } else {
        await expect(filterToggle).toBeHidden();
      }
    }

    const cardImgs = page.locator("main article img");
    const count = await cardImgs.count();
    expect(count).toBeGreaterThan(0);
    for (let i = 0; i < Math.min(count, 4); i += 1) {
      const ok = await cardImgs
        .nth(i)
        .evaluate((img) => img.complete && img.naturalWidth > 0);
      expect(ok).toBe(true);
    }

    // 6. Change Per Page to 24 so all 14 stones render on Page 1, then navigate via E2E-NAT-01 -> /diamonds/[id]
    await page.getByLabel("Per Page").selectOption("24");
    await expect(page).toHaveURL(/page_size=24/);
    await expect(page.locator("article")).toHaveCount(14);

    await page
      .locator("article")
      .filter({ hasText: "E2E-NAT-01" })
      .getByRole("link", { name: "View Details" })
      .click();
    await expect(page).toHaveURL(/\/diamonds\/[0-9a-f-]+$/);
    await expect(
      page.getByRole("heading", { name: "1.52ct D VVS1 Round Brilliant" })
    ).toBeVisible();
  });
});
