<template>
  <section class="book-list-panel">
    <div class="panel-head">
      <div>
        <h2 class="panel-title">{{ $t("annotations.books.title") }}</h2>
        <p class="panel-subtitle">
          {{ $t("annotations.books.total", { total }) }}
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

    <div v-if="loading && !books.length" class="skeleton-list" aria-busy="true">
      <div v-for="n in 4" :key="n" class="skeleton-row">
        <div class="skeleton-cover"></div>
        <div class="skeleton-lines">
          <div class="skeleton-line skeleton-line-title"></div>
          <div class="skeleton-line skeleton-line-author"></div>
          <div class="skeleton-line skeleton-line-stats"></div>
        </div>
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

    <div v-else class="book-rows">
      <button
        v-for="book in books"
        :key="book.book_hash"
        type="button"
        class="book-row"
        :class="{ selected: book.book_hash === selectedHash }"
        :aria-current="book.book_hash === selectedHash ? 'true' : undefined"
        @click="$emit('select', book)"
      >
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
            <v-icon size="24">mdi-book-open-page-variant-outline</v-icon>
          </div>
        </div>
        <div class="book-meta">
          <div class="book-title-line">
            <span class="book-title">{{ book.title || $t("annotations.books.untitled") }}</span>
            <v-chip v-if="book.format" size="x-small" variant="tonal">{{ book.format }}</v-chip>
          </div>
          <div class="book-author">{{ book.author || $t("annotations.books.unknownAuthor") }}</div>
          <div class="book-stats">
            {{ $t("annotations.books.stats", { annotation: book.counts.annotation || 0, excerpt: book.counts.excerpt || 0, bookmark: book.counts.bookmark || 0 }) }}
          </div>
          <div class="book-latest">{{ latestText(book.latest_at) }}</div>
        </div>
      </button>

      <div class="list-footer">
        <v-btn
          v-if="hasMore"
          variant="text"
          block
          size="small"
          :loading="loading"
          :disabled="loading"
          @click="$emit('load-more')"
        >
          {{ $t("annotations.books.loadMore") }}
        </v-btn>
        <p v-if="error" class="inline-error">{{ error }}</p>
      </div>
    </div>
  </section>
</template>

<script>
export default {
  name: "AnnotationsBookList",
  props: {
    books: { type: Array, default: () => [] },
    total: { type: Number, default: 0 },
    hasMore: { type: Boolean, default: false },
    loading: { type: Boolean, default: false },
    error: { type: String, default: "" },
    selectedHash: { type: String, default: "" },
  },
  emits: ["select", "load-more", "import", "retry"],
  data() {
    return {
      failedCovers: {},
    };
  },
  methods: {
    markCoverFailed(bookHash) {
      this.failedCovers = { ...this.failedCovers, [bookHash]: true };
    },
    latestText(ms) {
      if (!ms) return "";
      const date = new Date(ms);
      if (Number.isNaN(date.getTime())) return "";
      return this.$t("annotations.books.latestAt", {
        time: new Intl.DateTimeFormat(undefined, {
          month: "short",
          day: "numeric",
          hour: "2-digit",
          minute: "2-digit",
        }).format(date),
      });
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
}

.book-rows {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.book-row {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  width: 100%;
  padding: 10px 12px;
  text-align: left;
  color: inherit;
  background: var(--at-bg-surface);
  border: 1px solid var(--at-border);
  border-radius: var(--at-radius-md);
  cursor: pointer;
  transition: border-color 0.15s ease, box-shadow 0.15s ease, background-color 0.15s ease;
}

.book-row:hover {
  border-color: var(--at-color-primary);
}

.book-row:focus-visible {
  outline: 2px solid var(--at-color-primary);
  outline-offset: 2px;
}

.book-row.selected {
  border-color: var(--at-color-primary);
  box-shadow: var(--at-shadow-panel);
  background: color-mix(in srgb, var(--at-color-primary) 6%, var(--at-bg-surface));
}

.book-cover-wrap {
  flex: 0 0 auto;
  width: 48px;
  height: 68px;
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
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.book-title-line {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.book-title {
  font-size: var(--at-font-md);
  font-weight: 600;
  color: var(--at-text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.book-author,
.book-stats,
.book-latest {
  font-size: var(--at-font-xs);
  color: var(--at-text-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.book-latest {
  color: var(--at-text-secondary);
}

.list-footer {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 4px;
}

.inline-error {
  margin: 0;
  font-size: var(--at-font-xs);
  color: color-mix(in srgb, var(--at-color-danger) 65%, var(--at-text-primary));
}

.state-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: 8px;
  padding: 40px 20px;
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
  max-width: 300px;
  font-size: var(--at-font-sm);
  color: var(--at-text-secondary);
  line-height: var(--at-line-normal);
}

.skeleton-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.skeleton-row {
  display: flex;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid var(--at-border);
  border-radius: var(--at-radius-md);
  background: var(--at-bg-surface);
}

.skeleton-cover {
  width: 48px;
  height: 68px;
  border-radius: var(--at-radius-sm);
  background: var(--at-bg-page);
}

.skeleton-lines {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 4px;
}

.skeleton-line {
  height: 12px;
  border-radius: var(--at-radius-sm);
  background: var(--at-bg-page);
}

.skeleton-line-title {
  width: 60%;
}

.skeleton-line-author {
  width: 40%;
}

.skeleton-line-stats {
  width: 75%;
}

@media (max-width: 960px) {
  .panel-head {
    align-items: stretch;
  }

  .panel-head > .v-btn {
    width: 100%;
  }
}
</style>
