<template>
  <v-row justify="center" class="security-verify-wrap">
    <v-col cols="12" sm="8" md="5">
      <v-card class="security-verify-card">
        <v-toolbar color="primary" theme="dark">
          <v-toolbar-title>{{ $t("security.verify_title") }}</v-toolbar-title>
        </v-toolbar>
        <v-card-text>
          <p class="text-body-2 mb-4">{{ $t("security.verify_desc") }}</p>
          <v-alert
            v-if="!captchaEnabled"
            type="warning"
            variant="tonal"
            class="mb-4"
          >
            {{ $t("security.verify_captcha_disabled") }}
          </v-alert>
          <v-alert v-if="errorMsg" type="error" class="mb-4">
            {{ errorMsg }}
          </v-alert>
          <captcha-field
            v-if="captchaEnabled"
            ref="captcha"
            v-model:captcha-data="captchaData"
            scene="security"
            variant="outlined"
            :error="captchaError"
            :disabled="submitting"
          >
          </captcha-field>
          <div class="text-center mt-4">
            <v-btn
              color="primary"
              rounded
              :loading="submitting"
              :disabled="submitting || !captchaEnabled"
              @click="verify"
            >
              {{ $t("security.verify_submit") }}
            </v-btn>
          </div>
        </v-card-text>
      </v-card>
    </v-col>
  </v-row>
</template>

<script>
import { useHead } from "#app";
import { decodeNextB64, safeNext } from "~/utils/security";

export default {
  data: () => ({
    captchaData: {},
    captchaError: "",
    errorMsg: "",
    submitting: false,
  }),
  computed: {
    captchaEnabled() {
      const sys = this.$store && this.$store.state && this.$store.state.sys;
      return !!(sys && sys.security && sys.security.captcha && sys.security.captcha.enabled);
    },
  },
  created() {
    useHead(() => ({
      title: this.$t("security.verify_title"),
    }));
    this.$store.commit("navbar", false);
  },
  methods: {
    fallbackNext() {
      return decodeNextB64(this.$route.query.next_b64) || "/";
    },
    verify() {
      if (this.submitting) return;
      this.errorMsg = "";
      this.captchaError = "";
      const data = new URLSearchParams();
      data.append("next_b64", String(this.$route.query.next_b64 || ""));
      Object.entries(this.captchaData || {}).forEach(([key, value]) => {
        data.append(key, value == null ? "" : String(value));
      });
      this.submitting = true;
      this.$backend("/security/verify", {
        method: "POST",
        body: data,
      }).then(
        (rsp) => {
          this.submitting = false;
          if (rsp.err === "ok") {
            window.location.assign(safeNext(rsp.next, this.fallbackNext()));
            return;
          }
          if (typeof rsp.err === "string" && rsp.err.startsWith("captcha.")) {
            this.captchaError = rsp.msg || this.$t("captcha.invalid");
            if (this.$refs.captcha) this.$refs.captcha.reset();
            return;
          }
          this.errorMsg = rsp.msg || this.$t("captcha.unavailable");
        },
        () => {
          this.submitting = false;
          this.errorMsg = this.$t("captcha.unavailable");
        },
      );
    },
  },
};
</script>

<style scoped>
.security-verify-wrap {
  margin-top: 6%;
}
.security-verify-card {
  max-width: 480px;
  width: calc(100% - 32px);
  margin: 0 auto;
  box-shadow: var(--at-shadow-dialog) !important;
}
</style>
