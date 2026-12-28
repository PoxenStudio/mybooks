<template>
  <div
    ref="rootRef"
    class="explore-window"
    :class="theme === 'dark' ? 'v-theme--dark' : 'v-theme--light'"
    :data-theme="theme"
    role="dialog"
    aria-modal="true"
    :aria-label="$t('book.explore.title')"
    @pointerdown="onRootPointerDown"
  >
    <header class="explore-toolbar">
      <div class="explore-toolbar-row">
        <div class="explore-toolbar-left">
          <button
            type="button"
            class="explore-tool"
            :disabled="state.currentLevel < 1"
            :aria-label="$t('book.explore.back')"
            :title="$t('book.explore.back')"
            @click="onBack"
          >
            <v-icon size="20">mdi-arrow-left</v-icon>
          </button>
          <div class="explore-title">{{ $t("book.explore.title") }}</div>
        </div>
        <div class="explore-tools">
          <button
            type="button"
            class="explore-tool"
            :aria-label="$t('book.explore.zoomOut')"
            :title="$t('book.explore.zoomOut')"
            @click="onZoomOut"
          >
            <v-icon size="20">mdi-minus</v-icon>
          </button>
          <button
            type="button"
            class="explore-tool explore-tool--zoom"
            :title="$t('book.explore.resetZoom')"
            @click="onResetZoom"
          >
            {{ zoomDisplay }}
          </button>
          <button
            type="button"
            class="explore-tool"
            :aria-label="$t('book.explore.zoomIn')"
            :title="$t('book.explore.zoomIn')"
            @click="onZoomIn"
          >
            <v-icon size="20">mdi-plus</v-icon>
          </button>
          <button
            type="button"
            class="explore-tool"
            :aria-label="$t('book.explore.fitLevel')"
            :title="$t('book.explore.fitLevel')"
            @click="onFitLevel"
          >
            <v-icon size="20">mdi-fit-to-screen-outline</v-icon>
          </button>
          <button
            type="button"
            class="explore-tool"
            :aria-label="$t('book.explore.toggleTheme')"
            :title="$t('book.explore.toggleTheme')"
            @click="onToggleTheme"
          >
            <v-icon size="20">{{ theme === "dark" ? "mdi-weather-sunny" : "mdi-weather-night" }}</v-icon>
          </button>
          <button
            ref="closeBtn"
            type="button"
            class="explore-tool"
            :aria-label="$t('book.explore.close')"
            :title="$t('book.explore.close')"
            @click="$emit('close')"
          >
            <v-icon size="20">mdi-close</v-icon>
          </button>
        </div>
      </div>
      <nav class="explore-breadcrumb" :aria-label="$t('book.explore.breadcrumb')">
        <template v-for="(crumb, index) in breadcrumbs" :key="crumb.level">
          <v-icon v-if="index > 0" size="14" class="explore-crumb-sep">mdi-chevron-right</v-icon>
          <button
            type="button"
            class="explore-crumb"
            :class="{ 'explore-crumb--current': crumb.level === state.currentLevel }"
            :aria-current="crumb.level === state.currentLevel ? 'page' : undefined"
            :title="crumb.title"
            @click="onCrumbClick(crumb.level)"
          >
            {{ crumb.label }}
          </button>
        </template>
      </nav>
    </header>
    <div class="explore-body">
      <BookExploreCanvas
        ref="canvasRef"
        :columns="state.columns"
        :edges="[]"
        :current-level="state.currentLevel"
        :theme="theme"
        :loading-keys="state.loadingKeys"
        @node-click="onNodeClick"
        @action-click="onActionClick"
        @hover="onHover"
        @background-dblclick="onFitLevel"
        @scale-change="onScaleChange"
        @viewport-change="onViewportChange"
        @load-error="loadError = true"
      />
      <div v-if="loadError" class="explore-error" role="alert">
        <v-icon size="18">mdi-alert-circle-outline</v-icon>
        <span class="explore-error-text">{{ $t("book.explore.loadFailed") }}</span>
      </div>
      <div v-if="currentColumnEmpty && !loadError" class="explore-empty-hint" :style="emptyStyle">
        {{ $t("book.explore.empty") }}
      </div>
      <div v-if="state.error" class="explore-error" role="alert">
        <v-icon size="18">mdi-alert-circle-outline</v-icon>
        <span class="explore-error-text">{{ state.error.message }}</span>
        <button v-if="state.error.retry !== false" type="button" class="explore-error-retry" @click="onRetry">
          {{ $t("book.explore.retry") }}
        </button>
      </div>
    </div>
    <ExploreInfoPopover
      v-if="state.infoTarget"
      :info="state.infoBook"
      :summary="state.infoTarget.summary"
      :loading="state.infoLoading"
      :error="state.infoError"
      :error-message="state.infoErrorMessage"
      :retryable="state.infoErrorRetryable"
      :style="infoStyle"
      @retry="explore.retryInfo()"
    />
    <div v-if="tooltip" class="explore-tooltip" :style="tooltipStyle" role="tooltip">
      <div
        v-for="(line, index) in tooltip.lines"
        :key="index"
        class="explore-tooltip-line"
        :class="{ 'explore-tooltip-line--title': index === 0 }"
      >
        {{ line }}
      </div>
    </div>
    <div class="explore-sr-only" aria-live="polite">{{ liveMessage }}</div>
  </div>
