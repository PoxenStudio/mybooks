import { defineNuxtPlugin } from "#app";
import VueCookies from "vue-cookies";

export default defineNuxtPlugin((nuxtApp) => {
    nuxtApp.vueApp.use(VueCookies);
    nuxtApp.provide("cookies", VueCookies);
});
