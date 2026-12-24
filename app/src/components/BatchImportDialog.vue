<template>
    <AppDialog
        v-model="show"
        type="action"
        :title="$t('upload.batchTitle')"
        color="blue-darken-4"
        max-width="600"
        transition="dialog-bottom-transition"
        card-class="upload-dialog-card"
        toolbar-class="upload-dialog-toolbar"
        :dismiss-label="$t('upload.batchClose')"
        :dismiss-disabled="importing"
        :confirm-text="importing ? $t('upload.batchCancel') : $t('upload.batchClose')"
        :confirm-color="importing ? 'error' : 'primary'"
        :confirm-loading="cancelling"
        @dismiss="close"
        @confirm="importing ? cancelImport() : close()"
    >
                <div class="mb-2">{{ $t('upload.batchFileCount', { count: items.length || fileCount }) }}</div>
                <v-progress-linear
                    v-if="importing"
                    :value="progressPercent"
                    height="20"
                    color="success"
                    class="mb-3"
                >
                    <strong class="batch-progress-text">
                        {{ $t('upload.batchImporting', { processed: processedCount, total: totalCount }) }}
                    </strong>
                </v-progress-linear>
                <div v-else class="mb-3 font-weight-medium">
                    {{ cancelled ? $t('upload.batchCancelled') : $t('upload.batchCompleted') }}
                </div>

                <v-table density="compact" fixed-header height="320px">
                    <template v-slot:default>
                        <thead>
                            <tr>
                                <th class="batch-status-col"></th>
                                <th></th>
                            </tr>
                        </thead>
                        <tbody>
                            <tr v-for="item in items" :key="item.id">
                                <td>
                                    <v-chip size="small" v-if="item.status == 'imported'" color="primary" class="text-white">{{ $t('imports.status.imported') }}</v-chip>
                                    <v-chip size="small" v-else-if="item.status == 'exist'">{{ $t('imports.status.exist') }}</v-chip>
                                    <v-chip size="small" v-else-if="item.status == 'ready'" color="success" class="text-black">{{ $t('imports.status.ready') }}</v-chip>
                                    <v-chip size="small" v-else-if="item.status == 'drop'" color="warning" class="text-black">{{ $t('imports.status.drop') }}</v-chip>
                                    <v-chip size="small" v-else-if="item.status == 'invalid'" color="error" class="text-black">{{ $t('imports.status.invalid') }}</v-chip>
                                    <v-chip size="small" v-else-if="item.status == 'missed'" color="error" class="text-black">{{ $t('imports.status.missed') }}</v-chip>
                                    <v-chip size="small" v-else-if="item.status == 'permission'" color="error" class="text-black">{{ $t('imports.status.permission') }}</v-chip>
                                    <v-chip size="small" v-else color="grey-darken-1" class="text-white">{{ $t('imports.status.new') }}</v-chip>
                                </td>
                                <td class="text-truncate batch-title-cell">
                                    <a v-if="item.book_id" target="_blank" :href="`/book/${item.book_id}`">{{ item.title || item.name }}</a>
                                    <span v-else>{{ item.title || item.name }}</span>
                                </td>
                            </tr>
                        </tbody>
                    </template>
                </v-table>
    </AppDialog>
</template>

<script>
export default {
    props: {
        modelValue: {
            type: Boolean,
            default: false,
        },
        importId: {
            type: [Number, String],
            default: null,
        },
        fileCount: {
            type: Number,
            default: 0,
        },
    },
    data: () => ({
        items: [],
        importing: true,
        cancelling: false,
        cancelled: false,
        processedCount: 0,
        totalCount: 0,
        pollTimer: null,
    }),
    computed: {
        show: {
            get() {
                return this.modelValue;
            },
            set(val) {
                this.$emit('update:modelValue', val);
            },
        },
        progressPercent() {
            if (!this.totalCount) return 0;
            const pct = Math.round((this.processedCount / this.totalCount) * 100);
            return Math.min(100, Math.max(0, pct));
        },
    },
    watch: {
        modelValue(val) {
            if (val && this.importId) {
                this.startPolling();
            } else {
                this.stopPolling();
            }
        },
        importId(val) {
            if (val && this.show) {
                this.items = [];
                this.importing = true;
                this.cancelled = false;
                this.startPolling();
            }
        },
    },
    beforeUnmount() {
        this.stopPolling();
    },
    methods: {
        startPolling() {
            this.stopPolling();
            this.poll();
        },
        stopPolling() {
            if (this.pollTimer) {
                clearTimeout(this.pollTimer);
                this.pollTimer = null;
            }
        },
        poll() {
            this.$backend(`/book/upload/batch/status?import_id=${this.importId}`)
                .then((rsp) => {
                    if (rsp.err !== 'ok') {
                        this.$alert('error', rsp.msg);
                        this.importing = false;
                        return;
                    }
                    this.items = rsp.items || [];
                    this.totalCount = this.items.length;
                    this.processedCount = this.items.filter((i) => i.status !== 'ready' && i.status !== 'new').length;
                    this.importing = !!rsp.importing;
                    if (this.importing) {
                        this.pollTimer = setTimeout(() => this.poll(), 1500);
                    }
                })
                .catch(() => {
                    // 网络错误时继续重试，避免误判为已完成
                    this.pollTimer = setTimeout(() => this.poll(), 2000);
                });
        },
        cancelImport() {
            this.cancelling = true;
            this.$backend('/book/upload/batch/cancel', {
                method: 'POST',
                body: JSON.stringify({ import_id: this.importId }),
            })
                .then((rsp) => {
                    if (rsp.err !== 'ok') {
                        this.$alert('error', rsp.msg);
                        return;
                    }
                    this.cancelled = true;
                })
                .finally(() => {
                    this.cancelling = false;
                });
        },
        close() {
            this.show = false;
            this.stopPolling();
        },
    },
};
</script>

<style scoped>
.batch-progress-text {
    color: var(--at-text-inverse);
    font-size: 12px;
    font-weight: 500;
}
.batch-status-col {
    width: 90px;
}
.batch-title-cell {
    max-width: 380px;
}
.upload-dialog-card {
    border-radius: var(--at-radius-dialog, 12px) !important;
}
.upload-dialog-toolbar {
    border-radius: var(--at-radius-dialog, 12px) var(--at-radius-dialog, 12px) 0 0 !important;
    overflow: hidden;
}
</style>
