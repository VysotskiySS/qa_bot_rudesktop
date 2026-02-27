import asyncio
import logging
import os

from dotenv import load_dotenv
from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import ContextTypes, ConversationHandler, CommandHandler, MessageHandler, filters

from config import PROXMOX_NODES, NODE_NAME
from scripts.proxmox_manage_vm import (
    get_vm_in_pool, group_templates, get_pools, get_storages,
    get_storage_free_space, get_next_id, clone_vm, get_vm_ip_agent, start_vm, create_snapshot
)
from bot_utils import (
    check_registered, has_permission, back_to_main_menu, get_main_keyboard,
    get_nav_keyboard, add_nav_to_keyboard, registered_users, DEFAULT_ROLE
)
from scripts.set_hostname import set_remote_hostname

# Загружаем переменные из .env файла
load_dotenv()

# Получаем переменные
REMOTE_USER = os.getenv('REMOTE_USER')
PASSWORD = os.getenv('PASSWORD')

logger = logging.getLogger(__name__)

# Константы состояний для клонирования ВМ
SELECT_GROUP, SELECT_TEMPLATE, SELECT_POOL, SELECT_STORAGE, SELECT_NODE = range(21, 26)

# Кнопки навигации
BACK_BUTTON = "⬅️ Назад"
MAIN_MENU_BUTTON = "🏠 Главное меню"

def reset_clone_vm_state(context):
    """Сбрасывает состояние клонирования ВМ"""
    keys_to_remove = [
        'selected_group', 'selected_template', 'selected_pool',
        'selected_storage', 'selected_node', 'clone_vm_data', 'storage_options'
    ]
    for key in keys_to_remove:
        if key in context.user_data:
            del context.user_data[key]

async def clone_vm_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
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

    # Сбрасываем ВСЕ данные пользователя при начале новой команды
    context.user_data.clear()
    reset_clone_vm_state(context)

    # Проверяем роль пользователя
    user_id = str(update.effective_user.id)
    user_role = registered_users[user_id].get('role', DEFAULT_ROLE)

    # Для всех пользователей устанавливаем узел по умолчанию
    context.user_data['selected_node'] = NODE_NAME

    # Если пользователь superadmin, предлагаем выбрать узел
    if user_role == "superadmin":
        keyboard = [[node] for node in PROXMOX_NODES]
        keyboard = add_nav_to_keyboard(keyboard, back=False)

        await update.message.reply_text(
            "🖥️ Выберите узел Proxmox:",
            reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
        )
        return SELECT_NODE
    else:
        # Для обычных пользователей сразу переходим к выбору группы
        return await continue_clone_vm_start(update, context)


