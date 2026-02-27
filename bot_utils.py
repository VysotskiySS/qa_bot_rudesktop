# bot_utils.py

import json
import subprocess
import os
import uuid
import logging
import asyncio
import re
import time
from pathlib import Path
from dotenv import load_dotenv
from telegram.ext import ConversationHandler, ContextTypes
from datetime import datetime
from telegram import ReplyKeyboardMarkup, InputFile, Update, ReplyKeyboardRemove
from config import USERS_FILE, ROLES, DEFAULT_ROLE, VERSIONS, INSTALL_SCRIPT_PATH, SET_LICENSE_SCRIPT_PATH, \
    TASKS_FILE, PORTS_RANGE, CONFIG_FILE

# Загружаем переменные из .env файла
load_dotenv()

# Получаем переменные
TOKEN = os.getenv('BOT_TOKEN')
PASSWORD = os.getenv('PASSWORD')

# Настройка логгирования
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Глобальный словарь для отслеживания активных операций (user_id -> list of operations)
active_operations = {}

BACK_BUTTON = "⬅️ Назад"
MAIN_MENU_BUTTON = "🏠 Главное меню"

# Константы состояний для установки сервера
IP, INSTALL_TYPE, JOB_ID, VERSION, TEST_IP, TEST_MARK, VIRUS_CHECK_PIPELINE = range(7)
REG_CODE, REG_NAME, REG_TOKEN = range(7, 10)
EDIT_LISTS, SELECT_LIST_TYPE, SELECT_ACTION, EDIT_LIST, SELECT_TASK_PORT = range(10, 15)
CLIENT_IP, CLIENT_PIPELINE = range(15,17)
SUPERSET_IP, SUPERSET_PIPELINE, SUPERSET_INSTALL_TYPE, SUPERSET_VERSION = range(17, 21)

# Константы состояний для clone_and_install
CLONE_INSTALL_TYPE, CLONE_JOB_ID, CLONE_VERSION = range(50, 53)

SET_LICENSE_IP, SET_LICENSE_GROUP, SET_LICENSE_DISTRO = range(200, 203)

# Загрузка пользователей
def load_users():
    try:
        if os.path.exists(USERS_FILE):
            with open(USERS_FILE, 'r') as f:
                users = json.load(f)

            # Добавляем поле role если его нет
            for user_id, user_data in users.items():
                if 'role' not in user_data:
                    user_data['role'] = DEFAULT_ROLE
                if 'git_token' not in user_data:
                    user_data['git_token'] = ''

            return users
    except Exception as e:
        logger.error(f"Ошибка загрузки пользователей: {e}")
    return {}


registered_users = load_users()


async def send_install_log_file(context, chat_id, log_file_path, caption):
    """Отправляет лог-файл установки и удаляет его после отправки"""
    try:
        if os.path.exists(log_file_path):
            with open(log_file_path, 'rb') as log:
                await context.bot.send_document(
                    chat_id=chat_id,
                    document=InputFile(log),
                    caption=caption
                )

            # Удаляем файл после успешной отправки
            try:
                os.remove(log_file_path)
                logger.info(f"✅ Лог-файл удален после отправки: {log_file_path}")
            except Exception as e:
                logger.warning(f"Не удалось удалить лог-файл после отправки: {e}")

            return True
        else:
            logger.warning(f"❌ Лог-файл не найден для отправки: {log_file_path}")
            return False
    except Exception as e:
        logger.error(f"Ошибка отправки лог-файла: {e}")
        return False


def get_user_devices(user_id, device_type):
    """Получает актуальный список устройств пользователя"""
    users = load_users()  # Всегда загружаем свежие данные
    user_id_str = str(user_id)

    if user_id_str not in users:
        return []

    if device_type == "server":
        return users[user_id_str].get('server_list', [])
    else:  # client
        return users[user_id_str].get('client_list', [])

def save_users(users):
    try:
        with open(USERS_FILE, 'w') as f:
            json.dump(users, f, indent=2)
    except Exception as e:
        logger.error(f"Ошибка сохранения пользователей: {e}")


def save_token_to_env(user_id: str, token: str):
    """Добавляет или обновляет токен в .env файле"""
    env_path = Path('.env')

    # Если файл не существует, создаем
    if not env_path.exists():
        with open(env_path, 'w', encoding='utf-8') as f:
            f.write(f'GIT_TOKEN_{user_id} = "{token}"\n')
        return

    # Читаем все строки
    with open(env_path, 'r', encoding='utf-8') as f:
        lines = f.readlines()

    # Ищем переменную в файле
    found = False
    for i, line in enumerate(lines):
        # Проверяем, начинается ли строка с имени нашей переменной
        if line.strip().startswith(f'GIT_TOKEN_{user_id}'):
            # Обновляем значение
            lines[i] = f'GIT_TOKEN_{user_id} = "{token}"\n'
            found = True
            break

    # Если не нашли - добавляем в конец
    if not found:
        lines.append(f'\nGIT_TOKEN_{user_id} = "{token}"\n')

    # Записываем обратно
    with open(env_path, 'w', encoding='utf-8') as f:
        f.writelines(lines)


