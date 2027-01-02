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

function homeResponses(books = {}) {
    const random = books.random || [makeBook(1)];
    const recent = books.new || [makeBook(2, { reason: { type: "popular", value: 10 } })];
    return {
        "/api/index": { err: "ok", homepage: null },
        "/api/library/stats": { err: "ok", stats: { total_books: 6, ebook_count: 6, physical_count: 0, month_new: 0 } },
        "/api/index/home": {
            err: "ok",
            random_books: random,
            new_books: recent,
            social_recommend_books: books.social || [],
        },
    };
}

const longHtmlComment = [
    "<p>第一段很长的简介内容，用来测试卡片内简介是否会被截断到两行以内，不应该把卡片撑开或者溢出卡片边界。</p>",
    "<p>第二段也很长，继续测试自动截断行为，迁移前这里是两行省略，不应该完整显示所有段落。</p>",
    "<p>第三段同样很长，继续测试自动截断行为。</p>",
].join("");

test("P-1 header avatar keeps left spacing without moving the title", async ({ page }) => {
    await mockApi(page, makeSession(), homeResponses());
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/");

    const button = page.locator(".avatar-toggle");
    await expect(button).toBeVisible();
    const metrics = await page.evaluate(() => {
        const btn = document.querySelector(".avatar-toggle");
        const avatar = btn.querySelector(".v-avatar");
        const title = document.querySelector(".v-toolbar-title");
        return {
            buttonX: btn.getBoundingClientRect().x,
            avatarX: avatar.getBoundingClientRect().x,
            titleX: title ? title.getBoundingClientRect().x : null,
            buttonOverflow: getComputedStyle(btn).overflow,
            avatarAnimation: getComputedStyle(avatar).animationName,
        };
    });
    expect(metrics.buttonX).toBeGreaterThanOrEqual(15);
    expect(metrics.buttonX).toBeLessThanOrEqual(17);
    expect(metrics.avatarX).toBeGreaterThanOrEqual(11);
    expect(metrics.avatarX).toBeLessThanOrEqual(14);
    expect(metrics.titleX).toBeGreaterThanOrEqual(60);
    expect(metrics.titleX).toBeLessThanOrEqual(64);
    expect(metrics.buttonOverflow).toBe("visible");
    expect(metrics.avatarAnimation).toBe("breathing-avatar");
});

test("P-2 sidebar items keep single-layer background and compact metrics", async ({ page }) => {
    await page.addInitScript(() => {
        localStorage.setItem("drawerSidebar", "true");
        localStorage.setItem("drawerMiniVariant", "false");
    });
    await mockApi(page, makeSession(), homeResponses());
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/");

    const drawer = page.locator(".app-navigation-drawer");
    await expect(drawer).toBeVisible();
    const measure = (locator) => locator.evaluate((item) => {
        const prepend = item.querySelector(".v-list-item__prepend");
        const icon = item.querySelector(".v-icon, img");
        const title = item.querySelector(".v-list-item-title");
        return {
            height: item.getBoundingClientRect().height,
            bg: getComputedStyle(item).backgroundColor,
            prependBg: prepend ? getComputedStyle(prepend).backgroundColor : null,
            iconX: icon ? icon.getBoundingClientRect().x : null,
            titleX: title ? title.getBoundingClientRect().x : null,
        };
    });

    const activeItem = drawer.locator(".v-list-item").filter({ hasText: "首页" }).first();
    await expect(activeItem).toBeVisible();
    const active = await measure(activeItem);
    expect(active.height).toBeGreaterThanOrEqual(43);
    expect(active.height).toBeLessThanOrEqual(45);
    expect(active.prependBg).toBe("rgba(0, 0, 0, 0)");
    expect(active.bg).not.toBe("rgba(0, 0, 0, 0)");
    expect(active.iconX).toBeGreaterThanOrEqual(15);
    expect(active.iconX).toBeLessThanOrEqual(17);
    expect(active.titleX).toBeGreaterThanOrEqual(47);
    expect(active.titleX).toBeLessThanOrEqual(49);

    const hoverItem = drawer.locator(".v-list-item").filter({ hasText: "有声书" }).first();
    await hoverItem.hover();
    await page.waitForTimeout(150);
    const hover = await measure(hoverItem);
    expect(hover.height).toBeGreaterThanOrEqual(43);
    expect(hover.height).toBeLessThanOrEqual(45);
    expect(hover.prependBg).toBe("rgba(0, 0, 0, 0)");
    expect(hover.bg).not.toBe("rgba(0, 0, 0, 0)");
    expect(hover.iconX).toBeGreaterThanOrEqual(15);
    expect(hover.iconX).toBeLessThanOrEqual(17);
    expect(hover.titleX).toBeGreaterThanOrEqual(47);
    expect(hover.titleX).toBeLessThanOrEqual(49);

    const loginItem = drawer.locator(".login-button");
    if (await loginItem.count()) {
        const login = await measure(loginItem);
        expect(login.height).toBeGreaterThanOrEqual(43);
        expect(login.height).toBeLessThanOrEqual(45);
        expect(login.prependBg).toBe("rgba(0, 0, 0, 0)");
    }
});

