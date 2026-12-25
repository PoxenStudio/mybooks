<template>
  <v-container fluid class="pa-3">
    <v-row align="center" class="mb-2">
      <v-col>
        <span class="text-h6">{{ $t("syslog.title") }}</span>
        <span class="ml-2 text-caption text-medium-emphasis">{{
          $t("syslog.subtitle")
        }}</span>
      </v-col>
      <v-col cols="auto">
        <v-btn
          size="small"
          color="primary"
          class="mr-2"
          :loading="loading"
          @click="fetchLog"
        >
          <v-icon size="small" start>mdi-refresh</v-icon
          >{{ $t("syslog.refresh") }}
        </v-btn>
        <v-btn
          size="small"
          color="primary"
          :href="this.logLink"
          target="_blank"
          :disabled="this.logLink == null"
        >
          <v-icon size="small" start>mdi-download</v-icon
          >{{ $t("syslog.download") }}
        </v-btn>
      </v-col>
    </v-row>

    <v-alert v-if="error" type="error" density="compact" class="mb-2">{{
      error
    }}</v-alert>

    <v-sheet border rounded class="log-container pa-3" :style="containerStyle">
      <pre class="log-content" :style="contentStyle" ref="logBox">{{
        logText
      }}</pre>
    </v-sheet>

    <v-row align="center" class="mb-2">
      <v-col> </v-col>
      <v-col cols="auto">
        <v-btn
          size="small"
          color="primary"
          class="mr-2"
          :loading="loading"
          @click="fetchLog"
        >
          <v-icon size="small" start>mdi-refresh</v-icon
          >{{ $t("syslog.refresh") }}
        </v-btn>
        <v-btn
          size="small"
          color="primary"
          :href="this.logLink"
          target="_blank"
          :disabled="this.logLink == null"
        >
          <v-icon size="small" start>mdi-download</v-icon
          >{{ $t("syslog.download") }}
        </v-btn>
      </v-col>
    </v-row>
  </v-container>
</template>

<script>
import { useHead } from "#app";
export default {
  data: () => ({
    lines: [],
    loading: false,
    error: null,
    logLink: null,
  }),
  computed: {
    logText() {
      return this.lines.length
        ? this.lines.join("\n")
        : this.$t("syslog.empty");
    },
    containerStyle() {
      return {
        background: "var(--at-bg-subtle)",
      };
    },
    contentStyle() {
      return {
        color: "var(--at-text-body)",
      };
    },
  },
  created() {
    useHead(() => {
      return { title: this.$t("syslog.pageTitle") };
    });
    this.$store.commit("navbar", true);
    this.fetchLog();
  },
  methods: {
    async fetchLog() {
      this.loading = true;
      this.error = null;
      try {
        const data = await this.$backend("/admin/syslog");
        if (data.err === "ok") {
          this.lines = data.lines || [];
        } else {
          this.error = data.msg || this.$t("syslog.fetchFailed");
        }
      } catch (e) {
        this.error = String(e);
      } finally {
        this.loading = false;
        this.$nextTick(() => {
          const box = this.$refs.logBox;
          if (box) box.parentElement.scrollTop = box.parentElement.scrollHeight;
        });
      }
    },
  },
};
</script>

<style scoped>
.log-container {
  max-height: 78vh;
  overflow-y: auto;
}
.log-content {
  font-family: "Consolas", "Menlo", "Monaco", "Courier New", monospace;
  font-size: 12px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-all;
  margin: 0;
}
</style>
