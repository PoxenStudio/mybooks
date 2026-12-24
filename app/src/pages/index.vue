<template>
    <div>
    <div v-if="homepageConfigPending" class="home-config-skeleton" aria-hidden="true">
        <div class="home-config-skeleton__panel home-config-skeleton__panel--stats">
            <div class="home-config-skeleton__bar"></div>
        </div>
        <div v-for="panel in 3" :key="'home-config-skeleton-panel-' + panel" class="home-config-skeleton__panel">
            <div class="home-config-skeleton__title"></div>
            <div class="home-config-skeleton__grid">
                <div v-for="n in 6" :key="'home-config-skeleton-cover-' + panel + '-' + n" class="home-config-skeleton__cover"></div>
            </div>
        </div>
    </div>
    <div v-else class="home-sections-container" :class="{ 'home-motion-reduced': !homeMotionEnabled }">
        <div v-if="isSectionEnabled('libraryStats')" class="home-section-slot" :style="{ order: sectionOrder.indexOf('libraryStats') }">
            <v-row class="library-stats-bar" @click="showDetail = !showDetail">
                <v-col cols="12">
                    <div class="stats-container">
                        <v-btn icon variant="text" size="x-small" class="stats-toggle text-white" :title="showDetail ? $t('index.detailHideDetail') : $t('index.detailShowDetail')" @click.stop="showDetail = !showDetail">
                            <v-icon>{{ showDetail ? 'mdi-chevron-up' : 'mdi-chevron-down' }}</v-icon>
                        </v-btn>
                        <div class="stats-content">
                            <div class="stat-group">
                                <span class="stat-label">{{ $t('index.totalBooks') }}:</span>
                                <span class="stat-value" :class="{ 'is-pending': statText('total_books') === null }">{{ statText('total_books') }}</span>
                            </div>
                            <template v-if="allowPhysicalBooks">
                                <div class="stat-separator">|</div>
                                <div class="stat-group">
                                    <span class="stat-label">{{ $t('index.ebookCount') }}:</span>
                                    <span class="stat-value" :class="{ 'is-pending': statText('ebook_count') === null }">{{ statText('ebook_count') }}</span>
                                </div>
                                <div class="stat-separator">|</div>
                                <div class="stat-group">
                                    <span class="stat-label">{{ $t('index.physicalCount') }}:</span>
                                    <span class="stat-value" :class="{ 'is-pending': statText('physical_count') === null }">{{ statText('physical_count') }}</span>
                                </div>
                            </template>
                            <div class="stat-separator">|</div>
                            <div class="stat-group">
                                <span class="stat-label">{{ $t('index.monthNewBooks') }}:</span>
                                <span class="stat-value month-new" :class="{ 'is-pending': statText('month_new') === null }">{{ statText('month_new') }}</span>
                            </div>
                        </div>
                    </div>
                </v-col>
            </v-row>

            <library-overview v-if="libraryStats && showDetail" :allow-physical-books="allowPhysicalBooks"></library-overview>
        </div>

        <div v-if="isSectionEnabled('readingStats')" class="home-section-slot" :style="{ order: sectionOrder.indexOf('readingStats') }">
            <div v-if="!lazyHome" class="reading-stats-banner-wrapper" :class="{ 'is-pending': readingStatsPending }" v-show="readingStatsHasData || readingStatsPending">
                <reading-stats-banner v-if="!$vuetify.display.xs" home :show-title="false" @has-stats="onReadingStatsHasData"></reading-stats-banner>
            </div>
            <home-section-card
                v-else-if="isLoggedIn && !$vuetify.display.xs"
                v-show="readingStatsHasData || readingStatsPending"
                icon="mdi-chart-box-outline"
                :title="$t('index.readingStats.title')"
                storage-key="index.readingStats"
                :default-expanded="false"
                @toggle="onStatsToggle"
            >
                <reading-stats-banner v-show="statsExpanded" home :show-title="false" @has-stats="onReadingStatsHasData"></reading-stats-banner>
            </home-section-card>
        </div>

        <div
            v-if="isSectionEnabled('index.myReading')"
            class="home-section-slot"
            :style="{ order: sectionOrder.indexOf('index.myReading') }"
        >
            <home-section-card
                v-if="readingLoading && isLoggedIn && reading_books.length === 0"
                icon="mdi-book-open-page-variant-outline"
                :title="$t('index.myReading')"
                storage-key="index.myReading"
            >
                <v-row>
                    <v-col cols="4" xs="4" sm="3" md="2" lg="1" v-for="n in 12" :key="'reading-ph'+n" class="book-card">
                        <v-card class="ma-1">
                            <div class="book-img-container">
                                <v-skeleton-loader type="image" class="cover-fill-img"></v-skeleton-loader>
                            </div>
                        </v-card>
                    </v-col>
                </v-row>
            </home-section-card>
            <home-section-card
                v-else-if="reading_books.length > 0"
                icon="mdi-book-open-page-variant-outline"
                :title="$t('index.myReading')"
                storage-key="index.myReading"
            >
                <v-row class="home-cover-grid">
                    <v-col cols="4" xs="4" sm="3" md="2" lg="1" v-for="(book,idx) in get_reading_books" :key="'reading'+idx+book.id" class="book-card" :style="{ '--i': idx }">
                        <v-card :to="book.href" class="ma-1">
                            <div class="book-img-container reading-book-cover" :title="book.title">
                                <v-img
                                    :src="book.thumb"
                                    :aspect-ratio="11 / 15"
                                    class="cover-fill-img book-img-hover"
                                 cover></v-img>
                                <a
                                    class="reading-hover-overlay"
                                    :href="book.readHref"
                                    target="_blank"
                                    :title="$t('index.continueReading')"
                                    @click.stop
                                >
                                    <v-icon class="reading-hover-icon">mdi-book-open-page-variant-outline</v-icon>
                                </a>
                            </div>
                        </v-card>
                    </v-col>
                </v-row>
            </home-section-card>
        </div>

        <div
            v-if="isSectionEnabled('index.socialRecommendation')"
            class="home-section-slot"
            :style="{ order: sectionOrder.indexOf('index.socialRecommendation') }"
        >
            <home-section-card
                v-if="social_recommend_books.length > 0"
                icon="mdi-star-check"
                :title="$t('index.socialRecommendation')"
                storage-key="index.socialRecommendation"
            >
                <v-row class="home-cover-grid">
                    <v-col cols="4" xs="4" sm="3" md="2" lg="1" v-for="(book,idx) in get_social_recommend_books" :key="'social-rec'+idx+book.id" class="book-card" :style="{ '--i': idx }">
                        <v-card :to="book.href" class="ma-1">
                            <div class="book-img-container" :title="book.title">
                                <v-img
                                    :src="book.thumb"
                                    :aspect-ratio="11 / 15"
                                    class="cover-fill-img book-img-hover"
                                 cover></v-img>
                                <div v-if="physicalModuleOn && book.book_type === 1" class="physical-book-badge">
                                    <v-icon size="small" color="white">mdi-bookshelf</v-icon>
                                </div>
                                <div
                                    v-if="book.recommender && book.recommender.avatar"
                                    class="recommender-badge"
                                    :title="book.recommender.nickname"
                                >
                                    <v-avatar size="22">
                                        <v-img :src="book.recommender.avatar" cover></v-img>
                                    </v-avatar>
                                </div>
                            </div>
                        </v-card>
                    </v-col>
                </v-row>
            </home-section-card>
        </div>

        <div
            v-if="isSectionEnabled('index.booklistRecommendation')"
            class="home-section-slot"
            :style="{ order: sectionOrder.indexOf('index.booklistRecommendation') }"
        >
            <home-section-card
                v-if="homepage_booklists.length > 0 || (lazyHome && !booklistsLoaded)"
                icon="mdi-format-list-bulleted-square"
                :title="$t('index.booklistRecommendation')"
                storage-key="index.booklistRecommendation"
                :default-expanded="!lazyHome"
                @toggle="onBooklistsToggle"
            >
                <div v-if="homepage_booklists.length === 0" class="text-center pa-4">
                    <v-progress-circular indeterminate size="24"></v-progress-circular>
                </div>
                <v-row v-else>
                    <v-col cols="12" md="6" v-for="b in homepage_booklists" :key="'home-booklist-' + b.id">
                        <BookListCard :booklist="b" :show-recommend-badge="true" @toggle-like="toggleBooklistLike" />
                    </v-col>
                </v-row>
            </home-section-card>
        </div>

        <div
            v-if="isSectionEnabled('index.randomRecommendation')"
            class="home-section-slot"
            :data-phase="refreshPhase.random"
            :style="{ order: sectionOrder.indexOf('index.randomRecommendation') }"
        >
            <home-section-card
                v-if="random_books.length > 0 || homeBooksLoading"
                icon="mdi-shuffle-variant"
                :title="$t('index.randomRecommendation')"
                storage-key="index.randomRecommendation"
            >
                <template #header-extra>
                    <v-icon color="primary" class="ml-1 refresh-icon" :class="{ 'refresh-icon--spinning': refreshing.random || pendingRefresh.random }" @click="refreshBooks('random')">mdi-refresh</v-icon>
                </template>
                <v-row class="home-cover-grid">
                    <v-col cols="4" xs="4" sm="3" md="2" lg="1" v-for="(book,idx) in get_random_books" :key="'rec'+idx+book.id" class="book-card" :style="{ '--i': idx }">
                        <v-card :to="book.href" class="ma-1">
                            <div class="book-img-container" :title="reasonText(book) || book.title">
                                <v-img
                                    :src="book.thumb"
                                    :aspect-ratio="11 / 15"
                                    class="cover-fill-img book-img-hover"
                                 cover></v-img>
                                <!-- 实体书角标（模块关闭时隐藏） -->
                                <div v-if="physicalModuleOn && book.book_type === 1" class="physical-book-badge">
                                    <v-icon size="small" color="white">mdi-bookshelf</v-icon>
                                </div>
                                <div v-if="reasonText(book)" class="reason-badge">{{ reasonText(book) }}</div>
                            </div>
                        </v-card>
                    </v-col>
                </v-row>
            </home-section-card>
        </div>

        <div
            v-if="isSectionEnabled('index.newRecommendation')"
            class="home-section-slot"
            :data-phase="refreshPhase.new"
            :style="{ order: sectionOrder.indexOf('index.newRecommendation') }"
        >
            <home-section-card
                v-if="get_recent_books.length > 0 || homeBooksLoading"
                icon="mdi-new-box"
                :title="$t('index.newRecommendation')"
                storage-key="index.newRecommendation"
            >
                <template #header-extra>
                    <v-icon color="primary" class="ml-1 refresh-icon" :class="{ 'refresh-icon--spinning': refreshing.new || pendingRefresh.new }" @click="refreshBooks('new')">mdi-refresh</v-icon>
                </template>
                <v-row v-if="get_recent_books.length > 0">
                    <v-col cols="12">
                        <book-cards :books="get_recent_books" class="home-cover-grid">
                            <template #introduce="{ book }">
                                <div v-if="reasonText(book)" class="reason-line text-caption text-primary">{{ reasonText(book) }}</div>
                            </template>
                        </book-cards>
                    </v-col>
                </v-row>
                <v-row v-else class="home-cover-grid">
                    <v-col cols="12" xs="12" sm="6" md="4" lg="3" xl="2" v-for="n in 8" :key="'new-ph'+n" class="book-list-card d-flex">
                        <v-card class="flex-grow-1">
                            <v-row>
                                <v-col cols="4" class="col-book-img">
                                    <div class="book-img-container">
                                        <v-skeleton-loader type="image" class="cover-fill-img"></v-skeleton-loader>
                                    </div>
                                </v-col>
                                <v-col cols="8" class="col-book-info">
                                    <v-skeleton-loader type="text" />
                                </v-col>
                            </v-row>
                        </v-card>
                    </v-col>
                </v-row>
            </home-section-card>
        </div>

        <div
            v-for="card in enabledCustomCards"
            :key="'custom-section-' + card.id"
            class="home-section-slot"
            :style="{ order: sectionOrder.indexOf('custom:' + card.id) }"
        >
            <home-custom-card :card="card" @state="onCustomCardState(card.id, $event)"></home-custom-card>
        </div>
    </div>

    <div v-if="showEmptyState" class="home-empty-state text-center pa-8">
        <v-icon size="48" color="grey-lighten-1">mdi-view-dashboard-outline</v-icon>
        <p class="mt-3 mb-2">{{ $t("index.homeEmpty") }}</p>
        <v-btn v-if="isAdmin" color="primary" variant="text" :to="{ path: '/admin/settings', hash: '#sec-site-site-home-cards' }">
            {{ $t("index.homeConfigure") }}
        </v-btn>
    </div>

    <!-- Release Notes Dialog -->
    <v-dialog v-model="releaseNotesDialog" max-width="480" persistent transition="dialog-bottom-transition">
        <v-card class="release-notes-card">
            <v-card-title class="text-h5 text-center">
                {{ $t('index.versionChanges') }}
                <v-spacer></v-spacer>
                <span class="text-body-2 text-medium-emphasis">{{ countdown }}s</span>
            </v-card-title>
            <v-card-text class="release-notes-card">
                <!-- Render HTML content for release notes -->
                <div v-html="releaseNotesContent" style="max-height: 440px; overflow-y: auto;"></div>
            </v-card-text>
            <v-card-actions class="justify-center">
                <v-btn rounded size="large" color="primary" elevation="2" @click="closeReleaseNotesDialog" class="text-white">
                    {{ $t('common.close') }}
                </v-btn>
            </v-card-actions>
        </v-card>
    </v-dialog>
    </div>
