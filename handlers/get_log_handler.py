import asyncio
import os
import time
import logging
from telegram import Update, ReplyKeyboardMarkup, InputFile
from telegram.ext import ContextTypes, ConversationHandler, CommandHandler, MessageHandler, filters

from config import LOCAL_LOG_DIR, LOG_SCRIPT_PATH
from bot_utils import (
    check_registered, get_main_keyboard, get_nav_keyboard, add_nav_to_keyboard,
    register_operation, unregister_operation, validate_ip,
    back_to_main_menu, run_script_async
)

# Настройка логгирования
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Константы состояний для получения логов
LOG_TYPE, LOG_IP = range(27, 29)

# Кнопки навигации
BACK_BUTTON = "⬅️ Назад"
MAIN_MENU_BUTTON = "🏠 Главное меню"

from bot_utils import get_user_devices


async def get_log(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not check_registered(update.effective_user.id):
        await update.message.reply_text("❌ Вы не зарегистрированы! Введите /start для регистрации.")
        return ConversationHandler.END

    # Очищаем user_data для этого разговора
    context.user_data.clear()

    reply_keyboard = [["Логи сервера", "Логи клиента"]]
    reply_keyboard = add_nav_to_keyboard(reply_keyboard, back=False)

    await update.message.reply_text(
        "📁 Выберите тип логов для скачивания:",
        reply_markup=ReplyKeyboardMarkup(
            reply_keyboard,
            one_time_keyboard=True,
            resize_keyboard=True
        )
    )
    return LOG_TYPE


async def get_log_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await get_log(update, context)

    if text not in ["Логи сервера", "Логи клиента"]:
        await update.message.reply_text(
            "❌ Пожалуйста, выберите Сервер или Клиент:",
            reply_markup=ReplyKeyboardMarkup(
                add_nav_to_keyboard([["Логи сервера", "Логи клиента"]], back=True),
                resize_keyboard=True
            )
        )
        return LOG_TYPE

    context.user_data['log_type'] = text
    user_id = str(update.effective_user.id)

    # Выбираем правильный список в зависимости от типа
    if text == "Логи сервера":
        devices = get_user_devices(user_id, "server")
        list_name = "серверов"
    else:
        devices = get_user_devices(user_id, "client")
        list_name = "клиентов"

    if not devices:
        await update.message.reply_text(
            f"❌ Ваш список {list_name} пуст! Используйте /edit_lists чтобы добавить устройства.",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return ConversationHandler.END

    keyboard = [devices[i:i + 2] for i in range(0, len(devices), 2)]
    keyboard.append(["Ввести вручную"])
    keyboard = add_nav_to_keyboard(keyboard, back=True)

    await update.message.reply_text(
        f"🔢 Выберите устройство из списка {list_name} или введите вручную:",
        reply_markup=ReplyKeyboardMarkup(
            keyboard,
            one_time_keyboard=True,
            resize_keyboard=True,
            input_field_placeholder="Выберите устройство"
        )
    )
    return LOG_IP


async def get_log_ip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await get_log_type(update, context)

    if text == "Ввести вручную":
        await update.message.reply_text(
            "✍️ Введите IP-адрес устройства:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return LOG_IP

    # Проверяем валидность IP-адреса
    if not validate_ip(text):
        await update.message.reply_text(
            "❌ Неверный формат IP! Попробуйте снова:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return LOG_IP

    # Все проверки пройдены - запускаем скачивание логов
    log_type = context.user_data['log_type']

    # Запускаем задачу скачивания логов
    task = asyncio.create_task(download_and_send_logs(update, context, text, log_type))
    context.user_data['task'] = task

    return ConversationHandler.END


async def download_and_send_logs(update: Update, context: ContextTypes.DEFAULT_TYPE, ip: str, log_type: str):
    user_data = context.user_data
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id

    # Путь к универсальному скрипту
    script_path = LOG_SCRIPT_PATH

    if not os.path.exists(script_path):
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"❌ Ошибка: скрипт get_logs.sh не найден",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return

    # Регистрируем операцию
    operation_id = register_operation(
        user_id,
        f"Скачивание {log_type} логов",
        f"Устройство: {ip}",
        chat_id
    )
    user_data['operation_id'] = operation_id

    try:
        # Генерируем уникальное имя файла
        timestamp = int(time.time())
        archive_name = f"rudesktop_{log_type}_logs_{ip}_{timestamp}.tar.gz"
        local_path = os.path.join(LOCAL_LOG_DIR, archive_name)

        # Создаем директорию, если не существует
        os.makedirs(LOCAL_LOG_DIR, exist_ok=True)

        await context.bot.send_message(
            chat_id=chat_id,
            text=f"📥 Начинаю скачивание логов с устройства {ip}..."
        )

        # Преобразуем русские названия в английские для скрипта
        log_type_en = "server" if log_type == "Логи сервера" else "client"

        # Запускаем скрипт скачивания логов
        returncode, stdout, stderr = await run_script_async(
            script_path,
            [ip, log_type_en, local_path],
            user_data
        )

        if returncode == 0:
            # Формируем подпись в зависимости от типа логов
            if log_type.lower() == "сервер":
                caption = f"📄 Логи сервера с устройства {ip}"
            else:
                caption = f"📄 Логи клиента с устройства {ip}"

            # Отправляем архив пользователю
            with open(local_path, 'rb') as log_file:
                await context.bot.send_document(
                    chat_id=chat_id,
                    document=InputFile(log_file, filename=archive_name),
                    caption=caption,
                    reply_markup=get_main_keyboard(update.effective_user.id)
                )
            # Удаляем локальный архив
            os.remove(local_path)
        else:
            error_msg = stderr or stdout or "Ошибка выполнения скрипта"
            await context.bot.send_message(
                chat_id=chat_id,
                text=(
                    f"❌ Ошибка скачивания логов!\n"
                    f"Устройство: {ip}\n"
                    f"Тип: {log_type}\n"
                    f"Ошибка:\n{error_msg[-500:]}"
                ),
                reply_markup=get_main_keyboard(update.effective_user.id)
            )
    except Exception as e:
        logger.error(f"Ошибка при скачивании логов: {str(e)}")
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"⚠️ Произошла ошибка при скачивании логов: {str(e)}",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
    finally:
        # Удаление операции
        if 'operation_id' in user_data:
            unregister_operation(user_id, user_data['operation_id'])
            del user_data['operation_id']
        if 'task' in user_data:
            del user_data['task']
        # Очистка user_data
        context.user_data.clear()


def create_get_log_handler():
    """Создает и возвращает обработчик для получения логов"""
    return ConversationHandler(
        entry_points=[
            CommandHandler('get_log', get_log),
            MessageHandler(filters.Regex("^Логи$"), get_log)
        ],
        states={
            LOG_TYPE: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_log_type)],
            LOG_IP: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_log_ip)]
        },
        fallbacks=[
            CommandHandler('cancel', back_to_main_menu),
            CommandHandler('stop', back_to_main_menu)
        ],
        per_user=True,
        allow_reentry=True
    )