import {
    ArcElement,
    BarElement,
    CategoryScale,
    Chart as ChartJS,
    Filler,
    Legend,
    LinearScale,
    LineElement,
    PointElement,
    Title,
    Tooltip,
} from "chart.js";

let registered = false;

export function registerChartComponents() {
    if (registered) return;
    ChartJS.register(
        ArcElement,
        BarElement,
        CategoryScale,
        Filler,
        Legend,
        LinearScale,
        LineElement,
        PointElement,
        Title,
        Tooltip,
    );
    registered = true;
}
