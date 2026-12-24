// 「必须登录才能访问」(REQUIRE_LOGIN) 的全站路由守卫。
//
// 后端 BaseHandler 会把匿名请求的 /api/* 一律拦下，但页面 HTML 是由
// SpaStaticHandler（继承 web.StaticFileHandler，不经过 BaseHandler）直出的，
// 后端拦不到"打开首页"这一下，所以页面级跳转只能在前端做。
// 这里只管 UX，真正的安全边界仍在后端门禁。
import { isLoginPublicPath, SHARE_READER_PATH } from "~/utils/loginPublicPaths";
import { defineNuxtRouteMiddleware, navigateTo, useNuxtApp } from "#app";

export default defineNuxtRouteMiddleware((route) => {
    if (import.meta.server) {
        return;
    }
    if (isLoginPublicPath(route.path)) {
        return;
    }
    const nuxtApp = useNuxtApp();
    const snapshot =
        typeof nuxtApp.$getCachedSession === "function" ? nuxtApp.$getCachedSession() : null;
    if (typeof nuxtApp.$ensureSession === "function") {
        // 有缓存立即返回并在后台校正；无缓存也不阻塞首屏，结果由会话插件统一处理跳转。
        void nuxtApp.$ensureSession();
    }
    if (!snapshot) {
        return;
    }

    const user = snapshot.user || nuxtApp.$store.state.user || {};
    const allow =
        (snapshot.sys && snapshot.sys.allow) ||
        (nuxtApp.$store.state.sys && nuxtApp.$store.state.sys.allow) ||
        {};
    if (user.is_login || allow.require_login !== true) {
        return;
    }
    // 分享访客放行阅读器页面；没有该书授权的请求会在正文接口被拒并跳登录。
    if (user.is_guest && SHARE_READER_PATH.test(route.path)) {
        return;
    }
    // 带尾斜杠：/login 会先被 StaticFileHandler 301 到 /login/，那个 301 会丢掉 ?next=
    return navigateTo("/login/?next=" + encodeURIComponent(route.fullPath), {
        redirectCode: 302,
    });
});
