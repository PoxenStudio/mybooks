<template>
  <section class="book-list-panel">
    <div class="panel-head">
      <div>
        <h2 class="panel-title">{{ $t("annotations.books.title") }}</h2>
        <p class="panel-subtitle">
          {{
            query
              ? $t("annotations.books.filteredTotal", { total })
              : $t("annotations.books.total", { total })
          }}
        </p>
      </div>
      <v-btn
        color="primary"
        size="small"
        prepend-icon="mdi-notebook-plus-outline"
        :disabled="loading"
        @click="$emit('import')"
      >
        {{ $t("annotations.importFromWeread") }}
      </v-btn>
    </div>

    <div class="toolbar">
      <v-text-field
        v-model="searchText"
        class="search-field"
        :placeholder="$t('annotations.books.searchPlaceholder')"
        :aria-label="$t('annotations.books.searchPlaceholder')"
        prepend-inner-icon="mdi-magnify"
        density="compact"
        variant="outlined"
        hide-details
        clearable
        :maxlength="100"
        @update:model-value="onSearchInput"
        @keydown.enter.prevent="applySearchNow"
      ></v-text-field>
    </div>

    <v-progress-linear
      v-if="loading && books.length"
      indeterminate
      color="primary"
      height="2"
      class="loading-bar"
    ></v-progress-linear>

    <div v-if="loading && !books.length" class="table-card skeleton-table" aria-busy="true">
      <div v-for="n in 5" :key="n" class="skeleton-row">
        <div class="skeleton-cover"></div>
        <div class="skeleton-lines">
          <div class="skeleton-line skeleton-line-title"></div>
          <div class="skeleton-line skeleton-line-author"></div>
        </div>
        <div class="skeleton-line skeleton-line-stats"></div>
        <div class="skeleton-line skeleton-line-action"></div>
      </div>
    </div>

    <div v-else-if="error && !books.length" class="state-box">
      <v-icon size="36" color="error" class="state-icon">mdi-alert-circle-outline</v-icon>
      <p class="state-title">{{ $t("annotations.books.errorTitle") }}</p>
      <p class="state-desc">{{ error }}</p>
      <v-btn variant="tonal" color="primary" size="small" @click="$emit('retry')">
        {{ $t("annotations.books.retry") }}
      </v-btn>
    </div>

    <div v-else-if="!books.length && query" class="state-box">
      <v-icon size="36" class="state-icon">mdi-book-search-outline</v-icon>
      <p class="state-title">{{ $t("annotations.books.filterEmptyTitle") }}</p>
      <p class="state-desc">{{ $t("annotations.books.filterEmptyDesc") }}</p>
      <v-btn variant="tonal" color="primary" size="small" @click="clearSearch">
        {{ $t("annotations.books.clearFilter") }}
      </v-btn>
    </div>

    <div v-else-if="!books.length" class="state-box">
      <v-icon size="36" class="state-icon">mdi-note-text-outline</v-icon>
      <p class="state-title">{{ $t("annotations.books.emptyTitle") }}</p>
      <p class="state-desc">{{ $t("annotations.books.emptyDesc") }}</p>
      <v-btn
        variant="tonal"
        color="primary"
        size="small"
        prepend-icon="mdi-notebook-plus-outline"
        @click="$emit('import')"
      >
        {{ $t("annotations.importFromWeread") }}
      </v-btn>
    </div>

    <template v-else>
      <div class="table-card">
        <div class="table-wrap">
          <table class="books-table">
            <thead>
              <tr>
                <th scope="col">{{ $t("annotations.books.columns.book") }}</th>
                <th scope="col">{{ $t("annotations.books.columns.stats") }}</th>
                <th scope="col" class="col-updated">{{ $t("annotations.books.columns.updated") }}</th>
                <th scope="col" class="col-actions">{{ $t("annotations.books.columns.actions") }}</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="book in books"
                :key="book.book_hash"
                class="book-row"
                :class="{ selected: book.book_hash === selectedHash }"
                tabindex="0"
                :aria-label="$t('annotations.books.openBook', { title: book.title })"
                @click="$emit('select', book)"
                @keydown.enter.prevent="$emit('select', book)"
                @keydown.space.prevent="$emit('select', book)"
              >
                <td>
                  <div class="book-cell">
                    <div class="book-cover-wrap">
                      <v-img
                        v-if="book.cover && !failedCovers[book.book_hash]"
                        :src="book.cover"
                        :alt="book.title || $t('annotations.books.untitled')"
                        class="book-cover"
                        cover
                        @error="markCoverFailed(book.book_hash)"
                      ></v-img>
                      <div v-else class="book-cover-placeholder" aria-hidden="true">
                        <v-icon size="20">mdi-book-open-page-variant-outline</v-icon>
                      </div>
                    </div>
                    <div class="book-meta">
                      <div class="book-title-line">
                        <span class="book-title" :title="book.title">
                          {{ book.title || $t("annotations.books.untitled") }}
                        </span>
                        <v-chip v-if="book.format" size="x-small" variant="tonal">
                          {{ book.format }}
                        </v-chip>
                      </div>
                      <div class="book-author">
                        {{ book.author || $t("annotations.books.unknownAuthor") }}
                      </div>
                    </div>
                  </div>
                </td>
                <td>
                  <div class="stat-group">
                    <span class="stat">
                      <span class="stat-label">{{ $t("annotations.type.annotation") }}</span>
                      <span class="stat-value">{{ book.counts?.annotation || 0 }}</span>
                    </span>
                    <span class="stat">
                      <span class="stat-label">{{ $t("annotations.type.excerpt") }}</span>
                      <span class="stat-value">{{ book.counts?.excerpt || 0 }}</span>
                    </span>
                    <span class="stat">
                      <span class="stat-label">{{ $t("annotations.type.bookmark") }}</span>
                      <span class="stat-value">{{ book.counts?.bookmark || 0 }}</span>
                    </span>
                  </div>
                </td>
                <td class="col-updated">
                  <span class="book-latest">{{ latestText(book.latest_at) }}</span>
                </td>
                <td class="col-actions">
                  <v-btn
                    variant="text"
                    color="primary"
                    size="small"
                    class="view-btn"
                    :aria-label="$t('annotations.books.openBook', { title: book.title })"
                    @click.stop="$emit('select', book)"
                  >
                    {{ $t("annotations.books.viewNotes") }}
                    <v-icon end size="16">mdi-chevron-right</v-icon>
                  </v-btn>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <p v-if="error" class="inline-error">{{ error }}</p>

      <div class="pagination">
        <span class="pagination-summary">
          {{ $t("annotations.books.pageSummary", { page, pages: totalPages }) }}
        </span>
        <div class="pagination-controls">
          <v-btn
            variant="tonal"
            color="primary"
            size="small"
            prepend-icon="mdi-chevron-left"
            :disabled="loading || page <= 1"
            @click="$emit('page-change', page - 1)"
          >
            {{ $t("annotations.books.prevPage") }}
          </v-btn>
          <div class="page-jump">
            <v-text-field
              v-model="pageInput"
              class="page-input"
              type="text"
              inputmode="numeric"
              :aria-label="$t('annotations.books.pageInputLabel')"
              density="compact"
              variant="outlined"
              hide-details
              :disabled="loading || totalPages <= 1"
              @keydown.enter.prevent="commitPage"
            ></v-text-field>
            <span class="page-total">/ {{ totalPages }}</span>
            <v-btn
              variant="tonal"
              color="primary"
              size="small"
              :disabled="loading || totalPages <= 1"
              @click="commitPage"
            >
              {{ $t("annotations.books.jumpPage") }}
            </v-btn>
          </div>
          <v-btn
            variant="tonal"
            color="primary"
            size="small"
            append-icon="mdi-chevron-right"
            :disabled="loading || page >= totalPages"
            @click="$emit('page-change', page + 1)"
          >
            {{ $t("annotations.books.nextPage") }}
          </v-btn>
        </div>
      </div>
    </template>
  </section>