</template>

<script>
import { defineAsyncComponent } from "vue";
import BookCards from "~/components/BookCards.vue";
import BookListCard from "~/components/BookListCard.vue";
import HomeSectionCard from "~/components/HomeSectionCard.vue";
import HomeCustomCard from "~/components/HomeCustomCard.vue";
import { cardSectionKey, defaultHomepageConfig, normalizeHomepageConfig } from "~/utils/homepage";
import { useNuxtApp } from "#app";
import usePageAsyncData from "~/composables/usePageAsyncData";

export default {
    async setup() {
        const nuxtApp = useNuxtApp();
        return usePageAsyncData("homepage-layout", async () => {
            try {
                const response = (await nuxtApp.$backend("/index")) || {};
                return { homepageConfig: response.homepage || null, homepageConfigLoaded: true };
            } catch (error) {
                console.warn("Failed to load homepage layout:", error);
                return { homepageConfig: null, homepageConfigLoaded: true };
            }
        }, {
            lazy: true,
            default: () => ({ homepageConfig: null, homepageConfigLoaded: false }),
        });
    },
    name: 'IndexPage',
    components: {
        BookCards,
        ReadingStatsBanner: defineAsyncComponent(() => import("~/components/ReadingStatsBanner.vue")),
        LibraryOverview: defineAsyncComponent(() => import("~/components/LibraryOverview.vue")),
        BookListCard,
        HomeSectionCard,
        HomeCustomCard,
    },
    computed: {
        get_random_books: function() {
            return this.random_books.map( b => {
                b['href'] = "/book/" + b.id;
                return b;
            });
        },
        get_reading_books: function() {
            return this.reading_books.slice(0, 12).map( b => {
                b['href'] = "/book/" + b.id;
                b['readHref'] = "/read/" + b.id;
                return b;
            });
        },
        get_recent_books: function() {
            return this.new_books.map( b => {
                b['href'] = "/book/" + b.id;
                return b;
            });
        },
        get_social_recommend_books: function() {
            return this.social_recommend_books.map( b => {
                b['href'] = "/book/" + b.id;
                return b;
            });
        },
        homepageConfigPending() {
            return !this.homepageConfigLoaded;
        },
        homepageConfigNormalized() {
            if (!this.homepageConfig) {
                // 拿不到配置（旧后端 / 接口失败）时按老站点的默认可见性兜底：
                // 书单卡默认关闭、其余内置卡可见，而不是把首页整页隐藏
                const fallback = defaultHomepageConfig();
                fallback.hidden = ["index.booklistRecommendation"];
                return fallback;
            }
            return normalizeHomepageConfig(this.homepageConfig);
        },
        sectionOrder() {
            return this.homepageConfigNormalized.order;
        },
        hiddenSections() {
            return new Set(this.homepageConfigNormalized.hidden);
        },
        enabledCustomCards() {
            return this.homepageConfigNormalized.custom.filter(
                (card) => card.value && !this.hiddenSections.has(cardSectionKey(card))
            );
        },
        builtinHasContent() {
            if (this.isSectionEnabled('libraryStats')) return true;
            if (this.isSectionEnabled('readingStats') && this.readingStatsHasData) return true;
            if (this.isSectionEnabled('index.myReading') && this.reading_books.length > 0) return true;
            if (this.isSectionEnabled('index.socialRecommendation') && this.social_recommend_books.length > 0) return true;
            if (this.isSectionEnabled('index.booklistRecommendation') && this.homepage_booklists.length > 0) return true;
            if (this.isSectionEnabled('index.randomRecommendation') && this.random_books.length > 0) return true;
            if (this.isSectionEnabled('index.newRecommendation') && this.new_books.length > 0) return true;
            return false;
        },
        customCardsHaveContent() {
            // 配置了并且填了内容的卡片一定会渲染出外壳（0 结果也会显示"暂无书籍"），
            // "有没有书"不再等价于"有没有内容"
            return this.enabledCustomCards.length > 0;
        },
        customCardsLoading() {
            return Object.keys(this.customCardLoading).some((key) => this.customCardLoading[key]);
        },
        customCardsPending() {
            return this.enabledCustomCards.some(
                (card) => !(card.id in this.customCardLoading) && !(card.id in this.customCardBooks)
            );
        },
        homeLoading() {
            if (this.homeBooksLoading) return true;
            if (this.isSectionEnabled('libraryStats') && this.statsLoading) return true;
            if (this.isSectionEnabled('index.myReading') && this.readingLoading) return true;
            if (this.isSectionEnabled('readingStats') && this.readingStatsPending) return true;
            if (this.isSectionEnabled('index.booklistRecommendation') && !this.booklistsLoaded) return true;
            return this.customCardsLoading || this.customCardsPending;
        },
        showEmptyState() {
            if (this.homepageConfigPending || this.homeLoading) return false;
            return !this.builtinHasContent && !this.customCardsHaveContent;
        },
        indexPage() {
            return this.$store.state.sys && this.$store.state.sys.indexPage;
        },
        isLoggedIn() {
            return !!(this.$store.state.user && this.$store.state.user.is_login);
        },
        isAdmin() {
            return !!(this.$store.state.user && this.$store.state.user.is_admin);
        },
        // 统计接口回填前不再塞「-」占位：未就绪的语义交给 statText() 返回 null，
        // 模板据此出骨架条。这里只做空对象兜底，避免读到 undefined
        stats() {
            return this.libraryStats || {};
        },
        // 滚动动效的目标值。null = 数据未到。四个数字（含「本月新增」）一起滚，
        // 免得三个在跳、一个静止，看着像漏了一个
        statsTargets() {
            if (!this.libraryStats) {
                return null;
            }
            return {
                total_books: Number(this.libraryStats.total_books) || 0,
                ebook_count: Number(this.libraryStats.ebook_count) || 0,
                physical_count: Number(this.libraryStats.physical_count) || 0,
                month_new: this.monthNewTotal,
            };
        },
        readingStatsPending() {
            return this.isLoggedIn && !this.$vuetify.display.xs && !this.readingStatsResolved;
        },
        sysReady() {
            return !!(this.$store.state.sys && this.$store.state.sys.version);
        },
        lazyHome() {
            const lite = this.$store.state.sys && this.$store.state.sys.lite;
            return !!(lite && lite.homeCollapse);
        },
        // 首页动效总开关（设置 › 站点与外观 › 首页与列表 › 首页动效，含书单封面自动滚动）。
        // sys 尚未加载时按开启处理，避免首屏误判成关闭；系统「减少动效」偏好在 CSS 层另行兜底
        homeMotionEnabled() {
            const sys = this.$store.state.sys;
            return !sys || sys.home_motion !== false;
        },
        allowPhysicalBooks() {
            return !!(this.$store.state.sys && this.$store.state.sys.allow && this.$store.state.sys.allow.physical_books);
        },
        // 实体书模块开关：关闭时封面角标一并消失（书本身仍在书库）
        physicalModuleOn() {
            const mods = (this.$store.state.sys && this.$store.state.sys.modules) || {};
            return mods.physical !== false;
        },
        /** 「本月新增」只展示合计：细分（电子书/实体书）在详情面板里 */
        monthNewTotal() {
            const ebooks = Number(this.stats && this.stats.month_ebook_count) || 0;
            const physicals = this.allowPhysicalBooks
                ? (Number(this.stats && this.stats.month_physical_count) || 0)
                : 0;
            return ebooks + physicals;
        },
    },
    watch: {
        // 统计数字是异步回填的（libraryStats 初始为空、模板退回占位符「-」），
        // 所以滚动的触发点必须在这里，而不是 mounted——mounted 时还没有真实数字
        libraryStats(val) {
            if (!val) {
                return;
            }
            this.rollStats();
        },
        indexPage: {
            handler: function(val) {
                this.checkRedirect(val);
            },
            immediate: true
        },
        isLoggedIn(loggedIn) {
            if (loggedIn) {
                this.readingStatsResolved = false;
                if (this.isSectionEnabled('index.myReading')) {
                    this.loadReadingBooks();
                }
            } else {
                this.reading_books = [];
                this.readingStatsHasData = false;
                this.readingStatsResolved = false;
            }
        },
        homepageConfig: {
            deep: true,
            handler() {
                const ids = new Set(this.enabledCustomCards.map((card) => card.id));
                Object.keys(this.customCardBooks).forEach((key) => {
                    if (!ids.has(key)) {
                        delete this.customCardBooks[key];
                        delete this.customCardLoading[key];
                    }
                });
                this.maybeLoadBooklists();
            },
        },
    },
    methods: {
        /** 统计数字加千分位：33274 → 33,274 */
        formatNum(value) {
            const n = Number(value);
            if (!Number.isFinite(n)) return value;
            return n.toLocaleString();
        },
        isSectionEnabled(section) {
            return !this.hiddenSections.has(section);
        },
        onCustomCardState(id, state) {
            this.customCardBooks[id] = !!(state && state.hasBooks);
            this.customCardLoading[id] = !!(state && state.loading);
        },
        async loadLibraryStats() {
            this.statsLoading = true;
            try {
                const rsp = await this.$backend('/library/stats');
                if (rsp.err === 'ok' && rsp.stats) {
                    this.libraryStats = rsp.stats;
                    this.statsFailed = false;
                } else {
                    // 接口通了但没给数据：算失败，别让骨架一直闪成「还在加载」
                    this.statsFailed = true;
                }
            } catch (error) {
                console.warn('Failed to load library stats:', error);
                this.statsFailed = true;
            } finally {
                this.statsLoading = false;
            }
        },
        async checkReleaseNotes() {
            try {
                const rsp = await this.$backend('/admin/release/notes?rand='+Math.random());
                if (rsp.err === 'ok' && rsp.msg) {
                    this.releaseNotesContent = rsp.msg;
                    this.releaseNotesDialog = true;
                    this.startCountdown();
                }
            } catch (error) {
                console.error('Failed to check release notes:', error);
            }
        },
        startCountdown() {
            this.countdown = 30;
            this.countdownTimer = setInterval(() => {
                this.countdown--;
                if (this.countdown <= 0) {
                    this.closeReleaseNotesDialog();
                }
            }, 1000);
        },
        closeReleaseNotesDialog() {
            this.releaseNotesDialog = false;
            if (this.countdownTimer) {
                clearInterval(this.countdownTimer);
                this.countdownTimer = null;
            }
        },
        checkRedirect(type) {
            if (type === 'all') {
                this.$router.replace('/all');
            } else if (type === 'categories') {
                this.$router.replace('/categories');
            }
        },
        reasonText(book) {
            const reason = book.reason;
            if (!reason || !this.$te('index.reason.' + reason.type)) {
                return '';
            }
            return this.$t('index.reason.' + reason.type, { value: reason.value });
        },
        homeSectionEnabled(section) {
            const keys = {
                social: 'index.socialRecommendation',
                random: 'index.randomRecommendation',
                new: 'index.newRecommendation',
            };
            return this.isSectionEnabled(keys[section]);
        },
        async loadHomeSection(section, exclude) {
            try {
                const query = exclude ? `?exclude=${encodeURIComponent(exclude)}` : '';
                const rsp = await this.$backend(`/index/${section}${query}`);
                if (rsp.err !== 'ok') {
                    return;
                }
                if (section === 'social') {
                    this.social_recommend_books = rsp.social_recommend_books || [];
                } else if (section === 'random') {
                    this.random_books = rsp.random_books || [];
                } else if (section === 'new') {
                    this.new_books = rsp.new_books || [];
                }
            } catch (error) {
                console.warn(`Failed to load home section ${section}:`, error);
            }
        },
        async loadHomeBooks() {
            const sections = ['social', 'new', 'random'];
            if (!sections.some((s) => this.homeSectionEnabled(s))) {
                return;
            }
            this.homeBooksLoading = true;
            try {
                // 首屏一次取回三个区块：服务端 new/random 本来就复用同一候选池，
                // 合并后既少两次 RTT，也避免串行等待。
                const rsp = await this.$backend('/index/home');
                if (!rsp || (rsp.err !== 'ok' && rsp.err !== 'nobooks')) {
                    return;
                }
                if (this.homeSectionEnabled('social')) {
                    this.social_recommend_books = rsp.social_recommend_books || [];
                }
                if (this.homeSectionEnabled('new')) {
                    this.new_books = rsp.new_books || [];
                }
                if (this.homeSectionEnabled('random')) {
                    this.random_books = rsp.random_books || [];
                }
            } catch (error) {
                console.warn('Failed to load home books:', error);
            } finally {
                this.homeBooksLoading = false;
            }
        },
        refreshBooks(section) {
            // 请求在途时忽略重复点击，图标以自旋反馈加载状态
            if (this.refreshing[section]) {
                return;
            }
            // 初始加载还没落地时不接单：它挂载后才发的响应会把刷新结果盖回去
            if (this.homeBooksLoading) {
                return;
            }
            // 跨区块串行：两个刷新同时发出去会带同一份 exclude，换出来的书
            // 可能在两个区块重复出现；先排队，等在途的落地，新请求的 exclude
            // 就能把刚换出来的书也算上。排队态图标也转（模板里认 pendingRefresh），
            // 否则点了没反应，用户会以为点击丢了
            if (this.refreshing.random || this.refreshing.new) {
                this.pendingRefresh[section] = true;
                return;
            }
            this.refreshing[section] = true;
            // 作废上一轮尚未落地的 settled 定时器
            clearTimeout(this.refreshSettleTimers[section]);
            this.refreshSettleTimers[section] = null;
            // 旧书先依次抽出（phase=out），数据回来后再依次弹回（phase=in）。
            // 两段都只靠 data-phase 驱动，不依赖 v-if 重挂载，所以书没变时也不会闪
            this.refreshPhase[section] = 'out';
            const shown = this.random_books.concat(this.new_books).map(b => b.id);
            // 退场动画总时长（末张卡片 24ms x 11 + 300ms ≈ 564ms）内不切数据，
            // 否则接口快于动画时卡片会在半途被换掉，退场只播了一半
            let exitTimer = null;
            const minExit = new Promise(resolve => { exitTimer = setTimeout(resolve, 580); });
            // 书籍列表在拆分后的区块接口上（/index 只返回布局配置）：refresh=1 绕过
            // LITE 缓存并换取新随机种子，exclude 让下一批尽量避开屏幕上的书
            const request = this.$backend(`/index/${section}?refresh=1&exclude=${shown.join(',')}`);
            // 死线：$backend 没有超时，请求挂起时退场动画已把书藏住，必须有兜底
            // 把卡片还回来，不能让转圈无限进行。race 只认先到的结局，死线触发后
            // 迟到的响应整个被丢弃，不会在几秒后突然把书换掉
            let deadlineTimer = null;
            const deadline = new Promise((_, reject) => {
                deadlineTimer = setTimeout(() => reject(new Error('refresh deadline')), 15000);
            });
            Promise.race([Promise.all([request, minExit]), deadline]).then( ([rsp]) => {
                // 失败路径也用 'in' 而不是 null：out 是 forwards，580ms 时卡片已经
                // opacity:0，直接撤掉 data-phase 会让它们从 0 硬跳到 1；走一遍回场
                // 动画才是「把书还回来」该有的观感
                if (!rsp || rsp.err !== 'ok') {
                    this.refreshPhase[section] = 'in';
                    this.settleRefreshPhase(section);
                    return;
                }
                const books = (section === 'new' ? rsp.new_books : rsp.random_books) || [];
                // 换不出书（极小书库全被排除等）：保留旧数组、让卡片回场，
                // 否则空数组会把整个区块卡的 v-if 打掉，卡片直接消失
                if (books.length === 0) {
                    this.refreshPhase[section] = 'in';
                    this.settleRefreshPhase(section);
                    return;
                }
                // 切阶段与换数组放在同一 tick：新卡片一挂载就处在入场动画里，
                // 不会再叠加一次常规进场（home-cover-in）
                this.refreshPhase[section] = 'in';
                this.settleRefreshPhase(section);
                if (section === 'new') {
                    this.new_books = books;
                } else {
                    this.random_books = books;
                }
            }).catch( error => {
                console.error('Failed to refresh books:', error);
                this.refreshPhase[section] = 'in';
                this.settleRefreshPhase(section);
            }).finally( () => {
                // 结局已定，两个定时器都没用了：不清的话死线会在成功 15s 后
                // 空 reject 一次（被 race 吞掉，但计时器白挂）
                clearTimeout(exitTimer);
                clearTimeout(deadlineTimer);
                this.refreshing[section] = false;
                // 落地后放行排队的下一棒。这里会重新过一遍守卫——目前唯一可能拦住
                // 它的是 homeBooksLoading（初始加载只在 mounted 跑一次，和刷新起跑
                // 条件互斥，实际到不了），真发生则这一棒被丢弃，不会卡住队列
                const next = ['new', 'random'].find(s => this.pendingRefresh[s]);
                if (next) {
                    this.pendingRefresh[next] = false;
                    this.refreshBooks(next);
                }
            });
        },
        // 回场动画结束后落到 settled，撤掉常驻的 !important 动画声明
        settleRefreshPhase(section) {
            clearTimeout(this.refreshSettleTimers[section]);
            this.refreshSettleTimers[section] = setTimeout(() => {
                this.refreshSettleTimers[section] = null;
                if (this.refreshPhase[section] === 'in') {
                    this.refreshPhase[section] = 'settled';
                }
            }, 1300);
        },
        // 统计条读数：滚动中读 statsDisplay，结束后交回目标值。
        // 返回 null 表示统计还没回来 —— 模板此时画骨架，不留「-」这种看着像真值的东西
        statText(key) {
            const targets = this.statsTargets;
            if (!targets) {
                // 拉取失败给「—」，只有「还在路上」才是骨架
                return this.statsFailed ? '—' : null;
            }
            const rolling = this.statsDisplay && this.statsDisplay[key] !== undefined;
            return this.formatNum(rolling ? this.statsDisplay[key] : targets[key]);
        },
        // 统计数字 0 → 目标值。只在首页动效开启且系统未要求减少动效时执行。
        // 曲线用 easeInOutQuad（起步零速、中段最快、末段缓停）而不是 easeOutCubic：
        // 后者起始导数是平均速度的 3 倍，第一帧就吃掉 3.9%、400ms 冲到 70%，
        // 肉眼看就是「唰一下上去再磨」。这条曲线每帧增量从 0 渐增，数字是一位一位数上去的
        rollStats() {
            if (this._statsRolled || !this.homeMotionEnabled) {
                return;
            }
            if (typeof window === 'undefined' || !window.matchMedia) {
                return;
            }
            if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
                return;
            }
            const targets = this.statsTargets;
            if (!targets) {
                return;
            }
            // 空库（或统计接口失败）时数字太小，滚动没有意义，直接显示原值
            if (targets.total_books < 10) {
                return;
            }
            const keys = Object.keys(targets);
            this._statsRolled = true;
            const started = performance.now();
            const duration = 1600;
            const zero = {};
            keys.forEach((k) => { zero[k] = 0; });
            this.statsDisplay = zero;
            const tick = (now) => {
                const p = Math.min(1, (now - started) / duration);
                const eased = p < 0.5
                    ? 2 * p * p
                    : 1 - Math.pow(-2 * p + 2, 2) / 2;
                const next = {};
                keys.forEach((k) => { next[k] = Math.round(targets[k] * eased); });
                this.statsDisplay = next;
                if (p < 1) {
                    this._statsRaf = requestAnimationFrame(tick);
                } else {
                    this.statsDisplay = null;
                    this._statsRaf = null;
                }
            };
            this._statsRaf = requestAnimationFrame(tick);
        },
        async loadReadingBooks() {
            if (!this.isLoggedIn || !this.isSectionEnabled('index.myReading')) {
                this.reading_books = [];
                return;
            }
            this.readingLoading = true;
            try {
                // home=1 标记这是首页发起的请求，后台在 ENABLE_HOMEPAGE_READING_BOOKS=False
                // 时会直接返回空列表（不影响 /reading 在读书籍列表页本身）
                const rsp = await this.$backend('/reading?home=1&size=12');
                if (rsp.err === 'ok') {
                    this.reading_books = rsp.books || [];
                }
            } catch (error) {
                console.warn('Failed to load reading books:', error);
            } finally {
                this.readingLoading = false;
            }
        },
        onReadingStatsHasData(hasData) {
            this.readingStatsHasData = hasData;
            if (this.isLoggedIn) {
                this.readingStatsResolved = true;
            }
        },
        defer(fn, delay) {
            const id = setTimeout(() => {
                if (window.requestIdleCallback) {
                    window.requestIdleCallback(fn, { timeout: 2000 });
                } else {
                    fn();
                }
            }, delay);
            this.deferTimers.push(id);
        },
        onBooklistsToggle(expanded) {
            if (expanded && this.lazyHome && !this.booklistsLoaded) {
                this.loadBooklists();
            }
        },
        onStatsToggle(expanded) {
            if (expanded) {
                this.statsExpanded = true;
            }
        },
        maybeLoadBooklists() {
            if (this.homepageConfigPending || this.lazyHome) {
                return;
            }
            if (!this.isSectionEnabled('index.booklistRecommendation')) {
                return;
            }
            if (this.booklistsLoaded || this.booklistsLoading) {
                return;
            }
            this.loadBooklists();
        },
        async loadBooklists() {
            if (!this.isSectionEnabled('index.booklistRecommendation')) {
                this.booklistsLoaded = true;
                return;
            }
            if (this.booklistsLoading) {
                return;
            }
            this.booklistsLoading = true;
            try {
                const rsp = await this.$backend('/booklists/homepage');
                if (rsp.err === 'ok') {
                    this.homepage_booklists = rsp.booklists || [];
                }
            } catch (error) {
                console.warn('Failed to load homepage booklists:', error);
            } finally {
                this.booklistsLoading = false;
                this.booklistsLoaded = true;
            }
        },
        async toggleBooklistLike(b) {
            try {
                const rsp = await this.$backend(`/booklist/${b.id}/like`, { method: 'POST' });
                if (rsp.err === 'ok') {
                    b.liked_by_me = rsp.liked;
                    b.like_count += rsp.liked ? 1 : -1;
                } else if (rsp.err === 'user.need_login') {
                    this.$router.push('/login');
                }
            } catch (e) {
                // ignore
            }
        },
    },
    mounted() {
        setTimeout(() => this.checkReleaseNotes(), 1500);
        // Load book sections in parallel after the layout configuration is available.
        this.loadHomeBooks();
        if (this.isSectionEnabled('index.myReading')) {
            this.loadReadingBooks();
        }
        if (this.isSectionEnabled('libraryStats')) {
            if (this.sysReady && this.lazyHome) {
                this.defer(() => this.loadLibraryStats(), 300);
            } else {
                this.loadLibraryStats();
            }
        }
        if (this.isSectionEnabled('index.booklistRecommendation') && !(this.sysReady && this.lazyHome)) {
            this.maybeLoadBooklists();
        }
        // 不再 dispatch resize 强制重排：封面尺寸已由 aspect-ratio 预先确定
    },
    activated() {
        // 当使用 keep-alive 缓存时，激活页面时强制重新计算布局
        this.$nextTick(() => {
            window.dispatchEvent(new Event('resize'));
        });
    },
    beforeUnmount() {
        this.deferTimers.forEach((id) => clearTimeout(id));
        Object.keys(this.refreshSettleTimers).forEach((key) => {
            clearTimeout(this.refreshSettleTimers[key]);
            this.refreshSettleTimers[key] = null;
        });
        if (this._statsRaf) {
            cancelAnimationFrame(this._statsRaf);
            this._statsRaf = null;
        }
        if (this.countdownTimer) {
            clearInterval(this.countdownTimer);
        }
    },
    created() {
        this.$store.commit('navbar', true);
        this.readingLoading = this.isLoggedIn;
        this.homeBooksLoading = ['social', 'random', 'new'].some((s) => this.homeSectionEnabled(s));
    },
    data: () => ({
        random_books: [],
        new_books: [],
        social_recommend_books: [],
        homeBooksLoading: false,
        homepage_booklists: [],
        reading_books: [],
        refreshing: { random: false, new: false },
        // 「换一批」的两段过渡阶段：out=旧书抽出中，in=新书弹回中，null=静止，settled=回场已结束
        refreshPhase: { random: null, new: null },
        refreshSettleTimers: { random: null, new: null },
        // 跨区块刷新排队：另一区块刷新在途时先记下意图，等它落地再发起
        pendingRefresh: { random: false, new: false },
        // 统计数字滚动期间的显示值；null 表示直接用 stats（computed）
        statsDisplay: null,
        readingStatsHasData: false,
        readingStatsResolved: false,
        readingLoading: false,
        statsExpanded: false,
        booklistsLoaded: false,
        booklistsLoading: false,
        deferTimers: [],
        libraryStats: null,
        // 统计接口失败标记：骨架只在「真的还在加载」时出现，失败改显「—」
        statsFailed: false,
        showDetail: false,
        releaseNotesDialog: false,
        releaseNotesContent: '',
        countdown: 10,
        countdownTimer: null,
        statsLoading: true,
        customCardBooks: {},
        customCardLoading: {},
    })
}
</script>

