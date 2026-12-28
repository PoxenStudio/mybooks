<template>
  <div
    class="explore-index"
    :data-state="displayState"
    :data-indexed="indexedValue"
    :data-total="totalValue"
    :data-eta-seconds="etaAttr"
  >
    <div class="explore-index-status-row">
      <span class="explore-index-dot" :class="'explore-index-dot--' + displayState"></span>
      <span class="explore-index-state">{{ stateText }}</span>
    </div>
    <template v-if="showProgress">
      <div class="explore-index-progress-line">
        <span class="explore-index-progress-text">{{ progressText }}</span>
        <span v-if="etaText" class="explore-index-eta">{{ etaText }}</span>
      </div>
      <v-progress-linear
        :model-value="progressValue"
        color="primary"
        height="6"
        rounded
        class="explore-index-bar"
      ></v-progress-linear>
    </template>
    <div v-if="showFailed" class="explore-index-failed">
      {{ $t("settings.book_explore_index_failed", { failed: status.failed }) }}
    </div>
    <div v-if="showError" class="explore-index-last-error" :title="status.last_error">
      {{ $t("settings.book_explore_index_last_error", { error: truncatedError }) }}
    </div>
    <div v-if="showUpdated" class="explore-index-updated">
      {{ $t("settings.book_explore_index_updated_at", { time: status.updated_at }) }}
    </div>
    <div class="explore-index-actions">
      <v-tooltip location="top" :disabled="!rebuildTooltip" :text="rebuildTooltip">
        <template #activator="{ props }">
          <span v-bind="props" class="explore-index-tooltip-wrap">
            <v-btn
              variant="tonal"
              color="primary"
              size="small"
              data-action="rebuild"
              :loading="rebuildLoading"
              :disabled="rebuildDisabled"
              @click="confirmRebuild = true"
            >
              <v-icon start>mdi-refresh</v-icon>
              {{ $t("settings.book_explore_index_rebuild") }}
            </v-btn>
          </span>
        </template>
      </v-tooltip>
      <v-btn
        variant="tonal"
        color="error"
        size="small"
        data-action="clear"
        :loading="clearLoading"
        :disabled="clearLoading || rebuildLoading"
        @click="confirmClear = true"
      >
        <v-icon start>mdi-delete-sweep-outline</v-icon>
        {{ $t("settings.book_explore_index_clear") }}
      </v-btn>
    </div>
    <div v-if="actionError" class="explore-index-action-error" role="alert">
      {{ actionError }}
    </div>

    <AppDialog
      v-model="confirmRebuild"
      type="confirm"
      :title="$t('settings.book_explore_index_rebuild_confirm_title')"
      color="primary"
      confirm-dark
      max-width="420"
      :confirm-text="$t('settings.book_explore_index_confirm')"
      @confirm="doRebuild"
    >
      {{ $t("settings.book_explore_index_rebuild_confirm_body") }}
    </AppDialog>

    <AppDialog
      v-model="confirmClear"
      type="confirm"
      :title="$t('settings.book_explore_index_clear_confirm_title')"
      color="error"
      confirm-dark
      max-width="420"
      :confirm-text="$t('settings.book_explore_index_confirm')"
      @confirm="doClear"
    >
      {{ $t("settings.book_explore_index_clear_confirm_body") }}
    </AppDialog>
  </div>
</template>

<script>
import { formatEta } from "~/utils/formatDuration";

const POLL_BUILD_MS = 3000;
const POLL_IDLE_MS = 1500;

