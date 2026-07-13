import os
import sys
import time
from pathlib import Path

from parser import MetricsParser
from alerter import AlertEngine, create_default_rules
from db_preparator import DatabasePreparator

PROJECT_ROOT = Path(__file__).parent.parent
DATA_DIR = PROJECT_ROOT / "data"        
DB_DIR = PROJECT_ROOT / "db"           
DB_PATH = DB_DIR / "monitoring.db"      

def get_latest_file():
    files = sorted(DATA_DIR.glob("metrics_*.json"), reverse=True)
    return files[0] if files else None

def main():
    DB_DIR.mkdir(exist_ok=True)
    DATA_DIR.mkdir(exist_ok=True)
    
    print("Оркестратор запущен")
    print(f"JSON файлы: {DATA_DIR}")
    print(f"База данных: {DB_PATH}")
    
    parser = MetricsParser()
    alert_engine = AlertEngine()
    for rule in create_default_rules():
        alert_engine.add_rule(rule)
    db = DatabasePreparator(str(DB_PATH))
    
    last_file = None
    
    while True:
        latest_file = get_latest_file()
        
        if latest_file and str(latest_file) != last_file:
            last_file = str(latest_file)
            
            try:
                metrics_list = parser.parse_file(str(latest_file))
                alerts = alert_engine.check_all(metrics_list)
                db.save_metrics(metrics_list)
                db.save_alerts(alerts)
                
                print(f"Обработано: {len(metrics_list)} контейнеров, {len(alerts)} алертов → {latest_file.name}")
                
            except Exception as e:
                print(f"Ошибка: {e}")
        
        time.sleep(10)

if __name__ == "__main__":
    main()