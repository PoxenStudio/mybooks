<template>
    <div>
        <v-navigation-drawer
            v-if="$store.state.nav"
            v-model="sidebar"
            app
            fixed
            :width="240"
            :mini-variant-width="64"
            :mini-variant="miniVariant"
            :clipped="$vuetify.breakpoint.lgAndUp"
            class="app-navigation-drawer"
        >
            <div class="drawer-click-area">
                <v-list dense @click.stop>
                    <template v-for="(item, idx) in items">
                        <v-subheader v-if="item.heading" :key="'heading-' + idx" v-show="!miniVariant">{{ $t(item.heading) }}</v-subheader>

                        <v-list-item
                            dense
                            v-else-if="item.groups && item.groups.length > 0 && miniVariant"
                            :key="'item-' + idx"
                            :class="{ 'v-list-item--icon-only': miniVariant }"
                            @click="handleMiniVariantGroupClick(idx, item)"
                        >
                            <v-tooltip bottom>
                                <template v-slot:activator="{ on, attrs }">
                                    <v-icon v-bind="attrs" v-on="on" :class="iconClass(item)" :color="iconColor(item)" size="24">{{ item.icon }}</v-icon>
                                </template>
                                {{ $t(item.text) }}
                            </v-tooltip>
                        </v-list-item>

                        <v-list-group
                            v-else-if="item.groups && item.groups.length > 0"
                            no-action
                            :value="isGroupExpanded(idx, item)"
                            :append-icon="isGroupExpanded(idx, item) ? 'mdi-chevron-down' : 'mdi-chevron-right'"
                            @input="toggleGroup(idx, item)"
                            :key="'group-' + idx"
                        >
                            <template v-slot:activator>
                                <v-list-item dense>
                                    <v-list-item-action class="mt-1 mb-1 mr-2" dense>
                                        <v-icon class="pa-0 ma-0" :class="iconClass(item)" :color="iconColor(item)">{{ item.icon }}</v-icon>
                                    </v-list-item-action>
                                    <v-list-item-content>
                                        <v-list-item-title>{{ $t(item.text) }}</v-list-item-title>
                                    </v-list-item-content>
                                </v-list-item>
                            </template>

                            <v-list-item
                                v-for="link in item.groups"
                                :key="'link-' + (link.href || link.text)"
                                :to="!link.action && !isExternalLink(link.href) ? link.href : undefined"
                                :href="!link.action && isExternalLink(link.href) ? link.href : undefined"
                                :target="!link.action && isExternalLink(link.href) ? '_blank' : undefined"
                                class="v-list-item--group-child"
                                @click="link.action ? handleLinkAction(link.action) : undefined"
                            >
                                <v-list-item-action class="mt-1 mb-1 mr-2" dense>
                                    <img v-if="link.favicon" :src="link.favicon" alt="" class="friend-favicon" @error="$event.target.style.display='none'" />
                                    <v-icon v-else class="pa-0 ma-0" :class="iconClass(link)" :color="iconColor(link)">{{ link.icon }}</v-icon>
                                </v-list-item-action>
                                <v-list-item-content>
                                    <v-list-item-title>
                                        {{ $t(link.text) }}
                                    </v-list-item-title>
                                </v-list-item-content>
                            </v-list-item>
                        </v-list-group>

                        <template v-else-if="item.links && !miniVariant">
                            <v-list-item dense v-for="(links, cidx) in chunk(item.links, 2)" :key="'chunk-' + idx + '-' + cidx">
                                <v-row>
                                    <v-col class="pa-0" cols="6" v-for="link in links" :key="'btn-' + link.href">
                                        <v-btn v-if="item.target != ''" text target="_blank" :href="link.href">
                                            <v-icon v-if="link.icon" :class="iconClass(link)" :color="iconColor(link)" left>{{ link.icon }}</v-icon> {{ $t(link.text) }}
                                        </v-btn>
                                        <v-btn v-else text :to="link.href">
                                            <v-icon v-if="link.icon" left :class="iconClass(link)" :color="iconColor(link)">{{ link.icon }}</v-icon> {{ $t(link.text) }}
                                        </v-btn>
                                    </v-col>
                                </v-row>
                            </v-list-item>
                        </template>

                        <v-list-item
                            dense
                            v-else
                            :key="'item-' + idx + '-' + (item.href || item.text)"
                            :to="item.href"
                            :target="item.target"
                            :class="{ 'v-list-item--icon-only': miniVariant, 'login-button': item.text === 'appHeader.please_login' }"
                            @click="item.action ? handleLinkAction(item.action) : undefined"
                        >
                            <v-list-item-action class="mt-1 mb-1 mr-2" dense v-if="!miniVariant">
                                <v-icon class="pa-0 ma-0" :class="iconClass(item)" :color="iconColor(item, 'white')">{{ item.icon }}</v-icon>
                            </v-list-item-action>
                            <template v-else>
                                <v-tooltip bottom>
                                    <template v-slot:activator="{ on, attrs }">
                                        <v-icon v-bind="attrs" v-on="on" :class="iconClass(item)" :color="iconColor(item)" size="24">{{ item.icon }}</v-icon>
                                    </template>
                                    {{ $t(item.text) }}
                                </v-tooltip>
                            </template>
                            <v-list-item-content v-if="!miniVariant">
                                <v-list-item-title>
                                    {{ $t(item.text) }}
                                </v-list-item-title>
                            </v-list-item-content>
                            <v-list-item-action class="mt-1 mb-1 mr-2" v-if="item.count && !miniVariant">
                                <v-chip small outlined>{{ item.count }}</v-chip>
                            </v-list-item-action>
                        </v-list-item>
                    </template>
                </v-list>
            </div>
            <template v-slot:append v-if="user.is_login">
                <div @click.stop>
                    <v-divider></v-divider>
                    <v-list-item dense to="/logout" :class="{ 'v-list-item--icon-only': miniVariant }" :aria-label="$t('appHeader.logout')">
                        <v-list-item-action v-if="!miniVariant" class="mt-1 mb-1 mr-2" dense>
                            <v-icon>mdi-logout</v-icon>
                        </v-list-item-action>
                        <v-tooltip v-else bottom>
                            <template v-slot:activator="{ on, attrs }">
                                <v-icon v-bind="attrs" v-on="on" size="24">mdi-logout</v-icon>
                            </template>
                            {{ $t('appHeader.logout') }}
                        </v-tooltip>
                        <v-list-item-content v-if="!miniVariant">
                            <v-list-item-title>{{ $t('appHeader.logout') }}</v-list-item-title>
                        </v-list-item-content>
                    </v-list-item>
                </div>
            </template>
        </v-navigation-drawer>

        <!-- 顶栏前景色：Vuetify 的 dark/light 是三态（dark=true 强制深色 → 白字；light=true 强制浅色 →
             深字；两者都不传则继承 v-app 的根主题）。只传 :dark="navIsDark" 是不够的 —— 当品牌色偏亮、
             navIsDark 为 false 而在深色主题下时，dark 既不是 true 也没有 light 兜底，会回落到根主题的
             theme--dark，白字落在浅色品牌色上。所以浅色品牌色必须显式 light=true（见 utils/appearance.js
             的 isLightBackground 与 navForeground）。 -->
        <v-app-bar v-if="$store.state.nav" class="px-0" :class="navIsDark ? 'app-bar--on-dark' : 'app-bar--on-light'" :color="navBgColor" :dark="navIsDark" :light="!navIsDark" dense app fixed clipped-left extension-height="64">
            <template v-if="btn_search && $vuetify.breakpoint.xs" #extension>
                <v-container fluid class="py-2">
                    <v-form @submit.prevent="doSearch">
                        <v-text-field
                            solo-inverted
                            hide-details
                            @keyup.enter="doSearch"
                            @focus="isMobileFocused = true"
                            @blur="isMobileFocused = false"
                            ref="mobile_search"
                            v-model="search"
                            :label="$t('appHeader.search')"
                            :loading="ai_thinking"
                            :disabled="ai_thinking || $store.state.searchLoading"
                            class="mobile-search-field"
                        >
                            <template #prepend-inner>
                                <v-menu
                                    v-model="mobileCategoryMenu"
                                    :close-on-content-click="true"
                                    :nudge-width="120"
                                    offset-y
                                >
                                    <template #activator="{ on, attrs }">
                                        <v-btn
                                            v-bind="attrs"
                                            v-on="on"
                                            :disabled="$store.state.searchLoading"
                                            class="category-selector"
                                            :class="isMobileFocused ? 'black--text' : 'white--text'"
                                            color="transparent"
                                            style="border-radius: 14px !important; padding: 3px 8px; margin-right: 8px;"
                                        >
                                            {{ $t(searchCategories.find(c => c.value === searchCategory)?.label || 'appHeader.searchAll') }}
                                        </v-btn>
                                    </template>
                                    <v-list>
                                        <v-list-item
                                            v-for="category in searchCategories"
                                            :key="category.value"
                                            @click="selectCategory(category.value)"
                                            class="category-item"
                                        >
                                            <v-list-item-title>{{ $t(category.label) }}</v-list-item-title>
                                        </v-list-item>
                                    </v-list>
                                </v-menu>
                            </template>
                            <template #append>
                                <v-progress-circular
                                    v-if="$store.state.searchLoading"
                                    indeterminate
                                    color="primary"
                                    width="3"
                                ></v-progress-circular>
                                <v-btn v-else dark rounded @click="doSearch" color="primary" :disabled="ai_thinking" small>{{ $t('appHeader.search') }}</v-btn>
                            </template>
                        </v-text-field>
                    </v-form>
                </v-container>
            </template>

            <v-tooltip bottom v-if="$store.state.nav">
                <template v-slot:activator="{ on, attrs }">
                    <v-btn icon @click="toggleMiniVariant" :aria-label="user.is_login ? user.username : $t('appHeader.not_login')" v-bind="attrs" v-on="on">
                        <v-avatar color="primary" class="avatar-round" size="36">
                            <img :src="user.is_login ? user.avatar : getGuestAvatar()" :alt="user.is_login ? user.username : $t('appHeader.not_login')" @error="handleAvatarError" class="avatar-img" />
                        </v-avatar>
                    </v-btn>
                </template>
                <span v-if="user.is_login">{{ user.username }}({{ user.email }})</span>
                <span v-else>{{ $t('appHeader.not_login') }}</span>
            </v-tooltip>

            <v-toolbar-title class="ml-4 mr-12 align-center d-flex">
                <span>{{ sys.title }}</span>
            </v-toolbar-title>

            <v-spacer></v-spacer>
            <template v-if="$vuetify.breakpoint.smAndUp">
                <v-text-field
                    solo-inverted
                    hide-details
                    prepend-inner-icon="mdi-magnify"
                    @keyup.enter="doSearch"
                    @focus="isFocused = true"
                    @blur="isFocused = false"
                    ref="search"
                    v-model="search"
                    name="name"
                    :label="$t('appHeader.search')"
                    :loading="ai_thinking"
                    :disabled="ai_thinking || $store.state.searchLoading"
                    class="d-none d-sm-flex ml-8 desktop-search-field"
                >
                    <template #prepend-inner>
                        <v-menu
                            v-model="categoryMenu"
                            :close-on-content-click="true"
                            :nudge-width="120"
                            offset-y
                        >
                            <template #activator="{ on, attrs }">
                                <v-btn
                                    v-bind="attrs"
                                    v-on="on"
                                    :disabled="$store.state.searchLoading"
                                    rounded
                                    color="transparent"
                                    class="category-selector"
                                    :class="isFocused ? 'black--text' : 'white--text'"
                                    style="border-radius: 14px !important; padding: 3px 8px; margin-right: 8px;"
                                >
                                    {{ $t(searchCategories.find(c => c.value === searchCategory)?.label || 'appHeader.searchAll') }}
                                </v-btn>
                            </template>
                            <v-list>
                                <v-list-item
                                    v-for="category in searchCategories"
                                    :key="category.value"
                                    @click="selectCategory(category.value)"
                                    class="category-item"
                                >
                                    <v-list-item-title>{{ $t(category.label) }}</v-list-item-title>
                                </v-list-item>
                            </v-list>
                        </v-menu>
                    </template>
                    <template #append>
                        <v-progress-circular
                            v-if="$store.state.searchLoading"
                            indeterminate
                            color="primary"
                            width="3"
                            class="mr-2"
                        ></v-progress-circular>
                        <v-btn v-if="isAiFeatureEnabled && moduleOn('ai')" :color="isFocused ? (ai_enabled ? 'orange darken-4' : 'grey') : 'transparent'" class="black--text" rounded @click="toggleAi">AI</v-btn>
                    </template>
                </v-text-field>
                <v-spacer></v-spacer>
            </template>

            <v-btn v-else icon class="d-flex d-sm-none" :aria-label="$t('appHeader.search')" @click="btn_search = !btn_search"> <v-icon>mdi-magnify</v-icon> </v-btn>

            <v-menu v-model="languageMenu" offset-y bottom left :nudge-bottom="6">
                <template v-slot:activator="{ on, attrs }">
                    <v-btn icon class="mx-1" v-bind="attrs" v-on="on" :title="$t('language.menuTitle')">
                        <v-icon>mdi-translate</v-icon>
                    </v-btn>
                </template>
                <v-sheet class="language-menu">
                    <v-list dense class="language-menu__list">
                        <v-list-item
                            v-for="opt in languageOptions"
                            :key="opt.value"
                            class="language-menu__item"
                            :class="{ 'language-menu__item--active': selectedLanguage === opt.value }"
                            @click="changeLanguage(opt.value)"
                        >
                            <v-list-item-title class="language-menu__label">{{ opt.label }}</v-list-item-title>
                        </v-list-item>
                    </v-list>
                </v-sheet>
            </v-menu>

            <appearance-menu />

            <template v-if="err == 'ok' && user.is_login">
                <v-menu offset-y right :close-on-content-click="false" v-if="runningTasks.length > 0">
                    <template v-slot:activator="{ on }">
                        <v-btn v-on="on" icon class="mx-2" width="48px" height="48px" :aria-label="$t('appHeader.backgroundTasks')">
                            <v-img src="/icons/running.svg" style="margin:8px 8px;" width="32px" height="32px"></v-img>
                        </v-btn>
                    </template>
                    <v-card width="380">
                        <v-card-title class="py-2">
                            <span>{{ $t('appHeader.backgroundTasks') }}</span>
                        </v-card-title>
                        <v-list three-line dense width="380">
                            <v-list-item v-for="task in runningTasks" :key="task.id">
                                <v-list-item-content>
                                    <v-list-item-title class="body-2 font-weight-bold">
                                        {{ getTaskTypeLabel(task.service_type) }}
                                    </v-list-item-title>
                                    <v-list-item-subtitle class="caption mt-1">
                                        {{ task.service_item }}
                                    </v-list-item-subtitle>
                                    <v-list-item-subtitle class="mt-2">
                                        <v-progress-linear
                                            :value="getTaskProgress(task)"
                                            :color="isTaskPaused(task) ? 'orange' : 'primary'"
                                            height="6"
                                            rounded
                                        ></v-progress-linear>
                                        <span class="caption mt-1">{{ getTaskProgress(task) }}%</span>
                                    </v-list-item-subtitle>
                                    <v-list-item-subtitle v-if="isTaskPaused(task)" class="caption mt-1 orange--text">
                                        <v-icon x-small color="orange">mdi-pause-circle</v-icon>
                                        {{ $t('appHeader.taskPausedThrottle', { time: pausedResumeTime(task) }) }}
                                    </v-list-item-subtitle>
                                </v-list-item-content>
                            </v-list-item>
                        </v-list>
                    </v-card>
                </v-menu>

                <v-menu offset-y right :close-on-content-click="false" v-if="messages.length > 0">
                    <template v-slot:activator="{ on }">
                        <v-btn v-on="on" icon color="yellow" class="mx-1" :aria-label="$t('appHeader.message_notification')">
                            <v-badge color="red" class="blink" :content="unreadCount > 99 ? '...' : String(unreadCount)" overlap>
                                <v-icon>mdi-bell</v-icon>
                            </v-badge>
                        </v-btn>
                    </template>
                    <v-card :width="$vuetify.breakpoint.smAndUp ? 400 : 300">
                        <v-card-title class="py-2">
                            <span>{{ $t('appHeader.message_notification') }}</span>
                            <v-spacer></v-spacer>
                            <v-btn rounded color='error' @click="clearAllMessages" style="color: white;" v-if="messages.length > 3">
                                <v-icon left>mdi-delete-sweep</v-icon>
                                {{ $t('appHeader.clear_messages') }}
                            </v-btn>
                        </v-card-title>
                        <v-list three-line dense max-width="400" min-width="300">
                            <v-list-item v-for="(msg, idx) in messages" :key="msg.id">
                                <v-list-item-avatar>
                                    <v-icon large color="green" v-if="msg.status == 'success'">mdi-information</v-icon>
                                    <v-icon large color="red" v-else>mdi-alert</v-icon>
                                </v-list-item-avatar>

                                <v-list-item-content>
                                    <p class="body-2">
                                        {{ msg.data.message }}
                                        <br />
                                        <span>{{ msg.create_time }}</span>
                                    </p>
                                </v-list-item-content>

                                <v-list-item-action>
                                    <v-btn rounded color='primary' @click.prevent="hideMsg(idx, msg.id)">{{ $t('appHeader.ok') }}</v-btn>
                                </v-list-item-action>
                            </v-list-item>
                        </v-list>
                    </v-card>
                </v-menu>

                <v-btn icon v-if="user.is_login" :to="'/logout'" class="mx-1" :title="$t('appHeader.logout')">
                    <v-icon>mdi-logout</v-icon>
                </v-btn>

            </template>
        </v-app-bar>

        <AppDialog
            v-model="feedbackDialog"
            type="action"
            :title="$t('appHeader.feedbackDialogTitle')"
            icon="mdi-comment-question-outline"
            :color="appBarColor"
            :light-header="dialogHeaderLight"
            max-width="420"
            :persistent="false"
            dismiss-icon
        >
            <div class="text-center pt-2 pb-2">
                <v-row dense>
                    <v-col cols="6">
                        <v-img
                            src="/logo/link_qq_group.jpg"
                            max-width="160"
                            class="mx-auto rounded elevation-2 mb-3"
                            contain
                        ></v-img>
                        <p class="body-1 font-weight-medium mb-1">{{ $t('appHeader.feedbackScanQrCodeQQ') }}</p>
                    </v-col>
                    <v-col cols="6">
                        <v-img
                            src="/logo/link_gongzhonghao.jpg"
                            max-width="160"
                            class="mx-auto rounded elevation-2 mb-3"
                            contain
                        ></v-img>
                        <p class="body-1 font-weight-medium mb-1">{{ $t('appHeader.feedbackScanQrCode') }}</p>
                    </v-col>
                </v-row>
                <p class="body-2 grey--text mt-3 mb-0">{{ $t('appHeader.feedbackOrGithub') }}</p>
            </div>
            <template v-slot:actions>
                <v-spacer></v-spacer>
                <v-btn
                    outlined
                    color="primary"
                    href="https://github.com/PoxenStudio/mybooks/issues"
                    target="_blank"
                    rel="noopener noreferrer"
                >
                    <v-icon left small>mdi-github</v-icon>
                    {{ $t('appHeader.feedbackGithubIssues') }}
                </v-btn>
                <v-spacer></v-spacer>
            </template>
        </AppDialog>

        <AppDialog
            v-if="moduleOn('community')"
            v-model="memoDialog"
            type="action"
            :title="$t('appHeader.memoDialogTitle')"
            icon="mdi-message-draw"
            :color="appBarColor"
            :light-header="dialogHeaderLight"
            max-width="500"
            :persistent="false"
            dismiss-icon
            :confirm-text="$t('appHeader.memoSubmit')"
            confirm-color="primary"
            :confirm-loading="memoSubmitting"
            @confirm="submitMemo"
        >
            <v-select
                v-model="memoType"
                :items="[
                    { text: $t('appHeader.memoTypeSuggestion'), value: 0 },
                    { text: $t('appHeader.memoTypeBookRequest'), value: 1 },
                    { text: $t('appHeader.memoTypeHelp'), value: 2 }
                ]"
                :label="$t('appHeader.memoTypeLabel')"
                outlined
                dense
            ></v-select>
            <v-textarea
                v-model="memoContent"
                :label="$t('appHeader.memoContentLabel')"
                :placeholder="$t('appHeader.memoContentPlaceholder')"
                outlined
                rows="5"
                auto-grow
                hide-details
            ></v-textarea>
        </AppDialog>

        <ai-chat-dialog v-if="moduleOn('ai') && aiLoaded" v-model="ai_enabled" :title-dark="navIsDark" @thinking="ai_thinking = $event" />
    </div>
