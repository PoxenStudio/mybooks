<template>
  <section class="notes-panel">
    <div v-if="!book" class="state-box">
      <v-icon size="40" class="state-icon">mdi-book-multiple-outline</v-icon>
      <p class="state-title">{{ $t("annotations.notes.noBookTitle") }}</p>
      <p class="state-desc">{{ $t("annotations.notes.noBookDesc") }}</p>
    </div>

    <template v-else>
      <div class="notes-head">
        <div class="notes-head-main">
          <button v-if="showBack" type="button" class="back-btn" @click="$emit('back')">
            <v-icon size="18">mdi-chevron-left</v-icon>
            <span>{{ $t("annotations.notes.backToList") }}</span>
          </button>
          <div class="notes-cover-wrap">
            <v-img
              v-if="book.cover && !coverFailed"
              :src="book.cover"
              :alt="book.title || $t('annotations.books.untitled')"
              class="notes-cover"
              cover
              @error="coverFailed = true"
            ></v-img>
            <div v-else class="notes-cover-placeholder" aria-hidden="true">
              <v-icon size="26">mdi-book-open-page-variant-outline</v-icon>
            </div>
          </div>
          <div class="notes-book-meta">
            <h2 class="notes-book-title">{{ book.title || $t("annotations.books.untitled") }}</h2>
            <p class="notes-book-author">{{ book.author || $t("annotations.books.unknownAuthor") }}</p>
            <p class="notes-book-stats">
              {{ $t("annotations.notes.total", { total }) }}
              <span v-if="book.format"> · {{ book.format }}</span>
            </p>
          </div>
        </div>
        <div class="notes-actions">
          <v-btn
            variant="tonal"
            color="primary"
            size="small"
            prepend-icon="mdi-download"
            :loading="exporting"
            :disabled="exporting || loading || !notes.length"
            @click="$emit('export')"
          >
            {{ $t("annotations.notes.exportJson") }}
          </v-btn>
          <v-menu v-if="importedCount > 0" location="bottom end">
            <template #activator="{ props }">
              <v-btn
                v-bind="props"
                icon
                variant="text"
                size="small"
                :aria-label="$t('annotations.notes.moreActions')"
              >
                <v-icon>mdi-dots-vertical</v-icon>
              </v-btn>
            </template>
            <v-list density="compact">
              <v-list-item @click="$emit('clear')">
                <v-list-item-title class="text-error">
                  {{ $t("annotations.notes.clearWeread") }}
                </v-list-item-title>
              </v-list-item>
            </v-list>
          </v-menu>
        </div>
      </div>

      <div class="filter-row" role="group" :aria-label="$t('annotations.notes.filterLabel')">
        <button
          v-for="item in filterOptions"
          :key="item.value"
          type="button"
          class="filter-chip"
          :class="{ active: typeFilter === item.value }"
          :aria-pressed="typeFilter === item.value ? 'true' : 'false'"
          @click="$emit('filter', item.value)"
        >
          {{ item.label }}
          <span class="filter-count">{{ item.count }}</span>
        </button>
      </div>

      <div v-if="importedCount > 0" class="weread-tip">
        <v-icon size="16">mdi-information-outline</v-icon>
        <span>{{ $t("annotations.notes.importedTip", { count: importedCount }) }}</span>
      </div>

      <div v-if="loading && !notes.length" class="skeleton-list" aria-busy="true">
        <div v-for="n in 3" :key="n" class="skeleton-note">
          <div class="skeleton-line skeleton-line-short"></div>
          <div class="skeleton-line"></div>
          <div class="skeleton-line"></div>
        </div>
      </div>

      <div v-else-if="error && !notes.length" class="state-box">
        <v-icon size="36" color="error" class="state-icon">mdi-alert-circle-outline</v-icon>
        <p class="state-title">{{ $t("annotations.notes.errorTitle") }}</p>
        <p class="state-desc">{{ error }}</p>
        <v-btn variant="tonal" color="primary" size="small" @click="$emit('retry')">
          {{ $t("annotations.books.retry") }}
        </v-btn>
      </div>

      <div v-else-if="!notes.length" class="state-box">
        <v-icon size="36" class="state-icon">mdi-note-text-outline</v-icon>
        <p class="state-title">{{ $t("annotations.notes.emptyTitle") }}</p>
        <p class="state-desc">
          {{ typeFilter ? $t("annotations.notes.emptyFilterDesc") : $t("annotations.notes.emptyDesc") }}
        </p>
        <v-btn
          v-if="typeFilter"
          variant="tonal"
          color="primary"
          size="small"
          @click="$emit('filter', '')"
        >
          {{ $t("annotations.notes.showAll") }}
        </v-btn>
      </div>

      <div v-else class="note-list">
        <article
          v-for="note in notes"
          :key="note.id"
          class="note-card"
          :class="'color-' + (note.color || 'yellow')"
        >
          <span class="note-dot" aria-hidden="true"></span>
          <div class="note-body">
            <div class="note-meta">
              <v-chip size="x-small" variant="tonal">{{ typeLabel(note.type) }}</v-chip>
              <span v-if="note.chapter_hint" class="note-chapter">{{ note.chapter_hint }}</span>
              <v-chip v-if="note.from_weread" size="x-small" variant="tonal" color="primary">
                {{ $t("annotations.notes.fromWeread") }}
              </v-chip>
              <span class="note-time">{{ formatTime(note.created_at) }}</span>
            </div>
            <blockquote v-if="note.quote" class="note-quote">{{ note.quote }}</blockquote>
            <p v-if="note.note" class="note-thought">{{ note.note }}</p>
            <p v-if="!note.quote && !note.note" class="note-placeholder">
              {{ $t("annotations.notes.bookmarkPlaceholder") }}
            </p>
          </div>
        </article>

        <div class="list-footer">
          <v-btn
            v-if="hasMore"
            variant="text"
            block
            size="small"
            :loading="loadingMore"
            :disabled="loadingMore || loading"
            @click="$emit('load-more')"
          >
            {{ $t("annotations.notes.loadMore") }}
          </v-btn>
          <p v-if="error" class="inline-error">{{ error }}</p>
        </div>
      </div>
    </template>
  </section>
