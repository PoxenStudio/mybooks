<template>
    <AppDialog
        v-model="visible"
        type="action"
        :title="$t('book.epubBottleTitle')"
        icon="mdi-bottle-tonic-outline"
        color="primary"
        width="640"
        :confirm-text="$t('book.epubBottleWrite')"
        :confirm-disabled="!canSubmit"
        :confirm-loading="submitting"
        :dismiss-disabled="submitting"
        @confirm="onConfirm"
    >
        <div class="d-flex align-center mb-3">
            <v-btn text color="primary" :disabled="loading || submitting || running" @click="openAdd">
                <v-icon left>mdi-plus</v-icon>
                {{ $t("book.epubBottleAdd") }}
            </v-btn>
            <v-spacer></v-spacer>
            <span class="caption text--secondary">{{ $t("book.epubBottleCount", { count: items.length }) }}</span>
        </div>

        <div v-if="loading" class="d-flex justify-center py-6">
            <v-progress-circular indeterminate color="primary"></v-progress-circular>
        </div>

        <template v-else>
            <template v-if="running">
                <div class="body-2 mb-2">{{ $t("book.epubStage_" + (stage || "backup")) }}</div>
                <v-progress-linear :value="progress" color="primary" height="6" rounded class="mb-3"></v-progress-linear>
            </template>

            <div v-if="pending.length === 0 && items.length === 0" class="body-2 text--secondary py-4">
                {{ $t("book.epubBottleEmpty") }}
            </div>

            <div v-for="entry in pending" :key="entry.key" class="bottle-row pending">
                <v-avatar size="32" class="mr-3">
                    <span class="caption">{{ initial(entry.nickname) }}</span>
                </v-avatar>
                <div class="flex-grow-1">
                    <div class="d-flex align-center">
                        <span class="body-2 font-weight-medium">{{ entry.nickname }}</span>
                        <v-chip small class="ml-2" color="primary" text-color="white">{{ $t("book.epubBottlePending") }}</v-chip>
                    </div>
                    <div class="body-2">
                        <span class="text--secondary">{{ entry.address }}</span>
                        <span class="mx-1 text--secondary">·</span>
                        <span>{{ entry.message }}</span>
                    </div>
                </div>
            </div>

            <div v-for="item in items" :key="item.id" class="bottle-row">
                <v-avatar size="32" class="mr-3">
                    <span class="caption">{{ initial(item.nickname) }}</span>
                </v-avatar>
                <div class="flex-grow-1">
                    <div class="body-2 font-weight-medium">{{ item.nickname }}</div>
                    <div class="body-2">
                        <span class="text--secondary">{{ item.address }}</span>
                        <span class="mx-1 text--secondary">·</span>
                        <span>{{ item.message }}</span>
                    </div>
                </div>
                <span class="caption text--secondary">{{ shortTime(item.createdAt) }}</span>
            </div>
        </template>

        <EpubBottleAddDialog ref="add_dialog" @add="onAdd"></EpubBottleAddDialog>
    </AppDialog>
</template>

<script>
export default {
    name: "EpubBottleDialog",
    data() {
        return {
            visible: false,
            loading: false,
            submitting: false,
            running: false,
            bookId: null,
            items: [],
            annotations: [],
            chapters: [],
            pending: [],
            timer: null,
            seq: 0,
            stage: "",
            progress: 0,
        };
    },
    computed: {
        canSubmit() {
            return !this.loading && !this.submitting && !this.running && this.pending.length > 0;
        },
    },
    beforeDestroy() {
        this.stopPolling();
    },
    methods: {
        open(bookId) {
            this.bookId = bookId;
            this.items = [];
            this.pending = [];
            this.annotations = [];
            this.chapters = [];
            this.submitting = false;
            this.running = false;
            this.visible = true;
            this.load();
        },
        load() {
            this.loading = true;
            this.$backend(`/admin/book/${this.bookId}/epub-bottles`)
                .then((rsp) => {
                    if (rsp.err !== "ok") {
                        this.$alert("error", rsp.msg);
                        return;
                    }
                    this.items = rsp.items || [];
                    this.annotations = rsp.annotations || [];
                    this.chapters = rsp.chapters || [];
                })
                .finally(() => {
                    this.loading = false;
                });
        },
        openAdd() {
            const user = this.$store.state.user || {};
            this.$refs.add_dialog.open({
                nickname: user.nickname || "",
                avatar: user.avatar || "",
                chapters: this.chapters,
                annotations: this.annotations,
            });
        },
        onAdd(entry) {
            this.seq += 1;
            this.pending.unshift({ ...entry, key: `pending-${this.seq}` });
        },
        onConfirm() {
            if (!this.canSubmit) return;
            const user = this.$store.state.user || {};
            const avatar = this.avatarFile(user.avatar);
            const body = { add: this.pending.map(({ key, ...rest }) => rest) };
            if (avatar && this.pending.some((item) => item.useAvatar !== false)) body.avatar = avatar;
            this.submitting = true;
            this.$backend(`/admin/book/${this.bookId}/epub-bottles`, {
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
                            this.pending = [];
                            this.$alert(
                                "success",
                                this.$t("book.epubBottleDone", { count: log.stats?.bottles ?? 0 })
                            );
                            this.load();
                            this.$emit("done");
                            return;
                        }
                        this.$alert("error", log.error?.message || "");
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
        avatarFile(url) {
            if (!url) return "";
            return String(url).split("?")[0].split("/").pop();
        },
        initial(name) {
            return (name || "?").slice(0, 1);
        },
        shortTime(value) {
            if (!value) return "";
            return String(value).replace("T", " ").slice(0, 16);
        },
    },
};
</script>

<style scoped>
.bottle-row {
    display: flex;
    align-items: flex-start;
    padding: 12px 0;
}
.bottle-row.pending {
    background: color-mix(in srgb, var(--primary-color, #1976d2) 6%, transparent);
}
</style>
