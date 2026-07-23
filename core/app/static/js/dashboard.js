import {
    initOverviewCharts, updateStatusDonut, updateDcLoadChart,
    renderDetailCharts, clearDetailCharts,
} from './charts.js';

const DISK_WARNING = 75;
const DISK_CRITICAL = 90;

const state = {
    selectedDatacenter: null,
    selectedServer: null,
    selectedContainer: null,
    historyMinutes: 30,
    containersData: [],
    hostsData: [],
};

const el = {
    kpiStrip: document.getElementById('kpi-strip'),
    alerts: document.getElementById('alerts'),
    alertsCount: document.getElementById('alerts-count'),
    tree: document.getElementById('infrastructure-tree'),
    events: document.getElementById('events'),
    detailTitle: document.getElementById('detail-title'),
    detailBreadcrumb: document.getElementById('detail-breadcrumb'),
    detailTags: document.getElementById('detail-tags'),
    detailBody: document.getElementById('detail-body'),
    liveIndicator: document.getElementById('live-indicator'),
    liveText: document.getElementById('live-text'),
    lastUpdate: document.getElementById('last-update'),
    statusLegend: document.getElementById('status-legend'),
    donutTotal: document.getElementById('donut-total'),
    topCpuList: document.getElementById('top-cpu-list'),
    topMemList: document.getElementById('top-mem-list'),
    diskGauges: document.getElementById('disk-gauges'),
    sourcesList: document.getElementById('sources-list'),
};

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[c]));

const fmtTime = (ts) => (ts || '').substring(0, 19).replace('T', ' ');

// ===== ЗАГРУЗКА ДАННЫХ =====

async function fetchData(url) {
    const res = await fetch(url);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
}

async function loadAllData() {
    try {
        const [containers, hosts, alerts, events] = await Promise.all([
            fetchData('/api/containers'),
            fetchData('/api/hosts'),
            fetchData('/api/alerts'),
            fetchData('/api/events?limit=40'),
        ]);

        state.containersData = containers || [];
        state.hostsData = hosts || [];

        setLive(true);
        renderKpiStrip(containers, hosts, alerts);
        renderStatusDonut(containers);
        renderDcLoadChart(hosts);
        renderTopConsumers(containers, hosts);
        renderDiskGauges(hosts);
        renderSources(containers);
        renderAlerts(alerts);
        renderTree(containers, hosts);
        renderEvents(events);

        if (state.selectedContainer) {
            loadContainerCharts(state.selectedDatacenter, state.selectedServer, state.selectedContainer, true);
        } else if (state.selectedServer) {
            loadHostCharts(state.selectedDatacenter, state.selectedServer, true);
        }
    } catch (e) {
        console.error('Не удалось обновить данные:', e);
        setLive(false);
    }
}

function setLive(ok) {
    el.liveIndicator.classList.toggle('offline', !ok);
    el.liveText.textContent = ok ? 'live' : 'нет связи';
    if (ok) {
        const now = new Date();
        el.lastUpdate.textContent = `обновлено в ${now.toLocaleTimeString('ru-RU')}`;
    }
}

// ===== KPI-СТРОКА =====

function renderKpiStrip(containers, hosts, alerts) {
    containers = containers || [];
    hosts = hosts || [];
    alerts = alerts || [];

    const alive = containers.filter(c => c.is_alive && !c.stale).length;
    const dead = containers.filter(c => !c.is_alive && !c.stale).length;
    const stale = containers.filter(c => c.stale).length;
    const dcCount = new Set(containers.map(c => c.datacenter)).size;
    const serversOnline = hosts.filter(h => !h.stale).length;
    const critical = alerts.filter(a => a.level === 'CRITICAL').length;
    const warning = alerts.filter(a => a.level === 'WARNING').length;

    const cards = [
        { value: containers.length, label: 'Юнитов', tone: 'accent' },
        { value: alive, label: 'Живых', tone: 'success' },
        { value: dead, label: 'Мёртвых', tone: dead > 0 ? 'critical' : '' },
        { value: stale, label: 'Нет данных', tone: stale > 0 ? 'stale' : '' },
        { value: `${serversOnline}<span class="kpi-value-sub">/${hosts.length}</span>`, label: 'Серверов онлайн', tone: serversOnline < hosts.length ? 'warning' : 'success' },
        { value: dcCount, label: 'ЦОД', tone: '' },
        { value: critical, label: 'Критических алертов', tone: critical > 0 ? 'critical' : '' },
        { value: warning, label: 'Предупреждений', tone: warning > 0 ? 'warning' : '' },
    ];

    el.kpiStrip.innerHTML = cards.map(c => `
        <div class="kpi ${c.tone ? `tone-${c.tone}` : ''}">
            <div class="kpi-value">${c.value}</div>
            <div class="kpi-label">${c.label}</div>
        </div>
    `).join('');
}

