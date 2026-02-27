import asyncio
import logging
import os
from datetime import datetime
from dotenv import load_dotenv

# Загружаем переменные из .env файла
load_dotenv()

# Получаем переменные
TOKEN = os.getenv('BOT_TOKEN')
REGISTRATION_CODE = os.getenv('REGISTRATION_CODE')

from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ConversationHandler,
    ContextTypes,
    filters
)

# Настройки бота
from config import (
    DEFAULT_SERVERS, ROLES, DEFAULT_ROLE
)

from handlers.clone_and_install_handler import create_clone_and_install_handler
from handlers.install_client_handler import install_client, get_client_ip, get_client_pipeline
from handlers.install_server_handler import install_server, get_ip
from handlers.install_superset_handler import install_superset, get_superset_ip, get_superset_install_type, \
    get_superset_pipeline, get_superset_version

# Импорты из новых модулей
from handlers.proxmox_clone_vm_handler import create_clone_vm_handler
from handlers.proxmox_rollback_vm_handler import create_rollback_vm_handler
from handlers.get_log_handler import create_get_log_handler, get_log
from handlers.virus_check_handler import create_virus_check_handler
from handlers.setup_executor_handler import create_setup_executor_handler
from handlers.install_on_list_handler import create_install_on_list_handler

from bot_utils import (
    check_registered, back_to_main_menu, get_main_keyboard,
    get_nav_keyboard, add_nav_to_keyboard,
    unregister_operation, registered_users, save_users,
    get_active_operations, validate_ip, active_operations,
    load_tasks, save_tasks, cancel, load_vm_ids, validate_vm_id, save_vm_ids, save_token_to_env, get_user_token
)

from bot_utils import (
    get_install_type, get_job_id, get_version
)
from handlers.run_tests_handler import run_test, get_test_ip, get_test_mark
from handlers.set_license_handler import create_set_license_handler

# Настройка логгирования
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Убираем логирование HTTP-запросов с токеном
logging.getLogger("httpx").setLevel(logging.WARNING)


# Константы состояний
IP, INSTALL_TYPE, JOB_ID, VERSION, TEST_IP, TEST_MARK, VIRUS_CHECK_PIPELINE = range(7)
REG_CODE, REG_NAME, REG_TOKEN = range(7, 10)
EDIT_LISTS, SELECT_LIST_TYPE, SELECT_ACTION, EDIT_LIST, SELECT_TASK_PORT = range(10, 15)
CLIENT_IP, CLIENT_PIPELINE = range(15,17)
SUPERSET_IP, SUPERSET_PIPELINE, SUPERSET_INSTALL_TYPE,  SUPERSET_VERSION = range(17, 21)
SET_LICENSE_IP, SET_LICENSE_GROUP, SET_LICENSE_DISTRO = range(21, 24)
SELECT_METHOD, SELECT_MODE, SELECT_VMS, LIST_INSTALL_TYPE, LIST_JOB_ID, LIST_VERSION = range(30, 36)

# Кнопки навигации
BACK_BUTTON = "⬅️ Назад"
MAIN_MENU_BUTTON = "🏠 Главное меню"

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_id = str(update.effective_user.id)

    if user_id in registered_users:
        await update.message.reply_text(
            f"👋 Привет, {registered_users[user_id]['name']}! Я бот для работы с Rudesktop.\n"
            "Выберите команду на клавиатуре:",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return ConversationHandler.END
    else:
        await update.message.reply_text(
            "👋 Добро пожаловать! Для использования бота необходимо зарегистрироваться.\n"
            "Введите регистрационный код:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=False),
                resize_keyboard=True
            )
        )
        return REG_CODE

async def register_code(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    code = update.message.text.strip()

    if code == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)

    if code != REGISTRATION_CODE:
        await update.message.reply_text(
            "❌ Неверный код. Попробуйте снова:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=False),
                resize_keyboard=True
            )
        )
        return REG_CODE

    context.user_data['reg_code'] = code
    await update.message.reply_text(
        "✅ Код принят! Теперь введите ваше имя:",
        reply_markup=ReplyKeyboardMarkup(
            get_nav_keyboard(back=False),
            resize_keyboard=True
        )
    )
    return REG_NAME

