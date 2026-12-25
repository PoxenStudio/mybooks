const { test, expect } = require("@playwright/test");

function makeSession({ isLogin = true, isAdmin = false, language = "zh" } = {}) {
    return {
        err: "ok",
        user: {
            is_admin: isAdmin,
            is_login: isLogin,
            is_guest: false,
            nickname: "Test",
            username: "Test",
            email: "test@example.com",
            avatar: "",
            language,
        },
        sys: {
            title: "Test",
            language,
            allow: { require_login: true, upload: true, read: true, physical_books: true },
            modules: { physical: true, ai: true, shared_reading: true },
            socials: [],
            friends: [],
            sidebar_items: [],
            siteUrl: "",
        },
    };
}

function makeBook(id, overrides = {}) {
    return {
        id,
        title: "Book " + id,
        authors: ["Test Author"],
        translators: [],
        tags: [],
        series: "",
        languages: "zh",
        publisher: "",
        pubdate: "",
        rating: 0,
        comments: "",
        files: [{ format: "EPUB", size: 2048 }],
        category: "Cat1",
        book_type: 0,
        thumb: "",
        img: "",
        state: { favorite: 0, wants: 0, read_state: 0 },
        mynexus_configured: false,
        ...overrides,
    };
}

function baseResponses() {
    const book = makeBook(12, {
        is_owner: true,
        comments: "<p>简介</p>",
        audios: { count: 0, files: [], status: "ok" },
    });
    return {
        "/api/index": { err: "ok", homepage: null },
        "/api/library/stats": { err: "ok", stats: { total_books: 6, ebook_count: 6, physical_count: 0, month_new: 0 } },
        "/api/index/home": {
            err: "ok",
            random_books: [makeBook(1), makeBook(3)],
            new_books: [makeBook(2, { reason: { type: "popular", value: 10 } })],
            social_recommend_books: [],
        },
        "/api/all": { err: "ok", title: "全部图书", books: [makeBook(1)], total: 1 },
        "/api/categories": { err: "ok", categories: [] },
        "/api/admin/settings": { err: "ok", settings: { BOOK_NAV: "", STAMP_POSITION: "bottom-right", DEVICES: [], STAMP_ENABLED: false }, sns: [] },
        "/api/book/12": { err: "ok", book },
        "/api/user/devices": { err: "ok", devices: [] },
        "/api/user/history": { err: "ok", books: [] },
        "/api/reading/stats": { err: "ok", stats: {} },
        "/api/user/reading_stats": { err: "ok", stats: {} },
        "/api/user/reading_leaderboard": { err: "ok", list: [] },
        "/api/audio/12": { err: "ok", files: [], count: 0 },
        "/api/toolbox/epub_beautify/bg_meta": { err: "ok", backgrounds: [] },
        "/api/user/vip": { err: "ok" },
    };
}

async function mockApi(page, responses = {}, session = makeSession()) {
    await page.route((url) => url.pathname.startsWith("/api/"), (route) => {
        const pathname = new URL(route.request().url()).pathname;
        const body = responses[pathname] || (pathname === "/api/user/info" ? session : { err: "ok" });
        return route.fulfill({
            status: 200,
            contentType: "application/json",
            body: JSON.stringify(body),
        });
    });
}

function storedAppearance(dark) {
    return JSON.stringify({
        v: 1,
        darkMode: dark,
        accent: "#1976D2",
        radius: "8px",
        background: "default",
        sidebarIconMode: "multi",
        sidebarIconColor: null,
    });
}

const LEGACY_VARS = [
    "--ds-canvas",
    "--ds-surface",
    "--ds-hairline",
    "--ds-ink",
    "--primary-color",
    "--ds-primary-text",
    "--app-radius",
    "--app-dialog-radius",
    "--app-nav-bg",
    "--app-nav-fg",
    "--dot-color",
    "--app-sidebar-icon",
];