// ===== ОБЗОРНЫЕ ДАШБОРДЫ ФЛОТА =====

function renderStatusDonut(containers) {
    containers = containers || [];
    const counts = {
        alive: containers.filter(c => c.is_alive && !c.stale).length,
        dead: containers.filter(c => !c.is_alive && !c.stale).length,
        stale: containers.filter(c => c.stale).length,
    };
    updateStatusDonut(counts);
    el.donutTotal.textContent = containers.length;
    el.statusLegend.innerHTML = `
        <span><span class="swatch" style="background:#35d07f"></span>Живые ${counts.alive}</span>
        <span><span class="swatch" style="background:#f2555c"></span>Мёртвые ${counts.dead}</span>
        <span><span class="swatch" style="background:#6b7386"></span>Нет данных ${counts.stale}</span>
    `;
}

function renderDcLoadChart(hosts) {
    const byDc = {};
    (hosts || []).filter(h => !h.stale).forEach(h => {
        (byDc[h.datacenter] ??= []).push(h);
    });
    const rows = Object.entries(byDc).map(([dc, list]) => ({
        dc,
        cpu: Math.round(list.reduce((s, h) => s + (h.cpu_percent || 0), 0) / list.length),
        mem: Math.round(list.reduce((s, h) => s + (h.memory_percent || 0), 0) / list.length),
    })).sort((a, b) => a.dc.localeCompare(b.dc));
    updateDcLoadChart(rows);
}

function renderRankList(target, items, unit, emptyText = 'Нет данных') {
    if (!items.length) {
        target.innerHTML = `<div class="empty-state">${esc(emptyText)}</div>`;
        return;
    }
    target.innerHTML = items.map((it, i) => `
        <div class="rank-row">
            <span class="rank-index">${i + 1}</span>
            <span class="rank-name-row">
                <span class="rank-name">${esc(it.name)}</span>
                <span class="rank-bar-track"><span class="rank-bar-fill" style="width:${Math.min(it.value, 100)}%"></span></span>
                <span class="rank-meta">${esc(it.meta)}</span>
            </span>
            <span class="rank-value">${it.value}${unit}</span>
        </div>
    `).join('');
}

function renderTopConsumers(containers, hosts) {
    const live = (containers || []).filter(c => c.is_alive && !c.stale);

    const byCpu = [...live].sort((a, b) => (b.cpu_percent || 0) - (a.cpu_percent || 0)).slice(0, 5)
        .map(c => ({ name: c.name, meta: `${c.datacenter}/${c.server}`, value: c.cpu_percent || 0 }));
    renderRankList(el.topCpuList, byCpu, '%', 'Нет живых юнитов');

    // Память — по серверам, не по юнитам: у процесса ОС (WORKLOAD_SOURCE=process)
    // своего cgroup-лимита нет, поэтому memory_percent юнита либо отсутствует,
    // либо всегда 0 (см. workload_sources.py/ProcessWorkloadSource) — надёжная
    // цифра по памяти есть только у сервера в целом.
    const liveHosts = (hosts || []).filter(h => !h.stale);
    const byMem = [...liveHosts].sort((a, b) => (b.memory_percent || 0) - (a.memory_percent || 0)).slice(0, 5)
        .map(h => ({ name: h.server, meta: h.datacenter, value: h.memory_percent || 0 }));
    renderRankList(el.topMemList, byMem, '%', 'Нет данных с серверов');
}

