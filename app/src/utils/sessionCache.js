const STORAGE_KEY = "mybooks_session_cache_v1";

const USER_CACHE_FIELDS = [
    "avatar",
    "is_login",
    "is_admin",
    "is_guest",
    "nickname",
    "username",
    "email",
    "language",
    "appearance",
];

const SYS_CACHE_FIELDS = [
    "title",
    "language",
    "allow",
    "modules",
    "friends",
    "socials",
    "sidebar_items",
    "theme",
    "footer",
    "site_analytics",
    "footer_watermark",
    "header",
    "standalone",
    "hide_project_links",
    "siteUrl",
    "maxUploadSize",
    "chunkUploadSize",
    "aiEnabled",
    "defaultPageSize",
    "indexPage",
    "showUserInfo",
    "home_motion",
    "lite",
    "version",
    "performanceMode",
    "enable_opds_service",
    "enable_podcast_service",
    "enable_webdav_service",
    "timezone",
    "timezoneLabel",
    "icon",
    "books",
    "tags",
    "folders",
    "authors",
    "publishers",
    "series",
    "audiobooks",
    "physicals",
    "users",
    "active",
    "mtime",
];

function canUseStorage() {
    return typeof window !== "undefined" && !!window.localStorage;
}

function pickFields(source, fields) {
    const result = {};
    if (!source || typeof source !== "object") {
        return result;
    }
    for (const field of fields) {
        if (Object.prototype.hasOwnProperty.call(source, field)) {
            result[field] = source[field];
        }
    }
    return result;
}

function projectSession(rsp) {
    if (!rsp || !rsp.user || !rsp.sys || !rsp.user.is_login) {
        return null;
    }
    return {
        user: pickFields(rsp.user, USER_CACHE_FIELDS),
        sys: pickFields(rsp.sys, SYS_CACHE_FIELDS),
    };
}

export function readSessionCache() {
    if (!canUseStorage()) {
        return null;
    }
    try {
        const raw = window.localStorage.getItem(STORAGE_KEY);
        if (!raw) {
            return null;
        }
        const parsed = JSON.parse(raw);
        const projected = projectSession(parsed);
        if (!projected) {
            window.localStorage.removeItem(STORAGE_KEY);
            return null;
        }
        return {
            user: projected.user,
            sys: projected.sys,
            cachedAt: Number(parsed.cachedAt) || 0,
        };
    } catch (e) {
        return null;
    }
}

export function writeSessionCache(rsp) {
    if (!canUseStorage()) {
        return;
    }
    const projected = projectSession(rsp);
    if (!projected) {
        clearSessionCache();
        return;
    }
    try {
        window.localStorage.setItem(STORAGE_KEY, JSON.stringify({
            user: projected.user,
            sys: projected.sys,
            cachedAt: Date.now(),
        }));
    } catch (e) {
        // ignore storage quota / privacy mode
    }
}

export function clearSessionCache() {
    if (!canUseStorage()) {
        return;
    }
    try {
        window.localStorage.removeItem(STORAGE_KEY);
    } catch (e) {
        // ignore privacy mode
    }
}