<style>
@media (max-width: 640px) {
    .reading-stats-banner-wrapper {
        display: none;
    }
}

.reading-stats-banner-wrapper.is-pending {
    min-height: 198px;
}

/* 书库统计标题栏样式 */
.library-stats-bar {
    background: var(--at-color-nav-bg);
    color: var(--at-color-on-primary);
    padding: 2px;
    margin: 0;
    border-radius: var(--at-radius-sm);
    box-shadow: var(--at-shadow-subtle);
    cursor: pointer;
}

.library-stats-bar > .v-col--cols-12 {
    padding-top: 6px !important;
    padding-bottom: 6px !important;
}

.stats-container {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 16px;
}

.stats-toggle {
    margin-left: 8px;
    width: 20px !important;
    height: 20px !important;
    min-width: 0 !important;
    padding: 0 !important;
    background: transparent !important;
    box-shadow: none !important;
}

.stats-toggle .v-icon {
    font-size: 16px !important;
    width: 16px;
    height: 16px;
}

.stats-content {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 12px;
    flex: 1;
    justify-content: flex-end;
}

.stat-group {
    display: flex;
    align-items: center;
    gap: 6px;
}

.stat-label {
    font-size: 14px;
    color: color-mix(in srgb, var(--at-color-on-primary) 88%, transparent);
    white-space: nowrap;
}

