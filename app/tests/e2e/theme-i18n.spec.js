const { test, expect } = require("@playwright/test");

test("loads the selected locale with Chinese fallback and applies cached appearance before render", async ({ page }) => {
    const localeAssets = [];
    const mdiFontStatuses = [];
    const fullMdiFontRequests = [];
    page.on("request", (request) => {
        const url = request.url().toLowerCase();
        if (url.includes("/locales/")) {
            localeAssets.push(new URL(url).pathname.split("/").pop());
        }
        if (url.includes("materialdesignicons-webfont.woff2")) {
            fullMdiFontRequests.push(url);
        }
    });
    page.on("response", (response) => {
        if (response.url().toLowerCase().includes("materialdesignicons-subset")) {
            mdiFontStatuses.push(response.status());
        }
    });
    await page.addInitScript(() => {
        localStorage.setItem("ui_language", "en");
        localStorage.setItem(
            "appearance_settings",
            JSON.stringify({ v: 1, darkMode: false, accent: "#123456" })
        );
    });

    await page.goto("/login/");

    await expect(page.locator(".login-card")).toBeVisible();
    await expect(page.locator("#password-label")).toBeVisible();
    await expect.poll(() =>
        page.evaluate(() => document.documentElement.getAttribute("data-appearance-dark"))
    ).toBe("0");
    await expect.poll(() =>
        page.evaluate(() => document.documentElement.style.getPropertyValue("--primary-color"))
    ).toBe("#123456");
    await expect.poll(() => localeAssets.includes("en.json")).toBe(true);
    await expect.poll(() => localeAssets.includes("zh.json")).toBe(true);
    expect(localeAssets).not.toContain("zh-tw.json");
    expect(localeAssets.every((locale) => ["en.json", "zh.json"].includes(locale))).toBe(true);
    await expect.poll(() => mdiFontStatuses.some((status) => status === 200)).toBe(true);
    expect(fullMdiFontRequests).toHaveLength(0);
});
