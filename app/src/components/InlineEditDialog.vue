<template>
    <span
        class="inline-edit-dialog__trigger"
        role="button"
        tabindex="0"
        @click.stop="open"
        @keydown.enter.prevent.stop="open"
        @keydown.space.prevent.stop="open"
    >
        <slot></slot>
    </span>
    <AppDialog
        v-model="dialog"
        type="action"
        :title="title"
        :max-width="maxWidth"
        :confirm-text="confirmText"
        :dismiss-label="dismissLabel"
        @confirm="confirm"
    >
        <slot name="input" :value="draftValue" :updateValue="updateDraftValue"></slot>
    </AppDialog>
</template>

<script>
export default {
    name: 'InlineEditDialog',
    emits: ['update:modelValue', 'save'],
    props: {
        modelValue: { default: null },
        title: { type: String, default: '' },
        confirmText: { type: String, default: '' },
        dismissLabel: { type: String, default: '' },
        maxWidth: { type: [String, Number], default: 600 },
    },
    data() {
        return {
            dialog: false,
            draftValue: null,
        };
    },
    methods: {
        cloneValue(value) {
            if (Array.isArray(value)) return [...value];
            if (value && typeof value === 'object') return { ...value };
            return value;
        },
        open() {
            this.draftValue = this.cloneValue(this.modelValue);
            this.dialog = true;
        },
        updateDraftValue(value) {
            this.draftValue = value;
        },
        confirm() {
            this.$emit('update:modelValue', this.cloneValue(this.draftValue));
            this.dialog = false;
            this.$emit('save');
        },
    },
};
</script>

<style scoped>
.inline-edit-dialog__trigger {
    cursor: pointer;
}
</style>
