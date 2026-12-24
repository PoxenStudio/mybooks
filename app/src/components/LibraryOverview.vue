<template>
    <div class="lib-overview" :class="{ 'is-dark': isDark }">
        <!-- 空间占用 -->
        <div class="ov-size">
            <v-icon size="small" class="mr-1">mdi-database-outline</v-icon>
            <span class="ov-label">{{ $t('index.detailLibSize') }}:</span>
            <v-progress-circular v-if="size.loading" indeterminate size="14" width="2" class="ml-2" />
            <span v-else class="ov-size-value">{{ sizeText }}</span>
        </div>

        <div class="ov-cards">
            <!-- 每月入库 -->
            <div class="ov-card ov-monthly">
                <div class="ov-card-title">{{ $t('index.detailMonthlyTitle') }}</div>
                <div class="ov-card-body">
                    <div v-if="monthly.loading" class="ov-center"><v-progress-circular indeterminate size="24" width="2" /></div>
                    <div v-else-if="!monthly.data.length" class="ov-center ov-empty">{{ $t('index.detailNoData') }}</div>
                    <line-chart v-else :chart-data="monthlyData" :chart-options="lineOptions" :styles="canvasStyle" />
                </div>
            </div>

            <!-- 分类饼图 -->
            <div class="ov-card ov-category">
                <div class="ov-card-title">{{ $t('index.detailCategoryDist') }}</div>
                <div class="ov-card-body">
                    <div v-if="category.loading" class="ov-center"><v-progress-circular indeterminate size="24" width="2" /></div>
                    <div v-else-if="!categoryData.labels.length" class="ov-center ov-empty">{{ $t('index.detailNoData') }}</div>
                    <div v-else class="ov-category-content">
                        <div class="ov-donut">
                            <pie-chart :chart-data="categoryData" :chart-options="pieOptions" :styles="canvasStyle" />
                            <div class="ov-donut-center">
                                <span class="ov-donut-total">{{ categoryTotal }}</span>
                                <span class="ov-donut-caption">{{ $t('index.totalBooks') }}</span>
                            </div>
                        </div>
                        <div class="ov-legend">
                            <div v-for="item in categoryItems" :key="item.name" class="ov-legend-item">
                                <span class="ov-legend-dot" :style="{ backgroundColor: item.color }"></span>
                                <span class="ov-legend-name" :title="item.name">{{ item.name }}</span>
                                <span class="ov-legend-count">{{ item.count }}</span>
                                <span class="ov-legend-pct">{{ item.percentText }}%</span>
                            </div>
                        </div>
                    </div>
                </div>
            </div>

            <!-- 标签 Top 50 -->
            <div class="ov-card ov-tags">
                <div class="ov-card-title">{{ $t('index.detailTagsTop') }}</div>
                <div class="ov-card-body">
                    <div v-if="tags.loading" class="ov-center"><v-progress-circular indeterminate size="24" width="2" /></div>
                    <div v-else-if="!tags.data.length" class="ov-center ov-empty">{{ $t('index.detailNoData') }}</div>
                    <div v-else class="ov-tags-scroll">
                        <div :style="{ minWidth: Math.max(tags.data.length * 22, 300) + 'px', height: '100%' }">
                            <bar-chart :chart-data="tagsData" :chart-options="barOptions" :styles="canvasStyle" />
                        </div>
                    </div>
                </div>
            </div>
        </div>
    </div>
</template>

<script>
import { defineAsyncComponent } from "vue";

const PALETTE = [
    '#1976D2', '#42A5F5', '#26C6DA', '#26A69A', '#66BB6A', '#FFB74D',
    '#FF8A65', '#F06292', '#BA68C8', '#7986CB', '#A1887F', '#90A4AE',
];
const UNCATEGORIZED_COLOR = '#BDBDBD';

