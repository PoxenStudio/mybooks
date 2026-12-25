<template>
  <v-card>
    <v-card-title>
      {{ $t("emailImport.title") }}
      <v-spacer></v-spacer>
      <v-btn
        size="small"
        variant="text"
        class="mr-2"
        :loading="checking"
        :disabled="!statusInfo.enabled || checking"
        @click="checkNow"
      >
        <v-icon start>mdi-email-search</v-icon>{{ $t("emailImport.checkNow") }}
      </v-btn>
      <v-btn size="small" variant="text" :loading="loading" @click="fetchAll">
        <v-icon start>mdi-refresh</v-icon>{{ $t("emailImport.refresh") }}
      </v-btn>
    </v-card-title>

    <v-card-subtitle class="pb-2">
      <v-chip
        v-if="!statusInfo.enabled"
        size="small"
        class="mr-2 text-white"
        color="grey-darken-3"
      >
        {{ $t("emailImport.statusDisabled") }}
      </v-chip>
      <br />
      <span class="mr-4"
        >{{ $t("emailImport.pendingCount") }}: {{ counts.pending || 0 }}</span
      >
      <span class="mr-4"
        >{{ $t("emailImport.quarantine") }}:
        {{ formatSize(statusInfo.quarantine_bytes) }}</span
      >
      <span class="mr-4"
        >{{ $t("emailImport.lastPoll") }}: {{ lastPollText }}</span
      >
      <span v-if="statusInfo.last_error" class="text-error">
        {{ $t("emailImport.lastError") }}: {{ statusInfo.last_error }}
      </span>
      <span v-if="itemsError" class="text-error ml-4">
        {{ $t("emailImport.loadFailed") }}: {{ itemsError }}
      </span>
    </v-card-subtitle>

    <v-card-text>
      <div class="d-flex flex-wrap align-center mb-3">
        <v-select
          v-model="statusFilter"
          :items="statusOptions"
          density="compact"
          hide-details
          style="max-width: 220px"
          class="mr-2 mb-2"
          @update:model-value="onFilterChange"
          item-title="text"
        ></v-select>
        <v-spacer></v-spacer>
        <v-checkbox
          v-model="approvePrivate"
          :label="$t('emailImport.approvePrivate')"
          :disabled="actionLoading"
          density="compact"
          hide-details
          class="flex-grow-0 mr-2 mb-2"
        ></v-checkbox>
        <v-btn
          size="small"
          color="success"
          class="text-white mr-2 mb-2"
          :disabled="approvableSelected.length === 0 || actionLoading"
          @click="approveSelected"
        >
          <v-icon start>mdi-check</v-icon
          >{{ $t("emailImport.approveSelected") }}
        </v-btn>
        <v-btn
          size="small"
          color="error"
          class="text-white mb-2"
          :disabled="rejectableSelected.length === 0 || actionLoading"
          @click="rejectSelected"
        >
          <v-icon start>mdi-close</v-icon>{{ $t("emailImport.rejectSelected") }}
        </v-btn>
        <v-btn
          size="small"
          variant="outlined"
          color="error"
          class="mb-2 ml-2"
          :disabled="deletableSelected.length === 0 || actionLoading"
          @click="deleteSelected"
        >
          <v-icon start>mdi-delete</v-icon
          >{{ $t("emailImport.deleteSelected") }}
        </v-btn>
      </div>

      <v-data-table-server
        v-model="selected"
        :headers="headers"
        :items="items"
        :loading="loading"
        v-model:options="tableOptions"
        :items-length="total"
        :items-per-page-options="[20, 50, 100]"
        item-value="id"
        show-select
      >
        <template
          v-slot:item.data-table-select="{
            item,
            internalItem,
            isSelected,
            toggleSelect,
          }"
        >
          <v-checkbox-btn
            :model-value="isSelected(internalItem)"
            :disabled="!isSelectable(item.status)"
            @update:model-value="toggleSelect(internalItem)"
          ></v-checkbox-btn>
        </template>
        <template v-slot:item.attachment_name="{ item }">
          <div class="font-weight-medium">
            {{ item.attachment_name || "-" }}
          </div>
          <div class="text-caption text-medium-emphasis">
            {{ item.subject || "" }}
          </div>
        </template>
        <template v-slot:item.size="{ item }">{{
          formatSize(item.size)
        }}</template>
        <template v-slot:item.status="{ item }">
          <v-chip
            size="small"
            :color="statusColor(item.status)"
            class="text-white"
          >
            {{ statusText(item.status) }}
          </v-chip>
          <div v-if="item.reason" class="text-caption text-medium-emphasis">
            {{ reasonText(item.reason) }}
          </div>
        </template>
        <template v-slot:item.actions="{ item }">
          <v-btn
            v-if="item.status === 'pending'"
            size="small"
            variant="text"
            color="success"
            :disabled="actionLoading"
            @click="approve([item.id])"
          >
            {{ $t("emailImport.approve") }}
          </v-btn>
          <v-btn
            v-if="item.status === 'error' && item.attachment_name"
            size="small"
            variant="text"
            color="warning"
            :disabled="actionLoading"
            @click="approve([item.id])"
          >
            {{ $t("emailImport.retry") }}
          </v-btn>
          <v-btn
            v-if="canReject(item.status)"
            size="small"
            variant="text"
            color="error"
            :disabled="actionLoading"
            @click="reject([item.id])"
          >
            {{ $t("emailImport.reject") }}
          </v-btn>
          <v-btn
            v-if="item.book_id"
            size="small"
            variant="text"
            color="primary"
            @click="openBook(item.book_id)"
          >
            {{ $t("emailImport.openBook") }}
          </v-btn>
        </template>
      </v-data-table-server>
    </v-card-text>

    <AppDialog
      v-model="rejectConfirmDialog"
      type="confirm"
      :title="$t('emailImport.reject')"
      color="deep-orange"
      confirm-dark
      max-width="420"
      :confirm-text="$t('emailImport.reject')"
      :confirm-loading="rejectLoading"
      :dismiss-disabled="rejectLoading"
      @confirm="confirmReject"
      @dismiss="pendingRejectIds = []"
    >
      {{ $t("emailImport.confirmReject") }}
    </AppDialog>

    <AppDialog
      v-model="deleteConfirmDialog"
      type="confirm"
      :title="$t('emailImport.delete')"
      color="deep-orange"
      confirm-dark
      max-width="420"
      :confirm-text="$t('emailImport.delete')"
      :confirm-loading="deleteLoading"
      :dismiss-disabled="deleteLoading"
      @confirm="confirmDelete"
      @dismiss="pendingDeleteIds = []"
    >
      {{ $t("emailImport.confirmDelete") }}
    </AppDialog>
  </v-card>
