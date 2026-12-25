<template>
  <v-row justify="center" align="center" class="logout-page">
    <v-col cols="12" sm="8" md="4">
      <v-card class="auth-card">
        <v-toolbar
          color="blue-grey"
          class="logout-toolbar"
          height="42"
          theme="dark"
        >
          <v-toolbar-title></v-toolbar-title>
        </v-toolbar>
        <v-card-text>
          <div class="text-center text-h4 text-primary logout-message">
            <p>{{ $t("logout.message") }}</p>
          </div>
        </v-card-text>
        <v-card-actions>
          <v-spacer></v-spacer>
          <v-btn class="mb-4" rounded color="primary" href="/">{{
            $t("logout.homeButton")
          }}</v-btn>
          <v-spacer></v-spacer>
        </v-card-actions>
      </v-card>
    </v-col>
  </v-row>
</template>

<script>
import { useHead } from "#app";
export default {
  created() {
    useHead(() => {
      return {
        title: this.$t("logout.pageTitle"),
      };
    });
    this.$store.commit("navbar", false);
    if (process.client) {
      document.body.classList.add("login-page");
    }
    this.logout();
  },
  beforeUnmount() {
    if (process.client) {
      document.body.classList.remove("login-page");
    }
  },
  computed: {
    msg() {
      return this.$t("logout.message"); // Dynamically compute msg using $t
    },
  },
  methods: {
    logout: function () {
      // 成功失败都清本地状态：网络错误/5xx 时 $backend 会 reject，
      // 只写在 .then 里会让"已退出"的画面和"还登录着"的缓存打架。
      const clear = () => {
        // 清掉守卫缓存的会话快照与 store 里的登录态，否则「必须登录」模式下
        // 点回首页时守卫仍以为已登录，白跑一次请求才被后端弹回 /login。
        if (this.$resetSession) {
          this.$resetSession();
        }
        this.$store.commit("clear_user");
      };
      this.$backend("/user/sign_out").then(clear, clear);
    },
  },
};
</script>

<style>
.logout-page {
  min-height: calc(100vh - 24px);
}
.logout-page .logout-message.text-h4 {
  font-weight: 400 !important;
}
.logout-page .v-card-text {
  padding-top: 32px;
  padding-bottom: 16px;
}
.logout-page .logout-message p {
  margin: 0;
}
.v-application .v-toolbar.logout-toolbar,
.v-application .v-toolbar.logout-toolbar > .v-toolbar__content {
  border-bottom-left-radius: 0px !important;
  border-bottom-right-radius: 0px !important;
  overflow: hidden;
}
</style>