</template>

<script>
export default {
  name: "AnnotationsBookList",
  props: {
    books: { type: Array, default: () => [] },
    total: { type: Number, default: 0 },
    loading: { type: Boolean, default: false },
    error: { type: String, default: "" },
    selectedHash: { type: String, default: "" },
    query: { type: String, default: "" },
    page: { type: Number, default: 1 },
    pageSize: { type: Number, default: 20 },
    totalPages: { type: Number, default: 1 },
  },
  emits: ["select", "search", "page-change", "import", "retry"],
  data() {
    return {
      failedCovers: {},
      searchText: this.query,
      pageInput: String(this.page),
      searchTimer: null,
    };
  },
  watch: {
    query(value) {
      const normalized = value || "";
      if (this.searchText.trim() !== normalized) {
        this.searchText = normalized;
      }
    },
    page(value) {
      this.pageInput = String(value);
    },
    loading(value) {
      if (!value) {
        this.pageInput = String(this.page);
      }
    },
  },
  beforeUnmount() {
    clearTimeout(this.searchTimer);
  },
  methods: {
    markCoverFailed(bookHash) {
      this.failedCovers = { ...this.failedCovers, [bookHash]: true };
    },
    latestText(ms) {
      if (!ms) return "—";
      const date = new Date(ms);
      if (Number.isNaN(date.getTime())) return "—";
      return new Intl.DateTimeFormat(undefined, {
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      }).format(date);
    },
    onSearchInput(value) {
      this.searchText = value || "";
      clearTimeout(this.searchTimer);
      this.searchTimer = setTimeout(() => {
        this.emitSearch();
      }, 350);
    },
    applySearchNow() {
      clearTimeout(this.searchTimer);
      this.emitSearch();
    },
    emitSearch() {
      const value = this.searchText.trim();
      if (value === (this.query || "")) return;
      this.$emit("search", value);
    },
    clearSearch() {
      clearTimeout(this.searchTimer);
      const hadQuery = !!this.query;
      this.searchText = "";
      if (hadQuery) {
        this.$emit("search", "");
      }
    },
    commitPage() {
      const raw = String(this.pageInput ?? "").trim();
      const value = Number(raw);
      if (!raw || !Number.isInteger(value)) {
        this.pageInput = String(this.page);
        return;
      }
      const target = Math.min(Math.max(value, 1), Math.max(1, this.totalPages));
      if (target === this.page) {
        this.pageInput = String(this.page);
        return;
      }
      this.pageInput = String(target);
      this.$emit("page-change", target);
    },
  },
};
</script>

