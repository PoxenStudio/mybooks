<template>
    <v-row v-if="stats" class="reading-stats-banner" :class="{ 'is-dark': isDark }">
        <v-col cols=12>
            <div class="d-flex align-center mb-2" v-if="showTitle">
                <p class="ma-0 text-h6">{{ $t('index.readingStats.title') }}</p>
            </div>
            <div class="reading-stats-cards">
                <!-- 总阅读时长 -->
                <div class="stats-card total-hours-card">
                    <div class="stats-card-label">{{ $t('index.readingStats.totalReadingHours') }}</div>
                    <div class="stats-card-body total-hours-body">
                        <div class="total-hours-circle">
                            <span class="total-hours-number">
                                <span class="total-hours-int">{{ totalHours.intPart }}</span><span class="total-hours-frac">.{{ totalHours.fracPart }}</span>
                            </span>
                            <span class="total-hours-unit">{{ $t('index.readingStats.hoursUnit') }}</span>
                        </div>
                    </div>
                </div>

                <!-- 下载 / 推送汇总 -->
                <div class="stats-card">
                    <div class="stats-card-label">{{ $t('index.readingStats.downloadAndPush') }}</div>
                    <div class="stats-card-body chart-body">
                        <bar-chart :chart-data="totalsBarData" :chart-options="barOptions" :styles="chartCanvasStyle" />
                    </div>
                </div>

                <!-- 阅读热力图（近13周） -->
                <div class="stats-card wide">
                    <div class="stats-card-label">{{ $t('index.readingStats.readingHeatmap') }}</div>
                    <div class="stats-card-body">
                        <reading-heatmap :days="heatmapDays" compact />
                    </div>
                </div>

                <!-- 近8周下载与推送 -->
                <div class="stats-card wide">
                    <div class="stats-card-label">{{ $t('index.readingStats.weeklyDownloadAndPush') }}</div>
                    <div class="stats-card-body chart-body">
                        <line-chart :chart-data="weeklyEventsData" :chart-options="lineOptions" :styles="chartCanvasStyle" />
                    </div>
                </div>

                <!-- 书籍状态分布 -->
                <div class="stats-card book-status-card">
                    <div class="stats-card-label">{{ $t('index.readingStats.bookStatus') }}</div>
                    <div class="stats-card-body chart-body">
                        <div class="book-status-content">
                            <div class="book-status-donut">
                                <doughnut-chart :chart-data="bookStatusData" :chart-options="bookStatusOptions" :styles="chartCanvasStyle" />
                                <div class="book-status-center">
                                    <span class="book-status-total">{{ bookStatusTotal }}</span>
                                    <span class="book-status-caption">{{ $t('index.readingStats.bookStatus') }}</span>
                                </div>
                            </div>
                            <div class="book-status-legend">
                                <div v-for="item in bookStatusItems" :key="item.key" class="book-status-legend-item">
                                    <span class="book-status-dot" :style="{ backgroundColor: item.color }"></span>
                                    <span class="book-status-name" :title="item.name">{{ item.name }}</span>
                                    <span class="book-status-count">{{ item.count }}</span>
                                </div>
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        </v-col>
    </v-row>
</template>

<script>
import { defineAsyncComponent } from "vue";
import ReadingHeatmap from '~/components/ReadingHeatmap.vue';

