const FP_VERSION = "v1";
export const FP_COOKIE = "mb_fp";
export const FP_PATTERN = /^v1:[0-9a-f]{32}$/;
const FP_MAX_AGE = 365 * 24 * 3600;

function fnv1a32(text, offset, prime, seed) {
    let hash = (offset ^ seed) >>> 0;
    for (let i = 0; i < text.length; i += 1) {
        hash ^= text.charCodeAt(i);
        hash = Math.imul(hash, prime) >>> 0;
    }
    return hash >>> 0;
}

function hash32(text) {
    const parts = [
        fnv1a32(text, 0x811c9dc5, 0x01000193, 0x9e3779b9),
        fnv1a32(text, 0x811c9dc5, 0x01000193, 0x85ebca6b),
        fnv1a32(text, 0x050c5d1f, 0x01000193, 0xc2b2ae35),
        fnv1a32(text, 0x811c9dc5, 0x00000001 | 0x01000195, 0x27d4eb2f),
    ];
    return parts.map((value) => value.toString(16).padStart(8, "0")).join("");
}

export function browserFamily(userAgent) {
    const ua = String(userAgent || "");
    if (/Edg\//.test(ua)) return "edge";
    if (/OPR\/|Opera/.test(ua)) return "opera";
    if (/Firefox\//.test(ua)) return "firefox";
    if (/Chrome\//.test(ua) && !/Chromium\//.test(ua)) return "chrome";
    if (/Safari\//.test(ua)) return "safari";
    return "other";
}

function resolveTimezone() {
    try {
        return Intl.DateTimeFormat().resolvedOptions().timeZone || "";
    } catch (error) {
        return "";
    }
}

export function computeFingerprint() {
    const nav = typeof navigator !== "undefined" ? navigator : {};
    const scr = typeof screen !== "undefined" ? screen : {};
    const dpr =
        typeof window !== "undefined" && window.devicePixelRatio
            ? Math.round(window.devicePixelRatio * 100) / 100
            : 1;
    const features = {
        browser: browserFamily(nav.userAgent || ""),
        platform: nav.platform || "",
        language: nav.language || (nav.languages && nav.languages[0]) || "",
        timezone: resolveTimezone(),
        screen: `${scr.width || 0}x${scr.height || 0}`,
        dpr: dpr.toFixed(2),
    };
    return FP_VERSION + ":" + hash32(JSON.stringify(features));
}

export function isValidFp(value) {
    return FP_PATTERN.test(String(value || ""));
}

export function readCookie(name) {
    if (typeof document === "undefined") return "";
    const prefix = name + "=";
    const parts = String(document.cookie || "").split(";");
    for (const part of parts) {
        const item = part.trim();
        if (item.startsWith(prefix)) {
            try {
                return decodeURIComponent(item.slice(prefix.length));
            } catch (error) {
                return item.slice(prefix.length);
            }
        }
    }
    return "";
}

export function writeCookie(name, value, maxAgeSeconds = FP_MAX_AGE) {
    if (typeof document === "undefined") return;
    const secure = typeof location !== "undefined" && location.protocol === "https:";
    document.cookie =
        `${name}=${value}; Path=/; Max-Age=${maxAgeSeconds}; SameSite=Lax` +
        (secure ? "; Secure" : "");
}

export function readFpCookie() {
    const value = readCookie(FP_COOKIE).trim().toLowerCase();
    return isValidFp(value) ? value : "";
}

export function writeFpCookie(fp) {
    if (!isValidFp(fp)) return;
    writeCookie(FP_COOKIE, fp, FP_MAX_AGE);
}

export function clearFpCookie() {
    writeCookie(FP_COOKIE, "", 0);
}

function collectWebgl() {
    try {
        const canvas = document.createElement("canvas");
        const gl =
            canvas.getContext("webgl") || canvas.getContext("experimental-webgl");
        if (!gl) return "";
        const debugInfo = gl.getExtension("WEBGL_debug_renderer_info");
        const renderer = debugInfo
            ? gl.getParameter(debugInfo.UNMASKED_RENDERER_WEBGL)
            : gl.getParameter(gl.RENDERER);
        return String(renderer || "").slice(0, 200);
    } catch (error) {
        return "";
    }
}

export function collectProbeSignals() {
    const nav = typeof window !== "undefined" ? window.navigator || {} : {};
    const languages = nav.languages
        ? nav.languages.length
        : nav.language
          ? 1
          : 0;
    return {
        webdriver: nav.webdriver === true,
        has_chrome:
            typeof window !== "undefined" &&
            typeof window.chrome === "object" &&
            !!window.chrome,
        plugins: nav.plugins ? nav.plugins.length : 0,
        languages,
        webgl: collectWebgl(),
        outer_width: typeof window !== "undefined" ? Number(window.outerWidth) || 0 : 0,
        outer_height: typeof window !== "undefined" ? Number(window.outerHeight) || 0 : 0,
    };
}

export function getSecurityTheme() {
    if (typeof document === "undefined") return "light";
    const root = document.documentElement;
    if (
        root.getAttribute("data-appearance-dark") === "1" ||
        root.classList.contains("v-theme--dark")
    ) {
        return "dark";
    }
    return "light";
}

function hasControlChars(text) {
    for (let i = 0; i < text.length; i += 1) {
        const code = text.charCodeAt(i);
        if (code < 32 || code === 127) return true;
    }
    return false;
}

export function safeNext(raw, fallback = "/") {
    if (!raw || typeof raw !== "string") return fallback;
    const value = raw.trim();
    if (!value.startsWith("/") || value.startsWith("//")) return fallback;
    if (value.includes("\\") || hasControlChars(value)) {
        return fallback;
    }
    if (typeof window === "undefined") return value;
    try {
        const parsed = new URL(value, window.location.origin);
        if (parsed.origin !== window.location.origin) return fallback;
        return parsed.pathname + parsed.search + parsed.hash;
    } catch (error) {
        return fallback;
    }
}

export function encodeNextB64(path) {
    const text = String(path || "/");
    if (typeof TextEncoder === "undefined" || typeof btoa === "undefined") {
        return "";
    }
    const bytes = new TextEncoder().encode(text);
    let binary = "";
    bytes.forEach((byte) => {
        binary += String.fromCharCode(byte);
    });
    return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function decodeNextB64(raw) {
    const text = String(raw || "").trim();
    if (!text || typeof atob === "undefined") return "";
    try {
        const padded = text.replace(/-/g, "+").replace(/_/g, "/");
        const binary = atob(padded + "=".repeat((4 - (padded.length % 4)) % 4));
        const bytes = Uint8Array.from(binary, (char) => char.charCodeAt(0));
        const decoded =
            typeof TextDecoder !== "undefined"
                ? new TextDecoder().decode(bytes)
                : binary;
        return safeNext(decoded, "");
    } catch (error) {
        return "";
    }
}

export async function fetchCaptchaChallenge(scene, theme, language = "") {
    const params = new URLSearchParams({ scene, theme });
    const headers = {};
    if (language) headers["X-MyBooks-Language"] = language;
    const response = await fetch("/api/captcha/new?" + params.toString(), {
        credentials: "include",
        headers,
    });
    if (!response.ok) {
        return { err: "captcha.unavailable" };
    }
    return response.json();
}

const scriptPromises = {};

export function loadScriptOnce(src) {
    if (typeof document === "undefined") {
        return Promise.reject(new Error("no document"));
    }
    if (scriptPromises[src]) return scriptPromises[src];
    scriptPromises[src] = new Promise((resolve, reject) => {
        const existing = Array.from(document.scripts || []).find(
            (script) => script.src === src,
        );
        if (existing) {
            resolve();
            return;
        }
        const script = document.createElement("script");
        script.src = src;
        script.async = true;
        script.onload = () => resolve();
        script.onerror = () => {
            delete scriptPromises[src];
            script.remove();
            reject(new Error("load failed"));
        };
        document.head.appendChild(script);
    });
    return scriptPromises[src];
}

export function errIsCaptcha(err) {
    return typeof err === "string" && err.startsWith("captcha.");
}
