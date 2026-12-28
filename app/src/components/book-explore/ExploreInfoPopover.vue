<template>
  <div class="explore-info" :style="style" role="dialog" aria-modal="false">
    <div class="explore-info-head">
      <img v-if="cover" :src="cover" class="explore-info-cover" alt="" />
      <div class="explore-info-heading">
        <div class="explore-info-title">{{ title }}</div>
        <div v-if="author" class="explore-info-author">{{ author }}</div>
      </div>
    </div>
    <div v-if="loading && !hasData" class="explore-info-state">
      {{ $t("book.explore.loading") }}
    </div>
    <div v-if="error" class="explore-info-state explore-info-state--error">
      <span>{{ errorMessage || $t("book.explore.loadFailed") }}</span>
      <button v-if="retryable" type="button" class="explore-info-retry" @click="$emit('retry')">
        {{ $t("book.explore.retry") }}
      </button>
    </div>
    <template v-if="hasData">
      <dl v-if="rows.length" class="explore-info-rows">
        <template v-for="row in rows" :key="row.key">
          <dt>{{ row.label }}</dt>
          <dd>{{ row.value }}</dd>
        </template>
      </dl>
      <div v-if="formatList.length" class="explore-info-section">
        <div class="explore-info-section-title">{{ $t("book.explore.info.formats") }}</div>
        <div v-for="(file, index) in formatList" :key="index" class="explore-info-format">
          <span class="explore-info-format-name">{{ file.format }}</span>
          <span v-if="file.size" class="explore-info-format-size">{{ formatSize(file.size) }}</span>
        </div>
      </div>
      <div v-if="description" class="explore-info-section">
        <div class="explore-info-section-title">{{ $t("book.explore.info.description") }}</div>
        <p class="explore-info-description">{{ description }}</p>
      </div>
    </template>
  </div>
</template>

<script>
function formatSize(bytes) {
    const n = Number(bytes);
    if (!Number.isFinite(n) || n <= 0) return "";
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

export default {
    name: "ExploreInfoPopover",
    props: {
        info: { type: Object, default: null },
        summary: { type: Object, default: null },
        loading: { type: Boolean, default: false },
        error: { type: Boolean, default: false },
        errorMessage: { type: String, default: "" },
        retryable: { type: Boolean, default: true },
        style: { type: Object, default: () => ({}) },
    },
    emits: ["retry"],
    computed: {
        merged() {
            return { ...(this.summary || {}), ...(this.info || {}) };
        },
        hasData() {
            return !!(this.info || this.summary);
        },
        title() {
            return this.merged.title || "";
        },
        author() {
            const m = this.merged;
            if (m.author) return m.author;
            if (Array.isArray(m.authors)) return m.authors.join(", ");
            return "";
        },
        cover() {
            const m = this.merged;
            return m.thumb || m.img || "";
        },
        rows() {
            const m = this.merged;
            const t = this.$t;
            const list = [];
            const push = (key, label, value) => {
                if (value === null || value === undefined || value === "") return;
                list.push({ key, label, value: String(value) });
            };
            push("publisher", t("book.explore.info.publisher"), m.publisher);
            push("pubdate", t("book.explore.info.pubdate"), m.pubdate);
            push("category", t("book.explore.info.category"), m.category);
            if (Array.isArray(m.tags) && m.tags.length) {
                push("tags", t("book.explore.info.tags"), m.tags.join(" / "));
            }
            if (m.series) {
                const series =
                    m.series_index !== null && m.series_index !== undefined && m.series_index !== ""
                        ? `${m.series} #${m.series_index}`
                        : m.series;
                push("series", t("book.explore.info.series"), series);
            }
            if (Array.isArray(m.translators) && m.translators.length) {
                push("translators", t("book.explore.info.translators"), m.translators.join(" / "));
            } else if (typeof m.translators === "string" && m.translators) {
                push("translators", t("book.explore.info.translators"), m.translators);
            }
            push("languages", t("book.explore.info.languages"), m.languages);
            push("isbn", t("book.explore.info.isbn"), m.isbn);
            if (m.rating !== null && m.rating !== undefined && m.rating !== "" && Number(m.rating) > 0) {
                push("rating", t("book.explore.info.rating"), `${m.rating} / 10`);
            }
            return list;
        },
        formatList() {
            const m = this.merged;
            if (Array.isArray(m.files) && m.files.length) {
                return m.files.map((f) => ({ format: f.format, size: f.size }));
            }
            const formats = Array.isArray(m.formats) ? m.formats : [];
            return formats.map((format) => ({ format, size: 0 }));
        },
        description() {
            return this.merged.comments || "";
        },
    },
    methods: {
        formatSize,
    },
};
</script>

<style scoped>
.explore-info {
    width: 340px;
    max-height: min(440px, calc(100vh - 24px));
    overflow-y: auto;
    padding: 14px;
    border-radius: var(--at-radius-card, 12px);
    background: var(--at-bg-elevated, #ffffff);
    border: 1px solid var(--at-border, #e5e3df);
    box-shadow: var(--at-shadow-dialog, 0 16px 48px -8px rgba(15, 15, 15, 0.16));
    color: var(--at-text-primary, #1a1a1a);
    font-size: 13px;
    line-height: 1.5;
    box-sizing: border-box;
}

.explore-info-head {
    display: flex;
    gap: 12px;
    align-items: flex-start;
    margin-bottom: 10px;
}

.explore-info-cover {
    width: 54px;
    height: 74px;
    border-radius: 6px;
    object-fit: cover;
    background: var(--at-bg-subtle, #f6f5f4);
    flex: 0 0 auto;
}

.explore-info-heading {
    min-width: 0;
    flex: 1 1 auto;
}

.explore-info-title {
    font-size: 15px;
    font-weight: 600;
    line-height: 1.35;
    color: var(--at-text-primary, #1a1a1a);
    word-break: break-word;
}

.explore-info-author {
    margin-top: 4px;
    font-size: 12px;
    color: var(--at-text-secondary, #5d5b54);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}

.explore-info-state {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 12px 0;
    color: var(--at-text-secondary, #5d5b54);
}

.explore-info-state--error {
    color: var(--at-color-danger, #e03131);
}

.explore-info-retry {
    border: 1px solid var(--at-border-strong, #c8c4be);
    background: transparent;
    color: inherit;
    border-radius: var(--at-radius-control, 8px);
    padding: 2px 10px;
    font-size: 12px;
    cursor: pointer;
}

.explore-info-rows {
    display: grid;
    grid-template-columns: auto 1fr;
    gap: 4px 10px;
    margin: 0 0 10px 0;
}

.explore-info-rows dt {
    color: var(--at-text-secondary, #5d5b54);
    font-size: 12px;
    white-space: nowrap;
}

.explore-info-rows dd {
    margin: 0;
    min-width: 0;
    word-break: break-word;
    font-size: 12px;
}

.explore-info-section {
    margin-top: 10px;
}

.explore-info-section-title {
    font-size: 12px;
    color: var(--at-text-secondary, #5d5b54);
    margin-bottom: 4px;
}

.explore-info-format {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 4px 8px;
    border-radius: 6px;
    background: var(--at-bg-subtle, #f6f5f4);
    font-size: 12px;
    margin-bottom: 4px;
    cursor: default;
}

.explore-info-format-name {
    font-weight: 600;
}

.explore-info-format-size {
    color: var(--at-text-secondary, #5d5b54);
}

.explore-info-description {
    margin: 0;
    font-size: 12px;
    color: var(--at-text-secondary, #5d5b54);
    white-space: pre-wrap;
    word-break: break-word;
}
</style>
