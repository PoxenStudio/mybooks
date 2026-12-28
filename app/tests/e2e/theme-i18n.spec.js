const { test, expect } = require("@playwright/test");

function makeSession() {
    return {
        err: "ok",
        user: {
            is_admin: false,
            is_login: true,
            is_guest: false,
            nickname: "Test",
            kindle_email: "",
            avatar: "",
            language: "",
        },
        sys: {
            title: "Test",
            language: "zh",
            allow: { require_login: true, upload: true, read: true, physical_books: true },
            modules: {},
            socials: [],
            friends: [],
        },
    };
}

async function mockApi(page, responses = {}) {
    await page.route((url) => url.pathname.startsWith("/api/"), (route) => {
        const pathname = new URL(route.request().url()).pathname;
        const body = responses[pathname] || (pathname === "/api/user/info" ? makeSession() : { err: "ok" });
        return route.fulfill({
            status: 200,
            contentType: "application/json",
            body: JSON.stringify(body),
        });
    });
}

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
        page.evaluate(() => document.documentElement.style.getPropertyValue("--at-color-primary"))
    ).toBe("#123456");
    await expect.poll(() => localeAssets.includes("en.json")).toBe(true);
    await expect.poll(() => localeAssets.includes("zh.json")).toBe(true);
    expect(localeAssets).not.toContain("zh-tw.json");
    expect(localeAssets.every((locale) => ["en.json", "zh.json"].includes(locale))).toBe(true);
    await expect.poll(() => mdiFontStatuses.some((status) => status === 200)).toBe(true);
    expect(fullMdiFontRequests).toHaveLength(0);
});

test("switching appearance syncs Vuetify theme and CSS variables", async ({ page }) => {
    await mockApi(page, {
        "/api/index": { err: "ok", homepage: null },
    });

    await page.goto("/");
    await expect(page.locator(".v-application")).toBeVisible();

    await page.locator(".mdi-palette-outline").first().click();
    const themeButtons = page.locator(".appearance-menu-card .v-btn-toggle").first().locator("button");
    await themeButtons.nth(0).click();

    await expect.poll(() =>
        page.evaluate(() => document.documentElement.getAttribute("data-appearance-dark"))
    ).toBe("0");
    await expect(page.locator(".v-application")).toHaveClass(/v-theme--light/);
    await expect.poll(() =>
        page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue("--v-theme-background").trim())
    ).toBe("255,255,255");

    await themeButtons.nth(1).click();

    await expect.poll(() =>
        page.evaluate(() => document.documentElement.getAttribute("data-appearance-dark"))
    ).toBe("1");
    await expect(page.locator(".v-application")).toHaveClass(/v-theme--dark/);
    await expect.poll(() =>
        page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue("--v-theme-background").trim())
    ).toBe("25,25,25");
    await expect.poll(() =>
        page.evaluate(() => JSON.parse(localStorage.getItem("appearance_settings") || "{}").darkMode)
    ).toBe(true);
});

test("switching to zh-TW loads locale lazily and falls back to Chinese for missing keys", async ({ page }) => {
    const localeAssets = [];
    page.on("request", (request) => {
        const url = request.url().toLowerCase();
        if (url.includes("/locales/")) {
            localeAssets.push(new URL(url).pathname.split("/").pop());
        }
    });
    const book = {
        id: 12,
        title: "Fallback Book",
        authors: ["Test Author"],
        translators: [],
        category: "Cat1",
        tags: [],
        series: "",
        languages: "zh",
        publisher: "",
        pubdate: "2024-01-01",
        rating: 0,
        comments: "",
        files: [],
        book_type: 0,
        cover: "",
        state: { favorite: 0, wants: 0, read_state: 0 },
        mynexus_configured: false,
        is_owner: true,
    };
    await mockApi(page, {
        "/api/book/12": { err: "ok", book },
        "/api/categories": { err: "ok", categories: [{ name: "Cat1" }] },
        "/api/admin/settings": {
            err: "ok",
            settings: { BOOK_NAV: "", STAMP_POSITION: "bottom-right", DEVICES: [] },
            sns: [],
        },
        "/api/user/devices": { err: "ok", devices: [] },
    });

    await page.goto("/book/12");
    await expect(page.locator('[aria-label="编辑"]')).toBeVisible();
    expect(localeAssets).not.toContain("zh-tw.json");

    await page.locator(".v-app-bar button:has(.mdi-translate)").click();
    await page.locator(".language-menu__item:visible").filter({ hasText: "繁體中文" }).click();

    await expect.poll(() => localeAssets.includes("zh-tw.json")).toBe(true);
    await expect(page.locator('[aria-label="编辑"]')).toBeVisible();
    await expect(page.locator('[aria-label="common.edit"]')).toHaveCount(0);
    await expect.poll(() => page.evaluate(() => localStorage.getItem("ui_language"))).toBe("zh-TW");
});
