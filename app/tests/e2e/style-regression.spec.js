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
    expect(blurredColor).toBe("rgb(237, 237, 237)");

    const input = page.locator(".desktop-search-field input");
    await input.focus();
    await expect.poll(() => aiButton.evaluate((el) => getComputedStyle(el).color)).toBe("rgb(138, 135, 128)");

    await input.blur();
    await expect.poll(() => aiButton.evaluate((el) => getComputedStyle(el).color)).toBe("rgb(237, 237, 237)");
});

test("header search field keeps solo-inverted tint and readable focus colors", async ({ page }) => {
    await page.addInitScript(() => {
        localStorage.setItem("appearance_settings", JSON.stringify({ darkMode: false }));
    });
    await mockApi(page, makeSession({ isAdmin: true }), {
        "/api/index": { err: "ok", homepage: null },
        "/api/library/stats": { err: "ok", stats: { total_books: 6, ebook_count: 6, physical_count: 0, month_new: 0 } },
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/");
    const field = page.locator(".desktop-search-field .v-field");
    await expect(field).toBeVisible();
    const read = () => field.evaluate((el) => {
        const style = getComputedStyle(el);
        const input = el.querySelector("input");
        return {
            background: style.backgroundColor,
            color: style.color,
            inputColor: getComputedStyle(input).color,
        };
    });

    await expect.poll(read).toEqual({
        background: "rgba(255, 255, 255, 0.16)",
        color: "rgba(255, 255, 255, 0.87)",
        inputColor: "rgba(255, 255, 255, 0.87)",
    });

    await page.locator(".desktop-search-field input").focus();
    await expect.poll(read).toEqual({
        background: "rgb(255, 255, 255)",
        color: "rgba(0, 0, 0, 0.87)",
        inputColor: "rgba(0, 0, 0, 0.87)",
    });
});

test("admin settings friends rows stay outlined without floating labels", async ({ page }) => {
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
    await expect(section.locator(".v-field--variant-outlined")).toHaveCount(2);
});

test("author chips keep solid backgrounds", async ({ page }) => {
    await mockApi(page, makeSession(), {
        "/api/author": {
            err: "ok",
            meta: "author",
            title: "全部作者",
            items: [
                { id: 1, name: "东野圭吾", count: 46 },
                { id: 2, name: "余华", count: 23 },
            ],
            pins: [{ name: "东野圭吾", count: 46 }],
        },
        "/api/admin/settings": { err: "ok", settings: {}, sns: [] },
        "/api/categories": { err: "ok", categories: [] },
    });

    await page.goto("/author");
    const chips = page.locator(".v-chip");
    await expect(chips).toHaveCount(3);
    const styles = await chips.evaluateAll((els) => els.map((el) => {
        const cs = getComputedStyle(el);
        return {
            bg: cs.backgroundColor,
            color: cs.color,
            flat: el.classList.contains("v-chip--variant-flat"),
        };
    }));
    expect(styles[0].bg).toBe("rgb(42, 157, 153)");
    expect(styles[1].bg).toBe("rgb(25, 118, 210)");
    for (const style of styles) {
        expect(style.bg).not.toBe("rgba(0, 0, 0, 0)");
        expect(style.color).toBe("rgb(255, 255, 255)");
        expect(style.flat).toBe(true);
    }
});

test("admin settings selection controls and icons follow primary color", async ({ page }) => {
    await mockApi(page, makeSession({ isAdmin: true }), {
        "/api/admin/settings": {
            err: "ok",
            settings: {
                PERFORMANCE_MODE: "normal",
                THUMB_CACHE: true,
                BOOK_NAV: "",
                FRIENDS: [],
                SOCIALS: [],
                DEVICES: [],
                READER_MYDICTS: [],
                HOMEPAGE_CONFIG: {},
            },
            sns: [],
            module_switches: { off: {}, on: {} },
        },
        "/api/admin/thanks/notes": { err: "ok", content: "" },
        "/api/categories": { err: "ok", categories: [] },
    });
    await page.addInitScript(() => {
        localStorage.setItem("appearance_settings", JSON.stringify({
            v: 1,
            darkMode: false,
            accent: "#9C27B0",
            radius: "8px",
            background: "default",
            sidebarIconMode: "multi",
            sidebarIconColor: null,
        }));
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/admin/settings");
    await page.locator('[role="tab"]').filter({ hasText: /系统与性能/ }).click();

    const checkedRow = page.locator("#f-THUMB_CACHE .v-checkbox");
    await expect(checkedRow).toBeVisible();
    const checked = await checkedRow.evaluate((el) => {
        const wrapper = el.querySelector(".v-selection-control--dirty .v-selection-control__wrapper");
        const prepend = el.querySelector(".v-input__prepend > .v-icon");
        return {
            wrapperClass: wrapper ? wrapper.className : "",
            prependColor: prepend ? getComputedStyle(prepend).color : null,
        };
    });
    expect(checked.wrapperClass).toContain("text-primary");
    expect(checked.prependColor).toBe("rgb(156, 39, 176)");

    const uncheckedPrepend = page.locator("#f-PERFORMANCE_MODE .v-input__prepend > .v-icon");
    await expect(uncheckedPrepend).toBeVisible();
    expect(await uncheckedPrepend.evaluate((el) => getComputedStyle(el).color)).toBe("rgb(120, 118, 113)");
});

test("admin settings meta source options render a single title", async ({ page }) => {
    await mockApi(page, makeSession({ isAdmin: true }), {
        "/api/admin/settings": {
            err: "ok",
            settings: {
                META_SELECTED_SOURCES: ["douban"],
                META_ALL_SOURCES: ["douban", "baidu", "google"],
                BOOK_NAV: "",
                FRIENDS: [],
                SOCIALS: [],
                DEVICES: [],
                READER_MYDICTS: [],
                HOMEPAGE_CONFIG: {},
            },
            sns: [],
        },
        "/api/categories": { err: "ok", categories: [] },
    });

    await page.goto("/admin/settings");
    await page.locator('[role="tab"]').filter({ hasText: /刮削与AI/ }).click();
    const field = page.locator("#f-META_SELECTED_SOURCES");
    await expect(field).toBeVisible();
    await field.locator(".v-select").click();
    const options = page.locator(".v-overlay-container .v-list-item");
    await expect(options).toHaveCount(3);
    const texts = await options.evaluateAll((els) => els.map((el) => el.textContent.replace(/\s+/g, " ").trim()));
    expect(texts).toEqual(["豆瓣", "百度百科", "Google"]);
    const titleCounts = await options.evaluateAll((els) => els.map((el) => el.querySelectorAll(".v-list-item-title").length));
    expect(titleCounts).toEqual([1, 1, 1]);
});

test("admin settings text fields float labels when filled", async ({ page }) => {
    await mockApi(page, makeSession({ isAdmin: true }), {
        "/api/admin/settings": {
            err: "ok",
            settings: {
                auto_fill_qpm: 12,
                META_SELECTED_SOURCES: ["douban"],
                META_ALL_SOURCES: ["douban"],
                BOOK_NAV: "",
                FRIENDS: [],
                SOCIALS: [],
                DEVICES: [],
                READER_MYDICTS: [],
                HOMEPAGE_CONFIG: {},
            },
            sns: [],
        },
        "/api/categories": { err: "ok", categories: [] },
    });

    await page.goto("/admin/settings");
    await page.locator('[role="tab"]').filter({ hasText: /刮削与AI/ }).click();
    const field = page.locator("#f-auto_fill_qpm .v-field");
    await expect(field).not.toHaveClass(/v-field--single-line/);
    await expect(field).toHaveClass(/v-field--active/);
    const floating = field.locator(".v-field-label--floating");
    await expect(floating).toHaveCount(1);
    const floatingVisibility = await floating.evaluate((el) => getComputedStyle(el).visibility);
    expect(floatingVisibility).not.toBe("hidden");
});

test("admin settings standard inputs follow DESIGN.md outlined style", async ({ page }) => {
    await mockApi(page, makeSession({ isAdmin: true }), {
        "/api/admin/settings": {
            err: "ok",
            settings: {
                site_theme: "light",
                RESET_MAIL_TITLE: "密码重置",
                RESET_MAIL_CONTENT: "正文",
                BOOK_NAV: "",
                FRIENDS: [],
                SOCIALS: [],
                DEVICES: [],
                READER_MYDICTS: [],
                HOMEPAGE_CONFIG: {},
            },
            sns: [],
            module_switches: { off: {}, on: {} },
        },
        "/api/admin/thanks/notes": { err: "ok", content: "" },
        "/api/categories": { err: "ok", categories: [] },
    });
    await page.addInitScript(() => {
        localStorage.setItem(
            "appearance_settings",
            JSON.stringify({
                v: 1,
                darkMode: false,
                accent: "#1976D2",
                radius: "8px",
                background: "default",
                sidebarIconMode: "multi",
                sidebarIconColor: null,
            }),
        );
    });
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/admin/settings");

    const readField = (selector) =>
        page.locator(selector).evaluate((el) => {
            const style = getComputedStyle(el);
            const outline = el.querySelector(".v-field__outline__start");
            const outlineStyle = outline ? getComputedStyle(outline) : null;
            return {
                outlined: el.classList.contains("v-field--variant-outlined"),
                height: Math.round(el.getBoundingClientRect().height),
                radius: style.borderRadius,
                borderWidth: outlineStyle ? outlineStyle.borderTopWidth : null,
                borderColor: outlineStyle ? outlineStyle.borderTopColor : null,
                background: style.backgroundColor,
            };
        });

    await expect.poll(() => readField("#f-site_theme .v-field")).toEqual({
        outlined: true,
        height: 44,
        radius: "8px",
        borderWidth: "1px",
        borderColor: "rgb(200, 196, 190)",
        background: "rgb(255, 255, 255)",
    });
    await expect.poll(() => readField("#f-site_icon .v-field")).toMatchObject({
        outlined: true,
        height: 44,
    });

    await page.locator('[role="tab"]').filter({ hasText: /用户与访问/ }).click();
    const resetTitle = page.locator("#f-RESET_MAIL_TITLE .v-field");
    await expect(resetTitle).toBeVisible();
    await expect.poll(() => readField("#f-RESET_MAIL_TITLE .v-field")).toEqual({
        outlined: true,
        height: 44,
        radius: "8px",
        borderWidth: "1px",
        borderColor: "rgb(200, 196, 190)",
        background: "rgb(255, 255, 255)",
    });
    await expect(page.locator("#f-RESET_MAIL_CONTENT .v-field")).toHaveClass(/v-field--variant-outlined/);

    await page.locator("#f-RESET_MAIL_TITLE input").focus();
    await expect.poll(() => readField("#f-RESET_MAIL_TITLE .v-field")).toMatchObject({
        borderWidth: "2px",
        borderColor: "rgb(25, 118, 210)",
    });
});

test("admin settings field captions keep clear of following outlined labels", async ({ page }) => {
    await mockApi(page, makeSession({ isAdmin: true }), {
        "/api/admin/settings": {
            err: "ok",
            settings: {
                site_theme: "light",
                BOOK_NAV: "",
                FRIENDS: [],
                SOCIALS: [],
                DEVICES: [],
                READER_MYDICTS: [],
                HOMEPAGE_CONFIG: {},
                ENABLE_HOME_MOTION: true,
                DEFAULT_PAGE_SIZE: 60,
            },
            sns: [],
            module_switches: { off: {}, on: {} },
        },
        "/api/admin/thanks/notes": { err: "ok", content: "" },
        "/api/categories": { err: "ok", categories: [] },
    });
    await page.addInitScript(() => {
        localStorage.setItem(
            "appearance_settings",
            JSON.stringify({
                v: 1,
                darkMode: false,
                accent: "#1976D2",
                radius: "8px",
                background: "default",
                sidebarIconMode: "multi",
                sidebarIconColor: null,
            }),
        );
    });
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/admin/settings");

    const caption = page.locator("#f-ENABLE_HOME_MOTION .text-caption");
    const floatingLabel = page.locator("#f-DEFAULT_PAGE_SIZE .v-field-label--floating");
    await expect(caption).toBeVisible();
    await expect(floatingLabel).toBeVisible();
    // outlined 字段的浮动标签会向上探出边框约 9px，提示文字必须留出间距，不能被压住
    await expect
        .poll(() =>
            page.evaluate(() => {
                const captionRect = document.querySelector("#f-ENABLE_HOME_MOTION .text-caption").getBoundingClientRect();
                const labelRect = document
                    .querySelector("#f-DEFAULT_PAGE_SIZE .v-field-label--floating")
                    .getBoundingClientRect();
                return Math.round((labelRect.top - captionRect.bottom) * 10) / 10;
            }),
        )
        .toBeGreaterThanOrEqual(2);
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

test("admin books list defaults to id descending order", async ({ page }) => {
    const listRequests = [];
    page.on("request", (request) => {
        const url = new URL(request.url());
        if (url.pathname === "/api/admin/book/list") {
            listRequests.push(url.searchParams);
        }
    });
    await mockApi(page, makeSession({ isAdmin: true }), {
        "/api/admin/book/list": { err: "ok", items: [], total: 0 },
        "/api/admin/settings": { err: "ok", settings: { BOOK_NAV: "", DEVICES: [] }, sns: [] },
        "/api/categories": { err: "ok", categories: [] },
        "/api/admin/book/fill": { err: "ok", status: { running: false } },
        "/api/admin/book/aifill": { err: "ok", status: { running: false } },
    });

    await page.goto("/admin/books");
    await expect.poll(() => listRequests.length).toBeGreaterThan(0);
    expect(listRequests[0].get("sort")).toBe("id");
    expect(listRequests[0].get("desc")).toBe("true");
    expect(listRequests[0].get("page")).toBe("1");
    expect(listRequests[0].get("num")).toBe("100");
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

test("admin imports actions keep solid buttons and flat pagination select", async ({ page }) => {
    await mockApi(page, makeSession({ isAdmin: true }), {
        "/api/admin/import/list": {
            err: "ok",
            scan_dir: "/tmp/imports",
            summary: { done: 0, todo: 1, counts: {} },
            importing: false,
            ignored_errors: [],
            items: [{
                hash: "hash-1",
                path: "/tmp/imports/book.epub",
                title: "Import Book",
                author: "Author",
                format: "epub",
                status: "todo",
                size: 1024,
            }],
            total: 1,
        },
        "/api/admin/import/status": { err: "ok", importing: false, summary: { done: 0, todo: 1 } },
        "/api/admin/settings": { err: "ok", settings: { BOOK_NAV: "", DEVICES: [] }, sns: [] },
        "/api/categories": { err: "ok", categories: [] },
    });

    await page.goto("/admin/imports");
    await expect(page.locator(".v-data-table tbody").getByText("Import Book", { exact: true })).toBeVisible();
    const buttonColors = await page.locator(".v-card-actions .v-btn").evaluateAll((els) => els
        .filter((el) => ["刷新", "扫描并导入书籍", "导入有声书"].some((text) => el.textContent.includes(text)))
        .map((el) => ({ bg: getComputedStyle(el).backgroundColor, elevated: el.classList.contains("v-btn--variant-elevated") })));
    expect(buttonColors).toHaveLength(3);
    expect(buttonColors.map((item) => item.bg)).toEqual(["rgb(25, 118, 210)", "rgb(70, 194, 95)", "rgb(142, 36, 170)"]);
    expect(buttonColors.every((item) => item.elevated)).toBe(true);

    const footerField = page.locator(".v-data-table-footer__items-per-page .v-field").first();
    await expect(footerField).toHaveClass(/v-field--variant-underlined/);
    await expect(footerField).not.toHaveClass(/v-field--variant-outlined/);

    const outlineRadii = await page.locator(".v-card-actions .v-select .v-field__outline").first().evaluate((el) => {
        const start = getComputedStyle(el.querySelector(".v-field__outline__start"));
        const end = getComputedStyle(el.querySelector(".v-field__outline__end"));
        return [
            start.borderStartEndRadius,
            start.borderEndEndRadius,
            end.borderStartStartRadius,
            end.borderEndStartRadius,
        ];
    });
    expect(outlineRadii).toEqual(["0px", "0px", "0px", "0px"]);
});

test("admin settings scan ignore dirs title keeps expand button on one line", async ({ page }) => {
    await mockApi(page, makeSession({ isAdmin: true }), {
        "/api/admin/settings": {
            err: "ok",
            settings: {
                SCAN_IGNORE_DIRS: ["@eaDir"],
                BOOK_NAV: "",
                FRIENDS: [],
                SOCIALS: [],
                DEVICES: [],
                READER_MYDICTS: [],
                HOMEPAGE_CONFIG: {},
            },
            sns: [],
        },
        "/api/categories": { err: "ok", categories: [] },
    });

    await page.goto("/admin/settings");
    await page.locator('[role="tab"]').filter({ hasText: /导入与存储/ }).click();
    const title = page.locator("#f-SCAN_IGNORE_DIRS .v-card-title");
    await expect(title).toBeVisible();

    const metrics = await title.evaluate((el) => {
        const icon = el.querySelector(".v-icon").getBoundingClientRect();
        const button = el.querySelector("button").getBoundingClientRect();
        return {
            display: getComputedStyle(el).display,
            iconCenterY: icon.y + icon.height / 2,
            buttonCenterY: button.y + button.height / 2,
            buttonRight: button.right,
            titleRight: el.getBoundingClientRect().right,
        };
    });
    expect(metrics.display).toBe("flex");
    expect(Math.abs(metrics.iconCenterY - metrics.buttonCenterY)).toBeLessThan(2);
    expect(metrics.buttonRight).toBeLessThanOrEqual(metrics.titleRight + 1);
});

test("admin books cover column keeps legacy size when the table is tight", async ({ page }) => {
    const coverBook = {
        id: 1,
        title: "Cover Book",
        authors: ["Author A"],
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
        book_count: 0,
        thumb: "/get/thumb_240_320/1.jpg?t=1&size=240x320",
        img: "/get/cover/1.jpg?t=1",
        state: {},
    };
    await mockApi(page, makeSession({ isAdmin: true }), {
        "/api/admin/book/list": { err: "ok", items: [coverBook], total: 1 },
        "/api/admin/settings": { err: "ok", settings: {}, sns: [] },
        "/api/categories": { err: "ok", categories: [] },
        "/api/admin/book/fill": { err: "ok", status: { running: false } },
        "/api/admin/book/aifill": { err: "ok", status: { running: false } },
    });
    await page.route("**/get/**", (route) => route.fulfill({
        status: 200,
        contentType: "image/svg+xml",
        body: '<svg xmlns="http://www.w3.org/2000/svg" width="240" height="320"><rect width="240" height="320" fill="#3b82f6"/></svg>',
    }));

    // Vuetify 4 breakpoints: sm 600-839px (header declares 70px → 38x51 cover),
    // md 840px+ (full header set declares 80px → 48x64 cover). 1440px and 900px
    // reproduce the table overflow where the cover column used to collapse to 46px.
    for (const { width, cell, image } of [
        { width: 1440, cell: 80, image: 48 },
        { width: 900, cell: 80, image: 48 },
        { width: 768, cell: 70, image: 38 },
        { width: 600, cell: 70, image: 38 },
    ]) {
        await page.setViewportSize({ width, height: 900 });
        await page.goto("/admin/books");
        const cover = page.locator(".admin-books-table tbody tr .v-img");
        await expect(cover).toHaveCount(1);
        await expect(cover).toBeVisible();

        const metrics = await cover.evaluate((el) => {
            const td = el.closest("td");
            const img = el.getBoundingClientRect();
            const coverHeader = document.querySelectorAll(".admin-books-table thead th")[1];
            return {
                headerWidth: coverHeader ? coverHeader.style.width : null,
                cell: td.getBoundingClientRect().width,
                width: img.width,
                height: img.height,
            };
        });
        expect(metrics.headerWidth).toBe(`${cell}px`);
        expect(metrics.cell).toBeGreaterThanOrEqual(cell - 1);
        expect(metrics.cell).toBeLessThanOrEqual(cell + 1);
        expect(metrics.width).toBeGreaterThanOrEqual(image - 1);
        expect(metrics.width).toBeLessThanOrEqual(image + 1);
        expect(metrics.height / metrics.width).toBeGreaterThan(1.3);
        expect(metrics.height / metrics.width).toBeLessThan(1.36);
    }
});

test("admin books mobile renders compact centered list", async ({ page }) => {
    const books = [1, 2, 3].map((id) => ({
        id,
        title: `Book ${id}`,
        authors: [`Author ${id}`],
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
        book_count: 0,
        thumb: `/get/thumb_240_320/${id}.jpg?t=1&size=240x320`,
        img: `/get/cover/${id}.jpg?t=1`,
        state: {},
    }));
    await mockApi(page, makeSession({ isAdmin: true }), {
        "/api/admin/book/list": { err: "ok", items: books, total: 1111 },
        "/api/admin/settings": { err: "ok", settings: {}, sns: [] },
        "/api/categories": { err: "ok", categories: [] },
        "/api/admin/book/fill": { err: "ok", status: { running: false } },
        "/api/admin/book/aifill": { err: "ok", status: { running: false } },
    });
    await page.route("**/get/**", (route) => route.fulfill({
        status: 200,
        contentType: "image/svg+xml",
        body: '<svg xmlns="http://www.w3.org/2000/svg" width="240" height="320"><rect width="240" height="320" fill="#3b82f6"/></svg>',
    }));

    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/admin/books");

    const rows = page.locator(".admin-books-table tbody tr.v-data-table__tr--mobile");
    await expect(rows).toHaveCount(3);
    await expect(rows.first()).toBeVisible();
    await expect(page.locator(".admin-book-card")).toHaveCount(0);
    await expect(page.locator(".admin-books-table th.v-data-table-headers--mobile")).toBeHidden();
    await expect(page.locator(".admin-books-top-footer")).toHaveCount(0);
    await expect(page.locator(".admin-books-table .v-data-table-footer")).toHaveCount(1);
    const topBar = page.locator(".admin-books-top-bar");
    await expect(topBar).toBeVisible();
    await expect(topBar.locator(".v-select")).toBeVisible();
    await expect(topBar.locator(".page-jump-input")).toBeVisible();
    const actionMetrics = await page.locator(".v-card-actions .v-btn--icon").first().evaluate((el) => {
        const rect = el.getBoundingClientRect();
        const icon = el.querySelector(".v-icon").getBoundingClientRect();
        return {
            width: rect.width,
            height: rect.height,
            iconWidth: icon.width,
            iconHeight: icon.height,
            offsetX: Math.abs(icon.x + icon.width / 2 - (rect.x + rect.width / 2)),
            offsetY: Math.abs(icon.y + icon.height / 2 - (rect.y + rect.height / 2)),
        };
    });
    expect(actionMetrics.width).toBeGreaterThanOrEqual(44);
    expect(actionMetrics.height).toBeGreaterThanOrEqual(44);
    expect(actionMetrics.iconWidth).toBeCloseTo(24, 0);
    expect(actionMetrics.iconHeight).toBeCloseTo(24, 0);
    expect(actionMetrics.offsetX).toBeLessThan(1);
    expect(actionMetrics.offsetY).toBeLessThan(1);

    const metrics = await rows.first().evaluate((row) => {
        const rowRect = row.getBoundingClientRect();
        const imageCell = row.querySelector("td:has(.v-img)");
        const image = row.querySelector(".v-img");
        const selectCell = row.querySelector("td.v-data-table__td--select-row");
        const title = row.querySelector(".v-data-table__td-title");
        const visibleCells = [...row.children].filter((cell) => getComputedStyle(cell).display !== "none");
        return {
            rowWidth: rowRect.width,
            rowTop: rowRect.top,
            cellCenterOffsets: visibleCells.map((cell) => {
                const rect = cell.getBoundingClientRect();
                return Math.abs(rect.left + rect.width / 2 - (rowRect.left + rowRect.width / 2));
            }),
            selectVisible: selectCell ? getComputedStyle(selectCell).display !== "none" : false,
            titleVisible: title ? getComputedStyle(title).display !== "none" : false,
            imageCellHeight: imageCell ? imageCell.getBoundingClientRect().height : null,
            image: image ? { width: image.getBoundingClientRect().width, height: image.getBoundingClientRect().height } : null,
        };
    });

    expect(metrics.rowTop).toBeLessThan(700);
    expect(metrics.selectVisible).toBe(false);
    expect(metrics.titleVisible).toBe(false);
    for (const offset of metrics.cellCenterOffsets) {
        expect(offset).toBeLessThan(1);
    }
    expect(metrics.imageCellHeight).toBeCloseTo(120, 0);
    expect(metrics.image.width).toBeCloseTo(90, 0);
    expect(metrics.image.height).toBeCloseTo(120, 0);

    const footer = page.locator(".admin-books-table .v-data-table-footer").last();
    await expect(footer.locator(".v-data-table-footer__info")).toBeHidden();
    const footerMetrics = await footer.evaluate((el) => {
        const total = el.querySelector(".d-flex.align-center > span");
        const items = el.querySelector(".v-data-table-footer__items-per-page");
        const pagination = el.querySelector(".v-data-table-footer__pagination");
        const buttons = [...el.querySelectorAll(".v-pagination .v-btn")]
            .filter((btn) => btn.getBoundingClientRect().width > 0)
            .map((btn) => {
                const rect = btn.getBoundingClientRect();
                return { width: rect.width, height: rect.height };
            });
        return {
            gap: pagination.getBoundingClientRect().left - items.getBoundingClientRect().right,
            totalLines: total ? total.getClientRects().length : 0,
            overflow: el.scrollWidth > el.clientWidth + 1,
            buttons,
        };
    });
    expect(footerMetrics.gap).toBeGreaterThanOrEqual(8);
    expect(footerMetrics.totalLines).toBe(1);
    expect(footerMetrics.overflow).toBe(false);
    expect(footerMetrics.buttons.length).toBeGreaterThan(0);
    for (const button of footerMetrics.buttons) {
        expect(button.width).toBeGreaterThanOrEqual(44);
        expect(button.height).toBeGreaterThanOrEqual(44);
    }

    await page.locator(".admin-books-table tbody tr.v-data-table__tr--mobile .book-edit-trigger").first().click();
    const editDialog = page.getByRole("dialog");
    await expect(editDialog).toBeVisible();
    const dialogMetrics = await editDialog.evaluate((el) => {
        const card = el.querySelector(".app-dialog-card");
        const cardRect = card.getBoundingClientRect();
        const textarea = card.querySelector("textarea");
        return {
            cardScrollWidth: card.scrollWidth,
            cardClientWidth: card.clientWidth,
            textareaRight: textarea ? textarea.getBoundingClientRect().right : 0,
            cardRight: cardRect.right,
        };
    });
    expect(dialogMetrics.cardScrollWidth).toBeLessThanOrEqual(dialogMetrics.cardClientWidth + 1);
    expect(dialogMetrics.textareaRight).toBeLessThanOrEqual(dialogMetrics.cardRight + 1);
    await editDialog.locator(".app-dialog-toolbar button").last().click();
    await expect(editDialog).toBeHidden();

    await page.setViewportSize({ width: 320, height: 844 });
    const narrowMetrics = await page.locator(".admin-books-table .v-data-table-footer").evaluate((el) => {
        const visible = (sel) => {
            const node = el.querySelector(sel);
            return node ? getComputedStyle(node).display !== "none" : false;
        };
        return {
            overflow: el.scrollWidth > el.clientWidth + 1,
            docOverflow: document.documentElement.scrollWidth > window.innerWidth + 1,
            firstVisible: visible(".v-pagination__first"),
            lastVisible: visible(".v-pagination__last"),
            prevVisible: visible(".v-pagination__prev"),
            nextVisible: visible(".v-pagination__next"),
        };
    });
    expect(narrowMetrics.overflow).toBe(false);
    expect(narrowMetrics.docOverflow).toBe(false);
    expect(narrowMetrics.firstVisible).toBe(false);
    expect(narrowMetrics.lastVisible).toBe(false);
    expect(narrowMetrics.prevVisible).toBe(true);
    expect(narrowMetrics.nextVisible).toBe(true);
});

test("AI update overlay spinner stays centered on the book detail page", async ({ page }) => {
    let releaseAifill;
    const aifillPending = new Promise((resolve) => {
        releaseAifill = resolve;
    });
    const book = {
        id: 12,
        title: "Book 12",
        authors: ["Test Author"],
        translators: [],
        tags: [],
        series: "",
        languages: "zh",
        publisher: "",
        pubdate: "",
        rating: 0,
        comments: "<p>简介</p>",
        files: [{ format: "EPUB", size: 2048 }],
        category: "Cat1",
        book_type: 0,
        thumb: "",
        img: "",
        is_owner: true,
        audios: { count: 0, files: [], status: "ok" },
        state: { favorite: 0, wants: 0, read_state: 0 },
        mynexus_configured: false,
    };
    await mockApi(page, makeSession({ isAdmin: true }), {
        "/api/book/12": { err: "ok", book },
        "/api/admin/settings": { err: "ok", settings: { BOOK_NAV: "", DEVICES: [] }, sns: [] },
        "/api/categories": { err: "ok", categories: [] },
        "/api/user/devices": { err: "ok", devices: [] },
    });
    await page.route("**/api/book/12/aifill", async (route) => {
        await aifillPending;
        await route.fulfill({
            status: 200,
            contentType: "application/json",
            body: JSON.stringify({ err: "error", msg: "mock failure" }),
        });
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/book/12");

    const overlay = page.locator(".v-overlay:has(.v-progress-circular)");
    try {
        await page.getByText("AI更新信息", { exact: true }).click();
        await expect(overlay).toBeVisible();

        const metrics = await overlay.evaluate((el) => {
            const content = el.querySelector(".v-overlay__content");
            const contentRect = content.getBoundingClientRect();
            const overlayRect = el.getBoundingClientRect();
            return {
                contentCenterX: contentRect.left + contentRect.width / 2,
                contentCenterY: contentRect.top + contentRect.height / 2,
                overlayCenterX: overlayRect.left + overlayRect.width / 2,
                overlayCenterY: overlayRect.top + overlayRect.height / 2,
            };
        });
        expect(metrics.contentCenterX).toBeCloseTo(metrics.overlayCenterX, 0);
        expect(metrics.contentCenterY).toBeCloseTo(metrics.overlayCenterY, 0);
    } finally {
        releaseAifill();
    }
    await expect(overlay).toBeHidden();
});