test("P-2 sidebar login button keeps compact metrics", async ({ page }) => {
    await page.addInitScript(() => {
        localStorage.setItem("drawerSidebar", "true");
        localStorage.setItem("drawerMiniVariant", "false");
    });
    const session = makeSession({ isLogin: false });
    session.sys.allow.require_login = false;
    await mockApi(page, session, homeResponses());
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/");

    const drawer = page.locator(".app-navigation-drawer");
    await expect(drawer).toBeVisible();
    const loginItem = drawer.locator(".login-button");
    await expect(loginItem).toBeVisible();
    const login = await loginItem.evaluate((item) => {
        const prepend = item.querySelector(".v-list-item__prepend");
        const icon = item.querySelector(".v-icon");
        const title = item.querySelector(".v-list-item-title");
        return {
            height: item.getBoundingClientRect().height,
            prependBg: prepend ? getComputedStyle(prepend).backgroundColor : null,
            iconX: icon ? icon.getBoundingClientRect().x : null,
            titleX: title ? title.getBoundingClientRect().x : null,
        };
    });
    expect(login.height).toBeGreaterThanOrEqual(43);
    expect(login.height).toBeLessThanOrEqual(45);
    expect(login.prependBg).toBe("rgba(0, 0, 0, 0)");
    expect(login.iconX).toBeGreaterThanOrEqual(14);
    expect(login.iconX).toBeLessThanOrEqual(16);
    expect(login.titleX).toBeGreaterThanOrEqual(46);
    expect(login.titleX).toBeLessThanOrEqual(49);
});

test("P-1 header avatar keeps spacing on mobile and light theme", async ({ page }) => {
    await page.addInitScript(() => {
        localStorage.setItem("appearance_settings", JSON.stringify({ darkMode: false }));
    });
    await mockApi(page, makeSession(), homeResponses());
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/");

    const button = page.locator(".avatar-toggle");
    await expect(button).toBeVisible();
    const metrics = await page.evaluate(() => {
        const btn = document.querySelector(".avatar-toggle");
        const avatar = btn.querySelector(".v-avatar");
        return {
            buttonX: btn.getBoundingClientRect().x,
            avatarX: avatar.getBoundingClientRect().x,
            background: getComputedStyle(btn).backgroundColor,
        };
    });
    expect(metrics.buttonX).toBeGreaterThanOrEqual(15);
    expect(metrics.buttonX).toBeLessThanOrEqual(17);
    expect(metrics.avatarX).toBeGreaterThanOrEqual(11);
    expect(metrics.avatarX).toBeLessThanOrEqual(14);
    expect(metrics.background).toBe("rgba(0, 0, 0, 0)");
});