def check_registered(user_id):
    """Проверяет, зарегистрирован ли пользователь"""
    return str(user_id) in registered_users


def has_permission(user_id, command):
    """Проверяет, имеет ли пользователь право на выполнение команды"""
    user_id_str = str(user_id)
    if user_id_str not in registered_users:
        return False

    user_role = registered_users[user_id_str].get('role', DEFAULT_ROLE)
    allowed_commands = ROLES.get(user_role, ROLES[DEFAULT_ROLE])

    # Убираем слеш для сравнения
    clean_command = command.lstrip('/')
    return clean_command in allowed_commands


# Клавиатуры
def get_main_keyboard(user_id):
    user_id_str = str(user_id)
    if user_id_str not in registered_users:
        return ReplyKeyboardRemove()

    user_role = registered_users[user_id_str].get('role', DEFAULT_ROLE)
    allowed_commands = ROLES.get(user_role, ROLES[DEFAULT_ROLE])

    keyboard = []
    all_commands = []

    # Собираем все доступные команды в один список
    if 'install' in allowed_commands:
        all_commands.append("Установка")

    # Proxmox
    if 'clone_vm' in allowed_commands or 'rollback_vm' in allowed_commands or 'clone_and_install' in allowed_commands:
        all_commands.append("Proxmox")

    if 'run_test' in allowed_commands:
        all_commands.append("Тесты")
    if 'virus_check' in allowed_commands:
        all_commands.append("Проверка на вирусы")
    if 'get_log' in allowed_commands:
        all_commands.append("Логи")
    if 'edit_lists' in allowed_commands:
        all_commands.append("Списки")

    # Сервисные команды
    if 'active_ops' in allowed_commands:
        all_commands.append("Активные операции")
    if 'set_token' in allowed_commands or 'show_token' in allowed_commands:
        all_commands.append("Токен")
    if 'help' in allowed_commands:
        all_commands.append("Справка")

    # Разбиваем все команды на пары по 2 кнопки
    for i in range(0, len(all_commands), 2):
        keyboard.append(all_commands[i:i+2])

    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True)


def get_nav_keyboard(back=True):
    """Создает клавиатуру с кнопками навигации"""
    if back:
        return [[BACK_BUTTON, MAIN_MENU_BUTTON]]
    return [[MAIN_MENU_BUTTON]]


def add_nav_to_keyboard(keyboard, back=True):
    """Добавляет кнопки навигации к существующей клавиатуре"""
    if keyboard:
        nav_row = get_nav_keyboard(back)[0]
        if keyboard[-1] != nav_row:
            keyboard.append(nav_row)
    return keyboard