test("tokens provide light and dark values and leave legacy variables unused", async ({ page }) => {
    await mockApi(page, baseResponses());
    await page.addInitScript((value) => {
        if (!localStorage.getItem("appearance_settings")) localStorage.setItem("appearance_settings", value);
    }, storedAppearance(false));
    await page.goto("/");
    await expect(page.locator(".v-application")).toBeVisible();

    const light = await page.evaluate((legacy) => {
        const cs = getComputedStyle(document.documentElement);
        const names = [
            "--at-bg-page",
            "--at-bg-surface",
            "--at-bg-subtle",
            "--at-border",
            "--at-text-primary",
            "--at-text-body",
            "--at-text-secondary",
            "--at-color-primary",
            "--at-color-primary-text",
            "--at-radius-control",
            "--at-radius-card",
            "--at-radius-dialog",
            "--at-shadow-dialog",
            "--at-font-family",
        ];
        const values = {};
        names.forEach((name) => { values[name] = cs.getPropertyValue(name).trim(); });
        const legacyValues = {};
        legacy.forEach((name) => { legacyValues[name] = cs.getPropertyValue(name).trim(); });
        return { values, legacyValues };
    }, LEGACY_VARS);

    expect(light.values["--at-bg-page"]).toBe("#ffffff");
    expect(light.values["--at-bg-surface"]).toBe("#ffffff");
    expect(light.values["--at-bg-subtle"]).toBe("#f6f5f4");
    expect(light.values["--at-border"]).toBe("#e5e3df");
    expect(light.values["--at-text-primary"]).toBe("#1a1a1a");
    expect(light.values["--at-text-body"]).toBe("#37352f");
    expect(light.values["--at-text-secondary"]).toBe("#5d5b54");
    expect(light.values["--at-color-primary"]).toBe("#1976d2");
    expect(light.values["--at-color-primary-text"]).toBe("#1976d2");
    expect(light.values["--at-radius-control"]).toBe("8px");
    expect(light.values["--at-radius-card"]).not.toBe("");
    expect(light.values["--at-radius-dialog"]).not.toBe("");
    expect(light.values["--at-shadow-dialog"]).not.toBe("");
    expect(light.values["--at-font-family"]).toContain("Inter");
    LEGACY_VARS.forEach((name) => expect(light.legacyValues[name]).toBe(""));

    await page.evaluate(() => {
        const raw = JSON.parse(localStorage.getItem("appearance_settings"));
        raw.darkMode = true;
        localStorage.setItem("appearance_settings", JSON.stringify(raw));
    });
    await page.reload();
    await expect(page.locator(".v-application")).toBeVisible();

    const dark = await page.evaluate(() => {
        const cs = getComputedStyle(document.documentElement);
        return {
            page: cs.getPropertyValue("--at-bg-page").trim(),
            surface: cs.getPropertyValue("--at-bg-surface").trim(),
            subtle: cs.getPropertyValue("--at-bg-subtle").trim(),
            border: cs.getPropertyValue("--at-border").trim(),
            primary: cs.getPropertyValue("--at-text-primary").trim(),
            body: cs.getPropertyValue("--at-text-body").trim(),
            secondary: cs.getPropertyValue("--at-text-secondary").trim(),
            primaryText: cs.getPropertyValue("--at-color-primary-text").trim(),
        };
    });

    expect(dark.page).toBe("#191919");
    expect(dark.surface).toBe("#202020");
    expect(dark.subtle).toBe("#202020");
    expect(dark.border).toBe("rgba(255, 255, 255, 0.11)");
    expect(dark.primary).toBe("#ededed");
    expect(dark.body).toBe("#d4d4d4");
    expect(dark.secondary).toBe("#b5b2ab");
    expect(dark.primaryText).not.toBe("#1976d2");
});

test("radius setting maps controls, cards and dialogs", async ({ page }) => {
    await mockApi(page, baseResponses());
    await page.addInitScript((value) => {
        if (!localStorage.getItem("appearance_settings")) localStorage.setItem("appearance_settings", value);
    }, storedAppearance(false));
    await page.goto("/");
    await expect(page.locator(".v-application")).toBeVisible();

    const card = page.locator(".book-list-card .v-card").first();
    await expect(card).toBeVisible();
    await expect.poll(() => card.evaluate((el) => getComputedStyle(el).borderRadius)).toBe("12px");

    await page.locator(".mdi-palette-outline").first().click();
    const radiusToggle = page.locator(".appearance-menu-card .appearance-menu-body > div").nth(4).locator(".v-btn-toggle button");
    await radiusToggle.nth(3).click();

    await expect.poll(() => page.evaluate(() => document.documentElement.style.getPropertyValue("--at-radius-control"))).toBe("16px");
    await expect.poll(() => card.evaluate((el) => getComputedStyle(el).borderRadius)).toBe("20px");
});

