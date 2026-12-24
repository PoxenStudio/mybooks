<template>
    <Pie :chart-data="chartData" :chart-options="chartOptions" :styles="styles" />
</template>

<script>
import { Pie } from "vue-chartjs";
import { registerChartComponents } from "./registerChartComponents";

registerChartComponents();

export default {
    components: { Pie },
    props: {
        chartData: { type: Object, required: true },
        chartOptions: { type: Object, default: () => ({}) },
        styles: { type: Object, default: () => ({}) },
    },
};
</script>
