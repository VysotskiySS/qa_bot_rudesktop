# handlers/run_tests_handler.py

import asyncio
import logging
import os

from dotenv import load_dotenv
from telegram import Update, ReplyKeyboardMarkup, InputFile
from telegram.ext import (
    ConversationHandler,
    ContextTypes
)

# Настройки бота
from config import (
    MARKS, DEFAULT_SERVERS, TEST_SCRIPT_PATH
)

# Загружаем переменные из .env файла
load_dotenv()

# Получаем переменные
TOKEN = os.getenv('BOT_TOKEN')

from bot_utils import (
    check_registered, back_to_main_menu, get_main_keyboard,
    get_nav_keyboard, add_nav_to_keyboard, register_operation,
    unregister_operation, registered_users, validate_ip, run_script_async, manage_port_assignment, load_tasks,
    save_tasks, get_user_token
)


# Настройка логгирования
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Константы состояний
IP, INSTALL_TYPE, JOB_ID, VERSION, TEST_IP, TEST_MARK, VIRUS_CHECK_PIPELINE = range(7)


# Кнопки навигации
BACK_BUTTON = "⬅️ Назад"
MAIN_MENU_BUTTON = "🏠 Главное меню"


async def run_test(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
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
        "🔢 Выберите сервер для тестов или введите вручную:",
        reply_markup=ReplyKeyboardMarkup(
            keyboard,
            one_time_keyboard=True,
            resize_keyboard=True,
            input_field_placeholder="Выберите сервер"
        )
    )
    return TEST_IP

async def get_test_ip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    user_id = update.effective_user.id

    logger.info(f"🔍 [get_ip] User {user_id}: получен текст '{text}'")
    logger.info(f"🔍 [get_ip] User {user_id}: текущий user_data = {context.user_data}")
    logger.info(f"🔍 [get_ip] User {user_id}: текущее состояние = IP")


    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        logger.info(f"🔍 [get_ip] User {user_id}: обнаружена кнопка MAIN_MENU_BUTTON")
        context.user_data.clear()
        await back_to_main_menu(update, context)
        return ConversationHandler.END

    if text == BACK_BUTTON:
        logger.info(f"🔍 [get_ip] User {user_id}: обнаружена кнопка BACK_BUTTON")
        return await run_test(update, context)

    if text == "Ввести вручную":
        await update.message.reply_text(
            "✍️ Введите IP-адрес сервера:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return TEST_IP

    if not validate_ip(text):
        await update.message.reply_text(
            "❌ Неверный формат IP! Попробуйте снова:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return TEST_IP

    context.user_data['test_ip'] = text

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
    return TEST_MARK

async def run_test_background(update, context, ip, mark, test_script_path, log_file_template):
    user_data = context.user_data
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    user_name = registered_users.get(str(user_id), {}).get('name', f"User-{user_id}")

    # Получаем токен пользователя
    user_id_str = str(user_id)
    git_token = get_user_token(user_id_str)
    # git_token = registered_users.get(user_id_str, {}).get('git_token', '')

    # Управление портом и задачей
    port, task = manage_port_assignment(
        user_id=user_id,
        user_name=user_name,
        log_file_template=log_file_template
    )

    # Формируем актуальный путь к лог-файлу
    log_file = task['log_file']
    user_data['task_port'] = port

    # Регистрация операции
    operation_id = register_operation(
        user_id,
        "Тестирование",
        f"Сервер: {ip}, Метка: {mark}, Лог: {log_file}",
        chat_id,
        log_file=log_file
    )
    user_data['operation_id'] = operation_id

    try:
        args = [
            "--bot-token", TOKEN,
            "--ip", ip,
            "--mark", mark,
            "--telegram-chat-id", str(chat_id),
            "--log-file", log_file,
            "--port", str(port),
            "--target-dir", f"/var/tmp/web_{port}"
        ]

        # Добавляем токен, если он есть
        if git_token:
            args.extend(["--git-user-token", git_token])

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
        logger.error(f"Ошибка выполнения: {str(e)}", exc_info=True)
        await context.bot.send_message(
            chat_id=chat_id,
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
        if 'operation_id' in user_data:
            unregister_operation(user_id, user_data['operation_id'])
            del user_data['operation_id']

        # Помечаем задачу как завершенную
        if 'task_port' in user_data:
            port = user_data['task_port']
            tasks = load_tasks()
            for task in tasks:
                if task['port'] == port and task['status'] == 'active':
                    task['status'] = 'completed'
                    save_tasks(tasks)
                    break
            del user_data['task_port']

        # Очищаем только данные, связанные с тестом
        for key in ['test_ip', 'log_file', 'task']:
            if key in user_data:
                del user_data[key]

async def get_test_mark(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await get_test_ip(update, context)

    if text not in MARKS:
        await update.message.reply_text(
            "❌ Пожалуйста, выберите метку из предложенных вариантов.",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return TEST_MARK

    # Проверка токена
    user_id_str = str(update.effective_user.id)
    git_token = get_user_token(user_id_str)
    # git_token = registered_users.get(user_id_str, {}).get('git_token', '')

    if not git_token:
        await update.message.reply_text(
            "❌ Для запуска этих тестов требуется GitLab токен!\n"
            "Используйте /set_token <ваш_токен>",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return ConversationHandler.END

    ip = context.user_data['test_ip']
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    test_script_path = TEST_SCRIPT_PATH

    if not os.path.exists(test_script_path):
        await update.message.reply_text("❌ Ошибка: скрипт тестов не найден", reply_markup=get_main_keyboard(update.effective_user.id))
        context.user_data.clear()
        return ConversationHandler.END

    # Генерация шаблона имени файла лога
    log_file_template = f"/var/tmp/web_$PORT/pytest.log"
    context.user_data['log_file'] = log_file_template

    await update.message.reply_text(
        f"🚀 Тесты запущены с меткой '{text}' на сервере {ip}...\n"
        "⏳ Результаты придут автоматически после завершения",
        reply_markup=ReplyKeyboardMarkup(
            get_nav_keyboard(back=True),
            resize_keyboard=True
        )
    )

    # Запускаем задачу в фоне
    task = asyncio.create_task(
        run_test_background(update, context, ip, text, test_script_path, log_file_template)
    )
    context.user_data['task'] = task

    return ConversationHandler.END