#!/bin/bash

# install_server.sh

# Загружаем все переменные (но они не экспортируются)
source .env

export LANG=ru_RU.UTF-8
export LC_ALL=ru_RU.UTF-8

# Обработка сигналов прерывания
trap 'cleanup_remote_temp_dir; send_log_entry "Установка прервана пользователем"; cleanup_log_file; exit 130' INT TERM

# Конфигурация бота
readonly CHAT_ID_FILE="/tmp/telegram_chat_id_$$.tmp"

# Функция для остановки firewalld (только если он активен)
stop_firewalld_if_exists() {
    if execute_ssh_command "systemctl is-active firewalld >/dev/null 2>&1"; then
        send_log_entry "🟡  Отключаем firewalld..."
        execute_ssh_command_with_sudo "systemctl stop firewalld && systemctl disable firewalld"
    fi
}

# Функция для проверки статуса Rudesktop
check_rude_status() {
    # Пробуем выполнить rude status и анализируем код возврата
    if execute_ssh_command_with_sudo "rude status >/dev/null 2>&1"; then
        # Команда выполнилась успешно - служба работает
        return 0
    else
        # Команда завершилась с ошибкой - служба не работает
        return 1
    fi
}

# Функция для выполнения rude reinstall, если служба не активна
execute_rude_reinstall_if_needed() {
    local remote_host="$1"
    local port="$2"
    local rude_available="$3"  # Получаем код возврата как параметр

    if [ "$rude_available" -eq 0 ]; then
        send_log_entry "✅ Выполнять rude reinstall не требуется"
        return 0
    else
        send_log_entry "🔄 Выполняем rude reinstall..."

        local reinstall_command="rude reinstall $remote_host:$port"

        if execute_ssh_command_with_sudo "$reinstall_command"; then
            send_log_entry "✅ Rude reinstall выполнен успешно"
            return 0
        else
            send_log_entry "❌ Ошибка при выполнении rude reinstall"
            return 1
        fi
    fi
}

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

# Очистка файла лога
cleanup_log_file() {
    if [ -n "$LOG_FILE" ] && [ -f "$LOG_FILE" ]; then
        # Отправляем файл перед удалением
        log_message "Дистрибутив: $os_name, Порт: $PORT"
    fi
}

# Функция для завершения с отправкой лога
finalize_with_log() {
    cleanup_log_file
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
            --bot-token)
                BOT_TOKEN="$2"
                shift; shift
                ;;
            --job-id)
                JOB_ID="$2"
                shift; shift
                ;;
            --version)
                VERSION="$2"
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
            --install-method)
                INSTALL_METHOD="$2"
                shift; shift
                ;;
            --install-mode)
                INSTALL_MODE="$2"
                shift; shift
                ;;
            *)
                if [[ -z "$REMOTE_HOST" ]]; then
                    REMOTE_HOST="$1"
                fi
                shift
                ;;
        esac
    done

    # Устанавливаем метод установки по умолчанию
    if [[ -z "$INSTALL_METHOD" ]]; then
        if [[ -n "$JOB_ID" ]]; then
            INSTALL_METHOD="gitlab"
        else
            INSTALL_METHOD="direct"
        fi
    fi

    # Устанавливаем режим установки по умолчанию
    if [[ -z "$INSTALL_MODE" ]]; then
        INSTALL_MODE="server"
    fi


    if [[ "$INSTALL_METHOD" == "gitlab" && -z "$GIT_USER_TOKEN" ]]; then
        send_log_entry "❌ ОШИБКА: GitLab токен не предоставлен для метода gitlab!"
        finalize_with_log
    fi

    if [[ -z "$REMOTE_HOST" ]]; then
        send_log_entry "❌ Ошибка: Не указаны обязательные параметры (IP)"
        exit 1
    fi

    if [[ "$INSTALL_METHOD" == "gitlab" && -n "$VERSION" ]]; then
        send_log_entry "❌ Ошибка: Для метода gitlab нельзя указывать версию"
        exit 1
    fi

    if [[ "$INSTALL_METHOD" != "gitlab" && -z "$VERSION" ]]; then
        VERSION="beta2.8"
    fi
}

