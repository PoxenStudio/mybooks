import { defineNuxtPlugin } from "#app";
import { createStore } from "vuex";
import { mutations, state } from "~/store";
import * as appearance from "~/store/appearance";

export default defineNuxtPlugin((nuxtApp) => {
    const store = createStore({
        state,
        mutations,
        modules: { appearance },
        strict: import.meta.dev,
    });

    nuxtApp.vueApp.use(store);
    nuxtApp.provide("store", store);
});
