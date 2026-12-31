import { defineNuxtPlugin } from "#app";
import {
    clearFpCookie,
    collectProbeSignals,
    computeFingerprint,
    readFpCookie,
    writeFpCookie,
} from "~/utils/security";

export default defineNuxtPlugin((nuxtApp) => {
    const store = nuxtApp.$store;
    let active = false;
    let currentFp = "";
    let syncing = false;
    let scheduled = false;

    const readEnabled = () => {
        const sys = store && store.state && store.state.sys;
        return !!(
            sys &&
            sys.security &&
            sys.security.anti_crawler &&
            sys.security.anti_crawler.enabled
        );
    };

    const sendProbe = (fp, fpChanged) => {
        if (!active || !fp) return;
        const payload = {
            fp,
            fp_changed: !!fpChanged,
            signals: collectProbeSignals(),
        };
        try {
            fetch("/api/security/probe", {
                method: "POST",
                credentials: "include",
                keepalive: true,
                headers: {
                    "Content-Type": "application/json",
                    "X-MyBooks-FP": fp,
                },
                body: JSON.stringify(payload),
            }).catch(() => {});
        } catch (error) {
            console.warn("Security probe failed:", error);
        }
    };

    const enable = (fpChanged) => {
        const previous = readFpCookie();
        const fp = computeFingerprint();
        const changed = !!previous && previous !== fp;
        active = true;
        currentFp = fp;
        writeFpCookie(fp);
        sendProbe(fp, changed || fpChanged);
    };

    const disable = () => {
        active = false;
        currentFp = "";
        clearFpCookie();
    };

    const sync = () => {
        scheduled = false;
        if (syncing) return;
        syncing = true;
        try {
            const want = readEnabled();
            if (want) {
                const fp = computeFingerprint();
                if (!active) {
                    enable(false);
                } else if (fp !== currentFp) {
                    currentFp = fp;
                    writeFpCookie(fp);
                    sendProbe(fp, true);
                }
            } else if (active) {
                disable();
            }
        } catch (error) {
            console.warn("Security plugin sync failed:", error);
        } finally {
            syncing = false;
        }
    };

    const scheduleSync = () => {
        if (scheduled) return;
        scheduled = true;
        const run = () => {
            if (import.meta.client) {
                setTimeout(sync, 0);
            } else {
                sync();
            }
        };
        run();
    };

    nuxtApp.provide("securityFp", () => (active ? currentFp : ""));

    if (store && typeof store.watch === "function") {
        store.watch(
            () => readEnabled(),
            () => scheduleSync(),
            { immediate: true },
        );
    } else {
        sync();
    }

    if (typeof nuxtApp.$onSessionUpdate === "function") {
        nuxtApp.$onSessionUpdate(() => scheduleSync());
    }
});
