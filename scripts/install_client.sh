#!/bin/bash

# install_client.sh

# Загружаем все переменные (но они не экспортируются)
source .env

# Обработка сигналов прерывания
trap 'cleanup_remote_temp_dir; send_log_entry "Установка прервана пользователем"; exit 130' INT TERM

# Конфигурация бота
readonly CHAT_ID_FILE="/tmp/telegram_chat_id_$$.tmp"

# Функция для отправки сообщений в Telegram
telegram_send() {
    local message="$1"

    # Проверяем, что BOT_TOKEN установлен
    if [ -z "$BOT_TOKEN" ]; then
        log_message "ERROR: BOT_TOKEN is not set. Cannot send message to Telegram."
        return 1
    fi

    if [ -f "$CHAT_ID_FILE" ]; then
        local chat_id=$(cat "$CHAT_ID_FILE")
        curl -s -X POST \
            -H "Content-Type: application/json" \
            -d "{\"chat_id\":\"$chat_id\",\"text\":\"$message\",\"parse_mode\":\"markdown\"}" \
            "https://api.telegram.org/bot$BOT_TOKEN/sendMessage" > /dev/null
    else
        log_message "ERROR: CHAT_ID_FILE not found. Cannot send message."
    fi
}

# Функция для записи логов (без отправки в бот)
log_message() {
    local message="$1"
    local log_entry="[$(date '+%Y-%m-%d %H:%M:%S')] $message"

    # Запись в файл лога
    if [ -n "$LOG_FILE" ]; then
        echo "$log_entry" >> "$LOG_FILE"
    fi
}

# Функция для отправки сообщений в бот и логирования
send_log_entry() {
    local message="$1"
    log_message "$message"
    telegram_send "$message"
}

# Функция для завершения с отправкой лога
finalize_with_log() {
    # Теперь НЕ отправляем лог здесь, оставляем это боту
    exit 1
}

# Парсинг аргументов
parse_arguments() {
    while [[ $# -gt 0 ]]; do
        case $1 in
            --git-user-token)
                GIT_USER_TOKEN="$2"
                shift; shift
                ;;
            --pipeline-id)
                JOB_ID="$2"
                shift; shift
                ;;
            --telegram-chat-id)
                TELEGRAM_CHAT_ID="$2"
                echo "$TELEGRAM_CHAT_ID" > "$CHAT_ID_FILE"
                shift; shift
                ;;
            --log-file)
                LOG_FILE="$2"
                shift; shift
                ;;
            --bot-token)
                BOT_TOKEN="$2"
                shift; shift
                ;;
            *)
                REMOTE_HOST="$1"
                shift
                ;;
        esac
    done

    # Проверяем обязательные параметры
    if [[ -z "$JOB_ID" ]]; then
        send_log_entry "❌ ОШИБКА: Не указан номер pipeline!"
        exit 1
    fi

    if [[ -z "$GIT_USER_TOKEN" ]]; then
        send_log_entry "❌ ОШИБКА: GitLab токен не предоставлен!"
        exit 1
    fi

    if [[ -z "$REMOTE_HOST" ]]; then
        send_log_entry "❌ ОШИБКА: Не указан IP-адрес!"
        exit 1
    fi
}


# Инициализация логгирования
init_logging() {
    if [ -z "$LOG_FILE" ]; then
        LOG_FILE="rudesktop_client_install_$(date +%Y%m%d_%H%M%S).log"
    fi
    > "$LOG_FILE"
    exec > >(tee -a "$LOG_FILE") 2>&1
}

# Конфигурационные переменные
readonly MIN_DISK_SPACE_GB=5
readonly REMOTE_TEMP_DIR="/var/tmp/rudesktop_install"

# Очистка временной директории на удалённом сервере
cleanup_remote_temp_dir() {
    execute_ssh_command "rm -rf '$REMOTE_TEMP_DIR' && mkdir -p '$REMOTE_TEMP_DIR'"
}

# Выполнение SSH команд
execute_ssh_command() {
    local command="$1"
    sshpass -p "$PASSWORD" ssh -o UserKnownHostsFile=/dev/null -o StrictHostKeyChecking=no "$REMOTE_USER@$REMOTE_HOST" "$command"
}

