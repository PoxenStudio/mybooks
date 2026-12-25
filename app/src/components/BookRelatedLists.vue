<template>
  <div>
    <!-- 关联书籍 -->
    <v-row v-if="associationBooks.length > 0" class="mt-6">
      <v-col cols="12">
        <v-card>
          <v-card-title class="text-subtitle-1">
            <v-icon start>mdi-book-multiple</v-icon>
            {{ $t("book.association.title") }}
          </v-card-title>
          <v-card-text>
            <v-progress-circular
              v-if="associationBooksLoading"
              indeterminate
              color="primary"
              class="d-block mx-auto my-4"
            ></v-progress-circular>
            <book-cards v-else :books="associationBooks">
              <template #cover-badge="{ book }">
                <div
                  class="association-badge"
                  :style="{ backgroundColor: associationBadge(book).color }"
                  :title="associationBadge(book).label"
                >
                  {{ associationBadge(book).char }}
                </div>
              </template>
              <template #introduce="{ book }">
                <div class="text-caption text-medium-emphasis mt-1">
                  {{ book.author }}
                </div>
              </template>
            </book-cards>
          </v-card-text>
        </v-card>
      </v-col>
    </v-row>

    <!-- 推荐图书列表 -->
    <v-row v-if="suggestionBooks.length > 0" class="mt-6">
      <v-col cols="12">
        <v-card>
          <v-card-title class="text-subtitle-1">
            <v-icon start>mdi-book-multiple</v-icon>
            {{ $t("book.recommendedBooks") }}
          </v-card-title>
          <v-card-subtitle>
            {{ $t("book.recommendedBooksDesc") }}
          </v-card-subtitle>
          <v-card-text>
            <v-progress-circular
              v-if="suggestionBooksLoading"
              indeterminate
              color="primary"
              class="d-block mx-auto my-4"
            ></v-progress-circular>
            <book-cards v-else :books="suggestionBooks">
              <template #introduce="{ book }">
                <div
                  class="text-caption text-medium-emphasis mt-1 text-truncate"
                >
                  {{ book.author }}
                </div>
                <div
                  v-if="similarReasonText(book)"
                  class="text-caption text-primary text-truncate"
                >
                  {{ similarReasonText(book) }}
                </div>
              </template>
            </book-cards>
          </v-card-text>
        </v-card>
      </v-col>
    </v-row>

    <!-- 同名图书列表 -->
    <v-row v-if="sameNameBooks.length > 0" class="mt-6">
      <v-col cols="12">
        <v-card>
          <v-card-title class="text-subtitle-1">
            <v-icon start>mdi-book-multiple</v-icon>
            {{ $t("book.sameNameBooks") }}
          </v-card-title>
          <v-card-text>
            <v-progress-circular
              v-if="sameNameBooksLoading"
              indeterminate
              color="primary"
              class="d-block mx-auto my-4"
            ></v-progress-circular>
            <book-cards v-else :books="sameNameBooks">
              <template #introduce="{ book }">
                <div class="text-caption text-medium-emphasis mt-1">
                  {{ book.author }}
                </div>
              </template>
            </book-cards>
          </v-card-text>
        </v-card>
      </v-col>
    </v-row>
  </div>
</template>

<script>
import BookCards from "~/components/BookCards.vue";

export default {
  components: {
    BookCards,
  },
  props: {
    book: {
      type: Object,
      required: true,
    },
  },
  data() {
    return {
      suggestionBooks: [],
      suggestionBooksLoading: false,
      sameNameBooks: [],
      sameNameBooksLoading: false,
      associationBooks: [],
      associationBooksLoading: false,
    };
  },
  watch: {
    "book.id"(id, oldId) {
      if (id && id !== oldId) {
        this.loadSuggestionBooks();
        this.loadSameNameBooks();
        this.loadAssociationBooks();
      }
    },
  },
  mounted() {
    this.loadSuggestionBooks();
    this.loadSameNameBooks();
    this.loadAssociationBooks();
  },
  methods: {
    similarReasonText(book) {
      const reason = book.reason;
      if (!reason || !this.$te("book.similarReason." + reason.type)) {
        return "";
      }
      return this.$t("book.similarReason." + reason.type, {
        value: reason.value,
      });
    },
    async loadSuggestionBooks() {
      if (!this.book || !this.book.id) return;

      this.suggestionBooksLoading = true;
      try {
        const response = await this.$backend(
          `/book/${this.book.id}/suggestion`,
        );
        if (response.err === "ok" && response.books) {
          this.suggestionBooks = response.books;
        }
      } catch (error) {
        console.error("加载推荐图书失败:", error);
      } finally {
        this.suggestionBooksLoading = false;
      }
    },
    async loadSameNameBooks() {
      if (!this.book || !this.book.id) return;
      this.sameNameBooksLoading = true;
      try {
        const response = await this.$backend(
          `/search?title=${this.book.title.trim()}&exclude=${this.book.id}`,
        );
        if (response.err === "ok" && response.books) {
          this.sameNameBooks = response.books;
        }
      } catch (error) {
        console.error("加载同名图书失败:", error);
      } finally {
        this.sameNameBooksLoading = false;
      }
    },
    async loadAssociationBooks() {
      if (!this.book || !this.book.id) return;
      this.associationBooksLoading = true;
      try {
        const rsp = await this.$backend(`/book/${this.book.id}/associations`);
        this.associationBooks = rsp.err === "ok" ? rsp.books || [] : [];
      } catch (e) {
        this.associationBooks = [];
      } finally {
        this.associationBooksLoading = false;
      }
    },
    associationBadge(book) {
      const map = {
        original: {
          char: this.$t("book.association.badgeOriginal"),
          color: "var(--at-color-danger)",
          label: this.$t("book.association.original"),
        },
        translation: {
          char: this.$t("book.association.badgeTranslation"),
          color: "var(--at-color-info)",
          label: this.$t("book.association.translation"),
        },
        translator: {
          char: this.$t("book.association.badgeTranslator"),
          color: "var(--at-color-brand-purple)",
          label: this.$t("book.association.translator"),
        },
        publisher: {
          char: this.$t("book.association.badgePublisher"),
          color: "var(--at-color-brand-teal)",
          label: this.$t("book.association.publisher"),
        },
        pubdate: {
          char: this.$t("book.association.badgePubdate"),
          color: "var(--at-color-warning)",
          label: this.$t("book.association.pubdate"),
        },
      };
      return map[book && book.association_category] || map.translation;
    },
  },
};
</script>

<style scoped>
.association-badge {
  position: absolute;
  top: 4px;
  left: 4px;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--at-color-on-primary);
  font-size: 11px;
  font-weight: 600;
  line-height: 1;
  box-shadow: var(--at-shadow-subtle);
  z-index: 2;
}
</style>