export default {
    name: 'LibraryOverview',
    components: {
        BarChart: defineAsyncComponent(() => import('~/components/charts/BarChart.vue')),
        LineChart: defineAsyncComponent(() => import('~/components/charts/LineChart.vue')),
        PieChart: defineAsyncComponent(() => import('~/components/charts/PieChart.vue')),
    },
    props: {
        allowPhysicalBooks: { type: Boolean, default: false },
    },
    data: () => ({
        size: { loading: true, data: 0 },
        monthly: { loading: true, data: [] },
        tags: { loading: true, data: [] },
        category: { loading: true, data: { items: [], uncategorized: 0 } },
    }),
    computed: {
        isDark() {
            return this.$vuetify.theme.global.current.dark;
        },
        tickColor() {
            return this.isDark ? '#eee' : '#333';
        },
        gridColor() {
            return this.isDark ? 'rgba(255,255,255,0.1)' : 'rgba(0,0,0,0.1)';
        },
        canvasStyle() {
            return { position: 'relative', width: '100%', height: '100%' };
        },
        sizeText() {
            const mb = this.size.data / 1024 / 1024;
            return mb >= 1024 ? `${(mb / 1024).toFixed(2)} GB` : `${mb.toFixed(1)} MB`;
        },
        monthlyData() {
            const rows = this.monthly.data.slice(0, 24).reverse();
            const datasets = [{
                label: this.$t('index.ebookCount'),
                data: rows.map((r) => r.ebook),
                borderColor: 'rgba(33,150,243,0.9)',
                backgroundColor: 'rgba(33,150,243,0.2)',
                tension: 0.3,
                fill: true,
                pointRadius: 2,
            }];
            if (this.allowPhysicalBooks) {
                datasets.push({
                    label: this.$t('index.physicalCount'),
                    data: rows.map((r) => r.physical),
                    borderColor: 'rgba(255,152,0,0.9)',
                    backgroundColor: 'rgba(255,152,0,0.2)',
                    tension: 0.3,
                    fill: true,
                    pointRadius: 2,
                });
            }
            return { labels: rows.map((r) => r.month), datasets };
        },
        lineOptions() {
            return {
                maintainAspectRatio: false,
                responsive: true,
                plugins: { legend: { display: this.allowPhysicalBooks, position: 'top', labels: { color: this.tickColor, boxWidth: 10, font: { size: 10 } } } },
                scales: {
                    x: { ticks: { color: this.tickColor, font: { size: 10 }, maxRotation: 60, autoSkip: true }, grid: { display: false } },
                    y: { beginAtZero: true, ticks: { color: this.tickColor, font: { size: 10 }, precision: 0 }, grid: { color: this.gridColor } },
                },
            };
        },
        tagsData() {
            return {
                labels: this.tags.data.map((t) => t.name),
                datasets: [{ data: this.tags.data.map((t) => t.count), backgroundColor: 'rgba(33,150,243,0.75)', borderRadius: 3 }],
            };
        },
        categoryItems() {
            const raw = this.category.data.items.map((i) => ({ name: i.name, count: i.count }));
            const hasUncategorized = this.category.data.uncategorized > 0;
            if (hasUncategorized) {
                raw.push({ name: this.$t('index.detailUncategorized'), count: this.category.data.uncategorized });
            }
            const total = raw.reduce((sum, i) => sum + i.count, 0) || 1;
            return raw.map((item, idx) => {
                const percent = (item.count / total) * 100;
                return {
                    ...item,
                    color: hasUncategorized && idx === raw.length - 1 ? UNCATEGORIZED_COLOR : PALETTE[idx % PALETTE.length],
                    percentText: percent > 0 && percent < 1 ? '<1' : String(Math.round(percent)),
                };
            });
        },
        categoryTotal() {
            return this.categoryItems.reduce((sum, i) => sum + i.count, 0);
        },
        categoryData() {
            return {
                labels: this.categoryItems.map((i) => i.name),
                datasets: [{
                    data: this.categoryItems.map((i) => i.count),
                    backgroundColor: this.categoryItems.map((i) => i.color),
                    borderWidth: 0,
                    borderRadius: 4,
                    spacing: 2,
                    hoverOffset: 8,
                }],
            };
        },
        barOptions() {
            return {
                maintainAspectRatio: false,
                responsive: true,
                plugins: { legend: { display: false } },
                scales: {
                    x: { ticks: { color: this.tickColor, font: { size: 10 }, autoSkip: false, maxRotation: 90, minRotation: 60 }, grid: { display: false } },
                    y: { beginAtZero: true, ticks: { color: this.tickColor, font: { size: 10 }, precision: 0 }, grid: { color: this.gridColor } },
                },
            };
        },
        pieOptions() {
            return {
                maintainAspectRatio: false,
                responsive: true,
                layout: { padding: 10 },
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
                                const item = this.categoryItems[ctx.dataIndex];
                                return item ? `${item.count} · ${item.percentText}%` : '';
                            },
                        },
                    },
                },
            };
        },
    },
    mounted() {
        this.load('size', this.size);
        this.load('monthly', this.monthly);
        this.load('tags', this.tags);
        this.load('categories', this.category);
    },
    methods: {
        async load(kind, target) {
            try {
                const rsp = await this.$backend(`/library/stats/${kind}`);
                if (rsp.err === 'ok') {
                    target.data = rsp.data;
                }
            } catch (error) {
                console.warn(`Failed to load library stats ${kind}:`, error);
            } finally {
                target.loading = false;
            }
        },
    },
};
</script>