.stat-value {
    /* 数字滚动时逐帧改文本，等宽字形避免整条统计栏宽度抖动 */
    font-variant-numeric: tabular-nums;
    background: color-mix(in srgb, var(--at-text-emphasis) 30%, transparent);
    color: var(--at-color-on-primary);
    padding: 4px 12px;
    border-radius: var(--at-radius-pill);
    font-weight: bold;
    font-size: 14px;
    min-width: 40px;
    text-align: center;
    box-shadow: none;
}

.stat-value.month-new {
    background: color-mix(in srgb, var(--at-color-on-primary) 22%, transparent);
    border: 1px solid color-mix(in srgb, var(--at-color-on-primary) 35%, transparent);
}

/* 数据未到时的骨架：在胶囊里放一条半透明占位条。
   比「-」好读——「-」容易被当成真的读数，而且它换成 0 的那一帧会闪 */
.stat-value.is-pending {
    color: transparent;
}

.stat-value.is-pending::before {
    content: '';
    display: inline-block;
    width: 2.6em;
    height: 0.92em;
    border-radius: 3px;
    vertical-align: -0.12em;
    background: linear-gradient(
        90deg,
        color-mix(in srgb, var(--at-color-on-primary) 14%, transparent) 25%,
        color-mix(in srgb, var(--at-color-on-primary) 30%, transparent) 37%,
        color-mix(in srgb, var(--at-color-on-primary) 14%, transparent) 63%
    );
    background-size: 400% 100%;
    animation: stat-skeleton-shimmer 1.4s ease infinite;
}