test("P-2 sidebar rail keeps width and transparent prepend background", async ({ page }) => {
    await page.addInitScript(() => {
        localStorage.setItem("drawerSidebar", "true");
        localStorage.setItem("drawerMiniVariant", "true");
    });
    await mockApi(page, makeSession(), homeResponses());
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/");

    const drawer = page.locator(".app-navigation-drawer");
    await expect(drawer).toBeVisible();
    const metrics = await drawer.evaluate((el) => {
        const item = el.querySelector(".v-list-item");
        const prepend = item ? item.querySelector(".v-list-item__prepend") : null;
        const icon = item ? item.querySelector(".v-icon") : null;
        const itemRect = item ? item.getBoundingClientRect() : null;
        const iconRect = icon ? icon.getBoundingClientRect() : null;
        return {
            width: el.getBoundingClientRect().width,
            prependBg: prepend ? getComputedStyle(prepend).backgroundColor : null,
            itemCenterX: itemRect ? itemRect.x + itemRect.width / 2 : null,
            iconCenterX: iconRect ? iconRect.x + iconRect.width / 2 : null,
        };
    });
    expect(metrics.width).toBeGreaterThanOrEqual(63);
    expect(metrics.width).toBeLessThanOrEqual(65);
    expect(metrics.prependBg).toBe("rgba(0, 0, 0, 0)");
    expect(Math.abs(metrics.iconCenterX - metrics.itemCenterX)).toBeLessThan(1);
});

test("P-3 reason line keeps 12px/20px typography", async ({ page }) => {
    await mockApi(page, makeSession(), homeResponses());
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/");

    const reason = page.locator(".reason-line").first();
    await expect(reason).toBeVisible();
    const style = await reason.evaluate((el) => {
        const cs = getComputedStyle(el);
        return { fontSize: cs.fontSize, lineHeight: cs.lineHeight };
    });
    expect(style).toEqual({ fontSize: "12px", lineHeight: "20px" });
});

test("P-4 book card comments show two complete lines without clipping", async ({ page }) => {
    await mockApi(page, makeSession(), {
        "/api/all": {
            err: "ok",
            title: "全部图书",
            books: [
                makeBook(11, { comments: longHtmlComment }),
                makeBook(12, { comments: "一段很长的纯文本简介，用来测试没有段落标签时也能在卡片内自动截断到两行以内，不应该撑开卡片或者溢出卡片边界。" }),
                makeBook(13, { comments: "" }),
            ],
            total: 3,
        },
    });
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/all");
    await expect(page.locator(".book-list-card")).toHaveCount(3);

    const metrics = await page.locator(".book-list-card").evaluateAll((cards) => cards.map((card) => {
        const container = card.querySelector(".book-comments");
        const paragraph = container.firstElementChild;
        const containerRect = container.getBoundingClientRect();
        const paragraphRect = paragraph.getBoundingClientRect();
        return {
            height: containerRect.height,
            paragraphTop: paragraphRect.top - containerRect.top,
            paragraphBottom: paragraphRect.bottom - containerRect.bottom,
            scrollHeight: container.scrollHeight,
            clientHeight: container.clientHeight,
        };
    }));

    for (const item of metrics.slice(0, 2)) {
        expect(item.height).toBeGreaterThanOrEqual(43);
        expect(item.height).toBeLessThanOrEqual(45);
        expect(item.paragraphTop).toBeGreaterThanOrEqual(-1);
        expect(item.paragraphTop).toBeLessThanOrEqual(1);
        expect(item.paragraphBottom).toBeLessThanOrEqual(1);
    }
    expect(metrics[2].height).toBeGreaterThanOrEqual(21);
    expect(metrics[2].height).toBeLessThanOrEqual(23);
    expect(metrics[0].scrollHeight).toBeGreaterThan(metrics[0].clientHeight);
    expect(metrics[1].scrollHeight).toBeGreaterThan(metrics[1].clientHeight);
});

