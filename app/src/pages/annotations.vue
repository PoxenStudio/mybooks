<template>
  <div class="annotations-page">
    <header class="page-head">
      <div class="page-head-text">
        <h1 class="page-title">{{ $t("annotations.pageTitle") }}</h1>
        <p class="page-desc">{{ $t("annotations.pageDesc") }}</p>
      </div>
    </header>

    <div class="annotations-layout">
      <AnnotationsBookList
        class="layout-list"
        :class="{ 'mobile-hidden': mobileDetail }"
        :books="books"
        :total="total"
        :has-more="hasMore"
        :loading="loading"
        :error="listError"
        :selected-hash="selectedHash"
        @select="selectBook"
        @load-more="loadMoreBooks"
        @import="openImport"
        @retry="retryBooks"
      />

      <div class="layout-detail" :class="{ 'mobile-hidden': !mobileDetail }">
        <AnnotationNotesPanel
          :book="selectedBook"
          :notes="notes"
          :total="notesTotal"
          :has-more="notesHasMore"
          :loading="notesLoading"
          :loading-more="notesLoadingMore"
          :error="notesError"
          :counts="counts"
          :imported-count="importedCount"
          :type-filter="typeFilter"
          :exporting="exporting"
          @filter="changeFilter"
          @load-more="loadMoreNotes"
          @export="exportNotes"
          @clear="clearDialog = true"
          @retry="retryNotes"
          @back="mobileDetail = false"
        />
      </div>
    </div>

    <WereadImportDialog
      v-model="importDialog"
      @imported="onImported"
      @view="onViewImported"
    />

    <AppDialog
      v-model="clearDialog"
      type="confirm"
      :title="$t('annotations.clear.title')"
      icon="mdi-delete-sweep-outline"
      color="deep-orange"
      :confirm-dark="true"
      :confirm-text="$t('annotations.clear.confirm')"
      :confirm-loading="clearing"
      :confirm-disabled="clearing"
      :dismiss-disabled="clearing"
      @confirm="doClear"
    >
      <p class="clear-desc">
        {{ $t("annotations.clear.desc", { count: importedCount }) }}
      </p>
    </AppDialog>
  </div>
</template>

<script>
import { useHead } from "#app";
import AppDialog from "~/components/AppDialog.vue";
import AnnotationsBookList from "~/components/AnnotationsBookList.vue";
import AnnotationNotesPanel from "~/components/AnnotationNotesPanel.vue";
import WereadImportDialog from "~/components/WereadImportDialog.vue";
import { errorText } from "~/utils/wereadErrors";

const BOOK_PAGE_SIZE = 100;
const NOTE_PAGE_SIZE = 200;

