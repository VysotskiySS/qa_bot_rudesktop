# handlers/proxmox_rollback_vm_handler.py

import asyncio
import logging
from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import ContextTypes, ConversationHandler, CommandHandler, MessageHandler, filters

from scripts.proxmox_manage_vm import get_vm_in_pool, rollback_vm
from bot_utils import (
    check_registered, has_permission, back_to_main_menu, get_main_keyboard,
    get_nav_keyboard, add_nav_to_keyboard, register_operation,
    unregister_operation, registered_users
)

logger = logging.getLogger(__name__)

# Константы состояний для отката ВМ
ROLLBACK_SELECT_VM = 27

# Кнопки навигации
BACK_BUTTON = "⬅️ Назад"
MAIN_MENU_BUTTON = "🏠 Главное меню"

async def rollback_vm_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not check_registered(update.effective_user.id):
        await update.message.reply_text("❌ Вы не зарегистрированы! Введите /start для регистрации.")
        return ConversationHandler.END

    # Проверка прав доступа
    if not has_permission(update.effective_user.id, 'rollback_vm'):
        await update.message.reply_text(
            "❌ У вас нет прав для выполнения этой команды!",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return ConversationHandler.END

    user_id = str(update.effective_user.id)
    user_name = registered_users[user_id]['name']

    # Получаем список ВМ из пула с именем пользователя
    vms = await get_vm_in_pool(user_name)
    if not vms:
        await update.message.reply_text(
            f"❌ В пуле '{user_name}' нет виртуальных машин.",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return ConversationHandler.END

    # Формируем клавиатуру с ВМ
    keyboard = [[f"{vm['vmid']} - {vm['name']}"] for vm in vms]
    keyboard = add_nav_to_keyboard(keyboard, back=False)

    # Сохраняем список ВМ для использования в следующем шаге
    context.user_data['rollback_vms'] = {vm['vmid']: vm for vm in vms}

    await update.message.reply_text(
        "🖥️ Выберите виртуальную машину для отката:",
        reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
    )
    return ROLLBACK_SELECT_VM

async def rollback_selected_vm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        return await back_to_main_menu(update, context)
    if text == BACK_BUTTON:
        # Возврат к выбору ВМ
        return await rollback_vm_command(update, context)

    # Парсим выбор пользователя
    try:
        vm_id = int(text.split(' - ')[0])
    except (ValueError, IndexError):
        await update.message.reply_text(
            "❌ Неверный формат. Пожалуйста, выберите ВМ из списка:",
            reply_markup=ReplyKeyboardMarkup(
                add_nav_to_keyboard([
                    [f"{vm['vmid']} - {vm['name']}"] for vm in context.user_data['rollback_vms'].values()
                ], back=False),
                resize_keyboard=True
            )
        )
        return ROLLBACK_SELECT_VM

    # Проверяем, что ВМ существует в списке
    if vm_id not in context.user_data['rollback_vms']:
        await update.message.reply_text(
            "❌ ВМ не найдена. Выберите из списка:",
            reply_markup=ReplyKeyboardMarkup(
                add_nav_to_keyboard([
                    [f"{vm['vmid']} - {vm['name']}"] for vm in context.user_data['rollback_vms'].values()
                ], back=False),
                resize_keyboard=True
            )
        )
        return ROLLBACK_SELECT_VM

    # Запускаем откат ВМ в фоновом режиме
    asyncio.create_task(
        run_rollback_vm_background(update, context, vm_id)
    )
    return ConversationHandler.END

async def run_rollback_vm_background(update: Update, context: ContextTypes.DEFAULT_TYPE, vm_id: int):
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    # Регистрируем операцию
    operation_id = register_operation(
        user_id,
        "Откат ВМ",
        f"ВМ ID: {vm_id}",
        chat_id
    )
    context.user_data['operation_id'] = operation_id

    await update.message.reply_text(
        f"🔄 Начинаю откат виртуальной машины {vm_id}...\n"
        "⏳ Это может занять несколько минут.",
        reply_markup=ReplyKeyboardMarkup(get_nav_keyboard(back=True), resize_keyboard=True)
    )

    try:
        # Вызываем асинхронную функцию напрямую с await
        success = await rollback_vm(vm_id)

        if success:
            await context.bot.send_message(
                chat_id=chat_id,
                text=f"✅ Откат ВМ {vm_id} завершен успешно!",
                reply_markup=get_main_keyboard(update.effective_user.id)
            )
        else:
            await context.bot.send_message(
                chat_id=chat_id,
                text=f"❌ Ошибка при откате ВМ {vm_id}!",
                reply_markup=get_main_keyboard(update.effective_user.id)
            )

    except asyncio.TimeoutError:
        logger.error(f"Таймаут при откате ВМ {vm_id}")
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"⚠️ Таймаут при откате ВМ {vm_id}! Операция заняла слишком много времени.",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
    except Exception as e:
        logger.error(f"Ошибка при откате ВМ: {e}")
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"⚠️ Произошла ошибка при откате ВМ: {str(e)}",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
    finally:
        # Удаляем операцию
        if 'operation_id' in context.user_data:
            unregister_operation(user_id, context.user_data['operation_id'])
            del context.user_data['operation_id']

def create_rollback_vm_handler():
    """Создает и возвращает обработчик для отката ВМ"""
    return ConversationHandler(
        entry_points=[
            CommandHandler('rollback_vm', rollback_vm_command),
            MessageHandler(filters.Regex("^Откатить$"), rollback_vm_command)
        ],
        states={
            ROLLBACK_SELECT_VM: [MessageHandler(filters.TEXT & ~filters.COMMAND, rollback_selected_vm)]
        },
        fallbacks=[
            CommandHandler('cancel', back_to_main_menu),
            CommandHandler('stop', back_to_main_menu)
        ],
        per_user=True,
        allow_reentry=True
    )