# Инициализация логгирования
init_logging() {
    if [ -z "$LOG_FILE" ]; then
        LOG_FILE="rudesktop_install_$(date +%Y%m%d_%H%M%S).log"
    fi
    > "$LOG_FILE"
    exec > >(tee -a "$LOG_FILE") 2>&1
}

# Конфигурационные переменные
readonly MIN_DISK_SPACE_GB=5
readonly REMOTE_TEMP_DIR="/var/tmp/rudesktop_install"
PORT="443"
readonly ALT_PORT="445"

# Очистка временной директории на удалённом сервере
cleanup_remote_temp_dir() {
    execute_ssh_command "rm -rf '$REMOTE_TEMP_DIR' && mkdir -p '$REMOTE_TEMP_DIR'"
}

# Проверка целостности скачанного файла
check_file_integrity() {
    local file_path="$1"
    local file_type="$2"

    if ! execute_ssh_command "[ -s '$file_path' ]"; then
        send_log_entry "❌ ОШИБКА: Файл $file_path пуст или не существует!"
        return 1
    fi

    case "$file_type" in
        "zip")
            if ! execute_ssh_command "unzip -tq '$file_path'"; then
                send_log_entry "❌ ОШИБКА: ZIP-архив $file_path повреждён!"
                return 1
            fi
            ;;
        "deb"|"rpm")
            if ! execute_ssh_command "file '$file_path' | grep -q 'Debian binary package\|RPM'"; then
                send_log_entry "❌ ОШИБКА: Пакетный файл $file_path повреждён!"
                return 1
            fi
            ;;
    esac

    return 0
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

# Выполнение SSH команд
execute_ssh_command() {
    local command="$1"
    sshpass -p "$PASSWORD" ssh -o LogLevel=ERROR -o UserKnownHostsFile=/dev/null -o StrictHostKeyChecking=no "$REMOTE_USER@$REMOTE_HOST" "$command"
}

# Выполнение SSH команд с sudo
execute_ssh_command_with_sudo() {
    local command="$1"
    execute_ssh_command "echo '$PASSWORD' | sudo -S --prompt='' bash -c '$command'"
}