<style scoped>
.book-list-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}

.panel-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.panel-title {
  margin: 0;
  font-size: var(--at-font-lg);
  font-weight: 600;
  color: var(--at-text-primary);
}

.panel-subtitle {
  margin: 4px 0 0;
  font-size: var(--at-font-xs);
  color: var(--at-text-secondary);
  font-variant-numeric: tabular-nums;
}

.toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
}

.search-field {
  max-width: 360px;
  flex: 1 1 240px;
}

.loading-bar {
  border-radius: 999px;
}

.table-card {
  border: 1px solid var(--at-border);
  border-radius: var(--at-radius-md);
  background: var(--at-bg-surface);
  overflow: hidden;
}

.table-wrap {
  overflow-x: auto;
}

.books-table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--at-font-sm);
}

.books-table th {
  padding: 10px 14px;
  text-align: left;
  font-size: var(--at-font-xs);
  font-weight: 600;
  color: var(--at-text-secondary);
  background: var(--at-bg-page);
  border-bottom: 1px solid var(--at-border);
  white-space: nowrap;
}

.books-table td {
  padding: 12px 14px;
  vertical-align: middle;
  border-bottom: 1px solid var(--at-border);
  color: var(--at-text-primary);
}

.books-table tbody tr:last-child td {
  border-bottom: none;
}

.book-row {
  cursor: pointer;
  transition: background-color 0.15s ease;
}

.book-row:hover {
  background: color-mix(in srgb, var(--at-color-primary) 5%, var(--at-bg-surface));
}

.book-row:focus-visible {
  outline: 2px solid var(--at-color-primary);
  outline-offset: -2px;
}

.book-row.selected {
  background: color-mix(in srgb, var(--at-color-primary) 7%, var(--at-bg-surface));
}

.book-cell {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.book-cover-wrap {
  flex: 0 0 auto;
  width: 36px;
  height: 48px;
  border-radius: var(--at-radius-sm);
  overflow: hidden;
  background: var(--at-bg-page);
}

.book-cover,
.book-cover-placeholder {
  width: 100%;
  height: 100%;
}

.book-cover-placeholder {
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--at-text-secondary);
}

