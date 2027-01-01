<template>
  <div class="annotations-page">
    <header class="page-head">
      <div class="page-head-text">
        <h1 class="page-title">{{ $t("annotations.pageTitle") }}</h1>
        <p class="page-desc">{{ $t("annotations.pageDesc") }}</p>
      </div>
    </header>

    <AnnotationsBookList
      :books="books"
      :total="total"
      :loading="loading"
      :error="listError"
      :selected-hash="notesDialog ? selectedHash : ''"
      :query="query"
      :page="page"
      :page-size="pageSize"
      :total-pages="totalPages"
      @select="openBook"
      @search="applySearch"
      @page-change="changePage"
      @import="openImport"
      @retry="retryBooks"
    />

    <AppDialog
      v-model="notesDialog"
      type="action"
      :title="$t('annotations.notes.dialogTitle')"
      icon="mdi-note-text-outline"
      max-width="920"
      :persistent="false"
      :dismiss-disabled="clearing"
      hide-footer-button
      scrollable
      dismiss-icon
    >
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
        :show-back="false"
        @filter="changeFilter"
        @load-more="loadMoreNotes"
        @export="exportNotes"
        @clear="clearDialog = true"
        @retry="retryNotes"
        @back="notesDialog = false"
      />
    </AppDialog>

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

const BOOK_PAGE_SIZE = 20;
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
      loading: false,
      listError: "",
      page: 1,
      pageSize: BOOK_PAGE_SIZE,
      query: "",
      notesDialog: false,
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
      booksSeq: 0,
      notesSeq: 0,
    };
  },
  computed: {
    selectedBook() {
      if (this.notesBook && this.notesBook.book_hash === this.selectedHash) {
        return this.notesBook;
      }
      return this.books.find((book) => book.book_hash === this.selectedHash) || null;
    },
    totalPages() {
      return Math.max(1, Math.ceil(this.total / this.pageSize));
    },
  },
  watch: {
    notesDialog(value) {
      if (!value) {
        this.onNotesDialogClosed();
      }
    },
  },
  mounted() {
    useHead({ title: this.$t("annotations.pageTitle") });
    this.loadBooks(1);
  },
  methods: {
    resetNotesState() {
      this.typeFilter = "";
      this.notes = [];
      this.notesTotal = 0;
      this.notesHasMore = false;
      this.notesLoading = false;
      this.notesLoadingMore = false;
      this.notesError = "";
      this.counts = { annotation: 0, excerpt: 0, bookmark: 0 };
      this.importedCount = 0;
    },
    onNotesDialogClosed() {
      this.notesSeq++;
      this.selectedHash = "";
      this.notesBook = null;
      this.clearDialog = false;
      this.resetNotesState();
    },
    async loadBooks(targetPage = 1, options = {}) {
      const seq = ++this.booksSeq;
      const page = Math.max(1, Math.floor(Number(targetPage) || 1));
      this.loading = true;
      this.listError = "";
      if (options.clear) {
        this.books = [];
      }
      const params = new URLSearchParams();
      params.set("limit", String(this.pageSize));
      params.set("offset", String((page - 1) * this.pageSize));
      if (this.query) {
        params.set("query", this.query);
      }
      try {
        const rsp = await this.$backend(`/user/annotations/books?${params.toString()}`);
        if (seq !== this.booksSeq) return;
        if (rsp.err && rsp.err !== "ok") {
          this.listError = errorText(this, rsp);
          return;
        }
        const incoming = Array.isArray(rsp.books) ? rsp.books : [];
        const total = Number(rsp.total) || 0;
        const lastPage = Math.max(1, Math.ceil(total / this.pageSize));
        if (total > 0 && page > lastPage) {
          this.loadBooks(lastPage);
          return;
        }
        this.books = incoming;
        this.total = total;
        this.page = total > 0 ? page : 1;
      } catch (err) {
        if (seq !== this.booksSeq) return;
        this.listError = errorText(this, { err: "exception", msg: err?.message });
      } finally {
        if (seq === this.booksSeq) {
          this.loading = false;
        }
      }
    },
    retryBooks() {
      this.loadBooks(this.page, { clear: !this.books.length });
    },
    changePage(target) {
      if (this.loading) return;
      const page = Math.min(Math.max(1, Math.floor(Number(target) || 1)), this.totalPages);
      if (page === this.page) return;
      this.loadBooks(page);
    },
    applySearch(value) {
      const normalized = String(value || "").trim();
      if (normalized === this.query) return;
      this.query = normalized;
      this.page = 1;
      this.loadBooks(1, { clear: true });
    },
    openBook(book) {
      if (!book || !book.book_hash) return;
      this.selectedHash = book.book_hash;
      this.notesBook = book;
      this.notesDialog = true;
      this.resetNotesState();
      this.loadNotes(true);
    },
    async openBookByHash(bookHash, bookId = null) {
      if (!bookHash) return;
      const known = this.books.find((book) => book.book_hash === bookHash);
      if (known) {
        this.openBook(known);
        return;
      }
      this.selectedHash = bookHash;
      this.notesBook = null;
      this.resetNotesState();
      await this.loadNotes(true);
      if (this.selectedHash !== bookHash) return;
      if (!this.notesBook) {
        this.notesBook = {
          book_hash: bookHash,
          book_id: bookId || null,
          title: "",
          author: "",
          cover: "",
          format: "",
        };
      }
      this.notesDialog = true;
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
        if (rsp.book) {
          this.notesBook = { ...rsp.book, book_hash: bookHash };
        }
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
      this.page = 1;
      this.loadBooks(1);
    },
    onViewImported(result) {
      if (result && result.book_hash) {
        this.openBookByHash(result.book_hash, result.book_id);
      }
    },
    async exportNotes() {
      const bookHash = this.selectedHash;
      if (!bookHash || this.exporting) return;
      const typeFilter = this.typeFilter;
      this.exporting = true;
      try {
        const params = new URLSearchParams();
        params.set("book_hash", bookHash);
        params.set("format", "json");
        if (typeFilter) params.set("type", typeFilter);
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
          `annotations-${bookHash}.json`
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
      const bookHash = this.selectedHash;
      if (this.clearing || !bookHash) return;
      const allNotes =
        (this.counts.annotation || 0) +
        (this.counts.excerpt || 0) +
        (this.counts.bookmark || 0);
      const removesAll = allNotes > 0 && this.importedCount >= allNotes;
      this.clearing = true;
      try {
        const rsp = await this.$backend("/user/weread/clear", {
          method: "POST",
          body: JSON.stringify({ book_hash: bookHash }),
        });
        if (rsp.err && rsp.err !== "ok") {
          this.$alert("error", errorText(this, rsp));
          return;
        }
        this.clearDialog = false;
        this.$alert("success", this.$t("annotations.clear.success", { count: rsp.cleared || 0 }));
        if (removesAll) {
          if (this.selectedHash === bookHash) {
            this.notesDialog = false;
          }
        } else if (this.selectedHash === bookHash) {
          await this.loadNotes(true);
        }
        this.loadBooks(this.page);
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

.clear-desc {
  margin: 0;
  font-size: var(--at-font-sm);
  color: var(--at-text-primary);
  line-height: var(--at-line-normal);
}

@media (max-width: 960px) {
  .page-title {
    font-size: var(--at-font-xl);
  }
}
</style>
