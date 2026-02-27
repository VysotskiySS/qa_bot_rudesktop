# handlers/set_license_handler.py

import logging
from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import ContextTypes, ConversationHandler, CommandHandler, MessageHandler, filters

from bot_utils import check_registered, registered_users, get_main_keyboard, add_nav_to_keyboard, get_nav_keyboard, \
    validate_ip, back_to_main_menu, extract_distros_from_set_license, group_distros, register_operation, \
    unregister_operation, run_set_license_script_async

from config import DEFAULT_SERVERS

SET_LICENSE_IP, SET_LICENSE_GROUP, SET_LICENSE_DISTRO = range(200, 203)

# Кнопки навигации
BACK_BUTTON = "⬅️ Назад"
MAIN_MENU_BUTTON = "🏠 Главное меню"

# Настройка логгирования
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Обработчик команды /set_license
async def set_license_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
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
        "🔢 Выберите сервер для установки лицензии или введите вручную:",
        reply_markup=ReplyKeyboardMarkup(
            keyboard,
            one_time_keyboard=True,
            resize_keyboard=True,
            input_field_placeholder="Выберите сервер"
        )
    )
    return SET_LICENSE_IP


async def set_license_get_ip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await set_license_start(update, context)

    if text == "Ввести вручную":
        await update.message.reply_text(
            "✍️ Введите IP-адрес сервера:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return SET_LICENSE_IP

    if not validate_ip(text):
        await update.message.reply_text(
            "❌ Неверный формат IP! Попробуйте снова:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return SET_LICENSE_IP

    context.user_data['set_license_ip'] = text

    # Получаем список дистрибутивов и группируем их
    distros = extract_distros_from_set_license()
    if not distros:
        await update.message.reply_text(
            "❌ Не удалось получить список дистрибутивов!",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return ConversationHandler.END

    grouped_distros = group_distros(distros)
    context.user_data['set_license_groups'] = grouped_distros

    # Создаем клавиатуру с группами
    groups = list(grouped_distros.keys())
    keyboard = [groups[i:i + 2] for i in range(0, len(groups), 2)]
    keyboard = add_nav_to_keyboard(keyboard, back=True)

    await update.message.reply_text(
        "🏷️ Выберите группу дистрибутивов:",
        reply_markup=ReplyKeyboardMarkup(
            keyboard,
            one_time_keyboard=True,
            resize_keyboard=True
        )
    )
    return SET_LICENSE_GROUP


async def set_license_select_group(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        return await set_license_get_ip(update, context)

    grouped_distros = context.user_data.get('set_license_groups', {})

    if text not in grouped_distros:
        await update.message.reply_text(
            "❌ Пожалуйста, выберите группу из списка:",
            reply_markup=ReplyKeyboardMarkup(
                add_nav_to_keyboard([[group] for group in grouped_distros.keys()], back=True),
                resize_keyboard=True
            )
        )
        return SET_LICENSE_GROUP

    context.user_data['set_license_selected_group'] = text
    distros_in_group = grouped_distros[text]

    # Создаем клавиатуру с дистрибутивами выбранной группы
    keyboard = [distros_in_group[i:i + 2] for i in range(0, len(distros_in_group), 2)]
    keyboard = add_nav_to_keyboard(keyboard, back=True)

    await update.message.reply_text(
        f"📋 Выберите дистрибутив из группы '{text}':",
        reply_markup=ReplyKeyboardMarkup(
            keyboard,
            one_time_keyboard=True,
            resize_keyboard=True
        )
    )
    return SET_LICENSE_DISTRO


async def set_license_select_distro(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        grouped_distros = context.user_data.get('set_license_groups', {})
        groups = list(grouped_distros.keys())
        keyboard = [groups[i:i + 2] for i in range(0, len(groups), 2)]
        keyboard = add_nav_to_keyboard(keyboard, back=True)

        await update.message.reply_text(
            "🏷️ Выберите группу дистрибутивов:",
            reply_markup=ReplyKeyboardMarkup(
                keyboard,
                one_time_keyboard=True,
                resize_keyboard=True
            )
        )
        return SET_LICENSE_GROUP

    ip = context.user_data.get('set_license_ip')
    grouped_distros = context.user_data.get('set_license_groups', {})
    selected_group = context.user_data.get('set_license_selected_group')

    # Проверяем, что выбранный дистрибутив есть в группе
    if selected_group not in grouped_distros or text not in grouped_distros[selected_group]:
        await update.message.reply_text(
            "❌ Пожалуйста, выберите дистрибутив из списка:",
            reply_markup=ReplyKeyboardMarkup(
                add_nav_to_keyboard([[distro] for distro in grouped_distros[selected_group]], back=True),
                resize_keyboard=True
            )
        )
        return SET_LICENSE_DISTRO

    await update.message.reply_text(
        f"🔑 Устанавливаю лицензию для {text} на сервер {ip}...",
        reply_markup=ReplyKeyboardMarkup(
            get_nav_keyboard(back=True),
            resize_keyboard=True
        )
    )

    # Запускаем установку лицензии
    await execute_set_license(update, context, ip, text)
    return ConversationHandler.END


async def execute_set_license(update: Update, context: ContextTypes.DEFAULT_TYPE, ip: str, template_name: str):
    """Выполняет установку лицензии"""
    user_data = context.user_data
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    # Регистрация операции
    operation_id = register_operation(
        user_id,
        "Установка лицензии",
        f"Сервер: {ip}, Шаблон: {template_name}",
        chat_id
    )
    user_data['operation_id'] = operation_id

    try:
        returncode, stdout, stderr = await run_set_license_script_async(ip, template_name, user_data)

        if returncode == 0:
            success_message = f"✅ Лицензия успешно установлена!\nСервер: {ip}\nШаблон: {template_name}"

            await context.bot.send_message(
                chat_id=chat_id,
                text=success_message,
                reply_markup=get_main_keyboard(update.effective_user.id)
            )
        else:
            error_message = (
                f"❌ Ошибка установки лицензии!\n"
                f"Сервер: {ip}\n"
                f"Шаблон: {template_name}\n"
                f"Код ошибки: {returncode}"
            )

            if stderr:
                error_message += f"\n\n🔧 Детали ошибки:\n{stderr}"
            elif stdout:
                error_message += f"\n\nℹ️ Вывод:\n{stdout}"

            await context.bot.send_message(
                chat_id=chat_id,
                text=error_message,
                reply_markup=get_main_keyboard(update.effective_user.id)
            )

    except Exception as e:
        logger.error(f"Ошибка установки лицензии: {str(e)}")
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"⚠️ Произошла ошибка при установке лицензии: {str(e)}",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
    finally:
        # Удаление операции
        if 'operation_id' in user_data:
            unregister_operation(user_id, user_data['operation_id'])
            del user_data['operation_id']

        # Очистка временных данных
        for key in ['set_license_ip', 'set_license_groups', 'set_license_selected_group']:
            if key in user_data:
                del user_data[key]


# Обработчик для команды set_license
def create_set_license_handler():
    return ConversationHandler(
        entry_points=[
            CommandHandler('set_license', set_license_start),
            MessageHandler(filters.Regex("^Лицензия$"), set_license_start)
        ],
        states={
            SET_LICENSE_IP: [MessageHandler(filters.TEXT & ~filters.COMMAND, set_license_get_ip)],
            SET_LICENSE_GROUP: [MessageHandler(filters.TEXT & ~filters.COMMAND, set_license_select_group)],
            SET_LICENSE_DISTRO: [MessageHandler(filters.TEXT & ~filters.COMMAND, set_license_select_distro)]
        },
        fallbacks=[
            CommandHandler('cancel', back_to_main_menu),
            CommandHandler('stop', back_to_main_menu)
        ],
        per_user=True,
        allow_reentry=True
    )