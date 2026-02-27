# handlers/install_on_list_handler.py

import asyncio
import logging
import time
import os

from dotenv import load_dotenv
from telegram import Update, InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup
from telegram.ext import ContextTypes, ConversationHandler, CommandHandler, MessageHandler, filters, \
    CallbackQueryHandler

from config import PARALLEL_WORKERS, BATCH_DELAY, INSTALL_SCRIPT_PATH
from scripts.proxmox_manage_vm import rollback_vm, get_vm_ip_agent, VMInfo

from bot_utils import (
    check_registered, has_permission, back_to_main_menu, get_main_keyboard,
    get_nav_keyboard, add_nav_to_keyboard, registered_users,
    run_script_async, register_operation, unregister_operation, extract_variables_from_log,
    load_vm_ids, send_install_log_file, get_cached_vms, update_vm_cache, get_user_token
)
# Импорт функции для получения списка VM из пула Proxmox
from scripts.proxmox_manage_vm import get_vms_from_pool

# Загружаем переменные из .env файла
load_dotenv()

# Получаем переменные
TOKEN = os.getenv('BOT_TOKEN')


logger = logging.getLogger(__name__)

# Константы состояний для установки на список
SELECT_METHOD, SELECT_MODE, SELECT_VMS, LIST_INSTALL_TYPE, LIST_JOB_ID, LIST_VERSION = range(30, 36)

# Кнопки навигации
BACK_BUTTON = "⬅️ Назад"
MAIN_MENU_BUTTON = "🏠 Главное меню"
# Управляющие кнопки для состояния SELECT_VMS
REFRESH_BUTTON = "🔄 Обновить список"
START_INSTALL_BUTTON = "🚀 Начать установку"


def vm_info_to_dict(vm: VMInfo) -> dict:
    """Преобразует объект VMInfo в словарь для удобной работы в обработчике"""
    return {
        'vmid': vm.vmid,
        'name': vm.name,
        'node': vm.node,
        'status': vm.status.value if vm.status else 'unknown',
        'pool': vm.pool,
        'selected': False,
        'ip_addresses': vm.ip_addresses
    }

async def install_on_list_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Начало установки на список устройств - выбор метода"""
    if not check_registered(update.effective_user.id):
        await update.message.reply_text("❌ Вы не зарегистрированы! Введите /start для регистрации.")
        return ConversationHandler.END

    # Проверка прав доступа
    if not has_permission(update.effective_user.id, 'install_on_list'):
        await update.message.reply_text(
            "❌ У вас нет прав для выполнения этой команды!",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return ConversationHandler.END

    # Очищаем данные
    context.user_data.clear()

    # Предлагаем выбрать метод
    reply_keyboard = [["Выбор из пула TestVM"], ["Установка на список VM"]]

    # Всегда предлагаем старый метод

    reply_keyboard = add_nav_to_keyboard(reply_keyboard, back=False)

    await update.message.reply_text(
        "🔧 Выберите метод установки на несколько VM:",
        reply_markup=ReplyKeyboardMarkup(
            reply_keyboard,
            one_time_keyboard=True,
            resize_keyboard=True
        )
    )
    return SELECT_METHOD


async def select_method(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Обработка выбора метода"""
    text = update.message.text.strip()
    logger.info(f"[install_on_list] Выбран метод: '{text}'")

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        await back_to_main_menu(update, context)
        return ConversationHandler.END

    if text == BACK_BUTTON:
        return await install_on_list_start(update, context)

    if text == "Выбор из пула TestVM":
        context.user_data['method'] = 'pool'

    elif text == "Установка на список VM":
        context.user_data['method'] = 'list'
    else:
        # Если непонятный выбор, возвращаемся к выбору метода
        reply_keyboard = [["Выбор из пула TestVM"], ["Установка на список VM"]]

        reply_keyboard = add_nav_to_keyboard(reply_keyboard, back=False)

        await update.message.reply_text(
            "❌ Пожалуйста, выберите метод из предложенных:",
            reply_markup=ReplyKeyboardMarkup(
                reply_keyboard,
                resize_keyboard=True
            )
        )
        return SELECT_METHOD

    # После выбора метода предлагаем выбрать режим установки
    reply_keyboard = [
        ["⚡ Параллельная установка"],
        ["⚙️ Последовательная установка"]
    ]
    reply_keyboard = add_nav_to_keyboard(reply_keyboard, back=True)

    await update.message.reply_text(
        "🔄 Выберите режим установки:",
        reply_markup=ReplyKeyboardMarkup(
            reply_keyboard,
            one_time_keyboard=True,
            resize_keyboard=True
        )
    )
    return SELECT_MODE


