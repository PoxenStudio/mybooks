<template>
    <AppDialog
        :model-value="modelValue"
        type="action"
        :title="$t('settings.module_dialog_title')"
        icon="mdi-puzzle-outline"
        color="primary"
        max-width="560"
        :persistent="false"
        dismiss-icon
        :confirm-text="$t('settings.module_dialog_save')"
        @update:model-value="$emit('update:modelValue', $event)"
        @confirm="confirm"
    >
        <div v-for="mod in moduleDefs" :key="mod.id" class="mb-3">
            <v-checkbox
                :model-value="local[mod.id]"
                :label="$t(mod.label)"
                hide-details
                density="compact"
                class="mt-0"
                @update:model-value="onToggle(mod.id, $event)"
            ></v-checkbox>
            <div class="text-caption text-medium-emphasis ml-8">{{ $t(mod.tips) }}</div>
        </div>
    </AppDialog>
</template>

<script>
const MODULE_DEFS = [
    { id: "multiuser", label: "settings.enable_module_multiuser", tips: "settings.enable_module_multiuser_tips" },
    { id: "community", label: "settings.enable_module_community", tips: "settings.enable_module_community_tips" },
    { id: "shared_reading", label: "settings.enable_module_shared_reading", tips: "settings.enable_module_shared_reading_tips" },
    { id: "audio", label: "settings.enable_module_audio", tips: "settings.enable_module_audio_tips" },
    { id: "physical", label: "settings.enable_module_physical", tips: "settings.enable_module_physical_tips" },
    { id: "ai", label: "settings.enable_module_ai", tips: "settings.enable_module_ai_tips" },
];

export default {
    name: "ModuleSettingsDialog",
    props: {
        modelValue: { type: Boolean, default: false },
        storedModules: { type: Object, default: () => ({}) },
    },
    data() {
        return {
            moduleDefs: MODULE_DEFS,
            local: { ...this.storedModules },
        };
    },
    watch: {
        modelValue(open) {
            if (open) {
                this.local = { ...this.storedModules };
            }
        },
        storedModules: {
            deep: true,
            handler() {
                if (this.modelValue) {
                    this.local = { ...this.storedModules };
                }
            },
        },
    },
    methods: {
        onToggle(id, checked) {
            this.local[id] = checked;
        },
        confirm() {
            this.$emit("confirm", { ...this.local });
        },
    },
};
</script>
