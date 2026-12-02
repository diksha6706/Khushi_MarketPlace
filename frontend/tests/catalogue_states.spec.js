import { expect, test } from "@playwright/test";
import { runTestDbAction } from "./helpers/dbSeed.mjs";

test.describe("Featured catalogue states and category/origin filtering", () => {
  test("displays loading skeleton, empty state, and error recovery state", async ({
    page,
  }) => {
    runTestDbAction("reset");

    // 1. Loading state via delayed response
    await page.route("**/api/v1/diamonds**", async (route) => {
      await new Promise((r) => setTimeout(r, 600));
      await route.continue();
    });

    await page.goto("/");
    const catalogue = page.locator("#featured-catalogue");
    await expect(
      catalogue.locator(".bg-khushi-beige\\/50").first()
    ).toBeVisible();

    // 2. Resolves to honest empty state with zero fake stones
    await expect(
      catalogue.getByText(
        "Verified diamond listings will appear here once published."
      )
    ).toBeVisible();

    await page.unroute("**/api/v1/diamonds**");

    // 3. Error state and retry recovery
    let failOnce = true;
    await page.route("**/api/v1/diamonds**", async (route) => {
      if (failOnce) {
        failOnce = false;
        await route.fulfill({
          status: 500,
          contentType: "application/json",
          body: JSON.stringify({ detail: "Simulated catalogue outage" }),
        });
      } else {
        await route.continue();
      }
    });

    await page.reload();
    await expect(
      catalogue.getByText("Catalogue Connection Unavailable")
    ).toBeVisible();

    await catalogue.getByRole("button", { name: "Retry Catalogue Sync" }).click();
    await expect(
      catalogue.getByText(
        "Verified diamond listings will appear here once published."
      )
    ).toBeVisible();
  });

  test("renders populated published diamonds and filters by category and origin", async ({
    page,
  }) => {
    runTestDbAction("seed-catalogue");

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/");

    const catalogue = page.locator("#featured-catalogue");
    await expect(
      catalogue.getByText("1.52ct D VVS1 Round Brilliant")
    ).toBeVisible();
    await expect(catalogue.getByText("2.10ct E IF Emerald Cut")).toBeVisible();
    await expect(catalogue.getByText("GIA #GIA-E2E-1001")).toBeVisible();
    await expect(catalogue.getByText("IGI #IGI-E2E-2002")).toBeVisible();

    // Fallback preview images load cleanly even without S3 media rows
    const cardImages = catalogue.locator("article img");
    await expect(cardImages).toHaveCount(2);
    for (let i = 0; i < 2; i += 1) {
      const loaded = await cardImages
        .nth(i)
        .evaluate((img) => img.complete && img.naturalWidth > 0);
      expect(loaded).toBe(true);
    }

    // Filter by Lab-Grown via catalogue tabs
    await catalogue.getByRole("button", { name: "Lab-Grown", exact: true }).click();
    await expect(catalogue.getByText("2.10ct E IF Emerald Cut")).toBeVisible();
    await expect(
      catalogue.getByText("1.52ct D VVS1 Round Brilliant")
    ).toBeHidden();

    // Filter by Natural via OriginShowcase CTA
    await page
      .locator("#origins")
      .getByRole("button", { name: "Filter Natural Stones" })
      .click();
    await expect(
      catalogue.getByText("1.52ct D VVS1 Round Brilliant")
    ).toBeVisible();
    await expect(catalogue.getByText("2.10ct E IF Emerald Cut")).toBeHidden();

    // Reset filters, then filter by Emerald shape in CategoryShowcase
    await catalogue.getByRole("button", { name: "Reset" }).click();
    await expect(catalogue.getByText("2.10ct E IF Emerald Cut")).toBeVisible();

    await page
      .locator("#categories")
      .getByRole("button", { name: /Emerald/i })
      .click();
    await expect(catalogue.getByText("2.10ct E IF Emerald Cut")).toBeVisible();
    await expect(
      catalogue.getByText("1.52ct D VVS1 Round Brilliant")
    ).toBeHidden();

    await page
      .locator("#categories")
      .getByRole("button", { name: "Clear Shape Filter" })
      .click();
    await expect(
      catalogue.getByText("1.52ct D VVS1 Round Brilliant")
    ).toBeVisible();
  });
});
