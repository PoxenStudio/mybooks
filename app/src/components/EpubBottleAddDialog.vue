<template>
    <AppDialog
        v-model="visible"
        type="action"
        :title="$t('book.epubBottleAdd')"
        icon="mdi-bottle-tonic-plus-outline"
        color="primary"
        width="480"
        :confirm-text="$t('book.epubBottleAddConfirm')"
        :confirm-disabled="!canSubmit"
        @confirm="onConfirm"
    >
        <div class="bottle-form">
            <v-textarea
                v-model="message"
                class="bottle-form__field"
                :label="$t('book.epubBottleMessage')"
                :counter="500"
                :maxlength="500"
                rows="3"
                auto-grow
                variant="outlined"
                density="compact"
            ></v-textarea>
            <div class="bottle-consent">
                <v-checkbox
                    v-model="consent"
                    class="bottle-consent__checkbox"
                    density="compact"
                    hide-details
                    :label="$t('book.epubBottleConsent')"
                ></v-checkbox>
                <v-text-field
                    v-if="consent"
                    v-model="address"
                    class="bottle-consent__field"
                    :label="$t('book.epubBottleAddress')"
                    :counter="40"
                    :maxlength="40"
                    variant="outlined"
                    density="compact"
                ></v-text-field>
            </div>
            <div class="bottle-identity">
                <v-avatar size="36" class="bottle-avatar">
                    <img v-if="showAvatar" :src="avatarSrc" alt="" @error="avatarFailed = true" />
                    <span v-else class="bottle-avatar__initial">{{ (nickname || "?").slice(0, 1) }}</span>
                </v-avatar>
                <v-switch
                    v-model="useAvatar"
                    density="compact"
                    hide-details
                    class="bottle-identity__switch"
                    :disabled="!avatarUrl"
                    :label="$t('book.epubBottleUseAvatar')"
                ></v-switch>
            </div>
            <v-text-field
                v-model="nickname"
                class="bottle-form__field"
                :label="$t('book.epubBottleNickname')"
                :counter="40"
                :maxlength="40"
                variant="outlined"
                density="compact"
            ></v-text-field>
        </div>
    </AppDialog>
</template>

<script>
export default {
    name: "EpubBottleAddDialog",
    data() {
        return {
            visible: false,
            message: "",
            address: "",
            consent: false,
            nickname: "",
            avatarUrl: "",
            avatarFailed: false,
            useAvatar: true,
        };
    },
    computed: {
        avatarSrc() {
            const url = this.avatarUrl;
            if (!url) return "";
            if (/^(https?:)?\/\//.test(url) || url.startsWith("/") || url.startsWith("data:")) return url;
            return `/avatar/${url}`;
        },
        showAvatar() {
            return !!this.avatarSrc && !this.avatarFailed;
        },
        canSubmit() {
            if (!this.message.trim()) return false;
            return !this.consent || !!this.address.trim();
        },
    },
    methods: {
        open(options) {
            const options_ = options || {};
            this.message = "";
            this.address = "";
            this.consent = false;
            this.nickname = options_.nickname || "";
            this.avatarUrl = options_.avatar || "";
            this.avatarFailed = false;
            this.useAvatar = !!this.avatarUrl;
            this.visible = true;
        },
        onConfirm() {
            if (!this.canSubmit) return;
            const entry = {
                message: this.message.trim(),
                addressConsent: this.consent === true,
                nickname: this.nickname.trim(),
                useAvatar: this.useAvatar === true && !!this.avatarUrl,
            };
            if (this.consent) entry.address = this.address.trim();
            this.$emit("add", entry);
            this.visible = false;
        },
    },
};
</script>

<style scoped>
.bottle-form {
    display: flex;
    flex-direction: column;
    gap: var(--at-space-3);
}

.bottle-form .bottle-form__field {
    margin-top: 0;
    padding-top: 0;
}

.bottle-consent {
    padding: 8px 12px;
    border: 1px solid var(--at-border);
    border-radius: var(--at-radius-md);
    background: var(--at-bg-subtle-soft);
}

.bottle-consent .bottle-consent__checkbox {
    margin-top: 0;
    padding-top: 0;
}

.bottle-consent .bottle-consent__field {
    margin-top: 8px;
    padding-top: 0;
}

.bottle-consent .bottle-consent__checkbox :deep(.v-label) {
    font-size: 13px;
    line-height: 1.4;
    color: var(--at-text-secondary);
}

.bottle-identity {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 4px 0 0;
}

.bottle-avatar {
    border: 1px solid var(--at-border);
    background: var(--at-color-primary, #1976d2);
}

.bottle-avatar img {
    width: 100%;
    height: 100%;
    object-fit: cover;
}

.bottle-avatar__initial {
    font-size: 14px;
    font-weight: 600;
    color: var(--at-color-on-primary);
}

.bottle-identity .bottle-identity__switch {
    margin-top: 0;
    padding-top: 0;
}

.bottle-identity :deep(.v-label) {
    font-size: 14px;
    color: var(--at-text-body);
}
</style>