# Выполнение SSH команд с sudo
execute_ssh_command_with_sudo() {
    local command="$1"
    execute_ssh_command "echo '$PASSWORD' | sudo -S --prompt='' bash -c '$command'"
}


# Проверка и установка необходимых пакетов на удалённом сервере
check_and_install_remote_deps() {
    if ! execute_ssh_command "command -v wget" >/dev/null 2>&1; then
        if ! execute_ssh_command_with_sudo "apt-get install -y wget || yum install -y wget || dnf install -y wget"; then
            send_log_entry "❌ Ошибка установки wget!"
            return 1
        fi
    fi

    if ! execute_ssh_command "command -v unzip" >/dev/null 2>&1; then
        if ! execute_ssh_command_with_sudo "apt-get install -y unzip || yum install -y unzip || dnf install -y unzip"; then
            send_log_entry "❌ Ошибка установки unzip!"
            return 1
        fi
    fi

    if ! execute_ssh_command "command -v file" >/dev/null 2>&1; then
        if ! execute_ssh_command_with_sudo "apt-get install -y file || yum install -y file || dnf install -y file"; then
            send_log_entry "❌ Ошибка установки file!"
            return 1
        fi
    fi

    return 0
}

# Проверка свободного места на удалённом сервере
check_remote_disk_space() {
    local free_space_kb=$(execute_ssh_command "df -k / | tail -1 | awk '{print \$4}'")
    local free_space_gb=$((free_space_kb / 1024 / 1024))

    if [ "$free_space_gb" -lt "$MIN_DISK_SPACE_GB" ]; then
        send_log_entry "❌ ОШИБКА: Недостаточно свободного места на удалённом сервере!\n⚠️ Требуется минимум: ${MIN_DISK_SPACE_GB}GB \n⚠️ Доступно: ${free_space_gb}GB"
        return 1
    fi

    return 0
}

# Определение типа пакета
determine_package_type() {
    local distro="$1"
    case "$distro" in
        "Debian"|"Ubuntu"|"AstraLinux"|"debian"|"ubuntu"|"astra"|"Astra"|"Uncom"|"uncom")
            echo "DEB"
            ;;
        "RED SOFT"|"Rosa"|"rosa")
            echo "RPM"
            ;;
        "ALT"|"alt")
            echo "ALT"
            ;;
        "MSVSphere"|"sphere"|"centos"|"rhel"|"fedora"|"rocky")
            echo "ALT"
            ;;
        *)
            echo "UNKNOWN"
            ;;
    esac
}

