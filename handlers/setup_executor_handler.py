# handlers/setup_executor_handler.py

import asyncio
import logging
import os
import time

from dotenv import load_dotenv
from telegram import Update, ReplyKeyboardMarkup, InputFile
from telegram.ext import ConversationHandler, ContextTypes, MessageHandler, CommandHandler, filters

from config import SETUP_EXECUTOR_SCRIPT_PATH
from bot_utils import (
    check_registered, get_main_keyboard, get_nav_keyboard, add_nav_to_keyboard,
    registered_users, validate_ip, run_script_async, register_operation,
    unregister_operation, get_user_devices, back_to_main_menu
)

# Загружаем переменные из .env файла
load_dotenv()

# Получаем переменные
TOKEN = os.getenv('BOT_TOKEN')

# Настройка логгирования
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Состояния для настройки исполнителя
SETUP_SERVER_IP, SETUP_EXECUTER_IP = range(100, 102)

# Кнопки навигации
BACK_BUTTON = "⬅️ Назад"
MAIN_MENU_BUTTON = "🏠 Главное меню"


async def setup_executor_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Начало процесса настройки точки распространения"""
    if not check_registered(update.effective_user.id):
        await update.message.reply_text("❌ Вы не зарегистрированы! Введите /start для регистрации.")
        return ConversationHandler.END

    # Сразу переходим к выбору сервера
    return await get_setup_server_ip(update, context)


async def get_setup_server_ip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Получение IP сервера для настройки"""
    user_id = str(update.effective_user.id)
    servers = get_user_devices(user_id, "server")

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
        "🖥️ Выберите сервер из списка или введите вручную:",
        reply_markup=ReplyKeyboardMarkup(
            keyboard,
            one_time_keyboard=True,
            resize_keyboard=True,
            input_field_placeholder="Выберите сервер"
        )
    )
    return SETUP_SERVER_IP


