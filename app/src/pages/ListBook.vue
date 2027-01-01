<template>
  <div>
    <v-row>
      <v-col cols="12" class="d-flex align-center">
        <h2>{{ pageDisplayTitle }}</h2>
        <template v-if="isSelectablePage">
          <v-btn
            icon
            :color="multiSelectMode ? 'primary' : undefined"
            class="ml-2"
            :title="
              multiSelectMode
                ? $t('listBook.exitMultiSelect')
                : $t('listBook.multiSelect')
            "
            @click="toggleMultiSelectMode"
            variant="text"
          >
            <v-icon>mdi-checkbox-multiple-marked-outline</v-icon>
          </v-btn>
          <v-btn
            v-if="multiSelectMode && selectedIds.length > 0"
            icon
            color="red"
            class="ml-1 text-white"
            :title="
              $t('listBook.deleteSelected', { count: selectedIds.length })
            "
            @click="confirmDialog = true"
            variant="text"
          >
            <v-icon>mdi-delete</v-icon>
          </v-btn>
        </template>
        <v-btn
          v-if="isVisitsPage && books.length > 0"
          icon
          class="ml-2"
          :title="$t('listBook.clearVisits')"
          @click="clearDialog = true"
          variant="text"
        >
          <v-icon>mdi-delete-sweep-outline</v-icon>
        </v-btn>
        <v-divider class="mt-3 mb-0"></v-divider>
      </v-col>

      <v-col>
        <book-cards
          :books="books"
          :isAudioPage="isAudioPage"
          :selectable="multiSelectMode"
          :selectedIds="selectedIds"
          @toggle-select="toggleSelect"
        >
          <template v-if="isVisitsPage" v-slot:introduce="{ book }">
            <div
              v-if="book.visit_time"
              class="text-caption text-medium-emphasis"
            >
              <v-icon size="x-small">mdi-clock-outline</v-icon>
              {{ formatVisitTime(book.visit_time) }}
            </div>
          </template>
        </book-cards>
      </v-col>

      <v-col cols="12">
        <v-container class="max-width">
          <v-pagination
            v-if="page_cnt > 0"
            v-model="page"
            :length="page_cnt"
            @update:model-value="change_page"
            rounded="circle"
          ></v-pagination>
        </v-container>
        <div class="text-center book-pager"></div>
      </v-col>
    </v-row>

    <AppDialog
      v-model="confirmDialog"
      :persistent="false"
      type="confirm"
      :title="$t('listBook.confirmRemoveTitle')"
      color="deep-orange"
      confirm-dark
      max-width="420"
      :dismiss-label="$t('listBook.cancel')"
      :confirm-text="$t('listBook.confirm')"
      :confirm-loading="removing"
      @confirm="removeSelected"
    >
      {{ confirmRemoveContent }}
    </AppDialog>

    <AppDialog
      v-model="clearDialog"
      :persistent="false"
      type="confirm"
      :title="$t('listBook.clearVisitsTitle')"
      color="deep-orange"
      confirm-dark
      max-width="420"
      :confirm-text="$t('listBook.confirm')"
      :confirm-loading="clearing"
      @confirm="clearVisits"
    >
      {{ $t("listBook.clearVisitsContent") }}
    </AppDialog>
  </div>
</template>

<script>
import { useHead } from "#app";
import BookCards from "../components/BookCards.vue";
import {
  normalizeRoutePath,
  normalizeRouteFullPath,
} from "~/utils/routePath";

const SELECTABLE_ACTIONS = {
  "/favorites": "favorite",
  "/wants": "wants",
  "/reading": "reading",
  "/read-done": "read-done",
};