# Загрузка артефактов GitLab
download_job_artifacts_remote() {
    local pipeline_id="$1"
    local artifacts_zip="$REMOTE_TEMP_DIR/artifacts.zip"

    # 1. Получаем job_id для стадии "build-server"
    local api_url="https://dev.corp.rudesktop.ru/api/v4/projects/3/pipelines/$pipeline_id/jobs?scope=success"
    local json_response http_status job_id

    # Выполняем запрос с идентификацией ошибок
    IFS= read -rd '' json_response < <(curl -s -w "\n%{http_code}" -H "PRIVATE-TOKEN: $GIT_USER_TOKEN" "$api_url")
    http_status="${json_response##*$'\n'}"
    json_response="${json_response%$'\n'*}"

    # Обработка HTTP-ошибок
    if [[ ! "$http_status" =~ ^2 ]]; then
        send_log_entry "❌ Ошибка API (HTTP $http_status) при запросе пайплайна $pipeline_id"
        send_log_entry "Ответ сервера: ${json_response:0:200}"
        finalize_with_log
    fi

    # Проверка на пустой ответ
    if [[ -z "$json_response" ]]; then
        send_log_entry "❌ Пустой ответ от API для пайплайна $pipeline_id"
        finalize_with_log
    fi

    # Парсинг JSON с расширенной диагностикой
    if ! job_id=$(jq -r '.[]
        | try select(.name == "build-rudesktop-linux")
        | .id' <<< "$json_response" 2>/tmp/jq_error); then

        send_log_entry "❌ Ошибка разбора JSON:"
        send_log_entry "$(</tmp/jq_error)"
        send_log_entry "Фрагмент ответа: ${json_response:0:300}"
        rm -f /tmp/jq_error
        finalize_with_log
    fi

    send_log_entry "✅ Найден job_id: $job_id для стадии build-rudesktop-linux"
    telegram_send "✅ Найден job_id: $job_id в Pipeline $pipeline_id"

    # Проверка места на диске
    if ! check_remote_disk_space; then
        finalize_with_log
    fi

    # Загружаем артефакты
    if ! execute_ssh_command "mkdir -p '$REMOTE_TEMP_DIR' && cd '$REMOTE_TEMP_DIR' && wget --tries=3 --timeout=30 --quiet --header 'PRIVATE-TOKEN: $GIT_USER_TOKEN' 'https://dev.corp.rudesktop.ru/api/v4/projects/3/jobs/$job_id/artifacts' -O '$artifacts_zip'"; then
        send_log_entry "❌ Ошибка загрузки артефактов!"
        finalize_with_log
    fi

    # Ждем завершения загрузки
    local max_attempts=30
    local attempt=1
    local last_size=0
    local stable_count=0

    while [ $attempt -le $max_attempts ]; do
        local current_size=$(execute_ssh_command "stat -c%s '$artifacts_zip' 2>/dev/null || echo 0")

        if [ "$current_size" -eq "$last_size" ]; then
            stable_count=$((stable_count + 1))
            if [ $stable_count -ge 3 ]; then
                break
            fi
        else
            stable_count=0
            last_size=$current_size
        fi

        sleep 2
        attempt=$((attempt + 1))
    done

    # Проверяем целостность архива
    if ! execute_ssh_command "unzip -tq '$artifacts_zip'"; then
        send_log_entry "❌ ZIP-архив повреждён!"
        finalize_with_log
    fi

    # Распаковываем артефакты
    if ! execute_ssh_command "unzip -o '$artifacts_zip' -d '$REMOTE_TEMP_DIR'"; then
        send_log_entry "❌ Ошибка распаковки артефактов!"
        finalize_with_log
    fi

    # Удаляем архив
    execute_ssh_command "rm -f '$artifacts_zip'"

    # Ищем пакет
    if [ "$PACKAGE_TYPE" = "DEB" ]; then
        REMOTE_PACKAGE_PATH=$(execute_ssh_command "find '$REMOTE_TEMP_DIR' -type f -name '*.deb' | head -n 1")
    elif [ "$PACKAGE_TYPE" = "RPM" ]; then
        REMOTE_PACKAGE_PATH=$(execute_ssh_command "find '$REMOTE_TEMP_DIR' -type f -name '*.rpm' ! -name '*alt*' | head -n 1")
    elif [ "$PACKAGE_TYPE" = "ALT" ]; then
        REMOTE_PACKAGE_PATH=$(execute_ssh_command "find '$REMOTE_TEMP_DIR' -type f -name 'rudesktop-alt-*.rpm' | head -n 1")
    fi

    if [ -z "$REMOTE_PACKAGE_PATH" ]; then
        send_log_entry "❌ Не удалось найти файл пакета на удалённом сервере"
        finalize_with_log
    fi

    # Проверяем, что файл существует и имеет ненулевой размер
    if ! execute_ssh_command "[ -s '$REMOTE_PACKAGE_PATH' ]"; then
        send_log_entry "❌ Файл пакета пуст или не существует: $REMOTE_PACKAGE_PATH"
        finalize_with_log
    fi

    send_log_entry "✅ Пакет успешно загружен: ${REMOTE_PACKAGE_PATH##*/}"
    return 0
}

# Установка пакета на удаленном сервере
install_package() {
    local package_path="$1"
    local package_type="$2"
    local return_code=0

    # Функция для обработки вывода
    process_output() {
        local line="$1"
        log_message "$line"  # Записываем в лог-файл без отправки в бот
    }

    # Проверяем существование файла перед установкой
    if ! execute_ssh_command "[ -f '$package_path' ]"; then
        send_log_entry "❌ Файл пакета не существует: $package_path"
        execute_ssh_command "ls -la '$REMOTE_TEMP_DIR'"
        return 1
    fi

    # Проверяем права доступа к файлу
    if ! execute_ssh_command "[ -r '$package_path' ]"; then
        send_log_entry "❌ Нет прав на чтение файла: $package_path"
        execute_ssh_command "ls -la '$package_path'"
        return 1
    fi

    case "$package_type" in
        "RPM")
            send_log_entry "📦 Устанавливаю RPM-пакет..."
            execute_ssh_command_with_sudo "dnf install -y '$package_path'" | while IFS= read -r line; do
                process_output "$line"
            done
            return_code=${PIPESTATUS[0]}
            ;;
        "ALT")
            send_log_entry "📦 Устанавливаю ALT-пакет..."
            execute_ssh_command_with_sudo "apt-get install -y '$package_path'" | while IFS= read -r line; do
                process_output "$line"
            done
            return_code=${PIPESTATUS[0]}
            ;;
        "DEB")
            send_log_entry "📦 Устанавливаю DEB-пакет..."
            execute_ssh_command_with_sudo "apt-get install -y --reinstall '$package_path'" | while IFS= read -r line; do
                process_output "$line"
            done
            return_code=${PIPESTATUS[0]}
            ;;
    esac

    if [ $return_code -ne 0 ]; then
        telegram_send "❌ Ошибка установки пакета! Код возврата: $return_code"
        return 1
    fi

    return 0
}


