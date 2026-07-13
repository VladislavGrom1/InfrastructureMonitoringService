import docker
import json
import os
import time
import subprocess
from datetime import datetime
from pathlib import Path

class MonitoringAgent:
    def __init__(self):
        self.docker = docker.from_env()
        self.data_dir = Path('/app/data')
        self.data_dir.mkdir(exist_ok=True)
        self.interval = int(os.getenv('INTERVAL', 10))
        
        self.service_ports = {
            80: 'HTTP',
            443: 'HTTPS',
            5432: 'PostgreSQL',
            6379: 'Redis',
            8000: 'HTTP-Alt',
            8080: 'HTTP-Alt',
            22: 'SSH'
        }
    
    def calculate_cpu(self, stats):
        """Расчёт CPU в процентах"""
        try:
            cpu_delta = stats['cpu_stats']['cpu_usage']['total_usage'] - \
                        stats['precpu_stats']['cpu_usage']['total_usage']
            system_delta = stats['cpu_stats']['system_cpu_usage'] - \
                           stats['precpu_stats']['system_cpu_usage']
            
            if system_delta > 0 and cpu_delta > 0:
                cores = stats['cpu_stats'].get('online_cpus', 1)
                return round((cpu_delta / system_delta) * cores * 100, 1)
        except:
            pass
        return 0.0
    
    def calculate_memory(self, stats):
        """Расчёт памяти"""
        try:
            usage = stats['memory_stats']['usage']
            limit = stats['memory_stats']['limit']
            if limit > 0:
                return {
                    'usage_mb': round(usage / 1024 / 1024, 1),
                    'limit_mb': round(limit / 1024 / 1024, 1),
                    'percent': round((usage / limit) * 100, 1)
                }
        except:
            pass
        return {'usage_mb': 0, 'limit_mb': 0, 'percent': 0}
    
    def get_network_stats(self, stats):
        """Сетевая статистика контейнера"""
        networks = {}
        for name, data in stats.get('networks', {}).items():
            networks[name] = {
                'rx_mb': round(data['rx_bytes'] / 1024 / 1024, 2),
                'tx_mb': round(data['tx_bytes'] / 1024 / 1024, 2),
                'rx_packets': data['rx_packets'],
                'tx_packets': data['tx_packets']
            }
        return networks
    
    def get_all_containers(self):
        """Получить все контейнеры ЦОД (живые + мёртвые)"""
        containers = []
        
        for c in self.docker.containers.list(all=True):
            
            if c.name in ['traffic-generator', 'monitoring-agent']:
                continue
            
            if 'datacenter' not in c.labels:
                continue
            
            info = {
                'id': c.short_id,
                'name': c.name,
                'image': c.image.tags[0] if c.image.tags else 'unknown',
                'status': c.status,
                'is_alive': c.status == 'running',
                'is_dead': c.status != 'running',
                
                'datacenter': c.labels.get('datacenter', 'unknown'),
                'server': c.labels.get('server', 'unknown'),
                'service': c.labels.get('service', 'unknown'),
                'description': c.labels.get('description', ''),
  
                'created': c.attrs['Created'][:19] if c.attrs.get('Created') else '',
                'started_at': c.attrs['State'].get('StartedAt', '')[:19] if c.attrs['State'].get('StartedAt') else '',
                
                'timestamp': datetime.utcnow().isoformat()
            }
            
            if not info['is_alive']:
                info['exit_code'] = c.attrs['State'].get('ExitCode', -1)
                info['finished_at'] = c.attrs['State'].get('FinishedAt', '')[:19] if c.attrs['State'].get('FinishedAt') else ''
                info['error'] = c.attrs['State'].get('Error', '')
            
            networks = c.attrs['NetworkSettings'].get('Networks', {})
            info['networks'] = {}
            for net_name, net_config in networks.items():
                info['networks'][net_name] = {
                    'ip': net_config.get('IPAddress', ''),
                    'gateway': net_config.get('Gateway', ''),
                    'mac': net_config.get('MacAddress', '')
                }
            
            info['ports'] = []
            ports_data = c.attrs['NetworkSettings'].get('Ports', {})
            if ports_data:
                for container_port, host_bindings in ports_data.items():
                    if host_bindings:
                        for binding in host_bindings:
                            info['ports'].append({
                                'container': container_port,
                                'host': binding.get('HostPort', '')
                            })
            
            if info['is_alive']:
                try:
                    stats = c.stats(stream=False)
                    
                    info['metrics'] = {
                        'cpu_percent': self.calculate_cpu(stats),
                        'memory': self.calculate_memory(stats),
                        'network': self.get_network_stats(stats),
                        'pids': stats.get('pids_stats', {}).get('current', 0)
                    }
                    
                    network = info['metrics']['network']
                    info['network_rx_mb'] = sum(iface.get('rx_mb', 0) for iface in network.values())
                    info['network_tx_mb'] = sum(iface.get('tx_mb', 0) for iface in network.values())
                    info['network_rx_packets'] = sum(iface.get('rx_packets', 0) for iface in network.values())
                    info['network_tx_packets'] = sum(iface.get('tx_packets', 0) for iface in network.values())
                except Exception as e:
                    info['metrics'] = {'error': str(e)}
            else:
                info['metrics'] = None
            
            containers.append(info)
        
        return containers
    
    def get_traffic(self):
        """Сетевые соединения через tcpdump"""
        
        ip_map = {}
        for c in self.docker.containers.list():
            for net_name, net_config in c.attrs['NetworkSettings']['Networks'].items():
                ip = net_config.get('IPAddress', '')
                if ip:
                    ip_map[ip] = {
                        'name': c.name,
                        'dc': c.labels.get('datacenter', ''),
                        'server': c.labels.get('server', ''),
                        'service': c.labels.get('service', '')
                    }
        
        connections = []
        
        try:
            result = subprocess.run(
                ['timeout', '5', 'tcpdump', '-i', 'any', '-n', '-q', '-c', '100'],
                capture_output=True, text=True, timeout=10
            )
            
            for line in result.stdout.split('\n'):
                if 'IP' not in line:
                    continue
                
                parts = line.split()
                if len(parts) < 5:
                    continue
                
                try:
                    src = parts[2].rstrip(':')
                    dst = parts[4].rstrip(':')
                    
                    src_parts = src.rsplit('.', 1)
                    dst_parts = dst.rsplit('.', 1)
                    
                    src_ip = src_parts[0]
                    dst_ip = dst_parts[0]
                    
                    if not (src_ip.startswith('10.0.') and dst_ip.startswith('10.0.')):
                        continue
                    
                    src_info = ip_map.get(src_ip, {'name': src_ip, 'dc': '', 'server': '', 'service': ''})
                    dst_info = ip_map.get(dst_ip, {'name': dst_ip, 'dc': '', 'server': '', 'service': ''})
                    
                    connections.append({
                        'from': {
                            'container': src_info['name'],
                            'ip': src_ip,
                            'dc': src_info['dc'],
                            'server': src_info['server']
                        },
                        'to': {
                            'container': dst_info['name'],
                            'ip': dst_ip,
                            'dc': dst_info['dc'],
                            'server': dst_info['server']
                        },
                        'cross_dc': src_info['dc'] != dst_info['dc'],
                        'cross_server': src_info['server'] != dst_info['server'],
                        'state': 'CAPTURED',
                        'timestamp': datetime.utcnow().isoformat()
                    })
                except:
                    pass
        except Exception as e:
            pass
        
        # Убираем дубликаты
        seen = set()
        unique = []
        for c in connections:
            key = f"{c['from']['ip']}-{c['to']['ip']}"
            if key not in seen:
                seen.add(key)
                unique.append(c)
        
        return unique
    
    def generate_summary(self, containers):
        """Сводка по ЦОДам и серверам"""
        summary = {
            'total': len(containers),
            'alive': 0,
            'dead': 0,
            'dead_containers': [],
            'by_datacenter': {},
            'by_server': {},
            'by_service': {}
        }
        
        for c in containers:
            if c['is_alive']:
                summary['alive'] += 1
            else:
                summary['dead'] += 1
                summary['dead_containers'].append({
                    'name': c['name'],
                    'dc': c['datacenter'],
                    'server': c['server'],
                    'exit_code': c.get('exit_code', -1)
                })
            
            dc = c['datacenter']
            server = c['server']
            service = c['service']
            
            if dc not in summary['by_datacenter']:
                summary['by_datacenter'][dc] = {'total': 0, 'alive': 0, 'dead': 0}
            summary['by_datacenter'][dc]['total'] += 1
            if c['is_alive']:
                summary['by_datacenter'][dc]['alive'] += 1
            else:
                summary['by_datacenter'][dc]['dead'] += 1
            
            if server not in summary['by_server']:
                summary['by_server'][server] = {'total': 0, 'alive': 0, 'dead': 0}
            summary['by_server'][server]['total'] += 1
            if c['is_alive']:
                summary['by_server'][server]['alive'] += 1
            else:
                summary['by_server'][server]['dead'] += 1
            
            if service not in summary['by_service']:
                summary['by_service'][service] = 0
            summary['by_service'][service] += 1
        
        return summary
    
    def collect(self):
        """Полный сбор всех данных"""
        containers = self.get_all_containers()
        traffic = self.get_traffic()
        summary = self.generate_summary(containers)
        
        data = {
            'timestamp': datetime.utcnow().isoformat(),
            'agent': os.getenv('AGENT_NAME', 'main-agent'),
            'summary': summary,
            'containers': containers,
            'traffic': traffic
        }
        
        return data
    
    def save(self, data):
        """Сохранить в JSON-файл"""
        filename = self.data_dir / f"metrics_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.json"
        with open(filename, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        return filename
    
    def display(self, data):
        """Вывести сводку в консоль"""
        s = data['summary']
        print(f"\n{'='*60}")
        print(f"{data['timestamp']}")
        print(f"Всего: {s['total']} | Живые: {s['alive']} | Мёртвые: {s['dead']}")
        
        if s['dead_containers']:
            print(f"Мёртвые контейнеры:")
            for d in s['dead_containers']:
                print(f"   • {d['name']} ({d['dc']}/{d['server']}) — exit code {d['exit_code']}")
        
        print(f"\nЦОДы:")
        for dc, stats in s['by_datacenter'].items():
            print(f"   {dc.upper()}: {stats['total']} всего, {stats['alive']} живых, {stats['dead']} мёртвых")
        
        print(f"\nСервера:")
        for srv, stats in s['by_server'].items():
            print(f"   {srv}: {stats['total']} всего, {stats['alive']} живых")
        
        print(f"\nКонтейнеры:")
        for c in data['containers']:
            icon = "" if c['is_alive'] else ""
            ip = list(c['networks'].values())[0]['ip'] if c['networks'] else 'no-ip'
            
            if c['is_alive'] and c['metrics']:
                m = c['metrics']
                print(f"   {icon} {c['name']:25} | {c['datacenter']:6}/{c['server']:8} | "
                      f"CPU: {m['cpu_percent']:5.1f}% | RAM: {m['memory']['percent']:5.1f}% | {ip}")
            else:
                print(f"   {icon} {c['name']:25} | {c['datacenter']:6}/{c['server']:8} | "
                      f"Мёртрв (exit: {c.get('exit_code', '?')}) | {ip}")
        
        print(f"\n Трафик ({len(data['traffic'])} соединений):")
        for t in data['traffic'][:10]:
            cross = "Между ЦОД" if t['cross_dc'] else "Между серверами" if t['cross_server'] else "Внутри сервера"
            print(f"   {t['from']['container']} → {t['to']['container']} "
                  f"({t['from']['service_type']}→{t['to']['service_type']}) [{cross}]")
    
    def run(self):
        """Основной цикл"""
        print("Агент запущен")
        print(f"Интервал: {self.interval}с")
        print(f"Данные: {self.data_dir}/")
        
        while True:
            try:
                data = self.collect()
                filename = self.save(data)
                self.display(data)
                print(f"Сохранено: {filename}")
            except Exception as e:
                print(f"Ошибка: {e}")
            
            time.sleep(self.interval)

if __name__ == '__main__':
    agent = MonitoringAgent()
    agent.run()