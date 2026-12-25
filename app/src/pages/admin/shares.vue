<template>
  <v-card>
    <v-card-title>{{ $t("share.manage.title") }}</v-card-title>

    <v-data-table-server
      :headers="headers"
      :items="items"
      :loading="loading"
      :items-length="total"
      v-model:options="tableOptions"
      :items-per-page-options="[10, 50, 100]"
      item-value="id"
    >
      <template v-slot:item.title="{ item }">
        <div class="d-flex align-center py-1">
          <v-img
            :src="item.thumb"
            :aspect-ratio="11 / 15"
            max-width="36"
            class="flex-grow-0 mr-3 share-thumb"
            cover
          ></v-img>
          <nuxt-link :to="`/book/${item.book_id}`">{{
            item.title || `#${item.book_id}`
          }}</nuxt-link>
        </div>
      </template>

      <template v-slot:item.permissions="{ item }">
        <v-chip
          v-if="item.allow_read"
          size="x-small"
          color="primary"
          class="mr-1 text-white"
          >{{ $t("share.manage.read") }}</v-chip
        >
        <v-chip
          v-if="item.allow_download"
          size="x-small"
          color="teal"
          class="text-white"
          >{{ $t("share.manage.download") }}</v-chip
        >
      </template>

      <template v-slot:item.expire_time="{ item }">
        {{
          item.expire_time
            ? formatTime(item.expire_time)
            : $t("share.expireForever")
        }}
      </template>

      <template v-slot:item.view_count="{ item }">
        {{ item.view_count }} / {{ item.max_views > 0 ? item.max_views : "∞" }}
      </template>

      <template v-slot:item.state="{ item }">
        <v-chip
          size="small"
          :color="stateColor(item.state)"
          class="text-white"
          >{{ $t("share.state." + item.state) }}</v-chip
        >
      </template>

      <template v-slot:item.update_time="{ item }">
        {{ formatTime(item.update_time) }}
      </template>

      <template v-slot:item.actions="{ item }">
        <v-btn
          icon
          size="small"
          :title="$t('share.copyLink')"
          @click="copyLink(item)"
          variant="text"
        >
          <v-icon size="small">mdi-content-copy</v-icon>
        </v-btn>
        <v-btn
          v-if="item.status === 1"
          icon
          size="small"
          :title="$t('share.cancelShare')"
          @click="askCancel(item)"
          variant="text"
        >
          <v-icon size="small">mdi-link-off</v-icon>
        </v-btn>
        <v-btn
          icon
          size="small"
          :title="$t('common.delete')"
          @click="askDelete(item)"
          variant="text"
        >
          <v-icon size="small">mdi-delete-outline</v-icon>
        </v-btn>
      </template>
    </v-data-table-server>

    <AppDialog
      v-model="cancelDialog"
      type="confirm"
      :title="$t('share.cancelShare')"
      color="deep-orange"
      confirm-dark
      max-width="420"
      :confirm-text="$t('share.cancelShare')"
      :confirm-loading="acting"
      @confirm="doAction('cancel')"
    >
      {{ $t("share.cancelConfirm") }}
    </AppDialog>

    <AppDialog
      v-model="deleteDialog"
      type="confirm"
      :title="$t('share.manage.deleteTitle')"
      color="deep-orange"
      confirm-dark
      max-width="420"
      :confirm-text="$t('common.delete')"
      :confirm-loading="acting"
      @confirm="doAction('delete')"
    >
      {{ $t("share.manage.deleteConfirm") }}
    </AppDialog>
  </v-card>
</template>

<script>
import { useHead } from "#app";
import { siteBaseUrl } from "~/utils/siteUrl";
import { copyText } from "~/utils/clipboard";

