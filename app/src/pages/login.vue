<template>
  <v-row justify="center" class="fill-center">
    <v-col xs="12" sm="8">
      <v-card v-if="show_login" class="login-card">
        <v-toolbar
          :theme="navIsDark ? 'dark' : 'light'"
          :color="navBgColor"
          class="login-toolbar"
        >
          <v-toolbar-title
            >{{ $t("login.welcome") }} {{ siteTitle }}</v-toolbar-title
          >
          <v-spacer></v-spacer>
          <v-btn
            v-if="
              $store.state.sys &&
              $store.state.sys.allow &&
              $store.state.sys.allow.register
            "
            variant="text"
            color="primary"
            to="/signup"
            >{{ $t("login.register") }}</v-btn
          >
        </v-toolbar>
        <v-card-text>
          <v-form @submit.prevent="do_login">
            <v-text-field
              ref="usernameField"
              variant="underlined"
              prepend-icon="mdi-account"
              v-model="username"
              :label="$t('login.username')"
              type="text"
              autocomplete="username"
            ></v-text-field>
            <v-text-field
              ref="passwordField"
              variant="underlined"
              prepend-icon="mdi-lock"
              v-model="password"
              :label="$t('login.password')"
              :type="showPassword ? 'text' : 'password'"
              id="password"
              autocomplete="current-password"
              :append-inner-icon="showPassword ? 'mdi-eye-off' : 'mdi-eye'"
              @click:append-inner="showPassword = !showPassword"
            ></v-text-field>
            <captcha-field
              ref="loginCaptcha"
              v-model:captcha-data="loginCaptchaData"
              scene="sign_in"
              variant="underlined"
              :error="loginCaptchaError"
              :disabled="submitting"
            ></captcha-field>
            <p class="text-right">
              <a @click="open_reset_form">
                {{ $t("login.forgot_password") }}
              </a>
            </p>
            <div align="center">
              <v-btn type="submit" size="large" rounded color="primary">{{
                $t("login.login")
              }}</v-btn>
            </div>
          </v-form>
        </v-card-text>

        <v-card-text v-if="socials.length > 0">
          <v-divider></v-divider>
          <div align="center">
            <br />
            <small>{{ $t("login.social_login") }}</small>
            <br />
            <template v-for="s in socials" :key="s.text">
              <v-btn
                size="small"
                variant="outlined"
                :href="'/auth/login/' + s.value"
                >{{ s.text }}</v-btn
              >
              &nbsp;
            </template>
          </div>
        </v-card-text>
        <v-alert v-if="alert.msg" :type="alert.type" class="login-alert">{{
          alert.msg
        }}</v-alert>
      </v-card>

      <v-card v-else class="login-card">
        <v-toolbar
          :theme="navIsDark ? 'dark' : 'light'"
          :color="navBgColor"
          class="login-toolbar"
        >
          <v-toolbar-title>{{
            resetToken
              ? $t("login.set_new_password")
              : $t("login.reset_password")
          }}</v-toolbar-title>
        </v-toolbar>
        <v-card-text>
          <v-form
            @submit.prevent="resetToken ? do_reset_confirm() : do_reset()"
          >
            <template v-if="resetToken">
              <v-text-field
                ref="newPasswordField"
                variant="underlined"
                prepend-icon="mdi-lock"
                v-model="newPassword"
                :label="$t('login.new_password')"
                type="password"
                autocomplete="new-password"
              ></v-text-field>
              <v-text-field
                ref="newPassword2Field"
                variant="underlined"
                prepend-icon="mdi-lock-check"
                v-model="newPassword2"
                :label="$t('login.confirm_new_password')"
                type="password"
                autocomplete="new-password"
              ></v-text-field>
              <captcha-field
                ref="resetConfirmCaptcha"
                v-model:captcha-data="resetConfirmCaptchaData"
                scene="reset_confirm"
                variant="underlined"
                :error="resetConfirmCaptchaError"
                :disabled="submitting"
              ></captcha-field>
            </template>
            <template v-else>
              <v-text-field
                ref="resetUsernameField"
                variant="underlined"
                prepend-icon="mdi-account"
                v-model="username"
                :label="$t('login.username')"
                type="text"
                autocomplete="username"
              ></v-text-field>
              <v-text-field
                ref="emailField"
                variant="underlined"
                prepend-icon="mdi-email"
                v-model="email"
                :label="$t('login.email')"
                type="email"
                autocomplete="email"
              ></v-text-field>
              <captcha-field
                ref="resetRequestCaptcha"
                v-model:captcha-data="resetRequestCaptchaData"
                scene="reset_request"
                variant="underlined"
                :error="resetRequestCaptchaError"
                :disabled="submitting"
              ></captcha-field>
            </template>
            <div align="center">
              <v-btn
                rounded
                variant="text"
                class="mr-5"
                :to="{ path: '/login' }"
                >{{ $t("login.back") }}</v-btn
              >
              <v-btn
                type="submit"
                rounded
                color="primary"
                :loading="submitting"
                :disabled="submitting"
              >
                {{
                  resetToken ? $t("login.save_new_password") : $t("login.reset")
                }}
              </v-btn>
            </div>
          </v-form>
        </v-card-text>
        <v-alert v-if="alert.msg" :type="alert.type" class="login-alert">{{
          alert.msg
        }}</v-alert>
      </v-card>
    </v-col>
  </v-row>