// 图表依赖 chart.js，体积较大且只在有统计数据后才需要。
// 保持异步组件，避免 chart.js 被打进首页首屏 chunk。
export default {
    name: 'ReadingStatsBanner',
    components: {
        BarChart: defineAsyncComponent(() => import('~/components/charts/BarChart.vue')),
        LineChart: defineAsyncComponent(() => import('~/components/charts/LineChart.vue')),
        DoughnutChart: defineAsyncComponent(() => import('~/components/charts/DoughnutChart.vue')),
        ReadingHeatmap,
    },
    props: {
        uid: { type: [Number, String], default: null },
        showTitle: { type: Boolean, default: true },
        // 首页 banner 传 home：后端据此让 ENABLE_HOMEPAGE_READING_STATS 生效（阅读记录页不传）
        home: { type: Boolean, default: false },
    },
    data: () => ({
        stats: null,
    }),
    computed: {
        chartCanvasStyle() {
            return { position: 'relative', width: '100%', height: '100%' };
        },
        isDark() {
            return this.$vuetify.theme.global.current.dark;
        },
        chartTickColor() {
            return this.isDark ? '#eee' : '#333';
        },
        chartGridColor() {
            return this.isDark ? 'rgba(255,255,255,0.1)' : 'rgba(0,0,0,0.1)';
        },
        isLoggedIn() {
            return !!(this.$store.state.user && this.$store.state.user.is_login);
        },
        totalHours() {
            const hours = ((this.stats && this.stats.totals.total_reading_seconds) || 0) / 3600;
            const rounded = Math.round(hours * 100) / 100;
            const [intPart, fracPart] = rounded.toFixed(2).split('.');
            return { intPart, fracPart };
        },
        totalsBarData() {
            const totals = (this.stats && this.stats.totals) || { download_count: 0, push_count: 0 };
            return {
                labels: [this.$t('index.readingStats.downloads'), this.$t('index.readingStats.pushes')],
                datasets: [{
                    data: [totals.download_count, totals.push_count],
                    backgroundColor: ['rgba(33,150,243,0.75)', 'rgba(76,175,80,0.75)'],
                    borderRadius: 6,
                }],
            };
        },
        weekly() {
            return (this.stats && this.stats.weekly) || [];
        },
        weekLabels() {
            return this.weekly.map((w) => w.week_start.slice(5));
        },
        heatmapDays() {
            return (this.stats && this.stats.heatmap && this.stats.heatmap.days) || [];
        },
        weeklyEventsData() {
            return {
                labels: this.weekLabels,
                datasets: [
                    {
                        label: this.$t('index.readingStats.downloads'),
                        data: this.weekly.map((w) => w.download_count),
                        borderColor: 'rgba(33,150,243,0.9)',
                        backgroundColor: 'rgba(33,150,243,0.2)',
                        tension: 0.3,
                    },
                    {
                        label: this.$t('index.readingStats.pushes'),
                        data: this.weekly.map((w) => w.push_count),
                        borderColor: 'rgba(76,175,80,0.9)',
                        backgroundColor: 'rgba(76,175,80,0.2)',
                        tension: 0.3,
                    },
                ],
            };
        },
        bookStatus() {
            return (this.stats && this.stats.book_status) || { reading: 0, to_read: 0, finished: 0 };
        },
        bookStatusItems() {
            const s = this.bookStatus;
            return [
                { key: 'reading', name: this.$t('index.readingStats.reading'), count: s.reading, color: '#FFB74D' },
                { key: 'to_read', name: this.$t('index.readingStats.toRead'), count: s.to_read, color: '#BDBDBD' },
                { key: 'finished', name: this.$t('index.readingStats.finished'), count: s.finished, color: '#66BB6A' },
            ];
        },
        bookStatusTotal() {
            return this.bookStatusItems.reduce((sum, i) => sum + i.count, 0);
        },
        bookStatusData() {
            return {
                labels: this.bookStatusItems.map((i) => i.name),
                datasets: [{
                    data: this.bookStatusItems.map((i) => i.count),
                    backgroundColor: this.bookStatusItems.map((i) => i.color),
                    borderWidth: 0,
                    borderRadius: 4,
                    spacing: 2,
                    hoverOffset: 6,
                }],
            };
        },
        barOptions() {
            return {
                maintainAspectRatio: false,
                responsive: true,
                plugins: { legend: { display: false } },
                scales: {
                    x: { ticks: { color: this.chartTickColor, font: { size: 10 } }, grid: { display: false } },
                    y: { beginAtZero: true, ticks: { color: this.chartTickColor, font: { size: 10 }, precision: 0, stepSize: 1 }, grid: { color: this.chartGridColor } },
                },
            };
        },
        lineOptions() {
            return {
                maintainAspectRatio: false,
                responsive: true,
                plugins: { legend: { display: true, position: 'left', labels: { color: this.chartTickColor, boxWidth: 10, font: { size: 10 } } } },
                scales: {
                    x: { ticks: { color: this.chartTickColor, font: { size: 10 } }, grid: { display: false } },
                    y: { beginAtZero: true, ticks: { color: this.chartTickColor, font: { size: 10 }, precision: 0, stepSize: 1 }, grid: { color: this.chartGridColor } },
                },
            };
        },
        bookStatusOptions() {
            return {
                maintainAspectRatio: false,
                responsive: true,
                layout: { padding: 8 },
                cutout: '62%',
                animation: { animateRotate: true, animateScale: true, duration: 700, easing: 'easeOutQuart' },
                plugins: {
                    legend: { display: false },
                    tooltip: {
                        backgroundColor: 'rgba(17, 24, 39, 0.92)',
                        padding: 10,
                        cornerRadius: 8,
                        displayColors: false,
                        callbacks: {
                            label: (ctx) => {
                                const item = this.bookStatusItems[ctx.dataIndex];
                                return item ? String(item.count) : '';
                            },
                        },
                    },
                },
            };
        },
    },
    methods: {
        async loadStats() {
            if (!this.isLoggedIn) {
                this.stats = null;
                this.$emit('has-stats', false);
                return;
            }
            try {
                const params = [];
                if (this.uid) params.push(`uid=${encodeURIComponent(this.uid)}`);
                if (this.home) params.push('home=1');
                const url = `/user/reading_stats${params.length ? '?' + params.join('&') : ''}`;
                const rsp = await this.$backend(url);
                if (rsp.err === 'ok' && rsp.enabled) {
                    this.stats = rsp;
                    this.$emit('has-stats', true);
                } else {
                    this.stats = null;
                    this.$emit('has-stats', false);
                }
            } catch (error) {
                console.warn('Failed to load reading stats:', error);
                this.stats = null;
                this.$emit('has-stats', false);
            }
        },
    },
    watch: {
        isLoggedIn(loggedIn) {
            if (loggedIn) {
                this.loadStats();
            }
        },
    },
    mounted() {
        this.loadStats();
    },
};
</script>

