import { defineNuxtPlugin } from "#app";
import { applySiteAnalytics } from "~/utils/siteAnalytics";

export default defineNuxtPlugin((nuxtApp) => {
    const store = nuxtApp.$store;
    if (!store) return;
    store.watch(
        (state) => state.sys && state.sys.site_analytics,
        (config) => applySiteAnalytics(config),
        { immediate: true },
    );
});