async def continue_clone_vm_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Продолжение процесса клонирования после выбора узла"""
    try:
        # Получаем шаблоны и группы
        templates = await get_vm_in_pool('-Template')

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

        # Получаем пулы
        pools = await get_pools()

        # Сохраняем данные в context.user_data
        context.user_data['clone_vm_data'] = {
            'grouped_templates': grouped,
            'pools': pools
        }

        # Создаем клавиатуру с группами
        groups = list(grouped.keys())
        keyboard = [groups[i:i + 2] for i in range(0, len(groups), 2)]
        keyboard = add_nav_to_keyboard(keyboard, back=False)

        # Получаем выбранный узел для отображения в сообщении
        node = context.user_data.get('selected_node', NODE_NAME)

        await update.message.reply_text(
            f"🏷️ Выберите группу шаблонов (узел {node}):",
            reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
        )
        return SELECT_GROUP
    except Exception as e:
        logger.error(f"Ошибка получения шаблонов: {e}")
        await update.message.reply_text(
            "❌ Ошибка получения списка шаблонов!",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return ConversationHandler.END

async def select_node(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        await back_to_main_menu(update, context)
        return ConversationHandler.END

    if text == BACK_BUTTON:
        return await clone_vm_start(update, context)

    # Проверяем, что выбранный узел есть в списке
    if text not in PROXMOX_NODES:
        await update.message.reply_text(
            "❌ Пожалуйста, выберите узел из списка:",
            reply_markup=ReplyKeyboardMarkup(
                add_nav_to_keyboard([[node] for node in PROXMOX_NODES], back=True),
                resize_keyboard=True
            )
        )
        return SELECT_NODE

    # Сохраняем выбранный узел
    context.user_data['selected_node'] = text

    # Продолжаем процесс клонирования
    return await continue_clone_vm_start(update, context)

async def select_group(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        await back_to_main_menu(update, context)
        return ConversationHandler.END

    if text == BACK_BUTTON:
        # Для superadmin возвращаемся к выбору узла, для обычных пользователей - к началу
        user_id = str(update.effective_user.id)
        user_role = registered_users[user_id].get('role', DEFAULT_ROLE)

        if user_role == "superadmin":
            keyboard = [[node] for node in PROXMOX_NODES]
            keyboard = add_nav_to_keyboard(keyboard, back=False)

            await update.message.reply_text(
                "🖥️ Выберите узел Proxmox:",
                reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
            )
            return SELECT_NODE
        else:
            return await clone_vm_start(update, context)

    # Проверяем наличие данных
    if 'clone_vm_data' not in context.user_data:
        await update.message.reply_text("❌ Данные устарели. Начинаем заново...")
        return await clone_vm_start(update, context)

    grouped = context.user_data['clone_vm_data']['grouped_templates']
    if text not in grouped:
        await update.message.reply_text(
            "❌ Пожалуйста, выберите группу из списка:",
            reply_markup=ReplyKeyboardMarkup(
                add_nav_to_keyboard([[group] for group in grouped.keys()], back=True),
                resize_keyboard=True
            )
        )
        return SELECT_GROUP

    # Сохраняем выбранную группу
    context.user_data['selected_group'] = text
    templates = grouped[text]

    # Создаем клавиатуру с шаблонами
    keyboard = [[t['name']] for t in templates]
    keyboard = add_nav_to_keyboard(keyboard, back=True)

    await update.message.reply_text(
        "🖼️ Выберите шаблон:",
        reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
    )
    return SELECT_TEMPLATE

async def select_template(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        await back_to_main_menu(update, context)
        return ConversationHandler.END

    if text == BACK_BUTTON:
        # Возвращаемся к выбору группы - показываем список групп
        if 'clone_vm_data' in context.user_data:
            grouped = context.user_data['clone_vm_data']['grouped_templates']
            groups = list(grouped.keys())
            keyboard = [groups[i:i + 2] for i in range(0, len(groups), 2)]
            keyboard = add_nav_to_keyboard(keyboard, back=True)

            await update.message.reply_text(
                "🏷️ Выберите группу шаблонов:",
                reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
            )
            return SELECT_GROUP
        else:
            await update.message.reply_text("❌ Данные устарели. Начинаем заново...")
            return await clone_vm_start(update, context)

    # Проверяем наличие данных
    if 'clone_vm_data' not in context.user_data or 'selected_group' not in context.user_data:
        await update.message.reply_text("❌ Данные устарели. Начинаем заново...")
        return await clone_vm_start(update, context)

    grouped = context.user_data['clone_vm_data']['grouped_templates']
    selected_group = context.user_data['selected_group']

    if text not in [t['name'] for t in grouped[selected_group]]:
        await update.message.reply_text("❌ Пожалуйста, выберите шаблон из списка:")
        return SELECT_TEMPLATE

    # Сохраняем выбранный шаблон
    context.user_data['selected_template'] = text

    # Создаем клавиатуру с пулами
    pools = context.user_data['clone_vm_data']['pools']
    keyboard = [pools[i:i + 2] for i in range(0, len(pools), 2)]
    keyboard = add_nav_to_keyboard(keyboard, back=True)

    await update.message.reply_text(
        "🏊 Выберите пул:",
        reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
    )
    return SELECT_POOL


async def select_pool(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        await back_to_main_menu(update, context)
        return ConversationHandler.END

    if text == BACK_BUTTON:
        # Возвращаемся к выбору шаблона
        if 'clone_vm_data' in context.user_data and 'selected_group' in context.user_data:
            grouped = context.user_data['clone_vm_data']['grouped_templates']
            selected_group = context.user_data['selected_group']
            templates = grouped[selected_group]

            keyboard = [[t['name']] for t in templates]
            keyboard = add_nav_to_keyboard(keyboard, back=True)

            await update.message.reply_text(
                "🖼️ Выберите шаблон:",
                reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
            )
            return SELECT_TEMPLATE
        else:
            await update.message.reply_text("❌ Данные устарели. Начинаем заново...")
            return await clone_vm_start(update, context)

    # Проверяем наличие данных
    if 'clone_vm_data' not in context.user_data or 'selected_template' not in context.user_data:
        await update.message.reply_text("❌ Данные устарели. Начинаем заново...")
        return await clone_vm_start(update, context)

    pools = context.user_data['clone_vm_data']['pools']
    if text not in pools:
        await update.message.reply_text("❌ Пожалуйста, выберите пул из списка:")
        return SELECT_POOL

    # Сохраняем выбранный пул и переходим к выбору хранилища
    context.user_data['selected_pool'] = text

    await update.message.reply_text(
        f"⏳ Ожидайте загрузки информации о доступных дисках...",
        reply_markup=ReplyKeyboardMarkup(get_nav_keyboard(back=True), resize_keyboard=True)
    )
    return await select_storage(update, context)


async def select_storage(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        await back_to_main_menu(update, context)
        return ConversationHandler.END

    if text == BACK_BUTTON:
        return await select_pool(update, context)

    # Проверяем роль пользователя
    user_id = str(update.effective_user.id)
    user_role = registered_users[user_id].get('role', DEFAULT_ROLE)

    if user_role == "superadmin":
        # Получаем список хранилищ для выбранного узла
        node = context.user_data['selected_node']
        storages = await get_storages(node)

        if not storages:
            await update.message.reply_text(
                f"❌ На узле {node} нет доступных хранилищ!",
                reply_markup=ReplyKeyboardMarkup(get_nav_keyboard(back=True), resize_keyboard=True)
            )
            return SELECT_NODE

        # Формируем информацию о свободном месте для каждого хранилища
        storage_info = []
        for storage in storages:
            free_space = await get_storage_free_space(storage, node)
            if free_space is not None:
                free_gb = free_space / (1024 ** 3)
                storage_info.append(f"{storage}: {free_gb:.2f} ГБ свободно")
            else:
                storage_info.append(f"{storage}: недоступно")

        # Создаем клавиатуру с информацией о хранилищах
        keyboard = [[info] for info in storage_info]
        keyboard.append(["Автоматический выбор"])
        keyboard = add_nav_to_keyboard(keyboard, back=True)

        await update.message.reply_text(
            "💾 Выберите хранилище для новой ВМ:",
            reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
        )

        # Сохраняем список хранилищ для использования в следующем шаге
        context.user_data['storage_options'] = storages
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

        # Создаем клавиатуру с информацией о хранилищах
        keyboard = [[info] for info in storage_info]
        keyboard.append(["Автоматический выбор"])
        keyboard = add_nav_to_keyboard(keyboard, back=True)

        await update.message.reply_text(
            "💾 Выберите хранилище для новой ВМ:",
            reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
        )

        # Сохраняем список хранилищ для использования в следующем шаге
        context.user_data['storage_options'] = storage_options

    return SELECT_STORAGE

async def storage_selected(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        await back_to_main_menu(update, context)
        return ConversationHandler.END

    if text == BACK_BUTTON:
        return await select_storage(update, context)

    # Проверяем, выбран ли автоматический режим
    if text == "Автоматический выбор":
        context.user_data['selected_storage'] = None
    else:
        # Извлекаем имя хранилища из текста (до двоеточия)
        selected_storage = text.split(':')[0].strip()
        storage_options = context.user_data.get('storage_options', [])

        if selected_storage not in storage_options:
            await update.message.reply_text("❌ Пожалуйста, выберите хранилище из списка:")
            return SELECT_STORAGE

        context.user_data['selected_storage'] = selected_storage

    # Переходим к выполнению клонирования
    await execute_clone_vm(update, context)
    return ConversationHandler.END


async def execute_clone_vm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if 'clone_vm_data' not in context.user_data or 'selected_group' not in context.user_data or 'selected_template' not in context.user_data or 'selected_pool' not in context.user_data:
        await update.message.reply_text("❌ Данные устарели. Начинаем заново...",
                                        reply_markup=get_main_keyboard(update.effective_user.id))
        return

    user_data = context.user_data
    group = user_data['selected_group']
    template_name = user_data['selected_template']
    pool = user_data['selected_pool']
    storage = user_data.get('selected_storage')

    # Определяем узел
    node = user_data.get('selected_node', NODE_NAME)

    # Находим ID выбранного шаблона
    template_id = None
    for template in user_data['clone_vm_data']['grouped_templates'][group]:
        if template['name'] == template_name:
            template_id = template['vmid']
            break

    if not template_id:
        await update.message.reply_text("❌ Ошибка: шаблон не найден!",
                                        reply_markup=get_main_keyboard(update.effective_user.id))
        return

    # Генерируем новое имя машины с пулом в нижнем регистре
    new_name = template_name.replace('template-', f'{pool.lower()}-', 1)

    # Получаем новый ID для виртуальной машины
    new_vm_id = await get_next_id()
    if new_vm_id is None:
        await update.message.reply_text("❌ Не удалось получить ID для новой виртуальной машины!",
                                        reply_markup=get_main_keyboard(update.effective_user.id))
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

    # Выполняем клонирование с указанием хранилища и узла
    result = await clone_vm(
        vm_id=template_id,
        newid=new_vm_id,
        name=new_name,
        pool=pool,
        target=node,
        storage=storage
    )

    if result is not None:
        # Ожидание завершения клонирования
        await asyncio.sleep(60)
        await update.message.reply_text(
            f"⏳ Выполняю запуск ВМ..."
        )
        # Создаем снапшот и запускаем
        await create_snapshot(new_vm_id)
        await asyncio.sleep(30)
        await start_vm(new_vm_id)
        await asyncio.sleep(60)
        # Получаем IP
        ip_vm = await get_vm_ip_agent(new_vm_id)
        await update.message.reply_text(
            f"✅ ВМ успешно клонированна и запущена!\n"
            f"ID новой машины: {new_vm_id}\n"
            f"IP: {ip_vm}",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )

        # Меняем HOSTNAME
        set_remote_hostname(REMOTE_USER, ip_vm, PASSWORD, new_name)

    else:
        await update.message.reply_text(
            "❌ Ошибка при клонировании ВМ!",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )

    # Очищаем данные после завершения операции
    reset_clone_vm_state(context)
    if 'clone_vm_data' in context.user_data:
        del context.user_data['clone_vm_data']
    if 'storage_options' in context.user_data:
        del context.user_data['storage_options']
    if 'selected_storage' in context.user_data:
        del context.user_data['selected_storage']

def create_clone_vm_handler():
    """Создает и возвращает обработчик для клонирования ВМ"""
    return ConversationHandler(
        entry_points=[
            CommandHandler('clone_vm', clone_vm_start),
            MessageHandler(filters.Regex("^Клонировать$"), clone_vm_start)
        ],
        states={
            SELECT_NODE: [MessageHandler(filters.TEXT & ~filters.COMMAND, select_node)],
            SELECT_GROUP: [MessageHandler(filters.TEXT & ~filters.COMMAND, select_group)],
            SELECT_TEMPLATE: [MessageHandler(filters.TEXT & ~filters.COMMAND, select_template)],
            SELECT_POOL: [MessageHandler(filters.TEXT & ~filters.COMMAND, select_pool)],
            SELECT_STORAGE: [MessageHandler(filters.TEXT & ~filters.COMMAND, storage_selected)]
        },
        fallbacks=[
            CommandHandler('cancel', back_to_main_menu),
            CommandHandler('stop', back_to_main_menu)
        ],
        per_user=True,
        allow_reentry=True
    )