# Определение точного имени дистрибутива ОС
get_remote_os_name() {
    local os_name=$(execute_ssh_command "
        if grep -q '^DISTRIB_DESCRIPTION=' /etc/*release 2>/dev/null; then
            grep -h '^DISTRIB_DESCRIPTION=' /etc/*release 2>/dev/null | head -n1 | cut -d= -f2 | tr -d '\"'
        else
            grep -h '^PRETTY_NAME=' /etc/*release 2>/dev/null | head -n1 | cut -d= -f2 | tr -d '\"'
        fi
    ")
    echo "$os_name" | sed 's/[()\[\]{}]//g' | awk '{$1=$1};1'
}

# Определение семейство дистрибутива ОС
get_remote_distro() {
    local distro=$(execute_ssh_command "lsb_release -a 2>/dev/null | grep 'Distributor ID:' | awk -F: '{print \$2}' | sed 's/^ *//'")

    if [ -z "$distro" ]; then
        distro=$(execute_ssh_command "cat /etc/*release 2>/dev/null | grep -E '^ID=' | cut -d= -f2 | tr -d '\"'")
    fi

    echo "$distro" | awk '{$1=$1};1'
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
            echo "RPM_WITH_ALT_PORT"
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
        | try select(.name == "build-rudesktop-server")
        | .id' <<< "$json_response" 2>/tmp/jq_error); then

        send_log_entry "❌ Ошибка разбора JSON:"
        send_log_entry "$(</tmp/jq_error)"
        send_log_entry "Фрагмент ответа: ${json_response:0:300}"
        rm -f /tmp/jq_error
        finalize_with_log
    fi

    send_log_entry "✅ Найден job_id: $job_id для стадии build-server"
    telegram_send "✅ Найден job_id: $job_id в Pipeline $pipeline_id"

    # Проверка места на диске
    if ! check_remote_disk_space; then
        finalize_with_log
    fi

    # Загрузка артефактов
    if ! execute_ssh_command "wget --quiet --header 'PRIVATE-TOKEN: $GIT_USER_TOKEN' \
        'https://dev.corp.rudesktop.ru/api/v4/projects/3/jobs/$job_id/artifacts' \
        -O '$artifacts_zip'"; then
        send_log_entry "❌ Ошибка загрузки артефактов для job $job_id!"
        finalize_with_log
    fi

    if ! check_file_integrity "$artifacts_zip" "zip"; then
        finalize_with_log
    fi

    if ! execute_ssh_command "unzip -o '$artifacts_zip' -d '$REMOTE_TEMP_DIR'"; then
        send_log_entry "❌ Ошибка распаковки артефактов!"
        finalize_with_log
    fi

    execute_ssh_command "rm -f '$artifacts_zip'"

    if [ "$PACKAGE_TYPE" = "DEB" ]; then
        REMOTE_PACKAGE_PATH=$(execute_ssh_command "find '$REMOTE_TEMP_DIR' -type f -name '*.deb' -size +400M | head -n 1")
    else
        REMOTE_PACKAGE_PATH=$(execute_ssh_command "find '$REMOTE_TEMP_DIR' -type f -name '*.rpm' -size +400M | head -n 1")
    fi

    if [ -z "$REMOTE_PACKAGE_PATH" ]; then
        send_log_entry "❌ Не удалось найти файл пакета на удалённом сервере"
        finalize_with_log
    fi

    if ! check_file_integrity "$REMOTE_PACKAGE_PATH" "$PACKAGE_TYPE"; then
        finalize_with_log
    fi

    send_log_entry "✅ Пакет успешно загружен: ${REMOTE_PACKAGE_PATH##*/}"
    return 0
}

# Загрузка артефактов по прямой ссылке из репозитория (в документации)
download_package_from_direct_link_repo_remote() {
    local version="$1"
    local docs_link="https://rudesktop.ru/docs/${version}/docs/local_version/admin_guide/install.html"

    local page_content=$(curl -s "$docs_link") || {
        send_log_entry "❌ Ошибка получения прямой ссылки на пакет"
        finalize_with_log
    }

    local deb_link=$(echo "$page_content" | xmllint --html --xpath '//a[span[text()="Прямая ссылка на DEB-пакет"]]/@href' - 2>/dev/null | sed -e 's/^ href="\([^"]*\)"/\1/')
    local rpm_link=$(echo "$page_content" | xmllint --html --xpath '//a[span[text()="Прямая ссылка на RPM-пакет"]]/@href' - 2>/dev/null | sed -e 's/^ href="\([^"]*\)"/\1/')

    if ! check_remote_disk_space; then
        finalize_with_log
    fi

    cleanup_remote_temp_dir

    if [ "$PACKAGE_TYPE" = "DEB" ]; then
        # Используем флаг --quiet для уменьшения вывода прогресса
        if ! execute_ssh_command "wget --quiet -P '$REMOTE_TEMP_DIR' '$deb_link'"; then
            send_log_entry "❌ Ошибка загрузки DEB-пакета!"
            finalize_with_log
        fi

        REMOTE_PACKAGE_PATH=$(execute_ssh_command "find '$REMOTE_TEMP_DIR' -type f -name '*.deb' -size +400M | head -n 1")
    else
        # Используем флаг --quiet для уменьшения вывода прогресса
        if ! execute_ssh_command "wget --quiet -P '$REMOTE_TEMP_DIR' '$rpm_link'"; then
            send_log_entry "❌ Ошибка загрузки RPM-пакета!"
            finalize_with_log
        fi

        REMOTE_PACKAGE_PATH=$(execute_ssh_command "find '$REMOTE_TEMP_DIR' -type f -name '*.rpm' -size +400M | head -n 1")
    fi

    if [ -z "$REMOTE_PACKAGE_PATH" ]; then
        send_log_entry "❌ Не удалось найти файл пакета на удалённом сервере"
        finalize_with_log
    fi

    if ! check_file_integrity "$REMOTE_PACKAGE_PATH" "$PACKAGE_TYPE"; then
        finalize_with_log
    fi

    send_log_entry "✅ Пакет успешно загружен: ${REMOTE_PACKAGE_PATH##*/}"
    return 0
}

# Установка пакета на удаленном сервере
install_package() {
    local package_path="$1"
    local package_type="$2"
    local remote_host="$3"
    local migration_detected=0
    local return_code=0

    # Функция для обработки вывода
    process_output() {
        local line="$1"
        log_message "$line"

        if [ $migration_detected -eq 0 ] && echo "$line" | grep -q "Running migrations:"; then
            telegram_send "🔄 Выполняются миграции..."
            migration_detected=1
        fi
    }

    case "$package_type" in
        "RPM")
            if [ "$INSTALL_MODE" = "executor" ]; then
                execute_ssh_command_with_sudo "INSTALL_MODE=executor dnf install -y '$package_path'" | while IFS= read -r line; do
                    process_output "$line"
                done
            else
                execute_ssh_command_with_sudo "dnf install -y '$package_path'" | while IFS= read -r line; do
                    process_output "$line"
                done
            fi
            return_code=${PIPESTATUS[0]}

            if [ $return_code -eq 0 ]; then
                execute_rude_reinstall_if_needed "$remote_host" "$PORT" "$rude_available"
                return_code=$?
            fi
            ;;
        "ALT")
            if [ "$INSTALL_MODE" = "executor" ]; then
                execute_ssh_command_with_sudo "INSTALL_MODE=executor apt-get update -y && INSTALL_MODE=executor apt-get install -y '$package_path'" | while IFS= read -r line; do
                    process_output "$line"
                    return_code=$?
                done
            else
                execute_ssh_command_with_sudo "apt-get update -y && apt-get install -y '$package_path'" | while IFS= read -r line; do
                    process_output "$line"
                    return_code=$?
                done
            fi

            if [ $return_code -eq 0 ]; then
                PORT=$ALT_PORT
                execute_rude_reinstall_if_needed "$remote_host" "$PORT" "$rude_available"
                return_code=$?
            fi
            ;;
        "RPM_WITH_ALT_PORT")
            if [ "$INSTALL_MODE" = "executor" ]; then
                execute_ssh_command_with_sudo "INSTALL_MODE=executor dnf install -y '$package_path'" | while IFS= read -r line; do
                    process_output "$line"
                done
            else
                execute_ssh_command_with_sudo "dnf install -y '$package_path'" | while IFS= read -r line; do
                    process_output "$line"
                done
            fi
            return_code=${PIPESTATUS[0]}
            if [ $return_code -eq 0 ]; then
                PORT=$ALT_PORT
                execute_rude_reinstall_if_needed "$remote_host" "$PORT" "$rude_available"
                return_code=$?
            fi
            ;;
        "DEB")
            if [ "$INSTALL_MODE" = "executor" ]; then
                execute_ssh_command_with_sudo "apt-get update -y && INSTALL_MODE=executor DEBIAN_FRONTEND=noninteractive apt-get install -y --allow-downgrades --reinstall '$package_path'" | while IFS= read -r line; do
                    process_output "$line"
                done
            else
                execute_ssh_command_with_sudo "apt-get update -y && DEBIAN_FRONTEND=noninteractive apt-get install -y --allow-downgrades --reinstall '$package_path'" | while IFS= read -r line; do
                    process_output "$line"
                done
            fi
            return_code=${PIPESTATUS[0]}
            ;;
    esac

    if [ $return_code -ne 0 ]; then
        telegram_send "❌ Ошибка установки пакета! Код возврата: $return_code"
        return 1
    fi

    return 0
}

