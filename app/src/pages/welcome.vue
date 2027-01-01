<template>
  <v-row justify="center" class="fill-center">
    <v-col xs="12" sm="8">
      <v-card class="auth-card welcome-card">
        <v-toolbar color="primary" theme="dark">
          <v-toolbar-title align-center>{{
            $t("welcome.enterPassword")
          }}</v-toolbar-title>
        </v-toolbar>
        <v-card-text>
          <p class="py-6 body-3 text-center">{{ $t("welcome.description") }}</p>
          <v-form @submit.prevent="access_login">
            <v-text-field
              prepend-inner-icon="mdi-lock"
              v-model="invite_code"
              required
              :label="$t('welcome.passwordLabel')"
              type="password"
              :error="is_err"
              :error-messages="msg"
              :loading="loading"
            ></v-text-field>
            <captcha-field
              ref="captcha"
              v-model:captcha-data="captchaData"
              :captcha-config="captcha"
              scene="access"
              variant="outlined"
              :error="captchaError"
            ></captcha-field>
          </v-form>
        </v-card-text>

        <v-card-actions>
          <v-spacer></v-spacer>
          <v-btn @click="access_login" color="primary">{{
            $t("welcome.loginButton")
          }}</v-btn>
          <v-spacer></v-spacer>
        </v-card-actions>
      </v-card>
    </v-col>
  </v-row>
</template>

<script>
import { useNuxtApp, useHead } from "#app";
import usePageAsyncData from "~/composables/usePageAsyncData";
import safeNext from "~/utils/safeNext";
import { errIsCaptcha } from "~/utils/security";

export default {
  async setup() {
    const nuxtApp = useNuxtApp();
    return usePageAsyncData("welcome-access", () =>
      nuxtApp.$backend("/access"),
    );
  },
  data: () => ({
    valid: true,
    form: null,
    is_err: false,
    err: "ok",
    msg: "",
    loading: false,
    invite_code: "",
    captchaData: {},
    captchaError: "",
  }),
  created() {
    useHead(() => ({
      title: this.$t("welcome.pageTitle"),
    }));
    this.$store.commit("navbar", false);
    if (process.client && !localStorage.getItem("appearance_settings")) {
      // 用户保存过外观时（本地缓存 / 账号下发都会写这个缓存）以它为准，
      // 不能被站点默认顶掉 —— 外观设置是账号级的，优先级更高。
      // 同样走 store 的 mutation，避免 store 与 Vuetify theme 两个真值源。
      this.$store.commit(
        "appearance/adoptSiteTheme",
        localStorage.getItem("site_theme"),
      );
    }
    if (this.err == "free") {
      this.$router.push(safeNext(this.$route.query.next, "/"));
    } else if (this.err == "not_installed") {
      this.$router.push("/install");
    }
  },
  methods: {
    access_login() {
      if (this.loading) {
        return;
      }
      this.loading = true;
      this.is_err = false;
      this.msg = "";
      this.captchaError = "";
      const data = new URLSearchParams();
      data.append("invite_code", this.invite_code);
      Object.entries(this.captchaData || {}).forEach(([key, value]) => {
        data.append(key, value == null ? "" : String(value));
      });
      this.$backend("/access", {
        method: "POST",
        body: data,
      }).then(
        (rsp) => {
          this.loading = false;
          if (rsp.err != "ok") {
            if (errIsCaptcha(rsp.err)) {
              this.captchaError = rsp.msg || this.$t("captcha.invalid");
              if (this.$refs.captcha) {
                this.$refs.captcha.reset();
              }
              return;
            }
            this.is_err = true;
            this.msg = rsp.msg;
          } else {
            this.is_err = false;
            location.reload();
          }
        },
        () => {
          this.loading = false;
          this.is_err = true;
          this.msg = "请求失败，请稍后重试。";
        },
      );
    },
  },
};
</script>

<style scoped>
.welcome-card {
  max-width: 480px;
  width: calc(100% - 32px);
  margin: 0 auto;
}
@media (max-width: 960px) {
  .welcome-card {
    max-width: 560px;
  }
}
@media (max-width: 600px) {
  .welcome-card {
    max-width: 100%;
    width: calc(100% - 16px);
  }
}
</style>
