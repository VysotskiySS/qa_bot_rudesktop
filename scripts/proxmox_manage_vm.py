# scripts/proxmox_manage_vm.py

import asyncio
import aiohttp
import os
import re
import ssl
from collections import defaultdict
from typing import Optional, Dict, Any, List, Set, Tuple
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import wraps
from enum import Enum
from dotenv import load_dotenv

# Загружаем переменные из .env файла
load_dotenv()

# Получаем переменные
API_USER = os.getenv('API_USER')
API_TOKEN_ID = os.getenv('API_TOKEN_ID')
API_TOKEN_SECRET = os.getenv('API_TOKEN_SECRET')

from bot_utils import extract_ip, logger
from config import (
    PROXMOX_HOST, PROXMOX_PORT, NODE_NAME, SNAPSHOT_NAME, DONT_SHOW_POOLS
)
from bot_utils import get_cached_vms, update_vm_cache

# Константы для таймаутов и повторных попыток
REQUEST_TIMEOUT = 30
MAX_RETRIES = 3
RETRY_DELAY = 1.0
RETRY_BACKOFF = 2.0

# Константы для операций с ВМ
CLONE_TIMEOUT = 600  # 10 минут
START_STOP_TIMEOUT = 180  # 3 минуты
SNAPSHOT_TIMEOUT = 300  # 5 минут
ROLLBACK_TIMEOUT = 300  # 5 минут
IP_CHECK_TIMEOUT = 300  # 5 минут
STATUS_CHECK_INTERVAL = 5  # секунд


class VMStatus(str, Enum):
    RUNNING = "running"
    STOPPED = "stopped"
    PAUSED = "paused"
    UNKNOWN = "unknown"


@dataclass
class VMInfo:
    vmid: int
    name: str
    node: str
    status: VMStatus
    pool: str
    selected: bool = False
    ip_addresses: Optional[List[str]] = None


@dataclass
class StorageInfo:
    name: str
    free_bytes: int
    total_bytes: int
    node: str

    @property
    def free_gb(self) -> float:
        return self.free_bytes / (1024 ** 3)

    @property
    def total_gb(self) -> float:
        return self.total_bytes / (1024 ** 3)


def with_retry(
        max_retries: int = MAX_RETRIES,
        delay: float = RETRY_DELAY,
        backoff: float = RETRY_BACKOFF,
        exceptions: tuple = (aiohttp.ClientError, asyncio.TimeoutError)
):
    """Декоратор для повторных попыток вызовов API"""

    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            last_exception = None
            current_delay = delay

            for attempt in range(max_retries + 1):
                try:
                    return await func(*args, **kwargs)
                except exceptions as e:
                    last_exception = e
                    if attempt == max_retries:
                        logger.warning(
                            f"Все попытки ({max_retries}) для {func.__name__} завершились ошибкой: {e}"
                        )
                        break

                    logger.info(
                        f"Повторная попытка {attempt + 1}/{max_retries} для {func.__name__}: {e}"
                    )
                    await asyncio.sleep(current_delay)
                    current_delay *= backoff

            raise last_exception if last_exception else Exception("Unknown error in with_retry")

        return wrapper

    return decorator