# Добавление репозитория для DEB-систем
add_repo_deb() {
    # Проверяем, существует ли уже репозиторий
    if execute_ssh_command "[ -f /etc/apt/sources.list.d/rudesktop.list ]"; then
        local existing_repo=$(execute_ssh_command "cat /etc/apt/sources.list.d/rudesktop.list")
        local expected_pattern="https://storage.rudesktop.ru/repos/$version"

        if echo "$existing_repo" | grep -q "$expected_pattern"; then
            send_log_entry "✅ Репозиторий уже существует в /etc/apt/sources.list.d/rudesktop.list"
            return 0
        else
            send_log_entry "🟡 Файл репозитория существует, но содержит другую версию. Перезаписываем."
        fi
    fi

    # Добавляем репозиторий для DEB
    execute_ssh_command_with_sudo "mkdir -p /usr/share/keyrings/"

    if ! execute_ssh_command_with_sudo "wget -qO - https://storage.rudesktop.ru/repos/$version/rudesktop.gpg | gpg --yes --dearmor -o /usr/share/keyrings/rudesktop.gpg"; then
        send_log_entry "❌ Ошибка добавления GPG ключа"
        return 1
    fi
    send_log_entry "✅ GPG ключ успешно добавлен в /usr/share/keyrings/rudesktop.gpg"

    if ! execute_ssh_command_with_sudo "cat > /etc/apt/sources.list.d/rudesktop.list <<EOF
deb [signed-by=/usr/share/keyrings/rudesktop.gpg] https://storage.rudesktop.ru/repos/$version $version non-free
EOF"; then
        send_log_entry "❌ Ошибка добавления репозитория"
        return 1
    fi

    # Проверяем содержимое файла
    local repo_content=$(execute_ssh_command "cat /etc/apt/sources.list.d/rudesktop.list")
    local trimmed_content=$(echo "$repo_content" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
    local expected_content="deb [signed-by=/usr/share/keyrings/rudesktop.gpg] https://storage.rudesktop.ru/repos/$version $version non-free"

    if [ "$trimmed_content" = "$expected_content" ]; then
        send_log_entry "✅ Репозиторий успешно добавлен в /etc/apt/sources.list.d/rudesktop.list"
    else
        send_log_entry "❌ Содержимое файла не соответствует ожидаемому"
        send_log_entry "Ожидалось: $expected_content"
        send_log_entry "Получено: $repo_content"
        return 1
    fi

    if ! execute_ssh_command_with_sudo "apt-get update -y"; then
        send_log_entry "❌ Ошибка обновления пакетов"
        return 1
    fi
    send_log_entry "✅ Список пакетов успешно обновлен"
}

# Добавление репозитория для RPM-систем
add_repo_rpm(){
    send_log_entry "📝 Добавляю репозиторий Rudesktop для RPM-систем"

    # Проверяем, существует ли уже репозиторий
    if execute_ssh_command "[ -f /etc/yum.repos.d/rudesktop.repo ]"; then
        local existing_repo=$(execute_ssh_command "cat /etc/yum.repos.d/rudesktop.repo")
        local expected_pattern="https://storage.rudesktop.ru/repos/$version/rpms"

        if echo "$existing_repo" | grep -q "$expected_pattern"; then
            send_log_entry "✅ Репозиторий уже существует в /etc/yum.repos.d/rudesktop.repo"
            return 0
        else
            send_log_entry "🟡 Файл репозитория существует, но содержит другую версию. Перезаписываем."
        fi
    fi

    if ! execute_ssh_command_with_sudo "cat > /etc/yum.repos.d/rudesktop.repo <<EOF
[rudesktop]
name=Rudesktop
baseurl=https://storage.rudesktop.ru/repos/$version/rpms
gpgcheck=0
enabled=1
EOF"; then
        send_log_entry "❌ Ошибка создания файла репозитория"
        return 1
    fi

    # Проверяем содержимое файла репозитория
    local repo_content=$(execute_ssh_command "cat /etc/yum.repos.d/rudesktop.repo")
    local expected_content="[rudesktop]
name=Rudesktop
baseurl=https://storage.rudesktop.ru/repos/$version/rpms
gpgcheck=0
enabled=1"

    if [ "$repo_content" = "$expected_content" ]; then
        send_log_entry "✅ Репозиторий успешно добавлен в /etc/yum.repos.d/rudesktop.repo"
    else
        send_log_entry "❌ Содержимое файла репозитория не соответствует ожидаемому"
        send_log_entry "Ожидалось: $expected_content"
        send_log_entry "Получено: $repo_content"
        return 1
    fi
}

# Установка из репозитория
install_from_repository() {
    local version="$1"
    local package_type="$2"
    local remote_host="$3"
    local migration_detected=0
    local return_code=0

    # Функция для обработки вывода
    process_output() {
        local line="$1"
        log_message "$line"

        if [ $migration_detected -eq 0 ] && echo "$line" | grep -q "Running migrations:"; then
            telegram_send "🔄 Выполняются миграции..."
            migration_detected=1
        fi
    }

    send_log_entry "🔧 Начинаю установку из репозитория версии $version"

    case "$PACKAGE_TYPE" in
        "DEB")
            if ! add_repo_deb; then
                send_log_entry "❌ Ошибка добавления репозитория DEB"
                return 1
            fi

            if [ "$INSTALL_MODE" = "executor" ]; then
                send_log_entry "⬇️ Начинаю установку точки распространения"
                if ! execute_ssh_command_with_sudo "INSTALL_MODE=executor DEBIAN_FRONTEND=noninteractive apt-get install rudesktop-server -y"; then
                    send_log_entry "❌ Ошибка установки пакета"
                    return 1
                fi
            else
                send_log_entry "⬇️ Начинаю установку rudesktop-server"
                if ! execute_ssh_command_with_sudo "DEBIAN_FRONTEND=noninteractive apt-get install rudesktop-server -y"; then
                    send_log_entry "❌ Ошибка установки пакета"
                    return 1
                fi
            fi
            send_log_entry "✅ Пакет rudesktop-server успешно установлен"
            ;;

        "RPM")
            if ! add_repo_rpm; then
                send_log_entry "❌ Ошибка добавления репозитория RPM"
                return 1
            fi

            if [ "$INSTALL_MODE" = "executor" ]; then
                send_log_entry "⬇️ Начинаю установку точки распространения"
                execute_ssh_command_with_sudo "INSTALL_MODE=executor dnf install -y rudesktop-server" | while IFS= read -r line; do
                    process_output "$line"
                done
            else
                send_log_entry "⬇️ Начинаю установку rudesktop-server"
                execute_ssh_command_with_sudo "dnf install -y rudesktop-server" | while IFS= read -r line; do
                    process_output "$line"
                done
            fi
            return_code=${PIPESTATUS[0]}
            if [ $return_code -eq 0 ]; then
                execute_rude_reinstall_if_needed "$remote_host" "$PORT" "$rude_available"
                return_code=$?
            fi
            ;;
    "ALT")
        send_log_entry "❌ Репозиторий доступен для DEB, РЕД ОС, AlterOS и МСВСфера. Для установки на другие операционные системы используйте другие методы установки!"
        return 1
        ;;
    "RPM_WITH_ALT_PORT")
        send_log_entry "❌ Репозиторий доступен для DEB, РЕД ОС, AlterOS и МСВСфера. Для установки на другие операционные системы используйте другие методы установки!"
        return 1
        ;;
        *)
            send_log_entry "❌ Неизвестный тип пакета для установки из репозитория"
            return 1
            ;;
    esac

    send_log_entry "✅ Установка из репозитория завершена"
    return 0
}

