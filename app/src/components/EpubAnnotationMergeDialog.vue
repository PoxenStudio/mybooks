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
        :dismiss-disabled="submitting"
        @confirm="onConfirm"
    >
        <div v-if="loading" class="d-flex justify-center py-6">
            <v-progress-circular indeterminate color="primary"></v-progress-circular>
        </div>

        <template v-else-if="running">
            <div class="body-2 mb-3">{{ $t("book.epubStage_" + (stage || "backup")) }}</div>
            <v-progress-linear :value="progress" color="primary" height="6" rounded></v-progress-linear>
        </template>

        <template v-else>
            <div v-if="total === 0" class="body-2 text--secondary py-4">{{ $t("book.epubMergeEmpty") }}</div>

            <template v-else>
                <div class="caption text--secondary mb-2">{{ $t("book.epubMergeSource") }}</div>
                <v-radio-group v-model="scope" dense hide-details class="mt-0">
                    <v-radio value="self">
                        <template v-slot:label>
                            <span>{{ $t("book.epubMergeScopeSelf") }}</span>
                            <span class="caption text--secondary ml-2">{{ selfCount }}</span>
                        </template>
                    </v-radio>
                    <v-radio value="all" :disabled="othersTotal === 0">
                        <template v-slot:label>
                            <span>{{ $t("book.epubMergeScopeAll") }}</span>
                            <span class="caption text--secondary ml-2">{{ total }}</span>
                        </template>
                    </v-radio>
                    <v-radio value="users" :disabled="othersTotal === 0">
                        <template v-slot:label>
                            <span>{{ $t("book.epubMergeScopeUsers") }}</span>
                        </template>
                    </v-radio>
                </v-radio-group>
                <div v-if="othersTotal === 0" class="caption text--secondary mb-2">{{ $t("book.epubMergeNoOthers") }}</div>

                <v-card v-if="scope === 'users'" outlined class="mb-3 user-picker">
                    <div v-for="user in users" :key="user.readerId" class="d-flex align-center px-3 py-2">
                        <v-checkbox v-model="selected" :value="user.readerId" hide-details dense class="mt-0"></v-checkbox>
                        <v-avatar size="28" class="mr-2">
                            <img v-if="user.avatar" :src="user.avatar" alt="" />
                            <span v-else class="caption">{{ initial(user.nickname) }}</span>
                        </v-avatar>
                        <span class="body-2">{{ user.nickname || "-" }}</span>
                        <v-spacer></v-spacer>
                        <span class="caption text--secondary">{{ $t("book.epubMergeCount", { count: user.count }) }}</span>
                    </div>
                </v-card>

                <div class="caption text--secondary mb-2">{{ $t("book.epubMergeMode") }}</div>
                <v-radio-group v-model="mode" dense hide-details class="mt-0">
                    <v-radio value="overwrite" :label="$t('book.epubMergeOverwrite')"></v-radio>
                    <v-radio value="append" :label="$t('book.epubMergeAppend')"></v-radio>
                </v-radio-group>

                <div class="d-flex align-center mt-3">
                    <v-switch v-model="writeProfiles" dense hide-details class="mt-0" :label="$t('book.epubMergeWriteProfiles')"></v-switch>
                </div>
                <div class="caption text--secondary">{{ $t("book.epubMergeProfilesHint") }}</div>
                <div class="caption text--secondary mt-3">{{ $t("book.epubMergeHint") }}</div>
            </template>
        </template>
    </AppDialog>
</template>

<script>
export default {
    name: "EpubAnnotationMergeDialog",
    data() {
        return {
            visible: false,
            loading: false,
            submitting: false,
            running: false,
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
        };
    },
    computed: {
        canSubmit() {
            if (this.loading || this.submitting || this.running) return false;
            if (this.total === 0) return false;
            if (this.scope === "users") return this.selected.length > 0;
            return true;
        },
    },
    beforeDestroy() {
        this.stopPolling();
    },
    methods: {
        open(bookId) {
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
            this.visible = true;
            this.loadSources();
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
                    this.stage = "backup";
                    this.progress = 0;
                    this.poll(rsp.task.revisionId);
                })
                .finally(() => {
                    this.submitting = false;
                });
        },
        poll(revisionId) {
            const check = () => {
                this.$backend(`/admin/book/${this.bookId}/revisions/${revisionId}`)
                    .then((rsp) => {
                        if (rsp.err !== "ok") {
                            this.$alert("error", rsp.msg);
                            this.running = false;
                            this.visible = false;
                            return;
                        }
                        const log = rsp.revision || {};
                        if (log.stage) this.stage = log.stage;
                        if (typeof log.progress === "number") this.progress = log.progress;
                        if (log.status === "running") {
                            this.timer = setTimeout(check, 1200);
                            return;
                        }
                        this.running = false;
                        if (log.status === "succeeded") {
                            const summary = log.summary || {};
                            this.$alert(
                                "success",
                                this.$t("book.epubMergeDone", {
                                    annotations: log.stats?.annotations ?? summary.annotations ?? 0,
                                    unlocated: log.stats?.unlocated ?? summary.unlocated ?? 0,
                                    skipped: summary.skipped ?? 0,
                                })
                            );
                            this.visible = false;
                            this.$emit("done");
                            return;
                        }
                        this.$alert("error", this.$t("book.epubMergeFailed", { msg: log.error?.message || "" }));
                    })
                    .catch(() => {
                        this.timer = setTimeout(check, 2000);
                    });
            };
            check();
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
