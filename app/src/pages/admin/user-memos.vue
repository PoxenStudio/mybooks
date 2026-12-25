<template>
  <v-card>
    <v-card-title>
      {{ $t("memos.pageTitle") }}
    </v-card-title>

    <v-data-table
      :headers="headers"
      :items="items"
      :loading="loading"
      v-model:sort-by="sortBy"
      :items-per-page-options="[100, 500, 1000]"
    >
      <template v-slot:item.memo_type="{ item }">
        <v-chip
          size="small"
          :color="getTypeColor(item.memo_type)"
          class="text-white"
        >
          {{ getTypeName(item.memo_type) }}
        </v-chip>
      </template>

      <template v-slot:item.stage="{ item }">
        <v-chip
          size="small"
          :color="item.stage === 'done' ? 'success' : 'warning'"
          class="text-white"
        >
          {{
            item.stage === "done" ? $t("memos.stageDone") : $t("memos.stageNew")
          }}
        </v-chip>
      </template>

      <template v-slot:item.actions="{ item }">
        <v-btn
          size="small"
          color="success"
          class="text-white mr-2 mb-1"
          v-if="item.stage !== 'done'"
          @click="openReplyDialog(item)"
        >
          <v-icon size="small" start>mdi-check</v-icon>
          {{ $t("memos.actionComplete") }}
        </v-btn>
        <v-btn
          size="small"
          color="error"
          class="text-white mb-1"
          @click="deleteItem(item)"
        >
          <v-icon size="small" start>mdi-delete</v-icon>
          {{ $t("memos.actionDelete") }}
        </v-btn>
      </template>
    </v-data-table>

    <!-- Reply Dialog -->
    <AppDialog
      v-model="showReplyDialog"
      type="action"
      :title="$t('memos.replyDialogTitle')"
      max-width="500px"
      :dismiss-label="$t('memos.replyCancel')"
      :confirm-text="$t('memos.replySubmit')"
      :confirm-loading="replySubmitting"
      @confirm="submitReply"
    >
      <v-textarea
        v-model="replyContent"
        :placeholder="$t('memos.replyPlaceholder')"
        variant="outlined"
        rows="3"
        hide-details
      ></v-textarea>
    </AppDialog>

    <!-- Delete Confirm Dialog -->
    <AppDialog
      v-model="showDeleteDialog"
      type="confirm"
      :title="$t('memos.actionDelete')"
      icon="mdi-delete-outline"
      color="deep-orange"
      confirm-dark
      max-width="480px"
      :confirm-text="$t('memos.actionDelete')"
      @confirm="confirmDelete"
    >
      {{ $t("memos.deleteConfirm") }}
    </AppDialog>
  </v-card>
</template>

<script>
import { useHead } from "#app";
export default {
  created() {
    useHead(() => {
      return { title: this.$t("memos.pageTitle") };
    });
  },
  data() {
    return {
      items: [],
      loading: false,
      sortBy: [{ key: "create_date", order: "desc" }],
      showReplyDialog: false,
      replySubmitting: false,
      replyContent: "",
      currentMemoItem: null,
      showDeleteDialog: false,
      deleteTarget: null,
    };
  },
  computed: {
    headers() {
      return [
        {
          title: this.$t("memos.colId"),
          key: "id",
          sortable: true,
          width: "80px",
        },
        {
          title: this.$t("memos.colReaderName"),
          key: "reader_name",
          sortable: true,
          width: "15%",
        },
        {
          title: this.$t("memos.colType"),
          key: "memo_type",
          sortable: true,
          width: "10%",
        },
        {
          title: this.$t("memos.colContent"),
          key: "memo",
          sortable: false,
          width: "35%",
        },
        {
          title: this.$t("memos.colStage"),
          key: "stage",
          sortable: true,
          width: "10%",
        },
        {
          title: this.$t("memos.colDate"),
          key: "create_date",
          sortable: true,
          width: "15%",
        },
        { title: this.$t("memos.colActions"), key: "actions", sortable: false },
      ];
    },
  },
  mounted() {
    this.fetchItems();
  },
  methods: {
    fetchItems() {
      this.loading = true;
      this.$backend("/user/memo?user=0&page=1&page_size=1000")
        .then((rsp) => {
          if (rsp.err !== "ok" || !rsp.data || !rsp.data.items) {
            this.$alert("error", rsp.msg);
            return;
          }
          this.items = rsp.data.items;
        })
        .finally(() => {
          this.loading = false;
        });
    },
    getTypeName(type) {
      if (type === 0) return this.$t("memos.typeSuggestion");
      if (type === 1) return this.$t("memos.typeRequest");
      if (type === 2) return this.$t("memos.typeHelp");
      return String(type);
    },
    getTypeColor(type) {
      if (type === 0) return "blue";
      if (type === 1) return "purple";
      if (type === 2) return "orange";
      return "grey";
    },
    openReplyDialog(item) {
      this.currentMemoItem = item;
      this.replyContent = this.$t("memos.replyDefault");
      this.showReplyDialog = true;
    },
    submitReply() {
      if (!this.replyContent.trim()) {
        this.replyContent = this.$t("memos.replyDefault");
      }
      this.replySubmitting = true;
      this.$backend("/user/memo", {
        method: "POST",
        body: JSON.stringify({
          id: this.currentMemoItem.id,
          action: "done",
          reply: this.replyContent.trim(),
        }),
      })
        .then((rsp) => {
          if (rsp.err !== "ok") {
            this.$alert("error", rsp.msg);
          } else {
            this.currentMemoItem.stage = "done";
            this.currentMemoItem.reply = this.replyContent.trim();
            this.$alert("success", this.$t("memos.actionComplete") + " OK");
            this.showReplyDialog = false;
          }
        })
        .finally(() => {
          this.replySubmitting = false;
        });
    },
    deleteItem(item) {
      this.deleteTarget = item;
      this.showDeleteDialog = true;
    },
    confirmDelete() {
      const item = this.deleteTarget;
      if (!item) return;
      this.$backend("/user/memo", {
        method: "DELETE",
        body: JSON.stringify({ id: item.id }),
      })
        .then((rsp) => {
          if (rsp.err !== "ok") {
            this.$alert("error", rsp.msg);
          } else {
            this.items = this.items.filter((i) => i.id !== item.id);
          }
        })
        .finally(() => {
          this.showDeleteDialog = false;
          this.deleteTarget = null;
        });
    },
  },
};
</script>

<style scoped></style>
