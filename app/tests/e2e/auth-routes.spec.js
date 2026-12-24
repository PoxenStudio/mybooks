const { test, expect } = require("@playwright/test");

function makeSession({
    isLogin = false,
    isGuest = false,
    isAdmin = false,
    requireLogin = true,
    modules = {},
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
            language: "zh",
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
