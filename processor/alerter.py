from dataclasses import dataclass
from typing import List, Callable, Dict, Optional
from enum import Enum
import logging

from parser import ContainerMetrics

class AlertLevel(Enum):
    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


#структура алертов
@dataclass
class Alert:
    container_id: str
    container_name: str
    level: AlertLevel
    message: str
    metric_name: str
    metric_value: float
    threshold_value: float
    timestamp: str


#правило алертинга
class AlertRule:
    def __init__(
        self,
        name: str,
        condition: Callable[[ContainerMetrics], bool],
        message_template: str,
        level: AlertLevel = AlertLevel.WARNING,
        metric_name: str = ""
    ):
        self.name = name
        self.condition = condition
        self.message_template = message_template
        self.level = level
        self.metric_name = metric_name
    
    #проверяет условие и возвращает алерт
    def check(self, metrics: ContainerMetrics) -> Optional[Alert]:
        if self.condition(metrics):
            return Alert(
                container_id=metrics.container_id,
                container_name=metrics.container_name,
                level=self.level,
                message=self.message_template.format(
                    name=metrics.container_name,
                    server=metrics.server,
                    datacenter=metrics.datacenter
                ),
                metric_name=self.metric_name,
                metric_value=getattr(metrics, self.metric_name, 0),
                threshold_value=0,  #можно расширить
                timestamp=metrics.timestamp.isoformat()
            )
        return None


#движок алертинга
class AlertEngine:
    def __init__(self):
        self.rules: List[AlertRule] = []
        self.logger = logging.getLogger(__name__)
    
    #добавление правила
    def add_rule(self, rule: AlertRule):
        self.rules.append(rule)
    
    #проверка всех правил для метрик
    def check_metrics(self, metrics: ContainerMetrics) -> List[Alert]:
        alerts = []
        for rule in self.rules:
            alert = rule.check(metrics)
            if alert:
                alerts.append(alert)
                self.logger.warning(f"Alert triggered: {alert.message}")  
        return alerts
    
    #проверка всех метрик
    def check_all(self, metrics_list: List[ContainerMetrics]) -> List[Alert]:
        all_alerts = []
        for metrics in metrics_list:
            all_alerts.extend(self.check_metrics(metrics))
        return all_alerts


#создание стандартных правил алертинга
def create_default_rules() -> List[AlertRule]:
    return [
        AlertRule(
            name="high_cpu",
            condition=lambda m: m.cpu_percent > 90,
            message_template="Высокая нагрузка CPU на {name} ({server}/{datacenter})",
            level=AlertLevel.CRITICAL,
            metric_name="cpu_percent"
        ),
        AlertRule(
            name="high_memory",
            condition=lambda m: m.memory_percent > 85,
            message_template="Высокое использование памяти на {name} ({server}/{datacenter})",
            level=AlertLevel.WARNING,
            metric_name="memory_percent"
        ),
        AlertRule(
            name="container_down",
            condition=lambda m: not m.is_alive,
            message_template="Контейнер {name} недоступен ({server}/{datacenter})",
            level=AlertLevel.CRITICAL,
            metric_name="is_alive"
        ),
        AlertRule(
            name="high_network_rx",
            condition=lambda m: m.network_rx_mb > 100,
            message_template="Высокий входящий трафик на {name} ({server}/{datacenter})",
            level=AlertLevel.WARNING,
            metric_name="network_rx_mb"
        )
    ]