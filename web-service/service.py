"""
Веб-сервис мониторинга — работает с БД проекта (db/monitoring.db)
Дашборд с графиками и алертами.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from flask import Flask, request, jsonify, render_template
from processor.db_preparator import DatabasePreparator

DB_PATH = str(Path(__file__).parent.parent / "db" / "monitoring.db")

app = Flask(__name__)
db = DatabasePreparator(DB_PATH)

@app.route("/api/containers", methods=["GET"])
def api_containers():
    return jsonify(db.get_current_containers())

@app.route("/api/metrics/<container_name>", methods=["GET"])
def api_metrics_history(container_name):
    minutes = int(request.args.get("minutes", 30))
    return jsonify(db.get_metrics_history(container_name, minutes))

@app.route("/api/summary", methods=["GET"])
def api_summary():
    return jsonify(db.get_summary())

@app.route("/api/alerts", methods=["GET"])
def api_alerts():
    limit = int(request.args.get("limit", 50))
    return jsonify(db.get_alerts(limit))

@app.route("/api/traffic", methods=["GET"])
def api_traffic():
    minutes = int(request.args.get("minutes", 60))
    return jsonify(db.get_traffic_summary(minutes))

@app.route("/", methods=["GET"])
def dashboard():
    return render_template("index.html")

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)