@keyframes stat-skeleton-shimmer {
    from { background-position: 100% 0; }
    to { background-position: 0 0; }
}

.stat-separator {
    color: color-mix(in srgb, var(--at-color-on-primary) 60%, transparent);
    font-size: 16px;
    margin: 0 4px;
}

/* 响应式设计 */
@media (max-width: 768px) {
    .stats-container {
        flex-wrap: nowrap;
        align-items: flex-start;
        gap: 8px;
    }

    .stats-toggle {
        flex: none;
        margin-left: 0;
        margin-top: 2px;
    }

    .stats-content {
        justify-content: flex-start;
        min-width: 0;
    }

    .stat-separator {
        display: none;
    }
}

.new-legend {
    margin-top: 30px;
    margin-bottom: 20px;
}

.home-sections-container {
    display: flex;
    flex-direction: column;
}

.home-config-skeleton {
    display: flex;
    flex-direction: column;
    gap: 15px;
}

.home-config-skeleton__panel {
    background: color-mix(in srgb, var(--at-bg-surface) 80%, transparent);
    border-radius: var(--at-radius-card, 12px);
    padding: 12px 16px 16px;
    box-shadow: var(--at-shadow-subtle);
}

.home-config-skeleton__panel--stats {
    padding: 10px 16px;
}

