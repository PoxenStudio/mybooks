<template>
  <div>
    <div class="d-flex align-center flex-wrap">
      <v-icon class="mr-2" color="primary">mdi-account-key</v-icon>
      <span class="text-body-1">{{ $t("settings.baidu_pan_auth") }}</span>
      <v-chip
        v-if="auth.authorized"
        size="small"
        color="success"
        class="ml-2 text-black"
        >{{ $t("settings.baidu_pan_authorized") }}</v-chip
      >
      <v-chip v-else size="small" class="ml-2">{{
        $t("settings.baidu_pan_unauthorized")
      }}</v-chip>
    </div>
    <div
      v-if="auth.authorized"
      class="text-caption text-medium-emphasis ml-8 mt-1"
    >
      {{ $t("settings.baidu_pan_account") }}{{ auth.account || "-" }}
      <span v-if="expiresText !== '-'" class="ml-3"
        >{{ $t("settings.baidu_pan_expires") }}{{ expiresText }}</span
      >
    </div>
    <div class="mt-2 ml-1">
      <v-btn color="primary" :loading="loading" @click="authorize">
        <v-icon start size="small">mdi-open-in-new</v-icon
        >{{
          auth.authorized
            ? $t("settings.baidu_pan_reauth")
            : $t("settings.baidu_pan_authorize")
        }}
      </v-btn>
      <v-btn
        v-if="auth.authorized"
        variant="text"
        color="error"
        class="ml-2"
        @click="revokeDialog = true"
        >{{ $t("settings.baidu_pan_revoke") }}</v-btn
      >
    </div>
    <div class="d-flex align-center mt-3">
      <v-text-field
        v-model="bindCode"
        :label="$t('settings.baidu_pan_bind_code')"
        density="compact"
        variant="outlined"
        hide-details
        class="mr-2"
      ></v-text-field>
      <v-btn
        color="primary"
        :loading="loading"
        :disabled="!bindCode"
        @click="exchange"
        >{{ $t("settings.baidu_pan_bind") }}</v-btn
      >
    </div>
    <div class="text-caption text-medium-emphasis ml-1 mt-1">
      {{ $t("settings.baidu_pan_auth_hint") }}
    </div>
    <div class="text-caption text-medium-emphasis ml-1 mt-1">
      {{ $t("settings.baidu_pan_revoke_hint") }}
    </div>
    <AppDialog
      v-model="revokeDialog"
      :persistent="false"
      type="confirm"
      :title="$t('settings.baidu_pan_revoke')"
      color="deep-orange"
      confirm-dark
      max-width="400"
      :confirm-text="$t('settings.baidu_pan_revoke')"
      :confirm-loading="loading"
      @confirm="revoke"
    >
      {{ $t("settings.baidu_pan_revoke_confirm") }}
    </AppDialog>
  </div>
</template>

<script>
export default {
  name: "BaiduPanAuth",
  props: {
    settings: { type: Object, default: () => ({}) },
  },
  data() {
    return {
      auth: {
        authorized: false,
        account: "",
        token_expires_at: 0,
        token_expires_text: "",
      },
      loading: false,
      bindCode: "",
      revokeDialog: false,
    };
  },
  computed: {
    expiresText() {
      if (this.auth.token_expires_text) {
        return this.auth.token_expires_text;
      }
      const ts = Number(this.auth.token_expires_at || 0);
      if (!ts) {
        return "-";
      }
      return new Date(ts < 100000000000 ? ts * 1000 : ts).toLocaleString();
    },
  },
  created() {
    this.load();
  },
  methods: {
    ensureBookbarn() {
      const s = this.settings || {};
      if (s.ENABLE_BOOKBARN && String(s.BOOKBARN_TOKEN || "").trim()) {
        return true;
      }
      this.$alert("warning", this.$t("settings.baidu_pan_need_bookbarn"));
      return false;
    },
    load() {
      return this.$backend("/admin/baidu_pan/status")
        .then((rsp) => {
          if (rsp.err === "ok" && rsp.data) {
            this.auth = {
              authorized: !!rsp.data.authorized,
              account: rsp.data.account || "",
              token_expires_at: rsp.data.token_expires_at || 0,
              token_expires_text: rsp.data.token_expires_text || "",
            };
          }
          return this.auth;
        })
        .catch(() => this.auth);
    },
    authorize() {
      if (this.loading || !this.ensureBookbarn()) {
        return;
      }
      this.loading = true;
      this.$backend("/admin/baidu_pan/authorize/start", { method: "POST" })
        .then((rsp) => {
          if (rsp.err !== "ok" || !rsp.data || !rsp.data.authorize_url) {
            this.$alert(
              "error",
              rsp.msg || this.$t("settings.baidu_pan_auth_failed"),
            );
            return;
          }
          window.open(rsp.data.authorize_url, "_blank", "noopener");
          this.$alert("info", this.$t("settings.baidu_pan_auth_open_tip"));
        })
        .catch(() => {
          this.$alert("error", this.$t("settings.baidu_pan_auth_failed"));
        })
        .finally(() => {
          this.loading = false;
        });
    },
    exchange() {
      const code = (this.bindCode || "").trim();
      if (!code || this.loading || !this.ensureBookbarn()) {
        return;
      }
      this.loading = true;
      this.$backend("/admin/baidu_pan/authorize/exchange", {
        method: "POST",
        body: JSON.stringify({ bind_code: code }),
      })
        .then((rsp) => {
          if (rsp.err !== "ok") {
            this.$alert(
              "error",
              rsp.msg || this.$t("settings.baidu_pan_bind_failed"),
            );
            return;
          }
          this.bindCode = "";
          this.load();
          this.$alert("success", this.$t("settings.baidu_pan_bind_success"));
        })
        .catch(() => {
          this.$alert("error", this.$t("settings.baidu_pan_bind_failed"));
        })
        .finally(() => {
          this.loading = false;
        });
    },
    revoke() {
      if (this.loading) {
        return;
      }
      this.loading = true;
      this.$backend("/admin/baidu_pan/authorize/revoke", { method: "POST" })
        .then((rsp) => {
          if (rsp.err !== "ok") {
            this.$alert(
              "error",
              rsp.msg || this.$t("settings.baidu_pan_revoke_failed"),
            );
            return;
          }
          this.revokeDialog = false;
          this.load();
          this.$alert(
            "success",
            rsp.msg || this.$t("settings.baidu_pan_revoke_done"),
          );
        })
        .catch(() => {
          this.$alert("error", this.$t("settings.baidu_pan_revoke_failed"));
        })
        .finally(() => {
          this.loading = false;
        });
    },
  },
};
</script>