async def select_mode(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Обработка выбора режима установки"""
    text = update.message.text.strip()

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        await back_to_main_menu(update, context)
        return ConversationHandler.END

    if text == BACK_BUTTON:
        return await select_method(update, context)

    # Определяем выбранный режим
    if "параллельн" in text.lower():
        context.user_data['installation_mode'] = 'parallel'
        mode_info = f"параллельная установка)"
    elif "последовательн" in text.lower():
        context.user_data['installation_mode'] = 'sequential'
        mode_info = "последовательная"
    else:
        # Если непонятный выбор, просим выбрать снова
        reply_keyboard = [
            ["⚡ Параллельная установка"],
            ["⚙️ Последовательная установка"]
        ]
        reply_keyboard = add_nav_to_keyboard(reply_keyboard, back=True)

        await update.message.reply_text(
            "❌ Пожалуйста, выберите режим из предложенных:",
            reply_markup=ReplyKeyboardMarkup(
                reply_keyboard,
                resize_keyboard=True
            )
        )
        return SELECT_MODE

    # Сообщаем о выбранном режиме и переходим к выбору типа установки
    method = context.user_data.get('method', 'list')
    method_name = "выбор из пула TestVM" if method == 'pool' else "установка на список VM"

    reply_keyboard = [["1. Из задачи GitLab", "2. По прямой ссылке из документации"], ["3. Из репозитория"]]
    reply_keyboard = add_nav_to_keyboard(reply_keyboard, back=True)

    await update.message.reply_text(
        f"✅ Режим: {mode_info}\n"
        f"📋 Метод: {method_name}\n\n"
        "📦 Выберите тип установки (будет применен ко всем VM):",
        reply_markup=ReplyKeyboardMarkup(
            reply_keyboard,
            one_time_keyboard=True,
            resize_keyboard=True
        )
    )
    return LIST_INSTALL_TYPE


async def get_list_install_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Обработка выбора типа установки для списка"""
    text = update.message.text.strip()
    logger.info(f"[install_on_list] Получен текст: '{text}'")

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        await back_to_main_menu(update, context)
        return ConversationHandler.END

    if text == BACK_BUTTON:
        return await select_mode(update, context)

    # Определяем выбор пользователя
    choice = None
    if text == "1. Из задачи GitLab" or text == "1":
        choice = "1"
    elif text == "2. По прямой ссылке из документации" or text == "2":
        choice = "2"
    elif text == "3. Из репозитория" or text == "3":
        choice = "3"
    elif "gitlab" in text.lower():
        choice = "1"
    elif "прямой" in text.lower():
        choice = "2"
    elif "репозитори" in text.lower():
        choice = "3"

    if choice is None:
        await update.message.reply_text(
            "❌ Пожалуйста, выберите тип установки из списка:",
            reply_markup=ReplyKeyboardMarkup(
                add_nav_to_keyboard(
                    [["1. Из задачи GitLab", "2. По прямой ссылке из документации"], ["3. Из репозитория"]], back=True),
                resize_keyboard=True
            )
        )
        return LIST_INSTALL_TYPE

    # СОХРАНЯЕМ ТИП УСТАНОВКИ КАК СТРОКУ
    context.user_data['install_type'] = choice
    logger.info(f"[install_on_list] Установлен тип установки: '{choice}', сохранено в user_data")

    if choice == "1":
        # Проверяем наличие токена
        user_id_str = str(update.effective_user.id)
        git_token = get_user_token(user_id_str)
        # git_token = registered_users.get(user_id_str, {}).get('git_token', '')

        if not git_token:
            await update.message.reply_text(
                "❌ У вас не установлен GitLab токен!\n"
                "Используйте /set_token <ваш_токен>\n"
                "Выпустить токен: Gitlab -> Preferences -> Access tokens -> Add new token\n"
                "Выберите области действия: read_repository, read_api, api",
                reply_markup=get_main_keyboard(update.effective_user.id)
            )
            return ConversationHandler.END

        await update.message.reply_text(
            "🔖 Введите номер Pipeline (будет использован для всех устройств):",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return LIST_JOB_ID
    else:  # choice == "2" or choice == "3"
        # Запрашиваем версию
        from config import VERSIONS
        version_keyboard = [VERSIONS[i:i + 2] for i in range(0, len(VERSIONS), 2)]
        version_keyboard = add_nav_to_keyboard(version_keyboard, back=True)

        await update.message.reply_text(
            "🏷️ Выберите версию для установки (будет использована для всех устройств):",
            reply_markup=ReplyKeyboardMarkup(
                version_keyboard,
                one_time_keyboard=True,
                resize_keyboard=True
            )
        )
        return LIST_VERSION


async def get_list_job_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Обработка ввода job_id для списка"""
    text = update.message.text.strip()
    logger.info(f"[install_on_list] Получен job_id: '{text}'")

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        await back_to_main_menu(update, context)
        return ConversationHandler.END

    if text == BACK_BUTTON:
        return await get_list_install_type(update, context)

    if not text.isdigit():
        await update.message.reply_text(
            "❌ Номер задачи должен быть числом! Попробуйте снова:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return LIST_JOB_ID

    context.user_data['job_id'] = text

    # Определяем метод и начинаем соответствующую установку
    method = context.user_data.get('method')
    if method == 'pool':
        # Для метода из пула нужно сначала выбрать VM
        await update.message.reply_text(
            "✅ Job ID сохранен. Теперь нужно выбрать VM из пула.",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        # Запускаем процесс выбора VM из пула
        return await start_pool_selection(update, context)
    else:
        # Для метода из списка начинаем установку сразу
        return await start_list_installation_execution(update, context)


async def get_list_version(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Обработка ввода версии для списка"""
    text = update.message.text.strip()
    logger.info(f"[install_on_list] Получена версия: '{text}'")

    # Обработка навигации
    if text == MAIN_MENU_BUTTON:
        await back_to_main_menu(update, context)
        return ConversationHandler.END

    if text == BACK_BUTTON:
        return await get_list_install_type(update, context)

    if not text:
        await update.message.reply_text(
            "❌ Версия не может быть пустой! Попробуйте снова:",
            reply_markup=ReplyKeyboardMarkup(
                get_nav_keyboard(back=True),
                resize_keyboard=True
            )
        )
        return LIST_VERSION

    # Сохраняем версию
    context.user_data['version'] = text
    logger.info(
        f"[install_on_list] Сохранена версия: '{text}', install_type в user_data: {context.user_data.get('install_type')}")

    # Определяем метод и начинаем соответствующую установку
    method = context.user_data.get('method')
    if method == 'pool':
        # Для метода из пула нужно сначала выбрать VM
        await update.message.reply_text(
            "✅ Версия сохранена. Теперь нужно выбрать VM из пула.",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        # Запускаем процесс выбора VM из пула
        return await start_pool_selection(update, context)
    else:
        # Для метода из списка начинаем установку сразу
        return await start_list_installation_execution(update, context)


async def start_pool_selection(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🔍 Получение списка VM из пула TestVM...")

    try:
        # Функция для преобразования VMInfo в словарь
        def vm_info_to_dict(vm: VMInfo) -> dict:
            return {
                'vmid': vm.vmid,
                'name': vm.name,
                'node': vm.node,
                'status': vm.status.value if vm.status else 'unknown',
                'pool': vm.pool,
                'selected': False
            }

        # Пытаемся взять из кэша (там уже могут быть словари)
        cached_vms = get_cached_vms("-TestVM")
        if cached_vms and not context.user_data.get('force_refresh'):
            logger.info(f"Используем кэшированные данные ({len(cached_vms)} VM)")
            vm_list = cached_vms
        else:
            # Получаем свежие данные напрямую (без to_thread!)
            vm_info_list = await get_vms_from_pool("-TestVM")
            vm_list = [vm_info_to_dict(vm) for vm in vm_info_list]
            if vm_list:
                # Сохраняем в кэш словари
                update_vm_cache("-TestVM", vm_list)
                logger.info(f"Данные сохранены в кэш ({len(vm_list)} VM)")

        if not vm_list:
            await update.message.reply_text(
                "❌ В пуле TestVM не найдено виртуальных машин!",
                reply_markup=get_main_keyboard(update.effective_user.id)
            )
            return ConversationHandler.END

        # Инициализируем состояние выбора
        for vm in vm_list:
            vm['selected'] = False

        # Сохраняем список VM
        context.user_data['pool_vms'] = vm_list

        # Создаем основное меню управления
        control_keyboard = [
            [REFRESH_BUTTON, START_INSTALL_BUTTON],
            [BACK_BUTTON, MAIN_MENU_BUTTON]
        ]

        await update.message.reply_text(
            "📋 Используйте кнопки ниже для управления процессом:",
            reply_markup=ReplyKeyboardMarkup(control_keyboard, resize_keyboard=True)
        )

        # Отправляем сообщение с inline-кнопками для выбора VM
        await send_vm_selection_message(update, context)
        return SELECT_VMS

    except Exception as e:
        logger.error(f"Ошибка получения списка VM: {e}")
        await update.message.reply_text(
            f"❌ Ошибка получения списка VM: {str(e)[:200]}",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return ConversationHandler.END


async def send_vm_selection_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Отправляет/обновляет сообщение со списком VM и inline-кнопками (только для выбора VM)"""
    vm_list = context.user_data.get('pool_vms', [])

    # Создаем inline-клавиатуру только для выбора VM (без управляющих кнопок)
    keyboard = []

    # Добавляем кнопки для каждой VM
    for i, vm in enumerate(vm_list, 1):
        status_icon = "✅" if vm.get('selected', False) else "⬜"
        button_text = f"{status_icon} {i}. {vm.get('name', 'Без имени')} ({vm.get('vmid', 'N/A')})"
        callback_data = f"toggle_vm_{i - 1}"  # Индекс VM в списке

        keyboard.append([InlineKeyboardButton(button_text, callback_data=callback_data)])

    # Добавляем только кнопки выбора всех и снятия выбора
    keyboard.append([
        InlineKeyboardButton("✅ Выбрать все", callback_data="select_all"),
        InlineKeyboardButton("❌ Снять все", callback_data="deselect_all")
    ])

    # Подсчитываем выбранные VM
    selected_count = sum(1 for vm in vm_list if vm.get('selected', False))

    # Формируем текст сообщения
    message_text = (
        f"📋 Найдено {len(vm_list)} VM в пуле TestVM\n"
        f"📍 Выбрано: {selected_count} из {len(vm_list)}\n\n"
        "Кликните на VM для выбора/отмены:"
    )

    # Отправляем или обновляем сообщение
    if 'selection_message_id' in context.user_data:
        try:
            await context.bot.edit_message_text(
                chat_id=update.effective_chat.id,
                message_id=context.user_data['selection_message_id'],
                text=message_text,
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
        except Exception as e:
            logger.warning(f"Не удалось обновить сообщение: {e}")
            # Если не удалось обновить, отправляем новое
            message = await update.message.reply_text(
                message_text,
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
            context.user_data['selection_message_id'] = message.message_id
    else:
        message = await update.message.reply_text(
            message_text,
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        context.user_data['selection_message_id'] = message.message_id


async def handle_vm_selection_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик callback-запросов для выбора VM (только выбор VM)"""
    query = update.callback_query
    await query.answer()

    callback_data = query.data

    vm_list = context.user_data.get('pool_vms', [])

    if callback_data == "select_all":
        # Выбираем все VM
        for vm in vm_list:
            vm['selected'] = True
        await send_vm_selection_message(update, context)

    elif callback_data == "deselect_all":
        # Снимаем выбор со всех VM
        for vm in vm_list:
            vm['selected'] = False
        await send_vm_selection_message(update, context)

    elif callback_data.startswith("toggle_vm_"):
        # Переключаем состояние конкретной VM
        try:
            vm_index = int(callback_data.replace("toggle_vm_", ""))
            if 0 <= vm_index < len(vm_list):
                vm_list[vm_index]['selected'] = not vm_list[vm_index]['selected']
                await send_vm_selection_message(update, context)
        except Exception as e:
            logger.error(f"Ошибка обработки toggle_vm: {e}")


async def handle_vm_selection_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик текстовых сообщений в состоянии SELECT_VMS для управляющих кнопок"""
    text = update.message.text.strip()

    if text == MAIN_MENU_BUTTON:
        # Удаляем inline-сообщение если есть
        if 'selection_message_id' in context.user_data:
            try:
                await context.bot.delete_message(
                    chat_id=update.effective_chat.id,
                    message_id=context.user_data['selection_message_id']
                )
            except:
                pass

        await back_to_main_menu(update, context)
        return ConversationHandler.END

    if text == BACK_BUTTON:
        # Удаляем inline-сообщение если есть
        if 'selection_message_id' in context.user_data:
            try:
                await context.bot.delete_message(
                    chat_id=update.effective_chat.id,
                    message_id=context.user_data['selection_message_id']
                )
            except:
                pass

        # Возвращаемся к выбору типа установки
        reply_keyboard = [["1. Из задачи GitLab", "2. По прямой ссылке из документации"], ["3. Из репозитория"]]
        reply_keyboard = add_nav_to_keyboard(reply_keyboard, back=True)

        await update.message.reply_text(
            "📦 Выберите тип установки (будет применен ко всем VM):",
            reply_markup=ReplyKeyboardMarkup(
                reply_keyboard,
                one_time_keyboard=True,
                resize_keyboard=True
            )
        )
        return LIST_INSTALL_TYPE

    if text == REFRESH_BUTTON:
        # Обновляем список VM с принудительным запросом к API
        await update.message.reply_text("🔄 Обновляю список VM (это может занять некоторое время)...")
        try:
            # Получаем свежие данные (force_refresh=True)
            vm_info_list = await get_vms_from_pool("-TestVM", use_cache=True, force_refresh=True)
            vm_list = [vm_info_to_dict(vm) for vm in vm_info_list]

            if not vm_list:
                await update.message.reply_text(
                    "❌ В пуле TestVM не найдено виртуальных машин!",
                    reply_markup=get_main_keyboard(update.effective_user.id)
                )
                return ConversationHandler.END

            # СОРТИРУЕМ ОБНОВЛЕННЫЙ СПИСОК
            def sort_vms(vms):
                def sort_key(vm):
                    name = vm.get('name', '').strip()
                    sort_name = name.replace('test-', '', 1) if name.startswith('test-') else name
                    return sort_name.lower()

                return sorted(vms, key=sort_key)

            vm_list = sort_vms(vm_list)
            logger.info(f"Обновленный список отсортирован, {len(vm_list)} VM")

            # Сохраняем предыдущие состояния выбора по VMID
            old_selected_vmids = {vm['vmid'] for vm in context.user_data.get('pool_vms', []) if
                                  vm.get('selected', False)}

            # Инициализируем новые VM
            for vm in vm_list:
                vm['selected'] = vm['vmid'] in old_selected_vmids
            context.user_data['pool_vms'] = vm_list

            # Обновляем кэш
            update_vm_cache("-TestVM", vm_list)
            await send_vm_selection_message(update, context)

        except Exception as e:
            logger.error(f"Ошибка обновления списка VM: {e}")

            # В случае ошибки пробуем использовать кэш
            cached_vms = get_cached_vms("-TestVM")
            if cached_vms:
                await update.message.reply_text(
                    "⚠️ Не удалось обновить список. Используем кэшированные данные."
                )

                # Используем кэшированные данные
                old_selected_vmids = {vm['vmid'] for vm in context.user_data.get('pool_vms', []) if
                                      vm.get('selected', False)}
                for vm in cached_vms:
                    vm['selected'] = vm['vmid'] in old_selected_vmids
                context.user_data['pool_vms'] = cached_vms
                await send_vm_selection_message(update, context)
            else:
                await update.message.reply_text(
                    f"❌ Ошибка обновления списка VM: {str(e)[:200]}",
                    reply_markup=get_main_keyboard(update.effective_user.id)
                )
        return None

    if text == START_INSTALL_BUTTON:
        # Начинаем установку
        vm_list = context.user_data.get('pool_vms', [])
        selected_vms = [vm for vm in vm_list if vm.get('selected', False)]

        if not selected_vms:
            await update.message.reply_text(
                "❌ Не выбрано ни одной VM! Выберите хотя бы одну VM для установки.",
                reply_markup=ReplyKeyboardMarkup(
                    [[REFRESH_BUTTON, START_INSTALL_BUTTON], [BACK_BUTTON, MAIN_MENU_BUTTON]],
                    resize_keyboard=True
                )
            )
            return SELECT_VMS

        # Сохраняем выбранные VM ID
        vm_ids = [vm.get('vmid') for vm in selected_vms if vm.get('vmid')]
        context.user_data['vm_ids'] = vm_ids
        context.user_data['selected_vms'] = selected_vms

        # Удаляем inline-сообщение
        if 'selection_message_id' in context.user_data:
            try:
                await context.bot.delete_message(
                    chat_id=update.effective_chat.id,
                    message_id=context.user_data['selection_message_id']
                )
            except:
                pass

        # Начинаем установку
        await start_list_installation_execution(update, context)
        return ConversationHandler.END

    # Если получен неизвестный текст, показываем подсказку
    await update.message.reply_text(
        "❌ Пожалуйста, используйте кнопки управления для работы со списком VM.",
        reply_markup=ReplyKeyboardMarkup(
            [[REFRESH_BUTTON, START_INSTALL_BUTTON], [BACK_BUTTON, MAIN_MENU_BUTTON]],
            resize_keyboard=True
        )
    )
    return SELECT_VMS


async def start_list_installation_execution(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Начинает выполнение установки на список устройств"""
    user_data = context.user_data

    # Сохраняем время начала установки
    user_data['installation_start_time'] = time.time()
    logger.info(
        f"[start_list_installation_execution] Время начала установки сохранено: {user_data['installation_start_time']}")

    # Получаем и сохраняем информацию об источнике ДО начала установки
    user_data['source_info'] = get_installation_source_info(user_data)
    logger.info(f"[start_list_installation_execution] Источник сохранен: {user_data['source_info']}")

    # ЛОГИРОВАНИЕ ДАННЫХ ПЕРЕД НАЧАЛОМ УСТАНОВКИ
    logger.info(f"[start_list_installation_execution] user_data keys: {list(user_data.keys())}")
    logger.info(f"[start_list_installation_execution] install_type: {user_data.get('install_type')}")
    logger.info(f"[start_list_installation_execution] version: {user_data.get('version')}")
    logger.info(f"[start_list_installation_execution] job_id: {user_data.get('job_id')}")

    # Получаем список VM ID в зависимости от метода
    if user_data.get('method') == 'pool':
        vm_ids = user_data.get('vm_ids', [])
    else:
        # Загружаем глобальный список VM ID
        vm_ids = load_vm_ids()
        user_data['vm_ids'] = vm_ids

    total_vms = len(vm_ids)

    if not vm_ids:
        await update.message.reply_text(
            "❌ Список VM ID пуст!",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return ConversationHandler.END

    # Определяем режим установки
    installation_mode = user_data.get('installation_mode', 'sequential')

    if installation_mode == 'parallel':
        # Начинаем параллельную установку
        await start_parallel_installation(update, context)
    else:
        # Начинаем последовательную установку
        asyncio.create_task(execute_sequential_installation(update, context))

    return ConversationHandler.END


async def start_parallel_installation(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Начинает параллельную установку на выбранные VM"""
    user_data = context.user_data
    vm_ids = user_data.get('vm_ids', [])
    total_vms = len(vm_ids)

    if not vm_ids:
        await update.message.reply_text(
            "❌ Список VM ID пуст!",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return

    # Сохраняем user_id в context.user_data для использования в асинхронных задачах
    user_data['user_id'] = update.effective_user.id

    # Регистрируем операцию
    operation_id = register_operation(
        update.effective_user.id,
        "Параллельная установка на список устройств",
        f"Установка на {total_vms} устройств (параллельно {PARALLEL_WORKERS} потоков)",
        update.effective_chat.id
    )
    user_data['operation_id'] = operation_id

    # Создаем задачу для параллельной установки
    user_data['parallel_task'] = asyncio.create_task(
        execute_parallel_installation(update, context)
    )


async def execute_parallel_installation(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Выполняет параллельную установку на список устройств"""
    user_data = context.user_data
    vm_ids = user_data.get('vm_ids', [])
    total_vms = len(vm_ids)
    chat_id = update.effective_chat.id

    # Инициализируем счетчики и результаты
    user_data['successful_installs'] = 0
    user_data['failed_installs'] = 0
    user_data['install_results'] = []

    # Используем сохраненную информацию об источнике
    source_info = user_data.get('source_info', 'Неизвестно')

    try:
        # Отправляем стартовое сообщение с информацией об источнике
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"🚀 Начинаю параллельную установку\n"
                 f"📋 Выбрано устройств: {total_vms}\n"
                 f"📦 Источник: {source_info}",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )

        # Создаем семафор для ограничения параллельных установок
        semaphore = asyncio.Semaphore(PARALLEL_WORKERS)

        # Создаем задачи для каждой VM с задержкой
        tasks = []
        for i, vm_id in enumerate(vm_ids):
            # Создаем задачу для установки на одну VM
            task = asyncio.create_task(
                install_single_vm_with_semaphore(
                    context, vm_id, semaphore, i, chat_id
                )
            )
            tasks.append(task)

            # Добавляем задержку между стартом задач (кроме первой)
            if i < len(vm_ids) - 1:
                await asyncio.sleep(BATCH_DELAY)

        # Ждем завершения всех задач
        await asyncio.gather(*tasks, return_exceptions=True)

    except Exception as e:
        logger.error(f"Критическая ошибка при параллельной установке: {e}")
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"❌ Критическая ошибка при параллельной установке: {str(e)[:200]}",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
    finally:
        # Очищаем лог-файлы после завершения
        await cleanup_log_files(user_data)

        # Отправляем итоговый отчет
        await send_final_report(context, chat_id, update.effective_user.id)

        # Удаляем операцию
        operation_id = user_data.get('operation_id')
        if operation_id:
            unregister_operation(update.effective_user.id, operation_id)


def get_installation_source_info(user_data):
    """Возвращает информацию об источнике установки в читаемом формате"""
    install_type = user_data.get('install_type')

    if install_type == "1" or install_type == 1:
        job_id = user_data.get('job_id')
        return f"GitLab pipeline #{job_id}"
    elif install_type == "2" or install_type == 2:
        version = user_data.get('version', 'beta2.8')
        return f"версия {version} (прямая ссылка)"
    else:  # install_type == "3" or install_type == 3 или по умолчанию
        version = user_data.get('version', 'beta2.8')
        return f"версия {version} (из репозитория)"

async def execute_sequential_installation(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Выполняет последовательную установку на список устройств"""
    user_data = context.user_data
    vm_ids = user_data.get('vm_ids', [])
    total_vms = len(vm_ids)

    if not vm_ids:
        await update.message.reply_text(
            "❌ Список VM ID пуст!",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
        return

    # Используем сохраненную информацию об источнике
    source_info = user_data.get('source_info', 'Неизвестно')

    # Регистрируем операцию
    operation_id = register_operation(
        update.effective_user.id,
        "Последовательная установка на список устройств",
        f"Установка на {total_vms} устройств (последовательно)",
        update.effective_chat.id
    )
    user_data['operation_id'] = operation_id

    # Отправляем стартовое сообщение
    await update.message.reply_text(
        f"🚀 Начинаю последовательную установку\n"
        f"📋 Выбрано устройств: {total_vms}\n"
        f"📦 Источник: {source_info}",
        reply_markup=get_main_keyboard(update.effective_user.id)
    )

    # Инициализируем счетчики
    user_data['successful_installs'] = 0
    user_data['failed_installs'] = 0
    user_data['install_results'] = []

    try:
        # Последовательно обрабатываем каждую VM
        for index, vm_id in enumerate(vm_ids, 1):
            try:
                # Отправляем статус
                status_msg = await update.message.reply_text(
                    f"🔧 Обрабатываю устройство {index}/{total_vms} (VM ID: {vm_id})..."
                )

                # 1. Выполняем откат на снапшот
                await update.message.reply_text(f"🔄 Выполняю откат VM {vm_id} на снапшот...")
                rollback_result = await rollback_vm(vm_id)

                if not rollback_result:
                    error_msg = f"❌ Не удалось выполнить откат VM {vm_id}"
                    user_data['failed_installs'] += 1
                    user_data['install_results'].append({
                        'vm_id': vm_id,
                        'status': 'failed',
                        'error': error_msg
                    })
                    await update.message.reply_text(error_msg)
                    continue

                # 2. Получаем IP устройства
                await update.message.reply_text(f"🌐 Получаю IP для VM {vm_id}...")
                await asyncio.sleep(60)
                ip = await get_vm_ip_agent(vm_id)

                if not ip:
                    error_msg = f"❌ Не удалось получить IP для VM {vm_id}"
                    user_data['failed_installs'] += 1
                    user_data['install_results'].append({
                        'vm_id': vm_id,
                        'status': 'failed',
                        'error': error_msg
                    })
                    await update.message.reply_text(error_msg)
                    continue

                # 3. Выполняем установку сервера
                await update.message.reply_text(f"🚀 Начинаю установку сервера на {ip} (VM ID: {vm_id})...")

                # Формируем аргументы для скрипта установки
                log_file = f"install_list_{vm_id}_{int(time.time())}.log"
                args = [
                    ip,
                    "--telegram-chat-id", str(update.effective_chat.id),
                    "--log-file", log_file,
                    "--bot-token", TOKEN,
                    "--install-mode", "server"
                ]

                install_type = str(user_data.get('install_type', '3')).strip()  # Добавлено преобразование в строку

                if install_type == "1":
                    # Из задачи GitLab
                    user_id_str = str(update.effective_user.id)
                    git_token = get_user_token(user_id_str)
                    # git_token = registered_users.get(user_id_str, {}).get('git_token', '')
                    args.extend([
                        "--job-id", user_data['job_id'],
                        "--git-user-token", git_token,
                        "--install-method", "gitlab"
                    ])
                    source_info = f"из pipeline #{user_data['job_id']}"
                elif install_type == "2":
                    # По прямой ссылке
                    version = user_data.get('version', 'beta2.8')
                    args.extend([
                        "--version", version,
                        "--install-method", "direct"
                    ])
                    source_info = f"версии {version} (прямая ссылка)"
                else:  # install_type == "3"
                    # Из репозитория
                    version = user_data.get('version', 'beta2.8')
                    args.extend([
                        "--version", version,
                        "--install-method", "repo"
                    ])
                    source_info = f"версии {version} (из репозитория)"

                # Запускаем скрипт установки
                returncode, stdout, stderr = await run_script_async(
                    INSTALL_SCRIPT_PATH,
                    args,
                    user_data
                )

                if returncode == 0:
                    # Извлекаем информацию о дистрибутиве и порте из лог-файла
                    os_name, port = extract_variables_from_log(log_file)
                    port_info = f":{port}" if port != "неизвестно" else ""

                    # Формируем caption для лог-файла
                    caption = (
                        f"✅ Установка сервера завершена успешно!\n"
                        f"VM ID: {vm_id}\n"
                        f"Сервер: {ip}{port_info}\n"
                        f"Дистрибутив: {os_name}\n"
                        f"Источник: {source_info}"
                    )

                    # Отправляем лог-файл
                    log_sent = await send_install_log_file(context, update.effective_chat.id, log_file, caption)

                    if not log_sent:
                        # Если файл не найден, отправляем текстовое сообщение
                        await update.message.reply_text(caption)

                    user_data['successful_installs'] += 1
                    user_data['install_results'].append({
                        'vm_id': vm_id,
                        'ip': ip,
                        'status': 'success',
                        'source_info': source_info,
                        'os_name': os_name,
                        'port': port,
                        'log_file': log_file
                    })

                else:
                    error_msg = stderr[:200] if stderr else "Неизвестная ошибка"
                    # При ошибке также пытаемся отправить лог-файл
                    if os.path.exists(log_file):
                        error_caption = (
                            f"❌ Ошибка установки!\n"
                            f"VM ID: {vm_id}\n"
                            f"IP: {ip}\n"
                            f"Источник: {source_info}\n"
                            f"Код ошибки: {returncode}"
                        )
                        await send_install_log_file(context, update.effective_chat.id, log_file, error_caption)
                    else:
                        await update.message.reply_text(
                            f"❌ Ошибка установки на {ip} (VM ID: {vm_id})\n"
                            f"📦 Источник: {source_info}"
                        )

                    user_data['failed_installs'] += 1
                    user_data['install_results'].append({
                        'vm_id': vm_id,
                        'ip': ip,
                        'status': 'failed',
                        'error': error_msg,
                        'source_info': source_info,
                        'log_file': log_file
                    })

                # Удаляем статус сообщение
                try:
                    await context.bot.delete_message(
                        chat_id=update.effective_chat.id,
                        message_id=status_msg.message_id
                    )
                except:
                    pass

            except Exception as e:
                logger.error(f"Ошибка при обработке VM {vm_id}: {e}")
                user_data['failed_installs'] += 1
                user_data['install_results'].append({
                    'vm_id': vm_id,
                    'status': 'failed',
                    'error': str(e)[:200]
                })
                await update.message.reply_text(f"⚠️ Исключение при обработке VM {vm_id}: {str(e)[:200]}")

        # Очищаем лог-файлы после завершения
        await cleanup_log_files(user_data)

        # Отправляем итоговый отчет
        await send_final_report(context, update.effective_chat.id, update.effective_user.id)

    except Exception as e:
        logger.error(f"Критическая ошибка при установке на список: {e}")
        await update.message.reply_text(
            f"❌ Критическая ошибка при установке на список: {str(e)[:200]}",
            reply_markup=get_main_keyboard(update.effective_user.id)
        )
    finally:
        # Удаляем операцию
        operation_id = user_data.get('operation_id')
        if operation_id:
            unregister_operation(update.effective_user.id, operation_id)


async def install_single_vm_with_semaphore(context: ContextTypes.DEFAULT_TYPE,
                                           vm_id, semaphore, task_index, chat_id):
    """Устанавливает на одну VM с использованием семафора для ограничения параллелизма"""
    async with semaphore:
        try:
            # Отправляем статус начала установки
            status_msg = await context.bot.send_message(
                chat_id=chat_id,
                text=f"🔧 Начинаю установку на VM {vm_id} (задача {task_index + 1})..."
            )

            # 1. Выполняем откат на снапшот
            await context.bot.send_message(
                chat_id=chat_id,
                text=f"🔄 Выполняю откат VM {vm_id} на снапшот..."
            )
            rollback_result = await rollback_vm(vm_id)

            if not rollback_result:
                error_msg = f"❌ Не удалось выполнить откат VM {vm_id}"
                await context.bot.send_message(chat_id=chat_id, text=error_msg)
                await update_results(context, vm_id, 'failed', error=error_msg)
                return

            await asyncio.sleep(10)  # Даем время на откат

            # 2. Получаем IP устройства
            await context.bot.send_message(
                chat_id=chat_id,
                text=f"🌐 Получаю IP для VM {vm_id}..."
            )
            ip = await get_vm_ip_agent(vm_id)

            if not ip:
                error_msg = f"❌ Не удалось получить IP для VM {vm_id}"
                await context.bot.send_message(chat_id=chat_id, text=error_msg)
                await update_results(context, vm_id, 'failed', error=error_msg)
                return

            # 3. Выполняем установку сервера
            await context.bot.send_message(
                chat_id=chat_id,
                text=f"🚀 Начинаю установку сервера на {ip} (VM ID: {vm_id})..."
            )

            # Формируем аргументы для скрипта установки
            log_file = f"install_list_{vm_id}_{int(time.time())}.log"
            args = [
                ip,
                "--telegram-chat-id", str(chat_id),
                "--log-file", log_file,
                "--bot-token", TOKEN,
                "--install-mode", "server"
            ]

            # Получаем тип установки
            install_type = context.user_data.get('install_type')
            logger.info(f"[install_single_vm] install_type: {install_type}, type: {type(install_type)}")

            # ОБРАБОТКА ТИПА УСТАНОВКИ
            if install_type == "1" or install_type == 1:
                # Из задачи GitLab
                user_id_str = str(context.user_data.get('user_id'))
                git_token = get_user_token(user_id_str)
                # git_token = registered_users.get(user_id_str, {}).get('git_token', '')
                job_id = context.user_data.get('job_id')
                args.extend([
                    "--job-id", str(job_id),
                    "--git-user-token", git_token,
                    "--install-method", "gitlab"
                ])
                source_info = f"из pipeline #{job_id}"
                logger.info(f"[install_single_vm] Тип 1: GitLab, job_id: {job_id}")

            elif install_type == "2" or install_type == 2:
                # По прямой ссылке
                version = context.user_data.get('version', 'beta2.8')
                args.extend([
                    "--version", str(version),
                    "--install-method", "direct"
                ])
                source_info = f"версии {version} (прямая ссылка)"
                logger.info(f"[install_single_vm] Тип 2: Прямая ссылка, version: {version}")

            else:  # install_type == "3" or install_type == 3 или по умолчанию
                # Из репозитория
                version = context.user_data.get('version', 'beta2.8')
                args.extend([
                    "--version", str(version),
                    "--install-method", "repo"
                ])
                source_info = f"версии {version} (из репозитория)"
                logger.info(f"[install_single_vm] Тип 3: Репозиторий, version: {version}")

            # Запускаем скрипт установки
            returncode, stdout, stderr = await run_script_async(
                INSTALL_SCRIPT_PATH,
                args,
                {}
            )

            # ЛОГИРУЕМ РЕЗУЛЬТАТ
            logger.info(f"[install_single_vm] Скрипт завершился с кодом: {returncode}")
            if stderr:
                logger.error(f"[install_single_vm] stderr: {stderr[:500]}")
            if stdout:
                logger.info(f"[install_single_vm] stdout: {stdout[:500]}")

            if returncode == 0:
                # Извлекаем информацию о дистрибутиве и порте из лог-файла
                os_name, port = extract_variables_from_log(log_file)
                port_info = f":{port}" if port != "неизвестно" else ""

                # Формируем caption для лог-файла
                caption = (
                    f"✅ Установка сервера завершена успешно!\n"
                    f"VM ID: {vm_id}\n"
                    f"Сервер: {ip}{port_info}\n"
                    f"Дистрибутив: {os_name}\n"
                    f"Источник: {source_info}"
                )

                # Отправляем лог-файл
                log_sent = await send_install_log_file(context, chat_id, log_file, caption)

                if not log_sent:
                    # Если файл не найден, отправляем текстовое сообщение
                    await context.bot.send_message(
                        chat_id=chat_id,
                        text=caption
                    )

                await update_results(context, vm_id, 'success',
                                     ip=ip, source_info=source_info,
                                     os_name=os_name, port=port, log_file=log_file)

            else:
                error_msg = stderr[:200] if stderr else "Неизвестная ошибка"
                # При ошибке также пытаемся отправить лог-файл
                if os.path.exists(log_file):
                    error_caption = (
                        f"❌ Ошибка установки!\n"
                        f"VM ID: {vm_id}\n"
                        f"IP: {ip}\n"
                        f"Источник: {source_info}\n"
                        f"Код ошибки: {returncode}"
                    )
                    await send_install_log_file(context, chat_id, log_file, error_caption)
                else:
                    await context.bot.send_message(
                        chat_id=chat_id,
                        text=f"❌ Ошибка установки на {ip} (VM ID: {vm_id})\n"
                             f"📦 Источник: {source_info}\n"
                             f"💡 Ошибка: {error_msg}"
                    )

                await update_results(context, vm_id, 'failed',
                                     ip=ip, error=error_msg,
                                     source_info=source_info, log_file=log_file)

            # Удаляем статус сообщение
            try:
                await context.bot.delete_message(
                    chat_id=chat_id,
                    message_id=status_msg.message_id
                )
            except:
                pass

        except Exception as e:
            logger.error(f"Ошибка при установке на VM {vm_id}: {e}", exc_info=True)
            await context.bot.send_message(
                chat_id=chat_id,
                text=f"⚠️ Исключение при установке на VM {vm_id}: {str(e)[:200]}"
            )
            await update_results(context, vm_id, 'failed', error=str(e)[:200])


async def update_results(context: ContextTypes.DEFAULT_TYPE, vm_id, status, **kwargs):
    """Обновляет результаты установки в user_data"""
    user_data = context.user_data

    result = {
        'vm_id': vm_id,
        'status': status,
        **kwargs
    }

    # Используем блокировку для потокобезопасного доступа
    if 'results_lock' not in user_data:
        user_data['results_lock'] = asyncio.Lock()

    async with user_data['results_lock']:
        user_data['install_results'].append(result)

        if status == 'success':
            user_data['successful_installs'] += 1
        else:
            user_data['failed_installs'] += 1


async def cleanup_log_files(user_data):
    """Очистка лог-файлов после завершения установки"""
    try:
        for result in user_data.get('install_results', []):
            log_file = result.get('log_file')
            if log_file and os.path.exists(log_file):
                try:
                    os.remove(log_file)
                    logger.info(f"Удален лог-файл: {log_file}")
                except Exception as e:
                    logger.warning(f"Не удалось удалить лог-файл {log_file}: {e}")
    except Exception as e:
        logger.error(f"Ошибка при очистке лог-файлов: {e}")


async def send_final_report(context: ContextTypes.DEFAULT_TYPE, chat_id: int, user_id: int):
    """Отправка итогового отчета с дистрибутивами"""
    user_data = context.user_data
    total_vms = len(user_data.get('vm_ids', []))
    successful = user_data.get('successful_installs', 0)
    failed = user_data.get('failed_installs', 0)

    # Вычисляем время выполнения
    execution_time_str = ""
    start_time = user_data.get('installation_start_time')
    if start_time:
        elapsed_seconds = int(time.time() - start_time)
        hours = elapsed_seconds // 3600
        minutes = (elapsed_seconds % 3600) // 60
        seconds = elapsed_seconds % 60

        if hours > 0:
            execution_time_str = f"⏱ Время выполнения: {hours:02d}:{minutes:02d}:{seconds:02d}\n"
        else:
            execution_time_str = f"⏱ Время выполнения: {minutes:02d}:{seconds:02d}\n"

    # Используем сохраненную информацию об источнике
    source_info = user_data.get('source_info', 'Неизвестно')

    # Получаем режим установки
    installation_mode = user_data.get('installation_mode', 'sequential')
    mode_text = "параллельная" if installation_mode == 'parallel' else "последовательная"

    report = (
        f"📊 ИТОГОВЫЙ ОТЧЕТ\n"
        f"{execution_time_str}"
        f"⚙️ Режим: {mode_text}\n"
        f"📦 Источник: {source_info}\n"
        f"📋 Всего устройств: {total_vms}\n"
        f"✅ Успешно: {successful}\n"
        f"❌ Неудачно: {failed}\n"
    )

    if user_data.get('install_results'):
        # Сначала успешные установки
        success_results = [r for r in user_data['install_results'] if r['status'] == 'success']
        if success_results:
            report += "\n✅ УСПЕШНЫЕ УСТАНОВКИ:\n"
            for result in success_results:
                vm_id = result['vm_id']
                ip = result.get('ip', 'N/A')
                port = result.get('port')

                # Формируем строку с IP и портом
                if port and port != 'Неизвестно':
                    ip_port = f"{ip}:{port}"
                else:
                    ip_port = ip

                report += f"• OS: {result.get('os_name', 'Неизвестно')}"
                report += f" VM {vm_id} ({ip_port})\n"

        # Затем неудачные установки
        failed_results = [r for r in user_data['install_results'] if r['status'] == 'failed']
        if failed_results:
            report += "\n❌ НЕУДАЧНЫЕ УСТАНОВКИ:\n"
            for result in failed_results:
                report += f"• VM {result.get('vm_id', 'N/A')}"
                if result.get('error'):
                    report += f" - {result['error'][:100]}"
                report += "\n"

    await context.bot.send_message(
        chat_id=chat_id,
        text=report,
        reply_markup=get_main_keyboard(user_id)
    )


def create_install_on_list_handler():
    """Создает и возвращает обработчик для установки на список устройств"""
    return ConversationHandler(
        entry_points=[
            CommandHandler('install_on_list', install_on_list_start),
            MessageHandler(filters.Regex("^Установка сервера на список VM$"), install_on_list_start)
        ],
        states={
            SELECT_METHOD: [MessageHandler(filters.TEXT & ~filters.COMMAND, select_method)],
            SELECT_MODE: [MessageHandler(filters.TEXT & ~filters.COMMAND, select_mode)],
            LIST_INSTALL_TYPE: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_list_install_type)],
            LIST_JOB_ID: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_list_job_id)],
            LIST_VERSION: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_list_version)],
            SELECT_VMS: [
                CallbackQueryHandler(handle_vm_selection_callback),
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_vm_selection_message)
            ]
        },
        fallbacks=[
            CommandHandler('cancel', back_to_main_menu),
            CommandHandler('stop', back_to_main_menu)
        ],
        per_user=True,
        allow_reentry=True
    )
