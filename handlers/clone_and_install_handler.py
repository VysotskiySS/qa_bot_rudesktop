import asyncio
import logging
import os
import time
from dotenv import load_dotenv

# Загружаем переменные из .env файла
load_dotenv()

# Получаем переменные
TOKEN = os.getenv('BOT_TOKEN')
REMOTE_USER = os.getenv('REMOTE_USER')
PASSWORD = os.getenv('PASSWORD')

from telegram import Update, ReplyKeyboardMarkup, InputFile
from telegram.ext import (
    CommandHandler,
    MessageHandler,
    ConversationHandler,
    ContextTypes,
    filters
)

# Настройки бота
from config import (
    INSTALL_SCRIPT_PATH, VERSIONS, MARKS,
    DEFAULT_ROLE, NODE_NAME, PROXMOX_NODES
)

# Импорты из модулей
from handlers.proxmox_clone_vm_handler import get_vm_in_pool, group_templates, get_pools, get_storages, get_storage_free_space, get_next_id, clone_vm, get_vm_ip_agent, start_vm, create_snapshot

from bot_utils import (
    check_registered, has_permission, back_to_main_menu, get_main_keyboard,
    get_nav_keyboard, add_nav_to_keyboard, register_operation,
    unregister_operation, registered_users, run_script_async, extract_variables_from_log,
    load_tasks, save_tasks, manage_port_assignment, run_set_license_script, get_user_token
)

from scripts.set_hostname import set_remote_hostname

# Настройка логгирования
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Константы состояний
CLONE_AND_INSTALL_START = 100
CLONE_AND_INSTALL_SELECT_NODE = 101
CLONE_AND_INSTALL_SELECT_GROUP = 102
CLONE_AND_INSTALL_SELECT_TEMPLATE = 103
CLONE_AND_INSTALL_SELECT_POOL = 104
CLONE_AND_INSTALL_SELECT_STORAGE = 105
CLONE_AND_INSTALL_STORAGE_SELECTED = 106
CLONE_AND_INSTALL_INSTALL_TYPE = 107
CLONE_AND_INSTALL_JOB_ID = 108
CLONE_AND_INSTALL_VERSION = 109
CLONE_AND_INSTALL_RUN_TESTS = 110
CLONE_AND_INSTALL_TEST_MARK = 111

SET_LICENSE_IP, SET_LICENSE_GROUP, SET_LICENSE_DISTRO = range(200, 203)

# Кнопки навигации
BACK_BUTTON = "⬅️ Назад"
MAIN_MENU_BUTTON = "🏠 Главное меню"