test("appearance panel updates tokens, theme and posts the unchanged payload", async ({ page }) => {
    const posted = [];
    const deleted = [];
    await page.route((url) => url.pathname.startsWith("/api/"), (route) => {
        const pathname = new URL(route.request().url()).pathname;
        if (pathname === "/api/user/appearance") {
            if (route.request().method() === "POST") posted.push(route.request().postDataJSON());
            if (route.request().method() === "DELETE") deleted.push(true);
            return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ err: "ok" }) });
        }
        const body = baseResponses()[pathname] || (pathname === "/api/user/info" ? makeSession() : { err: "ok" });
        return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
    });
    await page.addInitScript((value) => {
        if (!localStorage.getItem("appearance_settings")) localStorage.setItem("appearance_settings", value);
    }, storedAppearance(true));
    await page.goto("/");
    await expect(page.locator(".v-application")).toBeVisible();

    await page.locator(".mdi-palette-outline").first().click();
    const sections = page.locator(".appearance-menu-card .appearance-menu-body > div");

    await sections.nth(0).locator(".v-btn-toggle button").nth(0).click();
    await expect.poll(() => page.evaluate(() => document.documentElement.getAttribute("data-appearance-dark"))).toBe("0");
    await expect(page.locator(".v-application")).toHaveClass(/v-theme--light/);

    await sections.nth(1).locator(".color-swatch").nth(1).click();
    await expect.poll(() => page.evaluate(() => document.documentElement.style.getPropertyValue("--at-color-primary"))).toBe("#e91e63");
    await expect.poll(() => page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue("--at-color-primary-text").trim())).toBe("#e91e63");

    await sections.nth(2).locator(".color-swatch").nth(1).click();
    await expect.poll(() => page.evaluate(() => document.documentElement.style.getPropertyValue("--at-color-nav-bg"))).toBe("#0f172a");

    await sections.nth(3).locator(".v-btn-toggle button").nth(1).click();
    await expect.poll(() => page.evaluate(() => document.documentElement.getAttribute("data-sidebar-icon"))).toBe("theme");
    await expect.poll(() => page.evaluate(() => document.documentElement.style.getPropertyValue("--at-sidebar-icon-color"))).toBe("#e91e63");

    await sections.nth(4).locator(".v-btn-toggle button").nth(2).click();
    await expect.poll(() => page.evaluate(() => document.documentElement.style.getPropertyValue("--at-radius-control"))).toBe("8px");

    const backgroundButtons = sections.nth(5).locator(".bg-name-grid .v-btn");
    await expect(backgroundButtons).toHaveCount(12);
    await backgroundButtons.nth(1).click();
    await expect.poll(() => page.evaluate(() => document.documentElement.getAttribute("data-bg-pattern"))).toBe("cross");
    await expect.poll(() => page.evaluate(() => getComputedStyle(document.querySelector(".v-application")).backgroundImage)).toContain("radial-gradient");

    await expect.poll(() => posted.length, { timeout: 5000 }).toBeGreaterThan(0);
    const payload = posted[posted.length - 1];
    expect(Object.keys(payload).sort()).toEqual([
        "accent",
        "background",
        "brandColor",
        "darkMode",
        "radius",
        "sidebarIconColor",
        "sidebarIconMode",
        "v",
    ]);
    expect(payload.accent).toBe("#e91e63");
    expect(payload.brandColor).toBe("#0f172a");
    expect(payload.darkMode).toBe(false);
    expect(payload.background).toBe("cross");
    expect(payload.sidebarIconMode).toBe("theme");

    await page.reload();
    await expect(page.locator(".v-application")).toBeVisible();
    const persisted = await page.evaluate(() => ({
        dark: document.documentElement.getAttribute("data-appearance-dark"),
        pattern: document.documentElement.getAttribute("data-bg-pattern"),
        primary: document.documentElement.style.getPropertyValue("--at-color-primary"),
        nav: document.documentElement.style.getPropertyValue("--at-color-nav-bg"),
        radius: document.documentElement.style.getPropertyValue("--at-radius-control"),
    }));
    expect(persisted).toEqual({ dark: "0", pattern: "cross", primary: "#e91e63", nav: "#0f172a", radius: "8px" });

    await page.locator(".mdi-palette-outline").first().click();
    await page.locator(".appearance-menu-card .sync-block .v-btn").last().click();
    await expect.poll(() => deleted.length, { timeout: 5000 }).toBeGreaterThan(0);
    await expect.poll(() => page.evaluate(() => localStorage.getItem("appearance_settings"))).toBeNull();
    await expect.poll(() => page.evaluate(() => document.documentElement.getAttribute("data-bg-pattern"))).toBe("default");
    await expect.poll(() => page.evaluate(() => document.documentElement.style.getPropertyValue("--at-color-primary"))).toBe("#1976d2");
});

