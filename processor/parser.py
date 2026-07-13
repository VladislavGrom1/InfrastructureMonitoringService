import json
from dataclasses import dataclass
from typing import List, Dict, Optional
from datetime import datetime

@dataclass
class ContainerMetrics:
    #структурированные метрики контейнера
    container_id: str
    container_name: str
    datacenter: str
    server: str
    service: str
    timestamp: datetime
    
    #статус
    status: str
    is_alive: bool
    
    #ресурсы
    cpu_percent: float
    memory_usage_mb: float
    memory_limit_mb: float
    memory_percent: float
    
    #сеть
    network_rx_mb: float
    network_tx_mb: float
    network_rx_packets: int
    network_tx_packets: int
    
    # Дополнительно
    exit_code: Optional[int] = None
    error_message: Optional[str] = None


#парсер метрик из json
class MetricsParser:
    #читает json и возвращает список метрик
    def parse_file(self, filepath: str) -> List[ContainerMetrics]:
        with open(filepath, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return self.parse_data(data)
    
    #обработка словаря данных
    def parse_data(self, data: dict) -> List[ContainerMetrics]:
        metrics_list = []
        for container in data.get('containers', []):
            metrics = self._extract_container_metrics(container)
            metrics_list.append(metrics)
        return metrics_list
    
    #извлечение метрики из одного контейнера
    def _extract_container_metrics(self, container: dict) -> ContainerMetrics:
        metrics_data = container.get('metrics') or {}
        
        #ресурсы
        cpu_percent = metrics_data.get('cpu_percent', 0.0)
        memory = metrics_data.get('memory', {})
        memory_usage = memory.get('usage_mb', 0.0)
        memory_limit = memory.get('limit_mb', 0.0)
        memory_percent = memory.get('percent', 0.0)
        
        #сеть, агрегация по всем интерфейсам
        network = metrics_data.get('network', {})
        total_rx = sum(iface.get('rx_mb', 0) for iface in network.values())
        total_tx = sum(iface.get('tx_mb', 0) for iface in network.values())
        total_rx_packets = sum(iface.get('rx_packets', 0) for iface in network.values())
        total_tx_packets = sum(iface.get('tx_packets', 0) for iface in network.values())
        
        return ContainerMetrics(
            container_id=container['id'],
            container_name=container['name'],
            datacenter=container['datacenter'],
            server=container['server'],
            service=container['service'],
            timestamp=datetime.fromisoformat(container['timestamp']),
            
            status=container['status'],
            is_alive=container.get('is_alive', True),
            
            cpu_percent=cpu_percent,
            memory_usage_mb=memory_usage,
            memory_limit_mb=memory_limit,
            memory_percent=memory_percent,
            
            network_rx_mb=total_rx,
            network_tx_mb=total_tx,
            network_rx_packets=total_rx_packets,
            network_tx_packets=total_tx_packets,
            
            exit_code=container.get('exit_code'),
            error_message=container.get('error')
        )