</template>

<script>
import { useHead } from "#app";
import { isLightBackground, resolveBrandColor } from "~/utils/appearance";
import { errIsCaptcha } from "~/utils/security";
import safeNext from "~/utils/safeNext";

export default {
  data: () => ({
    username: "",
    password: "",
    email: "",
    newPassword: "",
    newPassword2: "",
    loginCaptchaData: {},
    resetRequestCaptchaData: {},
    resetConfirmCaptchaData: {},
    loginCaptchaError: "",
    resetRequestCaptchaError: "",
    resetConfirmCaptchaError: "",
    resetToken: "",
    show_login: true,
    showPassword: false,
    submitting: false,
    alert: {
      type: "error",
      msg: "",
    },
  }),
  created() {
    useHead(() => ({
      title: this.$t("login.login"),
    }));
    // Clear the username and password fields
    this.username = "";
    this.password = "";
    this.resetToken =
      this.$route.path === "/reset-password"
        ? String(this.$route.query.token || "")
        : "";
    this.show_login =
      !this.resetToken && this.$route.path !== "/reset-password";
    if (this.resetToken) {
      this.verify_reset_token();
    }

    const socialError = this.$route.query.social_error;
    if (socialError) {
      this.alert.msg =
        socialError === "pending"
          ? this.$t("login.social_pending_approval")
          : this.$t("login.social_register_closed");
    } else if (this.$route.query.reset === "success") {
      this.alert.type = "success";
      this.alert.msg = this.$t("login.reset_success");
    }
    if (this.$route.query.reason === "session_replaced") {
      this.alert.type = "warning";
      this.alert.msg = this.$t("login.session_replaced");
    }

    this.$store.commit("navbar", false);

    // 只在客户端执行DOM和localStorage操作
    if (process.client) {
      // 为body添加login-page类名，应用背景图样式
      document.body.classList.add("login-page");

      // 深浅色：外观设置（plugins/appearance.js 已在应用启动时按本地缓存设好）
      // 优先，只有用户从未保存过外观时才退回站点默认 site_theme。
      // 走 store 的 mutation 而不是直接改 Vuetify theme：深浅色的真值在 store，
      // 直接改 Vuetify 会让两者分裂（面板选中态错位 / 下一次 applyAppearance 又盖回去），
      // 判据也收敛到 utils/appearance.js 的 siteThemeIsDark，与首帧脚本一致。
      if (!localStorage.getItem("appearance_settings")) {
        this.$store.commit(
          "appearance/adoptSiteTheme",
          localStorage.getItem("site_theme"),
        );
      }

      // 延迟执行focus，确保DOM已渲染
      this.$nextTick(() => {
        if (this.$refs.usernameField) {
          this.$refs.usernameField.focus();
        }
      });
    }

    // API调用放在最后，确保状态管理稳定
    this.$backend("/user/info").then((rsp) => {
      // 这个响应属于"登录页首屏的匿名快照"：如果用户已经在它返回前登录成功，
      // 不能再拿它把 store 里的新会话覆盖回匿名。
      if (!(this.$store.state.user && this.$store.state.user.is_login)) {
        this.$store.commit("login", rsp);
      }
      // 更新页面标题模板
      if (rsp.sys && rsp.sys.title) {
        this.$store.commit("sync_sys", rsp.sys);
      }
      if (
        rsp.session_replaced &&
        this.$route.query.reason !== "session_replaced"
      ) {
        this.alert.type = "warning";
        this.alert.msg = this.$t("login.session_replaced");
      }
    });
  },
  mounted() {
    this.onAutofillEvent = () => {
      this.syncAutofilledFields();
      clearTimeout(this._autofillSyncTimer);
      this._autofillSyncTimer = setTimeout(
        () => this.syncAutofilledFields(),
        80,
      );
    };
    this._autofillEvents = [
      "animationstart",
      "focusin",
      "input",
      "change",
      "pointerdown",
      "click",
      "keydown",
    ];
    this._autofillEvents.forEach((event) => {
      this.$el.addEventListener(event, this.onAutofillEvent);
    });
    this.$nextTick(() => this.syncAutofilledFields());
    this._autofillInterval = setInterval(
      () => this.syncAutofilledFields(),
      250,
    );
  },
  beforeUnmount() {
    // 页面销毁时移除login-page类名
    if (process.client) {
      document.body.classList.remove("login-page");
    }
    if (this.$el && this.onAutofillEvent) {
      (this._autofillEvents || []).forEach((event) => {
        this.$el.removeEventListener(event, this.onAutofillEvent);
      });
    }
    clearTimeout(this._autofillSyncTimer);
    clearInterval(this._autofillInterval);
  },
  computed: {
    socials: function () {
      if (!this.$store.state.sys || !this.$store.state.sys.socials) {
        return [];
      }
      return this.$store.state.sys.socials;
    },
    siteTitle() {
      return (this.$store.state.sys && this.$store.state.sys.title) || "MyBooks";
    },
    navBgColor() {
      return resolveBrandColor(this.$store.state.appearance.brandColor);
    },
    navIsDark() {
      return !isLightBackground(this.navBgColor);
    },
    // 登录后回跳：safeNext 保证同源站内（挡 //evil.com、/\evil.com 这类），
    // 再排除登录/退出等"回去没意义或会自我注销"的目标。
    nextTarget() {
      const target = safeNext(this.$route.query.next, "/");
      const path = target.split(/[?#]/)[0].replace(/\/+$/, "");
      // /api/* 是接口不是页面：整页跳过去只会看到一个 JSON，直接回首页
      if (
        /^\/(login|logout|signup|welcome|reset-password)(\/|$)/.test(path) ||
        path.startsWith("/api/")
      ) {
        return "/";
      }
      return target;
    },
  },
  methods: {
    syncAutofilledFields() {
      const fields = [
        ["usernameField", "username"],
        ["passwordField", "password"],
        ["resetUsernameField", "username"],
        ["emailField", "email"],
        ["newPasswordField", "newPassword"],
        ["newPassword2Field", "newPassword2"],
      ];
      for (const [refName, prop] of fields) {
        const field = this.$refs[refName];
        const input =
          field && field.$el ? field.$el.querySelector("input") : null;
        if (!input) continue;
        if (input.value && input.value !== this[prop]) {
          this[prop] = input.value;
        }
      }
    },
    // 这些是后端路由（阅读器 / 文件 / OPDS 等），前端没有对应页面，
    // 用 router.push 会渲染空白或 404，必须整页跳转交给后端。
    // 注意 /opds 本身（不带子路径）也是后端路由，边界要匹配路径结束。
    needsFullLoad(target) {
      return /^\/(read|get|opds|books|podcast)(\/|$|\?)/.test(target);
    },
    appendCaptcha(data, captchaData) {
      Object.entries(captchaData || {}).forEach(([key, value]) => {
        data.append(key, value == null ? "" : String(value));
      });
    },
    do_login: function () {
      this.syncAutofilledFields();
      // 防双击：两次 sign_in 会连着触发 resetSession/ensureSession/导航
      if (this.submitting) {
        return;
      }
      this.submitting = true;
      this.loginCaptchaError = "";
      var data = new URLSearchParams();
      data.append("username", this.username);
      data.append("password", this.password);
      this.appendCaptcha(data, this.loginCaptchaData);
      this.$backend("/user/sign_in", {
        method: "POST",
        body: data,
      }).then(
        (rsp) => {
          if (rsp.err != "ok") {
            this.submitting = false;
            if (errIsCaptcha(rsp.err)) {
              this.loginCaptchaError = rsp.msg || this.$t("captcha.invalid");
              if (this.$refs.loginCaptcha) {
                this.$refs.loginCaptcha.reset();
              }
              return;
            }
            this.alert.type = "error";
            this.alert.msg = rsp.msg;
            return;
          }
          this.$store.commit("navbar", true);
          // 登录接口只回 {err:"ok"}，store 里的 user.is_login 还没更新；
          // 全站守卫靠它判断放行，所以先作废旧的"未登录"快照、重新拉一次会话，
          // 再跳回被拦下的原页面，否则会刚登录就被守卫弹回 /login。
          if (this.$resetSession) {
            this.$resetSession();
          }
          const go = (info) => {
            this.submitting = false;
            const user = (info && info.user) || this.$store.state.user || {};
            if (!user.is_login) {
              // cookie 没被接受（禁用 cookie / 反代丢 Set-Cookie）：留在登录页提示，
              // 别跳到深链再被守卫弹回来，变成没有提示的死循环。
              this.alert.type = "error";
              this.alert.msg =
                "登录状态未生效，请检查浏览器是否允许本站 Cookie 后重试。";
              return;
            }
            const target = this.nextTarget;
            if (this.needsFullLoad(target)) {
              window.location.assign(target);
            } else {
              this.$router.push(
                target,
                () => {},
                () => {},
              );
            }
          };
          if (this.$ensureSession) {
            this.$ensureSession().then(go, () => go());
          } else {
            go();
          }
        },
        () => {
          // $backend 对 5xx/网络错误会 reject，不能让按钮一直"点了没反应"
          this.submitting = false;
          this.alert.type = "error";
          this.alert.msg = "登录请求失败，请稍后重试。";
        },
      );
    },
    open_reset_form: function () {
      this.alert.msg = "";
      this.$router.push(
        { path: "/reset-password" },
        () => {},
        () => {},
      );
    },
    verify_reset_token: function () {
      this.$backend(
        "/user/reset?token=" + encodeURIComponent(this.resetToken),
      ).then(
        (rsp) => {
          if (rsp.err !== "ok") {
            this.alert.type = "error";
            this.alert.msg = rsp.msg;
          }
        },
        () => {
          this.alert.type = "error";
          this.alert.msg = this.$t("login.reset_link_invalid");
        },
      );
    },
    do_reset: function () {
      this.syncAutofilledFields();
      if (this.submitting) {
        return;
      }
      this.submitting = true;
      this.alert.msg = "";
      this.resetRequestCaptchaError = "";
      var data = new URLSearchParams();
      data.append("username", this.username);
      data.append("email", this.email);
      this.appendCaptcha(data, this.resetRequestCaptchaData);
      this.$backend("/user/reset", {
        method: "POST",
        body: data,
      }).then(
        (rsp) => {
          this.submitting = false;
          if (errIsCaptcha(rsp.err)) {
            this.resetRequestCaptchaError = rsp.msg || this.$t("captcha.invalid");
            if (this.$refs.resetRequestCaptcha) {
              this.$refs.resetRequestCaptcha.reset();
            }
            return;
          }
          this.alert.type = rsp.err == "ok" ? "success" : "error";
          this.alert.msg =
            rsp.err == "ok" ? this.$t("login.reset_email_sent") : rsp.msg;
        },
        () => {
          this.submitting = false;
          this.alert.type = "error";
          this.alert.msg = this.$t("login.reset_request_failed");
        },
      );
    },
    do_reset_confirm: function () {
      this.syncAutofilledFields();
      if (this.submitting) {
        return;
      }
      if (this.newPassword !== this.newPassword2) {
        this.alert.type = "error";
        this.alert.msg = this.$t("login.passwords_not_match");
        return;
      }
      this.submitting = true;
      this.alert.msg = "";
      this.resetConfirmCaptchaError = "";
      var data = new URLSearchParams();
      data.append("token", this.resetToken);
      data.append("password", this.newPassword);
      data.append("password2", this.newPassword2);
      this.appendCaptcha(data, this.resetConfirmCaptchaData);
      this.$backend("/user/reset/confirm", {
        method: "POST",
        body: data,
      }).then(
        (rsp) => {
          this.submitting = false;
          if (rsp.err !== "ok") {
            if (errIsCaptcha(rsp.err)) {
              this.resetConfirmCaptchaError =
                rsp.msg || this.$t("captcha.invalid");
              if (this.$refs.resetConfirmCaptcha) {
                this.$refs.resetConfirmCaptcha.reset();
              }
              return;
            }
            this.alert.type = "error";
            this.alert.msg = rsp.msg;
            return;
          }
          this.$router.push(
            { path: "/login", query: { reset: "success" } },
            () => {},
            () => {},
          );
        },
        () => {
          this.submitting = false;
          this.alert.type = "error";
          this.alert.msg = this.$t("login.reset_request_failed");
        },
      );
    },
  },
};
</script>

<style>
@keyframes loginAutofillStart {
  from {
    opacity: 0.99;
  }
  to {
    opacity: 1;
  }
}
.login-card input:-webkit-autofill,
.login-card input:autofill {
  animation-name: loginAutofillStart;
  animation-duration: 0.001s;
}
.login-card input:-webkit-autofill,
.login-card input:-webkit-autofill:hover,
.login-card input:-webkit-autofill:focus,
.login-card input:-webkit-autofill:active {
  -webkit-box-shadow: 0 0 0 1000px var(--at-bg-surface) inset !important;
  -webkit-text-fill-color: var(--at-text-primary) !important;
  caret-color: var(--at-text-primary);
}
.login-card
  .v-field:has(input:-webkit-autofill)
  .v-field-label:not(.v-field-label--floating),
.login-card .v-field:has(input:autofill) .v-field-label:not(.v-field-label--floating) {
  visibility: hidden;
}
.login-card .v-field:has(input:-webkit-autofill) .v-field-label--floating,
.login-card .v-field:has(input:autofill) .v-field-label--floating {
  visibility: visible;
}
.login-card .v-field--variant-underlined .v-field__outline::before {
  border-color: var(--at-border-strong) !important;
}
.login-card .v-field--variant-underlined.v-field--focused .v-field__outline::after {
  border-color: var(--at-color-primary) !important;
}
.login-card .v-card-text {
  padding-top: 24px;
}
.login-card .v-input__prepend {
  margin-inline-end: 9px;
}
.login-card .v-input--focused:not(.v-input--error) .v-input__prepend > .v-icon {
  color: var(--at-color-primary);
  opacity: 1;
}
.login-card
  .v-field--variant-underlined.v-field--focused:not(.v-field--error)
  .v-field-label {
  color: var(--at-color-primary-text);
}
.fill-center {
  margin-top: 6%;
}
.login-card {
  max-width: 480px;
  width: calc(100% - 32px);
  margin: 0 auto;
  box-shadow: var(--at-shadow-dialog) !important;
  transition:
    width 0.3s ease,
    max-width 0.3s ease;
}
@media (max-width: 960px) {
  .login-card {
    max-width: 560px;
  }
}
@media (max-width: 600px) {
  .login-card {
    max-width: 100%;
    width: calc(100% - 16px);
  }
}
.v-application .v-alert.login-alert {
  border-radius: 0 !important;
}
.v-application .v-toolbar.login-toolbar,
.v-application .v-toolbar.login-toolbar > .v-toolbar__content {
  border-top-left-radius: var(--at-radius-dialog, 12px) !important;
  border-top-right-radius: var(--at-radius-dialog, 12px) !important;
  border-bottom-left-radius: 0px !important;
  border-bottom-right-radius: 0px !important;
  overflow: hidden;
}
</style>
