<template>
  <v-row>
    <v-col
      cols="12"
      xs="12"
      sm="6"
      md="4"
      lg="3"
      xl="2"
      v-for="(book, idx) in render_books"
      :key="idx + '-books-' + book.id"
      class="book-list-card d-flex"
      :style="{ '--i': idx }"
      @click.capture="selectable && onSelectClick($event, book)"
    >
      <v-card
        :to="book.href"
        class="flex-grow-1 neu-card"
        :class="{ 'book-card--selected': selectable && isSelected(book.id) }"
      >
        <div
          v-if="selectable"
          class="book-select-badge"
          :class="{ 'book-select-badge--checked': isSelected(book.id) }"
        >
          <v-icon size="small">
            {{ isSelected(book.id) ? "mdi-check" : "mdi-circle-outline" }}
          </v-icon>
        </div>
        <v-row>
          <v-col cols="4" xs="4" sm="4" md="4" lg="4" class="col-book-img">
            <div class="book-img-container">
              <v-img
                :src="book.thumb || book.img"
                :alt="book.title"
                class="book-img-hover"
                cover
              ></v-img>
              <!-- 封面只保留一个角标，按「有声书 > 实体书 > 分享」取最高优先级 -->
              <div
                v-if="coverBadge(book)"
                class="cover-badge"
                :class="{ 'cover-badge--paired': hasCoverBadgeSlot }"
                :style="{ backgroundColor: coverBadge(book).color }"
              >
                <v-icon size="small" color="white">{{
                  coverBadge(book).icon
                }}</v-icon>
              </div>
              <slot name="cover-badge" :book="book"></slot>
              <!-- 实体书角标（模块关闭时隐藏，书本身仍在书库里） -->
              <div
                v-if="physicalModuleOn && book.book_type === 1"
                class="physical-book-badge"
                :class="{ 'badge-shifted': book.shared }"
              >
                <v-icon size="small" color="white">mdi-bookshelf</v-icon>
              </div>
              <!-- 音频书角标 -->
              <div
                v-if="isAudioPage || book.has_audio"
                class="audio-book-badge"
              >
                <v-icon size="small" color="white">mdi-headphones</v-icon>
              </div>
            </div>
          </v-col>
          <v-col cols="8" xs="8" sm="8" md="8" lg="8" class="col-book-info">
            <v-card-text class="pb-0 d-flex flex-column" align-left>
              <div class="book-title">{{ book.title }}</div>
              <div class="d-flex flex-wrap align-center">
                <v-chip
                  rounded
                  size="x-small"
                  color="green"
                  class="text-white ma-1 neu-chip"
                  v-if="book.category"
                >
                  {{ book.category }}
                </v-chip>
                <v-chip
                  rounded
                  size="x-small"
                  color="dark"
                  class="text-white ma-1 neu-chip"
                  v-if="physicalModuleOn && book.location"
                >
                  {{ book.location }}
                </v-chip>
                <span
                  v-if="book.ai_enabled"
                  class="ai-available-badge"
                  :title="$t('bookCards.aiAvailable')"
                >
                  <v-icon size="small">mdi-hexagram</v-icon>
                </span>
                <template
                  v-for="(file, index) in book.files?.slice(0, 3)"
                  :key="'format-' + index"
                >
                  <v-chip
                    rounded
                    size="x-small"
                    class="ma-1 text-white format-chip neu-chip"
                    color="cyan"
                    >{{ file.format }}</v-chip
                  >
                </template>
              </div>
              <slot name="introduce" :book="book"></slot>
              <div class="book-comments">
                <div
                  v-if="
                    book.comments && shouldShowCommentTooltip(book.comments)
                  "
                  class="comment-tooltip-activator"
                  tabindex="0"
                  @mouseenter="showTooltip($event, book.comments)"
                  @mouseleave="hideTooltip"
                  @focus="showTooltip($event, book.comments)"
                  @blur="hideTooltip"
                >
                  {{ plainComment(book.comments) }}
                </div>
                <div v-else-if="book.comments">
                  {{ plainComment(book.comments) }}
                </div>
                <div v-else>{{ $t("bookCards.browseDetails") }}</div>
              </div>
            </v-card-text>
          </v-col>
        </v-row>
        <slot name="actions" :book="book"></slot>
      </v-card>
    </v-col>
  </v-row>