async def back_to_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Возврат в главное меню с полной очисткой контекста"""
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    logger.info(f"🔍 [back_to_main_menu] User {user_id}: начинаем полную очистку контекста")

    # Полная очистка user_data
    context.user_data.clear()
    logger.info(f"🔍 [back_to_main_menu] User {user_id}: user_data очищен")

    # Критически важно: очищаем состояние ConversationHandler из chat_data
    # ConversationHandler хранит состояние под ключом (chat_id, user_id)
    state_key = (chat_id, user_id)
    if state_key in context.chat_data:
        del context.chat_data[state_key]
        logger.info(f"🔍 [back_to_main_menu] User {user_id}: удален state_key {state_key} из chat_data")

    # Также удаляем все ключи, связанные с ConversationHandler
    keys_to_remove = []
    for key in context.chat_data.keys():
        if isinstance(key, tuple) and len(key) == 2 and key[0] == chat_id and key[1] == user_id:
            keys_to_remove.append(key)
        elif isinstance(key, str) and ('conversation' in key.lower() or 'conv' in key.lower()):
            keys_to_remove.append(key)

    for key in keys_to_remove:
        del context.chat_data[key]
        logger.info(f"🔍 [back_to_main_menu] User {user_id}: удален ключ {key} из chat_data")

    # Отправляем сообщение с главным меню
    await update.message.reply_text(
        "🏠 Главное меню",
        reply_markup=get_main_keyboard(update.effective_user.id)
    )

    return ConversationHandler.END


def register_operation(user_id, op_type, details, chat_id, log_file=None):
    """Регистрирует операцию в глобальном словаре"""
    user_id_str = str(user_id)
    operation_id = str(uuid.uuid4())

    # Получаем имя пользователя
    user_name = registered_users.get(user_id_str, {}).get('name', f"User-{user_id_str[:6]}")

    operation = {
        'id': operation_id,
        'user_id': user_id_str,
        'user_name': user_name,
        'type': op_type,
        'start_time': datetime.now().isoformat(),
        'details': details,
        'chat_id': chat_id,
        'log_file': log_file
    }

    if user_id_str not in active_operations:
        active_operations[user_id_str] = []

    active_operations[user_id_str].append(operation)
    return operation_id


def unregister_operation(user_id, operation_id):
    """Удаляет операцию из глобального словаря"""
    user_id_str = str(user_id)
    if user_id_str in active_operations:
        active_operations[user_id_str] = [
            op for op in active_operations[user_id_str]
            if op['id'] != operation_id
        ]
        if not active_operations[user_id_str]:
            del active_operations[user_id_str]


def get_active_operations():
    """Возвращает информацию об активных операциях"""
    if not active_operations:
        return "Активных операций нет"

    result = "Активные операции:\n\n"
    for user_id, operations in active_operations.items():
        user_name = operations[0]['user_name'] if operations else f"User-{user_id[:6]}"

        for op in operations:
            duration = datetime.now() - datetime.fromisoformat(op['start_time'])
            result += (
                f"👤 Пользователь: {user_name}\n"
                f"🔄 Тип: {op['type']}\n"
                f"⏱ Длительность: {duration.seconds // 60} мин {duration.seconds % 60} сек\n"
                f"ℹ️ Детали: {op['details']}\n\n"
            )
    return result.strip()

def validate_ip(ip: str) -> bool:
    pattern = r"^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$"
    if not re.match(pattern, ip):
        return False
    parts = ip.split('.')
    if len(parts) != 4:
        return False
    for part in parts:
        if not part.isdigit():
            return False
        num = int(part)
        if num < 0 or num > 255:
            return False
    return True


async def run_script_async(script_path: str, args: list, user_data: dict) -> tuple:
    """
    Асинхронно запускает скрипт (поддерживает bash и python)
    """
    import sys

    # Проверяем существование файла
    if not os.path.exists(script_path):
        error_msg = f"Скрипт не найден: {script_path}"
        logger.error(error_msg)
        return 1, "", error_msg

    # Определяем тип скрипта по расширению
    if script_path.endswith('.sh'):
        # Это bash-скрипт - запускаем через bash
        command = ['bash', script_path] + args
    elif script_path.endswith('.py'):
        # Это Python-скрипт - запускаем через Python
        python_executable = sys.executable
        command = [python_executable, script_path] + args
    else:
        # По умолчанию пытаемся запустить как исполняемый файл
        command = [script_path] + args

    logger.info(f"Запуск команды: {' '.join(command)}")

    user_data['process'] = process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE
    )

    # Остальной код функции остается без изменений...
    # Буферы для вывода с ограничением размера
    max_lines = 500
    stdout_lines = []
    stderr_lines = []

    async def capture_output(stream, buffer):
        """Захватывает вывод с ограничением количества строк"""
        line_count = 0
        while True:
            line = await stream.readline()
            if not line:
                break
            decoded = line.decode().rstrip()
            buffer.append(decoded)
            line_count += 1
            if line_count > max_lines:
                buffer.pop(0)

    # Запуск задач для захвата вывода
    stdout_task = asyncio.create_task(capture_output(process.stdout, stdout_lines))
    stderr_task = asyncio.create_task(capture_output(process.stderr, stderr_lines))

    try:
        # Ожидание завершения процесса
        returncode = await process.wait()
    except asyncio.CancelledError:
        # Обработка отмены операции
        process.kill()
        returncode = -1
    finally:
        # Отмена задач захвата вывода
        stdout_task.cancel()
        stderr_task.cancel()
        await asyncio.gather(stdout_task, stderr_task, return_exceptions=True)

        # Удаление процесса из user_data
        if 'process' in user_data and user_data['process'] == process:
            del user_data['process']

    # Формирование итогового вывода
    stdout = "\n".join(stdout_lines[-max_lines:])
    stderr = "\n".join(stderr_lines[-max_lines:])

    return returncode, stdout, stderr

def extract_variables_from_log(log_file_path):
    """Извлекает переменные из лог-файла"""
    os_name = "неизвестно"
    port = "неизвестно"

    try:
        if os.path.exists(log_file_path):
            with open(log_file_path, 'r', encoding='utf-8') as f:
                content = f.read()
                # Ищем строку с дистрибутивом и портом
                match = re.search(r'Дистрибутив:\s*(.*?),\s*Порт:\s*(.*)', content)
                if match:
                    os_name = match.group(1).strip()
                    port = match.group(2).strip()
    except Exception as e:
        logger.error(f"Ошибка извлечения переменных из лога: {e}")

    return os_name, port


async def get_install_type(update, context):
    """Общая функция выбора типа установки"""
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)

    # Определяем, откуда вызвана функция
    command = context.user_data.get('current_command', 'install_server')

    if text == BACK_BUTTON:
        if command == 'clone_and_install':
            from main import clone_and_install_start
            return await clone_and_install_start(update, context)
        else:
            from main import install_server
            return await install_server(update, context)

    choice = text[0]
    context.user_data['install_type'] = choice

    if choice == "1":
        # Проверяем наличие токена
        user_id_str = str(update.effective_user.id)
        # git_token = registered_users.get(user_id_str, {}).get('git_token', '')
        git_token = get_user_token(user_id_str)

        if not git_token:
            await update.message.reply_text(
                "❌ У вас не установлен GitLab токен!\n"
                "Используйте /set_token <ваш_токен>\n"
                "Выпустить токен: Gitlab -> Preferences -> Access tokens -> Add new token\n"
                "Выберите области действия: read_repository, read_api, api",
                reply_markup=get_main_keyboard(update.effective_user.id)
            )
            return ConversationHandler.END

        await update.message.reply_text(
            "🔖 Введите номер Pipeline",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return JOB_ID
    elif choice == "2":
        version_keyboard = [VERSIONS[i:i + 2] for i in range(0, len(VERSIONS), 2)]
        version_keyboard = add_nav_to_keyboard(version_keyboard, back=True)

        await update.message.reply_text(
            "🏷️ Выберите версию для установки:",
            reply_markup=ReplyKeyboardMarkup(
                version_keyboard,
                one_time_keyboard=True,
                resize_keyboard=True
            )
        )
        return VERSION
    else:  # choice == "3" - Из репозитория
        version_keyboard = [VERSIONS[i:i + 2] for i in range(0, len(VERSIONS), 2)]
        version_keyboard = add_nav_to_keyboard(version_keyboard, back=True)

        await update.message.reply_text(
            "🏷️ Выберите версию для установки из репозитория:",
            reply_markup=ReplyKeyboardMarkup(
                version_keyboard,
                one_time_keyboard=True,
                resize_keyboard=True
            )
        )
        return VERSION

async def get_job_id(update, context):
    """Общая функция ввода job_id"""
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await get_install_type(update, context)

    if not text.isdigit():
        await update.message.reply_text(
            "❌ Номер задачи должен быть числом! Попробуйте снова:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return JOB_ID

    context.user_data['job_id'] = text
    await execute_install_script(update, context)
    return ConversationHandler.END

async def get_version(update, context):
    """Общая функция ввода версии"""
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await get_install_type(update, context)

    if not text:
        await update.message.reply_text(
            "❌ Версия не может быть пустой! Попробуйте снова:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return VERSION

    context.user_data['version'] = text
    await execute_install_script(update, context)
    return ConversationHandler.END


async def execute_install_script(update, context):
    """Общая функция выполнения скрипта установки"""
    user_data = context.user_data
    ip = user_data['ip']
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    # Определяем режим установки на основе команды
    current_command = user_data.get('current_command', 'install_server')
    install_mode = 'executor' if current_command == 'install_distribution_point' else 'server'

    # Генерация уникального имени файла лога
    timestamp = int(time.time())
    log_file = f"install_{user_id}_{timestamp}.log"
    user_data['log_file'] = log_file

    args = [ip, "--telegram-chat-id", str(chat_id), "--log-file", log_file, "--bot-token", TOKEN, "--install-mode",
            install_mode]

    if user_data.get('install_type') == "1":
        user_id_str = str(update.effective_user.id)
        # git_token = registered_users.get(user_id_str, {}).get('git_token', '')
        git_token = get_user_token(user_id_str)
        args.extend(["--job-id", user_data['job_id'], "--git-user-token", git_token, "--install-method", "gitlab"])
        source_info = f"из pipeline #{user_data['job_id']}"
    elif user_data.get('install_type') == "2":
        version = user_data.get('version', 'beta2.8')
        args.extend(["--version", version, "--install-method", "direct"])
        source_info = f"версии {version} (прямая ссылка)"
    else:  # install_type == "3" - из репозитория
        version = user_data.get('version', 'beta2.8')
        args.extend(["--version", version, "--install-method", "repo"])
        source_info = f"версии {version} (из репозитория)"

    # Регистрация операции
    operation_type = "Точка распространения" if install_mode == 'executor' else "Установка сервера"
    operation_id = register_operation(
        user_id,
        operation_type,
        f"Сервер: {ip}, Режим: {install_mode}, Источник: {source_info}, Лог: {log_file}",
        chat_id,
        log_file=log_file
    )
    user_data['operation_id'] = operation_id

    operation_text = "установку точки распространения" if install_mode == 'executor' else "установку сервера"

    await update.message.reply_text(
        f"🚀 Начинаю {operation_text} на {ip}...\n"
        f"⚙️ Установка {source_info}\n"
        "⏳ Ожидайте завершения...",
        reply_markup=ReplyKeyboardMarkup(
            get_nav_keyboard(back=True),
            resize_keyboard=True
        )
    )

    task = asyncio.create_task(
        run_install_task(update, context, args, source_info, install_mode)
    )
    user_data['task'] = task


async def run_install_task(update, context, args, source_info, install_mode):
    """Общая фоновая задача установки"""
    user_data = context.user_data
    ip = user_data['ip']
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    log_file = user_data['log_file']
    operation_id = user_data.get('operation_id')

    try:
        returncode, stdout, stderr = await run_script_async(
            INSTALL_SCRIPT_PATH,
            args,
            user_data
        )

        if returncode == 0:
            # Извлекаем переменные из лог-файла
            os_name, port = extract_variables_from_log(log_file)

            # Формируем caption с учетом режима установки
            if install_mode == 'executor':
                caption = (
                    f"✅ Установка точки распространения завершена успешно!\n"
                    f"Сервер: {ip}:{port}\n"
                    f"Дистрибутив: {os_name}\n"
                    f"Источник: {source_info}"
                )
            else:
                caption = (
                    f"✅ Установка сервера завершена успешно!\n"
                    f"Сервер: {ip}:{port}\n"
                    f"Дистрибутив: {os_name}\n"
                    f"Источник: {source_info}"
                )

            # Отправка лога при успешной установке
            if os.path.exists(log_file):
                with open(log_file, 'rb') as log:
                    await context.bot.send_document(
                        chat_id=chat_id,
                        document=InputFile(log),
                        caption=caption,
                        reply_markup=get_main_keyboard(update.effective_user.id)
                    )
            else:
                await context.bot.send_message(
                    chat_id=update.effective_chat.id,
                    text=caption,
                    reply_markup=get_main_keyboard(update.effective_user.id)
                )
        else:
            # Отправка лога при ошибке
            if os.path.exists(log_file):
                with open(log_file, 'rb') as log:
                    await context.bot.send_document(
                        chat_id=chat_id,
                        document=InputFile(log),
                        caption=(
                            f"❌ Ошибка {'установки точки распространения' if install_mode == 'executor' else 'установки сервера'}!\n"
                            f"Сервер: {ip}\n"
                            f"Источник: {source_info}\n"
                            f"Код ошибки: {returncode}"
                        ),
                        reply_markup=get_main_keyboard(update.effective_user.id)
                    )
            else:
                await context.bot.send_message(
                    chat_id=update.effective_chat.id,
                    text=(
                        f"❌ Ошибка {'установки точки распространения' if install_mode == 'executor' else 'установки сервера'}!\n"
                        f"Сервер: {ip}\n"
                        f"Источник: {source_info}\n"
                    ),
                    reply_markup=get_main_keyboard(update.effective_user.id)
                )
    except Exception as e:
        logger.error(f"Ошибка выполнения скрипта: {str(e)}")
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text=f"⚠️ Критическая ошибка:\n{str(e)}",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
    finally:
        # Удаление файла лога после завершения
        try:
            if os.path.exists(log_file):
                os.remove(log_file)
        except Exception as e:
            logger.error(f"Ошибка удаления лог-файла: {e}")

        # Удаление операции
        if operation_id:
            unregister_operation(user_id, operation_id)
            if 'operation_id' in user_data:
                del user_data['operation_id']

        # Очистка user_data
        for key in ['ip', 'install_type', 'job_id', 'version', 'log_file', 'task']:
            if key in user_data:
                del user_data[key]


def extract_ip(ip_list):
    """
    Извлекает чистый IP-адрес из списка

    Args:
        ip_list: список с IP-адресами, например ['192.168.10.6']

    Returns:
        str: чистый IP-адрес или None, если извлечь не удалось
    """
    try:
        if ip_list and isinstance(ip_list, list):
            # Извлекаем первый элемент и убираем лишние кавычки и скобки если есть
            ip_str = str(ip_list[0]).strip()
            # Убираем квадратные скобки и кавычки если они есть
            ip_str = ip_str.replace('[', '').replace(']', '').replace("'", "").replace('"', '')
            # Проверяем, что это валидный IP-адрес
            if validate_ip(ip_str):  # используем вашу существующую функцию validate_ip
                return ip_str
        return None
    except (IndexError, AttributeError, TypeError) as e:
        logger.error(f"Ошибка извлечения IP: {e}")
        return None

def extract_distros_from_set_license():
    script_path = SET_LICENSE_SCRIPT_PATH

    try:
        with open(script_path, 'r') as file:
            lines = file.readlines()
    except FileNotFoundError:
        print(f"Ошибка: Файл {script_path} не найден")
        return None

    distros = []
    in_case_block = False

    for line in lines:
        # Начало блока case
        if 'case "$distro" in' in line:
            in_case_block = True
            continue

        # Конец блока case
        if in_case_block and 'esac' in line:
            break

        # В блоке case - ищем строки с дистрибутивами
        if in_case_block and '"' in line and ')' in line:
            # Извлекаем значение между кавычками
            start = line.find('"') + 1
            end = line.find('"', start)
            distro = line[start:end]

            if distro != '*':  # Пропускаем wildcard
                distros.append(distro)

    return distros


# Функция для группировки дистрибутивов
def group_distros(distros):
    """Группирует дистрибутивы по тексту до первого '-'"""
    groups = {}
    for distro in distros:
        group_name = distro.split('-')[0]
        if group_name not in groups:
            groups[group_name] = []
        groups[group_name].append(distro)
    return groups


# Функция для установки лицензии
async def run_set_license_script_async(ip: str, template_name: str, user_data: dict) -> tuple:
    """Асинхронно запускает скрипт установки лицензии"""
    script_path = SET_LICENSE_SCRIPT_PATH

    if not os.path.exists(script_path):
        error_msg = f"Скрипт установки лицензии не найден: {script_path}"
        logger.error(error_msg)
        return 1, "", error_msg

    command = ['bash', script_path, '--ip', ip, '--template-name', template_name]

    logger.info(f"Запуск скрипта лицензии: {' '.join(command)}")

    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE
    )

    stdout, stderr = await process.communicate()
    returncode = process.returncode

    stdout = stdout.decode().strip()
    stderr = stderr.decode().strip()

    return returncode, stdout, stderr


def set_hostname_sudo(new_hostname):
    """
    Устанавливает новое имя хоста (hostname) в Linux с использованием sudo.
    Требует предварительной настройки sudoers для команды hostnamectl.

    Args:
        new_hostname (str): Новое имя хоста.

    Returns:
        bool: True, если операция прошла успешно, иначе False.
    """
    try:
        # Формируем команду с использованием sudo
        cmd = ["sudo", "-S", "hostnamectl", "set-hostname", new_hostname]

        # Выполняем команду, передавая пароль через stdin
        result = subprocess.run(
            cmd,
            input=f"{PASSWORD}\n",
            capture_output=True,
            text=True,
            check=True
        )
        return True

    except subprocess.CalledProcessError as e:
        print(f"[!] Ошибка при изменении hostname: {e}")
        if "password" in e.stderr.lower():
            print("[!] Проблема с аутентификацией sudo")
        return False


def manage_port_assignment(user_id, user_name, log_file_template):
    """Управляет назначением портов и обновлением задач"""
    tasks = load_tasks()
    now = time.time()

    # Собираем ВСЕ порты из ВСЕХ задач (включая completed)
    all_ports = {task['port'] for task in tasks}
    logger.info(f"Все занятые порты: {all_ports}")

    # Поиск свободного порта в диапазоне
    free_port = None
    for port in range(PORTS_RANGE[0], PORTS_RANGE[1]):
        if port not in all_ports:
            free_port = port
            logger.info(f"Найден свободный порт: {port}")
            break

    # Если нашли свободный порт - создаем новую задачу
    if free_port is not None:
        new_task = {
            'port': free_port,
            'user_id': user_id,
            'user_name': user_name,
            'start_time': now,
            'log_file': log_file_template.replace("$PORT", str(free_port)),
            'status': 'active'
        }
        tasks.append(new_task)
        save_tasks(tasks)
        return free_port, new_task

    # Если все порты заняты - находим самую старую задачу (любого статуса)
    logger.info("Все порты заняты, ищем самую старую задачу")
    oldest_task = min(tasks, key=lambda x: x['start_time'])
    port = oldest_task['port']

    # Удаляем самую старую задачу
    tasks.remove(oldest_task)
    logger.info(f"Удалена старая задача: порт {port}, время {oldest_task['start_time']}")

    # Создаем новую задачу на этом порту
    new_task = {
        'port': port,
        'user_id': user_id,
        'user_name': user_name,
        'start_time': now,
        'log_file': log_file_template.replace("$PORT", str(port)),
        'status': 'active'
    }
    tasks.append(new_task)
    save_tasks(tasks)

    return port, new_task

# Загрузка задач
def load_tasks():
    try:
        if os.path.exists(TASKS_FILE):
            with open(TASKS_FILE, 'r') as f:
                return json.load(f)
        return []
    except Exception as e:
        logger.error(f"Ошибка загрузки задач: {e}")
        return []

# Сохранение задач
def save_tasks(tasks):
    try:
        with open(TASKS_FILE, 'w') as f:
            json.dump(tasks, f, indent=2)
    except Exception as e:
        logger.error(f"Ошибка сохранения задач: {e}")


async def run_set_license_script(ip: str, template_name: str, update: Update,
                                 context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Запуск скрипта установки лицензии"""
    try:
        # Определяем правильный путь к скрипту
        script_path = SET_LICENSE_SCRIPT_PATH

        # Формируем команду для запуска скрипта
        command = [script_path, "--ip", ip, "--template-name", template_name]

        logger.info(f"Запуск скрипта лицензии: {' '.join(command)}")

        # Запускаем скрипт
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=300  # 5 минут таймаут
        )

        # Детальное логирование результатов
        logger.info(f"Скрипт лицензии завершился с кодом: {result.returncode}")
        logger.info(f"STDOUT скрипта лицензии: {result.stdout}")
        if result.stderr:
            logger.error(f"STDERR скрипта лицензии: {result.stderr}")

        if result.returncode == 0:
            success_msg = f"Скрипт установки лицензии выполнен успешно для шаблона: {template_name}"
            logger.info(success_msg)
            return True
        else:
            error_msg = f"Ошибка скрипта лицензии (код {result.returncode}): {result.stderr}"
            logger.error(error_msg)

            # Формируем информативное сообщение об ошибке
            user_error_msg = f"❌ Ошибка установки лицензии (код {result.returncode})"
            if result.stderr:
                error_lines = result.stderr.strip().split('\n')
                for line in error_lines[-3:]:  # Последние 3 строки ошибки
                    if line.strip():
                        user_error_msg += f"\n🔧 {line}"

            if result.stdout:
                info_lines = result.stdout.strip().split('\n')
                for line in info_lines[-2:]:  # Последние 2 строки вывода
                    if line.strip() and "error" not in line.lower():
                        user_error_msg += f"\nℹ️ {line}"

            await context.bot.send_message(
                chat_id=update.effective_chat.id,
                text=user_error_msg,
                reply_markup=get_main_keyboard(update.effective_user.id)
            )
            return False

    except subprocess.TimeoutExpired:
        error_msg = "Таймаут при установке лицензии (превышено 5 минут)"
        logger.error(error_msg)
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text=f"❌ {error_msg}",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return False
    except FileNotFoundError:
        error_msg = f"Скрипт лицензии не найден: {script_path}"
        logger.error(error_msg)
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text=f"❌ {error_msg}",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return False
    except Exception as e:
        error_msg = f"Исключение при установке лицензии: {str(e)}"
        logger.error(error_msg, exc_info=True)
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text=f"❌ Неожиданная ошибка при установке лицензии: {str(e)}",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return False

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    # Удаление файла лога при отмене
    if 'log_file' in context.user_data:
        try:
            if os.path.exists(context.user_data['log_file']):
                os.remove(context.user_data['log_file'])
        except Exception as e:
            logger.error(f"Ошибка удаления лог-файла: {e}")

    # Удаление операции
    if 'operation_id' in context.user_data:
        unregister_operation(user_id, context.user_data['operation_id'])
        del context.user_data['operation_id']

    # Очистка задачи порта
    if 'task_port' in context.user_data:
        port = context.user_data['task_port']
        tasks = load_tasks()
        for task in tasks:
            if task['port'] == port and task['status'] == 'active':
                task['status'] = 'canceled'
        save_tasks(tasks)
        del context.user_data['task_port']

    await update.message.reply_text(
        "❌ Операция отменена",
        reply_markup=get_main_keyboard(update.effective_user.id)
    )
    context.user_data.clear()
    return ConversationHandler.END


