import { defineNuxtPlugin, navigateTo, useRequestEvent, useRouter, useRuntimeConfig } from "#app";
import { isLoginPublicPath } from "~/utils/loginPublicPaths";
import { encodeNextB64 } from "~/utils/security";

export default defineNuxtPlugin((nuxtApp) => {
    const router = useRouter();
    const config = useRuntimeConfig();
    const requestEvent = import.meta.server ? useRequestEvent() : null;
    const requestRoute = () => router.currentRoute.value;

    nuxtApp.provide("alert", function (alertType, alertMsg, alertTo) {
        nuxtApp.$store.commit("alert", { type: alertType, msg: alertMsg, to: alertTo });
        if (alertType === "success") {
            setTimeout(() => nuxtApp.$store.commit("close_alert"), 1300);
        }
    });

    nuxtApp.provide("backend", async function (url, options) {
        if (url === undefined) {
            throw new Error("url is undefined");
        }

        const args = {
            mode: "cors",
            redirect: "follow",
            credentials: "include",
        };
        let server = "";
        if (import.meta.server) {
            const request = requestEvent && requestEvent.node.req;
            if (!request) {
                return {};
            }
            server = config.public.api_url;
            const headers = request.headers;
            args.headers = {
                cookie: headers.cookie,
                "X-Forwarded-Host": headers.host,
                "X-Forwarded-For": headers["x-forwarded-for"],
                "X-Forwarded-Proto": headers["x-forwarded-proto"] || headers["x-scheme"] || "https",
                "X-Scheme": headers["x-scheme"] || headers["x-forwarded-proto"] || "https",
            };
        } else {
            server = window.location.origin;
        }

        if (options !== undefined) {
            Object.assign(args, options);
        }

        if (import.meta.client && nuxtApp.$i18n && nuxtApp.$i18n.global.locale) {
            args.headers = Object.assign({}, args.headers, {
                "X-MyBooks-Language": nuxtApp.$i18n.global.locale.value,
            });
        }

        if (import.meta.client && typeof nuxtApp.$securityFp === "function") {
            const securityFp = nuxtApp.$securityFp();
            if (securityFp) {
                args.headers = Object.assign({}, args.headers, {
                    "X-MyBooks-FP": securityFp,
                });
            }
        }

        const fullUrl = server + "/api" + url;
        const sessionEpoch = nuxtApp.$sessionEpoch ? nuxtApp.$sessionEpoch() : 0;
        const goStarting = () => {
            const route = requestRoute();
            if (route.path !== "/starting") {
                void navigateTo("/starting?next=" + encodeURIComponent(route.fullPath), {
                    redirectCode: 302,
                });
            }
        };

        const response = await fetch(fullUrl, args);
        if (url.endsWith("/tasks/running") && response.status !== 200) {
            return { err: "ok" };
        }

        if (response.status === 413) {
            const msg = "服务器响应了413异常状态码。\n可能是上传的文件过大，超过了服务器设置的上传大小。";
            nuxtApp.$alert("error", msg);
            throw new Error(msg);
        }

        if (response.status === 502) {
            if (import.meta.client) {
                goStarting();
                setTimeout(() => {
                    if (!window.location.pathname.startsWith("/starting")) {
                        window.location.assign(
                            "/starting?next=" + encodeURIComponent(requestRoute().fullPath)
                        );
                    }
                }, 300);
                return new Promise(() => {});
            }
            const msg = "服务器正在启动中...";
            nuxtApp.$alert("info", msg);
            throw new Error(msg);
        }

        if (response.status === 403) {
            let securityErr = null;
            try {
                securityErr = await response.clone().json();
            } catch (error) {
                securityErr = null;
            }
            const errCode = securityErr && securityErr.err;
            if (errCode === "security.challenge") {
                if (import.meta.client) {
                    const route = requestRoute();
                    if (!route.path.startsWith("/security/verify")) {
                        const to =
                            "/security/verify?next_b64=" + encodeNextB64(route.fullPath);
                        void navigateTo(to, { redirectCode: 302 });
                    }
                    return new Promise(() => {});
                }
            } else if (errCode === "security.blocked") {
                if (import.meta.client) {
                    nuxtApp.$store.commit("clear_user");
                    if (nuxtApp.$resetSession) {
                        nuxtApp.$resetSession();
                    }
                }
                const msg =
                    (securityErr && securityErr.msg) ||
                    "检测到异常访问，请稍后重试";
                nuxtApp.$alert("error", msg);
                throw new Error(msg);
            } else if (errCode === "security.verify_unavailable") {
                const msg =
                    (securityErr && securityErr.msg) ||
                    "人机验证未开启或暂不可用，暂时无法完成验证";
                nuxtApp.$alert("error", msg);
                throw new Error(msg);
            }
        }

        if (response.status !== 200) {
            const msg = "服务器异常，状态码: " + response.status + "\n请查阅服务器日志:\nmybooks.log";
            nuxtApp.$alert("error", msg);
            throw new Error(msg);
        }

        let result;
        try {
            result = await response.json();
        } catch (error) {
            const msg = "服务器异常，响应非JSON\n请查阅服务器日志:\nmybooks.log";
            nuxtApp.$alert("error", msg);
            throw new Error(msg, { cause: error });
        }

        const route = requestRoute();
        if (result.err === "server_starting") {
            goStarting();
            return import.meta.server ? result : new Promise(() => {});
        }
        if (result.err === "not_installed") {
            void navigateTo("/install", { redirectCode: 301 });
        } else if (result.err === "not_invited") {
            if (route.path !== "/welcome") {
                void navigateTo("/welcome?next=" + encodeURIComponent(route.fullPath), {
                    redirectCode: 302,
                });
            }
        } else if (result.err === "user.need_login") {
            if (nuxtApp.$sessionEpoch && nuxtApp.$sessionEpoch() !== sessionEpoch) {
                return result;
            }
            nuxtApp.$store.commit("clear_user");
            if (nuxtApp.$resetSession) {
                nuxtApp.$resetSession();
            }
            const staleReason = result.reason === "session_replaced";
            const alreadyOnLogin = route.path.startsWith("/login");
            const shouldRedirect = staleReason
                ? !alreadyOnLogin
                : !isLoginPublicPath(route.path);
            if (shouldRedirect) {
                const query = new URLSearchParams();
                query.set("next", route.fullPath);
                if (staleReason) {
                    query.set("reason", "session_replaced");
                }
                const to = "/login/?" + query.toString();
                void navigateTo(to, { redirectCode: 302 });
                if (import.meta.client) {
                    setTimeout(() => {
                        if (!window.location.pathname.startsWith("/login")) {
                            window.location.assign(to);
                        }
                    }, 300);
                }
            }
        } else if (result.err === "exception") {
            if (requestEvent && requestEvent.node.res) {
                requestEvent.node.res.setHeader("Cache-Control", "no-cache");
            }
            nuxtApp.$store.commit("alert", { type: "error", msg: result.msg, to: null });
        }
        return result;
    });
});