test("P-4 book card cover keeps 3:4 aspect ratio and legacy column breakpoints", async ({ page }) => {
    const longComment = [
        "<p>这是一段非常长的简介，用来测试右侧内容高于封面默认比例时，左侧封面是否还能拉伸到卡片底部对齐。</p>",
        "<p>第二段同样很长，继续测试封面高度是否占满整张卡片。</p>",
    ].join("");
    const books = [
        makeBook(31, {
            title: "这是一个非常非常长的书名用于测试两行标题高度 Book 31",
            comments: longComment,
            location: "Shelf",
            book_type: 1,
            files: [{ format: "EPUB", size: 2048 }, { format: "MOBI", size: 2048 }, { format: "AZW3", size: 2048 }],
        }),
        makeBook(32),
        makeBook(33),
        makeBook(34),
    ];
    await mockApi(page, makeSession(), {
        "/api/all": { err: "ok", title: "全部图书", books, total: books.length },
        "/api/categories": { err: "ok", categories: [] },
        "/api/admin/settings": { err: "ok", settings: { BOOK_NAV: "", DEVICES: [] }, sns: [] },
    });

    for (const { width, columns } of [{ width: 900, columns: 2 }, { width: 1240, columns: 3 }, { width: 1440, columns: 4 }, { width: 1700, columns: 4 }]) {
        await page.setViewportSize({ width, height: 900 });
        await page.goto("/all");
        await expect(page.locator(".book-list-card")).toHaveCount(4);

        const metrics = await page.locator(".book-list-card").evaluateAll((cards) => {
            const first = cards[0];
            const cardEl = first.querySelector(".v-card");
            const row = cardEl.querySelector(".v-row");
            const colImg = first.querySelector(".col-book-img");
            const container = first.querySelector(".book-img-container");
            const image = first.querySelector(".book-img-container .v-img");
            const rowRect = row.getBoundingClientRect();
            const colRect = colImg.getBoundingClientRect();
            const containerRect = container.getBoundingClientRect();
            const imageRect = image.getBoundingClientRect();
            const firstTop = first.getBoundingClientRect().top;
            return {
                firstRowCount: cards.filter((card) => Math.abs(card.getBoundingClientRect().top - firstTop) < 1).length,
                rowWidth: rowRect.width,
                colWidth: colRect.width,
                columnGap: getComputedStyle(row).columnGap,
                containerWidth: containerRect.width,
                containerHeight: containerRect.height,
                imageWidth: imageRect.width,
                imageHeight: imageRect.height,
            };
        });
        expect(metrics.firstRowCount).toBe(columns);
        expect(metrics.columnGap).toBe("0px");
        expect(metrics.colWidth).toBeGreaterThanOrEqual(metrics.rowWidth / 3 - 1);
        expect(metrics.colWidth).toBeLessThanOrEqual(metrics.rowWidth / 3 + 1);
        expect(metrics.containerHeight / metrics.containerWidth).toBeGreaterThan(1.3);
        expect(metrics.containerHeight / metrics.containerWidth).toBeLessThan(1.36);
        expect(metrics.imageHeight / metrics.imageWidth).toBeGreaterThan(1.3);
        expect(metrics.imageHeight / metrics.imageWidth).toBeLessThan(1.36);
    }
});

test("ListBook heading stays on one line beside the divider", async ({ page }) => {
    await mockApi(page, makeSession(), {
        "/api/all": { err: "ok", title: "全部图书", books: [makeBook(1)], total: 1 },
        "/api/categories": { err: "ok", categories: [] },
    });
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/all");

    const heading = page.locator("h2").first();
    await expect(heading).toHaveText("所有书籍");
    const metrics = await heading.evaluate((el) => {
        const divider = el.parentElement.querySelector(".v-divider");
        const dividerStyle = divider ? getComputedStyle(divider) : null;
        const rect = el.getBoundingClientRect();
        return {
            height: rect.height,
            width: rect.width,
            dividerBasis: dividerStyle ? dividerStyle.flexBasis : null,
            dividerOpacity: dividerStyle ? dividerStyle.opacity : null,
            dividerBorderTopColor: dividerStyle ? dividerStyle.borderTopColor : null,
        };
    });
    expect(metrics.height).toBeLessThanOrEqual(44);
    expect(metrics.width).toBeGreaterThanOrEqual(90);
    expect(metrics.dividerBasis).toBe("0px");
    expect(metrics.dividerOpacity).toBe("1");
    expect(metrics.dividerBorderTopColor).not.toBe("rgba(0, 0, 0, 0)");
});

