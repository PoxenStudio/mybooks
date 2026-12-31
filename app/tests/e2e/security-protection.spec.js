const { test, expect } = require("@playwright/test");

const PNG_DATA =
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=";

function makeSession({
    isLogin = false,
    isAdmin = false,
    requireLogin = true,
    language = "zh",
    captchaEnabled = true,
    antiCrawlerEnabled = false,
    sessionReplaced = false,
} = {}) {
    return {
        err: "ok",
        user: {
            is_admin: isAdmin,
            is_login: isLogin,
            is_guest: false,
            nickname: "Test",
            kindle_email: "",
            avatar: "",
        },
        sys: {
            title: "Test",
            language,
            allow: { require_login: requireLogin, register: true },
            modules: {},
            friends: [],
            socials: [],
            security: {
                captcha: { enabled: captchaEnabled, provider: "builtin" },
                anti_crawler: { enabled: antiCrawlerEnabled, fingerprint_binding: true },
                single_login: { enabled: false },
            },
        },
        ...(sessionReplaced ? { session_replaced: true } : {}),
    };
}

async function mountApi(page, session, overrides = {}) {
    const state = { captcha: [], signIn: [], probe: [], verify: [] };
    await page.route((url) => url.pathname.startsWith("/api/"), async (route) => {
        const request = route.request();
        const pathname = new URL(request.url()).pathname;
        let status = 200;
        let body;
        if (pathname === "/api/captcha/new") {
            state.captcha.push(request.url());
            body = {
                err: "ok",
                provider: "builtin",
                id: `cid-${state.captcha.length}`,
                image: PNG_DATA,
                expires_in: 180,
            };
        } else if (pathname === "/api/security/probe") {
            state.probe.push(request);
            body = { err: "ok" };
        } else if (pathname === "/api/security/verify") {
            state.verify.push(request);
            body = overrides.verify || { err: "ok", next: "/all" };
        } else if (pathname === "/api/user/sign_in") {
            state.signIn.push(request);
            const custom = overrides.signIn;
            if (custom) {
                status = custom.status || 200;
                body = custom.body;
            } else {
                body = { err: "ok" };
            }
        } else if (pathname === "/api/user/info") {
            body = session;
        } else if (overrides[pathname]) {
            const custom = overrides[pathname];
            if (custom && custom.status) {
                status = custom.status;
                body = custom.body;
            } else {
                body = custom;
            }
        } else {
            body = { err: "ok" };
        }
        return route.fulfill({
            status,
            contentType: "application/json",
            body: JSON.stringify(body),
        });
    });
    return state;
}

test("builtin captcha loads, refreshes, accepts keyboard input and resets after error", async ({ page }) => {
    const state = await mountApi(page, makeSession(), {
        signIn: { body: { err: "captcha.invalid", msg: "验证码错误，请重试" } },
    });
    await page.setViewportSize({ width: 320, height: 800 });
    await page.goto("/login/");

    await expect(page.locator(".login-card")).toBeVisible();
    await expect(page.locator(".captcha-field")).toBeVisible();
    await expect(page.locator(".captcha-image-btn img")).toBeVisible();
    expect(state.captcha.length).toBeGreaterThanOrEqual(1);
    await expect(page.locator(".captcha-image-btn")).toHaveAttribute("aria-label", /\S+/);
    const rowBox = await page.locator(".captcha-row").boundingBox();
    expect(rowBox.x + rowBox.width).toBeLessThanOrEqual(321);

    const codeInput = page.locator(".captcha-input input");
    await codeInput.focus();
    await page.keyboard.type("abcd");
    await expect(codeInput).toHaveValue("ABCD");

    const beforeRefresh = state.captcha.length;
    await page.locator(".captcha-image-btn").click();
    await expect.poll(() => state.captcha.length).toBe(beforeRefresh + 1);
    await expect(codeInput).toHaveValue("");

    await page.locator('input[autocomplete="username"]').fill("alice");
    await page.locator("#password").fill("secret123");
    await codeInput.fill("ABCD");
    const beforeSubmit = state.captcha.length;
    await page.locator('button[type="submit"]').click();
    await expect(page.getByText("验证码错误，请重试")).toBeVisible();
    await expect.poll(() => state.captcha.length).toBe(beforeSubmit + 1);
    await expect(codeInput).toHaveValue("");
});

test("disabled captcha and anti-crawler send no challenge/probe/fingerprint", async ({ page }) => {
    const state = await mountApi(page, makeSession({ captchaEnabled: false }), {
        signIn: { body: { err: "params.invalid", msg: "用户名或密码错误" } },
    });
    await page.goto("/login/");
    await expect(page.locator(".login-card")).toBeVisible();
    await expect(page.locator(".captcha-field")).toHaveCount(0);
    expect(state.captcha).toHaveLength(0);
    expect(state.probe).toHaveLength(0);
    const cookies = await page.context().cookies();
    expect(cookies.find((cookie) => cookie.name === "mb_fp")).toBeFalsy();
    await page.locator('input[autocomplete="username"]').fill("alice");
    await page.locator("#password").fill("wrongpass");
    await page.locator('button[type="submit"]').click();
    await expect.poll(() => state.signIn.length).toBeGreaterThanOrEqual(1);
    expect(state.signIn[0].headers()["x-mybooks-fp"]).toBeUndefined();
});