</template>

<script>
import AppearanceMenu from "~/components/AppearanceMenu.vue";
import { isLightBackground, resolveBrandColor, unifiedIconColor } from "~/utils/appearance";
import {
    FOLLOW_SYSTEM,
    LOCALE_OPTIONS,
    normalizePreference,
    readCachedLanguage,
    resolveLocale,
    writeCachedLanguage,
} from "~/utils/locale";

export default {
    components: {
        AppearanceMenu,
        // AI 弹窗会带上 markdown 解析器，首次打开时再加载
        AiChatDialog: () => import("~/components/AiChatDialog.vue"),
    },
    data() {
        let sidebar = false;
        let miniVariant = false;

        if (process.client) {
            const isLargeScreen = window.innerWidth >= 1280;
            const savedSidebar = localStorage.getItem('drawerSidebar');
            const savedMiniVariant = localStorage.getItem('drawerMiniVariant');

            if (isLargeScreen) {
                if (savedMiniVariant !== null) {
                    miniVariant = savedMiniVariant === 'true';
                    sidebar = true;
                } else if (savedSidebar !== null) {
                    sidebar = savedSidebar === 'true';
                }
            }
        }

        return {
            err: "",
            sidebar,
            miniVariant,
        right: null,
        btn_search: false,
        search: "",
        searchCategory: 'all',
        searchCategories: [
            { value: 'title', label: 'appHeader.searchTitle' },
            { value: 'title_sort', label: 'appHeader.searchTitleSort' },
            { value: 'author', label: 'appHeader.searchAuthor' },
            { value: 'isbn', label: 'appHeader.searchISBN' },
            { value: 'comments', label: 'appHeader.searchComments' },
            { value: 'tags', label: 'appHeader.searchTags' },
            { value: 'series', label: 'appHeader.searchSeries' },
            { value: 'all', label: 'appHeader.searchAll' },
        ],
        categoryMenu: false,
        mobileCategoryMenu: false,
        isFocused: false,
        isMobileFocused: false,
        ai_enabled: false,
        aiLoaded: false,
        ai_thinking: false,
        languageMenu: false,
        languagePref: readCachedLanguage(),
        user: { is_login: false },
        sys: {
            books: 0,
            tags: 0,
            folders: 0,
            authors: 0,
            publishers: 0,
            series: 0,
            users: 0,
            active: 0,
            version: "",
            mtime: "",
            title: "",
            footer: "",
            sidebar_items: [],
            socials: [],
            friends: [],
            // 功能模块快照（multiuser / community / shared_reading / audio / physical / ai）；加载完成前按全开处理
            modules: { multiuser: true, community: true, shared_reading: true, audio: true, physical: true, ai: true },
            allow: {
                register: true,
                download: true,
                push: true,
                read: true,
                physical_books: true,
                share_link: true,
                user_memos: true,
            },
        },
        messages: [],
        runningTasks: [],
        taskPollingTimer: null,
        messagePollingTimer: null,
        idleTaskPolls: 0,
        totalUnread: 0,
        expandedGroups: {},
        feedbackDialog: false,
        memoDialog: false,
        memoType: 0,
        memoContent: '',
        memoSubmitting: false,
    };
    },
    computed: {
        unreadCount() {
            return Math.max(this.totalUnread, this.messages.length);
        },
        appearanceSettings() {
            return this.$store.state.appearance;
        },
        /** 顶栏品牌色：默认 #003153（与改造前一致），可在外观面板自定义 */
        navBgColor() {
            return resolveBrandColor(this.appearanceSettings.brandColor);
        },
        /** 顶栏是否按「深色底」渲染：品牌色偏亮时自动转深色字，避免白字看不清 */
        navIsDark() {
            return !isLightBackground(this.navBgColor);
        },
        /** 侧栏图标是否处于「统一着色」模式（此时颜色由 --app-sidebar-icon 驱动） */
        unifiedIconActive() {
            return Boolean(unifiedIconColor(this.appearanceSettings));
        },
        languageOptions() {
            return LOCALE_OPTIONS.map((item) => ({
                value: item.value,
                label: this.$t(item.label),
            }));
        },
        selectedLanguage() {
            const storeUser = this.$store.state.user || {};
            const userPref = normalizePreference(storeUser.language || this.user.language);
            if (userPref) return userPref;
            if (this.languagePref) return this.languagePref;
            const site = normalizePreference(this.sys && this.sys.language);
            return site || FOLLOW_SYSTEM;
        },
        appBarColor() {
            // 对话框/工具条沿用顶栏品牌色；深色主题下保持原来的 'dark'
            return this.$vuetify.theme.dark ? 'dark' : this.navBgColor;
        },
        /**
         * AppDialog 外壳 toolbar 是否需要「浅色底 / 深色字」。
         * appBarColor 在上面的分支里可能是用户自定义的浅色品牌色（浅色主题 + 浅品牌色），
         * 而 AppDialog 默认按深色底白字渲染，所以这里要把亮度结论透传给对话框，
         * 否则白字落在浅底上（与顶栏 :light="!navIsDark" 是同一件事）。
         */
        dialogHeaderLight() {
            return !this.$vuetify.theme.dark && !this.navIsDark;
        },
        isAiFeatureEnabled() {
            if (process.client) {
                return localStorage.getItem('aiEnabled') === 'true';
            }
            return false;
        },
        items: function () {
            const loginLink = { icon: "mdi-account-circle", href: "/login", text: "appHeader.please_login", color:"white" };
            const homeLinks = [
                { icon: "mdi-view-dashboard-outline", href: "/", text: "appHeader.home", color:"blue darken-1" },
            ];
            const userLinks = [
                {
                    icon: "mdi-account-group",
                    text: "appHeader.user_center",
                    color: "blue darken-1",
                    expand: this.isPathMatch("/user/"),
                    groups: [
                        { icon: "mdi-account-cog", href: "/user/usersettings", text: "appHeader.user_setting", color: "blue darken-1" },
                        { icon: "mdi-shield-account", href: "/soledbooks", text: "appHeader.soledBooks", color: "deep-orange"},
                        ...(this.moduleOn("community") ? [
                            { icon: "mdi-notebook", href: "/expected", text: "expected.title", color: "green"},
                        ] : []),
                    ],
                }
            ];
            const adminLinks = [
                {
                    icon: "mdi-cog",
                    text: "appHeader.admin",
                    expand: this.isPathMatch("/admin/"),
                    color: "deep-orange",
                    groups: [
                        { icon: "mdi-cog", href: "/admin/settings", text: "appHeader.systemSettings", color: "blue darken-1"},
                        ...(this.moduleOn("multiuser") ? [{ icon: "mdi-account", href: "/admin/users", text: "appHeader.userManagement", color: "deep-orange"}] : []),
                        { icon: "mdi-import", href: "/admin/imports", text: "appHeader.importBooks", color: "green"},
                        { icon: "mdi-email-search-outline", href: "/admin/email-import", text: "appHeader.emailImportReview", color: "teal"},
                        { icon: "mdi-library-shelves", href: "/admin/books", text: "appHeader.bookManagement", color: "blue darken-2"},
                        ...(this.sys.allow.share_link ? [{ icon: "mdi-cloud-outline", href: "/admin/shares", text: "appHeader.shareManagement", color: "teal" }] : []),
                        ...(this.moduleOn("community") ? [{ icon: "mdi-notebook", href: "/admin/all-expected", text: "expected.allPageTitle", color: "green"}] : []),
                        ...(this.moduleOn("community") && this.sys.allow.user_memos ? [{ icon: "mdi-message-text-outline", href: "/admin/user-memos", text: "memos.pageTitle", color: "blue" }] : []),
                        ...(this.sys.allow.book_review ? [{ icon: "mdi-comment-text-multiple-outline", href: "/admin/book-reviews", text: "adminBookReviews.pageTitle", color: "deep-orange"}] : []),
                        { icon: "mdi-toolbox-outline", href: "/admin/toolbox", text: "appHeader.toolbox", color: "deep-orange"},
                        { icon: "mdi-rhombus-split", href: "/admin/resources", text: "appHeader.resources", color: "teal"},
                        { icon: "mdi-delete-restore", href: "/admin/trash", text: "appHeader.trashManagement", color: "deep-orange"},
                        { icon: "mdi-message-alert-outline", action: "openFeedback", text: "appHeader.feedback", color: "teal"},
                        { icon: "mdi-math-log", href: "/admin/syslog", text: "appHeader.syslog", color: "green"},
                    ],
                },
            ];
            const readingLinks = [
                {
                    icon: "mdi-book-open-page-variant-outline",
                    text: "appHeader.readingInfo",
                    expand: this.isPathMatch("/reading/") || this.isPathMatch("/favorites/") || this.isPathMatch("/wants/") || this.isPathMatch("/read-done/") || this.isPathMatch("/visits/"),
                    color: "blue darken-1",
                    groups: [
                        { icon: "mdi-heart", href: "/favorites", text: "appHeader.favorites", color: "red" },
                        { icon: "mdi-bookmark-plus", href: "/wants", text: "appHeader.wants", color: "orange" },
                        { icon: "mdi-book-open-page-variant", href: "/reading", text: "appHeader.reading", color: "blue" },
                        { icon: "mdi-check-circle", href: "/read-done", text: "appHeader.readDone", color: "green" },
                        { icon: "mdi-history", href: "/history", text: "appHeader.reading_history", color: "blue" },
                        { icon: "mdi-eye-outline", href: "/visits", text: "appHeader.visits", color: "teal" },
                    ]
                }
            ];
            const booklistLinks = [
                {
                    icon: "mdi-view-list",
                    text: "appHeader.booklists",
                    expand: this.isPathMatch("/booklists/"),
                    color: "teal",
                    groups: [
                        { icon: "mdi-account-eye-outline", href: "/booklists/publics", text: "appHeader.publicBooklists", color: "blue darken-1" },
                        // 站点未开启「必须登录」时，公开书单对游客开放（/api/booklists/public 无 @auth）；
                        // 收藏/我的书单需要登录，游客只保留公开书单入口，避免点进去被弹回登录页。
                        ...(this.user.is_login ? [
                            { icon: "mdi-heart-multiple", href: "/booklists/liked", text: "appHeader.likedBooklists", color: "red" },
                            { icon: "mdi-format-list-bulleted-square", href: "/booklists/mylists", text: "appHeader.myBooklists", color: "orange"}
                        ] : []),
                    ],
                }
            ];

            // 管理员配置的侧边栏显示项：空数组表示全部显示（旧配置），
            // 仅含 "none" 表示全部隐藏（设置页全不勾选时写入的哨兵值）
            const showItem = (key) => !this.sys.sidebar_items || this.sys.sidebar_items.length === 0 || this.sys.sidebar_items.includes(key);
            const navLinks = [
                ...(showItem("folders") && this.sys.allow.folder ? [{ icon: "mdi-folder-multiple-outline", href: "/folder", text: "appHeader.folders", count: this.sys.folders, color: "amber darken-2" }] : []),
                ...(showItem("audiobooks") && this.moduleOn("audio") ? [{ icon: "mdi-headphones", href: "/audiobooks", text: "appHeader.audioBooks", count: this.sys.audiobooks, color: "purple"}] : []),
                // 实体书入口不参与上面的 SIDEBAR_ITEMS（侧边栏显示项目）：它是功能而非浏览维度，
                // 由「站点与外观 → 实体书」开关（ENABLE_PHYSICAL_BOOKS / sys.allow.physical_books）
                // 唯一决定——打开即显示，关闭即隐藏，与侧边栏勾选项无关。
                ...(this.sys.allow.physical_books ? [{ icon: "mdi-bookshelf", href: "/printbooks", text: "appHeader.physicalBooks", count: this.sys.physicals, color: "orange"}] : []),
                ...(showItem("authors") ? [{ icon: "mdi-account-group", href: "/author", text: "appHeader.authors", count: this.sys.authors, color: "blue darken-1"}] : []),
                ...(showItem("categories") ? [{ icon: "mdi-shape-plus", href: "/categories", text: "appHeader.categoryBrowse", count: this.sys.categories, color: "green" }] : []),
                ...(showItem("tags") ? [{ icon: "mdi-tag-heart", href: "/tag", text: "appHeader.tags", count: this.sys.tags, color: "deep-orange"}] : []),
                ...(showItem("publishers") ? [{ icon: "mdi-home-group", href: "/publisher", text: "appHeader.publishers", count: this.sys.publishers, color: "blue darken-2"}] : []),
                ...(showItem("series") ? [{ icon: "mdi-library-shelves", href: "/series", text: "appHeader.series", count: this.sys.series, color: "blue darken-2"}] : []),
                ...(showItem("languages") ? [{ icon: "mdi-translate", href: "/language", text: "appHeader.languages", color: "purple"}] : []),
                ...(showItem("rating") ? [{ icon: "mdi-star-shooting", href: "/rating", text: "appHeader.rating", color: "deep-orange"}] : []),
                { icon: "mdi-check-all", href: "/all", text: "appHeader.allBooks", color: "blue"},
            ];

            const friendLinks = [
                {
                    icon: "mdi-link",
                    text: "appHeader.friendLinks",
                    color: "primary",
                    groups: this.sys.friends.map((friend) => ({
                        icon: "mdi-open-in-new",
                        href: friend.href,
                        text: friend.text,
                        color: "primary",
                        favicon: friend.icon || "",
                    })),
                }
            ];

            const memoLink = [
                {
                    icon: "mdi-message-text-outline",
                    text: "appHeader.memo",
                    color: "green",
                    ...(this.user.is_login ? { href: "/memos" } : { action: "openMemo" })
                },
            ];

            return [].concat(this.user.is_login ? [] : [loginLink])
                .concat(homeLinks)
                .concat(this.user.is_login ? userLinks : [])
                .concat(this.user.is_admin ? adminLinks : [])
                .concat(this.user.is_login ? readingLinks : [])
                // REQUIRE_LOGIN 下游客访问公开书单页会被登录闸弹回登录页，不渲染这个死入口。
                .concat(this.moduleOn("shared_reading") && showItem("booklists") && (this.user.is_login || this.sys.allow.require_login !== true) ? booklistLinks: [])
                .concat(navLinks)
                .concat(this.moduleOn("community") && this.sys.allow.user_memos ? memoLink : [])
                .concat(this.moduleOn("shared_reading") && showItem("friends") && this.sys.friends.length > 0 ? friendLinks : [])
        },
    },
    mounted() {
        // Load saved search category from localStorage
        if (process.client) {
            const savedCategory = localStorage.getItem('searchCategory');
            if (savedCategory) {
                this.searchCategory = savedCategory;
            }
        }

        // 复用路由守卫的会话请求，避免首屏再打一次 /user/info
        this.$ensureSession().then((rsp) => {
            this.err = rsp && rsp.err;
            if (!rsp || !rsp.sys || !rsp.user) {
                return;
            }
            this.sys = rsp.sys;
            // 迟到的"匿名快照"不能覆盖已建立的登录会话（登录成功后 header 的响应才回来）
            const storeUser = this.$store.state.user;
            const stale = storeUser && storeUser.is_login && !(rsp.user && rsp.user.is_login);
            if (!stale) {
                this.user = rsp.user;
                this.$store.commit("login", rsp);
            } else {
                this.user = storeUser;
            }
            this.$store.commit("set_title", rsp.sys.title);
            // 这五个字段必须走 mutation：dev 模式 store.strict=true，直接赋值会抛错
            this.$store.commit("sync_sys", rsp.sys);
            localStorage.setItem('sys_title', rsp.sys.title);
            this.applyLanguage(this.user, this.sys);
            // 对外链接的站点基地址（管理员可在设置里指定对外域名），
            // 缓存一份供首屏请求未返回时的分享/OPDS/WebDAV 地址兜底，见 utils/siteUrl.js
            if (process.client && typeof rsp.sys.siteUrl === 'string') {
                localStorage.setItem('sys_site_url', rsp.sys.siteUrl);
            }
            if (process.client && rsp.sys.maxUploadSize !== '') {
                localStorage.setItem('max_upload_size', rsp.sys.maxUploadSize);
            }
            if (process.client && rsp.sys.chunkUploadSize !== '') {
                localStorage.setItem('chunk_upload_size', rsp.sys.chunkUploadSize);
            }
            if (process.client && rsp.sys.theme !== '') {
                localStorage.setItem('site_theme', rsp.sys.theme);
                // 站点默认总是记录进 store：「重置为默认」要用同一份站点默认去重算 darkMode，
                // 否则会把用户钉在内置默认（深色）上。
                this.$store.commit('appearance/setSiteTheme', rsp.sys.theme);
                const userAppearanceSettings = localStorage.getItem('appearance_settings');
                if (!userAppearanceSettings) {
                    // 站点默认深浅色必须写进 store，不能只改 $vuetify.theme.dark：
                    // store 才是深浅色的运行时真值，只改 Vuetify 会让两者一直不一致 ——
                    // 面板选中态错位，且用户之后动任何一项外观都会用 store 里的旧值把整站主题盖回去。
                    // adoptSiteTheme 不写 localStorage 缓存，站点默认每次跟随管理员设置。
                    this.$store.commit('appearance/adoptSiteTheme', rsp.sys.theme);
                }
            }
            if (process.client) {
                // 账号级外观设置（GET /api/user/info 的 user.appearance）优先于站点默认与本地缓存。
                // 服务端返回 {} 表示「这个账号还没保存过外观」，此时保持本地缓存/站点默认不动，
                // 只把同步状态标成「尚未上传」——绝不擅自把本机设置写进账号。
                this.$store.dispatch("appearance/applyFromServer", rsp.user && rsp.user.appearance);
            }
            if (rsp.sys.footer === '') {
                // 不能回写 rsp.sys：上面的 commit("login", rsp) 已让 state.sys 指向
                // 同一个对象，回写等于在 mutation 外改 state，dev 模式 store.strict 会抛错
                this.$store.commit("set_footer", this.$t('appHeader.defaultFooter'));
            }
            this.$store.commit("set_footer_watermark", rsp.sys.footer_watermark);
            this.$store.commit("set_standalone", rsp.sys.standalone);
            this.$store.commit("set_hide_project_links", rsp.sys.hide_project_links);
            if (rsp.user.is_login) {
                if (process.client && localStorage.getItem('drawerSidebar') === null) {
                    this.sidebar = this.$vuetify.breakpoint.lgAndUp;
                    localStorage.setItem('drawerSidebar', this.sidebar);
                }
                if (process.client && localStorage.getItem('drawerMiniVariant') === null) {
                    this.miniVariant = this.$vuetify.breakpoint.lgAndUp;
                    localStorage.setItem('drawerMiniVariant', this.miniVariant);
                }
            }
        });
        this.pollMessages();
        this.loadRunningTasks();
        document.addEventListener("visibilitychange", this.onVisibilityChange);
    },
    beforeDestroy() {
        this.stopPolling();
        document.removeEventListener("visibilitychange", this.onVisibilityChange);
    },
    watch: {
        // 设置保存后重新拉取系统信息：侧边栏显示项、页脚开关等无需整页刷新即可生效
        "$store.state.sysRefresh"() {
            this.refreshUserInfo();
        },
    },
    methods: {
        /**
         * 功能模块是否开启（模块级开关，见 webserver/base/modules.py）。
         * 服务端还没下发 sys.modules 时按开启处理：宁可多显示一秒，
         * 也不要在首屏把入口闪没。
         */
        moduleOn(id) {
            const mods = (this.sys && this.sys.modules) || {};
            return mods[id] !== false;
        },
        refreshUserInfo() {
            this.$backend("/user/info").then((rsp) => {
                if (!rsp || !rsp.sys) return;
                this.sys = rsp.sys;
                this.$store.commit("set_sys", rsp.sys);
                this.applyLanguage(rsp.user, rsp.sys);
            });
        },
        applyLanguage(user, sys) {
            if (typeof this.$applyLocale !== "function") return;
            this.$applyLocale(resolveLocale({
                userLanguage: user && user.language,
                siteLanguage: sys && sys.language,
            })).catch(() => {});
        },
        async changeLanguage(value) {
            const pref = normalizePreference(value) || FOLLOW_SYSTEM;
            this.languagePref = pref;
            writeCachedLanguage(pref);
            if (typeof this.$applyLocale === "function") {
                try {
                    await this.$applyLocale(resolveLocale({
                        userLanguage: pref,
                        siteLanguage: this.sys.language,
                    }));
                } catch (e) {
                    // 语言包加载失败时仍保存偏好
                }
            }
            if (this.sys.footer === '') {
                this.$store.commit("set_footer", this.$t('appHeader.defaultFooter'));
            }
            if (!this.user.is_login) return;
            this.$store.commit("set_user_language", pref);
            this.user = Object.assign({}, this.user, { language: pref });
            this.$backend("/user/language", {
                method: "POST",
                body: JSON.stringify({ language: pref }),
            }).then((rsp) => {
                if (!rsp || rsp.err !== "ok") {
                    this.$alert("error", (rsp && rsp.msg) || this.$t("settings.save_error"));
                }
            });
        },
        isExternalLink(url) {
            return url && (url.startsWith('http://') || url.startsWith('https://'));
        },
        /**
         * 侧栏/列表图标颜色。
         * 「保持多彩」（默认）时返回各项原本写死的 item.color；「统一着色」时返回 null，
         * 由 iconClass() 挂上的 .app-icon-unified 用 CSS 变量统一上色
         * （刻意不走 Vuetify 的 color prop，免得依赖它对 CSS 变量/hex 的解析行为）。
         */
        iconColor(item, fallback) {
            const fallbackColor = fallback === undefined ? '' : fallback;
            if (this.unifiedIconActive && !this.isLoginEntry(item)) return null;
            return (item && item.color) || fallbackColor;
        },
        iconClass(item) {
            return this.unifiedIconActive && !this.isLoginEntry(item) ? 'app-icon-unified' : '';
        },
        /** 「登录」入口是刻意的高亮样式（.login-button 青绿底白字），不参与统一着色 */
        isLoginEntry(item) {
            return Boolean(item) && item.text === 'appHeader.please_login';
        },
        getDefaultAvatar() {
            if (process.client) {
                return window.location.origin + '/avatar/reader.svg';
            }
            return '/avatar/reader.svg';
        },
        getGuestAvatar() {
            if (process.client) {
                return window.location.origin + '/icons/user-guest.svg';
            }
            return '/icons/user-guest.svg';
        },
        handleAvatarError(event) {
            event.target.src = this.getDefaultAvatar();
        },
        toggleMiniVariant() {
            if (!this.sidebar) {
                this.sidebar = true;
                this.miniVariant = false;
            } else {
                this.miniVariant = !this.miniVariant;
            }
            if (process.client) {
                localStorage.setItem('drawerSidebar', this.sidebar);
                localStorage.setItem('drawerMiniVariant', this.miniVariant);
            }
        },
        toggleAi() {
            if (!this.user.is_login) {
                // 走全站自带的对话框（plugins/mybooks.js 的 $alert），并带一个直接去登录页的动作；
                // 原来是原生 alert()：不可翻译、不可换主题、且会阻塞整个页面。
                this.$alert('info', this.$t('appHeader.aiLoginRequired'), '/login');
                return;
            }
            this.aiLoaded = true;
            this.ai_enabled = !this.ai_enabled;
        },
        chunk: function (arr, len) {
            if (!arr || !Array.isArray(arr)) return [];
            const e = arr.length;
            const r = [];
            for (let idx = 0; idx < e; idx += len) {
                const n = Math.min(idx + len, e);
                r.push(arr.slice(idx, n));
            }
            return r;
        },
        selectCategory(category) {
            this.searchCategory = category;
            this.categoryMenu = false;
            // Save the selected category to localStorage
            if (process.client) {
                localStorage.setItem('searchCategory', category);
            }
        },
        doSearch() {
            if (this.$store.state.searchLoading || this.ai_thinking) return;

            if (this.search.trim() !== "") {
                let searchText = this.search.trim();

                // Add the appropriate prefix based on selected category
                if (this.searchCategory !== 'all') {
                    searchText = searchText.replace(/^(title:|title_sort:|author:|isbn:|comments:|tags:|series:|#)/i, '').trim();
                    searchText = this.searchCategory + ':' + searchText;
                }

                if (this.$route.path === '/search' && this.$route.query.name === searchText && !this.$route.query.start) {
                    return;
                }

                // Save the selected category to localStorage
                if (process.client) {
                    localStorage.setItem('searchCategory', this.searchCategory);
                }

                this.$store.commit('search_loading', true);
                // 用回调而不是 .catch：旧 WebView / 老版 vue-router 的 push 返回 undefined
                this.$router.push(
                    "/search?name=" + searchText,
                    () => this.$store.commit('search_loading', false),
                    (error) => {
                        this.$store.commit('search_loading', false);
                        console.error("Search navigation failed:", error);
                    }
                );
            } else {
                const ref = this.$refs.mobile_search || this.$refs.search;
                if (ref) {
                    ref.focus();
                }
            }
        },
        hideMsg(idx, msgid) {
            this.$backend("/user/messages", {
                method: "POST",
                body: JSON.stringify({ id: msgid }),
            }).then((rsp) => {
                if (rsp.err == "ok") {
                    this.messages.splice(idx, 1);
                    this.totalUnread = Math.max(0, this.totalUnread - 1);
                }
            });
        },
        clearAllMessages() {
            this.$backend("/user/messages/clear", {
                method: "POST",
            }).then((rsp) => {
                if (rsp.err == "ok") {
                    this.messages = [];
                    this.totalUnread = 0;
                }
            });
        },
        loadRunningTasks() {
            if (!this.user.is_login || !this.user.is_admin) {
                this.runningTasks = [];
                this.scheduleTaskPolling();
                return;
            }
            this.$backend("/admin/tasks/running").then((rsp) => {
                if (rsp.err == "ok") {
                    this.runningTasks = rsp.tasks || [];
                    this.idleTaskPolls = this.runningTasks.length ? 0 : this.idleTaskPolls + 1;
                }
            }).catch((err) => {
                console.error("Failed to load running tasks:", err);
            }).finally(() => {
                this.scheduleTaskPolling();
            });
        },
        scheduleTaskPolling() {
            this.stopTaskPolling();
            if (document.visibilityState !== "visible") {
                return;
            }
            const delay = this.idleTaskPolls >= 3 ? 30000 : 10000;
            this.taskPollingTimer = setTimeout(() => this.loadRunningTasks(), delay);
        },
        stopTaskPolling() {
            if (this.taskPollingTimer) {
                clearTimeout(this.taskPollingTimer);
                this.taskPollingTimer = null;
            }
        },
        pollMessages() {
            if (!this.user.is_login) {
                this.scheduleMessagePolling();
                return;
            }
            const afterId = this.messages.reduce((max, msg) => Math.max(max, msg.id), 0);
            this.$backend(`/user/messages?after_id=${afterId}`).then((rsp) => {
                if (rsp.err == "ok") {
                    const known = new Set(this.messages.map((msg) => msg.id));
                    const fresh = (rsp.messages || []).filter((msg) => !known.has(msg.id));
                    this.messages = fresh.concat(this.messages);
                    this.totalUnread = rsp.total_unread || 0;
                }
            }).catch((err) => {
                console.error("Failed to load messages:", err);
            }).finally(() => {
                this.scheduleMessagePolling();
            });
        },
        scheduleMessagePolling() {
            this.stopMessagePolling();
            if (document.visibilityState !== "visible") {
                return;
            }
            this.messagePollingTimer = setTimeout(() => this.pollMessages(), 30000);
        },
        stopMessagePolling() {
            if (this.messagePollingTimer) {
                clearTimeout(this.messagePollingTimer);
                this.messagePollingTimer = null;
            }
        },
        stopPolling() {
            this.stopTaskPolling();
            this.stopMessagePolling();
        },
        onVisibilityChange() {
            if (document.visibilityState === "visible") {
                this.idleTaskPolls = 0;
                this.pollMessages();
                this.loadRunningTasks();
            } else {
                this.stopPolling();
            }
        },
        getTaskTypeLabel(serviceType) {
            const typeMap = {
                'autofill': this.$t('appHeader.taskTypeAutofill'),
                'scan': this.$t('appHeader.taskTypeScan'),
                'audio': this.$t('appHeader.taskTypeAudio'),
                'audio_import': this.$t('appHeader.taskTypeAudioImport'),
                'convert': this.$t('appHeader.taskTypeConvert'),
                'ai_fill': this.$t('appHeader.taskTypeAIFill'),
                'title_sort_update': this.$t('appHeader.taskTypeTitleSortUpdate'),
                'metadata_update': this.$t('appHeader.taskTypeMetadataUpdate'),
                'cover_update': this.$t('appHeader.taskTypeCoverUpdate'),
                'save_meta': this.$t('appHeader.taskTypeSaveMeta'),
                'bulk_delete': this.$t('appHeader.taskTypeBulkDelete'),
                'word_count': this.$t('appHeader.taskTypeWordCount'),
                'epub_variant': this.$t('appHeader.taskTypeEpubVariant'),
            };
            return typeMap[serviceType] || "";
        },
        getTaskProgress(task) {
            return Math.round(task.progress);
        },
        isTaskPaused(task) {
            const data = task && task.progress_data;
            return !!data && data.stage === "paused";
        },
        pausedResumeTime(task) {
            const resumeAt = task && task.progress_data && task.progress_data.resume_at;
            if (!resumeAt) {
                return "";
            }
            const date = new Date(resumeAt * 1000);
            const pad = n => String(n).padStart(2, "0");
            return `${pad(date.getHours())}:${pad(date.getMinutes())}`;
        },
        isGroupExpanded(idx, item) {
            if (this.expandedGroups[idx] !== undefined) {
                return this.expandedGroups[idx];
            }
            return item.expand || false;
        },
        toggleGroup(idx, item) {
            this.$set(this.expandedGroups, idx, !this.isGroupExpanded(idx, item));
        },
        handleMiniVariantGroupClick(idx, _item) {
            this.miniVariant = false;
            this.$set(this.expandedGroups, idx, true);
            if (process.client) {
                localStorage.setItem('drawerMiniVariant', this.miniVariant);
            }
        },
        isPathMatch(path) {
            return this.$route.path.indexOf(path) === 0;
        },
        handleLinkAction(action) {
            if (action === 'openFeedback') {
                this.feedbackDialog = true;
            } else if (action === 'openMemo') {
                this.resetMemo();
                this.memoDialog = true;
            }
        },
        submitMemo() {
            if (!this.memoContent.trim()) {
                this.$store.commit('show_snackbar', { message: this.$t('appHeader.memoContentRequired'), color: 'error' });
                return;
            }
            this.memoSubmitting = true;
            this.$backend("/user/memo", {
                method: "POST",
                body: JSON.stringify({
                    memo: this.memoContent.trim(),
                    memo_type: this.memoType
                })
            }).then(rsp => {
                this.memoSubmitting = false;
                if (rsp.err === 'ok') {
                    this.$store.commit('show_snackbar', { message: this.$t('appHeader.memoSubmitSuccess'), color: 'success' });
                    this.memoDialog = false;
                    this.resetMemo();
                } else {
                    this.$store.commit('show_snackbar', { message: rsp.msg || this.$t('appHeader.memoSubmitFailed'), color: 'error' });
                }
            }).catch(() => {
                this.memoSubmitting = false;
                this.$store.commit('show_snackbar', { message: this.$t('appHeader.memoSubmitFailed'), color: 'error' });
            });
        },
        resetMemo() {
            this.memoType = 0;
            this.memoContent = '';
        },
    },
};

</script>

<style>
.avatar-round {
    border-radius: 55% !important;
    overflow: hidden;
    animation: breathing-avatar 3s ease-in-out infinite;
    box-shadow: 0 0 8px rgba(255, 255, 255, 0.6);
}

@keyframes breathing-avatar {
    0%, 100% {
        box-shadow: 0 0 8px rgba(255, 255, 255, 0.3);
        transform: scale(1);
    }
    50% {
        box-shadow: 0 0 16px rgba(255, 255, 255, 0.9);
        transform: scale(1.05);
    }
}

.avatar-img {
    border-radius: 50% !important;
    width: 100%;
    height: 100%;
    object-fit: cover;
    padding: 2px;
}

.app-navigation-drawer {
    border-right: 1px solid var(--ds-hairline, rgba(0, 0, 0, 0.08)) !important;
    box-shadow: none !important;
    transition: background-color 0.2s ease, border-color 0.2s ease, box-shadow 0.2s ease !important;
    top: 56px !important;
    height: calc(100vh - 60px) !important;
    opacity: 1 !important;
}

.v-application .v-navigation-drawer.app-navigation-drawer {
    border-radius: 0 10px 10px 0 !important;
}

/* 抽屉背景由 <html data-appearance-dark> 驱动（app.html 首帧同步写入，applyAppearance 后续维护），
   不依赖组件挂载时 $vuetify.theme.dark 的取值时机，刷新后不会停在浅色 */
html[data-appearance-dark="0"] .v-application .v-navigation-drawer.app-navigation-drawer {
    background-color: var(--ds-surface, #f6f5f4) !important;
}
html[data-appearance-dark="1"] .v-application .v-navigation-drawer.app-navigation-drawer {
    background-color: var(--ds-surface, #202020) !important;
}

.theme--dark .app-navigation-drawer {
    border-right-color: var(--ds-hairline, rgba(255, 255, 255, 0.08)) !important;
    box-shadow: none !important;
}

@media (max-width: 1024px) {
    .app-navigation-drawer {
        top: 56px !important;
        height: calc(100vh - 60px) !important;
        opacity: 1 !important;
    }
}

.app-navigation-drawer .v-list-item {
    position: relative !important;
    z-index: 1 !important;
    opacity: 1 !important;
}

.app-navigation-drawer .v-list-group {
    position: relative !important;
    z-index: 1 !important;
}

.app-navigation-drawer .v-list-item--icon-only {
    z-index: 2 !important;
    opacity: 1 !important;
}


.app-navigation-drawer::before {
    content: '';
    position: absolute;
    top: 0;
    right: 0;
    width: 1px;
    height: 100%;
    background: linear-gradient(to bottom, transparent, rgba(0, 0, 0, 0.12), transparent);
}

.app-navigation-drawer .v-list {
    padding: 12px 8px 12px 0 !important;
}

.login-button {
    background-color: var(--primary-color, #1976D2) !important;
    border-radius: 0 12px 12px 0 !important;
    margin: 3px 0 !important;
    padding: 3px !important;
    color: var(--ds-on-primary, #ffffff) !important;
}

.login-button .v-list-item-title {
    font-size: 16px !important;
    font-weight: 600 !important;
    color: var(--ds-on-primary, #ffffff) !important;
}

.login-button .v-icon {
    margin-left: 12px !important;
}

.app-navigation-drawer .v-list-item--icon-only.login-button .v-icon {
    margin-left: 0 !important;
    color: var(--ds-on-primary, #ffffff) !important;
}

.app-navigation-drawer .v-subheader {
    font-weight: 600 !important;
    letter-spacing: 0.5px !important;
    font-size: 0.75rem !important;
    opacity: 0.8 !important;
}

.app-navigation-drawer .v-list--dense .v-list-item .v-list-item__title,
.app-navigation-drawer .v-list-item--dense .v-list-item__title {
    font-size: 0.9rem !important; /* 1rem = 16px (默认字体大小) */
    font-weight: 500 !important;
    line-height: 1.25rem !important;
}

.app-navigation-drawer .v-list-item-action {
    background: transparent;
    border-radius: var(--ds-radius-sm, 6px);
    padding: 8px !important;
    box-shadow: none;
    transition: background-color 0.2s ease !important;
}

.app-navigation-drawer .v-list-item:hover .v-list-item-action {
    background: color-mix(in srgb, var(--primary-color, #1976D2) 8%, transparent);
    box-shadow: none;
    transform: none;
}

.app-navigation-drawer .v-list-item--active .v-list-item-action {
    background: color-mix(in srgb, var(--primary-color, #1976D2) 14%, transparent);
    box-shadow: none;
    transform: none;
}

.app-navigation-drawer .v-list-item--icon-only {
    justify-content: center;
    padding: 2px 0 !important;
    min-height: 36px !important;
}

.app-navigation-drawer .v-list-item--icon-only .v-icon {
    font-size: 24px;
}

.app-navigation-drawer .v-list-group {
    padding-left: 0 !important;
}

.app-navigation-drawer .v-list-group__header {
    padding-left: 0 !important;
}

.app-navigation-drawer .v-list-group__header > .v-list-item {
    padding-left: 16px !important;
    padding-right: 0 !important;
    background: transparent !important;
}

.app-navigation-drawer .v-list-group__header > .v-list-item > .v-list-item__prepend {
    margin-right: 16px !important;
    min-width: auto !important;
}

.app-navigation-drawer .v-list-group__header > .v-list-item > .v-list-item__content {
    margin-right: 48px !important;
}

.app-navigation-drawer .v-list-group__header > .v-list-item > .v-list-item__append {
    position: absolute !important;
    right: 0 !important;
}

.app-navigation-drawer .v-list-group__header > .v-list-item {
    position: relative !important;
}

.app-navigation-drawer .v-list-group__header__append-icon {
    margin-left: 0px !important;
}

.app-navigation-drawer .v-list-group__header__append-icon .v-icon {
    transform: none !important;
}

.app-navigation-drawer .v-list-group__items > .v-list-item {
    padding-left: 48px !important;
}

.app-navigation-drawer .v-list-group__items > .v-list-item--group-child {
    padding-left: 48px !important;
    min-height: 40px !important;
    position: relative !important;
    z-index: 1 !important;
    opacity: 1 !important;
}

.app-navigation-drawer .v-list-group__items > .v-list-item--group-child .v-list-item-action {
    margin-right: 12px !important;
}

.app-navigation-drawer .v-list-group__items {
    position: relative !important;
    z-index: 1 !important;
    opacity: 1 !important;
}

.app-navigation-drawer .v-list-item:not(.v-list-item--icon-only):hover {
    background: color-mix(in srgb, var(--primary-color, #1976D2) 7%, transparent);
    border-radius: 0 12px 12px 0;
}

.app-navigation-drawer .v-list-item:not(.v-list-item--icon-only):not(.v-list-group__header).v-list-item--active {
    background: color-mix(in srgb, var(--primary-color, #1976D2) 13%, transparent);
    border-radius: 0 12px 12px 0;
}

.app-navigation-drawer .v-list-group__items > .v-list-item--group-child:hover {
    background: color-mix(in srgb, var(--primary-color, #1976D2) 7%, transparent);
    border-radius: 0 12px 12px 0;
}

.app-navigation-drawer .v-list-group__items > .v-list-item--active {
    background: color-mix(in srgb, var(--primary-color, #1976D2) 13%, transparent);
    border-radius: 0 12px 12px 0;
}

.app-navigation-drawer .v-list-item::before {
    border-radius: inherit;
    opacity: 0 !important;
}

.app-navigation-drawer .v-list-item:focus-visible::before {
    opacity: 0.12 !important;
}

.theme--light .app-navigation-drawer .v-list-group__items > .v-list-item--group-child.v-list-item--active {
    color: rgba(0, 0, 0, 0.87) !important;
    caret-color: rgba(0, 0, 0, 0.87) !important;
}

.theme--dark .app-navigation-drawer .v-list-group__items > .v-list-item--group-child.v-list-item--active {
    color: rgba(255, 255, 255, 0.87) !important;
    caret-color: rgba(255, 255, 255, 0.87) !important;
}

.v-list-item--disabled {
    opacity: 0.4 !important;
    pointer-events: none !important;
    cursor: not-allowed !important;
}

.v-list-item--disabled .v-icon {
    filter: grayscale(100%) !important;
}

.app-prepend-item {
    min-height: 48px !important;
    height: 48px !important;
    padding-top: 4px !important;
    padding-bottom: 4px !important;
}

.v-list-item.justify-center {
    padding: 4px 0 !important;
    justify-content: center !important;
    transition: none !important;
    transform: none !important;
    min-height: 48px !important;
    height: 48px !important;
}

.v-list-item.justify-center .v-list-item__prepend {
    margin: 0 !important;
}

.v-list-item.justify-center .v-list-item-avatar {
    margin: 0 !important;
    transition: none !important;
    transform: none !important;
}

.v-list-item.justify-center:hover,
.v-list-item.justify-center:active,
.v-list-item.justify-center:focus,
.v-list-item.justify-center:focus-within,
.v-list-item.justify-center:focus-visible {
    transform: none !important;
    transition: none !important;
}

.v-list-item.justify-center .v-list-item__content {
    display: none !important;
}

.v-list-item.justify-center .v-list-item__prepend,
.v-list-item.justify-center .v-list-item__append {
    transition: none !important;
    transform: none !important;
}

.v-list-item.justify-center * {
    transition: none !important;
    transform: none !important;
    animation: none !important;
}

.v-list-item.justify-center::before,
.v-list-item.justify-center::after {
    display: none !important;
}

@media (max-width: 1024px) {
    .v-navigation-drawer--temporary {
        box-shadow: 2px 0 12px rgba(0, 0, 0, 0.2) !important;
    }

    .v-navigation-drawer--temporary .v-navigation-drawer__scrim {
        opacity: 0.5 !important;
        background-color: rgba(0, 0, 0, 0.5) !important;
    }

    .app-navigation-drawer {
        box-shadow: 4px 0 20px rgba(0, 0, 0, 0.15) !important;
    }
}

.friend-favicon {
    width: 20px;
    height: 20px;
    object-fit: contain;
    border-radius: 50%;
    background-color: #ffffff;
    padding: 2px;
    filter: drop-shadow(0 1px 2px rgba(0, 0, 0, 0.15));
}

/* 侧栏图标的「统一着色」模式：颜色由 --app-sidebar-icon 驱动
   （见 app/src/utils/appearance.js 的 applyAppearance / unifiedIconColor） */
.app-navigation-drawer .app-icon-unified {
    color: var(--app-sidebar-icon, currentColor) !important;
}
</style>

<style scoped>
.category-selector {
    border: 1px dashed rgba(255, 255, 255, 0.2) !important;
}
/* Search field highlight styles */
.desktop-search-field :deep(.v-input__slot),
.mobile-search-field :deep(.v-input__slot) {
    border: 2px solid rgba(255, 255, 255, 0.55) !important;
    border-radius: 24px !important;
    margin-bottom: 2px;
    transition: border-color 0.25s ease, box-shadow 0.25s ease !important;
}

/* light theme focused: bg turns dark → white border */
.desktop-search-field.v-input--is-focused :deep(.v-input__slot),
.mobile-search-field.v-input--is-focused :deep(.v-input__slot) {
    border-color: rgba(255, 255, 255, 0.95) !important;
    box-shadow: 0 0 0 2px rgba(255, 255, 255, 0.2) !important;
}

/* dark theme focused: solo-inverted bg turns white/light → dark border */
.theme--dark .desktop-search-field.v-input--is-focused :deep(.v-input__slot),
.theme--dark .mobile-search-field.v-input--is-focused :deep(.v-input__slot) {
    border-color: rgba(0, 0, 0, 0.6) !important;
    box-shadow: 0 0 0 2px rgba(0, 0, 0, 0.15) !important;
}

/* dark theme default: keep border visible against dark bg */
.theme--dark .desktop-search-field :deep(.v-input__slot),
.theme--dark .mobile-search-field :deep(.v-input__slot) {
    border-color: rgba(255, 255, 255, 0.35) !important;
}

/* 顶栏品牌色为浅色时（.app-bar--on-light）：solo-inverted 搜索框未聚焦是浅底，
   原来的白描边在浅底上看不见，改成深描边；聚焦后底色转深，继续沿用上面的白描边。
   用 :not() 排除聚焦态，否则同为 4 级特异性时会靠源顺序把我的规则错误地套到聚焦态上。 */
.app-bar--on-light .desktop-search-field:not(.v-input--is-focused) :deep(.v-input__slot),
.app-bar--on-light .mobile-search-field:not(.v-input--is-focused) :deep(.v-input__slot) {
    border-color: rgba(0, 0, 0, 0.35) !important;
}

@keyframes blink {
  0%, 50%, 100% { opacity: 1; }
  25%, 75% { opacity: 0.0; }
}
.blink {
  animation: blink 3s infinite;
}

@keyframes breathing {
  0%, 100% {
    color: white;
    opacity: 0.3;
    transform: scale(1);
  }
  50% {
    color: white;
    opacity: 1;
    transform: scale(1.2);
  }
}

.breathing-light {
  width: 12px !important;
  height: 12px !important;
  background-color: #ffffff !important;
  border-radius: 50% !important;
  animation: breathing 3s ease-in-out infinite !important;
  margin-left: 4px !important;
  margin-right: 4px !important;
  box-shadow: 0 0 6px rgba(255, 255, 255, 0.6) !important;
  background: #ffffff !important;
  color: #ffffff !important;
  border: none !important;
  outline: none !important;
  filter: none !important;
  -webkit-appearance: none !important;
  appearance: none !important;
}

.language-menu {
    width: max-content;
    max-width: 260px;
    padding: 4px;
    background: var(--ds-canvas) !important;
    border: 1px solid var(--ds-hairline);
}

.language-menu__list {
    padding: 0;
    background: transparent !important;
}

.language-menu__item {
    min-height: 34px !important;
    margin-bottom: 2px;
    padding: 0 12px !important;
    border-radius: calc(var(--app-radius, 8px) - 2px);
    color: var(--ds-body);
}

.language-menu__item:last-child {
    margin-bottom: 0;
}

.language-menu__item:hover {
    background: var(--ds-surface);
}

.language-menu__item--active {
    background: var(--ds-surface-strong);
}

.language-menu__item--active .language-menu__label {
    color: var(--ds-primary-text);
    font-weight: 500;
}

.language-menu__label {
    font-size: 13px;
    line-height: 1.4;
    white-space: nowrap;
}
</style>
