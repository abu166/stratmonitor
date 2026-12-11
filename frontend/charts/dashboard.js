import Chart from "chart.js/auto";

function statusFill(canvas, color, index) {
    const tile = document.createElement("canvas");
    tile.width = tile.height = 10;
    const brush = tile.getContext("2d");
    brush.fillStyle = color;
    brush.fillRect(0, 0, 10, 10);
    brush.strokeStyle = "rgba(255, 255, 255, 0.72)";
    brush.fillStyle = brush.strokeStyle;
    brush.lineWidth = 1;
    brush.beginPath();
    switch (index) {
        case 0:
            brush.moveTo(0, 10);
            brush.lineTo(10, 0);
            break;
        case 1:
            brush.moveTo(0, 5);
            brush.lineTo(10, 5);
            break;
        case 2:
            brush.arc(5, 5, 1.5, 0, 2 * Math.PI);
            brush.fill();
            break;
        case 3:
            brush.moveTo(0, 0);
            brush.lineTo(10, 10);
            break;
        default:
            brush.moveTo(5, 0);
            brush.lineTo(5, 10);
    }
    brush.stroke();
    return canvas?.getContext("2d")?.createPattern(tile, "repeat") || color;
}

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
    const showPercent = value => percent.format(value / 100).replace(/\s?%/u, "\u00a0%");
    const statusCanvas = document.getElementById("chart-status");
    const directionCanvas = document.getElementById("chart-direction");

    render("chart-status", {
        type: "doughnut",
        data: {
            labels: statuses.map(row => row.label),
            datasets: [{
                data: statuses.map(row => row.count),
                backgroundColor: statuses.map((row, index) => statusFill(statusCanvas, row.color, index)),
                borderColor: "#ffffff", borderWidth: 2,
            }],
        },
        options: { plugins: { legend: { display: false } } },
    }, ({ index }) => statuses[index].url);

    render("chart-direction", {
        type: "bar",
        data: {
            labels: directions.map(row => row.label),
            datasets: statuses.map((status, index) => ({
                label: status.label,
                data: directions.map(row => row.counts[status.key]),
                backgroundColor: statusFill(directionCanvas, status.color, index),
                borderColor: "#ffffff", borderWidth: 1, borderSkipped: false,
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