export default {
  created() {
    useHead(() => {
      return { title: this.$t("share.manage.title") };
    });
  },
  data() {
    return {
      items: [],
      total: 0,
      loading: false,
      acting: false,
      tableOptions: { page: 1, itemsPerPage: 10 },
      current: null,
      cancelDialog: false,
      deleteDialog: false,
    };
  },
  computed: {
    headers() {
      return [
        {
          title: this.$t("share.manage.colBook"),
          key: "title",
          sortable: false,
        },
        {
          title: this.$t("share.manage.colPermissions"),
          key: "permissions",
          sortable: true,
        },
        {
          title: this.$t("share.manage.colExpire"),
          key: "expire_time",
          sortable: true,
        },
        {
          title: this.$t("share.manage.colViews"),
          key: "view_count",
          sortable: false,
        },
        {
          title: this.$t("share.manage.colState"),
          key: "state",
          sortable: true,
        },
        {
          title: this.$t("share.manage.colUpdated"),
          key: "update_time",
          sortable: true,
        },
        {
          title: this.$t("share.manage.colActions"),
          key: "actions",
          sortable: false,
        },
      ];
    },
  },
  watch: {
    tableOptions: {
      handler() {
        this.fetchItems();
      },
      deep: true,
    },
  },
  mounted() {
    this.fetchItems();
  },
  methods: {
    formatTime(value) {
      return value ? new Date(value).toLocaleString() : "";
    },
    stateColor(state) {
      if (state === "active") return "success";
      if (state === "cancelled") return "grey";
      return "orange-darken-4";
    },
    fetchItems() {
      this.loading = true;
      const size = this.tableOptions.itemsPerPage || 10;
      const start = ((this.tableOptions.page || 1) - 1) * size;
      const sortBy = this.tableOptions.sortBy;
      const sortItem = Array.isArray(sortBy) ? sortBy[0] : sortBy;
      const sort = typeof sortItem === "string" ? sortItem : sortItem?.key;
      const desc =
        sortItem && typeof sortItem === "object"
          ? sortItem.order === "desc"
          : this.tableOptions.sortDesc;
      const params = new URLSearchParams({
        start: String(start),
        limit: String(size),
      });
      if (sort) params.append("sort", sort);
      if (desc !== undefined && desc !== null)
        params.append("desc", desc ? "true" : "false");
      this.$backend(`/admin/shares?${params.toString()}`)
        .then((rsp) => {
          if (rsp.err !== "ok") {
            this.$alert("error", rsp.msg);
            return;
          }
          this.items = rsp.shares || [];
          this.total = rsp.total || 0;
        })
        .finally(() => {
          this.loading = false;
        });
    },
    async copyLink(item) {
      // 走统一实现：http 部署下 navigator.clipboard 不可用，util 里会退到 execCommand
      const ok = await copyText(siteBaseUrl(this.$store) + item.path);
      if (ok) {
        this.$alert("success", this.$t("share.copied"));
      } else {
        // 列表里没有可见的链接文本，不能用「请手动选中链接复制」那句，只能让人重试
        this.$alert("error", this.$t("message.operationFailed"));
      }
    },
    askCancel(item) {
      this.current = item;
      this.cancelDialog = true;
    },
    askDelete(item) {
      this.current = item;
      this.deleteDialog = true;
    },
    async doAction(action) {
      if (this.acting || !this.current) return;
      this.acting = true;
      try {
        const rsp = await this.$backend(
          `/admin/share/${this.current.id}/${action}`,
          { method: "POST" },
        );
        if (rsp.err === "ok") {
          this.cancelDialog = false;
          this.deleteDialog = false;
          this.$alert(
            "success",
            rsp.msg || this.$t("message.operationSuccess"),
          );
          this.fetchItems();
        } else {
          this.$alert("error", rsp.msg || this.$t("message.operationFailed"));
        }
      } catch (e) {
        this.$alert("error", this.$t("message.networkError"));
      } finally {
        this.acting = false;
      }
    },
  },
};
</script>

<style scoped>
.share-thumb {
  border-radius: var(--at-radius-xs);
}
</style>
