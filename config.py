# config.py

from pathlib import Path

# Получаем абсолютный путь к директории проекта
PROJECT_ROOT = Path(__file__).parent.absolute()
SCRIPTS_DIR = PROJECT_ROOT / "scripts"

# Пути до скриптов
INSTALL_SCRIPT_PATH = str(SCRIPTS_DIR / "install_server.sh")
TEST_SCRIPT_PATH = str(SCRIPTS_DIR / "run_tests.sh")
LOG_SCRIPT_PATH = str(SCRIPTS_DIR / "get_logs.sh")
VIRUS_CHECK_SCRIPT_PATH = str(SCRIPTS_DIR / "run_virus_check.sh")
INSTALL_CLIENT_SCRIPT_PATH = str(SCRIPTS_DIR / "install_client.sh")
INSTALL_SUPERSET_SCRIPT_PATH = str(SCRIPTS_DIR / "install_superset.sh")
SET_LICENSE_SCRIPT_PATH = str(SCRIPTS_DIR / "set_license.sh")
SETUP_EXECUTOR_SCRIPT_PATH = str(SCRIPTS_DIR / "setup_executor.sh")

# Список репозиториев
VERSIONS = ["beta3.0", "beta2.9", "stable2.9", "stable2.8"]

# Список доступных меток для тестов
MARKS = ["smoke", "regress"]

# Константы для скачивания логов
LOCAL_LOG_DIR = "/var/tmp/rudesktop_logs_bot"

# Основная клавиатура с командами
MAIN_KEYBOARD = [
    ["/install", "/run_test", "/get_log"],
    ["/edit_lists", "/virus_check"],
    ["/help", "/active_ops", "/status_test"]
]

# Конфигурация параллельной установки
PARALLEL_WORKERS = 8  # Количество одновременных установок
BATCH_DELAY = 35  # Задержка между началом установки на устройства (секунды)

# Дефолтные серверы для новых пользователей
DEFAULT_SERVERS = [
    "192.168.10.20"
]

# Дефолтные серверы для новых пользователей
DEFAULT_CLIENTS = [
    "10.2.0.51", "10.2.0.54"
]

# Файлы для хранения данных
USERS_FILE = "users.json"
TASKS_FILE = "tasks.json"
CONFIG_FILE = "config.json"
PORTS_RANGE = (8080, 8089)  # Диапазон портов для тестов

# Конфигурация Proxmox
PROXMOX_HOST = "proxmox-qa"  # IP-адрес или домен Proxmox
PROXMOX_PORT = 8006
NODE_NAME = "proxmox-qa"  # Имя ноды по умолчанию
PROXMOX_NODES = ["proxmox-qa", "proxmox2"]
SNAPSHOT_NAME = "clear"  # Имя снапшота
STORAGES = ["nvmez2-data", "nvmez-data", "template"]

# Список VM ID для массовой установки (глобальный)
INSTALL_LIST_VM_IDS = [493, 532, 316, 536, 111]

# Профили доступа
ROLES = {
    'superadmin': ['install', 'run_test', 'get_log', 'edit_lists', 'virus_check', 'clone_vm', 'clone_and_install', 'rollback_vm', 'install_on_list', 'set_license', 'status_test', 'active_ops', 'help'],
    'admin': ['install', 'run_test', 'get_log', 'edit_lists', 'virus_check', 'clone_vm', 'clone_and_install', 'rollback_vm', 'install_on_list', 'set_license', 'status_test', 'active_ops', 'help'],
    'user': ['install', 'run_test', 'get_log', 'edit_lists', 'virus_check', 'set_license', 'status_test', 'help']
}

# Роль по умолчанию для новых пользователей
DEFAULT_ROLE = 'user'

DONT_SHOW_POOLS = ["-Template", "-Template-P2"]  # Пулы, которые не нужно показывать
