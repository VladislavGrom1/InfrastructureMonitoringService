import os
import sys
import sqlite3
from datetime import datetime

from parser import MetricsParser
from alerter import AlertEngine, create_default_rules
from processor.db_preparator import DatabasePreparator

#добавление текущей директории в путь (для импорта модулей)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


#вывод заголовка секции
def print_section(title: str):
    print(f"\n{'='*80}")
    print(f"  {title}")
    print(f"{'='*80}\n")


def main():
    #определение пути к test.json в директории модуля
    module_dir = os.path.dirname(os.path.abspath(__file__))
    test_file = os.path.join(module_dir, "test.json")
    test_db = os.path.join(module_dir, "test_monitoring.db")
    
    print_section("ТЕСТ МОДУЛЕЙ СИСТЕМЫ МОНИТОРИНГА")
    print(f"Время запуска: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"Файл данных: {test_file}")
    print(f"База данных: {test_db}")
    
    #проверка наличия файла
    if not os.path.exists(test_file):
        print(f"\n✗ Ошибка: файл {test_file} не найден!")
        print("  Положите test.json в директорию с этим модулем")
        return
    
    #удаление старой тестовой БД
    if os.path.exists(test_db):
        os.remove(test_db)
    
    try:
        #1. ПАРСИНГ
        print_section("1. ПАРСИНГ ДАННЫХ (parser.py)")
        parser = MetricsParser()
        metrics_list = parser.parse_file(test_file)
        
        print(f"✓ Извлечено контейнеров: {len(metrics_list)}\n")
        for m in metrics_list:
            status_icon = "🟢" if m.is_alive else "🔴"
            print(f"  {status_icon} {m.container_name}")
            print(f"     DC: {m.datacenter} | Server: {m.server} | Service: {m.service}")
            print(f"     CPU: {m.cpu_percent:.1f}% | Memory: {m.memory_usage_mb:.1f}MB ({m.memory_percent:.1f}%)")
            print(f"     Network: RX {m.network_rx_mb:.2f}MB / TX {m.network_tx_mb:.2f}MB")
            if not m.is_alive and m.exit_code is not None:
                print(f"     ⚠ Exit code: {m.exit_code}")
            print()
        
        #2. АЛЕРТИНГ
        print_section("2. СИСТЕМА АЛЕРТИНГА (alerter.py)")
        alert_engine = AlertEngine()
        for rule in create_default_rules():
            alert_engine.add_rule(rule)
        
        print(f"✓ Загружено правил: {len(alert_engine.rules)}")
        alerts = alert_engine.check_all(metrics_list)
        
        print(f"✓ Сгенерировано алертов: {len(alerts)}\n")
        if alerts:
            for alert in alerts:
                level_icon = "🚨" if alert.level.value == "CRITICAL" else "⚠️"
                print(f"  {level_icon} [{alert.level.value}] {alert.message}")
                print(f"     Метрика: {alert.metric_name} = {alert.metric_value}\n")
        else:
            print("  (алертов нет)\n")
        
        #3. БАЗА ДАННЫХ
        print_section("3. РАБОТА С БАЗОЙ ДАННЫХ (db_preparator.py)")
        db = DatabasePreparator(test_db)
        
        db.save_metrics(metrics_list)
        print("✓ Метрики сохранены в БД")
        
        db.save_alerts(alerts)
        print("✓ Алерты сохранены в БД")
        
        #проверка содержимого БД
        conn = sqlite3.connect(test_db)
        cursor = conn.cursor()
        
        print("\nСодержимое БД:")
        
        cursor.execute("SELECT COUNT(*) FROM containers")
        print(f"  • containers: {cursor.fetchone()[0]} записей")
        
        cursor.execute("SELECT COUNT(*) FROM metrics")
        print(f"  • metrics: {cursor.fetchone()[0]} записей")
        
        cursor.execute("SELECT COUNT(*) FROM alerts")
        print(f"  • alerts: {cursor.fetchone()[0]} записей")
        
        #пример последних метрик
        print("\nПоследние метрики в БД:")
        cursor.execute("""
            SELECT m.timestamp, c.name, m.cpu_percent, m.memory_percent, m.status
            FROM metrics m
            JOIN containers c ON m.container_id = c.id
            ORDER BY m.timestamp DESC
            LIMIT 5
        """)
        for row in cursor.fetchall():
            print(f"  • [{row[0][:19]}] {row[1]}: CPU={row[2]:.1f}%, Mem={row[3]:.1f}%, Status={row[4]}")
        
        conn.close()
        
        #ИТОГ
        print_section("ИТОГ")
        print("✓ Все модули работают корректно!")
        print(f"✓ Обработано: {len(metrics_list)} контейнеров")
        print(f"✓ Сгенерировано: {len(alerts)} алертов")
        print(f"✓ БД сохранена: {test_db}")
        
    except Exception as e:
        print(f"\n✗ Ошибка: {e}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    main()