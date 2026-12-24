<template>
    <Doughnut :chart-data="chartData" :chart-options="chartOptions" :styles="styles" />
</template>

<script>
import { Doughnut } from "vue-chartjs";
import { registerChartComponents } from "./registerChartComponents";

registerChartComponents();

export default {
    components: { Doughnut },
    props: {
        chartData: { type: Object, required: true },
        chartOptions: { type: Object, default: () => ({}) },
        styles: { type: Object, default: () => ({}) },
    },
};
</script>
