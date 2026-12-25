<template>
  <AppDialog
    v-model="dialog_download"
    type="action"
    :title="$t('book.downloadBook')"
    icon="mdi-download"
    width="300"
    :dismiss-label="$t('common.close')"
    hide-footer-button
  >
    <v-list v-if="book.files.length > 0">
      <v-list-item
        :key="'file-' + file.format"
        v-for="file in book.files"
        @click="openDownloadLink(file.href)"
      >
        <template #prepend>
          <v-avatar color="primary">
            <v-icon color="white">mdi-download</v-icon>
          </v-avatar>
        </template>
        <v-list-item-title>{{ file.format }}</v-list-item-title>
        <v-list-item-subtitle v-if="file.size >= 1048576"
          >{{ parseInt(file.size / 1048576) }}MB
        </v-list-item-subtitle>
        <v-list-item-subtitle v-else
          >{{ parseInt(file.size / 1024) }}KB
        </v-list-item-subtitle>
      </v-list-item>
      <p
        v-if="noReadableFormat"
        class="text-caption text-medium-emphasis mb-0 mt-2 px-4"
      >
        {{ $t("book.noReadableFormat") }}
      </p>
    </v-list>
    <p v-else><br />{{ $t("book.noDownloadableFiles") }}</p>
  </AppDialog>
</template>

<script>
export default {
  props: {
    book: {
      type: Object,
      required: true,
    },
    hasReadableFormat: {
      type: Boolean,
      default: true,
    },
  },
  data() {
    return {
      dialog_download: false,
    };
  },
  computed: {
    hasDownloadableFiles: function () {
      if (!this.book || !this.book.files) return false;
      return this.book.files.length > 0;
    },
    noReadableFormat: function () {
      return this.hasDownloadableFiles && !this.hasReadableFormat;
    },
  },
  methods: {
    download() {
      if (this.book.files && this.book.files.length === 1) {
        this.openDownloadLink(this.book.files[0].href);
      } else {
        this.dialog_download = true;
      }
    },
    async freshDownloadUrl(url) {
      const target = new URL(url, window.location.href);
      const match = target.pathname.match(/\/api\/book\/(\d+)\.([^/]+)$/);
      if (!match || !target.searchParams.has("dl")) return url;
      try {
        const rsp = await this.$backend(
          `/book/${match[1]}/download_sign?fmt=${encodeURIComponent(match[2])}`,
        );
        if (rsp.err === "ok" && rsp.sign) {
          target.searchParams.set("dl", rsp.sign);
          return target.toString();
        }
      } catch (e) {
        console.error("Failed to refresh download sign:", e);
      }
      return url;
    },
    async openDownloadLink(url) {
      const allow = this.$store.state.sys.allow || {};
      if (allow.download_quota || allow.guest_download_quota) {
        const downloadUrl = new URL(url, window.location.href);
        const match = downloadUrl.pathname.match(
          /\/api\/book\/(\d+)\.([^/]+)$/,
        );
        const query = match ? `?book_id=${match[1]}` : "";
        try {
          const rsp = await this.$backend("/book/download_quota" + query);
          if (rsp.err !== "ok" || !rsp.allowed) {
            this.$alert(
              "error",
              rsp.msg || this.$t("book.downloadQuotaExceeded"),
            );
            return;
          }
        } catch (e) {
          console.error("Failed to query download quota:", e);
          this.$alert("error", this.$t("book.downloadQuotaCheckFailed"));
          return;
        }
      }
      const target = await this.freshDownloadUrl(url);
      const link = document.createElement("a");
      link.href = target;
      link.rel = "noopener";
      link.click();
      this.dialog_download = false;
    },
  },
};
</script>
