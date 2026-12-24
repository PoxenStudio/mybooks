<template>
    <div>
        <AppDialog
            v-model="internalValue"
            type="action"
            :title="$t('book.association.dialogTitle')"
            icon="mdi-book-multiple"
            max-width="720"
            :confirm-text="$t('book.association.save')"
            :confirm-loading="saving"
            :confirm-disabled="!canEdit || loading"
            @confirm="save"
        >
            <v-progress-linear v-if="loading" indeterminate></v-progress-linear>
            <template v-else>
                <div v-if="!rows.length && !pending.length" class="text-center text-medium-emphasis py-4">
                    {{ $t('book.association.empty') }}
                </div>

                <div
                    v-for="row in rows"
                    :key="'row-' + row.book_id"
                    class="assoc-row"
                    :class="{ 'assoc-row--removed': row.removed }"
                >
                    <v-select
                        v-model="row.category"
                        :items="categoryItems"
                        class="assoc-category"
                        density="compact"
                        variant="outlined"
                        hide-details
                        :disabled="!canEdit || row.removed"
                    item-title="text" ></v-select>
                    <v-img :src="row.thumb" class="assoc-cover"></v-img>
                    <div class="assoc-info">
                        <div class="assoc-title text-truncate">{{ row.title }}</div>
                        <div class="text-caption text-medium-emphasis text-truncate">{{ row.author }}</div>
                        <div class="text-caption text-medium-emphasis text-truncate">
                            {{ row.publisher }}<span v-if="row.pubdate"> · {{ row.pubdate }}</span>
                        </div>
                    </div>
                    <v-btn
                        v-if="canEdit"
                        icon
                        size="small"
                        :title="row.removed ? $t('book.association.undo') : $t('book.association.remove')"
                        @click="row.removed = !row.removed" variant="text">
                        <v-icon :color="row.removed ? 'success' : 'grey'">
                            {{ row.removed ? 'mdi-undo' : 'mdi-close' }}
                        </v-icon>
                    </v-btn>
                </div>

                <v-divider v-if="canEdit && (rows.length || pending.length)" class="my-3"></v-divider>

                <div v-for="(row, idx) in pending" :key="'pending-' + idx" class="assoc-row">
                    <v-select
                        v-model="row.category"
                        :items="categoryItems"
                        class="assoc-category"
                        density="compact"
                        variant="outlined"
                        hide-details
                    item-title="text" ></v-select>
                    <v-autocomplete
                        v-model="row.book_id"
                        :items="row.options"
                        :loading="row.searching"
                        item-title="title"
                        item-value="id"
                        :label="$t('book.association.searchPlaceholder')"
                        :no-data-text="$t('book.association.searchHint')"
                        class="assoc-search"
                        density="compact"
                        variant="outlined"
                        hide-details
                        no-filter
                        @update:search="onQuery(row, $event)"
                        @update:model-value="onPick(row)"
                    >
                        <template #item="{ props, item }">
                            <v-list-item v-bind="props" :title="null">
                                <v-list-item-title>{{ item.title }}</v-list-item-title>
                                <v-list-item-subtitle>
                                    {{ [item.author, item.publisher, item.pubdate].filter(Boolean).join(' · ') }}
                                </v-list-item-subtitle>
                            </v-list-item>
                        </template>
                    </v-autocomplete>
                    <v-btn icon size="small" @click="removePending(idx)" variant="text">
                        <v-icon>mdi-close</v-icon>
                    </v-btn>
                </div>

                <div v-if="canEdit" class="mt-2">
                    <v-btn variant="text" color="primary" size="small" @click="addPending">
                        <v-icon start size="small">mdi-plus</v-icon>{{ $t('book.association.addRow') }}
                    </v-btn>
                </div>
            </template>
        </AppDialog>
    </div>
</template>

