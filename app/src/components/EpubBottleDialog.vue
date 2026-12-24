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
            <v-btn variant="text" color="primary" :disabled="loading || submitting || running" @click="openAdd">
                <v-icon start>mdi-plus</v-icon>
                {{ $t("book.epubBottleAdd") }}
            </v-btn>
            <v-spacer></v-spacer>
            <span class="text-caption text-medium-emphasis">{{ $t("book.epubBottleCount", { count: items.length }) }}</span>
        </div>

        <div v-if="loading" class="d-flex justify-center py-6">
            <v-progress-circular indeterminate color="primary"></v-progress-circular>
        </div>

        <template v-else>
            <template v-if="running">
                <div class="text-body-2 mb-2">{{ $t("book.epubStage_" + (stage || "backup")) }}</div>
                <v-progress-linear :value="progress" color="primary" height="6" rounded class="mb-3"></v-progress-linear>
            </template>

            <div class="bottle-list">
                <div v-if="pending.length === 0 && items.length === 0" class="bottle-empty">
                    <v-icon size="32" class="bottle-empty__icon">mdi-bottle-tonic-outline</v-icon>
                    <span class="bottle-empty__text">{{ $t("book.epubBottleEmpty") }}</span>
                </div>

                <div v-for="entry in pending" :key="entry.key" class="bottle-row pending">
                    <v-avatar size="32" class="bottle-avatar">
                        <span class="bottle-avatar__initial">{{ initial(entry.nickname) }}</span>
                    </v-avatar>
                    <div class="flex-grow-1 bottle-row__content">
                        <div class="d-flex align-center">
                            <span class="bottle-row__name">{{ entry.nickname }}</span>
                            <v-chip size="small" class="bottle-row__chip ml-2 text-white" color="primary">{{ $t("book.epubBottlePending") }}</v-chip>
                        </div>
                        <div class="bottle-row__text">
                            <span v-if="entry.address" class="bottle-row__address">{{ entry.address }}</span>
                            <span v-if="entry.address" class="bottle-row__sep">·</span>
                            <span class="bottle-row__message">{{ entry.message }}</span>
                        </div>
                    </div>
                </div>

                <div v-for="item in items" :key="item.id" class="bottle-row">
                    <v-avatar size="32" class="bottle-avatar">
                        <span class="bottle-avatar__initial">{{ initial(item.nickname) }}</span>
                    </v-avatar>
                    <div class="flex-grow-1 bottle-row__content">
                        <div class="bottle-row__name">{{ item.nickname }}</div>
                        <div class="bottle-row__text">
                            <span v-if="item.address" class="bottle-row__address">{{ item.address }}</span>
                            <span v-if="item.address" class="bottle-row__sep">·</span>
                            <span class="bottle-row__message">{{ item.message }}</span>
                        </div>
                    </div>
                    <span class="bottle-row__time">{{ shortTime(item.createdAt) }}</span>
                </div>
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
    beforeUnmount() {
        this.stopPolling();
    },
    methods: {
        open(bookId) {
            this.bookId = bookId;
            this.items = [];
            this.pending = [];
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
            });
        },
        onAdd(entry) {
            this.seq += 1;
            this.pending = [{ ...entry, key: `pending-${this.seq}` }];
        },
        onConfirm() {
            if (!this.canSubmit) return;
            const user = this.$store.state.user || {};
            const avatar = this.avatarFile(user.avatar);
            const body = { add: this.pending.map(({ key: _key, ...rest }) => rest) };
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
                        if (log.status === "succeeded" || log.status === "backup_expired") {
                            this.$alert(
                                "success",
                                this.$t("book.epubBottleDone", { count: log.stats?.bottles ?? 0 })
                            );
                            this.visible = false;
                            this.$emit("done");
                            return;
                        }
                        this.running = false;
                        this.$alert("error", log.error?.message || this.$t("book.epubRevisionFailed"));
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
.bottle-empty {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 8px;
    padding: 24px 0;
    color: var(--at-text-secondary);
}

.bottle-empty__icon {
    color: var(--at-text-muted);
}

.bottle-empty__text {
    font-size: 13px;
    line-height: 1.4;
}

.bottle-list {
    max-height: 360px;
    padding-right: 4px;
    overflow-y: auto;
    overscroll-behavior: contain;
}

.bottle-list::-webkit-scrollbar {
    width: 6px;
}

.bottle-list::-webkit-scrollbar-thumb {
    border-radius: 3px;
    background: var(--at-border);
}

.bottle-row {
    display: flex;
    align-items: flex-start;
    gap: 12px;
    padding: 12px 0;
}

.bottle-row + .bottle-row {
    border-top: 1px solid var(--at-border-soft);
}

.bottle-row.pending {
    margin-bottom: 8px;
    padding: 12px;
    border: 1px solid var(--at-border);
    border-radius: var(--at-radius-md);
    background: var(--at-bg-subtle-soft);
}

.bottle-row.pending + .bottle-row:not(.pending) {
    border-top: none;
}

.bottle-avatar {
    flex-shrink: 0;
    border: 1px solid var(--at-border);
    background: var(--at-bg-subtle-strong);
}

.bottle-avatar__initial {
    font-size: 14px;
    font-weight: 600;
    color: var(--at-text-secondary);
}

.bottle-row__content {
    min-width: 0;
}

.bottle-row__name {
    font-size: 14px;
    font-weight: 500;
    line-height: 1.5;
    color: var(--at-text-body);
}

.bottle-row__chip {
    flex-shrink: 0;
}

.bottle-row__text {
    font-size: 14px;
    line-height: 1.5;
    color: var(--at-text-body);
    overflow-wrap: anywhere;
}

.bottle-row__address,
.bottle-row__sep {
    color: var(--at-text-secondary);
}

.bottle-row__sep {
    margin: 0 4px;
}

.bottle-row__time {
    flex-shrink: 0;
    margin-left: 12px;
    font-size: 13px;
    line-height: 1.4;
    color: var(--at-text-secondary);
    white-space: nowrap;
}
</style>
