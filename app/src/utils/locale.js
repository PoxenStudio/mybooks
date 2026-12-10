export const SUPPORTED_LOCALES = ["zh", "zh-TW", "en"];
export const FOLLOW_SYSTEM = "auto";
export const LANGUAGE_STORAGE_KEY = "ui_language";

export const LOCALE_LABEL_KEYS = {
    zh: "language.zh",
    "zh-TW": "language.zh_TW",
    en: "language.en",
};

export const LOCALE_OPTIONS = [
    { value: FOLLOW_SYSTEM, label: "language.followSystem" },
    { value: "zh", label: LOCALE_LABEL_KEYS.zh },
    { value: "zh-TW", label: LOCALE_LABEL_KEYS["zh-TW"] },
    { value: "en", label: LOCALE_LABEL_KEYS.en },
];

export function normalizeLocale(value) {
    if (typeof value !== "string") return "";
    const raw = value.trim().toLowerCase().replace("_", "-");
    if (/^zh-(tw|hant|hk|mo)/.test(raw)) return "zh-TW";
    if (raw.startsWith("zh")) return "zh";
    if (raw.startsWith("en")) return "en";
    return "";
}

export function normalizePreference(value) {
    if (value === FOLLOW_SYSTEM) return FOLLOW_SYSTEM;
    return normalizeLocale(value);
}

export function detectBrowserLanguage() {
    if (process.server) return "zh";
    const language = navigator.language || (navigator.languages && navigator.languages[0]) || "";
    return normalizeLocale(language) || "en";
}

export function readCachedLanguage() {
    if (process.server) return "";
    try {
        return normalizePreference(localStorage.getItem(LANGUAGE_STORAGE_KEY));
    } catch (e) {
        return "";
    }
}

export function writeCachedLanguage(value) {
    if (process.server) return;
    try {
        localStorage.setItem(LANGUAGE_STORAGE_KEY, value);
    } catch (e) {
        // localStorage 不可用时仅保留当前会话语言
    }
}

export function resolveLocale({ userLanguage, siteLanguage, cachedLanguage } = {}) {
    const user = normalizePreference(userLanguage);
    if (user === FOLLOW_SYSTEM) return detectBrowserLanguage();
    if (user) return user;

    const cached = normalizePreference(cachedLanguage === undefined ? readCachedLanguage() : cachedLanguage);
    if (cached === FOLLOW_SYSTEM) return detectBrowserLanguage();
    if (cached) return cached;

    const site = normalizePreference(siteLanguage);
    if (site === FOLLOW_SYSTEM || !site) return detectBrowserLanguage();
    return site;
}