</template>

<script>
import BookExploreCanvas from "./book-explore/BookExploreCanvas.vue";
import ExploreInfoPopover from "./book-explore/ExploreInfoPopover.vue";
import { computeLayout } from "./book-explore/exploreLayout";
import { useBookExplore } from "~/composables/useBookExplore";

export default {
    name: "BookExploreWindow",
    components: { BookExploreCanvas, ExploreInfoPopover },
    props: {
        book: { type: Object, required: true },
    },
    emits: ["close"],
    data() {
        return {
            state: null,
            explore: null,
            themeOverride: null,
            zoomDisplay: "100%",
            tooltip: null,
            liveMessage: "",
            loadError: false,
            canvasViewport: { scale: 1, tx: 0, ty: 0, width: 0, height: 0 },
        };
    },
    computed: {
        siteTheme() {
            const vuetify = this.$vuetify;
            const dark =
                vuetify && vuetify.theme && vuetify.theme.global && vuetify.theme.global.current
                    ? vuetify.theme.global.current.dark
                    : null;
            if (typeof dark === "boolean") return dark ? "dark" : "light";
            const appearance = this.$store && this.$store.state && this.$store.state.appearance;
            return appearance && appearance.darkMode === false ? "light" : "dark";
        },
        theme() {
            return this.themeOverride || this.siteTheme;
        },
        breadcrumbs() {
            if (!this.state) return [];
            const columns = this.state.columns || [];
            const allNodes = new Map();
            for (const col of columns) {
                for (const node of col.nodes || []) allNodes.set(node.key, node);
            }
            const list = [];
            for (const col of columns) {
                let label = "";
                let title = "";
                if (col.level === 0) {
                    const root = (col.nodes || [])[0];
                    if (!root) continue;
                    label = root.title || this.$t("book.explore.title");
                    title = label;
                } else if (col.level >= 2) {
                    const parent = allNodes.get(col.parentKey);
                    if (!parent) continue;
                    if (parent.type === "dimension") {
                        label = `${parent.label} · ${parent.value}`;
                    } else if (parent.type === "book") {
                        label = parent.title || `#${parent.bookId}`;
                    } else {
                        label = parent.label || "";
                    }
                    title = label;
                } else {
                    continue;
                }
                list.push({ level: col.level, label, title });
            }
            return list;
        },
        currentColumnEmpty() {
            if (!this.state || !this.state.columns.length) return false;
            const col = this.state.columns.find((c) => c.level === this.state.currentLevel);
            if (!col) return false;
            return (col.nodes || []).length === 0 && !this.state.loadingKeys.length;
        },
        emptyStyle() {
            if (!this.state || !this.currentColumnEmpty) return {};
            const col = this.state.columns.find((c) => c.level === this.state.currentLevel);
            const parentKey = col && col.parentKey;
            if (!parentKey) return {};
            const layout = computeLayout(this.state.columns);
            const pos = layout.positions.get(parentKey);
            if (!pos) return {};
            const vp = this.canvasViewport;
            const rawLeft = (pos.x + pos.w) * vp.scale + vp.tx + 12;
            const left = vp.width ? Math.max(8, Math.min(rawLeft, vp.width - 120)) : rawLeft;
            const top = (pos.y + pos.h / 2) * vp.scale + vp.ty;
            const maxWidth = vp.width ? Math.max(120, vp.width - left - 16) : undefined;
            return {
                position: "absolute",
                left: `${left}px`,
                top: `${top}px`,
                transform: "translateY(-50%)",
                maxWidth: maxWidth ? `${maxWidth}px` : undefined,
            };
        },
        infoStyle() {
            if (!this.state || !this.state.infoTarget) return {};
            const target = this.state.infoTarget;
            const width = 340;
            const maxHeight = 440;
            const vw = typeof window !== "undefined" ? window.innerWidth : 1280;
            const vh = typeof window !== "undefined" ? window.innerHeight : 800;
            let left = target.x + 14;
            if (left + width + 8 > vw) left = target.x - width - 14;
            left = Math.max(8, Math.min(left, vw - width - 8));
            let top = target.y - 40;
            top = Math.max(8, Math.min(top, vh - Math.min(maxHeight, vh - 24) - 8));
            return { position: "fixed", left: `${left}px`, top: `${top}px`, zIndex: 2400 };
        },
        tooltipStyle() {
            if (!this.tooltip) return {};
            const vw = typeof window !== "undefined" ? window.innerWidth : 1280;
            const vh = typeof window !== "undefined" ? window.innerHeight : 800;
            const height = Math.max(36, this.tooltip.lines.length * 20 + 20);
            const left = Math.max(8, Math.min(this.tooltip.x + 14, vw - 300));
            const top = Math.max(8, Math.min(this.tooltip.y + 16, vh - height - 8));
            return { position: "fixed", left: `${left}px`, top: `${top}px`, zIndex: 2500 };
        },
    },
    created() {
        this.explore = useBookExplore({
            book: this.book,
            t: (key, params) => this.$t(key, params),
            backend: (url, options) => this.$backend(url, options),
            onCamera: (command) => this.handleCamera(command),
            onAnnounce: (message) => {
                this.liveMessage = message;
            },
        });
        this.state = this.explore.state;
    },
    mounted() {
        window.addEventListener("keydown", this.onKeydown);
        this.$nextTick(() => {
            if (this.$refs.closeBtn) this.$refs.closeBtn.focus();
            if (this.$refs.canvasRef) this.$refs.canvasRef.fitLevel(0, { animate: false });
        });
        console.debug("[book_explore] window mounted", { bookId: this.book && this.book.id });
        this.explore.init();
    },
    beforeUnmount() {
        window.removeEventListener("keydown", this.onKeydown);
        this.explore.dispose();
        console.debug("[book_explore] window unmounted");
    },
    methods: {
        handleCamera({ mode, level }) {
            this.$nextTick(() => {
                const canvas = this.$refs.canvasRef;
                if (!canvas) return;
                if (mode === "fit") canvas.fitLevel(level);
                else canvas.goToLevel(level);
            });
        },
        onNodeClick(payload) {
            this.explore.handleNodeClick(payload.nodeKey);
        },
        onActionClick(payload) {
            const node = this.explore.getNode(payload.nodeKey);
            if (!node) return;
            if (payload.action === "info") {
                this.explore.openInfo(node, { x: payload.clientX, y: payload.clientY });
            } else if (payload.action === "open") {
                this.openBook(node.bookId);
            }
        },
        openBook(bookId) {
            if (!bookId) return;
            console.debug("[book_explore] open book in new window", { bookId });
            window.open(`/book/${bookId}`, "_blank");
        },
        onHover(payload) {
            if (!payload || !payload.node) {
                this.tooltip = null;
                return;
            }
            const { node, action, x, y } = payload;
            const lines = [];
            if (action) {
                const item = (node.actions || []).find((a) => a.key === action);
                lines.push(item ? item.label : action);
            }
            if (node.type === "book") {
                lines.push(node.title);
                if (node.author) lines.push(node.author);
            } else if (node.type === "dimension") {
                lines.push(`${node.label} · ${node.value}`);
            } else if (node.type === "placeholder") {
                lines.push(node.label);
                if (node.hint) lines.push(node.hint);
                if (node.status === "disabled" && this.isAdmin()) {
                    lines.push(this.$t("book.explore.keywordPlaceholder.adminTip"));
                }
            } else if (node.type === "more") {
                lines.push(node.label);
            }
            if (node.errorMessage) lines.push(node.errorMessage);
            this.tooltip = { lines, x, y };
        },
        isAdmin() {
            const store = this.$store;
            return !!(store && store.state && store.state.user && store.state.user.is_admin);
        },
        onBack() {
            this.explore.back();
        },
        onCrumbClick(level) {
            this.explore.jumpToLevel(level);
        },
        onZoomIn() {
            if (this.$refs.canvasRef) this.$refs.canvasRef.zoomBy(1.12);
        },
        onZoomOut() {
            if (this.$refs.canvasRef) this.$refs.canvasRef.zoomBy(1 / 1.12);
        },
        onResetZoom() {
            const canvas = this.$refs.canvasRef;
            if (!canvas) return;
            const viewport = canvas.getViewport();
            if (viewport && viewport.scale) canvas.zoomBy(1 / viewport.scale);
        },
        onFitLevel() {
            if (this.$refs.canvasRef) this.$refs.canvasRef.fitLevel(this.state.currentLevel);
        },
        onToggleTheme() {
            this.themeOverride = this.theme === "dark" ? "light" : "dark";
        },
        onScaleChange(value) {
            this.zoomDisplay = value;
        },
        onViewportChange(viewport) {
            this.canvasViewport = viewport;
        },
        onRetry() {
            if (this.state.error && this.state.error.retryInit) this.explore.retryInitial();
            else this.explore.retry();
        },
        onRootPointerDown(event) {
            if (!this.state.infoTarget) return;
            if (event.target && event.target.closest && event.target.closest(".explore-info")) return;
            this.explore.closeInfo();
        },
        focusableElements() {
            const root = this.$refs.rootRef;
            if (!root) return [];
            const selector =
                'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
            return Array.from(root.querySelectorAll(selector)).filter(
                (el) => el.getAttribute("aria-hidden") !== "true" && el.getClientRects().length > 0
            );
        },
        trapFocus(event) {
            const list = this.focusableElements();
            if (!list.length) {
                event.preventDefault();
                return;
            }
            const root = this.$refs.rootRef;
            const first = list[0];
            const last = list[list.length - 1];
            const active = document.activeElement;
            if (!root || !root.contains(active)) {
                event.preventDefault();
                (event.shiftKey ? last : first).focus();
                return;
            }
            if (event.shiftKey && active === first) {
                event.preventDefault();
                last.focus();
            } else if (!event.shiftKey && active === last) {
                event.preventDefault();
                first.focus();
            }
        },
        onKeydown(event) {
            const key = event.key;
            if (key === "Tab") {
                this.trapFocus(event);
                return;
            }
            if (key === "Escape") {
                event.preventDefault();
                if (this.state.infoTarget) this.explore.closeInfo();
                else this.$emit("close");
                return;
            }
            if (key === "Backspace") {
                if (this.state.infoTarget) {
                    this.explore.closeInfo();
                    event.preventDefault();
                    return;
                }
                event.preventDefault();
                this.onBack();
                return;
            }
            if (key === "+" || key === "=") {
                event.preventDefault();
                this.onZoomIn();
                return;
            }
            if (key === "-" || key === "_") {
                event.preventDefault();
                this.onZoomOut();
                return;
            }
            if (key === "0") {
                event.preventDefault();
                this.onFitLevel();
                return;
            }
            const step = 60;
            if (key === "ArrowLeft") {
                event.preventDefault();
                this.$refs.canvasRef?.panBy(step, 0);
            } else if (key === "ArrowRight") {
                event.preventDefault();
                this.$refs.canvasRef?.panBy(-step, 0);
            } else if (key === "ArrowUp") {
                event.preventDefault();
                this.$refs.canvasRef?.panBy(0, step);
            } else if (key === "ArrowDown") {
                event.preventDefault();
                this.$refs.canvasRef?.panBy(0, -step);
            }
        },
    },
};
</script>