def load_global_config():
    """Загружает глобальную конфигурацию из файла"""
    default_config = {
        "install_list_vm_ids": []  # Дефолтный пустой список
    }

    try:
        if os.path.exists(CONFIG_FILE):
            with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
                config = json.load(f)

            # Проверяем, что есть все необходимые ключи
            if "install_list_vm_ids" not in config:
                config["install_list_vm_ids"] = []

            return config
        else:
            # Если файла нет, создаем с дефолтными значениями из config.py
            from config import INSTALL_LIST_VM_IDS
            default_config["install_list_vm_ids"] = INSTALL_LIST_VM_IDS.copy()

            # Сохраняем дефолтную конфигурацию
            with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
                json.dump(default_config, f, indent=2, ensure_ascii=False)

            return default_config
    except Exception as e:
        logger.error(f"Ошибка загрузки глобальной конфигурации: {e}")

        # В случае ошибки возвращаем дефолтную конфигурацию
        from config import INSTALL_LIST_VM_IDS
        default_config["install_list_vm_ids"] = INSTALL_LIST_VM_IDS.copy()
        return default_config


def save_global_config(config):
    """Сохраняет глобальную конфигурацию в файл"""
    try:
        # Создаем копию конфига, чтобы не изменять оригинал
        config_to_save = config.copy()

        # Убедимся, что install_list_vm_ids - это список
        if "install_list_vm_ids" in config_to_save:
            if not isinstance(config_to_save["install_list_vm_ids"], list):
                config_to_save["install_list_vm_ids"] = list(config_to_save["install_list_vm_ids"])

        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            json.dump(config_to_save, f, indent=2, ensure_ascii=False)
        return True
    except Exception as e:
        logger.error(f"Ошибка сохранения глобальной конфигурации: {e}")
        return False


