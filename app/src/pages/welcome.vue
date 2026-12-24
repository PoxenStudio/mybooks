<template>
<v-row justify=center class='fill-center'>
    <v-col xs=12 sm=8 md=4>
        <v-card class="elevation-12">
            <v-toolbar color="primary" theme="dark">
                <v-toolbar-title align-center >{{ $t('welcome.enterPassword') }}</v-toolbar-title>
            </v-toolbar>
            <v-card-text>
                <p class="py-6 body-3 text-center" >{{ $t('welcome.description') }}</p>
                <v-form @submit.prevent="access_login" >
                    <v-text-field prepend-inner-icon="mdi-lock" v-model="invite_code" required
                        :label="$t('welcome.passwordLabel')" type="password" :error="is_err" :error-messages="msg" :loading="loading"></v-text-field>
                </v-form>
            </v-card-text>

            <v-card-actions>
                <v-spacer></v-spacer>
                <v-btn @click="access_login" color="blue-darken-2" class="text-white">{{ $t('welcome.loginButton') }}</v-btn>
                <v-spacer></v-spacer>
            </v-card-actions>

        </v-card>
    </v-col>
</v-row>
</template>

<script>
import { useNuxtApp, useHead } from '#app';
import usePageAsyncData from "~/composables/usePageAsyncData";
import safeNext from "~/utils/safeNext";

export default {
    async setup() {
        const nuxtApp = useNuxtApp();
        return usePageAsyncData("welcome-access", () => nuxtApp.$backend("/access"));
    },
    data: () => ({
        valid: true,
        form: null,
        is_err: false,
        err: "ok",
        msg: "",
        loading: false,
        invite_code: "",
    }),
    created() {
      useHead(() => ({
                  title: this.$t('welcome.pageTitle')
              }));
        this.$store.commit('navbar', false);
        if (process.client && !localStorage.getItem('appearance_settings')) {
            // 用户保存过外观时（本地缓存 / 账号下发都会写这个缓存）以它为准，
            // 不能被站点默认顶掉 —— 外观设置是账号级的，优先级更高。
            // 同样走 store 的 mutation，避免 store 与 Vuetify theme 两个真值源。
            this.$store.commit('appearance/adoptSiteTheme', localStorage.getItem('site_theme'));
        }
        if ( this.err == 'free' ) {
            this.$router.push(safeNext(this.$route.query.next, "/"));
        } else if ( this.err == 'not_installed' ) {
            this.$router.push("/install")
        }
    },
    methods: {
        access_login: function() {
            this.loading = true;
            this.$backend("/access", {
                method: 'POST',
                body: JSON.stringify({
                    invite_code: this.invite_code
                }),
                headers: {
                    'Content-Type': 'application/json'
                }
            })
            .then( rsp => {
                this.loading = false;
                if ( rsp.err != 'ok' ) {
                    this.is_err = true;
                    this.msg = rsp.msg;
                } else {
                    this.is_err = false;
                    location.reload();
                }
            });
        },
    },
}
</script>