<style scoped>
.lib-overview {
    margin: 8px 0 12px;
}

.ov-size {
    display: flex;
    align-items: center;
    font-size: 13px;
    margin-bottom: 8px;
    color: rgba(0, 0, 0, 0.65);
}

.lib-overview.is-dark .ov-size {
    color: rgba(255, 255, 255, 0.75);
}

.ov-size-value {
    margin-left: 8px;
    font-weight: bold;
    padding: 2px 10px;
    border-radius: 12px;
    background: rgba(85, 101, 95, 0.15);
}

.ov-cards {
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
}

.ov-card {
    flex: 1 1 240px;
    min-width: 0;
    height: 230px;
    background: rgba(255, 255, 255, 0.9);
    border: 1px solid rgba(0, 0, 0, 0.08);
    border-radius: 16px;
    padding: 8px 12px;
    box-shadow: 0 4px 12px rgba(0, 0, 0, 0.08);
    display: flex;
    flex-direction: column;
    overflow: hidden;
}

.lib-overview.is-dark .ov-card {
    background: rgba(0, 0, 0, 0.82);
    border-color: transparent;
}

.ov-tags {
    flex: 3 1 100%;
}

.ov-monthly {
    flex: 2 1 300px;
}

.ov-category {
    flex: 2 1 300px;
}

.ov-card-title {
    font-size: 12px;
    color: rgba(0, 0, 0, 0.65);
    margin-bottom: 4px;
}

.lib-overview.is-dark .ov-card-title {
    color: rgba(255, 255, 255, 0.7);
}

.ov-card-body {
    flex: 1;
    min-height: 0;
    position: relative;
}

.ov-category-content {
    display: flex;
    align-items: center;
    gap: 12px;
    height: 100%;
    min-height: 0;
}

.ov-donut {
    position: relative;
    flex: 0 0 128px;
    width: 128px;
    height: 128px;
}

.ov-donut-center {
    position: absolute;
    inset: 0;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 1px;
    pointer-events: none;
}

.ov-donut-total {
    font-size: 20px;
    font-weight: 600;
    line-height: 1.1;
    color: rgba(0, 0, 0, 0.87);
    font-variant-numeric: tabular-nums;
}

.ov-donut-caption {
    font-size: 9px;
    letter-spacing: 0.3px;
    color: rgba(0, 0, 0, 0.5);
    white-space: nowrap;
}

.lib-overview.is-dark .ov-donut-total {
    color: rgba(255, 255, 255, 0.92);
}

.lib-overview.is-dark .ov-donut-caption {
    color: rgba(255, 255, 255, 0.55);
}

.ov-legend {
    flex: 1;
    min-width: 0;
    max-height: 100%;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding-right: 2px;
}

.ov-legend::-webkit-scrollbar {
    width: 4px;
}

.ov-legend::-webkit-scrollbar-thumb {
    border-radius: 2px;
    background: rgba(0, 0, 0, 0.15);
}

.lib-overview.is-dark .ov-legend::-webkit-scrollbar-thumb {
    background: rgba(255, 255, 255, 0.2);
}

.ov-legend-item {
    display: flex;
    align-items: center;
    gap: 6px;
    flex: 0 0 auto;
    font-size: 12px;
    line-height: 20px;
}

.ov-legend-dot {
    flex: 0 0 8px;
    width: 8px;
    height: 8px;
    border-radius: 50%;
}

.ov-legend-name {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    color: rgba(0, 0, 0, 0.75);
}

.ov-legend-count,
.ov-legend-pct {
    flex: 0 0 auto;
    font-size: 11px;
    color: rgba(0, 0, 0, 0.45);
    font-variant-numeric: tabular-nums;
}

.ov-legend-pct {
    min-width: 32px;
    text-align: right;
}

.lib-overview.is-dark .ov-legend-name {
    color: rgba(255, 255, 255, 0.8);
}

.lib-overview.is-dark .ov-legend-count,
.lib-overview.is-dark .ov-legend-pct {
    color: rgba(255, 255, 255, 0.5);
}

.ov-center {
    height: 100%;
    display: flex;
    align-items: center;
    justify-content: center;
}

.ov-empty {
    font-size: 12px;
    opacity: 0.6;
}

.ov-tags-scroll {
    height: 100%;
    overflow-x: auto;
    overflow-y: hidden;
}
</style>
