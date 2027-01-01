// 会话态单次拉取：路由守卫需要在页面组件渲染前判断"是否已登录"，
// 而 /api/user/info 原本只在 AppHeader.mounted 里拉，首屏守卫拿不到。
// 这里缓存 60 秒（只缓存成功响应）：既避免每次跳转都打接口，也不至于让
// "登录/退出/管理员改了开关"之后还拿着旧快照做判断。
// 同时把成功快照落到 localStorage：页面刷新后先用缓存立即渲染，再后台刷新校正。
import { resolveLocale } from "~/utils/locale";
import { isLoginPublicPath, SHARE_READER_PATH } from "~/utils/loginPublicPaths";
import { clearSessionCache, readSessionCache, writeSessionCache } from "~/utils/sessionCache";
import { defineNuxtPlugin, navigateTo, useRouter } from "#app";

const TTL_MS = 60 * 1000;
const TIMEOUT_MS = 5000;

export default defineNuxtPlugin((nuxtApp) => {
    const router = useRouter();
    let pending = null;
    let cached = null;
    let cachedAt = 0;
    let revalidated = false;
    // 每次 reset 递增：reset 之前发出的请求即使在 reset 之后才回来，也必须丢弃，
    // 否则它会把"旧用户已登录"重新写回 store 和缓存（登录/退出/换账号时都会踩到）。
    let epoch = 0;
    const listeners = new Set();

    if (import.meta.client) {
        const stored = readSessionCache();
        if (stored) {
            cached = { err: "ok", user: stored.user, sys: stored.sys };
            cachedAt = stored.cachedAt || 0;
        }
    }

    const isFresh = () => cached !== null && Date.now() - cachedAt < TTL_MS;

    const notify = (rsp) => {
        listeners.forEach((fn) => {
            try {
                fn(rsp);
            } catch (e) {
                console.error("Session listener failed:", e);
            }
        });
    };

    const getSnapshot = () => {
        if (cached && cached.user && cached.user.is_login) {
            return cached;
        }
        const store = nuxtApp.$store;
        const user = store && store.state && store.state.user;
        if (user && user.is_login) {
            return { err: "ok", user, sys: store.state.sys };
        }
        return null;
    };

    const redirectIfSessionReplaced = (rsp) => {
        if (!import.meta.client || !rsp || !rsp.session_replaced) {
            return;
        }
        const route = router.currentRoute.value;
        if (!route || route.path.startsWith("/login")) {
            return;
        }
        nuxtApp.$store.commit("clear_user");
        const to =
            "/login/?reason=session_replaced&next=" +
            encodeURIComponent(route.fullPath);
        void navigateTo(to, { redirectCode: 302 });
    };

    const redirectIfSessionRequiresLogin = (rsp) => {
        if (!import.meta.client || !rsp || !rsp.sys) {
            return;
        }
        const route = router.currentRoute.value;
        if (!route || isLoginPublicPath(route.path)) {
            return;
        }
        const user = rsp.user || {};
        const allow = rsp.sys.allow || {};
        if (user.is_login || allow.require_login !== true) {
            return;
        }
        if (user.is_guest && SHARE_READER_PATH.test(route.path)) {
            return;
        }
        void navigateTo("/login/?next=" + encodeURIComponent(route.fullPath), {
            redirectCode: 302,
        });
    };

    const refreshSession = () => {
        if (pending) {
            return pending;
        }
        revalidated = true;
        const requestEpoch = epoch;
        let timer = null;
        const timeout = new Promise((resolve) => {
            timer = setTimeout(() => resolve({ err: "timeout" }), TIMEOUT_MS);
        });
        pending = Promise.race([nuxtApp.$backend("/user/info"), timeout])
            .then((rsp) => {
                if (requestEpoch !== epoch) {
                    return {};
                }
                if (rsp && rsp.sys) {
                    nuxtApp.$store.commit("login", rsp);
                    nuxtApp.$store.commit("sync_sys", rsp.sys);
                    // 只缓存已登录会话；未登录状态不复用 user/info 缓存。
                    const loggedIn = !!(rsp.user && rsp.user.is_login);
                    if (loggedIn) {
                        cached = rsp;
                        cachedAt = Date.now();
                        writeSessionCache(rsp);
                    } else {
                        cached = null;
                        cachedAt = 0;
                        clearSessionCache();
                    }
                    notify(rsp);
                    if (typeof nuxtApp.$applyLocale === "function") {
                        nuxtApp.$applyLocale(resolveLocale({
                            userLanguage: rsp.user && rsp.user.language,
                            siteLanguage: rsp.sys.language,
                        })).catch(() => {});
                    }
                    redirectIfSessionRequiresLogin(rsp);
                    redirectIfSessionReplaced(rsp);
                }
                return rsp || {};
            })
            .catch(() => ({}))
            .then((rsp) => {
                if (timer) {
                    clearTimeout(timer);
                }
                if (requestEpoch === epoch) {
                    pending = null;
                }
                return rsp;
            });
        return pending;
    };

    nuxtApp.provide("getCachedSession", getSnapshot);

    nuxtApp.provide("refreshSession", refreshSession);

    nuxtApp.provide("ensureSession", function () {
        const snapshot = getSnapshot();
        if (snapshot) {
            if (!revalidated || !isFresh()) {
                void refreshSession();
            }
            return Promise.resolve(snapshot);
        }
        return refreshSession();
    });

    nuxtApp.provide("onSessionUpdate", function (fn) {
        if (typeof fn !== "function") {
            return () => {};
        }
        listeners.add(fn);
        return () => listeners.delete(fn);
    });

    nuxtApp.provide("resetSession", function () {
        epoch += 1;
        pending = null;
        cached = null;
        cachedAt = 0;
        revalidated = false;
        clearSessionCache();
    });

    // 给 $backend 用：请求发出时记下代次，回来时若已变（登录/退出）
    // 就丢弃这个响应，避免迟到的 need_login 把刚登录的用户清掉。
    nuxtApp.provide("sessionEpoch", function () {
        return epoch;
    });
});