</template>

<script>
export default {
  props: {
    books: Array,
    isAudioPage: {
      type: Boolean,
      default: false,
    },
    selectable: {
      type: Boolean,
      default: false,
    },
    selectedIds: {
      type: Array,
      default: () => [],
    },
  },
  components: {},
  computed: {
    physicalModuleOn() {
      const mods =
        (this.$store.state.sys && this.$store.state.sys.modules) || {};
      return mods.physical !== false;
    },
    render_books: function () {
      return (this.books || [])
        .map((b) => {
          // 确保b是一个对象
          if (!b) return {};

          if (b["href"] == undefined) {
            if (this.isAudioPage) {
              b["href"] = "/audio/" + (b.id || "");
            } else {
              b["href"] = "/book/" + (b.id || "");
            }
          }
          return b;
        })
        .filter(Boolean); // 过滤掉空对象
    },
    hasCoverBadgeSlot() {
      return !!this.$slots["cover-badge"];
    },
  },
  methods: {
    /**
     * 封面上只留一个角标：有声书 > 实体书 > 分享。
     * 三个角标同时出现时（音频页 + 实体书 + 有分享链接）叠在同一个角上，看起来像渲染错误；
     * 而这三个标记的信息量并不对等 —— 有没有音频最影响「能不能听」，分享链接只有管理员关心。
     */
    coverBadge(book) {
      if (!book) return null;
      if (this.isAudioPage || book.has_audio)
        return {
          icon: "mdi-headphones",
          color: "var(--at-color-brand-purple)",
        };
      if (book.book_type === 1)
        return { icon: "mdi-bookshelf", color: "var(--at-color-info)" };
      if (book.shared)
        return {
          icon: "mdi-cloud-outline",
          color: "var(--at-color-brand-teal)",
        };
      return null;
    },
    /** 一行元信息：作者 · 分类 · 位置 · 格式。缺哪个就跳过哪个，不留空分隔符。 */
    metaLine(book) {
      if (!book) return "";
      const parts = [];
      if (book.author) parts.push(book.author);
      if (book.category) parts.push(book.category);
      if (book.location) parts.push(book.location);
      const formats = (book.files || [])
        .slice(0, 3)
        .map((file) =>
          file && file.format ? String(file.format).toUpperCase() : "",
        )
        .filter(Boolean);
      if (formats.length) parts.push(formats.join(" / "));
      return parts.join(" · ");
    },
    isSelected(bookId) {
      return (this.selectedIds || []).includes(bookId);
    },
    onSelectClick(event, book) {
      event.preventDefault();
      event.stopPropagation();
      this.$emit("toggle-select", book.id);
    },
    shouldShowCommentTooltip(html) {
      return this.isLongComment(html) && !this.isSmallScreen();
    },
    isSmallScreen() {
      return Boolean(this.$vuetify?.breakpoint?.smAndDown);
    },
    plainComment(html) {
      if (!html) return "";
      return String(html)
        .replace(/<br\s*\/?\s*>/gi, " ")
        .replace(/<\/p>/gi, " ")
        .replace(/<[^>]+>/g, "")
        .replace(/&nbsp;/gi, " ")
        .replace(/&amp;/gi, "&")
        .replace(/&lt;/gi, "<")
        .replace(/&gt;/gi, ">")
        .replace(/\s+/g, " ")
        .trim();
    },
    buildCommentPreview(html) {
      let text = this.plainComment(html);

      if (text.length > 200) {
        text = text.slice(0, 200) + "...";
      }
      return text;
    },
    isLongComment(html) {
      return this.plainComment(html).length > 80;
    },
    getOrCreateTooltipEl() {
      let el = document.getElementById("bc-global-tooltip");
      if (!el) {
        el = document.createElement("div");
        el.id = "bc-global-tooltip";
        el.className = "bc-global-tooltip";
        el.style.cssText = [
          "position:fixed",
          "z-index:9999",
          "padding:6px 10px",
          "font-size:12px",
          "line-height:1.5",
          "max-width:360px",
          "white-space:normal",
          "word-break:break-word",
          "pointer-events:none",
          "display:none",
        ].join(";");
        document.body.appendChild(el);
      }
      return el;
    },
    showTooltip(event, html) {
      const text = this.buildCommentPreview(html);
      const el = this.getOrCreateTooltipEl();
      el.textContent = text;
      el.style.transform = "";
      el.style.display = "block";
      const rect = event.currentTarget.getBoundingClientRect();
      const gap = 8;
      const vpW = window.innerWidth;
      const ttW = el.offsetWidth;
      let left = rect.left + rect.width / 2 - ttW / 2;
      left = Math.max(8, Math.min(left, vpW - ttW - 8));
      el.style.left = left + "px";
      const ttH = el.offsetHeight;
      if (rect.top - ttH - gap < 8) {
        el.style.top = rect.bottom + gap + "px";
      } else {
        el.style.top = rect.top - ttH - gap + "px";
      }
    },
    hideTooltip() {
      const el = document.getElementById("bc-global-tooltip");
      if (el) el.style.display = "none";
    },
  },
  beforeUnmount() {
    this.hideTooltip();
  },
  // hide on scroll
  mounted() {
    this._scrollHide = () => this.hideTooltip();
    window.addEventListener("scroll", this._scrollHide, true);
  },
  unmounted() {
    window.removeEventListener("scroll", this._scrollHide, true);
  },
  data: () => {
    return {};
  },
};
</script>

