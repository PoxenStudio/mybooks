import { createI18n } from "vue-i18n";
import { watch } from "vue";
import { defineNuxtPlugin } from "#app";
import { detectBrowserLanguage, normalizeLocale, resolveLocale } from "~/utils/locale";

const VUETIFY_LOCALE_MAP = { zh: "zhHans", "zh-TW": "zhHant", en: "en" };

function loadLocaleMessages(i18n, locale) {
    if (i18n.global.availableLocales.includes(locale)) {
        return Promise.resolve();
    }
    return import(`../../locales/${locale}.json`).then((messages) => {
        i18n.global.setLocaleMessage(locale, messages.default || messages);
    });
}

export default defineNuxtPlugin(async (nuxtApp) => {
    const defaultLanguage = resolveLocale();
    const i18n = createI18n({
        legacy: true,
        locale: defaultLanguage,
        fallbackLocale: "zh",
        messages: {},
    });

    nuxtApp.vueApp.use(i18n);
    nuxtApp.provide("i18n", i18n);

    const setVuetifyLocale = (locale) => {
        const vuetify = nuxtApp.$vuetify;
        const current = vuetify && vuetify.locale && vuetify.locale.current;
        if (current && typeof current === "object" && "value" in current) {
            current.value = VUETIFY_LOCALE_MAP[locale] || "en";
        }
    };

    const applyLocale = async (locale) => {
        const target = normalizeLocale(locale) || detectBrowserLanguage();
        await loadLocaleMessages(i18n, target);
        i18n.global.locale = target;
        setVuetifyLocale(target);
        return target;
    };
    nuxtApp.provide("applyLocale", applyLocale);

    await loadLocaleMessages(i18n, defaultLanguage);
    setVuetifyLocale(defaultLanguage);

    if (defaultLanguage !== "zh") {
        loadLocaleMessages(i18n, "zh");
    }

    watch(() => i18n.global.locale, async (locale) => {
        await loadLocaleMessages(i18n, locale);
        setVuetifyLocale(locale);
    });
});
