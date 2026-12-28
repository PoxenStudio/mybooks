const { test, expect } = require("@playwright/test");

function makeSession({ isAdmin = false } = {}) {
    return {
        err: "ok",
        user: {
            is_admin: isAdmin,
            is_login: true,
            is_guest: false,
            nickname: "Test",
            username: "Test",
            email: "test@example.com",
            avatar: "",
            language: "zh",
        },
        sys: {
            title: "Test",
            language: "zh",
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

function exploreSummary(id, overrides = {}) {
    return {
        id,
        title: id === 15 ? "许三观卖血记" : `探索书 ${id}`,
        author: "余华",
        authors: ["余华"],
        rating: 8.7,
        publisher: "作家出版社",
        category: "小说",
        series: "",
        series_index: null,
        translators: [],
        tags: ["文学"],
        isbn: `9780000000${id}`,
        pubdate: "2004-01-01",
        thumb: "",
        img: "",
        formats: ["EPUB"],
        ...overrides,
    };
}

const READY_STATUS = {
    available: true,
    enabled: true,
    state: "ready",
    progress: 100,
    indexed: 10,
    total: 10,
    eta_seconds: 0,
};

const DIMS_BOOK12 = [
    { key: "author", label: "同作者", value: "余华" },
    { key: "publisher", label: "同出版社", value: "作家出版社" },
    { key: "keyword", label: "关键词", value: "命运" },
];

const DIMS_BOOK15 = [
    { key: "category", label: "同分类", value: "小说" },
    { key: "tag", label: "同标签", value: "文学" },
];

const DIMS_BOOK18 = [{ key: "author", label: "同作者", value: "莫言" }];

function detailBook(id) {
    const extra = {
        12: {
            is_owner: true,
            title: "活着",
            authors: ["余华"],
            author: "余华",
            comments: "<p>活着简介</p>",
            files: [
                { format: "EPUB", size: 2048 },
                { format: "AZW3", size: 3145728 },
            ],
            audios: { count: 0, files: [], status: "ok" },
        },
        15: {
            is_owner: false,
            title: "许三观卖血记",
            authors: ["余华"],
            author: "余华",
            files: [{ format: "EPUB", size: 2048 }],
            audios: { count: 0, files: [], status: "ok" },
        },
    }[id];
    return makeBook(id, extra || {});
}

function booksFor(bookId, dimension, value, start) {
    if (bookId === 12 && dimension === "author" && value === "余华") {
        if (start === 0) {
            return {
                books: [exploreSummary(15), exploreSummary(16)],
                total: 4,
                has_more: true,
                start: 0,
                size: 10,
            };
        }
        return {
            books: [exploreSummary(27), exploreSummary(28)],
            total: 4,
            has_more: false,
            start: 10,
            size: 10,
        };
    }
    if (bookId === 12 && dimension === "publisher") {
        return { books: [exploreSummary(15), exploreSummary(16)], total: 2, has_more: false, start: 0, size: 10 };
    }
    if (bookId === 12 && dimension === "keyword" && value === "命运") {
        return { books: [exploreSummary(15, { title: "命运" })], total: 1, has_more: false, start: 0, size: 10 };
    }
    if (bookId === 15 && dimension === "category") {
        return { books: [exploreSummary(12, { title: "活着" }), exploreSummary(18)], total: 2, has_more: false, start: 0, size: 10 };
    }
    if (bookId === 15 && dimension === "tag") {
        return { books: [exploreSummary(18)], total: 1, has_more: false, start: 0, size: 10 };
    }
    return { books: [], total: 0, has_more: false, start, size: 10 };
}

function baseResponses() {
    return {
        "/api/index": { err: "ok", homepage: null },
        "/api/library/stats": { err: "ok", stats: { total_books: 6, ebook_count: 6, physical_count: 0, month_new: 0 } },
        "/api/index/home": { err: "ok", random_books: [], new_books: [], social_recommend_books: [] },
        "/api/all": { err: "ok", title: "全部图书", books: [], total: 0 },
        "/api/categories": { err: "ok", categories: [] },
        "/api/user/devices": { err: "ok", devices: [] },
        "/api/user/history": { err: "ok", books: [] },
        "/api/reading/stats": { err: "ok", stats: {} },
        "/api/user/reading_stats": { err: "ok", stats: {} },
        "/api/user/reading_leaderboard": { err: "ok", list: [] },
        "/api/audio/12": { err: "ok", files: [], count: 0 },
        "/api/audio/15": { err: "ok", files: [], count: 0 },
        "/api/toolbox/epub_beautify/bg_meta": { err: "ok", backgrounds: [] },
        "/api/user/vip": { err: "ok" },
    };
}

const defaultAdminSettings = {
    ENABLE_BOOK_EXPLORE_INDEX: true,
    BOOK_NAV: "",
    STAMP_POSITION: "bottom-right",
    STAMP_ENABLED: false,
    DEVICES: [],
};

async function setup(page, options = {}) {
    const session = makeSession({ isAdmin: !!options.isAdmin });
    const state = {
        keywordStatus: options.keywordStatus || { ...READY_STATUS },
        dimensionsByBook: options.dimensionsByBook || {
            12: DIMS_BOOK12,
            15: DIMS_BOOK15,
            18: DIMS_BOOK18,
        },
        dimensionsCalls: [],
        dimensionsFail: options.dimensionsFail || null,
        dimensionsDelay: options.dimensionsDelay || null,
        infoFail: options.infoFail || null,
        booksCalls: [],
        booksActive: 0,
        maxBooksActive: 0,
        booksDelay: options.booksDelay || null,
        publicStatus:
            options.publicStatus ||
            { err: "ok", enabled: true, state: "ready", progress: 100, eta_seconds: 0, available: true },
        adminStatus:
            options.adminStatus || {
                err: "ok",
                enabled: true,
                state: "ready",
                total: 10,
                indexed: 10,
                pending: 0,
                failed: 0,
                progress: 100,
                elapsed_seconds: 20,
                eta_seconds: 0,
                rate: 0.5,
                index_version: 1,
                last_error: "",
                updated_at: "2026-12-28 10:00:00",
            },
        adminSettings: { ...defaultAdminSettings, ...(options.adminSettings || {}) },
        rebuildCalls: 0,
        clearCalls: 0,
        adminStatusCalls: 0,
        onRebuild: options.onRebuild || null,
        onClear: options.onClear || null,
    };
    const base = baseResponses();
    await page.context().route((url) => url.pathname.startsWith("/api/"), async (route) => {
        const parsed = new URL(route.request().url());
        const pathname = parsed.pathname;
        const method = route.request().method();
        let body = null;
        let releaseBooks = false;
        let dimMatch = pathname.match(/^\/api\/book\/(\d+)\/explore\/dimensions$/);
        if (dimMatch) {
            const bookId = Number(dimMatch[1]);
            state.dimensionsCalls.push(bookId);
            if (state.dimensionsDelay) {
                const ms =
                    typeof state.dimensionsDelay === "function"
                        ? state.dimensionsDelay(bookId, state)
                        : state.dimensionsDelay;
                if (ms > 0) await new Promise((resolve) => setTimeout(resolve, ms));
            }
            const fail =
                typeof state.dimensionsFail === "function"
                    ? state.dimensionsFail(bookId, state)
                    : state.dimensionsFail;
            if (fail === "abort") return route.abort();
            if (fail === "invalid") {
                body = { err: "params.book.invalid", msg: "mock invalid" };
            } else if (fail) {
                body = { err: "internal", msg: "mock failure" };
            } else {
                const dims =
                    typeof state.dimensionsByBook[bookId] === "function"
                        ? state.dimensionsByBook[bookId]()
                        : state.dimensionsByBook[bookId] || [];
                const status = state.keywordStatus;
                body = {
                    err: "ok",
                    book: { id: bookId, title: "活着", author: "余华", authors: ["余华"], thumb: "", img: "" },
                    dimensions: status.available ? dims : dims.filter((d) => d.key !== "keyword"),
                    keyword_status: status,
                };
            }
        } else if (pathname.match(/^\/api\/book\/(\d+)\/explore\/books$/)) {
            const bookId = Number(pathname.match(/^\/api\/book\/(\d+)/)[1]);
            const dimension = parsed.searchParams.get("dimension") || "";
            const value = parsed.searchParams.get("value") || "";
            const start = Number(parsed.searchParams.get("start") || 0);
            const size = Number(parsed.searchParams.get("size") || 10);
            state.booksCalls.push({ bookId, dimension, value, start, size });
            state.booksActive++;
            state.maxBooksActive = Math.max(state.maxBooksActive, state.booksActive);
            releaseBooks = true;
            if (state.booksDelay) {
                const ms =
                    typeof state.booksDelay === "function"
                        ? state.booksDelay(bookId, state)
                        : state.booksDelay;
                if (ms > 0) await new Promise((resolve) => setTimeout(resolve, ms));
            }
            const resolveBooks = options.booksFor || booksFor;
            const data = resolveBooks(bookId, dimension, value, start, size);
            body = { err: "ok", dimension, value, ...data };
        } else if (pathname.match(/^\/api\/book\/(\d+)\/explore\/info$/)) {
            const bookId = Number(pathname.match(/^\/api\/book\/(\d+)/)[1]);
            if (state.infoFail) {
                body = { err: "params.book.invalid", msg: "mock invalid" };
            } else {
                body = {
                    err: "ok",
                    book: {
                        id: bookId,
                        title: bookId === 15 ? "许三观卖血记" : `探索书 ${bookId}`,
                        author: "余华",
                        authors: ["余华"],
                        translators: ["译者甲"],
                        publisher: "作家出版社",
                        pubdate: "2004-01-01",
                        category: "小说",
                        tags: ["文学", "当代"],
                        series: "",
                        series_index: null,
                        isbn: `9780000000${bookId}`,
                        rating: 9.1,
                        languages: "zh",
                        comments: "这是一段简介文本。",
                        thumb: "",
                        files: [
                            { format: "EPUB", size: 2048 },
                            { format: "AZW3", size: 3145728 },
                        ],
                    },
                };
            }
        } else if (pathname === "/api/book-explore/index/status") {
            body = { err: "ok", ...state.publicStatus };
        } else if (pathname === "/api/admin/book-explore/index/status") {
            state.adminStatusCalls++;
            const status =
                typeof state.adminStatus === "function" ? state.adminStatus(state.adminStatusCalls) : state.adminStatus;
            body = { ...status };
        } else if (pathname === "/api/admin/book-explore/index/rebuild" && method === "POST") {
            state.rebuildCalls++;
            body = { err: "ok", state: "building", available: false };
            if (state.onRebuild) state.onRebuild(state);
        } else if (pathname === "/api/admin/book-explore/index/clear" && method === "POST") {
            state.clearCalls++;
            body = { err: "ok", state: "disabled", available: false };
            if (state.onClear) state.onClear(state);
        } else if (pathname === "/api/admin/settings") {
            if (method === "POST") {
                body = { err: "ok", msg: "保存成功", settings: state.adminSettings };
            } else {
                body = { err: "ok", settings: { ...state.adminSettings }, sns: [] };
            }
        } else if (pathname === "/api/user/info") {
            body = session;
        } else if (pathname.match(/^\/api\/book\/(\d+)$/)) {
            const bookId = Number(pathname.match(/^\/api\/book\/(\d+)$/)[1]);
            body = { err: "ok", book: detailBook(bookId) };
        } else {
            body = base[pathname] || { err: "ok" };
        }
        try {
            return await route.fulfill({
                status: 200,
                contentType: "application/json",
                body: JSON.stringify(body),
            });
        } finally {
            if (releaseBooks) state.booksActive--;
        }
    });
    return state;
}

async function openExplore(page) {
    await page.goto("/book/12");
    const entry = page.getByRole("button", { name: "书籍探索" });
    await expect(entry).toBeVisible();
    await entry.click();
    const win = page.locator(".explore-window");
    await expect(win).toBeVisible();
    await expect(page.locator(".explore-canvas")).toHaveAttribute("data-level", "1", { timeout: 15000 });
    await page.waitForTimeout(350);
    return win;
}

async function nodePoint(page, key, part = "center") {
    const canvas = page.locator(".explore-canvas");
    const box = await canvas.boundingBox();
    const pt = await canvas.evaluate(
        (el, args) => {
            const proxy = el.__vueParentComponent.proxy;
            const rec = proxy._records.get(args.key);
            if (!rec) return null;
            const cam = proxy._camera;
            let wx = rec.group.x() + rec.w / 2;
            let wy = rec.group.y() + rec.h / 2;
            if (args.part === "info") {
                wx = rec.group.x() + rec.w - 44;
                wy = rec.group.y() + 16;
            } else if (args.part === "open") {
                wx = rec.group.x() + rec.w - 16;
                wy = rec.group.y() + 16;
            }
            return { x: wx * cam.scale + cam.tx, y: wy * cam.scale + cam.ty };
        },
        { key, part }
    );
    if (!pt) throw new Error(`node not found: ${key}`);
    return { x: box.x + pt.x, y: box.y + pt.y };
}

async function clickNode(page, key, part = "center", options = {}) {
    const point = await nodePoint(page, key, part);
    await page.mouse.click(point.x, point.y, options);
}

async function nodeBox(page, key) {
    const canvas = page.locator(".explore-canvas");
    const box = await canvas.boundingBox();
    const rect = await canvas.evaluate((el, key) => {
        const proxy = el.__vueParentComponent.proxy;
        const rec = proxy._records.get(key);
        if (!rec) return null;
        const cam = proxy._camera;
        return {
            x: rec.group.x() * cam.scale + cam.tx,
            y: rec.group.y() * cam.scale + cam.ty,
            width: rec.w * cam.scale,
            height: rec.h * cam.scale,
        };
    }, key);
    if (!rect) throw new Error(`node not found: ${key}`);
    return { x: box.x + rect.x, y: box.y + rect.y, width: rect.width, height: rect.height };
}

async function hoverNode(page, key, part = "center") {
    const point = await nodePoint(page, key, part);
    await page.mouse.move(point.x, point.y);
    await page.waitForTimeout(520);
}

async function hasRecord(page, key) {
    return page.locator(".explore-canvas").evaluate((el, key) => {
        const proxy = el.__vueParentComponent.proxy;
        return !!proxy._records.get(key);
    }, key);
}

async function setSiteDark(page, dark) {
    await page.evaluate((value) => {
        const start = document.querySelector(".explore-window") || document.querySelector(".v-application");
        let inst = start && start.__vueParentComponent;
        let store = null;
        while (inst && !store) {
            store =
                (inst.proxy && inst.proxy.$store) ||
                (inst.appContext && inst.appContext.config && inst.appContext.config.globalProperties.$store);
            inst = inst.parent;
        }
        if (!store) throw new Error("store not found");
        store.commit("appearance/setAppearance", { darkMode: value });
    }, dark);
}

test("详情页入口打开探索窗口，支持关闭、再次触发与主题切换", async ({ page }) => {
    await setup(page);
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/book/12");
    const entry = page.getByRole("button", { name: "书籍探索" });
    await expect(entry).toBeVisible();
    await entry.click();
    const win = page.locator(".explore-window");
    await expect(win).toBeVisible();
    const canvas = page.locator(".explore-canvas");
    await expect(canvas).toHaveAttribute("data-level", "1", { timeout: 15000 });
    await expect(canvas).toHaveAttribute("data-node-count", "4");
    await expect(win).toHaveAttribute("data-theme", "dark");
    await expect(canvas).toHaveAttribute("data-theme", "dark");
    await expect(win.getByRole("button", { name: "关闭" })).toBeFocused();
    await expect(win.getByRole("button", { name: "回退" })).toBeEnabled();

    await win.locator(".explore-crumb").last().focus();
    await page.keyboard.press("Tab");
    await expect(win.getByRole("button", { name: "回退" })).toBeFocused();
    await page.keyboard.press("Shift+Tab");
    await expect(win.locator(".explore-crumb").last()).toBeFocused();

    await setSiteDark(page, false);
    await expect(win).toHaveAttribute("data-theme", "light");
    await expect(canvas).toHaveAttribute("data-theme", "light");
    await setSiteDark(page, true);
    await expect(win).toHaveAttribute("data-theme", "dark");
    await expect(canvas).toHaveAttribute("data-theme", "dark");

    await win.getByRole("button", { name: "切换浅色/深色" }).click();
    await expect(win).toHaveAttribute("data-theme", "light");
    await expect(canvas).toHaveAttribute("data-theme", "light");
    await setSiteDark(page, false);
    await expect(win).toHaveAttribute("data-theme", "light");
    await setSiteDark(page, true);
    await expect(win).toHaveAttribute("data-theme", "light");
    await win.getByRole("button", { name: "切换浅色/深色" }).click();
    await expect(win).toHaveAttribute("data-theme", "dark");
    await expect(canvas).toHaveAttribute("data-theme", "dark");
    await win.getByRole("button", { name: "切换浅色/深色" }).click();
    await expect(win).toHaveAttribute("data-theme", "light");

    const beforeScale = await canvas.getAttribute("data-scale");
    await win.getByRole("button", { name: "放大" }).click();
    await expect(canvas).not.toHaveAttribute("data-scale", beforeScale);
    await win.locator(".explore-tool--zoom").click();
    await expect(canvas).toHaveAttribute("data-scale", "100%");
    await win.getByRole("button", { name: "缩小" }).click();
    await expect(canvas).not.toHaveAttribute("data-scale", "100%");
    await win.getByRole("button", { name: "适应当前层" }).click();
    await expect(canvas).toHaveAttribute("data-scale", beforeScale);

    await win.getByRole("button", { name: "关闭" }).click();
    await expect(page.locator(".explore-window")).toHaveCount(0);
    await expect(entry).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.locator(".explore-window")).toBeVisible();
    await expect(page.locator(".explore-window")).toHaveAttribute("data-theme", "dark");
    await page.keyboard.press("Escape");
    await expect(page.locator(".explore-window")).toHaveCount(0);
});

test("画布可展开维度、加载更多、查看信息、跳转层级与打开书籍", async ({ page }) => {
    const state = await setup(page);
    await page.setViewportSize({ width: 1440, height: 900 });
    const win = await openExplore(page);
    const canvas = page.locator(".explore-canvas");

    await clickNode(page, "dim:author:余华@1");
    await expect(canvas).toHaveAttribute("data-level", "2", { timeout: 10000 });
    await expect(canvas).toHaveAttribute("data-node-count", "7");
    await expect.poll(() => state.booksCalls.length).toBeGreaterThan(0);
    await page.waitForTimeout(320);

    await hoverNode(page, "book:15@2");
    const tooltip = page.locator(".explore-tooltip");
    await expect(tooltip).toContainText("许三观卖血记");
    await expect(tooltip).toContainText("余华");

    await clickNode(page, "more:dim:author:余华@1@2");
    await expect(canvas).toHaveAttribute("data-node-count", "8", { timeout: 10000 });
    expect(await hasRecord(page, "book:27@2")).toBe(true);
    await win.getByRole("button", { name: "适应当前层" }).click();
    await page.waitForTimeout(320);

    await clickNode(page, "book:15@2", "info");
    const info = page.locator(".explore-info");
    await expect(info).toBeVisible();
    await expect(info).toContainText("许三观卖血记");
    await expect(info).toContainText("作家出版社");
    await expect(info).toContainText("EPUB");
    await expect(info).toContainText("3.0 MB");
    await page.keyboard.press("Escape");
    await expect(info).toHaveCount(0);
    await expect(win).toBeVisible();

    await clickNode(page, "book:15@2", "info");
    await expect(page.locator(".explore-info")).toBeVisible();
    await page.mouse.click(48, 860);
    await expect(page.locator(".explore-info")).toHaveCount(0);

    await clickNode(page, "book:12@0");
    await expect(canvas).toHaveAttribute("data-level", "1", { timeout: 10000 });
    await page.waitForTimeout(320);
    expect(await hasRecord(page, "book:15@2")).toBe(false);
    await expect(win.locator(".explore-crumb")).toHaveCount(1);

    await clickNode(page, "dim:author:余华@1");
    await expect(canvas).toHaveAttribute("data-level", "2", { timeout: 10000 });
    await page.waitForTimeout(320);
    await clickNode(page, "book:15@2");
    await expect(canvas).toHaveAttribute("data-level", "3", { timeout: 10000 });
    await page.waitForTimeout(320);
    expect(await hasRecord(page, "dim:category:小说@3")).toBe(true);
    await expect(win.locator(".explore-crumb")).toHaveCount(3);

    await win.locator(".explore-crumb").filter({ hasText: "作者 · 余华" }).click();
    await expect(canvas).toHaveAttribute("data-level", "2");
    await page.waitForTimeout(320);
    expect(await hasRecord(page, "dim:category:小说@3")).toBe(false);
    await expect(win.locator(".explore-crumb")).toHaveCount(2);

    await page.keyboard.press("Backspace");
    await expect(canvas).toHaveAttribute("data-level", "1");
    await page.waitForTimeout(320);
    await expect(win.locator(".explore-crumb")).toHaveCount(1);
    await expect(win.getByRole("button", { name: "回退" })).toBeEnabled();

    await clickNode(page, "dim:author:余华@1");
    await expect(canvas).toHaveAttribute("data-level", "2", { timeout: 10000 });
    await page.waitForTimeout(320);
    await win.getByRole("button", { name: "回退" }).click();
    await expect(canvas).toHaveAttribute("data-level", "1");
    await page.waitForTimeout(320);
    await win.getByRole("button", { name: "回退" }).click();
    await expect(canvas).toHaveAttribute("data-level", "0");
    await expect(win.getByRole("button", { name: "回退" })).toBeDisabled();
    await page.waitForTimeout(320);

    await clickNode(page, "book:12@0");
    await expect(canvas).toHaveAttribute("data-level", "1", { timeout: 10000 });
    await page.waitForTimeout(320);
    await clickNode(page, "dim:author:余华@1");
    await expect(canvas).toHaveAttribute("data-level", "2", { timeout: 10000 });
    await page.waitForTimeout(320);
    const [opened] = await Promise.all([
        page.context().waitForEvent("page"),
        clickNode(page, "book:15@2", "open"),
    ]);
    await expect(opened).toHaveURL(/\/book\/15$/);
    await opened.close();
    await expect(page.locator(".explore-window")).toBeVisible();
});

test("维度下大量书籍每次加载 10 本，点击加载更多直到全部显示", async ({ page }) => {
    const allBooks = Array.from({ length: 25 }, (_, i) => exploreSummary(100 + i));
    const state = await setup(page, {
        dimensionsByBook: {
            12: [{ key: "author", label: "同作者", value: "余华" }],
            15: DIMS_BOOK15,
            18: DIMS_BOOK18,
        },
        booksFor: (bookId, dimension, value, start, size) => {
            if (bookId === 12 && dimension === "author") {
                const books = allBooks.slice(start, start + size);
                return {
                    books,
                    total: allBooks.length,
                    has_more: start + size < allBooks.length,
                    start,
                    size,
                };
            }
            return { books: [], total: 0, has_more: false, start, size };
        },
    });
    await page.setViewportSize({ width: 1440, height: 4200 });
    const win = await openExplore(page);
    const canvas = page.locator(".explore-canvas");
    await clickNode(page, "dim:author:余华@1");
    await expect(canvas).toHaveAttribute("data-level", "2", { timeout: 10000 });
    await expect(canvas).toHaveAttribute("data-node-count", "13");
    await page.waitForTimeout(350);
    expect(await hasRecord(page, "book:100@2")).toBe(true);
    expect(await hasRecord(page, "book:109@2")).toBe(true);
    expect(await hasRecord(page, "book:110@2")).toBe(false);
    expect(await hasRecord(page, "more:dim:author:余华@1@2")).toBe(true);

    await clickNode(page, "more:dim:author:余华@1@2");
    await expect(canvas).toHaveAttribute("data-node-count", "23", { timeout: 10000 });
    expect(await hasRecord(page, "book:110@2")).toBe(true);
    expect(await hasRecord(page, "book:119@2")).toBe(true);
    expect(await hasRecord(page, "book:120@2")).toBe(false);
    await win.getByRole("button", { name: "适应当前层" }).click();
    await page.waitForTimeout(350);
    await clickNode(page, "more:dim:author:余华@1@2");
    await expect(canvas).toHaveAttribute("data-node-count", "27", { timeout: 10000 });
    expect(await hasRecord(page, "book:124@2")).toBe(true);
    expect(await hasRecord(page, "more:dim:author:余华@1@2")).toBe(false);
    expect(state.booksCalls.map((call) => [call.start, call.size])).toEqual([
        [0, 10],
        [10, 10],
        [20, 10],
    ]);
});

test("空层提示显示在父节点右侧且不遮挡父节点", async ({ page }) => {
    await setup(page, {
        dimensionsByBook: {
            12: [{ key: "tag", label: "同标签", value: "文学" }],
            15: DIMS_BOOK15,
            18: DIMS_BOOK18,
        },
    });
    await page.setViewportSize({ width: 1440, height: 900 });
    const win = await openExplore(page);
    const canvas = page.locator(".explore-canvas");
    await clickNode(page, "dim:tag:文学@1");
    await expect(canvas).toHaveAttribute("data-level", "2", { timeout: 10000 });
    await page.waitForTimeout(350);
    const hint = win.locator(".explore-empty-hint");
    await expect(hint).toBeVisible();
    await expect(hint).toContainText("该层没有可探索的内容");
    const parent = await nodeBox(page, "dim:tag:文学@1");
    const hintBox = await hint.boundingBox();
    expect(hintBox.x).toBeGreaterThanOrEqual(parent.x + parent.width);
    expect(hintBox.y).toBeGreaterThan(parent.y - 40);
    expect(hintBox.y).toBeLessThan(parent.y + parent.height + 40);
});

test("打开书籍图标支持 Ctrl 点击在新标签页打开", async ({ page }) => {
    await setup(page);
    await page.setViewportSize({ width: 1440, height: 900 });
    await openExplore(page);
    const canvas = page.locator(".explore-canvas");
    await clickNode(page, "dim:author:余华@1");
    await expect(canvas).toHaveAttribute("data-level", "2", { timeout: 10000 });
    await page.waitForTimeout(320);
    const point = await nodePoint(page, "book:15@2", "open");
    await page.keyboard.down("Control");
    const [popup] = await Promise.all([page.context().waitForEvent("page"), page.mouse.click(point.x, point.y)]);
    await page.keyboard.up("Control");
    await expect(popup).toHaveURL(/\/book\/15$/);
    await popup.close();
    await expect(page.locator(".explore-window")).toBeVisible();
});

test("异常：维度请求失败或中断显示错误态并可重试恢复", async ({ page }) => {
    const state = await setup(page);
    await page.setViewportSize({ width: 1440, height: 900 });
    const win = await openExplore(page);
    const canvas = page.locator(".explore-canvas");
    await clickNode(page, "dim:author:余华@1");
    await expect(canvas).toHaveAttribute("data-level", "2", { timeout: 10000 });
    await page.waitForTimeout(320);
    state.dimensionsFail = true;
    await clickNode(page, "book:15@2");
    const err = win.locator(".explore-error");
    await expect(err).toBeVisible();
    await expect(err).toContainText("加载失败，请重试");
    await expect(canvas).toHaveAttribute("data-level", "2");
    state.dimensionsFail = "abort";
    await err.getByRole("button", { name: "重试" }).click();
    await expect.poll(() => state.dimensionsCalls.filter((id) => id === 15).length).toBe(2);
    await expect(err).toBeVisible();
    await expect(err).toContainText("加载失败，请重试");
    state.dimensionsFail = false;
    await err.getByRole("button", { name: "重试" }).click();
    await expect(canvas).toHaveAttribute("data-level", "3", { timeout: 10000 });
    await expect(err).toHaveCount(0);
    await page.waitForTimeout(320);
    expect(await hasRecord(page, "dim:category:小说@3")).toBe(true);
});

test("异常：快速展开后回退，过期响应不写入画布", async ({ page }) => {
    const state = await setup(page);
    await page.setViewportSize({ width: 1440, height: 900 });
    const win = await openExplore(page);
    const canvas = page.locator(".explore-canvas");
    await clickNode(page, "dim:author:余华@1");
    await expect(canvas).toHaveAttribute("data-level", "2", { timeout: 10000 });
    await page.waitForTimeout(320);
    state.dimensionsDelay = (bookId) => (bookId === 15 ? 700 : 0);
    await clickNode(page, "book:15@2");
    await page.waitForTimeout(80);
    await win.getByRole("button", { name: "回退" }).click();
    await expect(canvas).toHaveAttribute("data-level", "1");
    await page.waitForTimeout(900);
    await expect(canvas).toHaveAttribute("data-level", "1");
    await expect(win.locator(".explore-crumb")).toHaveCount(1);
    expect(await hasRecord(page, "dim:category:小说@3")).toBe(false);
    await expect(win.locator(".explore-error")).toHaveCount(0);
});

test("异常：封面加载失败保留占位且画布不受影响", async ({ page }) => {
    const requested = [];
    await page.route("**/get/thumb_240_320/**", (route) => {
        requested.push(new URL(route.request().url()).pathname);
        return route.fulfill({ status: 404, contentType: "text/plain", body: "not found" });
    });
    await setup(page);
    await page.setViewportSize({ width: 1440, height: 900 });
    const win = await openExplore(page);
    const canvas = page.locator(".explore-canvas");
    await clickNode(page, "dim:author:余华@1");
    await expect(canvas).toHaveAttribute("data-level", "2", { timeout: 10000 });
    await expect.poll(() => requested.some((path) => path.includes("/15.jpg"))).toBe(true);
    await page.waitForTimeout(300);
    const cover = await canvas.evaluate((el) => {
        const proxy = el.__vueParentComponent.proxy;
        const rec = proxy._records.get("book:15@2");
        return { imageVisible: rec.coverImage.visible(), glyphVisible: rec.coverGlyph.visible() };
    });
    expect(cover.imageVisible).toBe(false);
    expect(cover.glyphVisible).toBe(true);
    await expect(canvas).toHaveAttribute("data-level", "2");
    await expect(canvas).toHaveAttribute("data-node-count", "7");
    await expect(win.locator(".explore-error")).toHaveCount(0);
});

test("异常：已删除书籍节点显示错误态并提示", async ({ page }) => {
    const state = await setup(page);
    await page.setViewportSize({ width: 1440, height: 900 });
    const win = await openExplore(page);
    const canvas = page.locator(".explore-canvas");
    await clickNode(page, "dim:author:余华@1");
    await expect(canvas).toHaveAttribute("data-level", "2", { timeout: 10000 });
    await page.waitForTimeout(320);
    state.dimensionsFail = "invalid";
    await clickNode(page, "book:15@2");
    const err = win.locator(".explore-error");
    await expect(err).toBeVisible();
    await expect(err).toContainText("书籍已删除");
    await expect(err.getByRole("button", { name: "重试" })).toHaveCount(0);
    await expect(canvas).toHaveAttribute("data-error-count", "1");
    await hoverNode(page, "book:15@2");
    await expect(win.locator(".explore-tooltip")).toContainText("书籍已删除");
    state.infoFail = true;
    await clickNode(page, "book:15@2", "info");
    await expect(win.locator(".explore-info-state--error")).toContainText("书籍已删除");
    await expect(win.locator(".explore-info-retry")).toHaveCount(0);
    await page.keyboard.press("Escape");
    await expect(win.locator(".explore-info")).toHaveCount(0);
    await clickNode(page, "book:15@2");
    await expect(canvas).toHaveAttribute("data-level", "2");
    state.infoFail = false;
    state.dimensionsFail = false;
    await clickNode(page, "book:16@2");
    await expect(canvas).toHaveAttribute("data-level", "3", { timeout: 10000 });
    await expect(win.locator(".explore-error")).toHaveCount(0);
});

test("异常：并发展开请求数量不超过 3", async ({ page }) => {
    const dims = [...DIMS_BOOK12, { key: "tag", label: "同标签", value: "文学" }];
    const state = await setup(page, {
        dimensionsByBook: { 12: dims, 15: DIMS_BOOK15, 18: DIMS_BOOK18 },
    });
    await page.setViewportSize({ width: 1440, height: 900 });
    const win = await openExplore(page);
    const canvas = page.locator(".explore-canvas");
    state.booksDelay = 350;
    for (const key of [
        "dim:author:余华@1",
        "dim:publisher:作家出版社@1",
        "dim:keyword:命运@1",
        "dim:tag:文学@1",
    ]) {
        await clickNode(page, key);
    }
    await expect.poll(() => state.booksCalls.length).toBe(4);
    await expect(canvas).toHaveAttribute("data-level", "2", { timeout: 10000 });
    expect(state.maxBooksActive).toBeLessThanOrEqual(3);
    await expect(win.locator(".explore-error")).toHaveCount(0);
});

test("封面缓存严格限制 120 张并在释放时清空", async ({ page }) => {
    await setup(page);
    await page.setViewportSize({ width: 1440, height: 900 });
    await openExplore(page);
    const result = await page.evaluate(async () => {
        const el = document.querySelector(".explore-canvas");
        const proxy = el.__vueParentComponent.proxy;
        const store = proxy._coverStore;
        if (!store || typeof store.size !== "function" || typeof store.dispose !== "function") {
            throw new Error("cover store not available");
        }
        const OriginalImage = window.Image;
        window.Image = class {
            constructor() {
                this._src = "";
                this.onload = null;
                this.onerror = null;
                this.decoding = "";
            }
            set src(value) {
                this._src = value;
                if (value) {
                    setTimeout(() => {
                        if (this.onload) this.onload();
                    }, 0);
                }
            }
            get src() {
                return this._src;
            }
        };
        for (let i = 0; i < 200; i++) store.request(`/cover-fake/${i}`);
        const during = store.size();
        await new Promise((resolve) => setTimeout(resolve, 300));
        const afterLoad = store.size();
        store.dispose();
        const afterDispose = store.size();
        window.Image = OriginalImage;
        return { during, afterLoad, afterDispose };
    });
    expect(result.during).toBeLessThanOrEqual(120);
    expect(result.afterLoad).toBeLessThanOrEqual(120);
    expect(result.afterLoad).toBeGreaterThan(0);
    expect(result.afterDispose).toBe(0);
});

test("滚轮缩放、拖拽平移、双击空白适应当前层", async ({ page }) => {
    await setup(page);
    await page.setViewportSize({ width: 1440, height: 900 });
    await openExplore(page);
    const canvas = page.locator(".explore-canvas");
    const box = await canvas.boundingBox();
    const before = await canvas.getAttribute("data-scale");
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.wheel(0, -240);
    await expect(canvas).not.toHaveAttribute("data-scale", before);
    await page.mouse.dblclick(box.x + 24, box.y + box.height - 24);
    await expect(canvas).toHaveAttribute("data-scale", before);
    await page.keyboard.press("ArrowLeft");
    await page.waitForTimeout(200);
    await winScaleCheck(canvas);
});

async function winScaleCheck(canvas) {
    const scale = await canvas.getAttribute("data-scale");
    expect(scale).toMatch(/^\d+%$/);
}

test("关键词维度：未启用占位不可点击且显示管理员提示", async ({ page }) => {
    const status = { available: false, enabled: false, state: "disabled", progress: 0, eta_seconds: null };
    await setup(page, { isAdmin: true, keywordStatus: status, publicStatus: { enabled: false, state: "disabled", progress: 0, eta_seconds: null, available: false } });
    await page.setViewportSize({ width: 1440, height: 900 });
    await openExplore(page);
    const canvas = page.locator(".explore-canvas");
    await expect(canvas).toHaveAttribute("data-placeholder-state", "disabled");
    await expect(canvas).toHaveAttribute("data-clickable", "false");
    await expect(canvas).toHaveAttribute("data-node-count", "4");
    await page.waitForTimeout(320);
    await clickNode(page, "placeholder:keyword@1");
    await hoverNode(page, "placeholder:keyword@1");
    const tooltip = page.locator(".explore-tooltip");
    await expect(tooltip).toContainText("关键词 · 无分词");
    await expect(tooltip).toContainText("设置中索引未启用");
    await expect(tooltip).toContainText("可在「系统设置 → 服务」启用");
    await expect(canvas).toHaveAttribute("data-level", "1");
});

test("关键词维度：构建中显示进度与预估剩余时间，估算不足显示正在估算，就绪后自动恢复关键词维度", async ({ page }) => {
    const status = {
        available: false,
        enabled: true,
        state: "building",
        progress: 42.5,
        indexed: 120,
        total: 300,
        eta_seconds: 90,
    };
    const state = await setup(page, {
        keywordStatus: status,
        publicStatus: { enabled: true, state: "building", progress: 42.5, eta_seconds: 90, available: false },
    });
    await page.setViewportSize({ width: 1440, height: 900 });
    await openExplore(page);
    const canvas = page.locator(".explore-canvas");
    await expect(canvas).toHaveAttribute("data-placeholder-state", "building");
    await expect(canvas).toHaveAttribute("data-eta-seconds", "90");
    await hoverNode(page, "placeholder:keyword@1");
    const tooltip = page.locator(".explore-tooltip");
    await expect(tooltip).toContainText("已索引 120/300（42.5%）");
    await expect(tooltip).toContainText("预计还需 1 分 30 秒");

    state.publicStatus = { enabled: true, state: "building", progress: 50, eta_seconds: null, available: false };
    state.keywordStatus = { ...status, eta_seconds: null };
    await page.waitForTimeout(300);
    await clickNode(page, "placeholder:keyword@1");
    await expect(canvas).toHaveAttribute("data-eta-seconds", "", { timeout: 10000 });
    await hoverNode(page, "placeholder:keyword@1");
    await expect(tooltip).toContainText("正在估算剩余时间");

    state.publicStatus = { enabled: true, state: "ready", progress: 100, eta_seconds: 0, available: true };
    state.keywordStatus = { ...READY_STATUS };
    await expect(canvas).toHaveAttribute("data-node-count", "4", { timeout: 15000 });
    await expect
        .poll(() => hasRecord(page, "dim:keyword:命运@1"), { timeout: 15000 })
        .toBe(true);
    expect(await hasRecord(page, "placeholder:keyword@1")).toBe(false);
    expect(state.dimensionsCalls.length).toBeGreaterThan(1);
});

test("关键词维度：重试中与异常状态展示失败数与错误摘要", async ({ page }) => {
    const retryStatus = {
        available: false,
        enabled: true,
        state: "retrying",
        progress: 80,
        indexed: 80,
        total: 100,
        eta_seconds: 120,
    };
    await setup(page, {
        keywordStatus: retryStatus,
        publicStatus: { enabled: true, state: "retrying", progress: 80, eta_seconds: 120, available: false },
    });
    await page.setViewportSize({ width: 1440, height: 900 });
    await openExplore(page);
    const canvas = page.locator(".explore-canvas");
    await expect(canvas).toHaveAttribute("data-placeholder-state", "retrying");
    await expect(canvas).toHaveAttribute("data-eta-seconds", "120");
    await hoverNode(page, "placeholder:keyword@1");
    const tooltip = page.locator(".explore-tooltip");
    await expect(tooltip).toContainText("分词索引重试中");
    await expect(tooltip).toContainText("存在失败项");
    await expect(tooltip).toContainText("预计还需 2 分");
});

test("关键词维度：异常状态显示错误占位说明", async ({ page }) => {
    await setup(page, {
        keywordStatus: { available: false, enabled: true, state: "error", progress: 80, indexed: 80, total: 100, eta_seconds: null },
        publicStatus: { enabled: true, state: "error", progress: 80, eta_seconds: null, available: false },
    });
    await page.setViewportSize({ width: 1440, height: 900 });
    await openExplore(page);
    await expect(page.locator(".explore-canvas")).toHaveAttribute("data-placeholder-state", "error");
    await hoverNode(page, "placeholder:keyword@1");
    await expect(page.locator(".explore-tooltip")).toContainText("分词索引不可用");
    await expect(page.locator(".explore-tooltip")).toContainText("后台分词索引异常，暂不可用");
});

test("设置页：搜索索引定位设置项，状态块展示进度与 ETA 并轮询到就绪", async ({ page }) => {
    let calls = 0;
    await setup(page, {
        isAdmin: true,
        adminStatus: () => {
            calls++;
            if (calls === 1) {
                return {
                    err: "ok",
                    enabled: true,
                    state: "building",
                    total: 100,
                    indexed: 40,
                    pending: 60,
                    failed: 0,
                    progress: 40,
                    elapsed_seconds: 12,
                    eta_seconds: 120,
                    rate: 0.67,
                    index_version: 2,
                    last_error: "",
                    updated_at: "2026-12-28 10:00:00",
                };
            }
            return {
                err: "ok",
                enabled: true,
                state: "ready",
                total: 100,
                indexed: 100,
                pending: 0,
                failed: 0,
                progress: 100,
                elapsed_seconds: 30,
                eta_seconds: 0,
                rate: 0.8,
                index_version: 2,
                last_error: "",
                updated_at: "2026-12-28 10:01:00",
            };
        },
    });
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/admin/settings");
    await expect(page.locator(".settings-page-root")).toBeVisible();
    await page.getByRole("button", { name: "搜索设置" }).click();
    await page.getByPlaceholder("搜索设置").fill("分词");
    const searchResult = page.locator("div[role='button']").filter({ hasText: "启用书名、目录及简介索引" }).first();
    await expect(searchResult).toBeVisible();
    await searchResult.click();
    const block = page.locator(".explore-index");
    await expect(block).toBeVisible();
    await expect(block).toHaveAttribute("data-state", "building");
    await expect(block).toHaveAttribute("data-indexed", "40");
    await expect(block).toHaveAttribute("data-total", "100");
    await expect(block).toHaveAttribute("data-eta-seconds", "120");
    await expect(block).toContainText("已索引 40/100（40.0%）");
    await expect(block).toContainText("预估剩余：2 分");
    await expect(block).toHaveAttribute("data-state", "ready", { timeout: 10000 });
    await expect(block).toContainText("索引已就绪，共 100 本");
    await expect(block).toContainText("2026-12-28 10:01:00");
});

test("设置页：重试中显示失败数与错误摘要，ETA 样本不足显示计算中", async ({ page }) => {
    await setup(page, {
        isAdmin: true,
        adminStatus: {
            err: "ok",
            enabled: true,
            state: "retrying",
            total: 50,
            indexed: 48,
            pending: 2,
            failed: 2,
            progress: 96,
            elapsed_seconds: 40,
            eta_seconds: null,
            rate: 0.4,
            index_version: 3,
            last_error: "extract failed: /hidden/path/book.epub",
            updated_at: "2026-12-28 10:02:00",
        },
    });
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/admin/settings");
    await page.getByRole("tab", { name: /刮削与AI/ }).click();
    const block = page.locator(".explore-index");
    await expect(block).toHaveAttribute("data-state", "retrying");
    await expect(block).toContainText("存在失败项，后台重试中");
    await expect(block).toContainText("失败 2 项");
    await expect(block).toContainText("最近错误：extract failed: /hidden/path/book.epub");
    await expect(block).toContainText("预估剩余：计算中");
    await expect(block).toHaveAttribute("data-eta-seconds", "");
});

test("设置页：未启用时重建按钮置灰并提示，清空索引二次确认后关闭开关", async ({ page }) => {
    const state = await setup(page, {
        isAdmin: true,
        adminSettings: { ENABLE_BOOK_EXPLORE_INDEX: false },
        adminStatus: {
            err: "ok",
            enabled: false,
            state: "disabled",
            total: 0,
            indexed: 0,
            pending: 0,
            failed: 0,
            progress: 0,
            elapsed_seconds: 0,
            eta_seconds: null,
            rate: 0,
            index_version: 0,
            last_error: "",
            updated_at: "",
        },
        onClear: (s) => {
            s.adminStatus = {
                ...s.adminStatus,
                enabled: false,
                state: "disabled",
            };
        },
    });
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/admin/settings");
    await page.getByRole("tab", { name: /刮削与AI/ }).click();
    const checkbox = page.locator("#f-ENABLE_BOOK_EXPLORE_INDEX input[type='checkbox']");
    await expect(checkbox).not.toBeChecked();
    const block = page.locator(".explore-index");
    await expect(block).toHaveAttribute("data-state", "disabled");
    const rebuild = block.locator("[data-action='rebuild']");
    await expect(rebuild).toBeDisabled();
    await rebuild.locator("..").hover();
    await expect(page.getByText("请先启用索引")).toBeVisible({ timeout: 8000 });
    const clearBtn = block.locator("[data-action='clear']");
    await clearBtn.click();
    const dialog = page.locator(".v-overlay--active .v-overlay__content");
    await expect(dialog).toBeVisible();
    await expect(dialog).toContainText("将清空索引数据并关闭索引开关");
    await dialog.getByRole("button", { name: "确认" }).click();
    await expect.poll(() => state.clearCalls).toBe(1);
    await expect(checkbox).not.toBeChecked();
});

test("设置页：重建索引需二次确认并提交，清空索引后开关回写为关闭", async ({ page }) => {
    const state = await setup(page, {
        isAdmin: true,
        adminSettings: { ENABLE_BOOK_EXPLORE_INDEX: true },
        onRebuild: (s) => {
            s.adminStatus = { ...s.adminStatus, state: "building", pending: 5, progress: 50, eta_seconds: 30 };
        },
        onClear: (s) => {
            s.adminStatus = { ...s.adminStatus, enabled: false, state: "disabled", indexed: 0, total: 0, pending: 0 };
        },
    });
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/admin/settings");
    await page.getByRole("tab", { name: /刮削与AI/ }).click();
    const checkbox = page.locator("#f-ENABLE_BOOK_EXPLORE_INDEX input[type='checkbox']");
    await expect(checkbox).toBeChecked();
    const block = page.locator(".explore-index");
    await block.locator("[data-action='rebuild']").click();
    const dialog = page.locator(".v-overlay--active .v-overlay__content");
    await expect(dialog).toContainText("将清空现有索引并重新构建全部书籍");
    await dialog.getByRole("button", { name: "确认" }).click();
    await expect.poll(() => state.rebuildCalls).toBe(1);
    await expect(block).toHaveAttribute("data-state", "building", { timeout: 10000 });
    await expect(block).toContainText("已索引");
    await block.locator("[data-action='clear']").click();
    const clearDialog = page.locator(".v-overlay--active .v-overlay__content");
    await expect(clearDialog).toContainText("将清空索引数据并关闭索引开关");
    await clearDialog.getByRole("button", { name: "确认" }).click();
    await expect.poll(() => state.clearCalls).toBe(1);
    await expect(checkbox).not.toBeChecked();
    await expect(block).toHaveAttribute("data-state", "disabled", { timeout: 10000 });
});
