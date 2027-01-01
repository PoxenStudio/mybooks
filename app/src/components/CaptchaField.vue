<template>
  <div v-if="enabled" class="captcha-field">
    <template v-if="provider === 'builtin' || provider === ''">
      <div class="captcha-row">
        <v-text-field
          ref="codeInput"
          class="captcha-input"
          :model-value="code"
          :variant="variant"
          prepend-inner-icon="mdi-shield-check-outline"
          :label="$t('captcha.label')"
          :placeholder="$t('captcha.placeholder')"
          maxlength="4"
          autocomplete="off"
          autocapitalize="characters"
          spellcheck="false"
          :error-messages="error ? [error] : []"
          :disabled="disabled || loading"
          @update:model-value="onCodeInput"
        ></v-text-field>
        <button
          type="button"
          class="captcha-image-btn"
          :aria-label="$t('captcha.refresh')"
          :disabled="disabled || loading"
          @click="refresh"
        >
          <v-progress-circular v-if="loading" indeterminate size="18" />
          <span v-else-if="loadError" class="captcha-image-failed">
            <v-icon size="18">mdi-refresh</v-icon>
            <span class="text-caption">{{ $t("captcha.load_failed") }}</span>
          </span>
          <img
            v-else-if="builtinImage"
            :src="builtinImage"
            :alt="$t('captcha.refresh')"
            draggable="false"
          />
        </button>
      </div>
      <div class="text-caption text-medium-emphasis">
        {{ loadError || $t("captcha.hint") }}
      </div>
    </template>

    <template v-else>
      <div v-if="loadError" class="captcha-external">
        <v-btn variant="outlined" size="small" :disabled="disabled" @click="refresh">
          <v-icon start size="small">mdi-refresh</v-icon>
          {{ $t("captcha.load_failed") }}
        </v-btn>
      </div>
      <div v-else-if="externalVerified" class="captcha-external captcha-verified">
        <v-icon color="success" size="small">mdi-check-circle-outline</v-icon>
        <span class="text-body-2">{{ $t("captcha.verified") }}</span>
        <v-btn variant="text" size="small" color="primary" :disabled="disabled" @click="resetExternal">
          {{ $t("captcha.verify_button") }}
        </v-btn>
      </div>
      <div v-else class="captcha-external">
        <v-btn
          variant="outlined"
          :loading="externalLoading"
          :disabled="disabled || loading"
          @click="triggerExternal"
        >
          {{ externalLoading ? $t("captcha.verifying") : $t("captcha.verify_button") }}
        </v-btn>
      </div>
      <div v-if="error" class="text-error text-caption mt-1">{{ error }}</div>
    </template>
  </div>
</template>

<script>
import {
  fetchCaptchaChallenge,
  getSecurityTheme,
  loadScriptOnce,
} from "~/utils/security";

const TENCENT_SDK_URL = "https://turing.captcha.qcloud.com/TCaptcha.js";
const GEETEST_DEFAULT_SDK_URL = "https://static.geetest.com/v4/gt4.js";

