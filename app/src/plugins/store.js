import { defineNuxtPlugin } from "#app";
import { createStore } from "vuex";
import { mutations, state } from "~/store";
import * as appearance from "~/store/appearance";
import { readSessionCache } from "~/utils/sessionCache";

export default defineNuxtPlugin((nuxtApp) => {
    const store = createStore({
        state,
        mutations,
        modules: { appearance },
        strict: import.meta.dev,
    });

    const cached = readSessionCache();
    if (cached && cached.user && cached.sys) {
        store.commit("login", { user: cached.user, sys: cached.sys });
        store.commit("sync_sys", cached.sys);
    }

    nuxtApp.vueApp.use(store);
    nuxtApp.provide("store", store);
});
