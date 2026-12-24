<template>
    <ChartLine :chart-data="chartData" :chart-options="chartOptions" :styles="styles" />
</template>

<script>
import { Line as ChartLine } from "vue-chartjs";
import { registerChartComponents } from "./registerChartComponents";

registerChartComponents();

export default {
    components: { ChartLine },
    props: {
        chartData: { type: Object, required: true },
        chartOptions: { type: Object, default: () => ({}) },
        styles: { type: Object, default: () => ({}) },
    },
};
</script>