test("book detail action buttons keep solid primary styling", async ({ page }) => {
    const session = makeSession();
    session.sys.modules.audio = true;
    const book = makeBook(12, {
        is_owner: true,
        comments: "<p>简介</p>",
        img: "data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='300' height='500'><rect width='300' height='500' fill='teal'/></svg>",
        audios: { count: 0, files: [], status: "ok" },
    });
    await mockApi(page, session, {
        "/api/book/12": { err: "ok", book },
        "/api/categories": { err: "ok", categories: [] },
        "/api/admin/settings": { err: "ok", settings: { BOOK_NAV: "", STAMP_POSITION: "bottom-right", DEVICES: [], STAMP_ENABLED: false }, sns: [] },
        "/api/user/devices": { err: "ok", devices: [] },
    });
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/book/12");

    // 工具栏只保留返回导航，用户操作全部收进左列“使用”分组
    await expect(page.locator(".v-toolbar .v-btn").filter({ hasText: "有声书" })).toHaveCount(0);

    // 阅读为实心红色主操作；次级操作（AI 伴读）为描边
    const readChip = page.locator(".book-usage-actions .read-action-group .v-chip").first();
    await expect(readChip).toBeVisible();
    await expect.poll(() => readChip.evaluate((el) => getComputedStyle(el).backgroundColor)).toBe("rgb(244, 67, 54)");
    const readMetrics = await readChip.evaluate((el) => {
        const style = getComputedStyle(el);
        return { color: style.color, shadow: style.boxShadow };
    });
    expect(readMetrics.color).toBe("rgb(255, 255, 255)");
    // 扁平材质：无外投影（深色主题仅保留 1px 内描边）
    expect(readMetrics.shadow).toMatch(/^(none|rgba\(255, 255, 255, 0\.16\) 0px 0px 0px 1px inset)$/);

    // 使用功能在前，管理功能仅 owner 可见
    const groupLabels = await page.locator(".book-action-group-label").allTextContents();
    expect(groupLabels).toEqual(["使用", "管理"]);
    await expect(page.locator(".book-manage-group")).toBeVisible();

    const layout = await page.evaluate(() => {
        const main = document.querySelector(".book-detail-main");
        const meta = document.querySelector(".book-detail-meta");
        const read = main.querySelector(".read-action-group .v-chip");
        const toolbar = document.querySelector(".book-toolbar-row").closest(".v-toolbar");
        const content = toolbar.querySelector(".v-toolbar__content");
        return {
            contentPaddingRight: getComputedStyle(content).paddingRight,
            mainX: main.getBoundingClientRect().x,
            metaX: meta.getBoundingClientRect().x,
            readInMain: main.contains(read),
        };
    });
    expect(layout.contentPaddingRight).toBe("16px");
    expect(layout.readInMain).toBe(true);
    expect(layout.metaX).toBeGreaterThan(layout.mainX);
});