<style scoped>
.reading-stats-banner {
    margin-top: 8px;
    margin-bottom: 16px;
}

.reading-stats-cards {
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
}

.stats-card {
    flex: 1 1 155px;
    min-width: 0;
    height: 150px;
    background: rgba(255, 255, 255, 0.9);
    border: 1px solid rgba(0, 0, 0, 0.08);
    border-radius: 16px;
    padding: 8px 12px;
    box-shadow: 0 4px 12px rgba(0, 0, 0, 0.08);
    display: flex;
    flex-direction: column;
    overflow: hidden;
}

.reading-stats-banner.is-dark .stats-card {
    background: rgba(0, 0, 0, 0.82);
    border-color: transparent;
    box-shadow: 0 4px 12px rgba(0, 0, 0, 0.15);
}

.stats-card.wide {
    flex: 2 1 250px;
}

.total-hours-card {
    flex: 1 1 120px;
    max-width: 140px;
    padding-left: 4px;
    padding-right: 4px;
}

.stats-card-label {
    color: rgba(0, 0, 0, 0.65);
    font-size: 12px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}

.reading-stats-banner.is-dark .stats-card-label {
    color: rgba(255, 255, 255, 0.85);
}

.stats-card-body {
    flex: 1;
    min-height: 0;
    position: relative;
}

.chart-body {
    padding-top: 4px;
}

.book-status-card {
    flex: 1 1 220px;
}

.book-status-content {
    display: flex;
    align-items: center;
    gap: 10px;
    height: 100%;
    min-height: 0;
}

.book-status-donut {
    position: relative;
    flex: 0 0 84px;
    width: 84px;
    height: 84px;
}

.book-status-center {
    position: absolute;
    inset: 0;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 1px;
    pointer-events: none;
}

.book-status-total {
    font-size: 15px;
    font-weight: 600;
    line-height: 1.1;
    color: rgba(0, 0, 0, 0.87);
    font-variant-numeric: tabular-nums;
}

.book-status-caption {
    font-size: 8px;
    letter-spacing: 0.2px;
    color: rgba(0, 0, 0, 0.5);
    white-space: nowrap;
}

.reading-stats-banner.is-dark .book-status-total {
    color: rgba(255, 255, 255, 0.92);
}

.reading-stats-banner.is-dark .book-status-caption {
    color: rgba(255, 255, 255, 0.55);
}

.book-status-legend {
    flex: 1;
    min-width: 0;
    max-height: 100%;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 2px;
}

.book-status-legend-item {
    display: flex;
    align-items: center;
    gap: 5px;
    flex: 0 0 auto;
    font-size: 11px;
    line-height: 18px;
}

.book-status-dot {
    flex: 0 0 7px;
    width: 7px;
    height: 7px;
    border-radius: 50%;
}

.book-status-name {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    color: rgba(0, 0, 0, 0.75);
}

.book-status-count {
    flex: 0 0 auto;
    font-size: 10px;
    color: rgba(0, 0, 0, 0.45);
    font-variant-numeric: tabular-nums;
}

.reading-stats-banner.is-dark .book-status-name {
    color: rgba(255, 255, 255, 0.8);
}

.reading-stats-banner.is-dark .book-status-count {
    color: rgba(255, 255, 255, 0.5);
}

.total-hours-body {
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 3px;
    container-type: size;
}

.total-hours-circle {
    width: min(100cqw, 100cqh);
    height: min(100cqw, 100cqh);
    border-radius: 50%;
    background: rgba(33, 150, 243, 0.18);
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    color: rgba(0, 0, 0, 0.87);
}

.reading-stats-banner.is-dark .total-hours-circle {
    background: rgba(33, 150, 243, 0.28);
    color: #ffffff;
}

.total-hours-number {
    line-height: 1;
}

.total-hours-int {
    font-size: 20px;
    font-weight: bold;
}

.total-hours-frac {
    font-size: 14px;
    font-weight: bold;
}

.total-hours-unit {
    font-size: 11px;
    margin-top: 2px;
    color: rgba(0, 0, 0, 0.6);
}

.reading-stats-banner.is-dark .total-hours-unit {
    color: rgba(255, 255, 255, 0.85);
}

@media (max-width: 600px) {
    .stats-card, .stats-card.wide {
        flex: 1 1 100%;
        max-width: 100%;
    }
}
</style>