function renderDiskGauges(hosts) {
    const rows = (hosts || []).filter(h => !h.stale).sort((a, b) => (b.disk_percent || 0) - (a.disk_percent || 0));
    if (!rows.length) {
        el.diskGauges.innerHTML = '<div class="empty-state">Нет доступных серверов</div>';
        return;
    }
    el.diskGauges.innerHTML = rows.map(h => {
        const pct = h.disk_percent || 0;
        const tone = pct >= DISK_CRITICAL ? 'tone-critical' : pct >= DISK_WARNING ? 'tone-warning' : '';
        return `
            <div class="gauge-row">
                <div class="gauge-row-head">
                    <span class="gauge-name">${esc(h.server)} <span class="dc-tag">${esc(h.datacenter)}</span></span>
                    <span class="gauge-value">${h.disk_used_gb ?? '?'} / ${h.disk_total_gb ?? '?'} ГБ · ${pct}%</span>
                </div>
                <div class="gauge-track"><div class="gauge-fill ${tone}" style="width:${Math.min(pct, 100)}%"></div></div>
            </div>
        `;
    }).join('');
}

function renderSources(containers) {
    const counts = {};
    (containers || []).forEach(c => {
        const src = c.metrics_source || 'неизвестно';
        counts[src] = (counts[src] || 0) + 1;
    });
    const total = containers.length || 1;
    const rows = Object.entries(counts).sort((a, b) => b[1] - a[1])
        .map(([name, count]) => ({ name, value: Math.round((count / total) * 100), count }));

    if (!rows.length) {
        el.sourcesList.innerHTML = '<div class="empty-state">Нет данных</div>';
        return;
    }
    el.sourcesList.innerHTML = rows.map((r, i) => `
        <div class="rank-row">
            <span class="rank-index">${i + 1}</span>
            <span class="rank-name-row">
                <span class="rank-name">${esc(r.name)}</span>
                <span class="rank-bar-track"><span class="rank-bar-fill" style="width:${r.value}%;background:#32d2c4"></span></span>
                <span class="rank-meta">${r.count} юнит(ов)</span>
            </span>
            <span class="rank-value">${r.value}%</span>
        </div>
    `).join('');
}

// ===== АЛЕРТЫ =====

function renderAlerts(alerts) {
    alerts = alerts || [];
    el.alertsCount.textContent = alerts.length;

    if (alerts.length === 0) {
        el.alerts.innerHTML = '<div class="empty-state ok">Проблем не обнаружено</div>';
        return;
    }
    el.alerts.innerHTML = alerts.map(a => `
        <div class="alert-row ${a.level}">
            <span class="bar"></span>
            <span class="alert-body">
                <span class="scope-tag">${esc(a.datacenter)}/${esc(a.server)}</span>
                <span>${esc(a.message)}</span>
                ${a.value !== undefined ? `<span class="alert-value">${a.value}%</span>` : ''}
            </span>
            <span class="row-time">${fmtTime(a.timestamp)}</span>
        </div>
    `).join('');
}

// ===== ДЕРЕВО ИНФРАСТРУКТУРЫ =====

