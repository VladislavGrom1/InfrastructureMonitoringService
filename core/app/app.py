"""
Минимальное ядро системы мониторинга.

По-прежнему ничего не парсит и не считает алерты — но теперь метрики
сохраняются в SQLite вместо файла на каждое сообщение. Это уже
нормальное хранилище: не растёт бесконтрольно тысячами файлов
и позволяет делать выборки (последнее состояние, история).
"""

from collections import deque
from datetime import datetime

from flask import Flask, request, jsonify, render_template

import db

db.init_db()

app = Flask(
    __name__,
    static_folder='static',
    static_url_path='/static',
    template_folder='static'
)

recent = deque(maxlen=20)


@app.route("/ingest", methods=["POST"])
def ingest():
    payload = request.get_json(force=True, silent=True)
    if not payload:
        return jsonify({"error": "empty or invalid json"}), 400

    try:
        saved = db.save_snapshot(payload)
        db.maybe_cleanup()
    except Exception as e:
        return jsonify({"error": f"db error: {e}"}), 500

    summary = {
        "received_at": datetime.utcnow().isoformat(),
        "agent": payload.get("agent"),
        "datacenter": payload.get("datacenter"),
        "server": payload.get("server"),
        "containers_saved": saved,
    }
    recent.append(summary)
    print(f"[ingest] {summary}")

    return jsonify({"status": "ok", **summary})


@app.route("/events", methods=["POST"])
def events():
    """Сюда прилетают события жизненного цикла контейнеров — не по таймеру,
    а в момент, когда они произошли (start/die/oom/kill/restart/health_status)."""
    payload = request.get_json(force=True, silent=True)
    if not payload or 'event' not in payload:
        return jsonify({"error": "empty or invalid event payload"}), 400

    try:
        db.save_event(payload)
    except Exception as e:
        return jsonify({"error": f"db error: {e}"}), 500

    ev = payload['event']
    print(f"[event] {ev.get('type')} -> {ev.get('container')} ({payload.get('datacenter')}/{payload.get('server')})")

    return jsonify({"status": "ok"})


@app.route("/api/events", methods=["GET"])
def api_events():
    limit = int(request.args.get("limit", 50))
    return jsonify(db.get_recent_events(limit))


@app.route("/", methods=["GET"])
def dashboard():
    return render_template("dashboard.html")


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "alive"})


@app.route("/debug/last", methods=["GET"])
def debug_last():
    """Быстрая проверка без похода в БД: что вообще дошло до ядра."""
    return jsonify(list(recent))


@app.route("/api/containers", methods=["GET"])
def api_containers():
    """Последнее известное состояние каждого контейнера — уже из БД."""
    return jsonify(db.get_latest_containers())


@app.route("/api/alerts", methods=["GET"])
def api_alerts():
    return jsonify(db.get_active_alerts())


@app.route("/api/metrics/<datacenter>/<server>/<name>", methods=["GET"])
def api_metrics_history(datacenter, server, name):
    minutes = int(request.args.get("minutes", 30))
    return jsonify(db.get_history(datacenter, server, name, minutes))


@app.route("/api/hosts", methods=["GET"])
def api_hosts():
    """Последнее известное состояние каждого сервера (CPU/память/диск хоста) —
    отдельно от api/containers, т.к. это метрики самой машины, а не контейнеров."""
    return jsonify(db.get_latest_hosts())


@app.route("/api/host-metrics/<datacenter>/<server>", methods=["GET"])
def api_host_metrics_history(datacenter, server):
    minutes = int(request.args.get("minutes", 30))
    return jsonify(db.get_host_history(datacenter, server, minutes))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)