</template>

<script>
const TYPE_LABELS = {
  annotation: "annotations.type.annotation",
  excerpt: "annotations.type.excerpt",
  bookmark: "annotations.type.bookmark",
};

export default {
  name: "AnnotationNotesPanel",
  props: {
    book: { type: Object, default: null },
    notes: { type: Array, default: () => [] },
    total: { type: Number, default: 0 },
    hasMore: { type: Boolean, default: false },
    loading: { type: Boolean, default: false },
    loadingMore: { type: Boolean, default: false },
    error: { type: String, default: "" },
    counts: { type: Object, default: () => ({ annotation: 0, excerpt: 0, bookmark: 0 }) },
    importedCount: { type: Number, default: 0 },
    typeFilter: { type: String, default: "" },
    exporting: { type: Boolean, default: false },
    showBack: { type: Boolean, default: true },
  },
  emits: ["filter", "load-more", "export", "clear", "retry", "back"],
  data() {
    return {
      coverFailed: false,
    };
  },
  watch: {
    "book.book_hash"() {
      this.coverFailed = false;
    },
  },
  computed: {
    filterOptions() {
      const all = (this.counts.annotation || 0) + (this.counts.excerpt || 0) + (this.counts.bookmark || 0);
      return [
        { value: "", label: this.$t("annotations.notes.filterAll"), count: all },
        { value: "annotation", label: this.$t("annotations.type.annotation"), count: this.counts.annotation || 0 },
        { value: "excerpt", label: this.$t("annotations.type.excerpt"), count: this.counts.excerpt || 0 },
        { value: "bookmark", label: this.$t("annotations.type.bookmark"), count: this.counts.bookmark || 0 },
      ];
    },
  },
  methods: {
    typeLabel(type) {
      return this.$t(TYPE_LABELS[type] || "annotations.type.annotation");
    },
    formatTime(ms) {
      if (!ms) return "";
      const date = new Date(ms);
      if (Number.isNaN(date.getTime())) return "";
      return new Intl.DateTimeFormat(undefined, {
        year: "numeric",
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      }).format(date);
    },
  },
};
</script>

<style scoped>
.notes-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}

.notes-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.notes-head-main {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  min-width: 0;
  flex: 1 1 320px;
}

.back-btn {
  display: none;
  align-items: center;
  gap: 2px;
  padding: 4px 8px 4px 4px;
  min-height: 40px;
  border: 1px solid var(--at-border);
  border-radius: var(--at-radius-sm);
  background: var(--at-bg-surface);
  color: var(--at-text-primary);
  font-size: var(--at-font-sm);
  cursor: pointer;
}

.back-btn:focus-visible {
  outline: 2px solid var(--at-color-primary);
  outline-offset: 2px;
}

