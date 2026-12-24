<template>
    <v-row justify="center" class="fill-center">
        <v-col cols="12" sm="8" md="5" lg="4">
            <v-card class="auth-card">
                <v-toolbar flat color="primary" theme="dark">
                    <v-icon class="mr-2">mdi-cloud-outline</v-icon>
                    <v-toolbar-title>{{ toolbarTitle }}</v-toolbar-title>
                    <v-spacer></v-spacer>
                    <v-btn variant="text" to="/">
                        <v-icon start>mdi-home-outline</v-icon>{{ $t('appHeader.home') }}
                    </v-btn>
                </v-toolbar>

                <v-card-text v-if="err !== 'ok'" class="text-center py-8">
                    <v-icon size="48" color="grey">mdi-link-off</v-icon>
                    <div class="text-h6 mt-3">{{ $t('share.invalidTitle') }}</div>
                    <p class="mt-2 mb-0 text-medium-emphasis">{{ $t('share.invalidDesc') }}</p>
                </v-card-text>

                <template v-else>
                    <v-card-text>
                        <v-row>
                            <v-col cols="auto" class="pr-0">
                                <v-img :src="thumb || img" :aspect-ratio="11 / 15" width="88" style="border-radius: 8px" cover></v-img>
                            </v-col>
                            <v-col>
                                <div class="text-h6">{{ title }}</div>
                                <div class="text-medium-emphasis mb-2">{{ author }}</div>
                                <div v-if="expire_time" class="text-caption text-medium-emphasis">{{ $t('share.expireAt', { time: expireText }) }}</div>
                            </v-col>
                        </v-row>
                        <div v-if="comments" class="mt-4 share-comments" v-html="comments"></div>
                    </v-card-text>

                    <v-card-text v-if="!granted">
                        <v-form v-if="need_password" @submit.prevent="verify">
                            <v-text-field
                                v-model="password"
                                :label="$t('share.passwordLabel')"
                                type="password"
                                prepend-inner-icon="mdi-lock"
                                :error-messages="msg"
                                :loading="verifying"
                                autofocus
                            ></v-text-field>
                        </v-form>
                        <v-progress-linear v-else-if="verifying" indeterminate></v-progress-linear>
                        <div v-else-if="msg" class="text-error text-center">{{ msg }}</div>
                    </v-card-text>

                    <v-card-actions v-if="!granted && need_password" class="justify-center pb-4">
                        <v-btn color="primary" :loading="verifying" :disabled="!password" @click="verify">{{ $t('share.submit') }}</v-btn>
                    </v-card-actions>

                    <v-card-text v-if="granted" class="text-center pb-6">
                        <v-btn v-if="allow_read" color="primary" class="ma-1" :href="'/read/' + book_id" target="_blank">
                            <v-icon start>mdi-book-open-page-variant</v-icon>{{ $t('share.read') }}
                        </v-btn>
                        <template v-if="allow_download">
                            <v-btn v-for="file in files" :key="file.format" color="primary" class="ma-1" :href="file.href">
                                <v-icon start>mdi-download</v-icon>{{ file.format.toUpperCase() }}
                            </v-btn>
                        </template>
                    </v-card-text>
                </template>
            </v-card>
        </v-col>
    </v-row>
</template>

<script>
import { useNuxtApp, useRoute, useHead } from '#app';
import usePageAsyncData from "~/composables/usePageAsyncData";

export default {
    async setup() {
        const route = useRoute();
        const nuxtApp = useNuxtApp();
        return usePageAsyncData(
            `share:${route.params.token}`,
            () => nuxtApp.$backend(`/share/${route.params.token}`)
        );
    },
    data: () => ({
        err: 'ok',
        site_title: '',
        title: '',
        author: '',
        comments: '',
        img: '',
        thumb: '',
        allow_read: false,
        allow_download: false,
        need_password: false,
        granted: false,
        expire_time: null,
        book_id: 0,
        files: [],
        password: '',
        verifying: false,
        msg: '',
    }),
    computed: {
        toolbarTitle() {
            return this.site_title ? this.$t('share.fromSite', { title: this.site_title }) : this.$t('share.pageTitle');
        },
        expireText() {
            return this.expire_time ? new Date(this.expire_time).toLocaleString() : '';
        },
    },
    created() {
      useHead(() => ({
                  title: this.toolbarTitle,
              }));
        this.$store.commit('navbar', false);
    },
    mounted() {
        if (this.err === 'ok' && !this.granted && !this.need_password) {
            this.verify();
        }
    },
    methods: {
        async verify() {
            if (this.verifying) return;
            this.verifying = true;
            this.msg = '';
            try {
                const rsp = await this.$backend(`/share/${this.$route.params.token}/verify`, {
                    method: 'POST',
                    body: JSON.stringify({ password: this.password }),
                });
                if (rsp.err === 'ok') {
                    Object.assign(this, rsp);
                } else if (rsp.err === 'share.invalid') {
                    this.err = rsp.err;
                } else {
                    this.msg = rsp.msg || this.$t('message.operationFailed');
                }
            } catch (e) {
                this.msg = this.$t('message.networkError');
            } finally {
                this.verifying = false;
            }
        },
    },
};
</script>

<style scoped>
.share-comments {
    max-height: 160px;
    overflow: auto;
    font-size: 14px;
}
</style>
