import buildMdiSubset from "./scripts/build-mdi-subset.js";
import firstFrameAppearanceScript from "./scripts/first-frame-appearance.js";

const googleAnalyticsId = process.env.GOOGLE_ANALYTICS_ID || "";

export default defineNuxtConfig({
    srcDir: "src/",
    ssr: false,
    devtools: { enabled: false },
    app: {
        head: {
            title: "PoxenStudio",
            titleTemplate: "%s | MyBooks",
            htmlAttrs: { lang: "en" },
            meta: [
                { charset: "utf-8" },
                { name: "format-detection", content: "telephone=no" },
                { name: "apple-mobile-web-app-capable", content: "yes" },
                { name: "apple-mobile-web-app-status-bar-style", content: "black" },
                { name: "viewport", content: "width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no, minimal-ui" },
                { name: "keywords", content: "在线阅读 电子书 推送 kindle epub mobi pdf azw3 poxenstudio mybooks talebook ebook" },
                {
                    key: "description",
                    name: "description",
                    content: "这是一个基于poxenstudio/mybooks搭建的个人电子书库，管理和在线阅读Epub/Mobi/Pdf/Azw3等格式的电子书，也支持下载或推送到阅读设备里。",
                },
            ],
            link: [{ rel: "shortcut icon", type: "image/x-icon", href: "/logo/favicon.ico" }],
            script: [
                {
                    key: "first-frame-appearance",
                    innerHTML: firstFrameAppearanceScript,
                    tagPosition: "head",
                    tagPriority: "critical",
                },
                ...(googleAnalyticsId
                    ? [
                          {
                              key: "gtag-src",
                              src: `https://www.googletagmanager.com/gtag/js?id=${googleAnalyticsId}`,
                              async: true,
                          },
                          {
                              key: "gtag-config",
                              innerHTML: `window.dataLayer = window.dataLayer || []; function gtag(){dataLayer.push(arguments);} gtag('js', new Date()); gtag('config', '${googleAnalyticsId}');`,
                          },
                      ]
                    : []),
            ],
        },
    },
    css: [
        "~/assets/css/mdi-subset.css",
        "~/assets/css/fonts.css",
        "~/assets/css/background.css",
        "~/assets/css/scrollbar.css",
        "~/assets/css/appearance.css",
        "~/assets/css/design-system.css",
    ],
    hooks: {
        "build:before": () => buildMdiSubset(),
    },
    plugins: [
        "~/plugins/store.js",
        "~/plugins/mybooks.js",
        "~/plugins/session.js",
        { src: "~/plugins/siteAnalytics.client.js", mode: "client" },
        "~/plugins/load-plugins.js",
        "~/plugins/i18n.js",
        { src: "~/plugins/appearance.js", mode: "client" },
        { src: "~/plugins/security.client.js", mode: "client" },
    ],
    modules: ["vuetify-nuxt-module"],
    vuetify: {
        moduleOptions: {
            styles: { configFile: "./src/assets/css/vuetify-variables.scss" },
        },
        vuetifyOptions: {
            icons: false,
            defaults: {
                VChip: { variant: "flat" },
                VDataTableFooter: { VSelect: { variant: "underlined" } },
                // DESIGN.md 的 text-input 规范是白底 + 1px hairline-strong 描边 + 44px；
                // Vuetify 4 把默认 variant 从 Vuetify 2 的 standard 改成了 filled（灰底圆角框），
                // 导致未显式传 variant 的标准输入控件与 DESIGN.md 不一致。这里统一成 outlined；
                // 登录页 underlined、顶栏 solo-inverted、用户设置/BookNav 的 solo 等显式例外保持原样。
                VTextField: { variant: "outlined" },
                VTextarea: { variant: "outlined" },
                VSelect: { variant: "outlined" },
                VAutocomplete: { variant: "outlined" },
                VCombobox: { variant: "outlined" },
                VFileInput: { variant: "outlined" },
                // Vuetify 2 的选择控件默认 color 为 primary，Vuetify 4 去掉了默认值
                // （未传 color 时图标继承 currentColor → 黑色）。这里恢复为跟随主色。
                VCheckbox: { color: "primary" },
                VCheckboxBtn: { color: "primary" },
                VCheckboxGroup: { color: "primary" },
                VSwitch: { color: "primary" },
                VRadio: { color: "primary" },
                VRadioGroup: { color: "primary" },
            },
            localeMessages: ["en", "zhHans", "zhHant"],
            theme: {
                defaultTheme: "dark",
                themes: {
                    light: {
                        colors: {
                            primary: "#1976D2",
                            anchor: "#1976D2",
                            secondary: "#5d5b54",
                            accent: "#1976D2",
                            error: "#e03131",
                            info: "#0075de",
                            success: "#1aae39",
                            warning: "#dd5b00",
                            background: "#ffffff",
                            surface: "#ffffff",
                            "on-background": "#1a1a1a",
                            "on-surface": "#1a1a1a",
                            "on-primary": "#ffffff",
                        },
                    },
                    dark: {
                        dark: true,
                        colors: {
                            primary: "#1976D2",
                            anchor: "#82b4e8",
                            secondary: "#a4a097",
                            accent: "#1976D2",
                            error: "#ff6b6b",
                            info: "#5aa9f0",
                            success: "#46c25f",
                            warning: "#e8833a",
                            background: "#191919",
                            surface: "#202020",
                            "on-background": "#ededed",
                            "on-surface": "#ededed",
                            "on-primary": "#ffffff",
                        },
                    },
                },
            },
        },
    },
    runtimeConfig: {
        public: {
            head: {
                title: process.env.TITLE || "MyBooks",
                titleTemplate: process.env.TITLE_TEMPLATE || " %s | PoxenStudio/MyBooks",
            },
            api_url: process.env.API_URL || "http://127.0.0.1:8000",
        },
    },
    devServer: {
        port: 9000,
        host: "0.0.0.0",
    },
});
