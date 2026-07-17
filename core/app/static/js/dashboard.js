import { initCharts, updateCharts } from './charts.js';

// Состояние приложения
const state = {
    selectedDatacenter: null,
    selectedServer: null,
    selectedContainer: null,
    historyMinutes: 30,
    containersData: [],
    hostsData: [],
};

// DOM элементы
const elements = {
    summary: document.getElementById('summary'),
    alerts: document.getElementById('alerts'),
    tree: document.getElementById('infrastructure-tree'),
    chartTitle: document.getElementById('chart-title'),
    containersTitle: document.getElementById('containers-title'),
    containersBody: document.getElementById('containers-body'),
    events: document.getElementById('events'),
};

// ===== ЗАГРУЗКА ДАННЫХ =====

async function fetchData(url) {
    try {
        const res = await fetch(url);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return await res.json();
    } catch (e) {
        console.error(`Ошибка загрузки ${url}:`, e);
        return null;
    }
}

async function loadAllData() {
    const [containers, hosts, alerts, events] = await Promise.all([
        fetchData('/api/containers'),
        fetchData('/api/hosts'),
        fetchData('/api/alerts'),
        fetchData('/api/events?limit=40'),
    ]);

    state.containersData = containers || [];
    state.hostsData = hosts || [];

    renderSummary(containers);
    renderAlerts(alerts);
    renderTree(containers, hosts);
    renderEvents(events);

    if (state.selectedServer) {
        updateContainersTable(state.selectedDatacenter, state.selectedServer);
    }
}

// ===== РЕНДЕРИНГ =====

function renderSummary(containers) {
    if (!containers) return;
    const total = containers.length;
    const alive = containers.filter(c => c.is_alive).length;
    const dead = total - alive;
    const dcs = [...new Set(containers.map(c => c.datacenter))];

    let html = `
        <div class="card blue"><div class="value">${total}</div><div class="label">Всего контейнеров</div></div>
        <div class="card green"><div class="value">${alive}</div><div class="label">Живых</div></div>
        <div class="card red"><div class="value">${dead}</div><div class="label">Мёртвых</div></div>
        <div class="card purple"><div class="value">${dcs.length}</div><div class="label">ЦОДов</div></div>
    `;
    dcs.forEach(dc => {
        const count = containers.filter(c => c.datacenter === dc).length;
        html += `<div class="card blue"><div class="value">${count}</div><div class="label">${dc.toUpperCase()}</div></div>`;
    });
    elements.summary.innerHTML = html;
}

function renderAlerts(alerts) {
    if (!alerts || alerts.length === 0) {
        elements.alerts.innerHTML = '<div class="empty">✅ Проблем не обнаружено</div>';
        return;
    }
    elements.alerts.innerHTML = alerts.map(a => `
        <div class="alert-item ${a.level}">
            <span>
                <span class="alert-meta">[${a.datacenter}/${a.server}]</span>
                ${a.message}
                ${a.value !== undefined ? `(${a.value}%)` : ''}
            </span>
            <span class="alert-time">${a.timestamp?.substring(0, 19) || ''}</span>
        </div>
    `).join('');
}