<style scoped>
.format-chip {
  padding: 0 2px !important;
  font-weight: bold;
  margin: 1px !important;
}

.book-title {
  display: block;
  overflow: hidden;
  display: -webkit-box;
  /* 原来只有 1 行：1920px 六列布局下几乎每个书名都被截断。两行能容纳绝大多数书名 */
  -webkit-line-clamp: 2;
  line-clamp: 2;
  -webkit-box-orient: vertical;
  text-overflow: clip;
  text-align: left;
  font-weight: bold;
  line-height: 1.35;
}

/* 元信息行：替代原来最多 5 个彩色 chip，单行省略，不参与换行计算 */
.book-meta {
  margin-top: 2px;
  font-size: 11px;
  line-height: 1.5;
  text-align: left;
  opacity: 0.62;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.book-list-card .v-card {
  position: relative;
  min-height: 6em;
  display: flex;
  flex-direction: column;
  width: 100%;
  height: 100%;
  overflow: hidden;
  border-radius: var(--at-radius-control, 8px);
  transition:
    transform 200ms cubic-bezier(0.22, 0.61, 0.36, 1),
    box-shadow 200ms ease;
}
.book-select-badge {
  position: absolute;
  top: 4px;
  right: 4px;
  z-index: 4;
  background: var(--at-neu-bg);
  color: var(--at-text-muted);
  border-radius: 50%;
  width: 24px;
  height: 24px;
  display: flex;
  align-items: center;
  justify-content: center;
  box-shadow: var(--at-neu-shadow-raised-xs);
  transition:
    background-color 160ms ease,
    color 160ms ease,
    box-shadow 160ms ease;
}
.book-select-badge--checked {
  background: var(--at-color-primary, #1976d2);
  color: var(--at-color-on-primary, #ffffff);
  box-shadow:
    0 0 0 2px color-mix(in srgb, var(--at-color-primary, #1976d2) 32%, transparent),
    0 0 12px color-mix(in srgb, var(--at-color-primary, #1976d2) 55%, transparent);
}
@media (hover: hover) and (pointer: fine) {
  .book-list-card .v-card.neu-card:hover {
    transform: translateY(-2px);
    box-shadow: var(--at-neu-shadow-raised-lg) !important;
  }
}
.book-list-card .v-card.neu-card.book-card--selected,
.book-list-card .v-card.neu-card.book-card--selected:hover {
  box-shadow:
    0 0 0 2px var(--at-color-primary, #1976d2),
    0 0 18px color-mix(in srgb, var(--at-color-primary, #1976d2) 55%, transparent),
    var(--at-neu-shadow-raised) !important;
}

@media (prefers-reduced-motion: reduce) {
  .book-list-card .v-card {
    transition: none;
  }
}
.book-list-card .v-card > .v-row {
  flex: 1;
  margin: 0;
}
.book-list-card .v-card-text {
  height: auto;
  min-height: 0;
}
.book-comments {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  -webkit-box-orient: vertical;
  text-overflow: clip;
  margin-top: 3px;
  margin-bottom: 3px;
  text-align: left;
  overflow: hidden;
  flex: 0 0 auto;
  line-height: 1.375rem;
}
.book-comments > div {
  font-size: small;
  line-height: inherit;
  margin: 0;
}

.book-comments :deep(p) {
  font-size: small;
  line-height: inherit;
  margin: 0;
}

.comment-tooltip-activator {
  cursor: pointer;
}

.ai-available-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  margin: 4px 0;
  flex: 0 0 auto;
  border-radius: 50%;
  background-color: var(--at-color-warning);
}

.ai-available-badge .v-icon {
  color: var(--at-color-on-primary) !important;
  font-size: 14px !important;
}

.book-list-card .v-row {
  margin-bottom: 0px;
  --v-col-gap-x: 0px;
  --v-col-gap-y: 0px;
}
@media (min-width: 840px) and (max-width: 959.98px) {
  .book-list-card {
    --v-col-size: 6;
  }
}
@media (min-width: 1145px) and (max-width: 1263.98px) {
  .book-list-card {
    --v-col-size: 4;
  }
}
@media (min-width: 1545px) and (max-width: 1903.98px) {
  .book-list-card {
    --v-col-size: 3;
  }
}
.page-title {
  font-weight: bold;
  text-align: left;
}
.col-book-img {
  padding: 6px 0 0 3px;
  display: flex;
  flex-direction: column;
}
.book-img-container {
  position: relative;
  display: flex;
  width: 100%;
  aspect-ratio: 3/4;
  /* 半径跟随 --at-radius-control：容器写死更大会成为封面的最小圆角 */
  border-radius: var(--at-radius-control, 8px);
  overflow: hidden;
}
.book-img-container .v-img {
  width: 100%;
  height: 100%;
  border-radius: var(--at-radius-control, 8px);
  overflow: hidden;
}
/* 封面角标：全卡只有这一个，颜色由 coverBadge() 决定（有声书紫 / 实体书蓝 / 分享青） */
.cover-badge {
  position: absolute;
  top: 4px;
  left: 4px;
  border-radius: 50%;
  width: 22px;
  height: 22px;
  display: flex;
  align-items: center;
  justify-content: center;
  box-shadow: var(--at-neu-shadow-raised-xs);
  z-index: 3;
}
.cover-badge--paired {
  left: 30px;
}
.col-book-info {
  padding: 0;
  margin-left: -6px;
  margin-top: -6px;
}
.book-img-hover {
  transition: transform 0.3s cubic-bezier(0.4, 0, 0.2, 1);
}
.book-img-hover:hover {
  overflow-clip-margin: content-box;
  overflow: clip;
  transform: scale(1.06);
  z-index: 2;
  box-shadow: var(--at-shadow-panel);
}
</style>

<style>
.bc-global-tooltip {
  background: var(--at-text-body);
  color: var(--at-text-inverse);
  border-radius: var(--at-radius-sm);
  box-shadow: var(--at-shadow-dialog);
}

html[data-appearance-dark="1"] .bc-global-tooltip,
.v-theme--dark .bc-global-tooltip {
  background: var(--at-bg-subtle-strong);
}
</style>