class AsyncProxmoxClient:
    """Асинхронный клиент для работы с Proxmox API"""

    def __init__(self):
        self.base_url = f"https://{PROXMOX_HOST}:{PROXMOX_PORT}/api2/json"
        self.auth_header = {
            "Authorization": f"PVEAPIToken={API_USER}!{API_TOKEN_ID}={API_TOKEN_SECRET}"
        }
        self._session: Optional[aiohttp.ClientSession] = None
        self._ssl_context = ssl.create_default_context()
        # Для разработки - отключаем проверку SSL (как в оригинале)
        # В production нужно использовать правильные сертификаты
        self._ssl_context.check_hostname = False
        self._ssl_context.verify_mode = ssl.CERT_NONE

    async def __aenter__(self):
        connector = aiohttp.TCPConnector(ssl=self._ssl_context)
        self._session = aiohttp.ClientSession(
            connector=connector,
            headers=self.auth_header,
            timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)
        )
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self._session and not self._session.closed:
            await self._session.close()

    @property
    def session(self) -> aiohttp.ClientSession:
        if not self._session or self._session.closed:
            raise RuntimeError("Сессия не инициализирована. Используйте async with")
        return self._session

    @with_retry()
    async def call_api(
            self,
            method: str,
            endpoint: str,
            data: Optional[Dict] = None,
            params: Optional[Dict] = None
    ) -> Optional[Dict[str, Any]]:
        """Базовый асинхронный вызов API Proxmox"""
        url = f"{self.base_url}{endpoint}"

        try:
            async with self.session.request(
                    method=method,
                    url=url,
                    json=data,
                    params=params,
                    ssl=False  # Отключено для совместимости с оригинальным кодом
            ) as response:
                response.raise_for_status()
                return await response.json()
        except aiohttp.ClientResponseError as e:
            logger.error(f"Ошибка API {method} {endpoint}: {e.status} - {e.message}")
            return None
        except asyncio.TimeoutError:
            logger.error(f"Таймаут при вызове API {method} {endpoint}")
            return None
        except Exception as e:
            logger.error(f"Неожиданная ошибка при вызове API {method} {endpoint}: {e}")
            return None