.book-meta {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.book-title-line {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.book-title {
  max-width: 340px;
  font-size: var(--at-font-sm);
  font-weight: 600;
  color: var(--at-text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.book-author {
  font-size: var(--at-font-xs);
  color: var(--at-text-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.stat-group {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}

.stat {
  display: inline-flex;
  align-items: baseline;
  gap: 4px;
  white-space: nowrap;
}

.stat-label {
  font-size: var(--at-font-xs);
  color: var(--at-text-secondary);
}

.stat-value {
  font-size: var(--at-font-sm);
  font-weight: 600;
  color: var(--at-text-primary);
  font-variant-numeric: tabular-nums;
}

.book-latest {
  font-size: var(--at-font-xs);
  color: var(--at-text-secondary);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.col-updated {
  width: 150px;
}

.col-actions {
  width: 110px;
  text-align: right;
}

.books-table th.col-actions {
  text-align: right;
}

.view-btn {
  letter-spacing: 0;
}

.inline-error {
  margin: 0;
  font-size: var(--at-font-xs);
  color: color-mix(in srgb, var(--at-color-danger) 65%, var(--at-text-primary));
}

.pagination {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding-top: 2px;
}

.pagination-summary {
  font-size: var(--at-font-xs);
  color: var(--at-text-secondary);
  font-variant-numeric: tabular-nums;
}

.pagination-controls {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.pagination-controls :deep(.v-btn--disabled) {
  opacity: 0.65;
}

.pagination-controls :deep(.v-btn--disabled .v-btn__content),
.pagination-controls :deep(.v-btn--disabled .v-icon) {
  color: var(--at-text-secondary) !important;
}

.page-jump {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.page-input {
  flex: 0 0 76px;
  width: 76px;
}

.page-input :deep(input) {
  text-align: center;
  font-variant-numeric: tabular-nums;
}

.page-total {
  font-size: var(--at-font-xs);
  color: var(--at-text-secondary);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.state-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: 8px;
  padding: 48px 20px;
  background: var(--at-bg-surface);
  border: 1px dashed var(--at-border);
  border-radius: var(--at-radius-md);
}

.state-icon {
  color: var(--at-text-secondary);
}

.state-title {
  margin: 0;
  font-size: var(--at-font-md);
  font-weight: 600;
  color: var(--at-text-primary);
}

.state-desc {
  margin: 0;
  max-width: 320px;
  font-size: var(--at-font-sm);
  color: var(--at-text-secondary);
  line-height: var(--at-line-normal);
}

.skeleton-table {
  display: flex;
  flex-direction: column;
}

.skeleton-row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 14px;
  border-bottom: 1px solid var(--at-border);
}

.skeleton-row:last-child {
  border-bottom: none;
}

.skeleton-cover {
  flex: 0 0 36px;
  width: 36px;
  height: 48px;
  border-radius: var(--at-radius-sm);
  background: var(--at-bg-page);
}

.skeleton-lines {
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.skeleton-line {
  height: 12px;
  border-radius: var(--at-radius-sm);
  background: var(--at-bg-page);
}

.skeleton-line-title {
  width: 55%;
}

.skeleton-line-author {
  width: 32%;
}

.skeleton-line-stats {
  flex: 0 0 140px;
  width: 140px;
}

.skeleton-line-action {
  flex: 0 0 56px;
  width: 56px;
}

@media (max-width: 960px) {
  .panel-head {
    align-items: stretch;
  }

  .panel-head > .v-btn {
    width: 100%;
  }

  .search-field {
    max-width: none;
  }
}

@media (max-width: 720px) {
  .col-updated,
  .col-actions {
    display: none;
  }

  .books-table th,
  .books-table td {
    padding: 10px 8px;
  }

  .books-table th:first-child,
  .books-table td:first-child {
    padding-left: 12px;
  }

  .books-table th:last-child,
  .books-table td:last-child {
    padding-right: 12px;
  }

  .book-title {
    max-width: 150px;
  }

  .book-cover-wrap {
    width: 30px;
    height: 40px;
  }

  .stat-group {
    flex-direction: column;
    align-items: flex-start;
    gap: 2px;
  }

  .view-btn {
    padding: 0 6px;
  }

  .pagination {
    flex-direction: column;
    align-items: stretch;
  }

  .pagination-controls {
    justify-content: space-between;
  }

  .page-jump {
    order: 3;
    width: 100%;
    justify-content: center;
    padding-top: 2px;
  }

  .skeleton-line-stats,
  .skeleton-line-action {
    display: none;
  }
}
</style>