# Проверка логов на ошибки
check_for_errors() {
    if grep -q "E: Произошли ошибки при выполнении транзакции" "$LOG_FILE" || \
       grep -q "E: Ошибка: Ошибка при проверке транзакции:" "$LOG_FILE"; then
        send_log_entry "❌ Обнаружены ошибки в процессе установки"
        return 1
    fi
    return 0
}

# Основной процесс установки
main() {
    parse_arguments "$@"
    init_logging

    # Проверка доступности сервера
    if ! ping -c 2 "$REMOTE_HOST" &> /dev/null; then
        send_log_entry "❌ ОШИБКА: Сервер $REMOTE_HOST недоступен!"
        finalize_with_log
    fi

    cleanup_remote_temp_dir

    # Установка зависимостей и получение информации о дистрибутиве
    if ! check_and_install_remote_deps; then
        send_log_entry "❌ Не удалось установить необходимые пакеты на удалённом сервере"
        finalize_with_log
    fi

    # Определяем тип дистрибутива
    local distro_info=$(execute_ssh_command "cat /etc/*release 2>/dev/null | grep -E \"^(ID|NAME)=\" | head -2")
    local distro=$(echo "$distro_info" | grep -oP '(?<=^ID=).*' | tr -d '"' || echo "unknown")

    PACKAGE_TYPE=$(determine_package_type "$distro")

    if [ "$PACKAGE_TYPE" = "UNKNOWN" ]; then
        if execute_ssh_command "command -v apt" &> /dev/null; then
            PACKAGE_TYPE="DEB"
        elif execute_ssh_command "command -v dnf" &> /dev/null; then
            PACKAGE_TYPE="RPM"
        elif execute_ssh_command "command -v yum" &> /dev/null; then
            PACKAGE_TYPE="RPM"
        else
            send_log_entry "❌ ОШИБКА: Не удалось определить тип пакета!"
            finalize_with_log
        fi
    fi

    send_log_entry "🟢 Устройство доступно \nℹ️ Дистрибутив: $distro, тип пакета: $PACKAGE_TYPE \n⬇️ Начинаю загрузку пакета на устройство"

    # Загрузка пакета
    if ! download_job_artifacts_remote "$JOB_ID"; then
        finalize_with_log
    fi

    # Установка пакета
    if ! install_package "$REMOTE_PACKAGE_PATH" "$PACKAGE_TYPE"; then
        finalize_with_log
    fi

    check_for_errors

    exit 0
}

main "$@"