function renderTree(containers, hosts) {
    if (!containers || containers.length === 0) {
        elements.tree.innerHTML = '<div class="empty">Нет данных о контейнерах</div>';
        return;
    }

    const dcMap = {};
    containers.forEach(c => {
        if (!dcMap[c.datacenter]) dcMap[c.datacenter] = {};
        if (!dcMap[c.datacenter][c.server]) dcMap[c.datacenter][c.server] = [];
        dcMap[c.datacenter][c.server].push(c);
    });

    const hostMap = {};
    (hosts || []).forEach(h => {
        hostMap[`${h.datacenter}:${h.server}`] = h;
    });

    let html = '';
    for (const [dc, servers] of Object.entries(dcMap)) {
        const dcTotal = Object.values(servers).reduce((sum, arr) => sum + arr.length, 0);
        html += `<div class="datacenter-group">`;
        html += `<div class="datacenter-title">🏢 ${dc.toUpperCase()} <span class="badge">${dcTotal} контейнеров</span></div>`;

        for (const [server, containersList] of Object.entries(servers)) {
            const hostKey = `${dc}:${server}`;
            const host = hostMap[hostKey] || {};
            const aliveCount = containersList.filter(c => c.is_alive).length;
            const totalCount = containersList.length;
            const someDead = aliveCount > 0 && aliveCount < totalCount;

            let dotClass = 'green';
            if (someDead) dotClass = 'amber';
            else if (aliveCount === 0) dotClass = 'red';

            const isActive = state.selectedServer === server && state.selectedDatacenter === dc;

            html += `
                <div class="server-item ${isActive ? 'active' : ''}" 
                     data-dc="${dc}" data-server="${server}"
                     onclick="window.selectServer('${dc}', '${server}')">
                    <span class="server-name">🖥️ ${server}</span>
                    <span class="server-metrics">
                        <span>💻 ${host.cpu_percent || 0}%</span>
                        <span>🧠 ${host.memory_percent || 0}%</span>
                        <span>💾 ${host.disk_percent || 0}%</span>
                    </span>
                    <span class="server-status">
                        <span class="dot ${dotClass}"></span>
                        ${aliveCount}/${totalCount}
                    </span>
                </div>
            `;

            if (isActive) {
                html += `<div class="container-list">`;
                containersList.forEach(c => {
                    const isContainerActive = state.selectedContainer === c.name;
                    html += `
                        <div class="container-item ${isContainerActive ? 'active' : ''}"
                             onclick="event.stopPropagation(); window.selectContainer('${dc}', '${server}', '${c.name}')">
                            <span>
                                <span class="status-dot" style="background:${c.is_alive ? '#3ecf6a' : '#ff5c5c'}"></span>
                                ${c.name}
                            </span>
                            <span style="font-size:11px;color:#6b7280;">${c.is_alive ? '▲' : '▼'}</span>
                        </div>
                    `;
                });
                html += `</div>`;
            }
        }
        html += `</div>`;
    }

    elements.tree.innerHTML = html;

    if (state.selectedServer) {
        updateContainersTable(state.selectedDatacenter, state.selectedServer);
        if (!state.selectedContainer) {
            loadHostCharts(state.selectedDatacenter, state.selectedServer);
        }
    }
}

function updateContainersTable(dc, server) {
    const containers = state.containersData.filter(c => c.datacenter === dc && c.server === server);
    const tbody = elements.containersBody;
    elements.containersTitle.textContent = `Контейнеры — ${server} (${dc.toUpperCase()})`;

    if (containers.length === 0) {
        tbody.innerHTML = '<tr><td colspan="6" class="empty">Нет контейнеров на этом сервере</td></tr>';
        return;
    }

    tbody.innerHTML = containers.map(c => {
        const cpuColor = c.cpu_percent > 90 ? '#ff5c5c' : c.cpu_percent > 70 ? '#f0c674' : '#3ecf6a';
        const ramColor = c.memory_percent > 90 ? '#ff5c5c' : c.memory_percent > 70 ? '#f0c674' : '#3ecf6a';
        const isSelected = state.selectedContainer === c.name;
        const cpuText = c.is_alive ? `${c.cpu_percent ?? 0}%` : '—';
        const ramText = c.is_alive ? `${c.memory_percent ?? 0}%` : '—';
        const rxText = c.is_alive ? (c.network_rx_mb?.toFixed(1) ?? '—') : '—';
        const txText = c.is_alive ? (c.network_tx_mb?.toFixed(1) ?? '—') : '—';

        return `
            <tr class="${isSelected ? 'selected' : ''}" onclick="window.selectContainer('${dc}', '${server}', '${c.name}')">
                <td>${c.name}</td>
                <td style="color:${c.is_alive ? cpuColor : '#6b7280'}">${cpuText}</td>
                <td style="color:${c.is_alive ? ramColor : '#6b7280'}">${ramText}</td>
                <td>${rxText}</td>
                <td>${txText}</td>
                <td class="${c.is_alive ? 'status-up' : 'status-down'}">${c.is_alive ? '▲' : '▼'}</td>
            </tr>
        `;
    }).join('');
}