# Создание суперпользователя
create_superuser() {
    local output
    output=$(expect << EOF
        set timeout 30
        spawn sshpass -p "$PASSWORD" ssh -t -o StrictHostKeyChecking=no "$REMOTE_USER@$REMOTE_HOST" "sudo -S rude createsuperuser"

        expect {
            "password for" { send "$PASSWORD\r"; exp_continue }
            "пароль для" { send "$PASSWORD\r"; exp_continue }
            timeout {
                send_user "\nТаймаут ожидания приглашения\n"
                exit 3
            }
            "Логин:" {
                send -- "$SUPERUSER_LOGIN\r"
                exp_continue
            }
            "Error: That Логин is already taken." {
                send_user "SUPERUSER_EXISTS"
                exit 1
            }
            "Электронная почта:" {
                send -- "$SUPERUSER_EMAIL\r"
                exp_continue
            }
            "Password:" {
                send -- "$SUPERUSER_PASSWORD\r"
                exp_continue
            }
            "Password (again):" {
                send -- "$SUPERUSER_PASSWORD\r"
                exp_continue
            }
            eof { exit 0 }
        }

        exit 2
EOF
    )

    local exit_code=$?

    # Логируем вывод для отладки
    log_message "Создание суперпользователя: $output"

    # Обработка специального случая существующего пользователя
    if [[ "$output" == *"SUPERUSER_EXISTS"* ]]; then
        return 1
    fi

    return $exit_code
}

