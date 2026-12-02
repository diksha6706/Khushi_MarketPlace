import { expect, test } from "@playwright/test";
import { runTestDbAction } from "./helpers/dbSeed.mjs";

test.describe("Homepage rendering, navigation, hero slider, and responsive layout", () => {
  test.beforeEach(() => {
    runTestDbAction("reset");
  });

  test("renders all major luxury sections, live health badge, and valid images", async ({
    page,
  }) => {
    const consoleErrors = [];
    page.on("pageerror", (err) => {
      consoleErrors.push(err.message);
    });
    page.on("console", (msg) => {
      if (msg.type() === "error") {
        const url = msg.location()?.url || "";
        const text = msg.text();
        const isExpectedUnauthRefresh =
          url.endsWith("/api/v1/auth/refresh") &&
          text.includes("401 (Unauthorized)");
        if (!isExpectedUnauthRefresh) {
          consoleErrors.push(`${text} (${url})`);
        }
      }
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/");

    await expect(page.locator("#hero")).toBeVisible();
    await expect(page.locator("#categories")).toBeVisible();
    await expect(page.locator("#origins")).toBeVisible();
    await expect(page.locator("#featured-catalogue")).toBeVisible();
    await expect(page.locator("#collections")).toBeVisible();
    await expect(page.locator("#why-khushi")).toBeVisible();
    await expect(page.locator("#trade-exchange")).toBeVisible();
    await expect(page.locator("footer")).toBeVisible();

    await expect(
      page.getByText(/API Healthy · PostgreSQL connected · INR/i)
    ).toBeVisible();

    // Scroll through sections so lazy-loaded Next.js images load, then verify every image is valid
    const imgs = page.locator("main img");
    const imgCount = await imgs.count();
    expect(imgCount).toBeGreaterThan(0);
    for (let i = 0; i < imgCount; i += 1) {
      const img = imgs.nth(i);
      await img.scrollIntoViewIfNeeded();
      await expect
        .poll(
          async () =>
            img.evaluate((el) => el.complete && el.naturalWidth > 0),
          { timeout: 5000 }
        )
        .toBe(true);
    }

    expect(consoleErrors).toEqual([]);
  });

  test("supports desktop navigation, mobile drawer, and zero overflow across 375px, 768px, and 1440px", async ({
    page,
  }) => {
    const viewports = [
      { width: 375, height: 812, mobileDrawerExpected: true },
      { width: 768, height: 1024, mobileDrawerExpected: false },
      { width: 1440, height: 900, mobileDrawerExpected: false },
    ];

    for (const vp of viewports) {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.goto("/");

      const hasHorizontalOverflow = await page.evaluate(
        () => document.documentElement.scrollWidth > window.innerWidth
      );
      expect(hasHorizontalOverflow).toBe(false);

      const menuBtn = page.getByRole("button", {
        name: /open navigation menu/i,
      });

      if (vp.mobileDrawerExpected) {
        await expect(menuBtn).toBeVisible();
        await menuBtn.click();
        const drawer = page.locator("#khushi-mobile-nav");
        await expect(drawer).toBeVisible();
        await expect(drawer.getByRole("link", { name: "Categories" })).toBeVisible();
        await expect(drawer.getByRole("link", { name: "Sign In" })).toBeVisible();
        await expect(drawer.getByRole("link", { name: "Register" })).toBeVisible();

        await page
          .getByRole("button", { name: /close navigation menu/i })
          .click();
        await expect(drawer).toBeHidden();
      } else {
        await expect(menuBtn).toBeHidden();
        await expect(
          page.getByRole("link", { name: "Sign In" }).first()
        ).toBeVisible();
        await expect(
          page.getByRole("link", { name: "Register" }).first()
        ).toBeVisible();
      }
    }
  });

  test("hero slider supports manual controls, keyboard arrows, and prefers-reduced-motion", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/");

    const hero = page.locator("#hero");
    const heading = hero.locator("h1");
    await expect(heading).toContainText(
      "Quiet brilliance, sourced directly from verified diamond houses."
    );

    // Click next slide button
    await hero.getByRole("button", { name: "Next editorial slide" }).click();
    await expect(heading).toContainText(
      "Built for fine jewellers and discerning diamond houses."
    );

    // Click third tab dot directly
    await hero.getByRole("tab", { name: /Slide 3 of 3/i }).click();
    await expect(heading).toContainText(
      "Every diamond backed by multi-certificate custody."
    );
    await expect(
      hero.getByRole("tab", { name: /Slide 3 of 3/i })
    ).toHaveAttribute("aria-selected", "true");

    // Keyboard ArrowLeft navigates back to Slide 2
    await hero.getByRole("tab", { name: /Slide 3 of 3/i }).press("ArrowLeft");
    await expect(heading).toContainText(
      "Built for fine jewellers and discerning diamond houses."
    );

    // Verify prefers-reduced-motion disables transitions
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.reload();
    const slideContainer = hero.locator("div.absolute.inset-0").first();
    const transitionStyles = await slideContainer.evaluate((el) => {
      const cs = window.getComputedStyle(el);
      return {
        property: cs.transitionProperty,
        duration: cs.transitionDuration,
      };
    });
    expect(transitionStyles.property).toBe("none");
    expect(transitionStyles.duration).toBe("0s");
  });
});