test("dialog toolbar keeps 42px height and old title metrics", async ({ page }) => {
    const session = makeSession();
    session.sys.modules.audio = true;
    const book = makeBook(12, {
        is_owner: true,
        comments: "<p>简介</p>",
        audios: { count: 0, files: [], status: "ok" },
    });
    await mockApi(page, session, {
        "/api/book/12": { err: "ok", book },
        "/api/categories": { err: "ok", categories: [] },
        "/api/admin/settings": { err: "ok", settings: { BOOK_NAV: "", STAMP_POSITION: "bottom-right", DEVICES: [], STAMP_ENABLED: false }, sns: [] },
        "/api/user/devices": { err: "ok", devices: [] },
    });
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/book/12");

    await page.locator(".v-toolbar .v-btn").filter({ hasText: "管理" }).first().click();
    await page.locator(".v-overlay .v-list-item").filter({ hasText: "删除" }).first().click();
    const dialog = page.locator(".v-dialog");
    await expect(dialog).toBeVisible();

    const metrics = await dialog.evaluate((root) => {
        const card = root.querySelector(".v-card");
        const toolbar = root.querySelector(".v-toolbar");
        const content = toolbar.querySelector(".v-toolbar__content");
        const title = toolbar.querySelector(".v-toolbar-title");
        const dismiss = toolbar.querySelector(".v-btn");
        const styleOf = (el) => getComputedStyle(el);
        return {
            toolbarHeight: toolbar.getBoundingClientRect().height,
            contentPadding: styleOf(content).padding,
            titleFontSize: styleOf(title).fontSize,
            titleLineHeight: styleOf(title).lineHeight,
            titleOffsetX: title.getBoundingClientRect().x - card.getBoundingClientRect().x,
            dismissHeight: dismiss.getBoundingClientRect().height,
            dismissMarginRight: styleOf(dismiss).marginRight,
        };
    });
    expect(metrics.toolbarHeight).toBe(42);
    expect(metrics.contentPadding).toBe("0px 16px");
    expect(metrics.titleFontSize).toBe("17.6px");
    expect(metrics.titleLineHeight).toBe("26.4px");
    expect(metrics.titleOffsetX).toBeGreaterThanOrEqual(16.5);
    expect(metrics.titleOffsetX).toBeLessThanOrEqual(17.5);
    expect(metrics.dismissHeight).toBe(30);
    expect(metrics.dismissMarginRight).toBe("0px");
});

test("device editors share responsive layout and stack fields on mobile", async ({ page }) => {
    const devices = [
        { name: "Kindle", type: "kindle", mailbox: "reader@kindle.com" },
        { name: "FTP", type: "ftp", ip: "192.168.1.100", port: 21, ftp_username: "reader", ftp_password: "secret", ftp_path: "/books" },
    ];
    const session = makeSession({ isAdmin: true });
    await mockApi(page, session, {
        "/api/user/info": { ...session, user: { ...session.user, extra: {} } },
        "/api/user/devices": { err: "ok", devices },
        "/api/admin/settings": { err: "ok", settings: { BOOK_NAV: "", DEVICES: devices }, sns: [] },
        "/api/categories": { err: "ok", categories: [] },
    });
    await page.setViewportSize({ width: 390, height: 844 });

    const measureItem = async (item) => item.evaluate((el) => {
        const cols = Array.from(el.querySelectorAll(".v-col")).filter((col) => {
            const rect = col.getBoundingClientRect();
            return rect.width > 0 && rect.height > 0 && col.querySelector("input");
        });
        const itemRect = el.getBoundingClientRect();
        const deleteBtn = el.querySelector(".device-delete-wrap .v-btn");
        return {
            itemRight: itemRect.right,
            viewportWidth: window.innerWidth,
            colWidths: cols.map((col) => col.getBoundingClientRect().width),
            colRights: cols.map((col) => col.getBoundingClientRect().right),
            fieldLefts: cols.map((col) => col.querySelector(".v-field").getBoundingClientRect().left),
            fieldRights: cols.map((col) => col.querySelector(".v-field").getBoundingClientRect().right),
            deleteHeight: deleteBtn.getBoundingClientRect().height,
            deleteRight: deleteBtn.getBoundingClientRect().right,
            itemInnerRight: itemRect.right - parseFloat(getComputedStyle(el).paddingRight),
        };
    });

    await page.goto("/user/usersettings");
    await page.locator('[role="tab"]').filter({ hasText: "阅读设备" }).click();
    const userItem = page.locator(".device-list-editor .device-item").first();
    await expect(userItem).toBeVisible();
    await expect.poll(() => userItem.evaluate((el) => el.getBoundingClientRect().right)).toBeLessThanOrEqual(390);
    const userMetrics = await measureItem(userItem);
    expect(userMetrics.itemRight).toBeLessThanOrEqual(userMetrics.viewportWidth);
    expect(new Set(userMetrics.colWidths.map((w) => Math.round(w))).size).toBe(1);
    expect(Math.min(...userMetrics.fieldLefts)).toBeGreaterThanOrEqual(16);
    expect(Math.max(...userMetrics.fieldRights)).toBeLessThanOrEqual(userMetrics.itemRight - 12);
    expect(userMetrics.deleteHeight).toBeGreaterThanOrEqual(43.5);
    expect(userMetrics.deleteRight).toBeLessThanOrEqual(userMetrics.itemInnerRight + 1);

    await page.goto("/admin/settings");
    await page.locator('[role="tab"]').filter({ hasText: /推送与邮件/ }).click();
    const section = page.locator("#sec-push-push-devices");
    await section.scrollIntoViewIfNeeded();
    const adminItem = section.locator(".device-list-editor .device-item").first();
    await expect(adminItem).toBeVisible();
    await expect.poll(() => adminItem.evaluate((el) => el.getBoundingClientRect().right)).toBeLessThanOrEqual(390);
    const adminMetrics = await measureItem(adminItem);
    expect(adminMetrics.itemRight).toBeLessThanOrEqual(adminMetrics.viewportWidth);
    expect(new Set(adminMetrics.colWidths.map((w) => Math.round(w))).size).toBe(1);
    expect(Math.min(...adminMetrics.fieldLefts)).toBeGreaterThanOrEqual(12);
    expect(Math.max(...adminMetrics.fieldRights)).toBeLessThanOrEqual(adminMetrics.itemRight - 12);
    expect(adminMetrics.deleteHeight).toBeGreaterThanOrEqual(43.5);
});