# Проверка логов на ошибки
check_for_errors() {
    if grep -q "E: Произошли ошибки при выполнении транзакции" "$LOG_FILE" || \
       grep -q "E: Ошибка: Ошибка при проверке транзакции:" "$LOG_FILE"; then
        send_log_entry "❌ Обнаружены ошибки в процессе установки"
        return 1
    fi
    # Используем -E для более сложного паттерна
    if grep -q -E "Пакет .*rudesktop-server.*уже установлен" "$LOG_FILE"; then
        send_log_entry "❌ Пакет rudesktop-server данной версии уже установлен"
        return 1
    fi
    if grep -q "Для работы требуется PostgreSQL версии 14 или выше." "$LOG_FILE"; then
        send_log_entry "❌ Для работы требуется PostgreSQL версии 14 или выше."
        return 1
    fi
    if grep -q "Conflicting migrations detected" "$LOG_FILE"; then
        send_log_entry "❌ Обнаружен конфликт миграции"
        return 1
    fi

    return 0
}

# Основной процесс установки
main() {
    parse_arguments "$@"
    init_logging

    # Отладочная информация
    log_message "🔧 Начинаю установку в режиме: $INSTALL_MODE"
    log_message "🔧 Метод установки: $INSTALL_METHOD"

    if [ "$INSTALL_METHOD" = "gitlab" ]; then
      log_message "🔧 Pipeline: $JOB_ID"
    else
      log_message "🔧 Версия: $VERSION"
    fi
    log_message "🔧 Хост: $REMOTE_HOST"

    # Проверка доступности сервера
    if ! ping -c 2 "$REMOTE_HOST" &> /dev/null; then
        send_log_entry "❌ ОШИБКА: Сервер $REMOTE_HOST недоступен!"
        finalize_with_log
    fi

    cleanup_remote_temp_dir

    # Установка зависимостей
    if ! check_and_install_remote_deps; then
        send_log_entry "❌ Не удалось установить необходимые пакеты на удалённом сервере"
        finalize_with_log
    fi

    # Определение дистрибутива
    local os_name=$(get_remote_os_name)
    local distro=$(get_remote_distro)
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

    send_log_entry "🟢 Устройство доступно 🍌 \nℹ️ Дистрибутив: $os_name, тип пакета: $PACKAGE_TYPE \n⬇️ Начинаю установку методом: $INSTALL_METHOD"

    # Проверка наличия rude до установки (нужно для пропуска rude restart)
    check_rude_status
    rude_available=$?

    # Функция для остановки firewalld (только если он активен)
    stop_firewalld_if_exists

    # Выбор метода установки
    case "$INSTALL_METHOD" in
        "gitlab")
            if ! download_job_artifacts_remote "$JOB_ID"; then
                finalize_with_log
            fi
            ;;
        "direct")
            if ! download_package_from_direct_link_repo_remote "$VERSION"; then
                finalize_with_log
            fi
            ;;
        "repo")
            if ! install_from_repository "$VERSION" "$PACKAGE_TYPE" "$REMOTE_HOST"; then
                finalize_with_log
            fi
            ;;
        *)
            send_log_entry "❌ Неизвестный метод установки: $INSTALL_METHOD"
            finalize_with_log
            ;;
    esac

    # Установка пакета (только для методов gitlab и direct)
    if [[ "$INSTALL_METHOD" != "repo" && -n "$REMOTE_PACKAGE_PATH" ]]; then
        if ! install_package "$REMOTE_PACKAGE_PATH" "$PACKAGE_TYPE" "$REMOTE_HOST"; then
          # Проверка ошибок
          if ! check_for_errors; then
              finalize_with_log
          fi
        fi
    fi

    # Проверка ошибок
    if ! check_for_errors; then
        finalize_with_log
    fi

    # Создание суперпользователя (только для режима server)
    if [ "$INSTALL_MODE" != "executor" ]; then
        create_superuser
        superuser_status=$?

        case $superuser_status in
            0)
                send_log_entry "✅ Суперпользователь $SUPERUSER_LOGIN успешно создан"
                ;;
            1)
                send_log_entry "ℹ️ Суперпользователь $SUPERUSER_LOGIN уже существует"
                ;;
            2)
                send_log_entry "❌ Ошибка ввода при создании суперпользователя"
                ;;
            3)
                send_log_entry "❌ Таймаут при создании суперпользователя"
                ;;
            *)
                send_log_entry "❌ Неизвестная ошибка при создании суперпользователя (код $superuser_status)"
                ;;
        esac
    else
        send_log_entry "✅ Установка в режиме точки распространения завершена. Суперпользователь не создается."
    fi

    # Финализация
    cleanup_remote_temp_dir
    cleanup_log_file
    exit 0
}

main "$@"