export default {
  name: "AnnotationsPage",
  components: {
    AppDialog,
    AnnotationsBookList,
    AnnotationNotesPanel,
    WereadImportDialog,
  },
  data() {
    return {
      books: [],
      total: 0,
      hasMore: false,
      loading: false,
      listError: "",
      selectedHash: "",
      notesBook: null,
      notes: [],
      notesTotal: 0,
      notesHasMore: false,
      notesLoading: false,
      notesLoadingMore: false,
      notesError: "",
      counts: { annotation: 0, excerpt: 0, bookmark: 0 },
      importedCount: 0,
      typeFilter: "",
      exporting: false,
      clearing: false,
      clearDialog: false,
      importDialog: false,
      mobileDetail: false,
      pendingSelectHash: "",
      booksSeq: 0,
      notesSeq: 0,
    };
  },
  computed: {
    isMobile() {
      return this.$vuetify?.display?.smAndDown || false;
    },
    selectedBook() {
      if (this.notesBook && this.notesBook.book_hash === this.selectedHash) {
        return this.notesBook;
      }
      return this.books.find((book) => book.book_hash === this.selectedHash) || null;
    },
  },
  mounted() {
    useHead({ title: this.$t("annotations.pageTitle") });
    this.loadBooks(true);
  },
  methods: {
    async loadBooks(reset, keepSelection = true) {
      if (this.loading) return;
      const seq = ++this.booksSeq;
      this.loading = true;
      if (reset) {
        this.listError = "";
      }
      const offset = reset ? 0 : this.books.length;
      try {
        const rsp = await this.$backend(
          `/user/annotations/books?limit=${BOOK_PAGE_SIZE}&offset=${offset}`
        );
        if (seq !== this.booksSeq) return;
        if (rsp.err && rsp.err !== "ok") {
          this.listError = errorText(this, rsp);
          return;
        }
        const incoming = Array.isArray(rsp.books) ? rsp.books : [];
        if (reset) {
          this.books = incoming;
        } else {
          const known = new Set(this.books.map((book) => book.book_hash));
          this.books = this.books.concat(incoming.filter((book) => !known.has(book.book_hash)));
        }
        this.total = rsp.total || this.books.length;
        this.hasMore = !!rsp.has_more;
        this.syncSelectedAfterBooks(reset, keepSelection);
      } catch (err) {
        if (seq !== this.booksSeq) return;
        this.listError = errorText(this, { err: "exception", msg: err?.message });
      } finally {
        if (seq === this.booksSeq) {
          this.loading = false;
        }
      }
    },
    syncSelectedAfterBooks(reset, keepSelection) {
      if (this.pendingSelectHash) {
        const target = this.books.find((book) => book.book_hash === this.pendingSelectHash);
        if (target) {
          this.pendingSelectHash = "";
          this.notesBook = null;
          this.selectedHash = "";
          this.selectBook(target, true);
          return;
        }
        if (!reset) return;
      }
      if (!keepSelection || !this.selectedHash) {
        if (this.isMobile) {
          this.selectedHash = this.selectedHash && this.books.some((b) => b.book_hash === this.selectedHash) ? this.selectedHash : "";
          return;
        }
        if (!this.books.length) {
          this.selectedHash = "";
          this.notesBook = null;
          this.notes = [];
          return;
        }
        if (!this.books.some((book) => book.book_hash === this.selectedHash)) {
          this.selectBook(this.books[0], true);
        }
        return;
      }
      if (!this.books.some((book) => book.book_hash === this.selectedHash)) {
        this.selectedHash = "";
        this.notesBook = null;
        this.notes = [];
        this.mobileDetail = false;
        if (!this.isMobile && this.books.length) {
          this.selectBook(this.books[0], true);
        }
      }
    },
    retryBooks() {
      this.loadBooks(true);
    },
    loadMoreBooks() {
      if (this.hasMore && !this.loading) {
        this.loadBooks(false);
      }
    },
    selectBook(book, force = false) {
      if (!book) return;
      const changed = this.selectedHash !== book.book_hash;
      this.selectedHash = book.book_hash;
      this.notesBook = null;
      if (this.isMobile) {
        this.mobileDetail = true;
      }
      if (!changed && !force) return;
      this.typeFilter = "";
      this.notes = [];
      this.notesTotal = 0;
      this.notesHasMore = false;
      this.counts = { annotation: 0, excerpt: 0, bookmark: 0 };
      this.importedCount = 0;
      this.notesError = "";
      this.loadNotes(true);
    },
    async loadNotes(reset) {
      if (!this.selectedHash) return;
      if (!reset && (this.notesLoading || this.notesLoadingMore || !this.notesHasMore)) return;
      const bookHash = this.selectedHash;
      const seq = ++this.notesSeq;
      if (reset) {
        this.notesLoading = true;
        this.notesError = "";
      } else {
        this.notesLoadingMore = true;
      }
      const offset = reset ? 0 : this.notes.length;
      const params = new URLSearchParams();
      params.set("book_hash", bookHash);
      params.set("limit", String(NOTE_PAGE_SIZE));
      params.set("offset", String(offset));
      if (this.typeFilter) params.set("type", this.typeFilter);
      try {
        const rsp = await this.$backend(`/user/annotations/notes?${params.toString()}`);
        if (seq !== this.notesSeq || bookHash !== this.selectedHash) return;
        if (rsp.err && rsp.err !== "ok") {
          this.notesError = errorText(this, rsp);
          return;
        }
        const incoming = Array.isArray(rsp.notes) ? rsp.notes : [];
        if (reset) {
          this.notes = incoming;
        } else {
          const known = new Set(this.notes.map((note) => note.id));
          this.notes = this.notes.concat(incoming.filter((note) => !known.has(note.id)));
        }
        this.notesBook = rsp.book ? { ...rsp.book, book_hash: bookHash } : null;
        this.notesTotal = rsp.total || 0;
        this.notesHasMore = !!rsp.has_more;
        this.counts = rsp.counts || { annotation: 0, excerpt: 0, bookmark: 0 };
        this.importedCount = rsp.imported_count || 0;
      } catch (err) {
        if (seq !== this.notesSeq) return;
        this.notesError = errorText(this, { err: "exception", msg: err?.message });
      } finally {
        if (seq === this.notesSeq) {
          this.notesLoading = false;
          this.notesLoadingMore = false;
        }
      }
    },
    retryNotes() {
      this.loadNotes(true);
    },
    loadMoreNotes() {
      this.loadNotes(false);
    },
    changeFilter(value) {
      if (this.typeFilter === value) return;
      this.typeFilter = value;
      this.notes = [];
      this.notesTotal = 0;
      this.notesHasMore = false;
      this.notesError = "";
      this.loadNotes(true);
    },
    openImport() {
      this.importDialog = true;
    },
    onImported(result) {
      if (!result || !result.book_hash) return;
      this.pendingSelectHash = result.book_hash;
      this.loadBooks(true, false);
    },
    onViewImported(result) {
      if (result && result.book_hash) {
        this.pendingSelectHash = result.book_hash;
        this.mobileDetail = true;
        this.loadBooks(true, false);
      }
    },
    async exportNotes() {
      if (!this.selectedBook || this.exporting) return;
      this.exporting = true;
      try {
        const params = new URLSearchParams();
        params.set("book_hash", this.selectedHash);
        params.set("format", "json");
        if (this.typeFilter) params.set("type", this.typeFilter);
        const response = await fetch(`/api/user/annotations/export?${params.toString()}`, {
          credentials: "include",
        });
        const contentType = response.headers.get("content-type") || "";
        const disposition = response.headers.get("content-disposition") || "";
        const isAttachment = disposition.toLowerCase().includes("attachment");
        if (!isAttachment) {
          if (contentType.includes("application/json")) {
            const payload = await response.json().catch(() => ({ err: "exception" }));
            this.$alert("error", errorText(this, payload));
          } else {
            this.$alert("error", this.$t("annotations.errors.exportFailed"));
          }
          return;
        }
        if (!response.ok) {
          this.$alert("error", this.$t("annotations.errors.exportFailed"));
          return;
        }
        const blob = await response.blob();
        const filename = this.resolveFilename(
          response.headers.get("content-disposition"),
          `annotations-${this.selectedHash}.json`
        );
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = filename;
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        URL.revokeObjectURL(url);
        this.$alert("success", this.$t("annotations.exportSuccess"));
      } catch (err) {
        this.$alert("error", errorText(this, { err: "exception", msg: err?.message }));
      } finally {
        this.exporting = false;
      }
    },
    resolveFilename(header, fallback) {
      if (!header) return fallback;
      const utf8Match = header.match(/filename\*\s*=\s*UTF-8''([^;]+)/i);
      if (utf8Match && utf8Match[1]) {
        try {
          return decodeURIComponent(utf8Match[1].trim().replace(/^"|"$/g, ""));
        } catch (err) {
          return fallback;
        }
      }
      const asciiMatch = header.match(/filename\s*=\s*"?([^";]+)"?/i);
      return asciiMatch && asciiMatch[1] ? asciiMatch[1].trim() : fallback;
    },
    async doClear() {
      if (this.clearing || !this.selectedHash) return;
      this.clearing = true;
      try {
        const rsp = await this.$backend("/user/weread/clear", {
          method: "POST",
          body: JSON.stringify({ book_hash: this.selectedHash }),
        });
        if (rsp.err && rsp.err !== "ok") {
          this.$alert("error", errorText(this, rsp));
          return;
        }
        this.clearDialog = false;
        this.$alert("success", this.$t("annotations.clear.success", { count: rsp.cleared || 0 }));
        this.notes = [];
        this.notesTotal = 0;
        this.importedCount = 0;
        this.notesHasMore = false;
        this.loadBooks(true, true);
        this.loadNotes(true);
      } catch (err) {
        this.$alert("error", errorText(this, { err: "exception", msg: err?.message }));
      } finally {
        this.clearing = false;
      }
    },
  },
};
</script>

<style scoped>
.annotations-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  max-width: 1200px;
  margin: 0 auto;
  padding: 4px 0 24px;
}

.page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.page-title {
  margin: 0;
  font-size: var(--at-font-2xl);
  font-weight: 600;
  color: var(--at-text-primary);
}

.page-desc {
  margin: 6px 0 0;
  font-size: var(--at-font-sm);
  color: var(--at-text-secondary);
  line-height: var(--at-line-normal);
}

.annotations-layout {
  display: grid;
  grid-template-columns: minmax(300px, 360px) minmax(0, 1fr);
  gap: 20px;
  align-items: start;
}

.layout-list,
.layout-detail {
  min-width: 0;
}

.clear-desc {
  margin: 0;
  font-size: var(--at-font-sm);
  color: var(--at-text-primary);
  line-height: var(--at-line-normal);
}

@media (max-width: 960px) {
  .annotations-layout {
    display: block;
  }

  .mobile-hidden {
    display: none;
  }

  .page-title {
    font-size: var(--at-font-xl);
  }
}
</style>