test("anti-crawler plugin sends fingerprint probe and attaches header on login submit", async ({ page }) => {
    const state = await mountApi(page, makeSession({ antiCrawlerEnabled: true }), {
        signIn: { body: { err: "params.invalid", msg: "用户名或密码错误" } },
    });
    await page.goto("/login/");
    await expect(page.locator(".captcha-field")).toBeVisible();
    await expect.poll(() => state.probe.length).toBeGreaterThanOrEqual(1);
    const probe = state.probe[0];
    const fpHeader = probe.headers()["x-mybooks-fp"];
    expect(fpHeader).toMatch(/^v1:[0-9a-f]{32}$/);
    const cookies = await page.context().cookies();
    const mbFp = cookies.find((cookie) => cookie.name === "mb_fp");
    expect(mbFp).toBeTruthy();
    expect(mbFp.value).toBe(fpHeader);

    await page.locator('input[autocomplete="username"]').fill("alice");
    await page.locator("#password").fill("wrongpass");
    await page.locator(".captcha-input input").fill("ABCD");
    await page.locator('button[type="submit"]').click();
    await expect.poll(() => state.signIn.length).toBeGreaterThanOrEqual(1);
    expect(state.signIn[0].headers()["x-mybooks-fp"]).toBe(fpHeader);
});

test("403 security.challenge redirects to verify page with next_b64", async ({ page }) => {
    const state = await mountApi(page, makeSession(), {
        signIn: { status: 403, body: { err: "security.challenge", msg: "需要完成安全验证" } },
    });
    await page.goto("/login/");
    await page.locator('input[autocomplete="username"]').fill("alice");
    await page.locator("#password").fill("secret123");
    await page.locator(".captcha-input input").fill("ABCD");
    await page.locator('button[type="submit"]').click();

    await expect(page).toHaveURL(/\/security\/verify\?next_b64=/);
    await expect(page.locator(".security-verify-card")).toBeVisible();
    await expect(page.locator(".security-verify-card .captcha-field")).toBeVisible();
    await expect(page.locator(".security-verify-card .v-toolbar-title")).toHaveText(/安全验证|Security verification/);
    expect(state.signIn).toHaveLength(1);
});

test("403 security.blocked shows alert and verify_unavailable shows unavailable message", async ({ page }) => {
    await mountApi(page, makeSession(), {
        signIn: { status: 403, body: { err: "security.blocked", msg: "检测到异常访问，请稍后重试" } },
    });
    await page.goto("/login/");
    await page.locator('input[autocomplete="username"]').fill("alice");
    await page.locator("#password").fill("secret123");
    await page.locator(".captcha-input input").fill("ABCD");
    await page.locator('button[type="submit"]').click();
    await expect(page.getByText("检测到异常访问，请稍后重试")).toBeVisible();

    await page.goto("/login/");
    await mountApi(page, makeSession(), {
        signIn: {
            status: 403,
            body: { err: "security.verify_unavailable", msg: "人机验证未开启或暂不可用，暂时无法完成验证" },
        },
    });
    await page.locator('input[autocomplete="username"]').fill("alice");
    await page.locator("#password").fill("secret123");
    await page.locator(".captcha-input input").fill("ABCD");
    await page.locator('button[type="submit"]').click();
    await expect(page.getByText("人机验证未开启或暂不可用，暂时无法完成验证")).toBeVisible();
});

test("session_replaced public info redirects to login with reason and shows notice", async ({ page }) => {
    await mountApi(page, makeSession({ requireLogin: false, sessionReplaced: true }));
    await page.goto("/");
    await expect(page).toHaveURL(/\/login\/?\?.*reason=session_replaced/);
    await expect(page.getByText("账号已在其他设备登录或登录状态已失效，请重新登录")).toBeVisible();
});

test("settings search finds security partition and hides inactive provider keys", async ({ page }) => {
    await mountApi(page, makeSession({ isLogin: true, isAdmin: true }), {
        "/api/admin/settings": {
            err: "ok",
            site_url: "http://127.0.0.1:9000",
            settings: {
                ENABLE_CAPTCHA: true,
                CAPTCHA_PROVIDER: "builtin",
                ENABLE_ANTI_CRAWLER: false,
                ANTI_CRAWLER_MODE: "monitor",
                ANTI_CRAWLER_LEVEL: "standard",
                ANTI_CRAWLER_FINGERPRINT_BINDING: true,
                ENABLE_SINGLE_LOGIN: false,
            },
            sns: [],
            module_switches: { off: {}, on: {} },
        },
        "/api/admin/thanks/notes": { err: "ok", content: "" },
        "/api/categories": { err: "ok", categories: [] },
    });
    await page.goto("/admin/settings");
    await page.locator(".settings-search-btn").click();
    const search = page.locator(".settings-search input");
    await search.fill("安全防护");
    await expect(page.locator(".settings-result").first()).toBeVisible();
    await page.locator(".settings-result").first().click();
    await expect(page.locator(".settings-section-body").getByText("人机验证", { exact: false }).first()).toBeVisible();
    await expect(page.getByRole("checkbox", { name: "启用人机验证" })).toBeVisible();
    await expect(page.getByRole("checkbox", { name: "启用反爬检测" })).toBeVisible();
    await expect(page.getByRole("checkbox", { name: "同一账号只允许一处登录" })).toBeVisible();
    const providerSelect = page.getByRole("combobox", { name: "验证方式" });
    await expect.soft(providerSelect).toHaveValue("内置图形验证码");

    await page.locator(".settings-search-btn").click();
    await page.locator(".settings-search input").fill("腾讯云");
    await expect(page.locator(".settings-result").first()).toBeVisible();
    const resultText = await page.locator(".settings-search-body").innerText();
    expect(resultText).toContain("验证方式");
    expect(resultText).not.toMatch(/TENCENT_CAPTCHA|GEETEST_|tencent_app|geetest_app|极验.*(ID|密钥)/i);
});
