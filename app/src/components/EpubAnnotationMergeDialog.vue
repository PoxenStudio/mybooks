<template>
    <AppDialog
        v-model="visible"
        type="action"
        :title="$t('book.epubMergeTitle')"
        icon="mdi-merge"
        color="primary"
        width="640"
        :confirm-text="$t('book.epubMergeConfirm')"
        :confirm-disabled="!canSubmit"
        :confirm-loading="submitting"
        :dismiss-disabled="submitting || confirming || discarding"
        :hide-footer-button="!!result || needsConfirm"
        @confirm="onConfirm"
        @dismiss="onDismiss"
    >
        <div v-if="loading" class="d-flex justify-center py-6">
            <v-progress-circular indeterminate color="primary"></v-progress-circular>
        </div>

        <template v-else-if="running">
            <div class="text-body-2 mb-3">{{ stageText }}</div>
            <v-progress-linear :value="progress" color="primary" height="6" rounded></v-progress-linear>
        </template>

        <template v-else-if="needsConfirm">
            <div class="text-body-2 mb-3">{{ $t("book.epubMergeNeedsConfirmHint") }}</div>
            <v-alert density="compact" type="warning" class="mb-3" variant="text">
                {{ $t("book.epubMergeNeedsConfirm", { unlocated: pendingReport.unlocated || 0, total: pendingReport.annotations || 0 }) }}
            </v-alert>
            <div class="d-flex">
                <v-btn color="primary" :loading="confirming" :disabled="discarding" @click="confirmVariant">
                    {{ $t("book.epubMergeConfirmGenerate") }}
                </v-btn>
                <v-btn variant="text" class="ml-2" :disabled="confirming" :loading="discarding" @click="discardVariant">
                    {{ $t("book.epubMergeDiscard") }}
                </v-btn>
            </div>
        </template>

        <template v-else-if="result">
            <div class="text-body-2 mb-2">{{ resultText }}</div>
            <div class="text-caption text-medium-emphasis mb-3">{{ $t("book.epubMergeDownloadHint") }}</div>
            <div class="d-flex justify-center">
                <v-btn color="primary" :href="downloadUrl" target="_blank" rel="noopener" variant="flat">
                    <v-icon start>mdi-download</v-icon>
                    {{ $t("book.epubMergeDownload") }}
                </v-btn>
            </div>
        </template>

        <template v-else>
            <div v-if="total === 0" class="text-body-2 text-medium-emphasis py-4">{{ $t("book.epubMergeEmpty") }}</div>

            <template v-else>
                <div class="text-caption text-medium-emphasis mb-2">{{ $t("book.epubMergeSource") }}</div>
                <v-radio-group v-model="scope" density="compact" hide-details class="mt-0">
                    <v-radio value="self">
                        <template v-slot:label>
                            <span>{{ $t("book.epubMergeScopeSelf") }}</span>
                            <span class="text-caption text-medium-emphasis ml-2">{{ selfCount }}</span>
                        </template>
                    </v-radio>
                    <v-radio value="all" :disabled="othersTotal === 0">
                        <template v-slot:label>
                            <span>{{ $t("book.epubMergeScopeAll") }}</span>
                            <span class="text-caption text-medium-emphasis ml-2">{{ total }}</span>
                        </template>
                    </v-radio>
                    <v-radio value="users" :disabled="othersTotal === 0">
                        <template v-slot:label>
                            <span>{{ $t("book.epubMergeScopeUsers") }}</span>
                        </template>
                    </v-radio>
                </v-radio-group>
                <div v-if="othersTotal === 0" class="text-caption text-medium-emphasis mb-2">{{ $t("book.epubMergeNoOthers") }}</div>

                <v-card v-if="scope === 'users'" variant="outlined" class="mb-3 user-picker">
                    <div v-for="user in users" :key="user.readerId" class="d-flex align-center px-3 py-2">
                        <v-checkbox v-model="selected" :value="user.readerId" hide-details density="compact" class="mt-0"></v-checkbox>
                        <v-avatar size="28" class="mr-2">
                            <img v-if="user.avatar" :src="user.avatar" alt="" />
                            <span v-else class="text-caption">{{ initial(user.nickname) }}</span>
                        </v-avatar>
                        <span class="text-body-2">{{ user.nickname || "-" }}</span>
                        <v-spacer></v-spacer>
                        <span class="text-caption text-medium-emphasis">{{ $t("book.epubMergeCount", { count: user.count }) }}</span>
                    </div>
                </v-card>

                <div class="text-caption text-medium-emphasis mb-2">{{ $t("book.epubMergeMode") }}</div>
                <v-radio-group v-model="mode" density="compact" hide-details class="mt-0">
                    <v-radio value="overwrite" :label="$t('book.epubMergeOverwrite')"></v-radio>
                    <v-radio value="append" :label="$t('book.epubMergeAppend')"></v-radio>
                </v-radio-group>

                <div class="mt-3">
                    <v-checkbox v-model="writeProfiles" density="compact" hide-details class="mt-0" :label="$t('book.epubMergeWriteProfiles')"></v-checkbox>
                </div>
                <div class="text-caption text-medium-emphasis">{{ $t("book.epubMergeProfilesHint") }}</div>
                <div class="text-caption text-medium-emphasis mt-3">{{ $t("book.epubMergeHint") }}</div>
            </template>
        </template>
    </AppDialog>
