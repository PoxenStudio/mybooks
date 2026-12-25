<template>
  <v-card>
    <v-card-title>
      {{ $t("adminBookReviews.pageTitle") }}
      <v-spacer></v-spacer>
      <v-select
        v-model="status"
        :items="statusOptions"
        density="compact"
        hide-details
        style="max-width: 200px"
        @update:model-value="onStatusChange"
        item-title="text"
      ></v-select>
    </v-card-title>

    <v-data-table-server
      :headers="headers"
      :items="items"
      :loading="loading"
      :items-length="total"
      v-model:options="tableOptions"
      :items-per-page-options="[20, 50, 100]"
    >
      <template v-slot:item.status="{ item }">
        <v-chip
          size="small"
          :color="statusColor(item.status)"
          class="text-white"
        >
          {{ statusText(item.status) }}
        </v-chip>
      </template>

      <template v-slot:item.rating="{ item }">
        <v-rating
          :model-value="toStars(item.rating)"
          length="5"
          readonly
          density="compact"
          size="small"
          color="yellow-accent-4"
        ></v-rating>
      </template>

      <template v-slot:item.comment="{ item }">
        <span class="review-comment">{{ item.comment }}</span>
      </template>

      <template v-slot:item.actions="{ item }">
        <template v-if="item.status === 'pending'">
          <v-btn
            size="small"
            color="success"
            class="text-white mr-2 mb-1"
            @click="moderate(item, 'approve')"
          >
            {{ $t("adminBookReviews.actionApprove") }}
          </v-btn>
          <v-btn
            size="small"
            color="error"
            class="text-white mb-1"
            @click="moderate(item, 'hide')"
          >
            {{ $t("adminBookReviews.actionHide") }}
          </v-btn>
        </template>
        <v-btn
          v-else-if="item.status === 'approved'"
          size="small"
          color="error"
          class="text-white mb-1"
          @click="moderate(item, 'hide')"
        >
          {{ $t("adminBookReviews.actionHide") }}
        </v-btn>
        <v-btn
          v-else
          size="small"
          color="primary"
          class="text-white mb-1"
          @click="moderate(item, 'restore')"
        >
          {{ $t("adminBookReviews.actionRestore") }}
        </v-btn>
      </template>
    </v-data-table-server>
  </v-card>
</template>

<script>
import { useHead } from "#app";
import { toStars } from "~/utils/rating";

export default {
  created() {
    useHead(() => {
      return { title: this.$t("adminBookReviews.pageTitle") };
    });
  },
  data() {
    return {
      items: [],
      total: 0,
      loading: false,
      status: "",
      tableOptions: { page: 1, itemsPerPage: 20 },
    };
  },
  computed: {
    headers() {
      return [
        {
          title: this.$t("adminBookReviews.colBook"),
          key: "book_title",
          sortable: false,
          width: "20%",
        },
        {
          title: this.$t("adminBookReviews.colUser"),
          key: "username",
          sortable: false,
          width: "12%",
        },
        {
          title: this.$t("adminBookReviews.colRating"),
          key: "rating",
          sortable: false,
          width: "14%",
        },
        {
          title: this.$t("adminBookReviews.colComment"),
          key: "comment",
          sortable: false,
          width: "25%",
        },
        {
          title: this.$t("adminBookReviews.colStatus"),
          key: "status",
          sortable: false,
          width: "10%",
        },
        {
          title: this.$t("adminBookReviews.colActions"),
          key: "actions",
          sortable: false,
        },
      ];
    },
    statusOptions() {
      return [
        { text: this.$t("adminBookReviews.statusAll"), value: "" },
        { text: this.$t("adminBookReviews.statusPending"), value: "pending" },
        { text: this.$t("adminBookReviews.statusApproved"), value: "approved" },
        { text: this.$t("adminBookReviews.statusHidden"), value: "hidden" },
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
    toStars,
    statusText(status) {
      if (status === "pending")
        return this.$t("adminBookReviews.statusPending");
      if (status === "approved")
        return this.$t("adminBookReviews.statusApproved");
      if (status === "hidden") return this.$t("adminBookReviews.statusHidden");
      return status;
    },
    statusColor(status) {
      if (status === "pending") return "orange";
      if (status === "approved") return "success";
      if (status === "hidden") return "grey";
      return "grey";
    },
    onStatusChange() {
      this.tableOptions.page = 1;
      this.fetchItems();
    },
    fetchItems() {
      this.loading = true;
      const page = this.tableOptions.page || 1;
      const pageSize = this.tableOptions.itemsPerPage || 20;
      const query =
        `page=${page}&page_size=${pageSize}` +
        (this.status ? `&status=${this.status}` : "");
      this.$backend(`/admin/book-reviews?${query}`)
        .then((rsp) => {
          if (rsp.err !== "ok") {
            this.$alert("error", rsp.msg);
            return;
          }
          this.items = rsp.reviews || [];
          this.total = rsp.total || 0;
        })
        .finally(() => {
          this.loading = false;
        });
    },
    moderate(item, action) {
      this.$backend("/admin/book-reviews", {
        method: "POST",
        body: JSON.stringify({ id: item.id, action }),
      }).then((rsp) => {
        if (rsp.err !== "ok") {
          this.$alert("error", rsp.msg);
          return;
        }
        this.$alert("success", rsp.msg);
        this.fetchItems();
      });
    },
  },
};
</script>

<style scoped>
.review-comment {
  display: -webkit-box;
  -webkit-line-clamp: 3;
  line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
</style>
