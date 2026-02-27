import asyncio
import logging
import os
import time

from dotenv import load_dotenv
from telegram import Update, ReplyKeyboardMarkup, InputFile
from telegram.ext import (
    ConversationHandler,
    ContextTypes
)

# Загружаем переменные из .env файла
load_dotenv()

# Получаем переменные
TOKEN = os.getenv('BOT_TOKEN')
REGISTRATION_CODE = os.getenv('REGISTRATION_CODE')

# Настройки бота
from config import (
    INSTALL_CLIENT_SCRIPT_PATH, DEFAULT_CLIENTS
)

from bot_utils import (
    check_registered, back_to_main_menu, get_main_keyboard,
    get_nav_keyboard, add_nav_to_keyboard, register_operation,
    unregister_operation, registered_users, validate_ip, run_script_async, get_user_token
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



# Обработчик команды /install_client
async def install_client(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not check_registered(update.effective_user.id):
        await update.message.reply_text("❌ Вы не зарегистрированы! Введите /start для регистрации.")
        return ConversationHandler.END

    user_id = str(update.effective_user.id)
    clients = registered_users[user_id].get('client_list', DEFAULT_CLIENTS.copy())

    if not clients:
        await update.message.reply_text(
            "❌ Ваш список серверов пуст! Используйте /edit_lists чтобы добавить серверы.",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return ConversationHandler.END

    keyboard = [clients[i:i + 2] for i in range(0, len(clients), 2)]
    keyboard.append(["Ввести вручную"])
    keyboard = add_nav_to_keyboard(keyboard, back=False)

    await update.message.reply_text(
        "🔢 Выберите устройство для установки клиента или введите вручную:",
        reply_markup=ReplyKeyboardMarkup(
            keyboard,
            one_time_keyboard=True,
            resize_keyboard=True,
            input_field_placeholder="Выберите сервер"
        )
    )
    return CLIENT_IP

# Обработчик ввода IP-адреса
async def get_client_ip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await install_client(update, context)

    if text == "Ввести вручную":
        await update.message.reply_text(
            "✍️ Введите IP-адрес сервера:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return CLIENT_IP

    if not validate_ip(text):
        await update.message.reply_text(
            "❌ Неверный формат IP! Попробуйте снова:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return CLIENT_IP

    context.user_data['client_ip'] = text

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
        "🔢 Введите номер Pipeline для установки клиента:",
        reply_markup=ReplyKeyboardMarkup(
            get_nav_keyboard(back=True),
            resize_keyboard=True
        )
    )
    return CLIENT_PIPELINE

# Обработчик ввода номера pipeline
async def get_client_pipeline(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await get_client_ip(update, context)

    if not text.isdigit():
        await update.message.reply_text(
            "❌ Номер pipeline должен быть числом! Попробуйте снова:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return CLIENT_PIPELINE

    context.user_data['client_pipeline'] = text
    await execute_client_install_script(update, context)
    return ConversationHandler.END

# Запуск скрипта установки клиента
async def execute_client_install_script(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_data = context.user_data
    ip = user_data['client_ip']
    pipeline_id = user_data['client_pipeline']
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    # Генерация уникального имени файла лога
    timestamp = int(time.time())
    log_file = f"client_install_{user_id}_{timestamp}.log"
    user_data['log_file'] = log_file

    # Регистрация операции
    operation_id = register_operation(
        user_id,
        "Установка клиента",
        f"Сервер: {ip}, Pipeline: {pipeline_id}",
        chat_id,
        log_file=log_file
    )
    user_data['operation_id'] = operation_id

    await update.message.reply_text(
        f"🚀 Запускаю установку клиента из pipeline #{pipeline_id} на сервер {ip}...",
        reply_markup=ReplyKeyboardMarkup(
            get_nav_keyboard(back=True),
            resize_keyboard=True
        )
    )

    # Запуск в фоне
    task = asyncio.create_task(
        run_client_install_task(update, context, ip, pipeline_id)
    )
    user_data['task'] = task

# Фоновая задача установки клиента
async def run_client_install_task(update, context, ip, pipeline_id):
    user_data = context.user_data
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    log_file = user_data['log_file']

    try:
        # Получаем токен пользователя
        user_id_str = str(user_id)
        git_token = get_user_token(user_id_str)
        # git_token = registered_users.get(user_id_str, {}).get('git_token', '')

        returncode, stdout, stderr = await run_script_async(
            INSTALL_CLIENT_SCRIPT_PATH,
            [ip, "--pipeline-id", pipeline_id, "--git-user-token", git_token, "--telegram-chat-id", str(chat_id),
             "--log-file", log_file, "--bot-token", TOKEN],
            user_data
        )

        if returncode == 0:
            # Отправка лога при успешной установке
            if os.path.exists(log_file):
                with open(log_file, 'rb') as log:
                    await context.bot.send_document(
                        chat_id=chat_id,
                        document=InputFile(log),
                        caption=f"✅ Установка клиента завершена успешно!\nСервер: {ip}\nPipeline: #{pipeline_id}",
                        reply_markup=get_main_keyboard(update.effective_user.id)
                    )
            else:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=f"✅ Установка клиента завершена успешно!\nСервер: {ip}\nPipeline: #{pipeline_id}",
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
                            f"❌ Ошибка установки клиента!\n"
                            f"Сервер: {ip}\n"
                            f"Pipeline: #{pipeline_id}\n"
                            f"Код ошибки: {returncode}"
                        ),
                        reply_markup=get_main_keyboard(update.effective_user.id)
                    )
            else:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=(
                        f"❌ Ошибка установки клиента!\n"
                        f"Сервер: {ip}\n"
                        f"Pipeline: #{pipeline_id}\n"
                        f"Код ошибки: {returncode}\n"
                        f"Ошибка: {error_msg[-500:]}"
                    ),
                    reply_markup=get_main_keyboard(update.effective_user.id)
                )

    except Exception as e:
        logger.error(f"Ошибка установки клиента: {str(e)}")
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"⚠️ Произошла ошибка при установке клиента: {str(e)}",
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
        for key in ['client_ip', 'client_pipeline', 'log_file', 'task']:
            if key in user_data:
                del user_data[key]