test("P-5 stats toggle is transparent 20x20 and toggles detail", async ({ page }) => {
    await mockApi(page, makeSession(), homeResponses());
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/");

    const toggle = page.locator(".stats-toggle");
    await expect(toggle).toBeVisible();
    const style = await toggle.evaluate((el) => {
        const cs = getComputedStyle(el);
        return {
            width: cs.width,
            height: cs.height,
            background: cs.backgroundColor,
            boxShadow: cs.boxShadow,
            radius: cs.borderRadius,
        };
    });
    expect(style.width).toBe("20px");
    expect(style.height).toBe("20px");
    expect(style.background).toBe("rgba(0, 0, 0, 0)");
    expect(style.boxShadow).toBe("none");
    expect(style.radius).toBe("50%");
    await expect(toggle.locator(".v-icon")).toHaveClass(/mdi-chevron-down/);
    await toggle.click();
    await expect(toggle.locator(".v-icon")).toHaveClass(/mdi-chevron-up/);
});

test("P-6 book detail cover keeps contain scaling", async ({ page }) => {
    const book = makeBook(12, {
        title: "Cover Book",
        comments: "",
        cover: "",
        state: { favorite: 0, wants: 0, read_state: 0 },
        mynexus_configured: false,
        img: "data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='300' height='500'></svg>",
    });
    await mockApi(page, makeSession(), {
        "/api/book/12": { err: "ok", book },
        "/api/categories": { err: "ok", categories: [] },
        "/api/admin/settings": { err: "ok", settings: { BOOK_NAV: "", STAMP_POSITION: "bottom-right", DEVICES: [] }, sns: [] },
        "/api/user/devices": { err: "ok", devices: [] },
    });
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/book/12");

    const cover = page.locator(".book-img");
    await expect(cover).toBeVisible();
    const metrics = await cover.evaluate((el) => {
        const img = el.querySelector(".v-img__img");
        const cs = getComputedStyle(img);
        return {
            objectFit: cs.objectFit,
            coverClass: img.classList.contains("v-img__img--cover"),
            containClass: img.classList.contains("v-img__img--contain"),
            width: el.getBoundingClientRect().width,
            height: el.getBoundingClientRect().height,
        };
    });
    expect(metrics.objectFit).toBe("contain");
    expect(metrics.coverClass).toBe(false);
    expect(metrics.containClass).toBe(true);
    expect(metrics.height).toBeLessThanOrEqual(500);
});

