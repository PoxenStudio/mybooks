<template>
    <AppDialog
        :model-value="open"
        @update:model-value="$emit('update:open', $event)"
        type="action"
        :title="$t('booklist.sendToEmail')"
        icon="mdi-email-send"
        max-width="500"
        :confirm-text="$t('common.send')"
        :confirm-loading="sending"
        :confirm-disabled="!canConfirm"
        @dismiss="reset"
        @confirm="handleConfirm"
    >
        <p class="mb-4">{{ $t('booklist.sendEmailDesc') }}</p>
        <v-text-field
            v-model="email_address"
            :label="$t('booklist.emailAddress') + ' *'"
            variant="outlined"
            density="compact"
            type="email"
            :rules="emailRules"
            :error-messages="email_error"
            placeholder="example@email.com"
            @update:model-value="email_error = ''"
        >
            <template v-slot:prepend-inner>
                <v-icon>mdi-email</v-icon>
            </template>
        </v-text-field>
        <v-checkbox
            v-model="separate"
            :label="$t('booklist.separateEmail')"
            :hint="$t('booklist.separateEmailHint')"
            persistent-hint
            class="mt-2"
        ></v-checkbox>
    </AppDialog>
</template>

<script>
const PREFS_KEY = 'booklist_send_email_prefs';

export default {
    name: "BookListSendEmailDialog",
    props: {
        open: { type: Boolean, default: false },
        sending: { type: Boolean, default: false },
    },
    data() {
        return {
            email_address: '',
            email_error: '',
            separate: true,
        };
    },
    computed: {
        canConfirm() {
            return !!(this.email_address && this.isValidEmail(this.email_address) && !this.email_error) && !this.sending;
        },
        emailRules() {
            return [
                v => !!v || this.$t('booklist.emailRequired'),
                v => this.isValidEmail(v) || this.$t('booklist.emailInvalid')
            ];
        },
    },
    watch: {
        open(val) {
            if (val) {
                this.loadPrefs();
            }
        },
    },
    methods: {
        isValidEmail(email) {
            return /^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$/.test(email || '');
        },
        loadPrefs() {
            let prefs = null;
            try {
                prefs = JSON.parse(localStorage.getItem(PREFS_KEY) || 'null');
            } catch (e) {
                prefs = null;
            }
            if (prefs && typeof prefs === 'object') {
                this.email_address = prefs.email || '';
                this.separate = prefs.separate !== false;
            } else {
                this.email_address = (this.$store.state.user && this.$store.state.user.last_share_email) || '';
                this.separate = true;
            }
            this.email_error = '';
        },
        savePrefs() {
            try {
                localStorage.setItem(PREFS_KEY, JSON.stringify({
                    email: this.email_address.trim(),
                    separate: this.separate,
                }));
            } catch (e) {
                return;
            }
        },
        reset() {
            this.savePrefs();
            this.email_error = '';
        },
        handleConfirm() {
            if (!this.canConfirm) {
                return;
            }
            this.savePrefs();
            this.$emit('confirm', {
                email: this.email_address.trim(),
                separate: this.separate,
            });
        },
    },
};
</script>
