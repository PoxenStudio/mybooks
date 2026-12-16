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
        <v-textarea
            v-model="message"
            :label="$t('book.epubBottleMessage')"
            :counter="500"
            :maxlength="500"
            rows="3"
            auto-grow
            outlined
            dense
        ></v-textarea>
        <v-text-field
            v-model="address"
            :label="$t('book.epubBottleAddress')"
            :counter="40"
            :maxlength="40"
            outlined
            dense
        ></v-text-field>
        <v-checkbox
            v-model="consent"
            dense
            hide-details
            :label="$t('book.epubBottleConsent')"
        ></v-checkbox>
        <div class="d-flex align-center mt-3">
            <v-avatar size="32" class="mr-2">
                <img v-if="avatarUrl" :src="avatarUrl" alt="" />
                <span v-else class="caption">{{ (nickname || "?").slice(0, 1) }}</span>
            </v-avatar>
            <v-switch
                v-model="useAvatar"
                dense
                hide-details
                class="mt-0"
                :disabled="!avatarUrl"
                :label="$t('book.epubBottleUseAvatar')"
            ></v-switch>
        </div>
        <v-text-field
            v-model="nickname"
            :label="$t('book.epubBottleNickname')"
            :counter="40"
            :maxlength="40"
            outlined
            dense
            class="mt-3"
        ></v-text-field>

        <v-select
            v-model="chapterHref"
            :items="chapterOptions"
            :label="$t('book.epubBottleLocator')"
            item-text="label"
            item-value="value"
            clearable
            outlined
            dense
        ></v-select>
        <v-text-field
            v-model="quote"
            :label="$t('book.epubBottleQuote')"
            :counter="512"
            :maxlength="512"
            outlined
            dense
        ></v-text-field>
        <v-select
            v-model="annotationId"
            :items="annotationOptions"
            :label="$t('book.epubBottleAnnotation')"
            item-text="label"
            item-value="value"
            :disabled="annotationOptions.length === 0"
            :hint="annotationOptions.length === 0 ? $t('book.epubBottleNoAnnotation') : ''"
            clearable
            outlined
            dense
        ></v-select>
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
            chapterHref: "",
            quote: "",
            annotationId: "",
            chapters: [],
            annotations: [],
            avatarUrl: "",
            useAvatar: true,
        };
    },
    computed: {
        canSubmit() {
            return (
                !!this.message.trim() &&
                !!this.address.trim() &&
                this.consent === true
            );
        },
        chapterOptions() {
            return (this.chapters || []).map((chapter) => ({
                label: chapter.href,
                value: chapter.href,
            }));
        },
        annotationOptions() {
            return (this.annotations || []).map((item) => ({
                label: this.truncate(item.quote || item.note || item.id),
                value: item.id,
            }));
        },
    },
    methods: {
        truncate(value) {
            const text = String(value || "");
            return text.length > 40 ? `${text.slice(0, 40)}…` : text;
        },
        open(options) {
            const options_ = options || {};
            this.message = "";
            this.address = "";
            this.consent = false;
            this.nickname = options_.nickname || "";
            this.chapterHref = "";
            this.quote = "";
            this.annotationId = "";
            this.chapters = options_.chapters || [];
            this.annotations = options_.annotations || [];
            this.avatarUrl = options_.avatar || "";
            this.useAvatar = !!this.avatarUrl;
            this.visible = true;
        },
        onConfirm() {
            if (!this.canSubmit) return;
            const entry = {
                message: this.message.trim(),
                address: this.address.trim(),
                addressConsent: this.consent === true,
                nickname: this.nickname.trim(),
                useAvatar: this.useAvatar === true && !!this.avatarUrl,
            };
            if (this.chapterHref) {
                entry.locator = { href: this.chapterHref };
                if (this.quote.trim()) entry.locator.quote = { text: this.quote.trim() };
            }
            if (this.annotationId) entry.annotationId = this.annotationId;
            this.$emit("add", entry);
            this.visible = false;
        },
    },
};
</script>
