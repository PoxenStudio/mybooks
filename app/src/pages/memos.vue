<template>
  <v-card>
    <v-card-title>
      {{ $t("memos.pageTitle") }}
      <v-spacer></v-spacer>
      <v-btn color="primary" @click="openMemoDialog">
        <v-icon start>mdi-plus</v-icon>
        {{ $t("memos.actionNew") }}
      </v-btn>
    </v-card-title>

    <v-data-table
      :headers="headers"
      :items="items"
      :loading="loading"
      v-model:sort-by="sortBy"
      :items-per-page-options="[20, 50, 100]"
    >
      <template v-slot:item.memo_type="{ item }">
        <v-chip
          size="small"
          :color="getTypeColor(item.memo_type)"
          :class="'text-' + getTypeFontColor(item.memo_type)"
        >
          {{ getTypeName(item.memo_type) }}
        </v-chip>
      </template>

      <template v-slot:item.stage="{ item }">
        <v-chip
          size="small"
          :color="item.stage === 'done' ? 'success' : 'warning'"
          class="text-black"
        >
          {{
            item.stage === "done" ? $t("memos.stageDone") : $t("memos.stageNew")
          }}
        </v-chip>
      </template>
    </v-data-table>

    <AppDialog
      v-model="memoDialog"
      :persistent="false"
      type="action"
      :title="$t('appHeader.memoDialogTitle')"
      max-width="500px"
      :confirm-text="$t('appHeader.memoSubmit')"
      :confirm-loading="memoSubmitting"
      @confirm="submitMemo"
    >
      <v-select
        v-model="memoType"
        :items="memoTypeOptions"
        item-title="text"
        item-value="value"
        :label="$t('appHeader.memoTypeLabel')"
        variant="outlined"
        density="compact"
      ></v-select>
      <v-textarea
        v-model="memoContent"
        :placeholder="$t('appHeader.memoContentPlaceholder')"
        variant="outlined"
        rows="6"
        hide-details
      ></v-textarea>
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

      memoDialog: false,
      memoType: 0,
      memoContent: "",
      memoSubmitting: false,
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
          title: this.$t("memos.colReply"),
          key: "reply",
          sortable: false,
          width: "25%",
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
      ];
    },
    memoTypeOptions() {
      return [
        { text: this.$t("appHeader.memoTypeSuggestion"), value: 0 },
        { text: this.$t("appHeader.memoTypeBookRequest"), value: 1 },
        { text: this.$t("appHeader.memoTypeHelp"), value: 2 },
      ];
    },
  },
  mounted() {
    this.fetchItems();
  },
  methods: {
    fetchItems() {
      this.loading = true;
      this.$backend("/user/memo?page=1&page_size=100")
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
      if (type === 2) return "orange-darken-4";
      return "grey";
    },
    getTypeFontColor(type) {
      if (type === 0) return "white";
      if (type === 1) return "white";
      return "black";
    },
    openMemoDialog() {
      this.memoType = 0;
      this.memoContent = "";
      this.memoDialog = true;
    },
    submitMemo() {
      if (!this.memoContent.trim()) {
        this.$store.commit("show_snackbar", {
          message: this.$t("appHeader.memoContentRequired"),
          color: "error",
        });
        return;
      }
      this.memoSubmitting = true;
      this.$backend("/user/memo", {
        method: "POST",
        body: JSON.stringify({
          memo: this.memoContent.trim(),
          memo_type: this.memoType,
        }),
      })
        .then((rsp) => {
          if (rsp.err === "ok") {
            this.$store.commit("show_snackbar", {
              message: this.$t("appHeader.memoSubmitSuccess"),
              color: "success",
            });
            this.memoDialog = false;
            this.fetchItems();
          } else {
            this.$store.commit("show_snackbar", {
              message: rsp.msg || this.$t("appHeader.memoSubmitFailed"),
              color: "error",
            });
          }
        })
        .catch(() => {
          this.$store.commit("show_snackbar", {
            message: this.$t("appHeader.memoSubmitFailed"),
            color: "error",
          });
        })
        .finally(() => {
          this.memoSubmitting = false;
        });
    },
  },
};
</script>

<style scoped></style>