</template>

<script>
import { useHead } from "#app";
export default {
  created() {
    useHead(() => {
      return { title: this.$t("emailImport.title") };
    });
  },
  data() {
    return {
      items: [],
      total: 0,
      loading: false,
      selected: [],
      statusFilter: "",
      tableOptions: { page: 1, itemsPerPage: 20 },
      statusInfo: {},
      counts: {},
      refreshTimer: null,
      itemsReqSeq: 0,
      statusReqSeq: 0,
      itemsError: "",
      rejectConfirmDialog: false,
      pendingRejectIds: [],
      deleteConfirmDialog: false,
      pendingDeleteIds: [],
      approvePrivate: false,
      approveLoading: false,
      rejectLoading: false,
      deleteLoading: false,
      checking: false,
    };
  },
  computed: {
    headers() {
      return [
        {
          title: this.$t("emailImport.colAttachment"),
          key: "attachment_name",
          sortable: false,
          width: "30%",
        },
        {
          title: this.$t("emailImport.colSender"),
          key: "sender",
          sortable: false,
          width: "18%",
        },
        {
          title: this.$t("emailImport.colFormat"),
          key: "format",
          sortable: false,
          width: "8%",
        },
        {
          title: this.$t("emailImport.colSize"),
          key: "size",
          sortable: false,
          width: "8%",
        },
        {
          title: this.$t("emailImport.colReceived"),
          key: "received_at",
          sortable: false,
          width: "14%",
        },
        {
          title: this.$t("emailImport.colStatus"),
          key: "status",
          sortable: false,
          width: "14%",
        },
        {
          title: this.$t("emailImport.colActions"),
          key: "actions",
          sortable: false,
        },
      ];
    },
    statusOptions() {
      const statuses = [
        "pending",
        "approved",
        "importing",
        "imported",
        "exist",
        "invalid",
        "rejected",
        "expired",
        "error",
      ];
      return [
        { text: this.$t("emailImport.statusAll"), value: "" },
        ...statuses.map((status) => ({
          text: this.statusText(status),
          value: status,
        })),
      ];
    },
    lastPollText() {
      if (!this.statusInfo.last_poll_at) {
        return this.$t("emailImport.never");
      }
      return new Date(this.statusInfo.last_poll_at * 1000).toLocaleString();
    },
    selectedItems() {
      const byId = new Map(this.items.map((item) => [item.id, item]));
      return this.selected.map((id) => byId.get(id)).filter(Boolean);
    },
    approvableSelected() {
      return this.selectedItems.filter(
        (item) =>
          item.status === "pending" ||
          (item.status === "error" && item.attachment_name),
      );
    },
    rejectableSelected() {
      return this.selectedItems.filter((item) => this.canReject(item.status));
    },
    deletableSelected() {
      return this.selectedItems.filter((item) => this.canDelete(item.status));
    },
    actionLoading() {
      return this.approveLoading || this.rejectLoading || this.deleteLoading;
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
    this.fetchStatus();
    this.fetchItems();
    this.refreshTimer = setInterval(() => {
      this.fetchStatus();
      this.fetchItems();
    }, 10000);
  },
  beforeUnmount() {
    if (this.refreshTimer) {
      clearInterval(this.refreshTimer);
      this.refreshTimer = null;
    }
  },
  methods: {
    fetchAll() {
      this.fetchStatus();
      this.fetchItems();
    },
    checkNow() {
      if (this.checking) {
        return;
      }
      this.checking = true;
      this.$backend("/admin/email-import/check", {
        method: "POST",
        body: JSON.stringify({}),
      })
        .then((rsp) => {
          if (rsp.err !== "ok") {
            this.$alert("error", rsp.msg || rsp.err);
            return;
          }
          this.$alert("success", rsp.msg);
          this.fetchAll();
        })
        .catch((err) => {
          this.$alert("error", this.actionErrorText(err));
        })
        .finally(() => {
          this.checking = false;
        });
    },
    fetchStatus() {
      const seq = ++this.statusReqSeq;
      this.$backend("/admin/email-import/status")
        .then((rsp) => {
          if (seq !== this.statusReqSeq) {
            return;
          }
          if (rsp.err !== "ok") {
            this.statusInfo = Object.assign({}, this.statusInfo, {
              last_error: rsp.msg || rsp.err,
            });
            return;
          }
          this.statusInfo = rsp;
          this.counts = rsp.counts || {};
        })
        .catch((err) => {
          if (seq !== this.statusReqSeq) {
            return;
          }
          const text = typeof err === "string" ? err : err && err.message;
          this.statusInfo = Object.assign({}, this.statusInfo, {
            last_error: text || this.$t("emailImport.loadFailed"),
          });
        });
    },
    fetchItems() {
      const seq = ++this.itemsReqSeq;
      this.loading = true;
      const page = this.tableOptions.page || 1;
      const pageSize = this.tableOptions.itemsPerPage || 20;
      let query = `page=${page}&page_size=${pageSize}`;
      if (this.statusFilter) {
        query += `&status=${this.statusFilter}`;
      }
      this.$backend(`/admin/email-import?${query}`)
        .then((rsp) => {
          if (seq !== this.itemsReqSeq) {
            return;
          }
          if (rsp.err !== "ok") {
            this.itemsError = rsp.msg || rsp.err;
            return;
          }
          this.itemsError = "";
          const previousStatus = new Map(
            this.items.map((item) => [item.id, item.status]),
          );
          this.items = (rsp.items || []).map((item) => ({
            ...item,
            // Vuetify 默认按 isSelectable 过滤表头全选/Shift 连选。
            isSelectable: this.isSelectable(item.status),
          }));
          this.total = rsp.total || 0;
          this.counts = rsp.counts || {};
          // 自动刷新后按 id 映射到最新行；状态变化或已进入 importing/终态的行
          // 直接取消选中，避免批量提交到管理员没在当前状态下选过的记录。
          const byId = new Map(this.items.map((item) => [item.id, item]));
          this.selected = this.selected.filter((id) => {
            const item = byId.get(id);
            return (
              item &&
              previousStatus.get(id) === item.status &&
              this.isSelectable(item.status)
            );
          });
        })
        .catch((err) => {
          if (seq !== this.itemsReqSeq) {
            return;
          }
          const text = typeof err === "string" ? err : err && err.message;
          this.itemsError = text || this.$t("emailImport.loadFailed");
        })
        .finally(() => {
          if (seq === this.itemsReqSeq) {
            this.loading = false;
          }
        });
    },
    onFilterChange() {
      this.selected = [];
      if (this.tableOptions.page === 1) {
        this.fetchItems();
        return;
      }
      this.tableOptions.page = 1;
    },
    approveSelected() {
      this.approve(this.approvableSelected.map((item) => item.id));
    },
    rejectSelected() {
      this.reject(this.rejectableSelected.map((item) => item.id));
    },
    deleteSelected() {
      this.deleteRecords(this.deletableSelected.map((item) => item.id));
    },
    actionErrorText(err) {
      const text = typeof err === "string" ? err : err && err.message;
      return text || this.$t("emailImport.actionFailed");
    },
    reportPartial(requested, rsp) {
      if (rsp.err !== "ok") {
        this.$alert("error", rsp.msg || rsp.err);
        return false;
      }
      if (Number(rsp.count || 0) < requested) {
        this.$alert(
          "warning",
          this.$t("emailImport.partialAction", {
            done: Number(rsp.count || 0),
            total: requested,
          }),
        );
      } else {
        this.$alert("success", rsp.msg);
      }
      return true;
    },
    approve(ids) {
      if (!ids || ids.length === 0 || this.actionLoading) {
        return;
      }
      const requested = ids.length;
      this.approveLoading = true;
      this.$backend("/admin/email-import", {
        method: "POST",
        body: JSON.stringify({
          action: "approve",
          ids,
          sole: this.approvePrivate,
        }),
      })
        .then((rsp) => {
          if (this.reportPartial(requested, rsp)) {
            this.selected = [];
            this.fetchAll();
          }
        })
        .catch((err) => {
          this.$alert("error", this.actionErrorText(err));
        })
        .finally(() => {
          this.approveLoading = false;
        });
    },
    reject(ids) {
      if (!ids || ids.length === 0 || this.actionLoading) {
        return;
      }
      this.pendingRejectIds = ids.slice();
      this.rejectConfirmDialog = true;
    },
    confirmReject() {
      const ids = this.pendingRejectIds;
      if (!ids || ids.length === 0 || this.rejectLoading) {
        return;
      }
      const requested = ids.length;
      this.rejectLoading = true;
      this.$backend("/admin/email-import", {
        method: "POST",
        body: JSON.stringify({ action: "reject", ids }),
      })
        .then((rsp) => {
          this.rejectConfirmDialog = false;
          this.pendingRejectIds = [];
          if (this.reportPartial(requested, rsp)) {
            this.selected = [];
            this.fetchAll();
          }
        })
        .catch((err) => {
          this.rejectConfirmDialog = false;
          this.pendingRejectIds = [];
          this.$alert("error", this.actionErrorText(err));
        })
        .finally(() => {
          this.rejectLoading = false;
        });
    },
    deleteRecords(ids) {
      if (!ids || ids.length === 0 || this.actionLoading) {
        return;
      }
      this.pendingDeleteIds = ids.slice();
      this.deleteConfirmDialog = true;
    },
    confirmDelete() {
      const ids = this.pendingDeleteIds;
      if (!ids || ids.length === 0 || this.deleteLoading) {
        return;
      }
      const requested = ids.length;
      this.deleteLoading = true;
      this.$backend("/admin/email-import", {
        method: "POST",
        body: JSON.stringify({ action: "delete", ids }),
      })
        .then((rsp) => {
          this.deleteConfirmDialog = false;
          this.pendingDeleteIds = [];
          if (this.reportPartial(requested, rsp)) {
            this.selected = [];
            this.fetchAll();
          }
        })
        .catch((err) => {
          this.deleteConfirmDialog = false;
          this.pendingDeleteIds = [];
          this.$alert("error", this.actionErrorText(err));
        })
        .finally(() => {
          this.deleteLoading = false;
        });
    },
    reasonText(reason) {
      if (!reason) {
        return "";
      }
      const code = String(reason).split(":")[0];
      const key = `emailImport.reason_${code}`;
      const translated = this.$t(key);
      return translated === key ? reason : translated;
    },
    canReject(status) {
      return ["pending", "approved", "invalid", "error"].indexOf(status) >= 0;
    },
    canDelete(status) {
      return (
        [
          "imported",
          "exist",
          "invalid",
          "rejected",
          "expired",
          "error",
        ].indexOf(status) >= 0
      );
    },
    isSelectable(status) {
      return this.canReject(status) || this.canDelete(status);
    },
    statusText(status) {
      return this.$t(`emailImport.status_${status}`);
    },
    statusColor(status) {
      const colors = {
        pending: "orange",
        approved: "blue",
        importing: "teal",
        imported: "success",
        exist: "grey",
        invalid: "deep-orange",
        rejected: "red",
        expired: "grey",
        error: "error",
      };
      return colors[status] || "grey";
    },
    formatSize(bytes) {
      const value = Number(bytes || 0);
      if (value < 1024) {
        return `${value} B`;
      }
      if (value < 1024 * 1024) {
        return `${(value / 1024).toFixed(1)} KB`;
      }
      if (value < 1024 * 1024 * 1024) {
        return `${(value / 1024 / 1024).toFixed(1)} MB`;
      }
      return `${(value / 1024 / 1024 / 1024).toFixed(2)} GB`;
    },
    openBook(bookId) {
      this.$router.push(`/book/${bookId}`);
    },
  },
};
</script>