.home-config-skeleton__bar,
.home-config-skeleton__title,
.home-config-skeleton__cover {
    background: linear-gradient(
        90deg,
        var(--at-bg-subtle) 25%,
        var(--at-bg-subtle-strong) 37%,
        var(--at-bg-subtle) 63%
    );
    background-size: 400% 100%;
    animation: stat-skeleton-shimmer 1.4s ease infinite;
}

.home-config-skeleton__bar {
    height: 20px;
    border-radius: var(--at-radius-sm);
}

.home-config-skeleton__title {
    width: 160px;
    height: 18px;
    border-radius: var(--at-radius-sm);
}

.home-config-skeleton__grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(110px, 1fr));
    gap: 12px;
    margin-top: 12px;
}

.home-config-skeleton__cover {
    aspect-ratio: 3 / 4;
    border-radius: var(--at-radius-control, 8px);
}

@media (prefers-reduced-motion: reduce) {
    .home-config-skeleton__bar,
    .home-config-skeleton__title,
    .home-config-skeleton__cover {
        animation: none;
    }
}

.home-empty-state {
    background: color-mix(in srgb, var(--at-bg-surface) 80%, transparent);
    border-radius: var(--at-radius-card, 12px);
    margin-top: 5px;
}

.home-section-slot {
    display: flex;
    flex-direction: column;
}