<script>
export default {
    name: 'BookAssociationsDialog',
    props: {
        modelValue: { type: Boolean, default: false },
        book: { type: Object, required: true },
        defaultCategory: { type: String, default: 'translation' },
        canEdit: { type: Boolean, default: false },
    },
    data() {
        return {
            loading: false,
            saving: false,
            rows: [],
            pending: [],
            originCategories: {},
        };
    },
    computed: {
        internalValue: {
            get() { return this.modelValue; },
            set(v) { this.$emit('update:modelValue', v); },
        },
        categoryItems() {
            return [
                { text: this.$t('book.association.original'), value: 'original' },
                { text: this.$t('book.association.translation'), value: 'translation' },
                { text: this.$t('book.association.translator'), value: 'translator' },
                { text: this.$t('book.association.publisher'), value: 'publisher' },
                { text: this.$t('book.association.pubdate'), value: 'pubdate' },
            ];
        },
    },
    watch: {
        modelValue(v) {
            if (v) this.load();
        },
    },
    methods: {
        async load() {
            if (!this.book || !this.book.id) return;
            this.loading = true;
            try {
                const rsp = await this.$backend(`/book/${this.book.id}/associations`);
                if (rsp.err !== 'ok') {
                    this.rows = [];
                    this.pending = [];
                    return;
                }
                this.rows = (rsp.books || []).map((b) => ({
                    book_id: b.id,
                    title: b.title,
                    author: b.author || '',
                    publisher: b.publisher || '',
                    pubdate: b.pubdate || '',
                    thumb: b.thumb || b.img || '',
                    category: b.association_category || this.defaultCategory,
                    removed: false,
                }));
                this.originCategories = {};
                this.rows.forEach((row) => { this.originCategories[row.book_id] = row.category; });
                this.pending = [];
            } catch (e) {
                this.rows = [];
                this.pending = [];
            } finally {
                this.loading = false;
            }
        },
        addPending() {
            this.pending.push({
                category: this.defaultCategory,
                book_id: null,
                query: '',
                options: [],
                searching: false,
                seq: 0,
                timer: null,
            });
        },
        removePending(index) {
            const row = this.pending[index];
            if (row && row.timer) clearTimeout(row.timer);
            this.pending.splice(index, 1);
        },
        onQuery(row, text) {
            row.query = text || '';
            const selected = (row.options || []).find((item) => item.id === row.book_id);
            if (selected && selected.title === row.query) return;
            if (row.timer) clearTimeout(row.timer);
            if (!row.query.trim()) {
                row.options = [];
                return;
            }
            row.timer = setTimeout(() => this.search(row), 300);
        },
        async search(row) {
            const query = (row.query || '').trim();
            if (!query) {
                row.options = [];
                return;
            }
            row.searching = true;
            row.seq += 1;
            const seq = row.seq;
            try {
                const escaped = query.replace(/\\/g, '\\\\').replace(/"/g, '\\"');
                const rsp = await this.$backend(
                    `/search?title=${encodeURIComponent(`title:"${escaped}"`)}&exclude=${this.book.id}&order=id&size=10`
                );
                if (seq !== row.seq) return;
                row.options = rsp.err === 'ok' ? (rsp.books || []) : [];
            } catch (e) {
                if (seq === row.seq) row.options = [];
            } finally {
                if (seq === row.seq) row.searching = false;
            }
        },
        onPick(row) {
            const item = (row.options || []).find((entry) => entry.id === row.book_id);
            if (!item) return;
            row.title = item.title;
            row.publisher = item.publisher || '';
            row.pubdate = item.pubdate || '';
        },
        async save() {
            if (!this.canEdit || this.saving) return;
            const additions = this.pending
                .filter((row) => row.book_id)
                .map((row) => ({ book_id: row.book_id, category: row.category }));
            const deletions = this.rows.filter((row) => row.removed).map((row) => row.book_id);
            const updates = this.rows
                .filter((row) => !row.removed && this.originCategories[row.book_id] !== row.category)
                .map((row) => ({ book_id: row.book_id, category: row.category }));
            this.saving = true;
            try {
                const rsp = await this.$backend(`/book/${this.book.id}/associations/save`, {
                    method: 'POST',
                    body: JSON.stringify({ additions, updates, deletions }),
                });
                if (rsp.err !== 'ok') {
                    this.$alert('error', rsp.msg || rsp.err);
                    return;
                }
                this.$alert('success', this.$t('book.association.saved'));
                this.$emit('changed');
                this.internalValue = false;
            } catch (e) {
                this.$alert('error', this.$t('book.association.saveFailed'));
            } finally {
                this.saving = false;
            }
        },
    },
};
</script>

<style scoped>
.assoc-row {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 6px 0;
}
.assoc-row--removed {
    opacity: 0.5;
    text-decoration: line-through;
}
.assoc-category {
    flex: 0 0 120px;
    max-width: 120px;
}
.assoc-cover {
    flex: 0 0 38px;
    width: 38px;
    height: 50px;
    border-radius: 3px;
    background: transparent;
}
.assoc-info {
    flex: 1 1 auto;
    min-width: 0;
}
.assoc-title {
    font-weight: 600;
}
.assoc-search {
    flex: 1 1 auto;
    min-width: 0;
}
</style>