export default {
  components: {
    BookCards,
  },
  computed: {
    routePath() {
      return normalizeRoutePath(this.$route.path);
    },
    page_size() {
      if (process.client) {
        const stored = localStorage.getItem("defaultPageSize");
        if (stored) {
          return parseInt(stored);
        }
      }
      return this.$store?.state?.default_page_size || 60;
    },
    pageDisplayTitle() {
      return this.getPageTitle();
    },
    isVisitsPage() {
      return this.routePath === "/visits";
    },
    isSelectablePage() {
      return Object.prototype.hasOwnProperty.call(
        SELECTABLE_ACTIONS,
        this.routePath,
      );
    },
    confirmRemoveContent() {
      const action = SELECTABLE_ACTIONS[this.routePath];
      const keys = {
        favorite: "listBook.confirmRemoveContentFavorites",
        wants: "listBook.confirmRemoveContentWants",
        reading: "listBook.confirmRemoveContentReading",
        "read-done": "listBook.confirmRemoveContentReadDone",
      };
      return this.$t(keys[action] || "listBook.confirmRemoveContentFavorites", {
        count: this.selectedIds.length,
      });
    },
  },
  data: () => ({
    title: "",
    page: 1,
    books: [],
    total: 0,
    page_cnt: 0,
    inited: false,
    isAudioPage: false,
    multiSelectMode: false,
    selectedIds: [],
    confirmDialog: false,
    removing: false,
    clearDialog: false,
    clearing: false,
  }),
  created() {
    useHead(() => {
      return {
        title: this.getPageTitle(),
      };
    });
    if (this.$route.query.start != undefined) {
      this.page = 1 + parseInt(this.$route.query.start / this.page_size);
    }
    this.page_cnt = Math.max(1, Math.ceil(this.total / this.page_size));

    this.checkIfAudioPage();
    this.init(this.$route);
  },

  beforeRouteUpdate(to, from, next) {
    this.init(to, next);
  },
  methods: {
    getPageTitle() {
      let displayTitle = "";

      switch (this.routePath) {
        case "/hot":
          displayTitle = this.$t("listBook.hotBooks");
          break;

        case "/search":
          displayTitle = this.$t("listBook.search");
          break;

        case "/all":
          displayTitle = this.$t("listBook.allBooks");
          break;

        case "/favorites":
          displayTitle = this.$t("listBook.favoritesBooks");
          break;

        case "/visits":
          displayTitle = this.$t("listBook.visitsBooks");
          break;

        case "/wants":
          displayTitle = this.$t("listBook.wantsBooks");
          break;

        case "/reading":
          displayTitle = this.$t("listBook.readingBooks");
          break;

        case "/read-done":
          displayTitle = this.$t("listBook.readDoneBooks");
          break;

        case "/printbooks":
          displayTitle = this.$t("listBook.physicalBooks");
          break;

        case "/audiobooks":
          displayTitle = this.$t("listBook.audioBooks");
          break;

        case "/soledbooks":
          displayTitle = this.$t("listBook.soledBooks");
          break;

        default:
          if (this.$route.params.meta !== undefined) {
            // vue-router 已把 :name 解码过一次（其内部 decode 自带 try/catch，
            // 非法百分号序列原样保留），这里不能再 decodeURIComponent：
            // 二次解码会把 "100%41" 变成 "100A"（与后端按 fullPath 实际检索的值不一致），
            // 遇到裸 "%"（如 "100%"）还会抛 URIError 弄挂整个标题
            var name = this.$route.params.name || "";
            var titles = {
              tag: this.$t("listBook.tagBooks", { name }),
              series: this.$t("listBook.seriesBooks", { name }),
              rating: this.$t("listBook.ratingBooks", { name }),
              author: this.$t("listBook.authorBooks", { name }),
              publisher: this.$t("listBook.publisherBooks", { name }),
              keyword: this.$t("meta.keyword", { name }),
              favorites: this.$t("listBook.favoritesBooks", { name }),
              wants: this.$t("listBook.wantsBooks", { name }),
              reading: this.$t("listBook.readingBooks", { name }),
              readDone: this.$t("listBook.readDoneBooks", { name }),
            };
            var meta = this.routePath.split("/")[1];
            if (titles[meta] !== undefined) {
              displayTitle = titles[meta];
            }
          }

          if (!displayTitle) {
            displayTitle = this.title;
          }
          break;
      }

      return displayTitle;
    },
    checkIfAudioPage() {
      this.isAudioPage = this.routePath === "/audiobooks";
    },
    init(route, next) {
      this.inited = true;
      this.$store.commit("navbar", true);

      this.isAudioPage = normalizeRoutePath(route.path) === "/audiobooks";

      this.$backend(normalizeRouteFullPath(route.fullPath)).then((rsp) => {
        if (rsp.err != "ok") {
          this.alert("error", rsp.msg);
          return;
        }
        this.title = rsp.title;
        this.books = rsp.books;
        this.total = rsp.total;
        this.page_cnt = Math.max(1, Math.ceil(this.total / this.page_size));
      });
      if (next) next();
    },
    change_page() {
      var r = Object.assign({}, this.$route.query);
      if (this.page < 1) {
        this.page = 1;
      }
      r.start = (this.page - 1) * this.page_size;
      r.size = this.page_size;
      this.$router.push({ query: r });
    },
    toggleMultiSelectMode() {
      this.multiSelectMode = !this.multiSelectMode;
      if (!this.multiSelectMode) {
        this.selectedIds = [];
      }
    },
    toggleSelect(bookId) {
      const idx = this.selectedIds.indexOf(bookId);
      if (idx === -1) {
        this.selectedIds = [...this.selectedIds, bookId];
      } else {
        this.selectedIds = this.selectedIds.filter((id) => id !== bookId);
      }
    },
    formatVisitTime(value) {
      const date = new Date(value);
      return Number.isNaN(date.getTime()) ? "" : date.toLocaleString();
    },
    async clearVisits() {
      if (this.clearing) return;
      this.clearing = true;
      try {
        const rsp = await this.$backend("/visits/clear", { method: "POST" });
        if (rsp.err === "ok") {
          this.books = [];
          this.total = 0;
          this.page_cnt = 1;
          this.clearDialog = false;
          this.$alert("success", this.$t("listBook.clearVisitsSuccess"));
        } else {
          this.$alert("error", rsp.msg || this.$t("listBook.removeFailed"));
        }
      } catch (e) {
        this.$alert("error", this.$t("listBook.removeFailed"));
      } finally {
        this.clearing = false;
      }
    },
    async removeSelected() {
      if (this.removing || this.selectedIds.length === 0) return;
      const action = SELECTABLE_ACTIONS[this.routePath];
      if (!action) return;
      this.removing = true;
      try {
        const rsp = await this.$backend("/books/batch-remove-state", {
          method: "POST",
          body: JSON.stringify({ book_ids: this.selectedIds, action }),
        });
        if (rsp.err === "ok") {
          const removedIds = new Set(this.selectedIds);
          this.books = this.books.filter((b) => !removedIds.has(b.id));
          this.total = Math.max(0, this.total - removedIds.size);
          this.page_cnt = Math.max(1, Math.ceil(this.total / this.page_size));
          this.$alert(
            "success",
            this.$t("listBook.removeSuccess", { count: removedIds.size }),
          );
          this.selectedIds = [];
          this.confirmDialog = false;
          this.multiSelectMode = false;
        } else {
          this.$alert("error", rsp.msg || this.$t("listBook.removeFailed"));
        }
      } catch (e) {
        this.$alert("error", this.$t("listBook.removeFailed"));
      } finally {
        this.removing = false;
      }
    },
  },
};
</script>

<style scoped>
.book-list-legend {
  margin-top: 6px;
  margin-bottom: 16px;
}

.book-pager {
  margin-top: 30px;
}
</style>