async def handle_setup_server_ip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Обработка выбора IP сервера"""
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        context.user_data.clear()
        from main import back_to_main_menu
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await setup_executor_start(update, context)

    if text == "Ввести вручную":
        await update.message.reply_text(
            "✍️ Введите IP-адрес сервера:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return SETUP_SERVER_IP

    if not validate_ip(text):
        await update.message.reply_text(
            "❌ Неверный формат IP! Попробуйте снова:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return SETUP_SERVER_IP

    context.user_data['setup_server_ip'] = text
    return await get_setup_executer_ip(update, context)


async def get_setup_executer_ip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Получение IP точки распространения для настройки"""
    user_id = str(update.effective_user.id)
    servers = get_user_devices(user_id, "server")

    if not servers:
        await update.message.reply_text(
            "❌ Ваш список клиентов пуст! Используйте /edit_lists чтобы добавить клиентов.",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return ConversationHandler.END

    keyboard = [servers[i:i + 2] for i in range(0, len(servers), 2)]
    keyboard.append(["Ввести вручную"])
    keyboard = add_nav_to_keyboard(keyboard, back=True)

    await update.message.reply_text(
        "💻 Выберите точку распространения из списка или введите вручную:",
        reply_markup=ReplyKeyboardMarkup(
            keyboard,
            one_time_keyboard=True,
            resize_keyboard=True,
            input_field_placeholder="Выберите точку распространения"
        )
    )
    return SETUP_EXECUTER_IP


async def handle_setup_executer_ip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Обработка выбора IP точки распространения"""
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        context.user_data.clear()
        from main import back_to_main_menu
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await get_setup_server_ip(update, context)

    if text == "Ввести вручную":
        await update.message.reply_text(
            "✍️ Введите IP-адрес точки распространения:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return SETUP_EXECUTER_IP

    if not validate_ip(text):
        await update.message.reply_text(
            "❌ Неверный формат IP! Попробуйте снова:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return SETUP_EXECUTER_IP

    context.user_data['setup_executer_ip'] = text
    return await execute_setup_executor_script(update, context)


async def execute_setup_executor_script(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Запуск скрипта настройки двух узлов"""
    user_data = context.user_data
    server_ip = user_data['setup_server_ip']
    executer_ip = user_data['setup_executer_ip']
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    # Генерация уникального имени файла лога
    timestamp = int(time.time())
    log_file = f"setup_executor_{user_id}_{timestamp}.log"
    user_data['log_file'] = log_file

    # Формируем аргументы для скрипта
    args = [
        "--server-ip", server_ip,
        "--executer-ip", executer_ip,
        "--telegram-chat-id", str(chat_id),
        "--log-file", log_file,
        "--bot-token", TOKEN
    ]

    # Регистрация операции
    operation_id = register_operation(
        user_id,
        "Настройка точки распространения",
        f"Сервер: {server_ip}, Точка распространения: {executer_ip}, Лог: {log_file}",
        chat_id,
        log_file=log_file
    )
    user_data['operation_id'] = operation_id

    await update.message.reply_text(
        f"🔧 Начинаю настройку сервера и точки распространения:\n"
        f"🖥️ Сервер: {server_ip}\n"
        f"💻 Точка распространения: {executer_ip}\n"
        "⏳ Ожидайте завершения...",
        reply_markup=ReplyKeyboardMarkup(
            get_nav_keyboard(back=True),
            resize_keyboard=True
        )
    )

    # Запускаем задачу в фоне
    task = asyncio.create_task(
        run_setup_executor_task(update, context, args, server_ip, executer_ip)
    )
    user_data['task'] = task

    return ConversationHandler.END


async def run_setup_executor_task(update: Update, context: ContextTypes.DEFAULT_TYPE, args: list, server_ip: str, executer_ip: str):
    """Фоновая задача настройки точки распространения"""
    user_data = context.user_data
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    log_file = user_data['log_file']
    operation_id = user_data.get('operation_id')

    try:
        returncode, stdout, stderr = await run_script_async(
            SETUP_EXECUTOR_SCRIPT_PATH,
            args,
            user_data
        )

        if returncode == 0:
            # Успешное выполнение
            caption = (
                f"✅ Настройка сервера и точки распространения завершена успешно!\n"
                f"🖥️ Сервер: {server_ip}\n"
                f"💻 Точка распространения: {executer_ip}"
            )

            # Отправка лога при успешной настройке
            if log_file and os.path.exists(log_file):
                with open(log_file, 'rb') as log:
                    await context.bot.send_document(
                        chat_id=chat_id,
                        document=InputFile(log),
                        caption=caption,
                        reply_markup=get_main_keyboard(update.effective_user.id)
                    )
            else:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=caption,
                    reply_markup=get_main_keyboard(update.effective_user.id)
                )
        else:
            error_msg = stderr or stdout or "Ошибка выполнения скрипта"
            # Отправка лога при ошибке
            if log_file and os.path.exists(log_file):
                with open(log_file, 'rb') as log:
                    await context.bot.send_document(
                        chat_id=chat_id,
                        document=InputFile(log),
                        caption=(
                            f"❌ Ошибка настройки точки распространения!\n"
                            f"Сервер: {server_ip}\n"
                            f"Точка распространения: {executer_ip}\n"
                            f"Код ошибки: {returncode}"
                        ),
                        reply_markup=get_main_keyboard(update.effective_user.id)
                    )
            else:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=(
                        f"❌ Ошибка настройки точки распространения!\n"
                        f"Сервер: {server_ip}\n"
                        f"Точка распространения: {executer_ip}\n"
                        f"Ошибка: {error_msg}"
                    ),
                    reply_markup=get_main_keyboard(update.effective_user.id)
                )
    except Exception as e:
        logger.error(f"Ошибка выполнения скрипта настройки: {str(e)}")
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text=f"⚠️ Критическая ошибка при настройке:\n{str(e)}",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
    finally:
        # Удаление файла лога после завершения
        try:
            if log_file and os.path.exists(log_file):
                os.remove(log_file)
        except Exception as e:
            logger.error(f"Ошибка удаления лог-файла: {e}")

        # Удаление операции
        if operation_id:
            unregister_operation(user_id, operation_id)
            if 'operation_id' in user_data:
                del user_data['operation_id']

        # Очистка user_data
        for key in ['setup_server_ip', 'setup_executer_ip', 'log_file', 'task']:
            if key in user_data:
                del user_data[key]


def create_setup_executor_handler():
    """Создает обработчик для настройки точки распространения"""
    return ConversationHandler(
        entry_points=[
            MessageHandler(filters.Regex("^Настройка точки распространения$"), setup_executor_start)
        ],
        states={
            SETUP_SERVER_IP: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_setup_server_ip)],
            SETUP_EXECUTER_IP: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_setup_executer_ip)]
        },
        fallbacks=[
            CommandHandler('cancel', back_to_main_menu),
            CommandHandler('stop', back_to_main_menu)
        ],
        per_user=True,
        allow_reentry=True
    )