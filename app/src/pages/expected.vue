<template>
  <v-card>
    <v-card-title>
      {{ $t("expected.title") }}
      <v-btn color="primary" @click="showAddDialog = true" class="ml-4">
        <v-icon start>mdi-plus</v-icon>
        {{ $t("expected.add") }}
      </v-btn>
    </v-card-title>

    <v-data-table
      :headers="headers"
      :items="items"
      :loading="loading"
      v-model:sort-by="sortBy"
      :items-per-page-options="[10, 50, 100]"
    >
      <template v-slot:item.actions="{ item }">
        <v-btn
          size="small"
          color="error"
          class="text-white"
          @click="deleteItem(item)"
        >
          <v-icon size="small" start>mdi-delete</v-icon>
          {{ $t("expected.delete") }}
        </v-btn>
      </template>
    </v-data-table>

    <!-- Add Dialog -->
    <AppDialog
      v-model="showAddDialog"
      type="action"
      :title="$t('expected.addDialogTitle')"
      max-width="480px"
      dismiss-icon
      :confirm-text="$t('expected.add')"
      :confirm-loading="adding"
      @dismiss="closeAddDialog"
      @confirm="submitAdd"
    >
      <v-form ref="addForm">
        <v-text-field
          v-model="newItem.title"
          :label="$t('expected.fieldTitle')"
          :rules="[(v) => !!v.trim() || $t('expected.titleRequired')]"
          required
          autofocus
        ></v-text-field>
        <v-text-field
          v-model="newItem.author"
          :label="$t('expected.fieldAuthor')"
        ></v-text-field>
        <v-text-field
          v-model="newItem.publisher"
          :label="$t('expected.fieldPublisher')"
        ></v-text-field>
      </v-form>
      <v-alert v-if="addError" type="error" class="mt-2">{{
        addError
      }}</v-alert>
    </AppDialog>

    <!-- Delete Confirm Dialog -->
    <AppDialog
      v-model="showDeleteDialog"
      type="confirm"
      :title="$t('expected.delete')"
      icon="mdi-delete-outline"
      color="deep-orange"
      confirm-dark
      max-width="480px"
      :confirm-text="$t('expected.delete')"
      @confirm="confirmDelete"
    >
      {{
        deleteTarget
          ? $t("expected.deleteConfirm", { title: deleteTarget.title })
          : ""
      }}
    </AppDialog>
  </v-card>
</template>

<script>
import { useHead } from "#app";
export default {
  created() {
    useHead(() => {
      return { title: this.$t("expected.pageTitle") };
    });
  },
  data() {
    return {
      items: [],
      loading: false,
      sortBy: [{ key: "create_time", order: "desc" }],
      showAddDialog: false,
      adding: false,
      showDeleteDialog: false,
      deleteTarget: null,
      addError: "",
      newItem: {
        title: "",
        author: "",
        publisher: "",
      },
    };
  },
  computed: {
    headers() {
      return [
        {
          title: this.$t("expected.colTitle"),
          key: "title",
          sortable: true,
          width: "25%",
        },
        { title: this.$t("expected.colAuthor"), key: "author", sortable: true },
        {
          title: this.$t("expected.colPublisher"),
          key: "publisher",
          sortable: true,
        },
        {
          title: this.$t("expected.colCreateTime"),
          key: "create_time",
          sortable: true,
        },
        {
          title: this.$t("expected.colActions"),
          key: "actions",
          sortable: false,
        },
      ];
    },
  },
  mounted() {
    this.fetchItems();
  },
  methods: {
    fetchItems() {
      this.loading = true;
      this.$backend("/user/expected")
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
    closeAddDialog() {
      this.showAddDialog = false;
      this.addError = "";
      this.newItem = { title: "", author: "", publisher: "" };
      if (this.$refs.addForm) {
        this.$refs.addForm.resetValidation();
      }
    },
    async submitAdd() {
      const { valid } = await this.$refs.addForm.validate();
      if (!valid) return;
      this.adding = true;
      this.addError = "";
      this.$backend("/user/expected", {
        method: "POST",
        body: JSON.stringify({
          title: this.newItem.title.trim(),
          author: this.newItem.author.trim(),
          publisher: this.newItem.publisher.trim(),
        }),
      })
        .then((rsp) => {
          if (rsp.err !== "ok") {
            this.addError = rsp.msg;
          } else {
            this.items.unshift(rsp.item);
            console.log("Added expected item:", rsp.item);
            this.closeAddDialog();
          }
        })
        .finally(() => {
          this.adding = false;
        });
    },
    deleteItem(item) {
      this.deleteTarget = item;
      this.showDeleteDialog = true;
    },
    confirmDelete() {
      const item = this.deleteTarget;
      if (!item) return;
      this.$backend("/user/expected", {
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
