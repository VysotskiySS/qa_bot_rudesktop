# handlers/virus_check_handler.py

import asyncio
import json
import logging
import os
import time

from telegram import Update, ReplyKeyboardMarkup, InputFile
from telegram.ext import (
    CommandHandler,
    MessageHandler,
    ConversationHandler,
    ContextTypes,
    filters
)

from bot_utils import (
    check_registered, back_to_main_menu, get_main_keyboard,
    get_nav_keyboard, registered_users, register_operation, unregister_operation, run_script_async, get_user_token
)
from config import VIRUS_CHECK_SCRIPT_PATH

# Настройка логгирования
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Константы состояний
VIRUS_CHECK_PIPELINE = 7

# Кнопки навигации
BACK_BUTTON = "⬅️ Назад"
MAIN_MENU_BUTTON = "🏠 Главное меню"

# Проверка на вирусы
async def virus_check(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not check_registered(update.effective_user.id):
        await update.message.reply_text("❌ Вы не зарегистрированы! Введите /start для регистрации.")
        return ConversationHandler.END

    await update.message.reply_text(
        "🔢 Введите номер Pipeline для проверки на вирусы:",
        reply_markup=ReplyKeyboardMarkup(
            get_nav_keyboard(back=True),
            resize_keyboard=True
        )
    )
    return VIRUS_CHECK_PIPELINE

async def get_virus_pipeline(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await back_to_main_menu(update, context)

    if not text.isdigit():
        await update.message.reply_text(
            "❌ Номер pipeline должен быть числом! Попробуйте снова:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return VIRUS_CHECK_PIPELINE

    context.user_data['pipeline_id'] = text
    await execute_virus_check(update, context)
    return ConversationHandler.END

async def execute_virus_check(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_data = context.user_data
    pipeline_id = user_data['pipeline_id']
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    # Получаем токен пользователя
    user_id_str = str(user_id)
    git_token = get_user_token(user_id_str)
    # git_token = registered_users.get(user_id_str, {}).get('git_token', '')

    if not git_token:
        await update.message.reply_text(
            "❌ У вас не установлен GitLab токен!\n"
            "Используйте /set_token <ваш_токен>",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return

    # Генерация уникального имени файла лога
    timestamp = int(time.time())
    log_file = f"virus_check_{user_id}_{timestamp}.log"
    user_data['log_file'] = log_file

    # Регистрация операции
    operation_id = register_operation(
        user_id,
        "Проверка на вирусы",
        f"Pipeline: {pipeline_id}",
        chat_id,
        log_file=log_file
    )
    user_data['operation_id'] = operation_id

    await update.message.reply_text(
        f"🔍 Запускаю проверку pipeline #{pipeline_id} на вирусы, это может занять значительное время...",
        reply_markup=get_main_keyboard(update.effective_user.id)
    )

    # Запуск в фоне
    task = asyncio.create_task(
        run_virus_check_task(update, context, pipeline_id, git_token)
    )
    user_data['task'] = task

async def run_virus_check_task(update, context, pipeline_id, git_token):
    user_data = context.user_data
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    log_file = user_data['log_file']

    try:
        # ПРАВИЛЬНЫЕ аргументы - передаем git_token пользователя
        returncode, stdout, stderr = await run_script_async(
            VIRUS_CHECK_SCRIPT_PATH,
            ["--pipeline-id", pipeline_id, "--git-user-token", git_token],
            user_data
        )

        # Анализ результатов
        result_file = "/var/tmp/rudesktop_server/artifacts/virus_check_results.json"

        # Формируем основное сообщение
        if returncode == 0:
            message = "✅ Вирусы не обнаружены!"
        elif returncode == 101:
            message = "⚠️ Обнаружены потенциальные угрозы!"
        else:
            message = f"❌ Ошибка выполнения (код {returncode})"

        # Добавляем информацию из stderr для отладки
        if stderr and returncode != 0 and returncode != 101:
            error_info = stderr.strip().split('\n')[-3:]  # Последние 3 строки ошибки
            message += f"\n\n🔧 Детали ошибки:\n" + "\n".join(error_info)

        # Добавляем статистику
        threats = 0
        checked_files = 0

        if os.path.exists(result_file):
            try:
                with open(result_file, 'r') as f:
                    data = json.load(f)

                # Убедимся, что data - это список результатов
                if isinstance(data, list):
                    checked_files = len(data)

                    # Подсчет угроз
                    for item in data:
                        if isinstance(item, dict):
                            scan_result = item.get('scan_result', {})

                            # Проверяем, является ли scan_result строкой или словарем
                            if isinstance(scan_result, str):
                                # Попробуем преобразовать строку в JSON
                                try:
                                    scan_result = json.loads(scan_result)
                                except:
                                    scan_result = {}

                            if scan_result.get('Zone') == "Red":
                                threats += 1

                message += f"\n\n📊 Статистика:\nПроверено файлов: {checked_files}\nУгроз обнаружено: {threats}"
            except Exception as e:
                logger.error(f"Ошибка при чтении файла результатов: {e}")
                message += f"\n\nℹ️ Не удалось прочитать файл с результатами: {str(e)}"
        else:
            message += "\n\nℹ️ Файл с результатами не найден"

        # Отправка результатов
        await context.bot.send_message(
            chat_id=chat_id,
            text=message
        )

        # Отправка файла отчета если он существует
        if os.path.exists(result_file):
            with open(result_file, 'rb') as report:
                await context.bot.send_document(
                    chat_id=chat_id,
                    document=InputFile(report),
                    filename=f"virus_report_{pipeline_id}.json",
                    caption="Полный отчет о проверке"
                )

    except Exception as e:
        logger.error(f"Ошибка проверки на вирусы: {str(e)}", exc_info=True)
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"⚠️ Произошла ошибка при проверке на вирусы: {str(e)}",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
    finally:
        # Удаление операции
        if 'operation_id' in user_data:
            unregister_operation(user_id, user_data['operation_id'])
            del user_data['operation_id']

        # Очистка временных данных
        for key in ['pipeline_id', 'log_file', 'task']:
            if key in user_data:
                del user_data[key]

# Обработчик проверки на вирусы
def create_virus_check_handler():
    return ConversationHandler(
        entry_points=[
            CommandHandler('virus_check', virus_check),
            MessageHandler(filters.Regex("^Проверка на вирусы$"), virus_check)
        ],
        states={
            VIRUS_CHECK_PIPELINE: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_virus_pipeline)]
        },
        fallbacks=[
            CommandHandler('cancel', back_to_main_menu),
            CommandHandler('stop', back_to_main_menu)
        ],
        per_user=True,
        allow_reentry=True
    )