test("home layout keeps header, drawer and card geometry", async ({ page }) => {
    await mockApi(page, baseResponses());
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.addInitScript(() => {
        localStorage.setItem("appearance_settings", JSON.stringify({ v: 1, darkMode: false, accent: "#1976D2", radius: "8px", background: "default", sidebarIconMode: "multi" }));
    });
    await page.goto("/");
    await expect(page.locator(".v-application")).toBeVisible();
    await expect(page.locator(".book-card .v-card").first()).toBeVisible();
    await page.waitForTimeout(1000);

    const metrics = await page.evaluate(() => {
        const rect = (selector) => {
            const el = document.querySelector(selector);
            if (!el) return null;
            const box = el.getBoundingClientRect();
            return { x: Math.round(box.x), y: Math.round(box.y), w: Math.round(box.width), h: Math.round(box.height) };
        };
        return {
            header: rect(".v-app-bar"),
            drawer: rect(".v-navigation-drawer"),
            title: rect(".v-toolbar-title"),
            cards: Array.from(document.querySelectorAll(".book-card")).slice(0, 2).map((el) => {
                const box = el.getBoundingClientRect();
                return { x: Math.round(box.x), y: Math.round(box.y), w: Math.round(box.width), h: Math.round(box.height) };
            }),
        };
    });

    expect(metrics.header).toEqual({ x: 0, y: 0, w: 1440, h: 48 });
    expect(metrics.drawer).toEqual({ x: 0, y: 56, w: 64, h: 844 });
    expect(metrics.title.x).toBeGreaterThanOrEqual(60);
    expect(metrics.title.x).toBeLessThanOrEqual(64);
    expect(metrics.cards).toHaveLength(2);
    expect(metrics.cards[0].x).toBeGreaterThanOrEqual(87);
    expect(metrics.cards[0].x).toBeLessThanOrEqual(89);
    expect(metrics.cards[0].y).toBeGreaterThanOrEqual(169);
    expect(metrics.cards[0].y).toBeLessThanOrEqual(171);
    expect(metrics.cards[0].w).toBeGreaterThanOrEqual(110);
    expect(metrics.cards[0].w).toBeLessThanOrEqual(112);
    expect(metrics.cards[0].h).toBeGreaterThanOrEqual(146);
    expect(metrics.cards[0].h).toBeLessThanOrEqual(148);
});

function contrastScript() {
    const parse = (value) => {
        const match = value.match(/rgba?\(([^)]+)\)/);
        if (!match) return null;
        const parts = match[1].split(",").map((item) => parseFloat(item));
        return { r: parts[0], g: parts[1], b: parts[2], a: parts.length > 3 ? parts[3] : 1 };
    };
    const luminance = ({ r, g, b }) => {
        const linear = [r, g, b].map((channel) => {
            const c = channel / 255;
            return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
        });
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
    };
    const ratio = (a, b) => {
        const l1 = luminance(a);
        const l2 = luminance(b);
        return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
    };
    const resolveBackground = (el) => {
        let node = el;
        while (node && node.nodeType === 1) {
            const bg = parse(getComputedStyle(node).backgroundColor);
            if (bg && bg.a >= 0.99) return bg;
            node = node.parentElement;
        }
        return { r: 255, g: 255, b: 255, a: 1 };
    };
    const selectors = ["h1", "h2", "h3", ".v-toolbar-title", ".v-card-title", ".text-body-1", ".text-body-2", ".text-caption", "p"];
    const results = [];
    selectors.forEach((selector) => {
        const el = Array.from(document.querySelectorAll(selector)).find((node) => {
            const rect = node.getBoundingClientRect();
            return rect.width > 0 && rect.height > 0 && node.textContent.trim().length > 0;
        });
        if (!el) return;
        const style = getComputedStyle(el);
        const fg = parse(style.color);
        if (!fg) return;
        const bg = resolveBackground(el);
        const size = parseFloat(style.fontSize);
        const weight = parseInt(style.fontWeight, 10) || 400;
        const large = size >= 24 || (size >= 18.66 && weight >= 700);
        results.push({
            selector,
            text: el.textContent.trim().slice(0, 24),
            fg: style.color,
            bg: `rgb(${bg.r}, ${bg.g}, ${bg.b})`,
            ratio: ratio(fg, bg),
            threshold: large ? 3 : 4.5,
        });
    });
    return results;
}