function renderTree(containers, hosts) {
    if (!containers || containers.length === 0) {
        el.tree.innerHTML = '<div class="empty-state">Нет данных о юнитах</div>';
        return;
    }

    const dcMap = {};
    containers.forEach(c => {
        (dcMap[c.datacenter] ??= {});
        (dcMap[c.datacenter][c.server] ??= []).push(c);
    });

    const hostMap = {};
    (hosts || []).forEach(h => { hostMap[`${h.datacenter}:${h.server}`] = h; });

    let html = '';
    for (const [dc, servers] of Object.entries(dcMap)) {
        const dcTotal = Object.values(servers).reduce((sum, arr) => sum + arr.length, 0);
        html += `<div class="dc-group">`;
        html += `<div class="dc-header"><span class="dc-name">${esc(dc)}</span><span class="badge">${dcTotal} юнитов</span></div>`;

        for (const [server, list] of Object.entries(servers)) {
            const host = hostMap[`${dc}:${server}`] || {};
            const isActive = state.selectedServer === server && state.selectedDatacenter === dc;

            let dotClass = 'success';
            let readouts;
            if (host.stale) {
                dotClass = 'stale';
                readouts = `<span class="server-note">Сервер не отвечает — данные не обновляются</span>`;
            } else {
                const aliveCount = list.filter(c => c.is_alive).length;
                const totalCount = list.length;
                if (aliveCount === 0) dotClass = 'critical';
                else if (aliveCount < totalCount) dotClass = 'warning';

                const cpuClass = (host.cpu_percent || 0) > 90 ? 'readout-critical' : (host.cpu_percent || 0) > 70 ? 'readout-warning' : '';
                const memClass = (host.memory_percent || 0) > 90 ? 'readout-critical' : (host.memory_percent || 0) > 70 ? 'readout-warning' : '';
                const diskClass = (host.disk_percent || 0) > 90 ? 'readout-critical' : (host.disk_percent || 0) > 75 ? 'readout-warning' : '';

                readouts = `
                    <span class="server-readouts">
                        <span class="${cpuClass}">CPU <b>${host.cpu_percent ?? 0}%</b></span>
                        <span class="${memClass}">RAM <b>${host.memory_percent ?? 0}%</b></span>
                        <span class="${diskClass}">Диск <b>${host.disk_percent ?? 0}%</b></span>
                    </span>`;
            }

            html += `
                <div class="server-item ${isActive ? 'active' : ''} ${host.stale ? 'server-stale' : ''}"
                     onclick="window.selectServer('${esc(dc)}', '${esc(server)}')">
                    <div class="server-summary">
                        <div class="server-top-row">
                            <span class="server-name-group">
                                <span class="status-dot ${dotClass}"></span>
                                <span class="server-name">${esc(server)}</span>
                            </span>
                            <span class="server-count">${host.stale ? 'н/д' : `${list.filter(c => c.is_alive).length}/${list.length}`}</span>
                        </div>
                        ${readouts}
                    </div>
                </div>
            `;

            if (isActive) {
                if (!host.stale) {
                    html += `<div class="container-list">`;
                    list.forEach(c => {
                        const isCActive = state.selectedContainer === c.name;
                        let dot = c.stale ? 'stale' : (c.is_alive ? 'success' : 'critical');
                        html += `
                            <div class="container-item ${isCActive ? 'active' : ''} ${c.stale ? 'container-stale' : ''}"
                                 onclick="event.stopPropagation(); window.selectContainer('${esc(dc)}', '${esc(server)}', '${esc(c.name)}')">
                                <span class="container-name-group">
                                    <span class="status-dot ${dot}"></span>
                                    <span class="container-name">${esc(c.name)}</span>
                                </span>
                                <span class="container-tag">${esc(shortImage(c.image))}</span>
                            </div>
                        `;
                    });
                    html += `</div>`;
                } else {
                    html += `<div class="container-list"><div class="server-note">Сервер недоступен, данные юнитов не обновляются</div></div>`;
                }
            }
        }
        html += `</div>`;
    }

    el.tree.innerHTML = html;
}

function shortImage(image) {
    if (!image || image === 'unknown') return '—';
    return image.length > 22 ? image.slice(0, 21) + '…' : image;
}

// ===== СОБЫТИЯ =====

function renderEvents(events) {
    if (!events || events.length === 0) {
        el.events.innerHTML = '<div class="empty-state">Событий пока нет</div>';
        return;
    }
    el.events.innerHTML = events.map(e => `
        <div class="event-row ${esc(e.type)}">
            <span class="bar"></span>
            <span class="event-body">
                <span class="scope-tag">${esc(e.datacenter)}/${esc(e.server)}</span>
                <span class="event-container">${esc(e.container)}</span>
                <span class="event-type">${esc(e.type)}</span>
                ${e.exit_code !== null && e.exit_code !== undefined ? `<span class="alert-value">exit ${e.exit_code}</span>` : ''}
            </span>
            <span class="row-time">${fmtTime(e.timestamp)}</span>
        </div>
    `).join('');
}

// ===== ВЫБОР ЭЛЕМЕНТОВ =====

window.selectServer = function (dc, server) {
    state.selectedDatacenter = dc;
    state.selectedServer = server;
    state.selectedContainer = null;

    renderTree(state.containersData, state.hostsData);

    const host = state.hostsData.find(h => h.datacenter === dc && h.server === server);
    if (host?.stale) {
        showStalePlaceholder(`Сервер ${server} недоступен`, 'Нет свежих данных — агент или сеть недоступны');
    } else {
        loadHostCharts(dc, server);
    }
};