function renderEvents(events) {
    if (!events || events.length === 0) {
        elements.events.innerHTML = '<div class="empty">Событий пока нет</div>';
        return;
    }
    elements.events.innerHTML = events.map(e => `
        <div class="alert-item ${e.type}">
            <span>
                <span class="alert-meta">[${e.datacenter}/${e.server}]</span>
                <b>${e.container}</b>: ${e.type}
                ${e.exit_code !== null ? `(exit ${e.exit_code})` : ''}
            </span>
            <span class="alert-time">${e.timestamp?.substring(0, 19) || ''}</span>
        </div>
    `).join('');
}

// ===== ВЫБОР ЭЛЕМЕНТОВ =====

window.selectServer = function(dc, server) {
    state.selectedDatacenter = dc;
    state.selectedServer = server;
    state.selectedContainer = null;

    renderTree(state.containersData, state.hostsData);
    loadHostCharts(dc, server);
    updateContainersTable(dc, server);
};

window.selectContainer = function(dc, server, name) {
    state.selectedDatacenter = dc;
    state.selectedServer = server;
    state.selectedContainer = name;

    renderTree(state.containersData, state.hostsData);
    updateContainersTable(dc, server);
    loadContainerCharts(dc, server, name);
};

// ===== ЗАГРУЗКА ГРАФИКОВ =====

function setHistoryMinutes(minutes) {
    state.historyMinutes = minutes;
    document.querySelectorAll('.time-btn').forEach(b => b.classList.remove('active'));
    document.querySelector(`.time-btn[data-minutes="${minutes}"]`)?.classList.add('active');

    if (state.selectedContainer) {
        loadContainerCharts(state.selectedDatacenter, state.selectedServer, state.selectedContainer);
    } else if (state.selectedServer) {
        loadHostCharts(state.selectedDatacenter, state.selectedServer);
    }
}

document.querySelectorAll('.time-btn').forEach(btn => {
    btn.addEventListener('click', () => {
        setHistoryMinutes(parseInt(btn.dataset.minutes));
    });
});

async function loadContainerCharts(dc, server, name) {
    const minutes = state.historyMinutes;
    const title = `Графики — ${name} (${dc}/${server}, за ${minutes} мин)`;
    elements.chartTitle.textContent = title;

    const data = await fetchData(`/api/metrics/${dc}/${server}/${name}?minutes=${minutes}`);
    if (!data) return;

    updateCharts('container', data, {
        title: title,
        cpuLabel: 'CPU %',
        ramLabel: 'RAM %',
        netLabel: 'Сеть MB',
    });

    document.querySelector('.chart-wrapper canvas#diskChart').parentElement.style.display = 'none';
}

async function loadHostCharts(dc, server) {
    const minutes = state.historyMinutes;
    const title = `Графики хоста — ${server} (${dc}, за ${minutes} мин)`;
    elements.chartTitle.textContent = title;

    const data = await fetchData(`/api/host-metrics/${dc}/${server}?minutes=${minutes}`);
    if (!data) return;

    updateCharts('host', data, {
        title: title,
        cpuLabel: 'CPU %',
        ramLabel: 'Память %',
        netLabel: 'Сеть MB',
        diskLabel: 'Диск %',
    });

    document.querySelector('.chart-wrapper canvas#diskChart').parentElement.style.display = 'block';
}

// ===== ПЕРИОДИЧЕСКОЕ ОБНОВЛЕНИЕ =====

async function refreshAll() {
    await loadAllData();
}

// ===== ИНИЦИАЛИЗАЦИЯ =====

initCharts('cpuChart', 'ramChart', 'netChart', 'diskChart');
loadAllData();
setInterval(refreshAll, 5000);