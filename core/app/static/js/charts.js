let cpuChart = null;
let ramChart = null;
let netChart = null;
let diskChart = null;
let currentChartType = 'container'; // 'container' | 'host'

export function initCharts(cpuId, ramId, netId, diskId) {
    const commonOptions = {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        scales: {
            y: { beginAtZero: true, ticks: { color: '#8b8f9a' }, grid: { color: '#262b38' } },
            x: { ticks: { color: '#8b8f9a', maxTicksLimit: 8, maxRotation: 45 }, grid: { color: '#1f2430' } }
        },
        plugins: { legend: { labels: { color: '#cfd3dc' } } }
    };

    cpuChart = new Chart(document.getElementById(cpuId), {
        type: 'line',
        data: { labels: [], datasets: [{ label: 'CPU %', data: [], borderColor: '#5b8cff', backgroundColor: '#5b8cff33', tension: 0.3, pointRadius: 0 }] },
        options: commonOptions
    });

    ramChart = new Chart(document.getElementById(ramId), {
        type: 'line',
        data: { labels: [], datasets: [{ label: 'RAM %', data: [], borderColor: '#3ecf6a', backgroundColor: '#3ecf6a33', tension: 0.3, pointRadius: 0 }] },
        options: commonOptions
    });

    netChart = new Chart(document.getElementById(netId), {
        type: 'line',
        data: {
            labels: [],
            datasets: [
                { label: 'RX MB', data: [], borderColor: '#ffb877', backgroundColor: '#ffb87733', tension: 0.3, pointRadius: 0 },
                { label: 'TX MB', data: [], borderColor: '#ff8484', backgroundColor: '#ff848433', tension: 0.3, pointRadius: 0 }
            ]
        },
        options: commonOptions
    });

    diskChart = new Chart(document.getElementById(diskId), {
        type: 'line',
        data: { labels: [], datasets: [{ label: 'Диск %', data: [], borderColor: '#b57aff', backgroundColor: '#b57aff33', tension: 0.3, pointRadius: 0 }] },
        options: commonOptions
    });

    // По умолчанию скрываем disk chart
    document.getElementById(diskId).parentElement.style.display = 'none';
}

export function updateCharts(type, data, meta) {
    currentChartType = type;

    const labels = data.map(d => d.timestamp?.substring(11, 19) || '');

    // Обновляем CPU
    cpuChart.data.labels = labels;
    cpuChart.data.datasets[0].data = data.map(d => d.cpu_percent || 0);
    cpuChart.update();

    // Обновляем RAM
    ramChart.data.labels = labels;
    if (type === 'host') {
        ramChart.data.datasets[0].label = meta.ramLabel || 'Память %';
        ramChart.data.datasets[0].data = data.map(d => d.memory_percent || 0);
    } else {
        ramChart.data.datasets[0].label = meta.ramLabel || 'RAM %';
        ramChart.data.datasets[0].data = data.map(d => d.memory_percent || 0);
    }
    ramChart.update();

    // Обновляем Сеть
    const rxValues = data.map(d => d.network_rx_mb || 0);
    const txValues = data.map(d => d.network_tx_mb || 0);
    const maxVal = Math.max(...rxValues, ...txValues, 1);
    netChart.options.scales.y.max = Math.ceil(maxVal * 1.5) || 5;
    netChart.data.labels = labels;
    netChart.data.datasets[0].data = rxValues;
    netChart.data.datasets[1].data = txValues;
    netChart.update();

    // Обновляем Диск (только для хоста)
    if (type === 'host') {
        diskChart.data.labels = labels;
        diskChart.data.datasets[0].data = data.map(d => d.disk_percent || 0);
        diskChart.update();
        document.getElementById('diskChart').parentElement.style.display = 'block';
    } else {
        document.getElementById('diskChart').parentElement.style.display = 'none';
    }
}

export function setChartType(type) {
    currentChartType = type;
}