test("P-6 book detail cover keeps contain for tall, wide and square images", async ({ page }) => {
    const sizes = [[300, 500], [600, 300], [400, 400]];
    const responses = {
        "/api/categories": { err: "ok", categories: [] },
        "/api/admin/settings": { err: "ok", settings: { BOOK_NAV: "", STAMP_POSITION: "bottom-right", DEVICES: [] }, sns: [] },
        "/api/user/devices": { err: "ok", devices: [] },
    };
    for (let index = 0; index < sizes.length; index++) {
        const [width, height] = sizes[index];
        const id = 20 + index;
        responses["/api/book/" + id] = {
            err: "ok",
            book: makeBook(id, {
                img: `data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='${width}' height='${height}'></svg>`,
            }),
        };
    }
    await mockApi(page, makeSession(), responses);
    await page.setViewportSize({ width: 1440, height: 900 });

    for (let index = 0; index < sizes.length; index++) {
        await page.goto("/book/" + (20 + index));
        const cover = page.locator(".book-img");
        await expect(cover).toBeVisible();
        const style = await cover.evaluate((el) => {
            const img = el.querySelector(".v-img__img");
            return { objectFit: getComputedStyle(img).objectFit, containClass: img.classList.contains("v-img__img--contain") };
        });
        expect(style).toEqual({ objectFit: "contain", containClass: true });
    }
});

test("reading history dashboard follows custom accent color", async ({ page }) => {
    const accent = "#00aa55";
    const today = new Date();
    const monday = new Date(today.getFullYear(), today.getMonth(), today.getDate() - ((today.getDay() + 6) % 7));
    const pad = (n) => String(n).padStart(2, "0");
    const dayStr = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
    const days = Array.from({ length: 7 }, (_, i) => {
        const d = new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + i);
        return { date: dayStr(d), reading_seconds: 600 };
    });
    await page.addInitScript((color) => {
        localStorage.setItem("appearance_settings", JSON.stringify({ v: 1, darkMode: false, accent: color }));
        window.__chartFillStyles = [];
        const desc = Object.getOwnPropertyDescriptor(CanvasRenderingContext2D.prototype, "fillStyle");
        Object.defineProperty(CanvasRenderingContext2D.prototype, "fillStyle", {
            configurable: true,
            get() {
                return desc.get.call(this);
            },
            set(value) {
                window.__chartFillStyles.push(String(value));
                desc.set.call(this, value);
            },
        });
    }, accent);
    await mockApi(page, makeSession(), {
        "/api/user/history": { err: "ok", books: [] },
        "/api/reading/stats": { err: "ok", stats: {}, current_reading_books: [], month_read_done_books: [] },
        "/api/user/reading_stats": {
            err: "ok",
            enabled: true,
            first_reading_date: dayStr(monday),
            total_days: 1,
            total_books: 1,
            totals: { total_reading_seconds: 3600, download_count: 1, push_count: 1 },
            period: {
                week_to_date_seconds: 1200,
                prev_week_same_span_seconds: 600,
                last7_seconds: 1200,
                last30_seconds: 1200,
            },
            streak: { current: 1, best: 1 },
            near_finish_books: [{ book_id: 1, title: "Test Book", progress_percent: 80 }],
            near_finish_avg_percent: 80,
        },
        "/api/user/reading_leaderboard": { err: "ok", enabled: false },
        "/api/user/reading_range": { err: "ok", enabled: true, days },
    });
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/history");

    const ratioFill = page.locator(".dash-card-weekDuration .ratio-bar-fill");
    // 冷启动 dev server 首次编译 /history 依赖可能超过默认 10s 断言超时
    await expect(ratioFill).toBeVisible({ timeout: 30000 });
    await expect.poll(() => ratioFill.evaluate((el) => getComputedStyle(el).backgroundColor)).toBe("rgb(0, 170, 85)");

    const nearFinishPercent = page.locator(".dash-card-nearFinish .near-finish-percent").first();
    await expect(nearFinishPercent).toBeVisible();
    await expect.poll(() => nearFinishPercent.evaluate((el) => getComputedStyle(el).color)).toBe("rgb(0, 170, 85)");

    await expect
        .poll(() =>
            page.evaluate(() =>
                window.__chartFillStyles.some((value) => /^rgba\(0,\s*170,\s*85,\s*0\.75\)$/.test(value))
            )
        )
        .toBe(true);
});