window.selectContainer = function (dc, server, name) {
    state.selectedDatacenter = dc;
    state.selectedServer = server;
    state.selectedContainer = name;

    renderTree(state.containersData, state.hostsData);

    const c = state.containersData.find(x => x.datacenter === dc && x.server === server && x.name === name);
    if (c?.stale) {
        showStalePlaceholder(`Нет свежих данных для ${name}`, 'Юнит не отправлял метрики дольше порога актуальности');
    } else {
        loadContainerCharts(dc, server, name);
    }
};

function showStalePlaceholder(big, small) {
    clearDetailCharts();
    el.detailTitle.textContent = big;
    el.detailBreadcrumb.textContent = '';
    el.detailTags.innerHTML = '';
    el.detailBody.innerHTML = `<div class="detail-placeholder"><div class="big">${esc(big)}</div><div class="small">${esc(small)}</div></div>`;
}

// ===== ГРАФИКИ ВЫБРАННОГО ОБЪЕКТА =====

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
    btn.addEventListener('click', () => setHistoryMinutes(parseInt(btn.dataset.minutes, 10)));
});

async function loadContainerCharts(dc, server, name, silent = false) {
    const minutes = state.historyMinutes;
    let data;
    try {
        data = await fetchData(`/api/metrics/${dc}/${server}/${name}?minutes=${minutes}`);
    } catch (e) {
        if (!silent) showStalePlaceholder(`Не удалось загрузить ${name}`, 'Ошибка запроса к API');
        return;
    }
    if (!data || data.length === 0) {
        if (!silent) showStalePlaceholder(`Нет истории для ${name}`, `За последние ${minutes} мин данных не поступало`);
        return;
    }

    const c = state.containersData.find(x => x.datacenter === dc && x.server === server && x.name === name);

    el.detailTitle.textContent = name;
    el.detailBreadcrumb.innerHTML = `${esc(dc)} <span class="sep">/</span> ${esc(server)} <span class="sep">/</span> юнит`;
    el.detailTags.innerHTML = [
        c?.image && c.image !== 'unknown' ? `<span class="detail-tag">образ: ${esc(c.image)}</span>` : null,
        c?.metrics_source ? `<span class="detail-tag">источник: ${esc(c.metrics_source)}</span>` : null,
        c?.memory_usage_mb !== undefined ? `<span class="detail-tag">память: ${c.memory_usage_mb} МБ</span>` : null,
        !c?.is_alive && c?.exit_code !== undefined && c?.exit_code !== null ? `<span class="detail-tag">exit ${c.exit_code}</span>` : null,
    ].filter(Boolean).join('');

    renderDetailCharts(el.detailBody, 'container', data);
}

async function loadHostCharts(dc, server, silent = false) {
    const minutes = state.historyMinutes;
    let data;
    try {
        data = await fetchData(`/api/host-metrics/${dc}/${server}?minutes=${minutes}`);
    } catch (e) {
        if (!silent) showStalePlaceholder(`Не удалось загрузить ${server}`, 'Ошибка запроса к API');
        return;
    }
    if (!data || data.length === 0) {
        if (!silent) showStalePlaceholder(`Нет истории для ${server}`, `За последние ${minutes} мин данных не поступало`);
        return;
    }

    const h = state.hostsData.find(x => x.datacenter === dc && x.server === server);

    el.detailTitle.textContent = server;
    el.detailBreadcrumb.innerHTML = `${esc(dc)} <span class="sep">/</span> сервер`;
    el.detailTags.innerHTML = [
        h ? `<span class="detail-tag">память: ${h.memory_used_mb ?? '?'} / ${h.memory_total_mb ?? '?'} МБ</span>` : null,
        h ? `<span class="detail-tag">диск: ${h.disk_used_gb ?? '?'} / ${h.disk_total_gb ?? '?'} ГБ</span>` : null,
    ].filter(Boolean).join('');

    renderDetailCharts(el.detailBody, 'host', data);
}

// ===== ИНИЦИАЛИЗАЦИЯ =====

initOverviewCharts();
loadAllData();
setInterval(loadAllData, 5000);
