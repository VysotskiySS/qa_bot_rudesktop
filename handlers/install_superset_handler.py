# handlers/install_superset_handler.py

import asyncio
import logging
import os
import time

from dotenv import load_dotenv
from telegram import Update, ReplyKeyboardMarkup, InputFile
from telegram.ext import (
    ConversationHandler,
    ContextTypes,
)

# Загружаем переменные из .env файла
load_dotenv()

# Получаем переменные
TOKEN = os.getenv('BOT_TOKEN')

# Настройки бота
from config import (
    VERSIONS, DEFAULT_SERVERS,INSTALL_SUPERSET_SCRIPT_PATH
)

from bot_utils import (
    check_registered, back_to_main_menu, get_main_keyboard,
    get_nav_keyboard, add_nav_to_keyboard, register_operation,
    unregister_operation, registered_users, validate_ip, run_script_async,
    extract_variables_from_log, get_user_token
)

# Настройка логгирования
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

# Обработчик команды /install_superset
async def install_superset(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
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
        "🔢 Выберите сервер для установки Superset или введите вручную:",
        reply_markup=ReplyKeyboardMarkup(
            keyboard,
            one_time_keyboard=True,
            resize_keyboard=True,
            input_field_placeholder="Выберите сервер"
        )
    )
    return SUPERSET_IP

async def get_superset_ip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    user_id = update.effective_user.id

    logger.info(f"🔍 [get_ip] User {user_id}: получен текст '{text}'")
    logger.info(f"🔍 [get_ip] User {user_id}: текущий user_data = {context.user_data}")
    logger.info(f"🔍 [get_ip] User {user_id}: текущее состояние = IP install superset")

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        logger.info(f"🔍 [get_ip] User {user_id}: обнаружена кнопка MAIN_MENU_BUTTON")
        context.user_data.clear()
        await back_to_main_menu(update, context)
        return ConversationHandler.END

    if text == BACK_BUTTON:
        logger.info(f"🔍 [get_ip] User {user_id}: обнаружена кнопка BACK_BUTTON")
        return await install_superset(update, context)

    if text == "Ввести вручную":
        await update.message.reply_text(
            "✍️ Введите IP-адрес сервера:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return SUPERSET_IP

    if not validate_ip(text):
        await update.message.reply_text(
            "❌ Неверный формат IP! Попробуйте снова:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return SUPERSET_IP

    context.user_data['superset_ip'] = text

    # Клавиатура выбора метода установки (аналогично серверу)
    reply_keyboard = [["1. Из задачи GitLab", "2. По прямой ссылке из документации"], ["3. Из репозитория"]]
    reply_keyboard = add_nav_to_keyboard(reply_keyboard, back=True)

    await update.message.reply_text(
        "📦 Выберите тип установки Superset:",
        reply_markup=ReplyKeyboardMarkup(
            reply_keyboard,
            one_time_keyboard=True,
            resize_keyboard=True,
            input_field_placeholder="Выберите 1, 2 или 3"
        )
    )
    return SUPERSET_INSTALL_TYPE

async def get_superset_install_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await get_superset_ip(update, context)

    choice = text[0]
    context.user_data['superset_install_type'] = choice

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
            "🔢 Введите номер Pipeline для установки Superset:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return SUPERSET_PIPELINE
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
        return SUPERSET_VERSION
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
        return SUPERSET_VERSION

async def get_superset_pipeline(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await get_superset_install_type(update, context)

    if not text.isdigit():
        await update.message.reply_text(
            "❌ Номер pipeline должен быть числом! Попробуйте снова:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return SUPERSET_PIPELINE

    context.user_data['superset_pipeline'] = text
    await execute_superset_install_script(update, context)
    return ConversationHandler.END

async def get_superset_version(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await get_superset_install_type(update, context)

    if not text:
        await update.message.reply_text(
            "❌ Версия не может быть пустой! Попробуйте снова:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return SUPERSET_VERSION

    context.user_data['superset_version'] = text
    await execute_superset_install_script(update, context)
    return ConversationHandler.END

async def execute_superset_install_script(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_data = context.user_data
    ip = user_data['superset_ip']
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    # Генерация уникального имени файла лога
    timestamp = int(time.time())
    log_file = f"superset_install_{user_id}_{timestamp}.log"
    user_data['log_file'] = log_file

    args = [ip, "--telegram-chat-id", str(chat_id), "--log-file", log_file, "--bot-token", TOKEN]

    if user_data.get('superset_install_type') == "1":
        user_id_str = str(update.effective_user.id)
        git_token = get_user_token(user_id_str)
        # git_token = registered_users.get(user_id_str, {}).get('git_token', '')
        args.extend(["--pipeline-id", user_data['superset_pipeline'], "--git-user-token", git_token, "--install-method", "gitlab"])
        source_info = f"из pipeline #{user_data['superset_pipeline']}"
    elif user_data.get('superset_install_type') == "2":
        version = user_data.get('superset_version', 'beta2.8')
        args.extend(["--version", version, "--install-method", "direct"])
        source_info = f"версии {version} (прямая ссылка)"
    else:  # install_type == "3" - из репозитория
        version = user_data.get('superset_version', 'beta2.8')
        args.extend(["--version", version, "--install-method", "repo"])
        source_info = f"версии {version} (из репозитория)"

    # Регистрация операции
    operation_id = register_operation(
        user_id,
        "Установка Superset",
        f"Сервер: {ip}, Источник: {source_info}, Лог: {log_file}",
        chat_id,
        log_file=log_file
    )
    user_data['operation_id'] = operation_id

    await update.message.reply_text(
        f"🚀 Начинаю установку Superset на сервер {ip}...\n"
        f"⚙️ Установка {source_info}\n"
        "⏳ Ожидайте завершения...",
        reply_markup=ReplyKeyboardMarkup(
            get_nav_keyboard(back=True),
            resize_keyboard=True
        )
    )

    # Запуск в фоне
    task = asyncio.create_task(
        run_superset_install_task(update, context, args, source_info)
    )
    user_data['task'] = task

async def run_superset_install_task(update, context, args, source_info):
    user_data = context.user_data
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    log_file = user_data['log_file']

    try:
        returncode, stdout, stderr = await run_script_async(
            INSTALL_SUPERSET_SCRIPT_PATH,
            args,
            user_data
        )

        # Извлекаем информацию о дистрибутиве и порте из лог-файла
        os_name, port = extract_variables_from_log(log_file)

        if returncode == 0:
            caption = (
                f"✅ Установка Superset завершена успешно!\n"
                f"Сервер: {args[0]}\n"
                f"Дистрибутив: {os_name}\n"
                f"Порт: {port}\n"
                f"Источник: {source_info}\n"
                f"⚠️ Доступно в админке не сразу!"
            )
        else:
            caption = (
                f"❌ Ошибка установки Superset!\n"
                f"Сервер: {args[0]}\n"
                f"Дистрибутив: {os_name}\n"
                f"Порт: {port}\n"
                f"Источник: {source_info}\n"
                f"Код ошибки: {returncode}"
            )

        # Отправка лог-файла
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
                chat_id=chat_id,
                text=caption,
                reply_markup=get_main_keyboard(update.effective_user.id)
            )

    except Exception as e:
        logger.error(f"Ошибка установки Superset: {str(e)}")
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"⚠️ Произошла ошибка при установке Superset: {str(e)}",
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
        for key in ['superset_ip', 'superset_install_type', 'superset_pipeline', 'superset_version', 'log_file', 'task']:
            if key in user_data:
                del user_data[key]