def load_vm_ids():
    """Загружает список VM ID из глобальной конфигурации"""
    config = load_global_config()
    return config.get("install_list_vm_ids", [])


def save_vm_ids(vm_ids):
    """Сохраняет список VM ID в глобальную конфигурацию"""
    config = load_global_config()
    config["install_list_vm_ids"] = vm_ids
    return save_global_config(config)


def validate_vm_id(vm_id_str):
    """Проверяет валидность VM ID (должно быть числом)"""
    try:
        vm_id = int(vm_id_str)
        # Проверяем, что VM ID положительное число и не слишком большое
        if vm_id > 0 and vm_id < 10000:
            return True
        return False
    except (ValueError, TypeError):
        return False


# Функции для работы с другими настройками (пример для будущего расширения)
def get_global_config_value(key, default=None):
    """Получает значение из глобальной конфигурации"""
    config = load_global_config()
    return config.get(key, default)


def set_global_config_value(key, value):
    """Устанавливает значение в глобальной конфигурации"""
    config = load_global_config()
    config[key] = value
    return save_global_config(config)


def load_vm_cache():
    """Загружает кэш VM из глобального конфигурационного файла"""
    config = load_global_config()
    return config.get("vm_cache", {})


def save_vm_cache(vm_cache):
    """Сохраняет кэш VM в глобальный конфигурационный файл"""
    config = load_global_config()
    config["vm_cache"] = vm_cache
    return save_global_config(config)