export default {
    name: "BookExploreIndexStatus",
    props: {
        enabled: { type: Boolean, default: false },
        ensureEnabled: { type: Function, default: null },
    },
    emits: ["cleared"],
    data() {
        return {
            status: null,
            loading: true,
            rebuildLoading: false,
            clearLoading: false,
            confirmRebuild: false,
            confirmClear: false,
            actionError: "",
            idleRetries: 0,
        };
    },
    computed: {
        displayState() {
            if (this.status) return this.status.state;
            return this.enabled ? "idle" : "disabled";
        },
        indexedValue() {
            return this.status ? this.status.indexed : 0;
        },
        totalValue() {
            return this.status ? this.status.total : 0;
        },
        progressValue() {
            if (!this.status) return 0;
            return Math.min(100, Math.max(0, Number(this.status.progress) || 0));
        },
        etaAttr() {
            if (!this.status) return "";
            const eta = this.status.eta_seconds;
            return eta === null || eta === undefined ? "" : String(eta);
        },
        stateText() {
            const map = {
                disabled: "settings.book_explore_index_state_disabled",
                idle: "settings.book_explore_index_state_idle",
                building: "settings.book_explore_index_state_building",
                retrying: "settings.book_explore_index_state_retrying",
                error: "settings.book_explore_index_state_error",
            };
            const state = this.displayState;
            if (state === "ready") {
                return this.$t("settings.book_explore_index_state_ready", {
                    total: this.status ? this.status.total : 0,
                });
            }
            return this.$t(map[state] || map.disabled);
        },
        showProgress() {
            const s = this.status;
            if (!s || !s.enabled) return false;
            return s.state === "building" || s.state === "retrying";
        },
        progressText() {
            if (!this.status) return "";
            return this.$t("settings.book_explore_index_progress", {
                indexed: this.status.indexed,
                total: this.status.total,
                progress: (Number(this.status.progress) || 0).toFixed(1),
            });
        },
        etaText() {
            const s = this.status;
            if (!s || !this.showProgress || !(s.pending > 0)) return "";
            return this.$t("settings.book_explore_index_eta", {
                eta: formatEta(s.eta_seconds, (key, params) => this.$t(key, params)),
            });
        },
        showFailed() {
            const s = this.status;
            if (!s) return false;
            return (s.state === "retrying" || s.state === "building") && s.failed > 0;
        },
        showError() {
            const s = this.status;
            if (!s || !s.last_error) return false;
            return s.state === "retrying" || s.state === "error";
        },
        truncatedError() {
            const text = (this.status && this.status.last_error) || "";
            return text.length > 120 ? `${text.slice(0, 120)}…` : text;
        },
        showUpdated() {
            const s = this.status;
            return !!(s && s.state === "ready" && s.updated_at);
        },
        ftsUnavailable() {
            const s = this.status;
            if (!s) return false;
            return s.state === "error" && /FTS5/i.test(s.last_error || "");
        },
        rebuildDisabled() {
            return !this.enabled || !this.status || this.ftsUnavailable || this.rebuildLoading || this.clearLoading;
        },
        rebuildTooltip() {
            if (!this.enabled) return this.$t("settings.book_explore_index_rebuild_needs_enabled");
            if (this.ftsUnavailable) return this.$t("settings.book_explore_index_fts_unavailable");
            return "";
        },
    },
    mounted() {
        this.loadStatus(true);
        document.addEventListener("visibilitychange", this.onVisibility);
    },
    beforeUnmount() {
        this.clearTimer();
        document.removeEventListener("visibilitychange", this.onVisibility);
    },
    methods: {
        clearTimer() {
            if (this._pollTimer) {
                clearTimeout(this._pollTimer);
                this._pollTimer = null;
            }
        },
        scheduleNext() {
            this.clearTimer();
            if (!this.status || typeof document === "undefined" || document.hidden) return;
            const state = this.status.state;
            if (state === "building" || state === "retrying") {
                this._pollTimer = setTimeout(() => this.loadStatus(), POLL_BUILD_MS);
                return;
            }
            if (state === "idle" && this.status.enabled && this.idleRetries < 3) {
                this.idleRetries++;
                this._pollTimer = setTimeout(() => this.loadStatus(), POLL_IDLE_MS);
            }
        },
        async loadStatus(showLoading = false) {
            if (showLoading) this.loading = true;
            try {
                const rsp = await this.$backend("/admin/book-explore/index/status");
                if (rsp && rsp.err === "ok") {
                    const prevState = this.status && this.status.state;
                    this.status = rsp;
                    if (rsp.state !== "idle") this.idleRetries = 0;
                    if (prevState !== rsp.state) {
                        console.debug("[book_explore_index] settings status", {
                            state: rsp.state,
                            indexed: rsp.indexed,
                            total: rsp.total,
                            eta_seconds: rsp.eta_seconds,
                        });
                    }
                }
            } catch (err) {
                console.warn("[book_explore_index] fetch status failed", err);
            } finally {
                this.loading = false;
                this.scheduleNext();
            }
        },
        refresh() {
            this.idleRetries = 0;
            return this.loadStatus();
        },
        onVisibility() {
            if (!document.hidden) this.loadStatus();
        },
        actionFailed(rsp, err) {
            const raw =
                (rsp && rsp.msg) ||
                (err && err.message) ||
                String(err || "") ||
                this.$t("book.explore.loadFailed");
            this.actionError = this.$t("settings.book_explore_index_action_failed", { error: raw });
            this.$alert("error", raw);
            console.warn("[book_explore_index] maintenance action failed", raw);
        },
        async doRebuild() {
            this.confirmRebuild = false;
            if (this.rebuildLoading) return;
            this.rebuildLoading = true;
            this.actionError = "";
            try {
                if (this.ensureEnabled) {
                    const ready = await this.ensureEnabled();
                    if (!ready) return;
                }
                const rsp = await this.$backend("/admin/book-explore/index/rebuild", { method: "POST" });
                if (rsp && rsp.err === "ok") {
                    this.$alert("success", this.$t("settings.book_explore_index_action_success"));
                    this.idleRetries = 0;
                    await this.loadStatus();
                } else {
                    this.actionFailed(rsp, null);
                }
            } catch (err) {
                this.actionFailed(null, err);
            } finally {
                this.rebuildLoading = false;
                this.scheduleNext();
            }
        },
        async doClear() {
            this.confirmClear = false;
            if (this.clearLoading) return;
            this.clearLoading = true;
            this.actionError = "";
            try {
                const rsp = await this.$backend("/admin/book-explore/index/clear", { method: "POST" });
                if (rsp && rsp.err === "ok") {
                    this.$emit("cleared");
                    this.$alert("success", this.$t("settings.book_explore_index_action_success"));
                    await this.loadStatus();
                } else {
                    this.actionFailed(rsp, null);
                }
            } catch (err) {
                this.actionFailed(null, err);
            } finally {
                this.clearLoading = false;
                this.scheduleNext();
            }
        },
    },
};
</script>

