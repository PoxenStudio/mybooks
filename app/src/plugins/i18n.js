import Vue from 'vue';
import VueI18n from 'vue-i18n';
import { detectBrowserLanguage, normalizeLocale, resolveLocale } from '~/utils/locale';

Vue.use(VueI18n);

// vue-i18n locale -> Vuetify lang name
const VUETIFY_LOCALE_MAP = { zh: 'zhHans', 'zh-TW': 'zhHant', en: 'en' };

// 按需异步加载语言包，webpackChunkName 让三份 locale JSON 各自拆成独立 chunk，
// 而不是像之前那样被 require() 静态打进公共 vendor chunk，三份一起加载。
function loadLocaleMessages(i18n, locale) {
  // SSR creates a fresh i18n instance per request, so the cache must be instance-local.
  if (i18n.availableLocales.includes(locale)) {
    return Promise.resolve();
  }
  return import(/* webpackChunkName: "locale-[request]" */ `../../locales/${locale}.json`).then((messages) => {
    i18n.setLocaleMessage(locale, messages.default || messages);
  });
}

export default async ({ app }, inject) => {
  const defaultLanguage = resolveLocale();

  app.i18n = new VueI18n({
    locale: defaultLanguage,
    fallbackLocale: 'zh',
    messages: {},
  });

  const applyLocale = async (locale) => {
    const target = normalizeLocale(locale) || detectBrowserLanguage();
    await loadLocaleMessages(app.i18n, target);
    app.i18n.locale = target;
    const setVuetifyLang = (vm) => {
      const instance = vm || app;
      if (instance.$vuetify && instance.$vuetify.lang) {
        instance.$vuetify.lang.current = VUETIFY_LOCALE_MAP[target] || 'en';
      }
    };
    if (app.$vuetify && app.$vuetify.lang) {
      setVuetifyLang();
    } else if (process.client) {
      window.onNuxtReady(setVuetifyLang);
    }
    return target;
  };
  inject('applyLocale', applyLocale);

  await loadLocaleMessages(app.i18n, defaultLanguage);

  // fallbackLocale('zh') 用于补齐缺失翻译 key，非阻塞地在空闲时预取，
  // 避免非中文用户在个别缺失 key 上看不到回退文案
  if (defaultLanguage !== 'zh') {
    loadLocaleMessages(app.i18n, 'zh');
  }

  if (process.client) {
    window.onNuxtReady((nuxtApp) => {
      const initLocale = VUETIFY_LOCALE_MAP[nuxtApp.$i18n.locale] || 'en';
      nuxtApp.$vuetify.lang.current = initLocale;
      nuxtApp.$watch('$i18n.locale', async (newLocale) => {
        await loadLocaleMessages(nuxtApp.$i18n, newLocale);
        nuxtApp.$vuetify.lang.current = VUETIFY_LOCALE_MAP[newLocale] || 'en';
      });
    });
  }
};