</template>

<script>
const STAGE_KEYS = {
    queued: "epubStage_merge",
    collect: "epubStage_merge",
    backup: "epubStage_backup",
    merge: "epubStage_merge",
    preflight: "epubStage_merge",
    strip: "epubStage_strip",
    render: "epubStage_render",
    social: "epubStage_pack",
    pack: "epubStage_pack",
    validate: "epubStage_pack",
    done: "epubStage_done",
};

export default {
    name: "EpubAnnotationMergeDialog",
    data() {
        return {
            visible: false,
            loading: false,
            submitting: false,
            running: false,
            needsConfirm: false,
            confirming: false,
            discarding: false,
            bookId: null,
            total: 0,
            selfCount: 0,
            othersTotal: 0,
            users: [],
            scope: "self",
            mode: "overwrite",
            writeProfiles: true,
            selected: [],
            timer: null,
            stage: "",
            progress: 0,
            pendingReport: {},
            result: null,
        };
    },
    computed: {
        canSubmit() {
            if (this.loading || this.submitting || this.running || this.needsConfirm || this.result) return false;
            if (this.total === 0) return false;
            if (this.scope === "users") return this.selected.length > 0;
            return true;
        },
        stageText() {
            const key = STAGE_KEYS[this.stage] || "epubStage_merge";
            return this.$t("book." + key);
        },
        downloadUrl() {
            if (!this.result) return "";
            const base = this.result.downloadUrl || `/api/book/${this.bookId}.epub?variant=current`;
            const sep = base.includes("?") ? "&" : "?";
            return `${base}${sep}lang=${encodeURIComponent(this.$i18n.locale || "zh")}`;
        },
        resultText() {
            const stats = this.result?.stats || {};
            const summary = this.result?.summary || {};
            const report = this.result?.report || {};
            return this.$t("book.epubMergeDone", {
                annotations: stats.annotations ?? summary.annotations ?? 0,
                unlocated: report.unlocated ?? stats.unlocated ?? 0,
                skipped: summary.skipped ?? 0,
            });
        },
    },
    beforeUnmount() {
        this.stopPolling();
    },
    methods: {
        open(bookId) {
            this.stopPolling();
            this.bookId = bookId;
            this.scope = "self";
            this.mode = "overwrite";
            this.writeProfiles = true;
            this.selected = [];
            this.users = [];
            this.total = 0;
            this.selfCount = 0;
            this.othersTotal = 0;
            this.submitting = false;
            this.running = false;
            this.needsConfirm = false;
            this.confirming = false;
            this.discarding = false;
            this.pendingReport = {};
            this.result = null;
            this.stage = "";
            this.progress = 0;
            this.visible = true;
            this.loadSources();
        },
        onDismiss() {
            this.stopPolling();
        },
        loadSources() {
            this.loading = true;
            this.$backend(`/admin/book/${this.bookId}/epub-annotations/sources`)
                .then((rsp) => {
                    if (rsp.err !== "ok") {
                        this.$alert("error", rsp.msg);
                        return;
                    }
                    this.total = rsp.total || 0;
                    this.selfCount = rsp.self?.count || 0;
                    this.othersTotal = rsp.othersTotal || 0;
                    this.users = rsp.users || [];
                    if (this.othersTotal === 0) this.scope = "self";
                })
                .finally(() => {
                    this.loading = false;
                });
        },
        initial(name) {
            return (name || "?").slice(0, 1);
        },
        onConfirm() {
            if (!this.canSubmit) return;
            const body = {
                scope: this.scope,
                readerIds: this.scope === "users" ? this.selected : [],
                mode: this.mode,
                writeProfiles: this.writeProfiles,
            };
            this.submitting = true;
            this.$backend(`/admin/book/${this.bookId}/epub-annotations/merge`, {
                method: "POST",
                body: JSON.stringify(body),
            })
                .then((rsp) => {
                    if (rsp.err !== "ok") {
                        this.$alert("error", rsp.msg);
                        return;
                    }
                    this.running = true;
                    this.stage = "queued";
                    this.progress = 0;
                    this.poll();
                })
                .finally(() => {
                    this.submitting = false;
                });
        },
        poll() {
            const check = () => {
                this.$backend(`/admin/book/${this.bookId}/epub-variants/current`)
                    .then((rsp) => {
                        if (rsp.err !== "ok") {
                            this.$alert("error", rsp.msg);
                            this.running = false;
                            return;
                        }
                        const state = rsp.variant || {};
                        if (state.stage) this.stage = state.stage;
                        if (typeof state.progress === "number") this.progress = state.progress;
                        if (["queued", "running", "pending"].includes(state.status)) {
                            this.timer = setTimeout(check, 1200);
                            return;
                        }
                        if (state.status === "succeeded") {
                            this.running = false;
                            this.result = {
                                downloadUrl: state.downloadUrl || `/api/book/${this.bookId}.epub?variant=current`,
                                stats: state.stats || {},
                                summary: state.summary || {},
                                report: state.report || {},
                            };
                            this.$emit("done");
                            return;
                        }
                        if (state.status === "needs_confirm") {
                            this.running = false;
                            this.needsConfirm = true;
                            this.pendingReport = state.report || {};
                            return;
                        }
                        this.running = false;
                        this.$alert("error", state.error?.message || this.$t("book.epubMergeFailed", { msg: "" }));
                    })
                    .catch(() => {
                        this.timer = setTimeout(check, 2000);
                    });
            };
            check();
        },
        confirmVariant() {
            if (this.confirming) return;
            this.confirming = true;
            this.$backend(`/admin/book/${this.bookId}/epub-variants/current/confirm`, { method: "POST" })
                .then((rsp) => {
                    if (rsp.err !== "ok") {
                        this.$alert("error", rsp.msg);
                        return;
                    }
                    this.needsConfirm = false;
                    this.running = true;
                    this.stage = "pack";
                    this.poll();
                })
                .finally(() => {
                    this.confirming = false;
                });
        },
        discardVariant() {
            if (this.discarding) return;
            this.discarding = true;
            this.$backend(`/admin/book/${this.bookId}/epub-variants/current/discard`, { method: "POST" })
                .then((rsp) => {
                    if (rsp.err !== "ok") {
                        this.$alert("error", rsp.msg);
                        return;
                    }
                    this.needsConfirm = false;
                    this.visible = false;
                })
                .finally(() => {
                    this.discarding = false;
                });
        },
        stopPolling() {
            if (this.timer) {
                clearTimeout(this.timer);
                this.timer = null;
            }
        },
    },
};
</script>

<style scoped>
.user-picker {
    max-height: 220px;
    overflow-y: auto;
}
</style>