/* ── #140-1 首屏区块 / 封面进场过渡 ───────────────────────────────
   纯 CSS keyframes：SSR 首帧 HTML 与 hydration 前一致，动画由浏览器在首绘时
   自行启动。

   区块用「上浮 + 微缩」：46px 上浮 + 缩到 0.972，而不是单纯位移。人眼对 <10px
   的位移几乎无感（旧版就是 10px，观感接近「直接出现」）。缓动用 expo-out
   cubic-bezier(0.16, 1, 0.3, 1)：起步极快、末段拖长，才有「甩到位」的速度感。

   这里**不用** blur：filter: blur() 是唯一必须按面积重算像素的滤镜，挂在区块上
   会把整棵子树并进一个滤镜表面；首页 8 个区块 × 740ms 连续重算，是低端机与老
   WebView 上最直接的掉帧来源，而 blur→0 与 opacity+位移叠起来的观感差距很小。

   封面用「从书脊立起」：绕左边缘 rotateY(-76deg) 转到正面，78% 处过冲 5deg 再
   回正，配一层 brightness 由暗到亮——读起来像从书架上抽出一本再摊平。
   stagger 用 --i（模板里由 v-for 的 idx 写入），58ms 递进、第 14 个封顶：
   新书区块可达上百本，不能把尾部拖得太久。 */
.home-section-slot {
    animation: home-section-in 740ms cubic-bezier(0.16, 1, 0.3, 1) backwards;
}

/* 区块之间 90ms 递进，让「一屏一屏落下来」的顺序感成立。
   用 nth-child 而不是变量：区块数量少且由 v-if 决定，不值得再往模板里塞变量 */
.home-section-slot:nth-child(2) { animation-delay: 90ms; }
.home-section-slot:nth-child(3) { animation-delay: 180ms; }
.home-section-slot:nth-child(4) { animation-delay: 270ms; }
.home-section-slot:nth-child(5) { animation-delay: 360ms; }
.home-section-slot:nth-child(6) { animation-delay: 450ms; }
.home-section-slot:nth-child(7) { animation-delay: 540ms; }
.home-section-slot:nth-child(8) { animation-delay: 630ms; }

@keyframes home-section-in {
    0% {
        opacity: 0;
        transform: translateY(46px) scale(0.972);
    }
    62% {
        opacity: 1;
    }
    100% {
        opacity: 1;
        transform: none;
    }
}

.home-section-slot .book-card,
.home-section-slot .book-list-card {
    animation: home-cover-in 780ms cubic-bezier(0.16, 1, 0.3, 1) backwards;
    animation-delay: calc(min(var(--i, 0), 13) * 58ms);
    /* 绕左侧书脊旋转，而不是绕中心——绕中心会像「卡片翻转」，绕左边才像从书架抽出 */
    transform-origin: left center;
    backface-visibility: hidden;
}

@keyframes home-cover-in {
    0% {
        opacity: 0;
        transform: perspective(1100px) rotateY(-76deg) translateZ(-70px) scale(0.92);
        filter: brightness(0.55);
    }
    55% {
        opacity: 1;
    }
    78% {
        transform: perspective(1100px) rotateY(5deg) translateZ(6px) scale(1.012);
        filter: brightness(1.06);
    }
    100% {
        opacity: 1;
        transform: none;
        filter: none;
    }
}

/* ── 换一批的两段过渡 ─────────────────────────────────────────────
   data-phase 由 refreshBooks 驱动：out 把旧书依次抽走，in 让新书依次弹回。
   两段都靠 !important 压过上面的常规进场，避免「退场还没播完就重播进场」。
   只写在有 data-phase 的区块上，所以其它区块不受影响 */
.home-section-slot[data-phase="out"] .book-card,
.home-section-slot[data-phase="out"] .book-list-card {
    animation: home-cover-out 300ms cubic-bezier(0.4, 0, 0.9, 0.4) forwards !important;
    animation-delay: calc(min(var(--i, 0), 13) * 24ms) !important;
}

@keyframes home-cover-out {
    0% {
        opacity: 1;
        transform: none;
    }
    100% {
        opacity: 0;
        transform: translateY(-44px) rotate(4deg) scale(0.76);
    }
}

.home-section-slot[data-phase="in"] .book-card,
.home-section-slot[data-phase="in"] .book-list-card {
    animation: home-cover-return 620ms cubic-bezier(0.34, 1.42, 0.5, 1) backwards !important;
    animation-delay: calc(min(var(--i, 0), 13) * 42ms) !important;
    transform-origin: left center;
}

/* 1.42 的过冲：末段冲过目标再弹回，弹回的落点比线性停住更有「落定」感 */
@keyframes home-cover-return {
    0% {
        opacity: 0;
        transform: translateY(40px) scale(0.80);
    }
    100% {
        opacity: 1;
        transform: none;
    }
}

/* settled 用 animation:none 压住基础进场规则（置 null 会重播 780ms 展开） */
.home-section-slot[data-phase="settled"] .book-card,
.home-section-slot[data-phase="settled"] .book-list-card {
    animation: none !important;
}

.refresh-icon {
    cursor: pointer;
    border-radius: 50%;
    transition: transform 0.28s ease, color 0.28s ease;
}

.refresh-icon:hover {
    transform: rotate(180deg) scale(1.12);
    color: var(--at-color-primary) !important;
}

/* #140-2 「换一批」请求在途时的自旋反馈。这是功能性加载指示（与
   v-progress-circular 同类），站长关闭首页动效 / 系统减少动效时也保留 */
@keyframes refresh-icon-spin {
    to {
        transform: rotate(360deg);
    }
}

.refresh-icon--spinning {
    animation: refresh-icon-spin 0.8s linear infinite;
    opacity: 0.75;
}

