import Chart from "chart.js/auto";

const colors = {
    done: "#059669",
    partial: "#d97706",
    in_progress: "#0284c7",
    not_done: "#e11d48",
    unassessed: "#64748b",
};

function render(id, config, destination) {
    const canvas = document.getElementById(id);
    if (!canvas) return;
    new Chart(canvas, {
        ...config,
        options: {
            responsive: true,
            maintainAspectRatio: false,
            onClick(_event, points) {
                if (points.length) {
                    const url = destination(points[0]);
                    if (url) window.location.assign(url);
                }
            },
            onHover(event, points) {
                event.native.target.style.cursor = points.length ? "pointer" : "default";
            },
            ...config.options,
        },
    });
}

const node = document.getElementById("dashboard-data");
if (node) {
    const { statuses, directions, departments, periods, labels } = JSON.parse(node.textContent);
    const percent = new Intl.NumberFormat(document.documentElement.lang, {
        style: "percent", maximumFractionDigits: 1,
    });
    const showPercent = value => percent.format(value / 100);

    render("chart-status", {
        type: "doughnut",
        data: {
            labels: statuses.map(row => row.label),
            datasets: [{ data: statuses.map(row => row.count), backgroundColor: statuses.map(row => colors[row.key]) }],
        },
        options: { plugins: { legend: { display: false } } },
    }, ({ index }) => statuses[index].url);

    render("chart-direction", {
        type: "bar",
        data: {
            labels: directions.map(row => row.label),
            datasets: statuses.map(status => ({
                label: status.label,
                data: directions.map(row => row.counts[status.key]),
                backgroundColor: colors[status.key],
            })),
        },
        options: { scales: { x: { stacked: true }, y: { stacked: true, ticks: { precision: 0 } } } },
    }, ({ index, datasetIndex }) => directions[index].urls[statuses[datasetIndex].key]);

    render("chart-department", {
        type: "bar",
        data: {
            labels: departments.map(row => row.label),
            datasets: [{ label: labels.index, data: departments.map(row => row.index), backgroundColor: "#1F3864" }],
        },
        options: {
            indexAxis: "y",
            scales: { x: { min: 0, max: 100, ticks: { callback: showPercent } } },
            plugins: {
                legend: { display: false },
                tooltip: { callbacks: {
                    label: ({ raw }) => showPercent(raw),
                    afterLabel: ({ dataIndex }) => {
                        const value = departments[dataIndex].onTime;
                        return `${labels.onTime}: ${value === null ? labels.unavailable : showPercent(value)}`;
                    },
                } },
            },
        },
    }, ({ index }) => departments[index].url);

    render("chart-period", {
        type: "line",
        data: {
            labels: periods.map(row => row.label),
            datasets: [{
                label: labels.index, data: periods.map(row => row.index),
                borderColor: "#2E75B6", pointRadius: 5, pointHitRadius: 10,
            }],
        },
        options: {
            scales: { y: { min: 0, max: 100, ticks: { callback: showPercent } } },
            plugins: {
                legend: { display: false },
                tooltip: { callbacks: { label: ({ raw }) => showPercent(raw) } },
            },
        },
    }, ({ index }) => periods[index].url);
}
