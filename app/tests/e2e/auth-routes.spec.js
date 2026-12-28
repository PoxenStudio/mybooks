const { test, expect } = require("@playwright/test");

function makeSession({
    isLogin = false,
    isGuest = false,
    isAdmin = false,
    requireLogin = true,
    modules = {},
    language = "en",
} = {}) {
    return {
        err: "ok",
        user: {
            is_admin: isAdmin,
            is_login: isLogin,
            is_guest: isGuest,
            nickname: "Test",
            kindle_email: "",
            avatar: "",
        },
        sys: {
            title: "Test",
            language,
            allow: { require_login: requireLogin },
            modules,
            friends: [],
            socials: [],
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

test("login remains publicly accessible", async ({ page }) => {
    const vuexErrors = [];
    const unresolvedVuetifyComponents = [];
    page.on("console", (message) => {
        if (message.type() === "error" && message.text().includes("do not mutate vuex store state")) {
            vuexErrors.push(message.text());
        }
        if (
            message.type() === "warning" &&
            /Failed to resolve component: v-(list-item-icon|list-item-content|list-item-avatar|simple-table|subheader)|v-on with no argument expects an object/.test(message.text())
        ) {
            unresolvedVuetifyComponents.push(message.text());
        }
    });
    await mockApi(page, makeSession());

    await page.goto("/login/");

    await expect(page.locator(".login-card")).toBeVisible();
    expect(vuexErrors).toHaveLength(0);
    expect(unresolvedVuetifyComponents).toHaveLength(0);
});

test("progress dialog renders through Vue 3 v-model", async ({ page }) => {
    await mockApi(page, makeSession(), {
        "/api/startup/status": { err: "server_starting", starting: true, steps: [], current: "" },
    });

    await page.goto("/starting");

    await expect(page.getByRole("dialog")).toBeVisible();
});

test("share page loads token data before deciding whether to verify access", async ({ page }) => {
    const verifyRequests = [];
    page.on("request", (request) => {
        if (new URL(request.url()).pathname === "/api/share/test-token/verify") {
            verifyRequests.push(request.url());
        }
    });
    await mockApi(page, makeSession(), {
        "/api/share/test-token": {
            err: "ok",
            site_title: "MyBooks",
            title: "Shared Test Book",
            author: "Test Author",
            need_password: true,
            granted: false,
            files: [],
        },
    });

    await page.goto("/s/test-token");

    await expect(page.getByText("Shared Test Book")).toBeVisible();
    await expect(page.locator('input[type="password"]')).toBeVisible();
    expect(verifyRequests).toHaveLength(0);
});

test("welcome page follows the access endpoint response", async ({ page }) => {
    await mockApi(page, makeSession({ requireLogin: false }), {
        "/api/access": { err: "not_installed" },
    });

    await page.goto("/welcome");

    await expect(page).toHaveURL(/\/install\/?$/);
});

test("book list loads its initial route data", async ({ page }) => {
    await mockApi(page, makeSession({ isLogin: true }), {
        "/api/all": {
            err: "ok",
            title: "All Books",
            books: [{ id: 12, title: "Loaded Route Book", files: [] }],
            total: 1,
        },
    });

    await page.goto("/all");

    await expect(page.getByText("Loaded Route Book")).toBeVisible();
});

test("admin book edits keep drafts until saved", async ({ page }) => {
    const savedEdits = [];
    page.on("request", (request) => {
        if (request.url().includes("/api/book/12/edit")) {
            savedEdits.push(JSON.parse(request.postData() || "{}"));
        }
    });
    await mockApi(page, makeSession({ isLogin: true, isAdmin: true }), {
        "/api/admin/book/list": {
            err: "ok",
            items: [{
                id: 12,
                title: "Original title",
                authors: ["Test Author"],
                category: "",
                comments: "",
                folder: "",
                languages: "",
                publisher: "",
                rating: 0,
                series: "",
                tags: [],
                book_type: 0,
            }],
            total: 1,
        },
        "/api/admin/book/fill": { err: "ok", status: { running: false } },
        "/api/admin/book/aifill": { err: "ok", status: { running: false } },
        "/api/admin/settings": { err: "ok", settings: {} },
        "/api/categories": { err: "ok", categories: [] },
    });

    await page.goto("/admin/books");
    const titleCell = page.getByRole("button", { name: "Original title" });
    await expect(titleCell).toBeVisible();

    await titleCell.click();
    const editDialog = page.getByRole("dialog");
    await expect(editDialog).toBeVisible();
    await editDialog.locator("textarea").fill("Discarded title");
    await editDialog.locator(".v-toolbar button").last().click();
    await expect(page.getByRole("button", { name: "Original title" })).toBeVisible();
    expect(savedEdits).toHaveLength(0);

    await page.getByRole("button", { name: "Original title" }).click();
    const confirmDialog = page.getByRole("dialog");
    await confirmDialog.locator("textarea").fill("Saved title");
    await confirmDialog.locator(".v-card-actions button").click();
    await expect(page.getByRole("button", { name: "Saved title" })).toBeVisible();
    await expect.poll(() => savedEdits).toEqual([{ title: "Saved title" }]);
});

test("protected deep links preserve next when login is required", async ({ page }) => {
    await mockApi(page, makeSession());

    await page.goto("/history?sort=recent");

    await expect(page).toHaveURL(/\/login\/\?next=/);
    expect(new URL(page.url()).searchParams.get("next")).toBe("/history?sort=recent");
});

test("authorized guests can open the shared TXT reader", async ({ page }) => {
    const unresolvedVuetifyComponents = [];
    page.on("console", (message) => {
        if (
            message.type() === "warning" &&
            /Failed to resolve component: v-(subheader|list-item-content)/.test(message.text())
        ) {
            unresolvedVuetifyComponents.push(message.text());
        }
    });
    await mockApi(page, makeSession({ isGuest: true }));

    await page.goto("/book/123/readtxt/");

    await expect.poll(() => new URL(page.url()).pathname.replace(/\/$/, "")).toBe("/book/123/readtxt");
    await expect(page.locator("#txt-main")).toBeVisible();
    expect(unresolvedVuetifyComponents).toHaveLength(0);
});

test("disabled modules redirect signed-in users to home", async ({ page }) => {
    await mockApi(page, makeSession({ isLogin: true, modules: { community: false } }));

    await page.goto("/memos");

    await expect(page).toHaveURL(/\/$/);
});

test("login page head title is applied through useHead", async ({ page }) => {
    await mockApi(page, makeSession());

    await page.goto("/login/");

    await expect(page.locator(".login-card")).toBeVisible();
    await expect(page).toHaveTitle(/Login \| Test/i);
});

test("expired session clears login state and blocks protected routes", async ({ page }) => {
    let loggedIn = true;
    await page.route((url) => url.pathname.startsWith("/api/"), (route) => {
        const pathname = new URL(route.request().url()).pathname;
        let body = { err: "ok", books: [], total: 0, items: [] };
        if (pathname === "/api/user/info") {
            body = makeSession({ isLogin: loggedIn });
        } else if (pathname === "/api/user/history") {
            body = loggedIn ? { err: "user.need_login" } : { err: "ok", books: [] };
        }
        return route.fulfill({
            status: 200,
            contentType: "application/json",
            body: JSON.stringify(body),
        });
    });

    await page.goto("/history");
    await expect(page).toHaveURL(/\/login\/\?next=/);

    loggedIn = false;
    await page.goto("/all");
    await expect(page).toHaveURL(/\/login\/\?next=/);
});

test("imports table selection follows Vuetify 4 model-value", async ({ page }) => {
    await mockApi(page, makeSession({ isLogin: true, isAdmin: true }), {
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
        "/api/admin/import/status": {
            err: "ok",
            importing: false,
            summary: { done: 0, todo: 1 },
        },
        "/api/admin/settings": { err: "ok", settings: {}, sns: [] },
        "/api/categories": { err: "ok", categories: [] },
    });

    await page.goto("/admin/imports");
    await expect(page.locator(".v-data-table tbody").getByText("Import Book", { exact: true })).toBeVisible();

    await page.locator(".v-data-table tbody input[type='checkbox']").first().check();
    await expect(page.getByRole("button", { name: /Import Selected/i })).toBeVisible();
});

test("mobile viewport shows login card and mobile search field", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await mockApi(page, makeSession());
    await page.goto("/login/");
    await expect(page.locator(".login-card")).toBeVisible();

    await mockApi(page, makeSession({ isLogin: true }));
    await page.goto("/all");
    await expect(page.locator(".v-app-bar")).toBeVisible();
    await page.locator(".v-app-bar button:has(.mdi-magnify)").first().click();
    await expect(page.locator(".mobile-search-field")).toBeVisible();
});

test("markdown reading guide sanitizes unsafe html and keeps safe formatting", async ({ page }) => {
    const book = {
        id: 12,
        title: "Markdown Book",
        author: "Test Author",
        authors: ["Test Author"],
        translators: [],
        publisher: "Publisher",
        category: "",
        tags: [],
        series: "",
        languages: "",
        rating: 0,
        comments: "",
        files: [],
        book_type: 0,
        cover: "",
        pubdate: "2024-01-01",
        state: { favorite: 0, wants: 0, read_state: 0 },
        mynexus_configured: false,
        ai_reading_guide: [
            "# Safe Heading",
            "",
            "**safe bold**",
            "",
            "<script>window.__xss = 1</script>",
            "<img src=x onerror=\"window.__xss = 2\">",
            "<a href=\"javascript:window.__xss = 3\">bad link</a>",
        ].join("\n"),
    };
    await mockApi(page, makeSession({ isLogin: true }), {
        "/api/book/12": { err: "ok", book },
        "/api/admin/settings": { err: "ok", settings: {}, sns: [] },
        "/api/categories": { err: "ok", categories: [] },
        "/api/user/info": makeSession({ isLogin: true }),
    });

    await page.goto("/book/12");
    await page.locator(".mynexus-section-tabs button").nth(1).click();

    const guide = page.locator(".mynexus-reading-guide");
    await expect(guide.locator("h1")).toHaveText("Safe Heading");
    await expect(guide.locator("strong")).toHaveText("safe bold");
    await expect(guide.locator("script")).toHaveCount(0);
    await expect(guide.locator("[onerror]")).toHaveCount(0);
    const hrefs = await guide.locator("a").evaluateAll((links) => links.map((a) => a.getAttribute("href") || ""));
    expect(hrefs.some((href) => href.toLowerCase().startsWith("javascript:"))).toBe(false);
    expect(await page.evaluate(() => window.__xss)).toBeUndefined();
});

test("language switch updates messages and Vuetify locale", async ({ page }) => {
    await mockApi(page, makeSession({ isLogin: true, isAdmin: true, language: "zh" }), {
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
        "/api/admin/settings": { err: "ok", settings: {}, sns: [] },
        "/api/user/language": { err: "ok" },
    });

    await page.goto("/admin/imports");
    const footer = page.locator(".v-data-table-footer").first();
    await expect(footer).toContainText("每页数目");

    await page.locator(".v-app-bar button:has(.mdi-translate)").click();
    await page.locator(".language-menu__item:visible").filter({ hasText: "English" }).click();
    await expect(footer).toContainText("Items per page");
    await expect.poll(() => page.evaluate(() => localStorage.getItem("ui_language"))).toBe("en");
    await expect(page.locator(".language-menu__item:visible")).toHaveCount(0);

    await page.locator(".v-app-bar button:has(.mdi-translate)").click();
    await page.locator(".language-menu__item:visible").filter({ hasText: "繁體中文" }).click();
    await expect(footer).toContainText("每頁項目");
    await expect.poll(() => page.evaluate(() => localStorage.getItem("ui_language"))).toBe("zh-TW");
    await expect(page.locator(".language-menu__item:visible")).toHaveCount(0);

    await page.locator(".v-app-bar button:has(.mdi-translate)").click();
    await page.locator(".language-menu__item:visible").filter({ hasText: "简体中文" }).click();
    await expect(footer).toContainText("每页数目");
    await expect.poll(() => page.evaluate(() => localStorage.getItem("ui_language"))).toBe("zh");
});

test("empty signup submission is blocked by form validation", async ({ page }) => {
    const signupRequests = [];
    page.on("request", (request) => {
        if (request.method() === "POST" && new URL(request.url()).pathname === "/api/user/sign_up") {
            signupRequests.push(request.url());
        }
    });
    await mockApi(page, makeSession({ requireLogin: true }), {
        "/api/access": { err: "ok" },
        "/api/user/sign_up": { err: "ok" },
    });
    await page.addInitScript(() => {
        localStorage.setItem("appearance_settings", JSON.stringify({ darkMode: false }));
    });

    await page.goto("/signup");
    await page.getByRole("button", { name: /注册|Register/i }).first().click();

    await expect(page.locator(".v-messages__message").first()).toBeVisible();
    expect(signupRequests).toHaveLength(0);

    const invalidField = page.locator(".v-field--error").first();
    await expect(invalidField).toHaveClass(/v-field--variant-outlined/);
    await invalidField.locator("input").focus();
    await expect
        .poll(() =>
            invalidField.evaluate((el) => {
                const outline = el.querySelector(".v-field__outline__start");
                return outline ? getComputedStyle(outline).borderTopColor : null;
            }),
        )
        .toBe("rgb(224, 49, 49)");
});

test("settings icon selector and metadata source chips remain interactive", async ({ page }) => {
    const pageErrors = [];
    page.on("pageerror", (error) => pageErrors.push(error.message));
    await mockApi(page, makeSession({ isLogin: true, isAdmin: true, language: "zh" }), {
        "/api/admin/settings": {
            err: "ok",
            site_url: "http://127.0.0.1:9000",
            settings: {
                site_icon: "favicon_1",
                site_theme: "dark",
                META_SELECTED_SOURCES: ["douban"],
                META_ALL_SOURCES: ["douban", "google", "amazon"],
            },
            sns: [],
            module_switches: { off: {}, on: {} },
        },
        "/api/admin/thanks/notes": { err: "ok", content: "" },
        "/api/categories": { err: "ok", categories: [] },
    });

    await page.goto("/admin/settings");
    const iconSelect = page.locator(".v-select").first();
    await iconSelect.click();
    const menuItems = page.locator(".v-overlay--active .v-list-item");
    await expect(menuItems.first()).toBeVisible();
    await menuItems.nth(2).click();
    await expect(page.locator(".v-overlay--active")).toHaveCount(0);

    await page.locator('[role="tab"]').filter({ hasText: /刮削与AI/ }).click();
    const sourceSelect = page.locator(".v-select").first();
    await sourceSelect.locator(".v-chip").first().click();
    await expect(sourceSelect).toHaveClass(/v-select--active-menu/);
    await expect(page.locator(".v-list-item:visible").filter({ hasText: "Google" }).first()).toBeVisible();
    expect(pageErrors).toEqual([]);
});

test("book category autocomplete updates category", async ({ page }) => {
    const categoryPosts = [];
    page.on("request", (request) => {
        if (request.method() === "POST" && new URL(request.url()).pathname === "/api/book/12/category") {
            categoryPosts.push(JSON.parse(request.postData() || "{}"));
        }
    });
    const book = {
        id: 12,
        title: "Category Book",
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
        files: [{ format: "EPUB", size: 2048 }],
        book_type: 0,
        cover: "",
        state: { favorite: 0, wants: 0, read_state: 0 },
        mynexus_configured: false,
        is_owner: true,
    };
    await mockApi(page, makeSession({ isLogin: true }), {
        "/api/book/12": { err: "ok", book },
        "/api/categories": { err: "ok", categories: [{ name: "Cat1" }, { name: "Cat2" }] },
        "/api/book/12/category": { err: "ok" },
        "/api/admin/settings": { err: "ok", settings: { BOOK_NAV: "", STAMP_POSITION: "bottom-right", DEVICES: [] }, sns: [] },
        "/api/user/devices": { err: "ok", devices: [] },
    });

    await page.goto("/book/12");
    await page.locator(".book-actions-toggle").click();
    await page
      .locator(".book-manage-actions .v-chip")
      .filter({ hasText: /类别|Category/ })
      .first()
      .click();
    const input = page.locator(".v-autocomplete input").first();
    await input.click();
    await page.locator(".v-list-item:visible").filter({ hasText: "Cat2" }).first().click();

    await expect.poll(() => categoryPosts).toEqual([{ category: "Cat2" }]);
    await expect(page.locator("span.text-medium-emphasis").filter({ hasText: /EPUB - 2KB/ })).toBeVisible();
});

test("homepage library charts render canvases when expanded", async ({ page }) => {
    await mockApi(page, makeSession({ isLogin: true }), {
        "/api/index": { err: "ok", homepage: null },
        "/api/library/stats": { err: "ok", stats: { total_books: 20, ebook_count: 18, physical_count: 2, month_new: 5 } },
        "/api/library/stats/size": { err: "ok", data: 123456789 },
        "/api/library/stats/monthly": {
            err: "ok",
            data: [
                { month: "2024-01", ebook: 10, physical: 2 },
                { month: "2024-02", ebook: 15, physical: 3 },
            ],
        },
        "/api/library/stats/tags": { err: "ok", data: [{ name: "TagA", count: 5 }] },
        "/api/library/stats/categories": {
            err: "ok",
            data: { items: [{ name: "Cat1", count: 10 }], uncategorized: 1 },
        },
    });

    await page.goto("/");
    await page.locator(".stats-toggle").click();

    await expect(page.locator(".lib-overview")).toBeVisible();
    await expect(page.locator(".lib-overview canvas")).toHaveCount(3);
});

test("homepage title keeps the site title template", async ({ page }) => {
    await mockApi(page, makeSession({ isLogin: true, language: "zh" }), {
        "/api/index": { err: "ok", homepage: null },
    });

    await page.goto("/");
    await expect(page).toHaveTitle(/首页 \| Test/);
});

test("book edit page strips hyphens when pasting ISBN", async ({ page }) => {
    await mockApi(page, makeSession({ isLogin: true }), {
        "/api/book/12": {
            err: "ok",
            book: {
                id: 12,
                title: "ISBN Book",
                authors: ["Test Author"],
                translators: [],
                series: "",
                series_index: 0,
                publisher: "",
                pubdate: "2024-01-01",
                languages: "",
                isbn: "",
                rating: 0,
                tags: [],
                ext_link: "",
                comments: "",
                files: [],
                book_type: 0,
            },
        },
        "/api/publisher": { err: "ok", items: [] },
        "/api/series": { err: "ok", items: [] },
        "/api/tag": { err: "ok", items: [] },
        "/api/authors/search": { err: "ok", authors: [] },
    });

    await page.goto("/book/12/edit");
    const isbnInput = page.locator(".book-edit-page .v-input", { hasText: /ISBN/ }).locator("input");
    await expect(isbnInput).toBeVisible();

    await isbnInput.evaluate((el) => {
        const clipboard = new DataTransfer();
        clipboard.setData("text/plain", "978-7-02-015233-4");
        el.dispatchEvent(
            new ClipboardEvent("paste", {
                bubbles: true,
                cancelable: true,
                clipboardData: clipboard,
            }),
        );
    });

    await expect(isbnInput).toHaveValue("9787020152334");
});
