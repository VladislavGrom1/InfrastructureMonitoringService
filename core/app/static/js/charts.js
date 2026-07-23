
const AXIS_COLOR = '#8a92a8';
const GRID_COLOR = '#1c2231';
const TEXT_COLOR = '#e7e9f2';

const FONT = { family: "'IBM Plex Mono', monospace", size: 10 };

const lineOptionsBase = {
    responsive: true,
    maintainAspectRatio: false,
    animation: false,
    interaction: { mode: 'index', intersect: false },
    scales: {
        y: {
            beginAtZero: true,
            ticks: { color: AXIS_COLOR, font: FONT },
            grid: { color: GRID_COLOR },
        },
        x: {
            ticks: { color: AXIS_COLOR, font: FONT, maxTicksLimit: 6, maxRotation: 0 },
            grid: { display: false },
        },
    },
    plugins: {
        legend: {
            display: false,
        },
        tooltip: {
            backgroundColor: '#161a26',
            borderColor: '#2e3548',
            borderWidth: 1,
            titleColor: TEXT_COLOR,
            bodyColor: '#c7cbdb',
            titleFont: FONT,
            bodyFont: FONT,
            padding: 8,
        },
    },
};

function lineDataset(label, color) {
    return {
        label,
        data: [],
        borderColor: color,
        backgroundColor: color + '26',
        tension: 0.3,
        pointRadius: 0,
        borderWidth: 1.75,
        fill: true,
    };
}

// ===== СВОДНЫЕ ГРАФИКИ ФЛОТА (новые дашборды) =====

let statusDonut = null;
let dcLoadChart = null;

export function initOverviewCharts() {
    statusDonut = new Chart(document.getElementById('statusDonut'), {
        type: 'doughnut',
        data: {
            labels: ['Живые', 'Мёртвые', 'Нет данных'],
            datasets: [{
                data: [0, 0, 0],
                backgroundColor: ['#35d07f', '#f2555c', '#6b7386'],
                borderColor: '#141924',
                borderWidth: 3,
                hoverOffset: 4,
            }],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            animation: false,
            cutout: '72%',
            plugins: { legend: { display: false }, tooltip: lineOptionsBase.plugins.tooltip },
        },
    });

    dcLoadChart = new Chart(document.getElementById('dcLoadChart'), {
        type: 'bar',
        data: {
            labels: [],
            datasets: [
                { label: 'CPU %, ср.', data: [], backgroundColor: '#5b7fff', borderRadius: 4, maxBarThickness: 22 },
                { label: 'Память %, ср.', data: [], backgroundColor: '#32d2c4', borderRadius: 4, maxBarThickness: 22 },
            ],
        },
        options: {
            ...lineOptionsBase,
            scales: {
                y: { beginAtZero: true, max: 100, ticks: { color: AXIS_COLOR, font: FONT }, grid: { color: GRID_COLOR } },
                x: { ticks: { color: TEXT_COLOR, font: { ...FONT, size: 11 } }, grid: { display: false } },
            },
            plugins: {
                legend: { display: true, position: 'bottom', labels: { color: AXIS_COLOR, font: FONT, boxWidth: 8, boxHeight: 8, padding: 12 } },
                tooltip: lineOptionsBase.plugins.tooltip,
            },
        },
    });
}

export function updateStatusDonut(counts) {
    if (!statusDonut) return;
    statusDonut.data.datasets[0].data = [counts.alive, counts.dead, counts.stale];
    statusDonut.update();
}

export function updateDcLoadChart(rows) {
    if (!dcLoadChart) return;
    dcLoadChart.data.labels = rows.map(r => r.dc.toUpperCase());
    dcLoadChart.data.datasets[0].data = rows.map(r => r.cpu);
    dcLoadChart.data.datasets[1].data = rows.map(r => r.mem);
    dcLoadChart.update();
}

// ===== ДЕТАЛЬНЫЕ ГРАФИКИ ВЫБРАННОГО СЕРВЕРА / КОНТЕЙНЕРА =====

let detailCharts = {};