.refresh-icon:focus-visible {
    outline: 2px solid var(--at-color-primary, #1976D2);
    outline-offset: 2px;
}

@media (prefers-reduced-motion: reduce) {
    .refresh-icon,
    .refresh-icon:hover {
        transition: none;
        transform: none;
    }
}

.book-img-container {
    position: relative;
    display: block;
    width: 100%;
    aspect-ratio: 11 / 15;
    overflow: hidden;
    /* #140-3 封面加载期间的占位底色，弱网下不再是一片空白 */
    background: var(--at-bg-subtle-strong);
}

.book-img-container > .v-img {
    width: 100% !important;
    height: auto !important;
}

.book-img-container > .v-img .v-responsive__content {
    width: 100% !important;
    height: 100% !important;
}

.reason-badge {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    padding: 2px 4px;
    font-size: 10px;
    line-height: 14px;
    color: white;
    background: rgba(0, 0, 0, 0.55);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    z-index: 3;
}

.reason-line {
    margin: 2px 4px;
    font-size: 12px;
    line-height: 20px;
}

.physical-book-badge {
    position: absolute;
    top: 6px;
    left: 6px;
    background-color: var(--at-color-info);
    border-radius: 50%;
    width: 24px;
    height: 24px;
    display: flex;
    align-items: center;
    justify-content: center;
    box-shadow: 0 2px 8px color-mix(in srgb, var(--at-color-info) 40%, transparent);
    z-index: 3;
}

.recommender-badge {
    position: absolute;
    bottom: 6px;
    right: 6px;
    display: flex;
    align-items: center;
    justify-content: center;
    line-height: 0;
    border-radius: 50%;
    box-shadow: var(--at-shadow-subtle);
    z-index: 3;
    border: 2px solid var(--at-color-on-primary);
}

.book-img-hover {
    transition: transform 0.3s cubic-bezier(0.4, 0, 0.2, 1);
}

.reading-book-cover {
    container-type: size;
    cursor: pointer;
}

.cover-fill-img.v-img {
    position: absolute;
    top: 50%;
    left: 0;
    width: 100%;
    transform: translateY(-50%);
}

.cover-fill-img .v-img__img {
    object-fit: fill !important;
}

/* ── #140-3 封面加载淡入 ─────────────────────────────────────────
   VImg 自带 fade-transition（Vue 2 对组件 vnode 会从 data.attrs 兜底提取
   props，VImg 挂在 attrs 上的 name/mode 实际有效，默认 0.3s 淡入本就生效）。
   这里把首页封面该过渡调长到 450ms，弱网下加载完成的浮现更柔和；
   前缀限定在首页区块内，其他页面维持原生 0.3s。
   Vuetify 对 transition-default() 生成的规则自带 !important，覆盖必须跟随；
   图片自身 loading 期间由 .book-img-container 的占位底色兜住 */
.home-section-slot .v-img__img.fade-transition-enter-active {
    transition: opacity 450ms ease !important;
}

.reading-hover-overlay {
    position: absolute;
    top: 50%;
    left: 50%;
    width: min(46cqw, 46cqh);
    height: min(46cqw, 46cqh);
    transform: translate(-50%, -50%) scale(0.85);
    border-radius: 50%;
    background: color-mix(in srgb, var(--at-color-primary) 80%, transparent);
    box-sizing: border-box;
    padding: 1px;
    display: flex;
    align-items: center;
    justify-content: center;
    opacity: 0;
    cursor: pointer;
    pointer-events: none;
    z-index: 2;
}

.reading-book-cover:hover .reading-hover-overlay {
    opacity: 1;
    transform: translate(-50%, -50%) scale(1);
    pointer-events: auto;
}

.reading-hover-overlay:hover {
    background: color-mix(in srgb, var(--at-color-primary) 95%, transparent);
}

.reading-hover-icon.v-icon {
    color: var(--at-color-on-primary) !important;
    font-size: min(40cqw, 40cqh) !important;
}

/* hover 时图标做 2s 一轮的抖动动画，提示"点击进入阅读" */
@keyframes reading-icon-shake {
    0%, 100% { transform: rotate(0deg); }
    10% { transform: rotate(-12deg); }
    20% { transform: rotate(10deg); }
    30% { transform: rotate(-9deg); }
    40% { transform: rotate(8deg); }
    50% { transform: rotate(-6deg); }
    60% { transform: rotate(5deg); }
    70% { transform: rotate(-3deg); }
    80% { transform: rotate(2deg); }
    90% { transform: rotate(-1deg); }
}

.reading-book-cover:hover .reading-hover-icon.v-icon {
    animation: reading-icon-shake 2s ease-in-out infinite;
    transform-origin: center;
}

.book-img-hover:hover {
    transform: translateY(-50%) scale(1.1);
    z-index: 2;
    box-shadow: var(--at-shadow-panel);
}

/* 确保书籍卡片在路由切换时正确渲染 */
.book-card {
    min-height: 0;
}

.book-title {
    text-align: center;
    display: block;
    overflow: hidden;
    display: -webkit-box;
    -webkit-line-clamp: 1;
    line-clamp: 1;
    -webkit-box-orient: vertical;
    text-overflow: clip;
    font-size: small;
}

.book-card .v-card {
    overflow: hidden;
}

/* 在读/新评书籍/随机推荐/新书推荐：收窄网格间距，相邻卡片间距 32px → 8px */
.home-cover-grid.v-row {
    --v-col-gap-x: 0px;
    --v-col-gap-y: 0px;
    margin: -8px;
}

.home-cover-grid > .book-card,
.home-cover-grid > .book-list-card {
    padding: 4px;
}

.home-cover-grid .book-card > .v-card,
.home-cover-grid .book-list-card > .v-card {
    margin: 0 !important;
}

/* 首页书卡封面仅右侧圆角，固定 8px，不跟随外观圆角设置 */
.home-section-slot .book-card > .v-card,
.home-section-slot .book-card .book-img-container {
    border-radius: 0 8px 8px 0 !important;
}

/* Release Notes Dialog card font size */
.release-notes-card {
    font-size: 16px;
}
/* Ensure close button text is also 16px */
.release-notes-card .v-btn {
    font-size: 16px !important;
}

/* ── 首页卡片悬停反馈 ──────────────────────────────────────────────
   整卡轻微上浮 + 阴影，和封面自身的放大叠在一起，让各区块手感一致。
   时长/缓动/位移统一收在下面三个变量里，以后调手感只改这里。 */
.home-sections-container {
    --card-hover-lift: -3px;
    --card-hover-duration: 200ms;
    --card-hover-ease: cubic-bezier(0.22, 0.61, 0.36, 1);
}

/* 前缀 .home-section-slot 不能省：本文件的样式是非 scoped 的全局样式，
   而 .book-card 这个类 history.vue 也在用，不加前缀会波及那些页面 */
.home-section-slot .book-card .v-card {
    transition:
        transform var(--card-hover-duration) var(--card-hover-ease),
        box-shadow var(--card-hover-duration) ease;
}

.library-stats-bar {
    transition: box-shadow var(--card-hover-duration) ease;
}

/* 只在真正有鼠标指针的设备上启用悬停位移，避免触屏上点完一直"粘"着 */
@media (hover: hover) and (pointer: fine) {
    /* will-change 只给悬停设备：触屏上几百张封面建层会耗尽低端机显存 */
    .home-section-slot .book-img-hover {
        will-change: transform;
    }

    .home-section-slot .book-card .v-card:hover {
        transform: translateY(var(--card-hover-lift));
        box-shadow: var(--at-shadow-panel);
    }

    /* 在读卡片的封面上盖着 .reading-hover-overlay 圆形按钮，指针落在按钮上而不是图片上，
       所以这里不能用 .book-img-hover:hover，必须跟着容器走。放大倍数也比其它卡小，
       免得和按钮自己的弹出动画抢视线 */
    .reading-book-cover:hover .book-img-hover {
        transform: translateY(-50%) scale(1.08);
    }

    .library-stats-bar:hover {
        box-shadow: var(--at-shadow-panel);
    }
}

/* 用户要求减少动效时只去掉过渡（瞬间切换终态），不改 transform 本身 ——
   .cover-fill-img 靠 translateY(-50%) 做垂直居中，这里覆写成 none 会让封面错位 */
@media (prefers-reduced-motion: reduce) {
    .home-section-slot .book-card .v-card,
    .book-img-hover,
    .library-stats-bar {
        transition: none;
    }
}

/* ── 首页动效总开关的关闭态（ENABLE_HOME_MOTION=False → .home-motion-reduced）
   与系统 prefers-reduced-motion：停用 #140 新增的进场 / 淡入动画，区块直接呈现
   终态（书单封面自动滚动在 BookListCard 里另行停止）。
   「换一批」在途自旋是功能性加载指示，两种模式下都保留 */
.home-motion-reduced .home-section-slot,
.home-motion-reduced .home-section-slot .book-card,
.home-motion-reduced .home-section-slot .book-list-card,
.home-motion-reduced .home-section-slot[data-phase] .book-card,
.home-motion-reduced .home-section-slot[data-phase] .book-list-card {
    animation: none !important;
}

.home-motion-reduced .home-section-slot .v-img__img.fade-transition-enter-active {
    transition: none !important;
}

/* 占位骨架的呼吸光同理：减少动效时只留一条静态灰条 */
.home-motion-reduced .stat-value.is-pending::before {
    animation: none;
}

@media (prefers-reduced-motion: reduce) {
    .home-section-slot,
    .home-section-slot .book-card,
    .home-section-slot .book-list-card,
    .home-section-slot[data-phase] .book-card,
    .home-section-slot[data-phase] .book-list-card {
        animation: none !important;
    }

    .home-section-slot .v-img__img.fade-transition-enter-active {
        transition: none !important;
    }

    .stat-value.is-pending::before {
        animation: none !important;
    }
}
</style>