class ProxmoxManager:
    """Менеджер для управления операциями с Proxmox"""

    def __init__(self):
        self.client = AsyncProxmoxClient()

    async def stop_vm(self, vm_id: int, node: str = NODE_NAME) -> bool:
        """Асинхронная остановка ВМ"""
        endpoint = f"/nodes/{node}/qemu/{vm_id}/status/stop"
        result = await self.client.call_api("POST", endpoint)
        return result is not None

    async def start_vm(self, vm_id: int, node: str = NODE_NAME) -> bool:
        """Асинхронный запуск ВМ"""
        endpoint = f"/nodes/{node}/qemu/{vm_id}/status/start"
        result = await self.client.call_api("POST", endpoint)
        return result is not None

    async def create_snapshot(
            self,
            vm_id: int,
            snapshot_name: str = "clear",
            description: str = "",
            vm_state: bool = False,
            node: str = NODE_NAME
    ) -> bool:
        """Асинхронное создание снапшота"""
        endpoint = f"/nodes/{node}/qemu/{vm_id}/snapshot"
        params = {
            "snapname": snapshot_name,
            "description": description,
            "vmstate": 1 if vm_state else 0
        }

        logger.info(f"📸 Создание снапшота '{snapshot_name}' для VM {vm_id}...")
        result = await self.client.call_api("POST", endpoint, params=params)

        if result:
            logger.info(f"✅ Снапшот '{snapshot_name}' успешно создан для VM {vm_id}")
            return True
        else:
            logger.warning(f"❌ Ошибка при создании снапшота '{snapshot_name}' для VM {vm_id}")
            return False

    async def rollback_to_snapshot(
            self,
            vm_id: int,
            snapshot_name: str = SNAPSHOT_NAME,
            node: str = NODE_NAME
    ) -> bool:
        """Асинхронный откат к снапшоту"""
        endpoint = f"/nodes/{node}/qemu/{vm_id}/snapshot/{snapshot_name}/rollback"
        result = await self.client.call_api("POST", endpoint, data={"start": 0})
        return result is not None

    async def rollback_vm(self, vm_id: int, node: str = NODE_NAME) -> bool:
        """Асинхронная обработка отката ВМ с ожиданием статусов"""
        try:
            logger.info(f"[VM {vm_id}] Остановка ВМ...")
            await self.stop_vm(vm_id, node)
            await asyncio.sleep(60)

            logger.info(f"[VM {vm_id}] Откат к снапшоту '{SNAPSHOT_NAME}'...")
            await self.rollback_to_snapshot(vm_id, SNAPSHOT_NAME, node)
            await asyncio.sleep(60)  # Ждем завершения отката

            logger.info(f"[VM {vm_id}] Запуск ВМ...")
            await self.start_vm(vm_id, node)

            await asyncio.sleep(60)
            logger.info(f"[VM {vm_id}] Операции завершены")
            return True

        except Exception as e:
            logger.error(f"❌ Ошибка при откате VM {vm_id}: {e}")
            return False

    async def get_vms_from_pool(
            self,
            pool_name: str,
            use_cache: bool = True,
            force_refresh: bool = False,
            node: Optional[str] = None
    ) -> List[VMInfo]:
        """Асинхронное получение списка ВМ из пула"""
        try:
            # Проверка кэша
            if use_cache and not force_refresh:
                cached_vms = get_cached_vms(pool_name)
                if cached_vms is not None:
                    logger.info(f"Используем кэшированные данные для пула '{pool_name}'")
                    return cached_vms

            logger.info(f"Получение свежего списка VM из пула '{pool_name}'...")

            # Получение информации о пуле
            pool_response = await self.client.call_api('GET', f"/pools/{pool_name}")
            if not pool_response or 'data' not in pool_response:
                logger.error(f"Не удалось получить информацию о пуле '{pool_name}'")
                return []

            members = pool_response['data'].get('members', [])
            logger.info(f"Найдено {len(members)} членов в пуле '{pool_name}'")

            vms = []

            # Обработка каждого члена пула
            for member in members:
                if member.get('type') == 'qemu':
                    vmid = member.get('vmid')
                    member_node = member.get('node')
                    name = member.get('name', f'VM-{vmid}')

                    # Фильтрация по узлу если указана
                    if node and member_node != node:
                        continue

                    if not vmid or not member_node:
                        logger.warning(f"Пропуск члена пула без vmid или node: {member}")
                        continue

                    # Получение статуса ВМ
                    status = await self.get_vm_status(vmid, member_node)

                    vm_info = VMInfo(
                        vmid=vmid,
                        name=name,
                        node=member_node,
                        status=VMStatus(status) if status in [s.value for s in VMStatus] else VMStatus.UNKNOWN,
                        pool=pool_name,
                        selected=False
                    )

                    vms.append(vm_info)

            if vms:
                vms = await self.sort_vm_list_by_name(vms)
                logger.info(f"Список VM отсортирован по имени (без префикса 'test-')")

            # Обновление кэша
            if use_cache:
                update_vm_cache(pool_name, vms)
                logger.info(f"Кэш обновлен для пула '{pool_name}'")

            logger.info(f"Успешно получено {len(vms)} VM из пула '{pool_name}'")
            return vms

        except Exception as e:
            logger.error(f"Исключение при получении списка VM из пула '{pool_name}': {e}")

            # Возврат кэшированных данных при ошибке
            if use_cache:
                cached_vms = get_cached_vms(pool_name)
                if cached_vms:
                    logger.warning(f"Используем кэшированные данные из-за ошибки: {e}")
                    return cached_vms

            return []

    async def get_vm_in_pool(self, pool: str, node: Optional[str] = None) -> List[Dict[str, Any]]:
        """Асинхронное получение списка всех VM из указанного пула"""
        response = await self.client.call_api("GET", f"/pools/{pool}")

        if not response or 'data' not in response or 'members' not in response['data']:
            return []

        members = response['data']['members']

        # Фильтрация по узлу если указана
        if node:
            members = [vm for vm in members if vm.get('node') == node]

        return members

    async def group_templates(self, templates: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
        """Группировка шаблонов по имени"""
        groups = defaultdict(list)
        pattern = r'^template-([^-]+)'

        for template in templates:
            name = template.get('name', '')
            match = re.search(pattern, name)
            if match:
                group_key = match.group(1)
                groups[group_key].append(template)
            else:
                # Для записей без дефиса
                groups[name.replace('template-', '')].append(template)

        return dict(groups)

    async def get_next_id(self) -> Optional[int]:
        """Получение следующего свободного VMID в кластере"""
        response = await self.client.call_api("GET", "/cluster/nextid")
        if response and "data" in response:
            logger.info(f"Получен свободный ID: {response["data"]}")
            return response["data"]
        else:
            logger.error("Ошибка при получении следующего ID")
            return None

    async def get_storages(self, node: str = NODE_NAME) -> List[str]:
        """Получение списка всех хранилищ на указанном узле"""
        response = await self.client.call_api("GET", f"/nodes/{node}/storage")

        if response and 'data' in response:
            return [storage['storage'] for storage in response['data']]
        else:
            logger.error(f"Не удалось получить список хранилищ для узла {node}")
            return []

    async def get_storage_info(self, storage_name: str, node: str = NODE_NAME) -> Optional[StorageInfo]:
        """Получение детальной информации о хранилище"""
        response = await self.client.call_api("GET", f"/nodes/{node}/storage")

        if response and 'data' in response:
            for storage in response['data']:
                if storage['storage'] == storage_name:
                    return StorageInfo(
                        name=storage_name,
                        free_bytes=storage.get('avail', 0),
                        total_bytes=storage.get('total', 0),
                        node=node
                    )

        logger.error(f"Хранилище '{storage_name}' не найдено на узле '{node}'")
        return None

    async def get_storage_free_space(self, storage_name: str, node: str = NODE_NAME) -> Optional[int]:
        """Получение свободного места в хранилище в байтах"""
        storage_info = await self.get_storage_info(storage_name, node)
        return storage_info.free_bytes if storage_info else None

    async def clone_vm(
            self,
            vm_id: int,
            newid: Optional[int] = None,
            name: Optional[str] = None,
            pool: Optional[str] = None,
            target: str = NODE_NAME,
            format: str = "raw",
            full: int = 1,
            storage: Optional[str] = None,
            storage_options: List[str] = None,
            required_space_gb: int = 30
    ) -> Optional[Dict[str, Any]]:
        """Асинхронное клонирование виртуальной машины"""
        if storage_options is None:
            storage_options = ["nvmez2-data", "nvmez-data"]

        selected_storage = None

        # Выбор хранилища
        if storage:
            # Проверка указанного хранилища
            free_space = await self.get_storage_free_space(storage, target)
            if free_space is None:
                logger.error(f"❌ Хранилище {storage} не найдено на узле {target}!")
                return None

            free_gb = free_space / (1024 ** 3)
            logger.info(f"✅ Выбрано хранилище {storage} на узле {target}: {free_gb:.2f} ГБ свободно")

            if free_gb < required_space_gb:
                error_msg = (
                    f"Недостаточно места на хранилище {storage} (узел {target}). "
                    f"Требуется: {required_space_gb} ГБ. "
                    f"Доступно: {free_gb:.2f} ГБ"
                )
                logger.error(error_msg)
                return None

            selected_storage = storage
        else:
            # Автоматический выбор хранилища
            best_storage = None
            max_free_space = 0

            for storage_option in storage_options:
                free_space = await self.get_storage_free_space(storage_option, target)
                if free_space is None:
                    logger.warning(f"⚠️ Не удалось получить информацию для хранилища {storage_option} на узле {target}")
                    continue

                free_gb = free_space / (1024 ** 3)

                if free_gb >= required_space_gb and free_gb > max_free_space:
                    best_storage = storage_option
                    max_free_space = free_gb
                    logger.info(f"✅ Хранилище {storage_option} на узле {target}: {free_gb:.2f} ГБ свободно")
                else:
                    logger.info(
                        f"❌ Хранилище {storage_option} на узле {target}: {free_gb:.2f} ГБ свободно "
                        f"(недостаточно или не оптимально)"
                    )

            if best_storage is None:
                error_msg = (
                    f"Недостаточно места на доступных хранилищах узла {target}. "
                    f"Требуется: {required_space_gb} ГБ. "
                    f"Доступно: {max_free_space:.2f} ГБ (максимум)"
                )
                logger.error(error_msg)
                return None

            selected_storage = best_storage
            logger.info(
                f"🎯 Автоматически выбрано хранилище {selected_storage} на узле {target} "
                f"с {max_free_space:.2f} ГБ свободного места"
            )

        # Получение нового ID если не указан
        if newid is None:
            newid = await self.get_next_id()
            if newid is None:
                return None
            logger.info(f"Используется автоматически полученный ID: {newid}")
        else:
            logger.info(f"Используется переданный ID: {newid}")

        # Формирование параметров для API
        endpoint = f"/nodes/{target}/qemu/{vm_id}/clone"
        params = {
            "newid": newid,
            "name": name,
            "pool": pool,
            "target": target,
            "format": format,
            "full": full,
            "storage": selected_storage
        }

        # Удаление None значений
        params = {k: v for k, v in params.items() if v is not None}

        logger.info(f"Отправка запроса на клонирование с параметрами: {params}")

        # Выполнение запроса
        result = await self.client.call_api("POST", endpoint, params=params)

        if result:
            logger.info(f"✅ Запрос на клонирование отправлен. Ответ: {result}")
            # Проверим, какой ID фактически был использован
            if "data" in result:
                logger.info(f"Данные ответа: {result['data']}")
        else:
            logger.error(f"❌ Ошибка при клонировании")

        return result

    async def get_pools(self) -> List[str]:
        """Асинхронное получение списка всех пулов в кластере"""
        pools: Set[str] = set()
        response = await self.client.call_api("GET", "/cluster/resources")

        if response and 'data' in response:
            for resource in response['data']:
                if 'pool' in resource and resource['pool']:
                    pool_name = resource['pool']
                    if pool_name not in DONT_SHOW_POOLS:
                        pools.add(pool_name)

        return sorted(list(pools))

    async def sort_vm_list_by_name(self, vm_list: List[VMInfo]) -> List[VMInfo]:
        """Асинхронная сортировка списка ВМ по имени"""
        if not vm_list:
            return vm_list

        def get_sort_key(vm: VMInfo) -> str:
            """Функция для получения ключа сортировки"""
            name = vm.name.strip()
            sort_key = name.replace('test-', '', 1) if name.startswith('test-') else name
            return sort_key.lower()

        return sorted(vm_list, key=get_sort_key)

    async def get_vm_ip_agent(self, vm_id: int, node: str = NODE_NAME) -> Optional[List[str]]:
        """Асинхронное получение IP-адресов ВМ через QEMU Guest Agent"""
        endpoint = f"/nodes/{node}/qemu/{vm_id}/agent/network-get-interfaces"
        response = await self.client.call_api("GET", endpoint)

        ip_addresses = []

        if response and "data" in response:
            for interface in response['data'].get('result', []):
                # Пропуск loopback интерфейсов
                if interface.get('name') == 'lo':
                    continue

                # Обработка IPv4 адресов
                for ip_info in interface.get('ip-addresses', []):
                    ip_address = ip_info.get('ip-address')
                    ip_type = ip_info.get('ip-address-type')

                    if (ip_type == 'ipv4' and
                            ip_address and
                            not ip_address.startswith('127.') and
                            not ip_address.startswith('169.254.') and
                            ip_address not in ip_addresses):
                        ip_addresses.append(ip_address)

            ip_addresses = extract_ip(ip_addresses)

        return ip_addresses if ip_addresses else None

    async def get_vm_status(self, vm_id: int, node: str = NODE_NAME) -> str:
        """Получение статуса ВМ"""
        endpoint = f"/nodes/{node}/qemu/{vm_id}/status/current"
        response = await self.client.call_api("GET", endpoint)

        if response and 'data' in response:
            return response['data'].get('status', 'unknown')
        return 'unknown'


# Глобальный экземпляр менеджера
_manager: Optional[ProxmoxManager] = None


def get_manager() -> ProxmoxManager:
    """Получение глобального экземпляра менеджера"""
    global _manager
    if _manager is None:
        _manager = ProxmoxManager()
    return _manager


# Функции-обертки для совместимости с существующим кодом

async def stop_vm(vm_id: int, node: str = NODE_NAME) -> bool:
    """Останавливает ВМ (асинхронная версия)"""
    async with get_manager().client:
        return await get_manager().stop_vm(vm_id, node)


async def start_vm(vm_id: int, node: str = NODE_NAME) -> bool:
    """Запускает ВМ (асинхронная версия)"""
    async with get_manager().client:
        return await get_manager().start_vm(vm_id, node)


async def create_snapshot(
        vm_id: int,
        snapshot_name: str = "clear",
        description: str = "",
        vm_state: bool = False,
        node: str = NODE_NAME
) -> bool:
    """Создает снапшот (асинхронная версия)"""
    async with get_manager().client:
        return await get_manager().create_snapshot(vm_id, snapshot_name, description, vm_state, node)


async def rollback_to_snapshot(
        vm_id: int,
        snapshot_name: str = SNAPSHOT_NAME,
        node: str = NODE_NAME
) -> bool:
    """Откатывает на указанный снимок (асинхронная версия)"""
    async with get_manager().client:
        return await get_manager().rollback_to_snapshot(vm_id, snapshot_name, node)


async def rollback_vm(vm_id: int, node: str = NODE_NAME) -> bool:
    """Обрабатывает одну виртуальную машину (асинхронная версия)"""
    async with get_manager().client:
        return await get_manager().rollback_vm(vm_id, node)


async def get_vms_from_pool(
        pool_name: str,
        use_cache: bool = True,
        force_refresh: bool = False,
        node: Optional[str] = None
) -> List[VMInfo]:
    """Получает список ВМ из пула (асинхронная версия)"""
    async with get_manager().client:
        return await get_manager().get_vms_from_pool(pool_name, use_cache, force_refresh, node)


async def get_vm_in_pool(pool: str, node: Optional[str] = None) -> List[Dict[str, Any]]:
    """Получает список всех VM из указанного пула (асинхронная версия)"""
    async with get_manager().client:
        return await get_manager().get_vm_in_pool(pool, node)


async def group_templates(templates: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Группировка шаблонов (асинхронная версия)"""
    # Эта функция может быть синхронной, но для единообразия сделаем асинхронной
    async with get_manager().client:
        return await get_manager().group_templates(templates)


async def get_next_id() -> Optional[int]:
    """Получает следующий свободный VMID (асинхронная версия)"""
    async with get_manager().client:
        return await get_manager().get_next_id()


async def get_storages(node: str = NODE_NAME) -> List[str]:
    """Получает список всех хранилищ (асинхронная версия)"""
    async with get_manager().client:
        return await get_manager().get_storages(node)


async def get_storage_free_space(storage_name: str, node: str = NODE_NAME) -> Optional[int]:
    """Получает свободное место в хранилище (асинхронная версия)"""
    async with get_manager().client:
        return await get_manager().get_storage_free_space(storage_name, node)


async def clone_vm(
        vm_id: int,
        newid: Optional[int] = None,
        name: Optional[str] = None,
        pool: Optional[str] = None,
        target: str = NODE_NAME,
        format: str = "raw",
        full: int = 1,
        storage: Optional[str] = None,
        storage_options: Optional[List[str]] = None,
        required_space_gb: int = 30
) -> Optional[Dict[str, Any]]:
    """Клонирует ВМ (асинхронная версия)"""
    async with get_manager().client:
        return await get_manager().clone_vm(
            vm_id, newid, name, pool, target, format, full,
            storage, storage_options, required_space_gb
        )


async def get_pools() -> List[str]:
    """Получает список всех пулов (асинхронная версия)"""
    async with get_manager().client:
        return await get_manager().get_pools()


async def get_vm_ip_agent(vm_id: int, node: str = NODE_NAME) -> Optional[List[str]]:
    """Получает IP-адреса ВМ через агент (асинхронная версия)"""
    async with get_manager().client:
        return await get_manager().get_vm_ip_agent(vm_id, node)


# Синхронная функция сортировки для обратной совместимости
def sort_vm_list_by_name(vm_list):
    """
    Синхронная обертка для сортировки списка VM по имени.
    Удаляет префикс 'test-' для сравнения.
    """
    if not vm_list:
        return vm_list

    def get_sort_key(vm):
        """Функция для получения ключа сортировки"""
        name = vm.get('name', '').strip()
        sort_key = name.replace('test-', '', 1) if name.startswith('test-') else name
        return sort_key.lower()

    return sorted(vm_list, key=get_sort_key)


# Пример асинхронного тестирования
async def test_async_operations():
    """Тестирование асинхронных операций"""
    print("=== Тест асинхронного получения IP через QEMU Guest Agent ===")

    async with get_manager().client:
        test_vm_id = 427
        ip_agent = await get_vm_ip_agent(test_vm_id)
        print(f"Результат: {ip_agent}")

        # Тест получения пулов
        pools = await get_pools()
        print(f"Доступные пулы: {pools}")

        # Тест получения хранилищ
        storages = await get_storages()
        print(f"Хранилища на узле {NODE_NAME}: {storages}")


if __name__ == "__main__":
    # Запуск асинхронного теста
    asyncio.run(test_async_operations())