const FIELD_STYLE = {
    cpu:  { title: 'CPU',    color: '#5b7fff', suffix: '%' },
    mem:  { title: 'Память', color: '#32d2c4', suffix: '%' },
    disk: { title: 'Диск',   color: '#a78bfa', suffix: '%' },
    net:  { title: 'Сеть',   color: null, suffix: 'MB' },
};

/**
 * Подписи оси X. Пока диапазон укладывается в одни сутки — просто ЧЧ:ММ:СС,
 * этого достаточно и не занимает место. Как только в выборке (например,
 * "за всё время") появляются точки из разных дней — одного времени суток
 * недостаточно: 09:00 вчера и 09:00 сегодня выглядели бы как одна и та же
 * подпись. В этом случае переключаемся на "ММ-ДД ЧЧ:ММ".
 */
function formatTimeLabels(rows) {
    if (rows.length === 0) return [];
    const firstDate = (rows[0].timestamp || '').substring(0, 10);
    const lastDate = (rows[rows.length - 1].timestamp || '').substring(0, 10);
    const spansMultipleDays = firstDate !== lastDate;

    return rows.map(r => {
        const ts = r.timestamp || '';
        return spansMultipleDays ? ts.substring(5, 16).replace('T', ' ') : ts.substring(11, 19);
    });
}

/**
 * Перестраивает содержимое #detail-body: создаёт карточки графиков
 * под конкретный набор полей (у хоста их 4, у контейнера — 3, т.к.
 * диска на уровне контейнера нет) и рисует историю.
 */
export function renderDetailCharts(container, kind, rows) {
    Object.values(detailCharts).forEach(c => c.destroy());
    detailCharts = {};

    const labels = formatTimeLabels(rows);
    const fields = kind === 'host' ? ['cpu', 'mem', 'net', 'disk'] : ['cpu', 'mem', 'net'];

    container.innerHTML = `<div class="charts-row">${fields.map(f => `
        <div class="chart-card">
            <div class="chart-card-head">
                <span class="chart-card-title">${FIELD_STYLE[f].title}</span>
                <span class="chart-card-value" id="cv-${f}">—</span>
            </div>
            <div class="chart-canvas-wrap"><canvas id="cc-${f}"></canvas></div>
        </div>
    `).join('')}</div>`;

    fields.forEach(f => {
        if (f === 'net') {
            const rx = rows.map(r => r.network_rx_mb || 0);
            const tx = rows.map(r => r.network_tx_mb || 0);
            const chart = new Chart(document.getElementById('cc-net'), {
                type: 'line',
                data: {
                    labels,
                    datasets: [
                        { ...lineDataset('RX', '#ffb877'), data: rx, fill: false },
                        { ...lineDataset('TX', '#ff8484'), data: tx, fill: false },
                    ],
                },
                options: {
                    ...lineOptionsBase,
                    plugins: {
                        ...lineOptionsBase.plugins,
                        legend: { display: true, position: 'bottom', labels: { color: AXIS_COLOR, font: FONT, boxWidth: 8, boxHeight: 8, padding: 10 } },
                    },
                },
            });
            detailCharts.net = chart;
            const lastRx = rx.at(-1) ?? 0, lastTx = tx.at(-1) ?? 0;
            document.getElementById('cv-net').textContent = `${lastRx.toFixed(1)} / ${lastTx.toFixed(1)} MB`;
            return;
        }

        const key = f === 'cpu' ? 'cpu_percent' : f === 'mem' ? 'memory_percent' : 'disk_percent';
        const values = rows.map(r => r[key] || 0);
        const style = FIELD_STYLE[f];
        const chart = new Chart(document.getElementById(`cc-${f}`), {
            type: 'line',
            data: {
                labels,
                datasets: [{
                    ...lineDataset(style.title, style.color),
                    data: values
                }]
            },
            options: {
                ...lineOptionsBase,
                scales: { ...lineOptionsBase.scales, y: { ...lineOptionsBase.scales.y, max: 100 } },
            },
        });
        detailCharts[f] = chart;
        const last = values.at(-1);
        document.getElementById(`cv-${f}`).textContent = last !== undefined ? `${last}${style.suffix}` : '—';
    });
}

export function clearDetailCharts() {
    Object.values(detailCharts).forEach(c => c.destroy());
    detailCharts = {};
}