.notes-cover-wrap {
  flex: 0 0 auto;
  width: 56px;
  height: 80px;
  border-radius: var(--at-radius-sm);
  overflow: hidden;
  background: var(--at-bg-page);
}

.notes-cover,
.notes-cover-placeholder {
  width: 100%;
  height: 100%;
}

.notes-cover-placeholder {
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--at-text-secondary);
}

.notes-book-meta {
  min-width: 0;
}

.notes-book-title {
  margin: 0;
  font-size: var(--at-font-lg);
  font-weight: 600;
  color: var(--at-text-primary);
  overflow-wrap: anywhere;
}

.notes-book-author,
.notes-book-stats {
  margin: 4px 0 0;
  font-size: var(--at-font-sm);
  color: var(--at-text-secondary);
}

.notes-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}

.filter-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.filter-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 40px;
  padding: 4px 12px;
  border: 1px solid var(--at-border);
  border-radius: 999px;
  background: var(--at-bg-surface);
  color: var(--at-text-secondary);
  font-size: var(--at-font-sm);
  cursor: pointer;
}

.filter-chip:hover {
  border-color: var(--at-color-primary);
}

.filter-chip:focus-visible {
  outline: 2px solid var(--at-color-primary);
  outline-offset: 2px;
}

.filter-chip.active {
  border-color: var(--at-color-primary);
  background: color-mix(in srgb, var(--at-color-primary) 10%, var(--at-bg-surface));
  color: var(--at-color-primary);
  font-weight: 600;
}

.filter-count {
  font-size: var(--at-font-xs);
  opacity: 0.8;
}

.weread-tip {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 10px;
  border-radius: var(--at-radius-sm);
  background: color-mix(in srgb, var(--at-color-info) 10%, var(--at-bg-surface));
  color: var(--at-text-secondary);
  font-size: var(--at-font-xs);
}

.note-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.note-card {
  position: relative;
  display: flex;
  gap: 10px;
  padding: 12px 14px;
  background: var(--at-bg-surface);
  border: 1px solid var(--at-border);
  border-radius: var(--at-radius-md);
  overflow: hidden;
}

.note-dot {
  flex: 0 0 8px;
  width: 8px;
  height: 8px;
  margin-top: 6px;
  border-radius: 50%;
  background: var(--note-color, var(--at-color-warning));
}

.note-card.color-yellow {
  --note-color: #f9a825;
}

.note-card.color-blue {
  --note-color: #1976d2;
}

.note-card.color-green {
  --note-color: #2e7d32;
}

.note-card.color-red {
  --note-color: #c62828;
}

.note-card.color-purple {
  --note-color: #6a1b9a;
}

.note-card.color-orange {
  --note-color: #ef6c00;
}

.note-body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.note-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: var(--at-font-xs);
  color: var(--at-text-secondary);
}

.note-chapter {
  font-weight: 600;
  color: var(--at-text-secondary);
}

.note-time {
  margin-left: auto;
  color: var(--at-text-secondary);
  white-space: nowrap;
}

.note-quote {
  margin: 0;
  padding: 8px 12px;
  border-radius: var(--at-radius-sm);
  background: var(--at-bg-page);
  color: var(--at-text-primary);
  font-size: var(--at-font-sm);
  line-height: var(--at-line-normal);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.note-thought {
  margin: 0;
  color: var(--at-text-primary);
  font-size: var(--at-font-md);
  line-height: var(--at-line-normal);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.note-placeholder {
  margin: 0;
  color: var(--at-text-secondary);
  font-size: var(--at-font-sm);
}

.list-footer {
  display: flex;
  flex-direction: column;
  gap: 8px;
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
  padding: 56px 20px;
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

.skeleton-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.skeleton-note {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 14px;
  border: 1px solid var(--at-border);
  border-radius: var(--at-radius-md);
  background: var(--at-bg-surface);
}

.skeleton-line {
  height: 12px;
  border-radius: var(--at-radius-sm);
  background: var(--at-bg-page);
}

.skeleton-line-short {
  width: 35%;
}

@media (max-width: 960px) {
  .back-btn {
    display: inline-flex;
  }

  .notes-head {
    flex-direction: column;
  }

  .notes-head-main {
    flex: 0 1 auto;
    width: 100%;
  }

  .notes-actions {
    width: 100%;
  }

  .notes-actions > .v-btn:first-child {
    flex: 1;
  }
}
</style>