const MATRIX_PAGES = ["/", "/all", "/book/12", "/history", "/audio/12", "/admin/settings", "/toolbox/epub_beautify"];

test("components adopt design sizing and surfaces", async ({ page }) => {
    await mockApi(page, baseResponses());
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.addInitScript((value) => localStorage.setItem("appearance_settings", value), storedAppearance(false));

    await page.goto("/");
    await expect(page.locator(".book-list-card .v-card").first()).toBeVisible();

    const card = await page.locator(".book-list-card .v-card").first().evaluate((el) => {
        const cs = getComputedStyle(el);
        return { border: cs.borderTopWidth + " " + cs.borderTopStyle + " " + cs.borderTopColor, shadow: cs.boxShadow, radius: cs.borderRadius };
    });
    expect(card.border).toBe("1px solid rgb(229, 227, 223)");
    expect(card.shadow).not.toBe("none");
    expect(card.radius).toBe("12px");

    await page.goto("/login/");
    await expect(page.locator(".v-field").first()).toBeVisible();
    const fieldHeight = await page.locator(".v-field").first().evaluate((el) => Math.round(el.getBoundingClientRect().height));
    expect(fieldHeight).toBe(52);
    await page.goto("/book/12");
    await expect(page.locator(".v-chip.v-chip--size-default").first()).toBeVisible();
    const chipHeight = await page.locator(".v-chip.v-chip--size-default").first().evaluate((el) => Math.round(el.getBoundingClientRect().height));
    expect(chipHeight).toBe(30);

    const actionButton = await page.getByRole("button", { name: "管理" }).first().evaluate((el) => {
        const cs = getComputedStyle(el);
        return { height: Math.round(el.getBoundingClientRect().height), padding: [cs.paddingTop, cs.paddingRight, cs.paddingBottom, cs.paddingLeft].join(" ") };
    });
    expect(actionButton).toEqual({ height: 30, padding: "0px 16px 0px 16px" });

    await page.locator(".v-toolbar .v-btn").filter({ hasText: "管理" }).first().click();
    await page.locator(".v-overlay .v-list-item").filter({ hasText: "删除" }).first().click();
    const dialog = page.locator(".v-dialog .v-overlay__content > .v-card").first();
    await expect(dialog).toBeVisible();
    const dialogStyle = await dialog.evaluate((el) => {
        const cs = getComputedStyle(el);
        return { radius: cs.borderRadius, shadow: cs.boxShadow };
    });
    expect(dialogStyle.radius).toBe("12px");
    expect(dialogStyle.shadow).not.toBe("none");
});

for (const dark of [false, true]) {
    test(`theme matrix keeps readable contrast (${dark ? "dark" : "light"})`, async ({ page }) => {
        const session = makeSession({ isAdmin: true });
        await mockApi(page, baseResponses(), session);
        await page.setViewportSize({ width: 1440, height: 900 });
        await page.addInitScript((value) => localStorage.setItem("appearance_settings", value), storedAppearance(dark));

        for (const path of MATRIX_PAGES) {
            await page.goto(path);
            await expect(page.locator(".v-application")).toBeVisible();
            await page.waitForTimeout(350);
            const results = await page.evaluate(contrastScript);
            expect(results.length, `${path} has no text samples`).toBeGreaterThan(0);
            for (const item of results) {
                expect(item.ratio, `${path} ${item.selector} "${item.text}" ${item.fg} on ${item.bg}`).toBeGreaterThanOrEqual(item.threshold);
            }
        }

        await page.goto("/login/");
        await expect(page.locator(".login-card")).toBeVisible();
        await page.waitForTimeout(200);
        const loginResults = await page.evaluate(contrastScript);
        for (const item of loginResults) {
            expect(item.ratio, `/login ${item.selector} "${item.text}" ${item.fg} on ${item.bg}`).toBeGreaterThanOrEqual(item.threshold);
        }
    });
}
