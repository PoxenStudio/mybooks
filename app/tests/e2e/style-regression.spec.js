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

async function mockApi(page, session, responses = {}) {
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

function longCommentBook(id, comments) {
    return {
        id,
        title: "Long Comment Book " + id,
        authors: ["Test Author"],
        comments,
        files: [{ format: "epub" }],
        category: "Cat1",
        book_type: 0,
        thumb: "",
    };
}

const longComment = [
    "<p>第一段很长的简介内容，用来测试卡片内简介是否会被截断到两行以内，不应该把卡片撑开或者溢出卡片边界。</p>",
    "<p>第二段也很长，继续测试自动截断行为，迁移前这里是两行省略，不应该完整显示所有段落。</p>",
    "<p>第三段同样很长，继续测试自动截断行为，迁移前这里是两行省略。</p>",
].join("");

test("header app bar spans full width and search category text stays visible", async ({ page }) => {
    await page.addInitScript(() => {
        localStorage.setItem("appearance_settings", JSON.stringify({ darkMode: false }));
    });
    await mockApi(page, makeSession({ isAdmin: true }), {
        "/api/index": { err: "ok", homepage: null },
        "/api/library/stats": { err: "ok", stats: { total_books: 6, ebook_count: 6, physical_count: 0, month_new: 0 } },
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/");
    await expect(page.locator(".v-app-bar")).toBeVisible();

    const layout = await page.evaluate(() => {
        const bar = document.querySelector(".v-app-bar").getBoundingClientRect();
        const drawer = document.querySelector(".v-navigation-drawer").getBoundingClientRect();
        return { barX: bar.x, barWidth: bar.width, drawerTop: drawer.top, drawerWidth: drawer.width };
    });
    expect(layout.barX).toBe(0);
    expect(layout.barWidth).toBe(1440);
    expect(layout.drawerTop).toBe(56);
    expect(layout.drawerWidth).toBe(64);

    const category = page.locator(".desktop-search-field .category-selector");
    await expect(category).toContainText("书名");
    const color = await category.evaluate((el) => getComputedStyle(el).color);
    expect(color).not.toBe("rgba(0, 0, 0, 0)");

    const field = page.locator(".desktop-search-field");
    await expect(field.locator("input")).toHaveAttribute("placeholder", "搜索");
    await expect(field.locator("label")).toHaveCount(0);
    await field.locator("input").fill("abc");
    await expect(field.locator("input")).toHaveValue("abc");
    await expect(field.locator("label")).toHaveCount(0);

    await page.evaluate(() => localStorage.setItem("appearance_settings", JSON.stringify({ darkMode: true })));
    await page.reload();
    await expect(category).toContainText("书名");
    const darkColor = await category.evaluate((el) => getComputedStyle(el).color);
    expect(darkColor).not.toBe("rgba(0, 0, 0, 0)");
});

test("mobile drawer toggles and mobile search category remains visible", async ({ page }) => {
    await mockApi(page, makeSession({ isAdmin: true }), {
        "/api/index": { err: "ok", homepage: null },
        "/api/library/stats": { err: "ok", stats: { total_books: 6, ebook_count: 6, physical_count: 0, month_new: 0 } },
    });

    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/");
    const drawer = page.locator(".v-navigation-drawer");
    await expect(drawer).toHaveAttribute("inert", "");

    await page.locator('.v-app-bar button[aria-label="Test"]').click();
    await expect(drawer).not.toHaveAttribute("inert", "");
    await expect(drawer).toHaveClass(/v-navigation-drawer--temporary/);

    await page.mouse.click(370, 400);
    await expect(drawer).toHaveAttribute("inert", "");

    await page.locator('.v-app-bar button[aria-label="搜索"]').click();
    const category = page.locator(".mobile-search-field .category-selector");
    await expect(category).toBeVisible();
    await expect(category).toContainText("书名");
    const color = await category.evaluate((el) => getComputedStyle(el).color);
    expect(color).not.toBe("rgba(0, 0, 0, 0)");
});

test("AI toggle button changes color between unfocused and focused search", async ({ page }) => {
    await page.addInitScript(() => {
        localStorage.setItem("appearance_settings", JSON.stringify({ darkMode: false }));
        localStorage.setItem("aiEnabled", "true");
    });
    await mockApi(page, makeSession({ isAdmin: true }), {
        "/api/index": { err: "ok", homepage: null },
        "/api/library/stats": { err: "ok", stats: { total_books: 6, ebook_count: 6, physical_count: 0, month_new: 0 } },
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/");
    const aiButton = page.locator(".desktop-search-field button").filter({ hasText: /^AI$/ });
    await expect(aiButton).toBeVisible();
    const blurredColor = await aiButton.evaluate((el) => getComputedStyle(el).color);
    expect(blurredColor).toBe("rgb(0, 0, 0)");

    const input = page.locator(".desktop-search-field input");
    await input.focus();
    await expect.poll(() => aiButton.evaluate((el) => getComputedStyle(el).color)).toBe("rgb(158, 158, 158)");

    await input.blur();
    await expect.poll(() => aiButton.evaluate((el) => getComputedStyle(el).color)).toBe("rgb(0, 0, 0)");
});

test("admin settings single-line fields keep labels non-floating", async ({ page }) => {
    await mockApi(page, makeSession({ isAdmin: true }), {
        "/api/admin/settings": {
            err: "ok",
            settings: { FRIENDS: [{ text: "", href: "" }] },
            sns: [],
        },
        "/api/admin/thanks/notes": { err: "ok", content: "" },
        "/api/categories": { err: "ok", categories: [] },
    });

    await page.goto("/admin/settings");
    await page.locator('[role="tab"]').filter({ hasText: /站点与外观/ }).click();
    const section = page.locator("#sec-site-site-friends");
    await expect(section).toBeVisible();
    await expect(section.locator('input[aria-label="名称"]')).toHaveAttribute("placeholder", "名称");
    await expect(section.locator('input[aria-label="链接"]')).toHaveAttribute("placeholder", "链接");
    await expect(section.locator("label")).toHaveCount(0);
});

test("admin search bar uses placeholder and keeps category text visible", async ({ page }) => {
    await mockApi(page, makeSession({ isAdmin: true }), {
        "/api/admin/book/list": { err: "ok", items: [], total: 0 },
        "/api/admin/settings": { err: "ok", settings: { BOOK_NAV: "", DEVICES: [] }, sns: [] },
        "/api/categories": { err: "ok", categories: [] },
        "/api/admin/book/fill": { err: "ok", status: { running: false } },
        "/api/admin/book/aifill": { err: "ok", status: { running: false } },
    });

    await page.goto("/admin/books");
    const searchBar = page.locator(".search-bar");
    await expect(searchBar).toBeVisible();
    await expect(searchBar.locator("input")).toHaveAttribute("placeholder", "搜索");
    await expect(searchBar.locator("label")).toHaveCount(0);
    await expect(searchBar.locator(".search-bar__category-btn")).toContainText("书名");

    await searchBar.locator("input").fill("abc");
    await expect(searchBar.locator("input")).toHaveValue("abc");
    await expect(searchBar.locator("label")).toHaveCount(0);
});

test("book card comments clamp to two lines without overflowing the card", async ({ page }) => {
    await mockApi(page, makeSession(), {
        "/api/all": {
            err: "ok",
            title: "全部图书",
            books: [
                longCommentBook(12, longComment),
                longCommentBook(13, "一段很长的纯文本简介，用来测试没有段落标签时也能在卡片内自动截断到两行以内，不应该撑开卡片或者溢出卡片边界。"),
            ],
            total: 2,
        },
    });

    await page.goto("/all");
    await expect(page.locator(".book-list-card")).toHaveCount(2);

    const metrics = await page.locator(".book-list-card").evaluateAll((cards) => cards.map((card) => {
        const cardEl = card.querySelector(".v-card");
        const textEl = card.querySelector(".v-card-text");
        const comments = card.querySelector(".book-comments");
        const cardRect = cardEl.getBoundingClientRect();
        const commentsRect = comments.getBoundingClientRect();
        const textRect = textEl.getBoundingClientRect();
        return {
            commentsHeight: commentsRect.height,
            commentsBottom: commentsRect.bottom,
            cardBottom: cardRect.bottom,
            textBottom: textRect.bottom,
            commentsScrollHeight: comments.scrollHeight,
        };
    }));

    for (const item of metrics) {
        expect(item.commentsHeight).toBeLessThanOrEqual(46);
        expect(item.commentsBottom).toBeLessThanOrEqual(item.cardBottom + 1);
        expect(item.textBottom).toBeLessThanOrEqual(item.cardBottom + 1);
        expect(item.commentsScrollHeight).toBeGreaterThan(item.commentsHeight);
    }
});

test("homepage recommendation cards keep compact spacing", async ({ page }) => {
    const books = Array.from({ length: 6 }, (_, index) => ({
        id: index + 1,
        title: "Book " + index,
        thumb: "",
        book_type: 0,
        files: [],
        comments: "",
        category: "",
    }));
    await mockApi(page, makeSession(), {
        "/api/index": { err: "ok", homepage: null },
        "/api/index/home": { err: "ok", random_books: books, new_books: [], social_recommend_books: [] },
        "/api/library/stats": { err: "ok", stats: { total_books: 6, ebook_count: 6, physical_count: 0, month_new: 0 } },
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/");
    const grid = page.locator(".home-cover-grid").filter({ has: page.locator(".book-card") }).first();
    await expect(grid).toBeVisible();

    const metrics = await grid.evaluate((row) => {
        const cards = Array.from(row.querySelectorAll(".book-card")).slice(0, 2).map((card) => {
            const rect = card.getBoundingClientRect();
            const cardRect = card.querySelector(".v-card").getBoundingClientRect();
            return { x: rect.x, width: rect.width, cardX: cardRect.x, cardWidth: cardRect.width };
        });
        return {
            gap: cards[1].cardX - (cards[0].cardX + cards[0].cardWidth),
            cardWidth: cards[0].cardWidth,
            scrollWidth: document.documentElement.scrollWidth,
            innerWidth: window.innerWidth,
        };
    });

    expect(metrics.gap).toBeGreaterThanOrEqual(6);
    expect(metrics.gap).toBeLessThanOrEqual(10);
    expect(metrics.cardWidth).toBeGreaterThanOrEqual(98);
    expect(metrics.cardWidth).toBeLessThanOrEqual(107);
    expect(metrics.scrollWidth).toBeLessThanOrEqual(metrics.innerWidth + 1);
});
