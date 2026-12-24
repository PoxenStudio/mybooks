<template>
    <v-app>
        <loading/>
        <client-only>
            <app-header v-if="$store.state.nav"></app-header>
        </client-only>
        <v-main>
            <v-container fluid>
                <app-press v-if="$store.state.nav"></app-press>
                <slot />
                <app-footer v-if="$store.state.nav"></app-footer>
            </v-container>

            <v-dialog v-model="$store.state.alert.show" persistent :width="$vuetify.display.smAndDown?'80%':'40%'">
                <v-card>
                    <div class="bg-blue" style="height:36px"></div>
                    <v-card-text class="pt-6">
                        <v-alert variant="outlined" v-model="$store.state.alert.show" :type="$store.state.alert.type">
                            <span style="display: block; white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word;">{{ $store.state.alert.msg }}</span>
                        </v-alert>
                    </v-card-text>
                    <v-card-actions v-if="$store.state.alert.type!=='success' || $store.state.alert.to">
                        <v-spacer></v-spacer>
                        <v-btn v-if='$store.state.alert.to' color="primary"
                               @click="$router.push($store.state.alert.to);$store.commit('close_alert')">{{ $t('common.ok') }}
                        </v-btn>
                        <v-btn v-else color="primary" @click="$store.commit('close_alert')">{{ $t('common.close') }}</v-btn>
                        <v-spacer></v-spacer>
                    </v-card-actions>
                </v-card>
            </v-dialog>

            <!-- 桌面壳注入脚本通过 window 事件请求确认框；AppDialog 由 Vue 应用
                 自己渲染，主题/i18n/overlay 生命周期都走正常组件树。 -->
            <AppDialog
                :model-value="desktopDialog.open"
                type="confirm"
                :title="desktopDialog.title"
                :confirm-text="desktopDialog.confirmText || $t('common.ok')"
                :dismiss-label="desktopDialog.cancelText || $t('common.cancel')"
                :persistent="true"
                :max-width="480"
                @update:model-value="onDesktopDialogInput"
                @confirm="onDesktopDialogConfirm"
                @dismiss="onDesktopDialogDismiss"
            >
                <div style="white-space: pre-line">{{ desktopDialog.message }}</div>
            </AppDialog>
        </v-main>
        <upload v-if="$store.state.nav"></upload>
    </v-app>
</template>

<script>
import { defineAsyncComponent } from "vue";
import { useHead } from '#app';
import AppDialog from "~/components/AppDialog.vue"
import AppHeader from "~/components/AppHeader.vue"
import Loading from "~/components/Loading.vue"

export default {
    name: 'DefaultLayout',
    components: {
        AppDialog,
        AppHeader,
        Loading,
        // 首屏不需要，按需加载，避免上传/公告逻辑进入初始 chunk
        AppFooter: defineAsyncComponent(() => import("~/components/AppFooter.vue")),
        AppPress: defineAsyncComponent(() => import("~/components/AppPress.vue")),
        Upload: defineAsyncComponent(() => import("~/components/Upload.vue")),
    },
    data: () => ({
        desktopDialog: {
            open: false,
            title: "",
            message: "",
            confirmText: "",
            cancelText: "",
        },
    }),
    created() {
      useHead(() => {
                  return {
                      title: this.$store.state.site_title,
                      titleTemplate: this.$store.state.site_title_template,
                  }
              });
        this._desktopDialogResolve = null;
        this._onDesktopDialog = null;
    },
    mounted() {
        this.$store.commit("loaded");
        this._onDesktopDialog = (event) => this.openDesktopDialog(event.detail);
        window.addEventListener("mybooks:desktop-confirm", this._onDesktopDialog);
        window.__mybooksDesktopDialogHost = this;
    },
    beforeUnmount() {
        if (this._onDesktopDialog) {
            window.removeEventListener("mybooks:desktop-confirm", this._onDesktopDialog);
            this._onDesktopDialog = null;
        }
        if (window.__mybooksDesktopDialogHost === this) {
            window.__mybooksDesktopDialogHost = null;
        }
        this.finishDesktopDialog(false);
    },
    methods: {
        openDesktopDialog(detail) {
            if (!detail || typeof detail.resolve !== "function") return;
            this.finishDesktopDialog(false);
            this._desktopDialogResolve = detail.resolve;
            this.desktopDialog.title = detail.title || "";
            this.desktopDialog.message = detail.message || "";
            this.desktopDialog.confirmText = detail.confirmText || "";
            this.desktopDialog.cancelText = detail.cancelText || "";
            this.desktopDialog.open = true;
            detail.handled = true;
        },
        finishDesktopDialog(confirmed) {
            const resolve = this._desktopDialogResolve;
            this._desktopDialogResolve = null;
            this.desktopDialog.open = false;
            if (resolve) resolve(!!confirmed);
        },
        onDesktopDialogInput(value) {
            if (!value) this.finishDesktopDialog(false);
        },
        onDesktopDialogConfirm() {
            this.finishDesktopDialog(true);
        },
        onDesktopDialogDismiss() {
            this.finishDesktopDialog(false);
        },
    },
}
</script>