<style scoped>
.explore-index {
    padding-left: 32px;
    margin-top: 4px;
    max-width: 640px;
}

.explore-index-status-row {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 13px;
    color: var(--at-text-primary);
}

.explore-index-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    flex: 0 0 auto;
    background: var(--at-text-muted, #a4a097);
}

.explore-index-dot--idle {
    background: var(--at-color-info, #0075de);
}

.explore-index-dot--building,
.explore-index-dot--retrying {
    background: var(--at-color-primary, #1976d2);
}

.explore-index-dot--retrying {
    background: var(--at-color-warning, #dd5b00);
}

.explore-index-dot--ready {
    background: var(--at-color-success, #1aae39);
}

.explore-index-dot--error {
    background: var(--at-color-danger, #e03131);
}

.explore-index-progress-line {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 2px 12px;
    margin-top: 6px;
    font-size: 12px;
    color: var(--at-text-secondary);
}

.explore-index-progress-text,
.explore-index-eta {
    white-space: nowrap;
}

.explore-index-eta {
    font-variant-numeric: tabular-nums;
}

.explore-index-bar {
    margin-top: 6px;
}

.explore-index-failed,
.explore-index-last-error {
    margin-top: 6px;
    font-size: 12px;
    color: var(--at-text-secondary);
    word-break: break-word;
}

.explore-index-last-error {
    color: var(--at-color-danger, #e03131);
}

.explore-index-updated {
    margin-top: 6px;
    font-size: 12px;
    color: var(--at-text-secondary);
    font-variant-numeric: tabular-nums;
}

.explore-index-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-top: 12px;
}

.explore-index-tooltip-wrap {
    display: inline-flex;
}

.explore-index-action-error {
    margin-top: 8px;
    font-size: 12px;
    color: var(--at-color-danger, #e03131);
    word-break: break-word;
}
</style>