export default {
  props: {
    scene: {
      type: String,
      required: true,
    },
    variant: {
      type: String,
      default: "outlined",
    },
    error: {
      type: String,
      default: "",
    },
    disabled: {
      type: Boolean,
      default: false,
    },
    captchaData: {
      type: Object,
      default: () => ({}),
    },
    captchaConfig: {
      type: Object,
      default: null,
    },
  },
  emits: ["update:captchaData"],
  data: () => ({
    loading: false,
    loadError: "",
    serverDisabled: false,
    provider: "",
    builtinId: "",
    builtinImage: "",
    code: "",
    externalConfig: {},
    externalVerified: false,
    externalLoading: false,
    externalData: {},
    geetestInstance: null,
    geetestPromise: null,
    observer: null,
  }),
  computed: {
    captchaConf() {
      if (this.captchaConfig) return this.captchaConfig;
      const sys = this.$store && this.$store.state && this.$store.state.sys;
      return (sys && sys.security && sys.security.captcha) || null;
    },
    enabled() {
      const conf = this.captchaConf;
      if (!conf || !conf.enabled) return false;
      return !this.serverDisabled;
    },
    configuredProvider() {
      return (this.captchaConf && this.captchaConf.provider) || "builtin";
    },
  },
  watch: {
    enabled(value) {
      if (value) {
        void this.loadChallenge();
      } else {
        this.resetState();
        this.$emit("update:captchaData", {});
      }
    },
    scene() {
      if (this.enabled) {
        void this.loadChallenge();
      }
    },
  },
  mounted() {
    if (this.enabled) {
      void this.loadChallenge();
    }
    if (typeof MutationObserver !== "undefined") {
      this.observer = new MutationObserver(() => {
        if (
          this.enabled &&
          this.provider === "builtin" &&
          !this.loading &&
          !this.loadError
        ) {
          void this.loadChallenge();
        }
      });
      this.observer.observe(document.documentElement, {
        attributes: true,
        attributeFilter: ["data-appearance-dark", "class"],
      });
    }
  },
  beforeUnmount() {
    if (this.observer) {
      this.observer.disconnect();
      this.observer = null;
    }
  },
  methods: {
    resetState() {
      this.provider = "";
      this.builtinId = "";
      this.builtinImage = "";
      this.code = "";
      this.externalConfig = {};
      this.externalVerified = false;
      this.externalLoading = false;
      this.externalData = {};
      this.loadError = "";
      this.geetestInstance = null;
      this.geetestPromise = null;
    },
    language() {
      const i18n = this.$i18n;
      const locale =
        (i18n &&
          (i18n.locale ||
            (i18n.global && i18n.global.locale && i18n.global.locale.value) ||
            (i18n.global && i18n.global.locale))) ||
        "";
      return String(locale || "").toLowerCase();
    },
    emitData() {
      if (!this.enabled) {
        this.$emit("update:captchaData", {});
        return;
      }
      const provider = this.provider || this.configuredProvider;
      if (provider === "builtin") {
        this.$emit("update:captchaData", {
          captcha_provider: "builtin",
          captcha_id: this.builtinId,
          captcha_code: this.code,
        });
        return;
      }
      if (provider === "tencent") {
        this.$emit("update:captchaData", {
          captcha_provider: "tencent",
          captcha_ticket: this.externalData.ticket || "",
          captcha_randstr: this.externalData.randstr || "",
        });
        return;
      }
      if (provider === "geetest") {
        this.$emit("update:captchaData", {
          captcha_provider: "geetest",
          captcha_lot_number: this.externalData.lot_number || "",
          captcha_output: this.externalData.captcha_output || "",
          captcha_pass_token: this.externalData.pass_token || "",
          captcha_gen_time: this.externalData.gen_time || "",
        });
      }
    },
    async loadChallenge() {
      if (!this.enabled) return;
      if (this.provider === "builtin") {
        this.code = "";
      }
      this.loading = true;
      this.loadError = "";
      this.externalVerified = false;
      this.externalData = {};
      try {
        const data = await fetchCaptchaChallenge(
          this.scene,
          getSecurityTheme(),
          this.language(),
        );
        if (data.err === "captcha.disabled") {
          this.serverDisabled = true;
          return;
        }
        if (data.err !== "ok") {
          this.loadError = data.msg || this.$t("captcha.load_failed");
          this.provider = this.configuredProvider;
          this.emitData();
          return;
        }
        this.provider = data.provider || "builtin";
        if (this.provider === "builtin") {
          this.builtinId = data.id || "";
          this.builtinImage = data.image || "";
          this.externalConfig = {};
        } else {
          this.builtinId = "";
          this.builtinImage = "";
          this.externalConfig = data.config || {};
          await this.initExternalSdk();
        }
        this.emitData();
      } catch (error) {
        this.loadError = this.$t("captcha.load_failed");
        this.provider = this.configuredProvider;
        this.emitData();
      } finally {
        this.loading = false;
      }
    },
    async initExternalSdk() {
      if (this.provider === "tencent") {
        await loadScriptOnce(TENCENT_SDK_URL);
        if (typeof window === "undefined" || !window.TencentCaptcha) {
          throw new Error("tencent sdk missing");
        }
        return;
      }
      if (this.provider === "geetest") {
        const sdkUrl = this.externalConfig.sdkUrl || GEETEST_DEFAULT_SDK_URL;
        await loadScriptOnce(sdkUrl);
        if (typeof window === "undefined" || !window.initGeetest4) {
          throw new Error("geetest sdk missing");
        }
        this.geetestInstance = null;
        this.geetestPromise = null;
      }
    },
    initGeetest() {
      if (this.geetestInstance) {
        return Promise.resolve(this.geetestInstance);
      }
      if (this.geetestPromise) {
        return this.geetestPromise;
      }
      const captchaId = this.externalConfig.captchaId || "";
      if (!captchaId || typeof window === "undefined" || !window.initGeetest4) {
        return Promise.reject(new Error("geetest not ready"));
      }
      const language = this.language().startsWith("zh") ? "zho" : "eng";
      this.geetestPromise = new Promise((resolve, reject) => {
        try {
          window.initGeetest4(
            { captchaId, product: "popup", language },
            (captcha) => {
              if (!captcha) {
                reject(new Error("geetest init failed"));
                return;
              }
              captcha.onSuccess(() => {
                const result = captcha.getValidate() || {};
                this.externalLoading = false;
                this.externalData = {
                  lot_number: result.lot_number || "",
                  captcha_output: result.captcha_output || "",
                  pass_token: result.pass_token || "",
                  gen_time: result.gen_time || "",
                };
                this.externalVerified = true;
                this.emitData();
              });
              captcha.onError(() => {
                this.externalLoading = false;
                this.externalVerified = false;
                this.externalData = {};
                this.emitData();
              });
              if (typeof captcha.onClose === "function") {
                captcha.onClose(() => {
                  this.externalLoading = false;
                });
              }
              this.geetestInstance = captcha;
              resolve(captcha);
            },
          );
        } catch (error) {
          reject(error);
        }
      }).catch((error) => {
        this.geetestPromise = null;
        throw error;
      });
      return this.geetestPromise;
    },
    triggerExternal() {
      if (this.disabled) return;
      this.externalLoading = true;
      if (this.provider === "tencent") {
        try {
          const appId = this.externalConfig.appId || "";
          const instance = new window.TencentCaptcha(appId, (res) => {
            this.externalLoading = false;
            if (res && res.ret === 0) {
              this.externalData = {
                ticket: res.ticket || "",
                randstr: res.randstr || "",
              };
              this.externalVerified = true;
              this.emitData();
            } else {
              this.externalVerified = false;
              this.externalData = {};
              this.emitData();
            }
          });
          instance.show();
        } catch (error) {
          this.externalLoading = false;
          this.loadError = this.$t("captcha.load_failed");
        }
        return;
      }
      if (this.provider === "geetest") {
        this.initGeetest()
          .then((captcha) => {
            if (captcha && typeof captcha.showCaptcha === "function") {
              captcha.showCaptcha();
            } else {
              this.externalLoading = false;
            }
          })
          .catch(() => {
            this.externalLoading = false;
            this.loadError = this.$t("captcha.load_failed");
          });
      }
    },
    resetExternal() {
      this.externalVerified = false;
      this.externalData = {};
      this.emitData();
    },
    onCodeInput(value) {
      this.code = String(value || "")
        .toUpperCase()
        .replace(/[^0-9A-Z]/g, "")
        .slice(0, 4);
      this.emitData();
    },
    focus() {
      this.$nextTick(() => {
        const field = this.$refs.codeInput;
        if (field && typeof field.focus === "function") {
          field.focus();
        }
      });
    },
    refresh() {
      if (!this.enabled) return;
      if (this.provider === "tencent" || this.provider === "geetest") {
        this.externalVerified = false;
        this.externalData = {};
        this.emitData();
        void this.loadChallenge();
        return;
      }
      void this.loadChallenge().then(() => this.focus());
    },
    reset() {
      if (!this.enabled) return;
      if (this.provider === "tencent" || this.provider === "geetest") {
        this.externalVerified = false;
        this.externalData = {};
        this.emitData();
        void this.loadChallenge();
        return;
      }
      void this.loadChallenge().then(() => this.focus());
    },
  },
};
</script>

<style scoped>
.captcha-field {
  width: 100%;
}
.captcha-row {
  display: flex;
  align-items: center;
  gap: 8px;
}
.captcha-input {
  flex: 1 1 auto;
  min-width: 0;
}
.captcha-image-btn {
  flex: 0 0 auto;
  width: 128px;
  height: 48px;
  padding: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  cursor: pointer;
  background: var(--at-bg-subtle);
  border: 1px solid var(--at-border);
  border-radius: var(--at-radius-control, 8px);
  transition: border-color 0.15s ease;
}
.captcha-image-btn:hover {
  border-color: var(--at-border-strong);
}
.captcha-image-btn:focus-visible {
  outline: 2px solid var(--at-color-primary);
  outline-offset: 2px;
}
.captcha-image-btn:disabled {
  cursor: default;
  opacity: 0.7;
}
.captcha-image-btn img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
}
.captcha-image-failed {
  display: inline-flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  color: var(--at-text-secondary);
}
.captcha-external {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.captcha-verified {
  color: var(--at-text-primary);
}
@media (max-width: 600px) {
  .captcha-image-btn {
    width: 112px;
    height: 42px;
  }
}
</style>