def get_cached_vms(pool_name):
    """
    Получает кэшированный список VM для пула
    ВСЕГДА возвращает кэшированные данные, если они есть
    (обновление только по кнопке)
    """
    vm_cache = load_vm_cache()

    if pool_name in vm_cache:
        pool_data = vm_cache[pool_name]
        vms = pool_data.get('vms', [])

        if vms:
            logger.info(f"Используем кэшированные данные для пула '{pool_name}' ({len(vms)} VM)")
            return vms

    logger.info(f"Кэш для пула '{pool_name}' не найден или пуст")
    return None


def update_vm_cache(pool_name, vms):
    """Обновляет кэш для указанного пула"""
    vm_cache = load_vm_cache()

    vm_cache[pool_name] = {
        'timestamp': datetime.now().isoformat(),
        'vms': vms
    }

    return save_vm_cache(vm_cache)


def clear_vm_cache(pool_name=None):
    """Очищает кэш (полностью или для конкретного пула)"""
    vm_cache = load_vm_cache()

    if pool_name:
        if pool_name in vm_cache:
            del vm_cache[pool_name]
            logger.info(f"Кэш очищен для пула '{pool_name}'")
    else:
        vm_cache.clear()
        logger.info("Весь кэш VM очищен")

    return save_vm_cache(vm_cache)

def get_user_token(user_id):
    """Возвращает токен пользователя по его id из файла .env"""
    env_var_name = f"GIT_TOKEN_{user_id}"
    git_token = os.getenv(env_var_name) if env_var_name else None

    return git_token