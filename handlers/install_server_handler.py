# handlers/install_server_handler.py

import asyncio
import logging

from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import (
    ConversationHandler,
    ContextTypes
)

# Настройки бота
from config import DEFAULT_SERVERS

from bot_utils import (
    check_registered, back_to_main_menu, get_main_keyboard,
    get_nav_keyboard, add_nav_to_keyboard, registered_users, validate_ip, cancel
)

# Настройка логирования
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Константы состояний
IP, INSTALL_TYPE, JOB_ID, VERSION, TEST_IP, TEST_MARK, VIRUS_CHECK_PIPELINE = range(7)
REG_CODE, REG_NAME, REG_TOKEN = range(7, 10)
EDIT_LISTS, SELECT_LIST_TYPE, SELECT_ACTION, EDIT_LIST, SELECT_TASK_PORT = range(10, 15)
CLIENT_IP, CLIENT_PIPELINE = range(15,17)
SUPERSET_IP, SUPERSET_PIPELINE, SUPERSET_INSTALL_TYPE,  SUPERSET_VERSION = range(17, 21)

# Кнопки навигации
BACK_BUTTON = "⬅️ Назад"
MAIN_MENU_BUTTON = "🏠 Главное меню"


async def install_server(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    logger.info(f"🔍 [install_server] User {update.effective_user.id}: начата установка сервера")

    if not check_registered(update.effective_user.id):
        await update.message.reply_text("❌ Вы не зарегистрированы! Введите /start для регистрации.")
        return ConversationHandler.END

    user_id = str(update.effective_user.id)
    servers = registered_users[user_id].get('server_list', DEFAULT_SERVERS.copy())

    if not servers:
        await update.message.reply_text(
            "❌ Ваш список серверов пуст! Используйте /edit_lists чтобы добавить серверы.",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return ConversationHandler.END

    keyboard = [servers[i:i + 2] for i in range(0, len(servers), 2)]
    keyboard.append(["Ввести вручную"])
    keyboard = add_nav_to_keyboard(keyboard, back=False)

    await update.message.reply_text(
        "🔢 Выберите сервер из списка или введите вручную:",
        reply_markup=ReplyKeyboardMarkup(
            keyboard,
            one_time_keyboard=True,
            resize_keyboard=True,
            input_field_placeholder="Выберите сервер"
        )
    )

    logger.info(f"🔍 [install_server] User {update.effective_user.id}: возвращаем состояние IP")
    return IP


async def get_ip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    user_id = update.effective_user.id

    logger.info(f"🔍 [get_ip] User {user_id}: получен текст '{text}'")
    logger.info(f"🔍 [get_ip] User {user_id}: текущий user_data = {context.user_data}")

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        logger.info(f"🔍 [get_ip] User {user_id}: обнаружена кнопка MAIN_MENU_BUTTON")
        context.user_data.clear()
        await back_to_main_menu(update, context)
        return ConversationHandler.END

    if text == BACK_BUTTON:
        logger.info(f"🔍 [get_ip] User {user_id}: обнаружена кнопка BACK_BUTTON")
        return await install_server(update, context)

    # Проверка, является ли текст командой из меню установки
    install_commands = ["Сервер", "Клиент", "Superset", "Лицензия",
                        "Установка точки распространения", "Настройка точки распространения", "Проверка на вирусы"]

    if text in install_commands:
        logger.info(f"🔍 [get_ip] User {user_id}: обнаружена команда меню '{text}', завершаем текущий диалог")

        # Завершаем текущий ConversationHandler
        await cancel(update, context)

        # Запускаем соответствующий обработчик с задержкой
        # Используем задачу, чтобы избежать конфликта состояний
        async def start_new_command():
            await asyncio.sleep(0.1)  # Небольшая задержка
            if text == "Superset":
                from handlers.install_superset_handler import install_superset
                await install_superset(update, context)
            elif text == "Лицензия":
                from handlers.set_license_handler import set_license_start
                await set_license_start(update, context)
            elif text == "Клиент":
                from handlers.install_client_handler import install_client
                await install_client(update, context)
            elif text == "Установка точки распространения":
                context.user_data['current_command'] = 'install_distribution_point'
                await install_server(update, context)
            elif text == "Настройка точки распространения":
                from handlers.setup_executor_handler import setup_executor_start
                await setup_executor_start(update, context)
            elif text == "Проверка на вирусы":
                from handlers.virus_check_handler import virus_check
                await virus_check(update, context)

        # Запускаем в фоне
        asyncio.create_task(start_new_command())

        return ConversationHandler.END  # Завершаем текущий диалог

    if text == "Ввести вручную":
        logger.info(f"🔍 [get_ip] User {user_id}: выбрано 'Ввести вручную'")
        await update.message.reply_text(
            "✍️ Введите IP-адрес сервера:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return IP

    if not validate_ip(text):
        logger.info(f"🔍 [get_ip] User {user_id}: невалидный IP '{text}'")
        await update.message.reply_text(
            "❌ Неверный формат IP! Попробуйте снова:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return IP

    logger.info(f"🔍 [get_ip] User {user_id}: валидный IP '{text}', сохраняем в user_data")
    context.user_data['ip'] = text

    # Выбор метода установки сервера
    reply_keyboard = [["1. Из задачи GitLab", "2. По прямой ссылке из документации"], ["3. Из репозитория"]]
    reply_keyboard = add_nav_to_keyboard(reply_keyboard, back=True)

    await update.message.reply_text(
        "📦 Выберите тип установки:",
        reply_markup=ReplyKeyboardMarkup(
            reply_keyboard,
            one_time_keyboard=True,
            resize_keyboard=True,
            input_field_placeholder="Выберите 1, 2 или 3"
        )
    )
    return INSTALL_TYPE