async def clone_and_install_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not check_registered(update.effective_user.id):
        await update.message.reply_text("❌ Вы не зарегистрированы! Введите /start для регистрации.")
        return ConversationHandler.END

    # Проверка прав доступа
    if not has_permission(update.effective_user.id, 'clone_vm'):
        await update.message.reply_text(
            "❌ У вас нет прав для выполнения этой команды!",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return ConversationHandler.END

    # Сбрасываем данные
    reset_clone_and_install_state(context)

    # Проверяем роль пользователя
    user_id = str(update.effective_user.id)
    user_role = registered_users[user_id].get('role', DEFAULT_ROLE)

    # Для всех пользователей устанавливаем узел по умолчанию
    context.user_data['clone_and_install_node'] = NODE_NAME

    # Если пользователь superadmin, предлагаем выбрать узел
    if user_role == "superadmin":
        keyboard = [[node] for node in PROXMOX_NODES]
        keyboard = add_nav_to_keyboard(keyboard, back=False)

        await update.message.reply_text(
            "🖥️ Выберите узел Proxmox для клонирования:",
            reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
        )
        return CLONE_AND_INSTALL_SELECT_NODE
    else:
        # Для обычных пользователей сразу переходим к выбору группы
        return await clone_and_install_continue_after_node(update, context)


async def clone_and_install_continue_after_node(update, context):
    """Продолжение процесса после выбора узла - ВЫБОР ГРУППЫ"""
    try:
        node = context.user_data.get('clone_and_install_node', NODE_NAME)
        templates = await get_vm_in_pool('-Template', node=node)

        if not templates:
            await update.message.reply_text(
                "❌ Нет доступных шаблонов!",
                reply_markup=get_main_keyboard(update.effective_user.id)
            )
            return ConversationHandler.END

        grouped = await group_templates(templates)
        if not grouped:
            await update.message.reply_text(
                "❌ Нет доступных шаблонов!",
                reply_markup=get_main_keyboard(update.effective_user.id)
            )
            return ConversationHandler.END

        pools = await get_pools()
        context.user_data['clone_and_install_data'] = {
            'grouped_templates': grouped,
            'pools': pools
        }

        groups = list(grouped.keys())
        keyboard = [groups[i:i + 2] for i in range(0, len(groups), 2)]
        keyboard = add_nav_to_keyboard(keyboard, back=True)

        await update.message.reply_text(
            f"🏷️ Выберите группу шаблонов (узел {node}):",
            reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
        )
        return CLONE_AND_INSTALL_SELECT_GROUP
    except Exception as e:
        logger.error(f"Ошибка получения шаблонов: {e}")
        await update.message.reply_text(
            "❌ Ошибка получения списка шаблонов!",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return ConversationHandler.END


async def clone_and_install_ask_run_tests(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Спрашиваем, нужно ли запускать тесты после установки"""
    text = update.message.text.strip()

    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await clone_and_install_install_type(update, context)

    # Сохраняем версию или job_id в зависимости от типа установки
    install_type = context.user_data.get('clone_and_install_install_type')
    if install_type == "1":
        if not text.isdigit():
            await update.message.reply_text(
                "❌ Номер pipeline должен быть числом! Попробуйте снова:",
                reply_markup=ReplyKeyboardMarkup(
                    get_nav_keyboard(back=True),
                    resize_keyboard=True
                )
            )
            return CLONE_AND_INSTALL_JOB_ID
        context.user_data['clone_and_install_job_id'] = text
    else:
        if not text:
            await update.message.reply_text(
                "❌ Версия не может быть пустой! Попробуйте снова:",
                reply_markup=ReplyKeyboardMarkup(
                    get_nav_keyboard(back=True),
                    resize_keyboard=True
                )
            )
            return CLONE_AND_INSTALL_VERSION
        context.user_data['clone_and_install_version'] = text

    # Спрашиваем о запуске тестов
    reply_keyboard = [["Да, запустить тесты", "Нет, только установка"]]
    reply_keyboard = add_nav_to_keyboard(reply_keyboard, back=True)

    await update.message.reply_text(
        "🧪 Хотите запустить тесты после установки сервера?",
        reply_markup=ReplyKeyboardMarkup(
            reply_keyboard,
            one_time_keyboard=True,
            resize_keyboard=True
        )
    )
    return CLONE_AND_INSTALL_RUN_TESTS


async def clone_and_install_handle_test_decision(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Обработчик решения о запуске тестов"""
    text = update.message.text.strip()

    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await clone_and_install_ask_run_tests(update, context)

    if text == "Да, запустить тесты":
        # Запрашиваем метку для тестов
        marks_keyboard = [MARKS[i:i + 3] for i in range(0, len(MARKS), 3)]
        marks_keyboard = add_nav_to_keyboard(marks_keyboard, back=True)

        await update.message.reply_text(
            "🏷️ Выберите метку для запуска тестов:",
            reply_markup=ReplyKeyboardMarkup(
                marks_keyboard,
                one_time_keyboard=True,
                resize_keyboard=True
            )
        )
        return CLONE_AND_INSTALL_TEST_MARK
    elif text == "Нет, только установка":
        # Пропускаем тесты и переходим к выполнению
        context.user_data['clone_and_install_run_tests'] = False
        await execute_clone_and_install(update, context)
        return ConversationHandler.END
    else:
        await update.message.reply_text(
            "❌ Пожалуйста, выберите вариант из предложенных:",
            reply_markup=ReplyKeyboardMarkup(
                add_nav_to_keyboard([["Да, запустить тесты", "Нет, только установка"]], back=True),
                resize_keyboard=True
            )
        )
        return CLONE_AND_INSTALL_RUN_TESTS


async def clone_and_install_get_test_mark(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Обработчик выбора метки для тестов"""
    text = update.message.text.strip()

    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await clone_and_install_handle_test_decision(update, context)

    if text not in MARKS:
        await update.message.reply_text(
            "❌ Пожалуйста, выберите метку из предложенных вариантов:",
            reply_markup=ReplyKeyboardMarkup(
                add_nav_to_keyboard([MARKS[i:i + 3] for i in range(0, len(MARKS), 3)], back=True),
                resize_keyboard=True
            )
        )
        return CLONE_AND_INSTALL_TEST_MARK

    context.user_data['clone_and_install_run_tests'] = True
    context.user_data['clone_and_install_test_mark'] = text
    await execute_clone_and_install(update, context)
    return ConversationHandler.END


async def clone_and_install_select_node(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await clone_and_install_start(update, context)

    # Проверяем, что выбранный узел есть в списке
    if text not in PROXMOX_NODES:
        await update.message.reply_text(
            "❌ Пожалуйста, выберите узел из списка:",
            reply_markup=ReplyKeyboardMarkup(
                add_nav_to_keyboard([[node] for node in PROXMOX_NODES], back=True),
                resize_keyboard=True
            )
        )
        return CLONE_AND_INSTALL_SELECT_NODE

    # Сохраняем выбранный узел
    context.user_data['clone_and_install_node'] = text

    # Продолжаем процесс выбора группы
    return await clone_and_install_continue_after_node(update, context)


async def clone_and_install_select_group(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        await back_to_main_menu(update, context)
        return ConversationHandler.END

    if text == BACK_BUTTON:
        user_id = str(update.effective_user.id)
        user_role = registered_users[user_id].get('role', DEFAULT_ROLE)

        if user_role == "superadmin":
            keyboard = [[node] for node in PROXMOX_NODES]
            keyboard = add_nav_to_keyboard(keyboard, back=False)

            await update.message.reply_text(
                "🖥️ Выберите узел Proxmox:",
                reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
            )
            return CLONE_AND_INSTALL_SELECT_NODE
        else:
            return await clone_and_install_start(update, context)

    # Проверяем наличие данных
    if 'clone_and_install_data' not in context.user_data:
        await update.message.reply_text("❌ Данные устарели. Начинаем заново...")
        return await clone_and_install_start(update, context)

    grouped = context.user_data['clone_and_install_data']['grouped_templates']
    if text not in grouped:
        await update.message.reply_text(
            "❌ Пожалуйста, выберите группу из списка:",
            reply_markup=ReplyKeyboardMarkup(
                add_nav_to_keyboard([[group] for group in grouped.keys()], back=True),
                resize_keyboard=True
            )
        )
        return CLONE_AND_INSTALL_SELECT_GROUP

    # Сохраняем выбранную группу
    context.user_data['clone_and_install_group'] = text
    templates = grouped[text]

    # Создаем клавиатуру с шаблонами
    keyboard = [[t['name']] for t in templates]
    keyboard = add_nav_to_keyboard(keyboard, back=True)

    await update.message.reply_text(
        "🖼️ Выберите шаблон:",
        reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
    )
    return CLONE_AND_INSTALL_SELECT_TEMPLATE


async def clone_and_install_select_template(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        await back_to_main_menu(update, context)
        return ConversationHandler.END

    if text == BACK_BUTTON:
        if 'clone_and_install_data' in context.user_data:
            grouped = context.user_data['clone_and_install_data']['grouped_templates']
            groups = list(grouped.keys())
            keyboard = [groups[i:i + 2] for i in range(0, len(groups), 2)]
            keyboard = add_nav_to_keyboard(keyboard, back=True)

            await update.message.reply_text(
                "🏷️ Выберите группу шаблонов:",
                reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
            )
            return CLONE_AND_INSTALL_SELECT_GROUP
        else:
            await update.message.reply_text("❌ Данные устарели. Начинаем заново...")
            return await clone_and_install_start(update, context)

    # Проверяем наличие данных
    if 'clone_and_install_data' not in context.user_data or 'clone_and_install_group' not in context.user_data:
        await update.message.reply_text("❌ Данные устарели. Начинаем заново...")
        return await clone_and_install_start(update, context)

    grouped = context.user_data['clone_and_install_data']['grouped_templates']
    selected_group = context.user_data['clone_and_install_group']

    if text not in [t['name'] for t in grouped[selected_group]]:
        await update.message.reply_text("❌ Пожалуйста, выберите шаблон из списка:")
        return CLONE_AND_INSTALL_SELECT_TEMPLATE

    # Сохраняем выбранный шаблон
    context.user_data['clone_and_install_template'] = text

    # Создаем клавиатуру с пулами
    pools = context.user_data['clone_and_install_data']['pools']
    keyboard = [pools[i:i + 2] for i in range(0, len(pools), 2)]
    keyboard = add_nav_to_keyboard(keyboard, back=True)

    await update.message.reply_text(
        "🏊 Выберите пул:",
        reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
    )
    return CLONE_AND_INSTALL_SELECT_POOL


async def clone_and_install_select_pool(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        await back_to_main_menu(update, context)
        return ConversationHandler.END

    if text == BACK_BUTTON:
        if 'clone_and_install_data' in context.user_data and 'clone_and_install_group' in context.user_data:
            grouped = context.user_data['clone_and_install_data']['grouped_templates']
            selected_group = context.user_data['clone_and_install_group']
            templates = grouped[selected_group]

            keyboard = [[t['name']] for t in templates]
            keyboard = add_nav_to_keyboard(keyboard, back=True)

            await update.message.reply_text(
                "🖼️ Выберите шаблон:",
                reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
            )
            return CLONE_AND_INSTALL_SELECT_TEMPLATE
        else:
            await update.message.reply_text("❌ Данные устарели. Начинаем заново...")
            return await clone_and_install_start(update, context)

    # Проверяем наличие данных
    if 'clone_and_install_data' not in context.user_data or 'clone_and_install_template' not in context.user_data:
        await update.message.reply_text("❌ Данные устарели. Начинаем заново...")
        return await clone_and_install_start(update, context)

    pools = context.user_data['clone_and_install_data']['pools']
    if text not in pools:
        await update.message.reply_text("❌ Пожалуйста, выберите пул из списка:")
        return CLONE_AND_INSTALL_SELECT_POOL

    # Сохраняем выбранный пул
    context.user_data['clone_and_install_pool'] = text

    # Переходим к выбору хранилища
    await update.message.reply_text(
        f"⏳ Ожидайте загрузки информации о доступных дисках...",
        reply_markup=ReplyKeyboardMarkup(get_nav_keyboard(back=True), resize_keyboard=True)
    )
    return await clone_and_install_select_storage(update, context)


async def clone_and_install_select_storage(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        await back_to_main_menu(update, context)
        return ConversationHandler.END

    if text == BACK_BUTTON:
        return await clone_and_install_select_pool(update, context)

    # Проверяем роль пользователя
    user_id = str(update.effective_user.id)
    user_role = registered_users[user_id].get('role', DEFAULT_ROLE)

    if user_role == "superadmin":
        # Получаем список хранилищ для выбранного узла
        node = context.user_data['clone_and_install_node']
        storages = await get_storages(node)

        if not storages:
            await update.message.reply_text(
                f"❌ На узле {node} нет доступных хранилищ!",
                reply_markup=ReplyKeyboardMarkup(get_nav_keyboard(back=True), resize_keyboard=True)
            )
            return CLONE_AND_INSTALL_SELECT_NODE

        # Формируем информацию о свободном месте
        storage_info = []
        for storage in storages:
            free_space = await get_storage_free_space(storage, node)
            if free_space is not None:
                free_gb = free_space / (1024 ** 3)
                storage_info.append(f"{storage}: {free_gb:.2f} ГБ свободно")
            else:
                storage_info.append(f"{storage}: недоступно")

        keyboard = [[info] for info in storage_info]
        keyboard.append(["Автоматический выбор"])
        keyboard = add_nav_to_keyboard(keyboard, back=True)

        await update.message.reply_text(
            "💾 Выберите хранилище для новой ВМ:",
            reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
        )

        context.user_data['clone_and_install_storage_options'] = storages
    else:
        # Для обычных пользователей используем стандартные хранилища
        storage_options = ["nvmez2-data", "nvmez-data"]
        storage_info = []

        for storage in storage_options:
            free_space = await get_storage_free_space(storage, NODE_NAME)
            if free_space is not None:
                free_gb = free_space / (1024 ** 3)
                storage_info.append(f"{storage}: {free_gb:.2f} ГБ свободно")
            else:
                storage_info.append(f"{storage}: недоступно")

        keyboard = [[info] for info in storage_info]
        keyboard.append(["Автоматический выбор"])
        keyboard = add_nav_to_keyboard(keyboard, back=True)

        await update.message.reply_text(
            "💾 Выберите хранилище для новой ВМ:",
            reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
        )

        context.user_data['clone_and_install_storage_options'] = storage_options

    # ИСПРАВЛЕНИЕ: возвращаем правильное состояние
    return CLONE_AND_INSTALL_STORAGE_SELECTED


async def clone_and_install_storage_selected(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        await back_to_main_menu(update, context)
        return ConversationHandler.END

    if text == BACK_BUTTON:
        return await clone_and_install_select_storage(update, context)

    # Проверяем, выбран ли автоматический режим
    if text == "Автоматический выбор":
        context.user_data['clone_and_install_storage'] = None
    else:
        # Извлекаем имя хранилища из текста (до двоеточия)
        selected_storage = text.split(':')[0].strip()
        storage_options = context.user_data.get('clone_and_install_storage_options', [])

        if selected_storage not in storage_options:
            await update.message.reply_text("❌ Пожалуйста, выберите хранилище из списка:")
            return CLONE_AND_INSTALL_SELECT_STORAGE

        context.user_data['clone_and_install_storage'] = selected_storage

    # Теперь переходим к выбору метода установки
    reply_keyboard = [["1. Из задачи GitLab", "2. По прямой ссылке из документации"], ["3. Из репозитория"]]
    reply_keyboard = add_nav_to_keyboard(reply_keyboard, back=True)

    await update.message.reply_text(
        "📦 Выберите тип установки сервера:",
        reply_markup=ReplyKeyboardMarkup(
            reply_keyboard,
            one_time_keyboard=True,
            resize_keyboard=True,
            input_field_placeholder="Выберите 1, 2 или 3"
        )
    )
    return CLONE_AND_INSTALL_INSTALL_TYPE


async def clone_and_install_install_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await clone_and_install_storage_selected(update, context)

    choice = text[0]
    context.user_data['clone_and_install_install_type'] = choice

    if choice == "1":
        # Проверяем наличие токена
        user_id_str = str(update.effective_user.id)
        git_token = get_user_token(user_id_str)
        # git_token = registered_users.get(user_id_str, {}).get('git_token', '')

        if not git_token:
            await update.message.reply_text(
                "❌ У вас не установлен GitLab токен!\n"
                "Используйте /set_token <ваш_токен>",
                reply_markup=get_main_keyboard(update.effective_user.id)
            )
            return ConversationHandler.END

        await update.message.reply_text(
            "🔢 Введите номер Pipeline для установки:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return CLONE_AND_INSTALL_JOB_ID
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
        return CLONE_AND_INSTALL_VERSION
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
        return CLONE_AND_INSTALL_VERSION


async def clone_and_install_job_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await clone_and_install_install_type(update, context)

    if not text.isdigit():
        await update.message.reply_text(
            "❌ Номер pipeline должен быть числом! Попробуйте снова:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return CLONE_AND_INSTALL_JOB_ID

    context.user_data['clone_and_install_job_id'] = text
    await execute_clone_and_install(update, context)
    return ConversationHandler.END


async def clone_and_install_version(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await clone_and_install_install_type(update, context)

    if not text:
        await update.message.reply_text(
            "❌ Версия не может быть пустой! Попробуйте снова:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return CLONE_AND_INSTALL_VERSION

    context.user_data['clone_and_install_version'] = text
    await execute_clone_and_install(update, context)
    return ConversationHandler.END


async def clone_and_install_run_tests(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Спрашиваем, нужно ли запускать тесты после установки"""
    text = update.message.text.strip()

    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await clone_and_install_install_type(update, context)

    # Сохраняем выбранную версию или job_id
    if 'clone_and_install_job_id' not in context.user_data and 'clone_and_install_version' not in context.user_data:
        if text.isdigit():
            context.user_data['clone_and_install_job_id'] = text
        else:
            context.user_data['clone_and_install_version'] = text

    # Спрашиваем о запуске тестов
    reply_keyboard = [["Да", "Нет"]]
    reply_keyboard = add_nav_to_keyboard(reply_keyboard, back=True)

    await update.message.reply_text(
        "🧪 Хотите запустить тесты после установки сервера?",
        reply_markup=ReplyKeyboardMarkup(
            reply_keyboard,
            one_time_keyboard=True,
            resize_keyboard=True
        )
    )
    return CLONE_AND_INSTALL_RUN_TESTS


async def execute_clone_and_install(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Собираем все данные для клонирования
    node = context.user_data.get('clone_and_install_node', NODE_NAME)
    group = context.user_data.get('clone_and_install_group')
    template_name = context.user_data.get('clone_and_install_template')
    pool = context.user_data.get('clone_and_install_pool')
    storage = context.user_data.get('clone_and_install_storage')

    # Собираем данные для установки
    install_type = context.user_data.get('clone_and_install_install_type')
    job_id = context.user_data.get('clone_and_install_job_id')
    version = context.user_data.get('clone_and_install_version')

    # Проверяем, что все данные есть
    if not all([group, template_name, pool, install_type]):
        await update.message.reply_text(
            "❌ Не все параметры выбраны! Начинаем заново...",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return

    # Находим ID выбранного шаблона
    template_id = None
    grouped = context.user_data['clone_and_install_data']['grouped_templates']
    for template in grouped[group]:
        if template['name'] == template_name:
            template_id = template['vmid']
            break

    if not template_id:
        await update.message.reply_text("❌ Ошибка: шаблон не найден!")
        return

    # Генерируем новое имя машины
    new_name = template_name.replace('template-', f'{pool.lower()}-', 1)

    # Получаем новый ID для виртуальной машины
    new_vm_id = await get_next_id()
    logger.info(f"[DEBUG] Получен ID для новой ВМ: {new_vm_id}")
    if new_vm_id is None:
        await update.message.reply_text("❌ Не удалось получить ID для новой виртуальной машины!")
        return

    # Информация о выборе хранилища
    storage_info = "автоматически" if storage is None else storage

    await update.message.reply_text(
        f"🚀 Начинаю клонирование...\n"
        f"📦 Шаблон: {template_name}\n"
        f"🏷️ Новое имя: {new_name}\n"
        f"🏊 Пул: {pool}\n"
        f"💾 Хранилище: {storage_info}\n"
        f"🔢 ID новой ВМ: {new_vm_id}\n"
        f"🖥️ Узел: {node}",
        reply_markup=ReplyKeyboardMarkup(get_nav_keyboard(back=True), resize_keyboard=True)
    )

    # Выполняем клонирование
    result = await clone_vm(
        vm_id=template_id,
        newid=new_vm_id,
        name=new_name,
        pool=pool,
        target=node,
        storage=storage
    )

    logger.info(f"[DEBUG] Результат клонирования: {result}")

    if result is not None:
        # Ожидание завершения клонирования
        await update.message.reply_text("⏳ Ожидаю завершения клонирования...")
        await asyncio.sleep(100)

        await update.message.reply_text("⏳ Создаю снапшот и запускаю ВМ...")
        await create_snapshot(new_vm_id)
        await asyncio.sleep(30)
        await start_vm(new_vm_id)
        await asyncio.sleep(60)

        # Получаем IP
        ip_vm = await get_vm_ip_agent(new_vm_id)

        if ip_vm:
            await update.message.reply_text(
                f"✅ ВМ успешно клонирована и запущена!\n"
                f"ID новой машины: {new_vm_id}\n"
                f"IP: {ip_vm}\n"
                f"🔄 Приступаю к установке сервера..."
            )

            # Меняем HOSTNAME
            set_remote_hostname(REMOTE_USER, ip_vm, PASSWORD, new_name)

            context.user_data['template_name'] = template_name.replace('template-', '')
            logger.info(f"Сохранен license_template_name: {context.user_data['template_name']}")

            # Теперь запускаем установку на полученном IP
            await execute_install_after_clone(update, context, ip_vm, install_type, job_id, version)
        else:
            await update.message.reply_text(
                "❌ Не удалось получить IP адрес новой ВМ!",
                reply_markup=get_main_keyboard(update.effective_user.id)
            )
    else:
        await update.message.reply_text(
            "❌ Ошибка при клонировании ВМ!",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )

    # Очищаем данные после завершения
    reset_clone_and_install_state(context)


async def execute_install_after_clone(update: Update, context: ContextTypes.DEFAULT_TYPE, ip: str, install_type: str = None, job_id: str = None, version: str = None):
    """Запуск установки сервера после успешного клонирования с возможностью запуска тестов"""
    user_data = context.user_data
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    # Если параметры переданы напрямую, сохраняем их в user_data
    if install_type is not None:
        user_data['clone_and_install_install_type'] = install_type
    if job_id is not None:
        user_data['clone_and_install_job_id'] = job_id
    if version is not None:
        user_data['clone_and_install_version'] = version

    # Получаем параметры установки (теперь они могут быть из аргументов или из user_data)
    install_type = user_data.get('clone_and_install_install_type')
    job_id = user_data.get('clone_and_install_job_id')
    version = user_data.get('clone_and_install_version')
    run_tests = user_data.get('clone_and_install_run_tests', False)
    test_mark = user_data.get('clone_and_install_test_mark')

    # Остальной код без изменений...
    # Генерация уникального имени файла лога
    timestamp = int(time.time())
    log_file = f"server_install_{user_id}_{timestamp}.log"
    user_data['log_file'] = log_file

    # Формируем аргументы для скрипта установки
    args = [ip, "--telegram-chat-id", str(chat_id), "--log-file", log_file, "--bot-token", TOKEN]

    if install_type == "1":
        user_id_str = str(update.effective_user.id)
        git_token = get_user_token(user_id_str)
        # git_token = registered_users.get(user_id_str, {}).get('git_token', '')
        args.extend(["--job-id", job_id, "--git-user-token", git_token])
        source_info = f"из pipeline #{job_id}"
    elif install_type == "2":
        args.extend(["--version", version])
        source_info = f"версии {version} (прямая ссылка)"
    else:  # install_type == "3"
        args.extend(["--version", version, "--install-method", "repo"])
        source_info = f"версии {version} (из репозитория)"

    # Регистрация операции
    operation_id = register_operation(
        user_id,
        "Установка сервера после клонирования",
        f"Сервер: {ip}, Источник: {source_info}",
        chat_id,
        log_file=log_file
    )
    user_data['operation_id'] = operation_id

    test_info = " с последующим запуском тестов" if run_tests else ""
    await update.message.reply_text(
        f"🚀 Начинаю установку сервера на {ip}{test_info}...\n"
        f"⚙️ Установка {source_info}\n"
        "⏳ Ожидайте завершения...",
        reply_markup=ReplyKeyboardMarkup(
            get_nav_keyboard(back=True),
            resize_keyboard=True
        )
    )

    # Запуск в фоне с передачей информации о тестах
    task = asyncio.create_task(
        run_install_after_clone_task(update, context, args, ip, source_info, run_tests, test_mark)
    )
    user_data['task'] = task


async def run_install_after_clone_task(update, context, args, ip, source_info, run_tests=False, test_mark=None):
    """Фоновая задача установки после клонирования с возможным запуском тестов"""
    user_data = context.user_data
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    log_file = user_data['log_file']

    try:
        returncode, stdout, stderr = await run_script_async(
            INSTALL_SCRIPT_PATH,
            args,
            user_data
        )

        if returncode == 0:
            # Установка успешна

            # Извлекаем переменные из лог-файла
            os_name, port = extract_variables_from_log(log_file)

            success_message = (
                f"✅ Установка завершена успешно!\n"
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
                        caption=success_message,
                        reply_markup=get_main_keyboard(update.effective_user.id)
                    )
            else:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=success_message,
                    reply_markup=get_main_keyboard(update.effective_user.id)
                )

            # Установка лицензии
            template_name = user_data.get('template_name', '')
            if template_name:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=f"🔑 Устанавливаю лицензию для шаблона: {template_name}",
                    reply_markup=get_main_keyboard(update.effective_user.id)
                )

                license_success = await run_set_license_script(ip, template_name, update, context)

                if license_success:
                    await context.bot.send_message(
                        chat_id=chat_id,
                        text=f"✅ Лицензия для {template_name} установлена успешно!",
                        reply_markup=get_main_keyboard(update.effective_user.id)
                    )
                else:
                    await context.bot.send_message(
                        chat_id=chat_id,
                        text=f"❌ Не удалось установить лицензию для {template_name}",
                        reply_markup=get_main_keyboard(update.effective_user.id)
                    )
            else:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=f"⚠️ Не удалось определить шаблон для установки лицензии",
                    reply_markup=get_main_keyboard(update.effective_user.id)
                )

            # Если нужно запустить тесты
            if run_tests and test_mark:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=f"🧪 Запускаю тесты с меткой '{test_mark}' на сервере {ip}...",
                    reply_markup=get_main_keyboard(update.effective_user.id)
                )

                # Запускаем тесты
                await run_tests_after_install(update, context, ip, test_mark)
            else:
                # Завершаем процесс
                await context.bot.send_message(
                    chat_id=chat_id,
                    text="✅ Процесс клонирования и установки завершен!",
                    reply_markup=get_main_keyboard(update.effective_user.id)
                )

        else:
            error_msg = stderr or stdout or "Ошибка выполнения скрипта"
            # Отправка лога при ошибке
            if os.path.exists(log_file):
                with open(log_file, 'rb') as log:
                    await context.bot.send_document(
                        chat_id=chat_id,
                        document=InputFile(log),
                        caption=(
                            f"❌ Ошибка установки сервера!\n"
                            f"Сервер: {ip}\n"
                            f"Источник: {source_info}\n"
                            f"Код ошибки: {returncode}"
                        ),
                        reply_markup=get_main_keyboard(update.effective_user.id)
                    )
            else:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=(
                        f"❌ Ошибка установки сервера!\n"
                        f"Сервер: {ip}\n"
                        f"Источник: {source_info}\n"
                        f"Код ошибки: {returncode}\n"
                        f"Ошибка: {error_msg[-500:]}"
                    ),
                    reply_markup=get_main_keyboard(update.effective_user.id)
                )

    except Exception as e:
        logger.error(f"Ошибка установки сервера: {str(e)}")
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"⚠️ Произошла ошибка при установке сервера: {str(e)}",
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
        if 'operation_id' in user_data:
            unregister_operation(user_id, user_data['operation_id'])
            del user_data['operation_id']

        # Очистка временных данных
        for key in ['log_file', 'task']:
            if key in user_data:
                del user_data[key]

async def run_tests_after_install(update, context, ip, mark):
    """Запуск тестов после успешной установки сервера"""
    user_data = context.user_data
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    user_name = registered_users.get(str(user_id), {}).get('name', f"User-{user_id}")

    # Получаем токен пользователя
    user_id_str = str(user_id)
    git_token = get_user_token(user_id_str)
    # git_token = registered_users.get(user_id_str, {}).get('git_token', '')

    if not git_token:
        await context.bot.send_message(
            chat_id=chat_id,
            text="❌ Для запуска тестов требуется GitLab токен! Тесты не будут запущены.",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return

    # Управление портом и задачей
    log_file_template = f"/var/tmp/web_$PORT/pytest.log"
    port, task = manage_port_assignment(
        user_id=user_id,
        user_name=user_name,
        log_file_template=log_file_template
    )

    log_file = task['log_file']
    user_data['task_port'] = port

    # Регистрация операции тестирования
    operation_id = register_operation(
        user_id,
        "Тестирование после установки",
        f"Сервер: {ip}, Метка: {mark}, Лог: {log_file}",
        chat_id,
        log_file=log_file
    )
    user_data['test_operation_id'] = operation_id

    try:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        test_script_path = os.path.join(script_dir, "scripts", "run_tests.sh")

        args = [
            "--ip", ip,
            "--mark", mark,
            "--telegram-chat-id", str(chat_id),
            "--log-file", log_file,
            "--port", str(port),
            "--target-dir", f"/var/tmp/web_{port}",
            "--git-user-token", git_token
        ]

        returncode, stdout, stderr = await run_script_async(
            test_script_path,
            args,
            user_data
        )

        if returncode == 0:
            # Отправка лога при успешном тестировании
            if os.path.exists(log_file):
                with open(log_file, 'rb') as log:
                    await context.bot.send_document(
                        chat_id=chat_id,
                        document=InputFile(log),
                        caption=(
                            f"✅ Тесты успешно завершены!\n"
                            f"Сервер: {ip}\n"
                            f"Метка: {mark}\n"
                        ),
                        reply_markup=get_main_keyboard(update.effective_user.id)
                    )
            else:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=(
                        f"✅ Тесты успешно завершены!\n"
                        f"Сервер: {ip}\n"
                        f"Метка: {mark}\n"
                    ),
                    reply_markup=get_main_keyboard(update.effective_user.id)
                )
        else:
            error_msg = stderr or stdout or "Ошибка выполнения тестов"
            # Отправка лога при ошибке
            if os.path.exists(log_file):
                with open(log_file, 'rb') as log:
                    await context.bot.send_document(
                        chat_id=chat_id,
                        document=InputFile(log),
                        caption=(
                            f"❌ Ошибка выполнения тестов!\n"
                            f"Сервер: {ip}\n"
                            f"Метка: {mark}\n"
                            f"Код ошибки: {returncode}"
                        ),
                        reply_markup=get_main_keyboard(update.effective_user.id)
                    )
            else:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=(
                        f"❌ Ошибка выполнения тестов!\n"
                        f"Код: {returncode}\n"
                        f"Ошибка: {error_msg[-500:]}"
                    ),
                    reply_markup=get_main_keyboard(update.effective_user.id)
                )

    except Exception as e:
        logger.error(f"Ошибка выполнения тестов: {str(e)}", exc_info=True)
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"⚠️ Ошибка при запуске тестов:\n{str(e)}",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
    finally:
        # Удаление файла лога после завершения
        try:
            if os.path.exists(log_file):
                os.remove(log_file)
        except Exception as e:
            logger.error(f"Ошибка удаления лог-файла: {e}")

        # Удаление операции тестирования
        if 'test_operation_id' in user_data:
            unregister_operation(user_id, user_data['test_operation_id'])
            del user_data['test_operation_id']

        # Помечаем задачу как завершенную
        if 'task_port' in user_data:
            port = user_data['task_port']
            tasks = load_tasks()
            for task_item in tasks:
                if task_item['port'] == port and task_item['status'] == 'active':
                    task_item['status'] = 'completed'
                    save_tasks(tasks)
                    break
            del user_data['task_port']