async def install_distribution_point(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Обработчик для установки точки распространения"""
    # Устанавливаем специальную команду для точки распространения
    context.user_data['current_command'] = 'install_distribution_point'
    return await install_server(update, context)

# Отдельные функции-входы для установки сервера и точки распространения
async def install_server_entry(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Точка входа для установки сервера"""
    context.user_data['current_command'] = 'install_server'
    return await install_server(update, context)

async def install_distribution_point_entry(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Точка входа для установки точки распространения"""
    context.user_data['current_command'] = 'install_distribution_point'
    return await install_server(update, context)

async def register_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    name = update.message.text.strip()
    user_id = str(update.effective_user.id)

    if name == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)

    if not name:
        await update.message.reply_text(
            "❌ Имя не может быть пустым. Введите ваше имя:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=False),
                resize_keyboard=True
            )
        )
        return REG_NAME

    context.user_data['reg_name'] = name

    await update.message.reply_text(
        "Введите ваш GitLab токен (или нажмите «Пропустить» для перехода):",
        reply_markup=ReplyKeyboardMarkup(
            [["Пропустить"]] + get_nav_keyboard(back=False),
            resize_keyboard=True
        )
    )
    return REG_TOKEN


async def register_token(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    name = context.user_data['reg_name']
    user_id = str(update.effective_user.id)
    token = update.message.text.strip()

    if token == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if token == BACK_BUTTON:
        return await register_name(update, context)
    if token == "Пропустить":
        token = ""

    # Если токен не пустой - записываем в .env
    if token:
        save_token_to_env(user_id, token)

    # Сохраняем пользователя с именем переменной окружения вместо токена
    registered_users[user_id] = {
        "name": name,
        "role": "user",
        "git_token_env": user_id if token else "",  # Сохраняем имя переменной
        "registered_at": datetime.now().isoformat(),
        "server_list": DEFAULT_SERVERS.copy(),
        "client_list": [],
    }

    # Сохраняем пользователей
    save_users(registered_users)

    await update.message.reply_text(
        f"✅ Регистрация успешно завершена, {name}!\n"
        "Теперь вы можете использовать функции бота",
        reply_markup=get_main_keyboard(update.effective_user.id)
    )
    return ConversationHandler.END

async def set_token(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = str(update.effective_user.id)

    if not check_registered(user_id):
        await update.message.reply_text("❌ Вы не зарегистрированы!")
        return

    token = context.args[0] if context.args else None
    if not token:
        await update.message.reply_text("❌ Укажите токен: /set_token <ваш_токен>")
        return

    save_token_to_env(user_id, token)

    # registered_users[user_id]['git_token'] = token
    # save_users(registered_users)
    await update.message.reply_text("✅ Токен успешно сохранен!")

async def stop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_data = context.user_data
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    # Отмена процесса
    process = user_data.get('process')
    if process:
        try:
            process.terminate()
            await asyncio.sleep(1)
            if process.returncode is None:
                process.kill()
            await update.message.reply_text("🛑 Операция прервана!", reply_markup=get_main_keyboard(update.effective_user.id))
        except Exception as e:
            logger.error(f"Ошибка прерывания процесса: {e}")

    # Отмена задачи
    task = user_data.get('task')
    if task and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        await update.message.reply_text("🛑 Операция прервана!", reply_markup=get_main_keyboard(update.effective_user.id))

    # Удаление файла лога
    if 'log_file' in user_data:
        try:
            if os.path.exists(user_data['log_file']):
                os.remove(user_data['log_file'])
        except Exception as e:
            logger.error(f"Ошибка удаления лог-файла: {e}")

    # Удаление операции
    if 'operation_id' in user_data:
        unregister_operation(user_id, user_data['operation_id'])
        del user_data['operation_id']

    # Очистка задачи порта
    if 'task_port' in user_data:
        port = user_data['task_port']
        tasks = load_tasks()
        for task in tasks:
            if task['port'] == port and task['status'] == 'active':
                task['status'] = 'canceled'
        save_tasks(tasks)
        del user_data['task_port']

    user_data.clear()
    return ConversationHandler.END

async def handle_script_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message.text
    chat_id = update.effective_chat.id

    # Обновление деталей активных операций
    user_id = str(update.effective_user.id)
    if user_id in active_operations:
        for op in active_operations[user_id]:
            if op['chat_id'] == chat_id:
                op['details'] += f"\n{message}"

    if len(message) > 4000:
        parts = [message[i:i + 4000] for i in range(0, len(message), 4000)]
        for part in parts:
            await context.bot.send_message(chat_id=chat_id, text=f"`{part}`", parse_mode='Markdown')
    else:
        await context.bot.send_message(chat_id=chat_id, text=f"`{message}`", parse_mode='Markdown')

async def show_token(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = str(update.effective_user.id)

    if not check_registered(user_id):
        await update.message.reply_text("❌ Вы не зарегистрированы!")
        return

    token = get_user_token(user_id)
    if token:
        # Показываем частично скрытый токен для безопасности
        masked_token = token[:4] + '•' * (len(token) - 8) + token[-4:]
        await update.message.reply_text(f"✅ Ваш токен: {masked_token}")
    else:
        await update.message.reply_text("❌ Токен не установлен!")

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    user_id_str = str(user_id)

    if user_id_str not in registered_users:
        help_text = "ℹ️ Доступные команды:\n/start - Начало работы"
    else:
        user_role = registered_users[user_id_str].get('role', DEFAULT_ROLE)
        allowed_commands = ROLES.get(user_role, ROLES[DEFAULT_ROLE])

        help_text = "ℹ️ Доступные команды:\n"
        command_descriptions = {
            'start': 'Начало работы',
            'install': 'Меню установки (Server | Client | Superset | Точка распространения)',
            'install_server': 'Установка сервера Rudesktop',
            'install_client': 'Установка клиента Rudesktop',
            'install_superset': 'Установка Superset',
            'set_license': 'Установка лицензии на сервер',
            'run_test': 'Запуск тестов',
            'get_log': 'Получить логи сервера или клиента',
            'virus_check': 'Проверка артефактов на вирусы',
            'clone_vm': 'Клонирование виртуальной машины',
            'rollback_vm': 'Откат виртуальной машины',
            'clone_and_install': 'Клонирование ВМ и установка сервера',
            'install_on_list': 'Установка сервера на список устройств',
            'edit_lists': 'Управление списками устройств',
            'active_ops': 'Показать активные операции',
            'status_test': 'Статус тестов',
            'stop': 'Прервать операцию',
            'set_token': 'Установить GitLab токен',
            'show_token': 'Показать текущий токен',
            'help': 'Показать эту справку'
        }

        for command in allowed_commands:
            if command in command_descriptions:
                help_text += f"/{command} - {command_descriptions[command]}\n"

    await update.message.reply_text(
        help_text,
        reply_markup=get_main_keyboard(user_id)
    )


async def edit_lists(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not check_registered(update.effective_user.id):
        await update.message.reply_text("❌ Вы не зарегистрированы! Введите /start для регистрации.")
        return ConversationHandler.END

    user_id = str(update.effective_user.id)

    # Проверяем права пользователя
    user_role = registered_users[user_id].get('role', DEFAULT_ROLE)
    is_superadmin = user_role == 'superadmin'  # Только superadmin
    is_admin = user_role in ['admin', 'superadmin']  # Для обычных админов

    # Получаем текущие списки пользователя
    servers = registered_users[user_id].get('server_list', [])
    clients = registered_users[user_id].get('client_list', [])

    # Загружаем глобальный список VM ID (только для superadmin)
    vm_ids = []
    if is_superadmin:
        vm_ids = load_vm_ids()

    # Формируем информацию о текущих списках
    servers_info = "📋 Серверы:\n" + ("\n".join([f"• {ip}" for ip in servers]) if servers else "📭 Пусто")
    clients_info = "📋 Клиенты:\n" + ("\n".join([f"• {ip}" for ip in clients]) if clients else "📭 Пусто")

    # Добавляем информацию о VM ID только если пользователь - superadmin
    vm_ids_info = ""
    if is_superadmin:
        vm_ids_info = "📋 Глобальный список VM ID (для массовой установки):\n" + (
            "\n".join([f"• {vm_id}" for vm_id in vm_ids]) if vm_ids else "📭 Пусто")
        vm_ids_info += "\n\n"

    reply_keyboard = [["Список серверов", "Список клиентов"]]
    if is_superadmin:
        reply_keyboard.append(["Список VM ID"])

    reply_keyboard = add_nav_to_keyboard(reply_keyboard, back=False)

    await update.message.reply_text(
        f"{servers_info}\n\n{clients_info}\n\n{vm_ids_info}📋 Выберите список для редактирования:",
        reply_markup=ReplyKeyboardMarkup(
            reply_keyboard,
            one_time_keyboard=True,
            resize_keyboard=True
        )
    )
    return SELECT_LIST_TYPE


async def select_list_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    user_id = str(update.effective_user.id)

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await edit_lists(update, context)

    # Проверяем права пользователя
    user_role = registered_users[user_id].get('role', DEFAULT_ROLE)
    is_superadmin = user_role == 'superadmin'  # Только superadmin может редактировать VM ID

    # Формируем список доступных вариантов в зависимости от роли
    available_lists = ["Список серверов", "Список клиентов"]
    if is_superadmin:
        available_lists.append("Список VM ID")

    if text not in available_lists:
        # Формируем клавиатуру для повторного выбора
        reply_keyboard = [["Список серверов", "Список клиентов"]]
        if is_superadmin:
            reply_keyboard.append(["Список VM ID"])

        reply_keyboard = add_nav_to_keyboard(reply_keyboard, back=False)

        await update.message.reply_text(
            "❌ Пожалуйста, выберите список из предложенных:",
            reply_markup=ReplyKeyboardMarkup(
                reply_keyboard,
                resize_keyboard=True
            )
        )
        return SELECT_LIST_TYPE

    context.user_data['list_type'] = text

    # Определяем тип списка
    if text == "Список серверов":
        context.user_data['list_key'] = 'server_list'
        context.user_data['list_name'] = "серверов"
        context.user_data['validation'] = 'ip'
        context.user_data['is_global'] = False  # Пользовательский список
        # Получаем текущий список пользователя
        device_list = registered_users[user_id].get('server_list', [])

    elif text == "Список клиентов":
        context.user_data['list_key'] = 'client_list'
        context.user_data['list_name'] = "клиентов"
        context.user_data['validation'] = 'ip'
        context.user_data['is_global'] = False  # Пользовательский список
        # Получаем текущий список пользователя
        device_list = registered_users[user_id].get('client_list', [])

    else:  # Список VM ID
        # Дополнительная проверка на superadmin (на всякий случай)
        if not is_superadmin:
            await update.message.reply_text(
                "❌ У вас нет прав для редактирования этого списка!",
                reply_markup=get_main_keyboard(update.effective_user.id)
            )
            return ConversationHandler.END

        context.user_data['list_key'] = 'vm_ids'
        context.user_data['list_name'] = "VM ID"
        context.user_data['validation'] = 'vm_id'
        context.user_data['is_global'] = True  # Флаг, что это глобальный список
        # Загружаем глобальный список VM ID
        device_list = load_vm_ids()

    # Формируем сообщение с текущим списком
    if device_list:
        list_str = "\n".join([f"• {item}" for item in device_list])
        list_info = f"📋 Текущий список {context.user_data['list_name']}:\n{list_str}\n\n"
    else:
        list_info = f"📭 Список {context.user_data['list_name']} пуст\n\n"

    # Разные тексты кнопок в зависимости от типа списка
    if text == "Список VM ID":
        action_buttons = ["Добавить VM ID", "Удалить VM ID"]
    else:
        action_buttons = ["Добавить устройство", "Удалить устройство"]

    reply_keyboard = [action_buttons]
    reply_keyboard = add_nav_to_keyboard(reply_keyboard, back=True)

    await update.message.reply_text(
        f"{list_info}🔧 Выберите действие:",
        reply_markup=ReplyKeyboardMarkup(
            reply_keyboard,
            one_time_keyboard=True,
            resize_keyboard=True
        )
    )
    return SELECT_ACTION


async def select_action(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    user_id = str(update.effective_user.id)

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await select_list_type(update, context)

    list_type = context.user_data['list_type']
    list_name = context.user_data['list_name']

    # Определяем доступные действия в зависимости от типа списка
    if list_type == "Список VM ID":
        available_actions = ["Добавить VM ID", "Удалить VM ID"]
    else:
        available_actions = ["Добавить устройство", "Удалить устройство"]

    if text not in available_actions:
        # Повторно показываем список и действия
        # Получаем актуальный список
        if context.user_data.get('is_global'):
            device_list = load_vm_ids()
        else:
            if list_type == "Список серверов":
                device_list = registered_users[user_id].get('server_list', [])
            else:
                device_list = registered_users[user_id].get('client_list', [])

        if device_list:
            list_str = "\n".join([f"• {item}" for item in device_list])
            list_info = f"📋 Текущий список {list_name}:\n{list_str}\n\n"
        else:
            list_info = f"📭 Список {list_name} пуст\n\n"

        # Формируем клавиатуру с правильными действиями
        reply_keyboard = [available_actions]
        reply_keyboard = add_nav_to_keyboard(reply_keyboard, back=True)

        await update.message.reply_text(
            f"❌ Пожалуйста, выберите действие из предложенных:\n\n{list_info}",
            reply_markup=ReplyKeyboardMarkup(
                reply_keyboard,
                resize_keyboard=True
            )
        )
        return SELECT_ACTION

    context.user_data['action'] = text

    # Формируем текст запроса в зависимости от типа списка
    if list_type == "Список VM ID":
        if 'Добавить' in text:
            prompt = f"✍️ Введите VM ID для добавления в список {list_type}:"
        else:
            prompt = f"✍️ Введите VM ID для удаления из списка {list_type}:"
    else:
        if 'Добавить' in text:
            prompt = f"✍️ Введите IP-адрес для добавления в {list_type}:"
        else:
            prompt = f"✍️ Введите IP-адрес для удаления из {list_type}:"

    await update.message.reply_text(
        prompt,
        reply_markup=ReplyKeyboardMarkup(
            get_nav_keyboard(back=True),
            resize_keyboard=True
        )
    )
    return EDIT_LIST


async def edit_list_entry(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    user_id = str(update.effective_user.id)

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        # Возвращаемся к выбору действия с показом текущего списка
        list_type = context.user_data['list_type']
        list_name = context.user_data['list_name']

        # Получаем актуальный список
        if context.user_data.get('is_global'):
            device_list = load_vm_ids()
        else:
            if list_type == "Список серверов":
                device_list = registered_users[user_id].get('server_list', [])
            else:
                device_list = registered_users[user_id].get('client_list', [])

        if device_list:
            list_str = "\n".join([f"• {item}" for item in device_list])
            list_info = f"📋 Текущий список {list_name}:\n{list_str}\n\n"
        else:
            list_info = f"📭 Список {list_name} пуст\n\n"

        # Разные тексты кнопок в зависимости от типа списка
        if list_type == "Список VM ID":
            action_buttons = ["Добавить VM ID", "Удалить VM ID"]
        else:
            action_buttons = ["Добавить устройство", "Удалить устройство"]

        reply_keyboard = [action_buttons]
        reply_keyboard = add_nav_to_keyboard(reply_keyboard, back=True)

        await update.message.reply_text(
            f"🔧 Выберите действие для {list_type}:\n\n{list_info}",
            reply_markup=ReplyKeyboardMarkup(
                reply_keyboard,
                one_time_keyboard=True,
                resize_keyboard=True
            )
        )
        return SELECT_ACTION

    action = context.user_data['action']
    list_type = context.user_data['list_type']
    list_name = context.user_data['list_name']
    validation_type = context.user_data.get('validation', 'ip')
    is_global = context.user_data.get('is_global', False)

    # Валидация ввода в зависимости от типа
    if validation_type == 'vm_id':
        if not validate_vm_id(text):
            await update.message.reply_text(
                "❌ VM ID должен быть положительным числом (например: 123)! Попробуйте снова:",
                reply_markup=ReplyKeyboardMarkup(
                    get_nav_keyboard(back=True),
                    resize_keyboard=True
                )
            )
            return EDIT_LIST

        # Преобразуем в число
        try:
            item_id = int(text)
        except ValueError:
            await update.message.reply_text(
                "❌ VM ID должен быть числом! Попробуйте снова:",
                reply_markup=ReplyKeyboardMarkup(
                    get_nav_keyboard(back=True),
                    resize_keyboard=True
                )
            )
            return EDIT_LIST

    else:  # validation_type == 'ip'
        if not validate_ip(text):
            await update.message.reply_text(
                "❌ Неверный формат IP! Попробуйте снова:",
                reply_markup=ReplyKeyboardMarkup(
                    get_nav_keyboard(back=True),
                    resize_keyboard=True
                )
            )
            return EDIT_LIST
        item_id = text  # Для IP оставляем строкой

    # Обработка глобального списка VM ID
    if is_global:
        device_list = load_vm_ids()

        if 'Добавить' in action:
            if item_id in device_list:
                await update.message.reply_text(f"ℹ️ VM ID {item_id} уже есть в списке")
            else:
                device_list.append(item_id)
                if save_vm_ids(device_list):
                    await update.message.reply_text(f"✅ VM ID {item_id} добавлен в {list_type}")
                else:
                    await update.message.reply_text("❌ Ошибка сохранения списка VM ID")
        else:  # Удаление
            if item_id not in device_list:
                await update.message.reply_text(f"ℹ️ VM ID {item_id} отсутствует в списке")
            else:
                device_list.remove(item_id)
                if save_vm_ids(device_list):
                    await update.message.reply_text(f"✅ VM ID {item_id} удален из {list_type}")
                else:
                    await update.message.reply_text("❌ Ошибка сохранения списка VM ID")
    else:
        # Обработка пользовательских списков (старая логика)
        list_key = context.user_data['list_key']

        # Получаем текущий список пользователя
        if user_id not in registered_users:
            await update.message.reply_text("❌ Ошибка: данные пользователя не найдены")
            return ConversationHandler.END

        user_data = registered_users[user_id]
        device_list = user_data.get(list_key, [])

        if 'Добавить' in action:
            if item_id in device_list:
                await update.message.reply_text("ℹ️ Это устройство уже есть в списке")
            else:
                device_list.append(item_id)
                await update.message.reply_text(f"✅ Устройство {item_id} добавлено в {list_type}")
        else:
            if item_id not in device_list:
                await update.message.reply_text("ℹ️ Это устройство отсутствует в списке")
            else:
                device_list.remove(item_id)
                await update.message.reply_text(f"✅ Устройство {item_id} удалено из {list_type}")

        # Сохраняем изменения для пользовательских списков
        user_data[list_key] = device_list
        save_users(registered_users)

    # Показываем обновленный список
    if is_global:
        device_list = load_vm_ids()
    else:
        device_list = registered_users[user_id].get(list_key, [])

    if device_list:
        list_str = "\n".join([f"• {item}" for item in device_list])
        await update.message.reply_text(
            f"📋 Обновленный {list_type}:\n{list_str}",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
    else:
        await update.message.reply_text(
            f"📭 {list_type} теперь пуст",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )

    return ConversationHandler.END

async def active_ops(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not check_registered(update.effective_user.id):
        await update.message.reply_text("❌ Вы не зарегистрированы! Введите /start для регистрации.")
        return

    operations_info = get_active_operations()
    await update.message.reply_text(
        operations_info,
        reply_markup=get_main_keyboard(update.effective_user.id)
    )

def analyze_test_log(log_file_path):
    passed_count = 0
    failed_count = 0
    failed_tests = []

    try:
        if not os.path.exists(log_file_path):
            return 0, 0, [{'error': f"Файл лога не найден: {log_file_path}"}]

        with open(log_file_path, 'r', encoding='utf-8') as file:
            for line in file:
                if '[INFO] Тест PASSED:' in line:
                    passed_count += 1
                elif '[ERROR] Тест FAILED:' in line:
                    failed_count += 1
                    # Извлекаем время и название теста
                    parts = line.strip().split(' ', 3)
                    timestamp = f"{parts[0]} {parts[1]}"
                    test_name = line.split('FAILED:', 1)[1].strip()
                    failed_tests.append({
                        'time': timestamp,
                        'test_name': test_name
                    })
    except Exception as e:
        logger.error(f"Ошибка анализа лог-файла: {e}")
        return 0, 0, [{'error': str(e)}]

    return passed_count, failed_count, failed_tests


async def status_test(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not check_registered(update.effective_user.id):
        await update.message.reply_text("❌ Вы не зарегистрированы! Введите /start для регистрации.")
        return ConversationHandler.END

    # Используем числовой ID для сравнения
    user_id = update.effective_user.id
    tasks = load_tasks()

    # Фильтруем активные задачи пользователя (сравниваем числа)
    active_tasks = [
        t for t in tasks
        if t['user_id'] == user_id and t['status'] == 'active'
    ]

    logger.info(f"Active tasks for user {user_id}: {len(active_tasks)}")

    if not active_tasks:
        await update.message.reply_text("ℹ️ У вас нет активных задач тестирования.", reply_markup=get_main_keyboard(update.effective_user.id))
        return ConversationHandler.END

    # Если активная задача только одна
    if len(active_tasks) == 1:
        task = active_tasks[0]
        log_file_path = task['log_file']
    else:
        # Если несколько активных задач, предлагаем выбрать
        keyboard = []
        for task in active_tasks:
            # Используем порт как идентификатор
            keyboard.append([f"Порт {task['port']}"])

        keyboard = add_nav_to_keyboard(keyboard, back=False)

        await update.message.reply_text(
            "🔢 У вас несколько активных задач. Выберите порт:",
            reply_markup=ReplyKeyboardMarkup(
                keyboard,
                one_time_keyboard=True,
                resize_keyboard=True
            )
        )

        # Сохраняем задачи для последующей обработки
        context.user_data['active_tasks'] = active_tasks
        return SELECT_TASK_PORT

    # Анализ лог-файла
    passed_count, failed_count, failed_tests = analyze_test_log(log_file_path)

    # Формируем сообщение
    if isinstance(failed_tests, list) and failed_tests and 'error' in failed_tests[0]:
        # Обработка ошибки анализа
        await update.message.reply_text(
            f"⚠️ Ошибка при проверке статуса:\n{failed_tests[0]['error']}",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return ConversationHandler.END

    message = (
        f"📊 Текущий статус тестов:\n"
        f"✅ Пройдено тестов: {passed_count}\n"
        f"❌ Упало тестов: {failed_count}\n"
    )

    if failed_count > 0:
        message += "\n🔍 Детальный список упавших тестов:\n"
        for test in failed_tests:
            message += f"⏱ {test['time']} - {test['test_name']}\n"

    await update.message.reply_text(message, reply_markup=get_main_keyboard(update.effective_user.id))
    return ConversationHandler.END

async def handle_task_selection(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await status_test(update, context)

    if not text.startswith("Порт "):
        await update.message.reply_text(
            "❌ Пожалуйста, выберите порт из списка:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return SELECT_TASK_PORT

    try:
        port = int(text.split()[1])
    except (IndexError, ValueError):
        await update.message.reply_text(
            "❌ Неверный формат порта. Выберите из списка:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return SELECT_TASK_PORT

    active_tasks = context.user_data.get('active_tasks', [])
    selected_task = next((t for t in active_tasks if t['port'] == port), None)

    if not selected_task:
        await update.message.reply_text(
            "❌ Задача не найдена. Выберите порт из списка:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return SELECT_TASK_PORT

    log_file_path = selected_task['log_file']

    # Анализ лог-файла
    passed_count, failed_count, failed_tests = analyze_test_log(log_file_path)

    # Формируем сообщение
    if isinstance(failed_tests, list) and failed_tests and 'error' in failed_tests[0]:
        # Обработка ошибки анализа
        await update.message.reply_text(
            f"⚠️ Ошибка при проверке статуса:\n{failed_tests[0]['error']}",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
    else:
        message = (
            f"📊 Статус тестов для порта {port}:\n"
            f"✅ Пройдено тестов: {passed_count}\n"
            f"❌ Упало тестов: {failed_count}\n"
        )

        if failed_count > 0:
            message += "\n🔍 Детальный список упавших тестов:\n"
            for test in failed_tests:
                message += f"⏱ {test['time']} - {test['test_name']}\n"

        await update.message.reply_text(message, reply_markup=get_main_keyboard(update.effective_user.id))

    # Очистка временных данных
    if 'active_tasks' in context.user_data:
        del context.user_data['active_tasks']

    return ConversationHandler.END


async def install_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_registered(update.effective_user.id):
        await update.message.reply_text("❌ Вы не зарегистрированы! Введите /start для регистрации.")
        return None

    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        context.user_data.clear()
        await back_to_main_menu(update, context)
        return ConversationHandler.END

    # Создаем клавиатуру с понятными названиями
    reply_keyboard = [
        ["Сервер", "Клиент"],
        ["Superset", "Лицензия"],
        ["Установка точки распространения"],
        ["Настройка точки распространения"],
        ["Установка сервера на список VM"]
    ]
    reply_keyboard = add_nav_to_keyboard(reply_keyboard, back=False)

    await update.message.reply_text(
        "🔧 Выберите тип установки:",
        reply_markup=ReplyKeyboardMarkup(
            reply_keyboard,
            one_time_keyboard=True,
            resize_keyboard=True
        )
    )
    return None


# Меню для Proxmox
async def proxmox_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_registered(update.effective_user.id):
        await update.message.reply_text("❌ Вы не зарегистрированы! Введите /start для регистрации.")
        return

    reply_keyboard = [
        ["Клонировать", "Откатить"],
        ["Клонировать и установить сервер"]
    ]
    reply_keyboard = add_nav_to_keyboard(reply_keyboard, back=False)

    await update.message.reply_text(
        "🔧 Выберите операцию Proxmox:",
        reply_markup=ReplyKeyboardMarkup(
            reply_keyboard,
            one_time_keyboard=True,
            resize_keyboard=True
        )
    )

# Меню для управления токеном
async def token_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_registered(update.effective_user.id):
        await update.message.reply_text("❌ Вы не зарегистрированы! Введите /start для регистрации.")
        return

    reply_keyboard = [
        ["/set_token", "/show_token"]
    ]
    reply_keyboard = add_nav_to_keyboard(reply_keyboard, back=False)

    await update.message.reply_text(
        "🔑 Управление токеном:",
        reply_markup=ReplyKeyboardMarkup(
            reply_keyboard,
            one_time_keyboard=True,
            resize_keyboard=True
        )
    )


def main() -> None:
    application = Application.builder().token(TOKEN).build()

    # Обработчик регистрации
    reg_conv_handler = ConversationHandler(
        entry_points=[CommandHandler('start', start)],
        states={
            REG_CODE: [MessageHandler(filters.TEXT & ~filters.COMMAND, register_code)],
            REG_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, register_name)],
            REG_TOKEN: [MessageHandler(filters.TEXT & ~filters.COMMAND, register_token)]
        },
        fallbacks=[CommandHandler('cancel', cancel)],
        per_user=True
    )

    # Обработчик установки сервера (объединяет сервер и точку распространения)
    install_server_conv_handler = ConversationHandler(
        entry_points=[
            CommandHandler('install_server', install_server_entry),
            MessageHandler(filters.Regex("^Сервер$"), install_server_entry),
            MessageHandler(filters.Regex("^Установка точки распространения$"), install_distribution_point_entry)
        ],
        states={
            IP: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_ip)],
            INSTALL_TYPE: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_install_type)],
            JOB_ID: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_job_id)],
            VERSION: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_version)]
        },
        fallbacks=[
            CommandHandler('cancel', cancel),
            CommandHandler('stop', stop)
        ],
        per_user=True,
        allow_reentry=True
    )

    # Обработчик установки клиента
    install_client_conv_handler = ConversationHandler(
        entry_points=[
            CommandHandler('install_client', install_client),
            MessageHandler(filters.Regex("^Клиент$"), install_client)
        ],
        states={
            CLIENT_IP: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_client_ip)],
            CLIENT_PIPELINE: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_client_pipeline)]
        },
        fallbacks=[
            CommandHandler('cancel', cancel),
            CommandHandler('stop', stop)
        ],
        per_user=True,
        allow_reentry=True
    )

    # Обработчик установки Superset
    install_superset_conv_handler = ConversationHandler(
        entry_points=[
            CommandHandler('install_superset', install_superset),
            MessageHandler(filters.Regex("^Superset$"), install_superset)
        ],
        states={
            SUPERSET_IP: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_superset_ip)],
            SUPERSET_INSTALL_TYPE: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_superset_install_type)],
            SUPERSET_PIPELINE: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_superset_pipeline)],
            SUPERSET_VERSION: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_superset_version)]
        },
        fallbacks=[
            CommandHandler('cancel', cancel),
            CommandHandler('stop', stop)
        ],
        per_user=True,
        allow_reentry=True
    )

    # Обработчик запуска тестов
    test_conv_handler = ConversationHandler(
        entry_points=[
            CommandHandler('run_test', run_test),
            MessageHandler(filters.Regex("^Тесты$"), run_test)
        ],
        states={
            TEST_IP: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_test_ip)],
            TEST_MARK: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_test_mark)]
        },
        fallbacks=[
            CommandHandler('cancel', cancel),
            CommandHandler('stop', stop)
        ],
        per_user=True,
        allow_reentry=True
    )

    # Обработчик для выбора задачи в status_test
    status_test_handler = ConversationHandler(
        entry_points=[
            CommandHandler('status_test', status_test),
            MessageHandler(filters.Regex("^Статус тестов$"), status_test)
        ],
        states={
            SELECT_TASK_PORT: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_task_selection)]
        },
        fallbacks=[CommandHandler('cancel', cancel)],
        per_user=True
    )

    # Обработчик редактирования списков
    edit_lists_handler = ConversationHandler(
        entry_points=[
            CommandHandler('edit_lists', edit_lists),
            MessageHandler(filters.Regex("^Списки$"), edit_lists)
        ],
        states={
            SELECT_LIST_TYPE: [MessageHandler(filters.TEXT & ~filters.COMMAND, select_list_type)],
            SELECT_ACTION: [MessageHandler(filters.TEXT & ~filters.COMMAND, select_action)],
            EDIT_LIST: [MessageHandler(filters.TEXT & ~filters.COMMAND, edit_list_entry)]
        },
        fallbacks=[CommandHandler('cancel', cancel)],
        per_user=True
    )

    # Обработчик установки на список устройств
    install_on_list_handler = create_install_on_list_handler()

    # Сначала добавляем ВСЕ ConversationHandler
    application.add_handler(reg_conv_handler)
    application.add_handler(install_server_conv_handler)
    application.add_handler(install_client_conv_handler)
    application.add_handler(install_superset_conv_handler)
    application.add_handler(test_conv_handler)
    application.add_handler(edit_lists_handler)
    application.add_handler(status_test_handler)
    application.add_handler(install_on_list_handler)

    # Затем добавляем обработчики из новых модулей
    application.add_handler(create_clone_vm_handler())
    application.add_handler(create_rollback_vm_handler())
    application.add_handler(create_get_log_handler())
    application.add_handler(create_virus_check_handler())
    application.add_handler(create_setup_executor_handler())
    application.add_handler(create_clone_and_install_handler())
    application.add_handler(create_set_license_handler())

    # Добавляем обработчики для текстовых кнопок главного меню
    application.add_handler(MessageHandler(filters.Regex("^Установка$"), install_menu))
    application.add_handler(MessageHandler(filters.Regex("^Proxmox$"), proxmox_menu))
    application.add_handler(MessageHandler(filters.Regex("^Логи$"), get_log))
    application.add_handler(MessageHandler(filters.Regex("^Активные операции$"), active_ops))
    application.add_handler(MessageHandler(filters.Regex("^Статус тестов$"), status_test))
    application.add_handler(MessageHandler(filters.Regex("^Токен$"), token_menu))
    application.add_handler(MessageHandler(filters.Regex("^Справка$"), help_command))

    # Добавляем простые CommandHandler
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("stop", stop))
    application.add_handler(CommandHandler("active_ops", active_ops))
    application.add_handler(CommandHandler("token", token_menu))
    application.add_handler(CommandHandler("set_token", set_token))
    application.add_handler(CommandHandler("show_token", show_token))
    application.add_handler(CommandHandler("install", install_menu))

    # Обработчик для главного меню
    application.add_handler(MessageHandler(filters.Regex(MAIN_MENU_BUTTON), back_to_main_menu))

    # Обработчик для скриптовых сообщений (должен быть ПОСЛЕДНИМ)
    application.add_handler(MessageHandler(
        filters.TEXT & ~filters.COMMAND,
        handle_script_callback
    ))

    application.run_polling()

if __name__ == '__main__':
    main()