<style scoped>
.explore-window {
    position: fixed;
    inset: 0;
    z-index: 2200;
    display: flex;
    flex-direction: column;
    background: var(--at-bg-page, #ffffff);
    color: var(--at-text-primary, #1a1a1a);
    font-family: inherit;
}

.explore-toolbar {
    flex: 0 0 auto;
    padding: 8px 12px 6px 12px;
    background: var(--at-bg-surface, #ffffff);
    border-bottom: 1px solid var(--at-border, #e5e3df);
}

.explore-toolbar-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    min-height: 40px;
}

.explore-toolbar-left {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
}

.explore-title {
    font-size: 15px;
    font-weight: 600;
    color: var(--at-text-primary, #1a1a1a);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}

.explore-tools {
    display: flex;
    align-items: center;
    gap: 2px;
    flex: 0 0 auto;
}

.explore-tool {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    min-width: 34px;
    height: 34px;
    padding: 0 8px;
    border: 1px solid transparent;
    border-radius: var(--at-radius-control, 8px);
    background: transparent;
    color: var(--at-text-primary, #1a1a1a);
    font-size: 13px;
    cursor: pointer;
}

.explore-tool:hover:not(:disabled) {
    background: var(--at-bg-subtle, #f6f5f4);
}

.explore-tool:disabled {
    opacity: 0.4;
    cursor: default;
}

.explore-tool:focus-visible,
.explore-crumb:focus-visible,
.explore-error-retry:focus-visible,
.explore-info-retry:focus-visible {
    outline: 2px solid var(--at-color-primary, #1976d2);
    outline-offset: 1px;
}

.explore-tool--zoom {
    min-width: 56px;
    font-variant-numeric: tabular-nums;
    color: var(--at-text-secondary, #5d5b54);
}

.explore-breadcrumb {
    display: flex;
    align-items: center;
    gap: 2px;
    overflow-x: auto;
    padding-bottom: 2px;
    scrollbar-width: thin;
}

.explore-crumb-sep {
    color: var(--at-text-muted, #a4a097);
    flex: 0 0 auto;
}

.explore-crumb {
    flex: 0 0 auto;
    max-width: 220px;
    padding: 3px 6px;
    border: none;
    border-radius: 6px;
    background: transparent;
    color: var(--at-text-secondary, #5d5b54);
    font-size: 12px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    cursor: pointer;
}

.explore-crumb:hover {
    background: var(--at-bg-subtle, #f6f5f4);
    color: var(--at-text-primary, #1a1a1a);
}

.explore-crumb--current {
    color: var(--at-text-primary, #1a1a1a);
    font-weight: 600;
}

.explore-body {
    position: relative;
    flex: 1 1 auto;
    display: flex;
    min-height: 0;
    background-color: var(--at-bg-page, #ffffff);
    background-image: radial-gradient(circle, var(--at-bg-pattern-dot, rgba(128, 128, 128, 0.18)) 1px, transparent 1px);
    background-size: 22px 22px;
}

.explore-empty-hint {
    position: absolute;
    padding: 8px 14px;
    border-radius: var(--at-radius-control, 8px);
    background: var(--at-bg-elevated, #ffffff);
    border: 1px solid var(--at-border, #e5e3df);
    color: var(--at-text-secondary, #5d5b54);
    font-size: 13px;
    line-height: 1.4;
    pointer-events: none;
}

.explore-error {
    position: absolute;
    left: 50%;
    bottom: 20px;
    transform: translateX(-50%);
    display: flex;
    align-items: center;
    gap: 10px;
    max-width: min(520px, calc(100% - 32px));
    padding: 8px 14px;
    border-radius: var(--at-radius-control, 8px);
    background: var(--at-bg-elevated, #ffffff);
    border: 1px solid var(--at-border-strong, #c8c4be);
    box-shadow: var(--at-shadow-panel, 0 4px 12px rgba(15, 15, 15, 0.08));
    color: var(--at-color-danger, #e03131);
    font-size: 13px;
    z-index: 2300;
}

.explore-error-text {
    color: var(--at-text-primary, #1a1a1a);
}

.explore-error-retry {
    border: 1px solid var(--at-border-strong, #c8c4be);
    background: transparent;
    color: var(--at-text-primary, #1a1a1a);
    border-radius: var(--at-radius-control, 8px);
    padding: 2px 10px;
    font-size: 12px;
    cursor: pointer;
}

.explore-tooltip {
    max-width: 280px;
    padding: 8px 10px;
    border-radius: var(--at-radius-control, 8px);
    background: var(--at-bg-elevated, #ffffff);
    border: 1px solid var(--at-border, #e5e3df);
    box-shadow: var(--at-shadow-panel, 0 4px 12px rgba(15, 15, 15, 0.08));
    color: var(--at-text-primary, #1a1a1a);
    font-size: 12px;
    line-height: 1.5;
    pointer-events: none;
    word-break: break-word;
}

.explore-tooltip-line--title {
    font-weight: 600;
}

.explore-sr-only {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    margin: -1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
    white-space: nowrap;
    border: 0;
}
</style>