def reset_clone_and_install_state(context):
    """Сбрасывает состояние клонирования и установки"""
    keys_to_remove = [
        'clone_and_install_node', 'clone_and_install_group', 'clone_and_install_template',
        'clone_and_install_pool', 'clone_and_install_storage', 'clone_and_install_data',
        'clone_and_install_storage_options', 'clone_and_install_install_type',
        'clone_and_install_job_id', 'clone_and_install_version',
        'clone_and_install_run_tests', 'clone_and_install_test_mark',
        'test_operation_id'
    ]
    for key in keys_to_remove:
        if key in context.user_data:
            del context.user_data[key]


def create_clone_and_install_handler():
    """Создает и возвращает обработчик для клонирования и установки"""
    return ConversationHandler(
        entry_points=[
            CommandHandler('clone_and_install', clone_and_install_start),
            MessageHandler(filters.Regex("^Клонировать и установить сервер$"), clone_and_install_start)
        ],
        states={
            CLONE_AND_INSTALL_SELECT_NODE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, clone_and_install_select_node)],
            CLONE_AND_INSTALL_SELECT_GROUP: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, clone_and_install_select_group)],
            CLONE_AND_INSTALL_SELECT_TEMPLATE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, clone_and_install_select_template)],
            CLONE_AND_INSTALL_SELECT_POOL: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, clone_and_install_select_pool)],
            CLONE_AND_INSTALL_SELECT_STORAGE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, clone_and_install_select_storage)],
            CLONE_AND_INSTALL_STORAGE_SELECTED: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, clone_and_install_storage_selected)],
            CLONE_AND_INSTALL_INSTALL_TYPE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, clone_and_install_install_type)],
            CLONE_AND_INSTALL_JOB_ID: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, clone_and_install_ask_run_tests)],
            CLONE_AND_INSTALL_VERSION: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, clone_and_install_ask_run_tests)],
            CLONE_AND_INSTALL_RUN_TESTS: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, clone_and_install_handle_test_decision)],
            CLONE_AND_INSTALL_TEST_MARK: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, clone_and_install_get_test_mark)]
        },
        fallbacks=[
            CommandHandler('cancel', back_to_main_menu),
            CommandHandler('stop', back_to_main_menu)
        ],
        per_user=True,
        allow_reentry=True
    )
