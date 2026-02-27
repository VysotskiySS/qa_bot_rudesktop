#!/bin/bash

# Загружаем все переменные (но они не экспортируются)
source .env

# setup_executor.sh
# Обработка сигналов прерывания
trap 'send_log_entry "Настройка прервана пользователем"; exit 130' INT TERM

# Конфигурация бота
readonly CHAT_ID_FILE="/tmp/telegram_chat_id_$$.tmp"

# Функция для отправки сообщений в Telegram
telegram_send() {
    local message="$1"

    if [ -z "$BOT_TOKEN" ]; then
        log_message "ERROR: BOT_TOKEN is not set. Cannot send message to Telegram."
        return 1
    fi

    if [ -f "$CHAT_ID_FILE" ]; then
        local chat_id
        chat_id=$(cat "$CHAT_ID_FILE")
        if ! curl -s -X POST \
            -H "Content-Type: application/json" \
            -d "{\"chat_id\":\"$chat_id\",\"text\":\"$message\",\"parse_mode\":\"markdown\"}" \
            "https://api.telegram.org/bot$BOT_TOKEN/sendMessage" > /dev/null; then
            log_message "WARNING: Failed to send Telegram message"
        fi
    else
        log_message "ERROR: CHAT_ID_FILE not found. Cannot send message."
    fi
}

# Функция для записи логов
log_message() {
    local message="$1"
    local log_entry="[$(date '+%Y-%m-%d %H:%M:%S')] $message"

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

# Функция для логирования без отправки
log_only_entry() {
    local message="$1"
    log_message "$message"
}

# Парсинг аргументов
parse_arguments() {
    while [[ $# -gt 0 ]]; do
        case $1 in
            --server-ip)
                SERVER_IP="$2"
                shift 2
                ;;
            --executer-ip)
                EXECUTER_IP="$2"
                shift 2
                ;;
            --telegram-chat-id)
                TELEGRAM_CHAT_ID="$2"
                echo "$TELEGRAM_CHAT_ID" > "$CHAT_ID_FILE"
                shift 2
                ;;
            --log-file)
                LOG_FILE="$2"
                shift 2
                ;;
            --bot-token)
                BOT_TOKEN="$2"
                shift 2
                ;;
            *)
                log_message "WARNING: Unknown option $1"
                shift
                ;;
        esac
    done

    # Валидация обязательных параметров
    if [[ -z "$SERVER_IP" ]]; then
        echo "❌ ОШИБКА: Не указан IP-адрес сервера!" >&2
        exit 1
    fi

    if [[ -z "$EXECUTER_IP" ]]; then
        echo "❌ ОШИБКА: Не указан IP-адрес точки распространения!" >&2
        exit 1
    fi

    # Проверка формата IP-адресов
    if ! [[ "$SERVER_IP" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        echo "❌ ОШИБКА: Неверный формат IP-адреса сервера: $SERVER_IP" >&2
        exit 1
    fi

    if ! [[ "$EXECUTER_IP" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        echo "❌ ОШИБКА: Неверный формат IP-адреса точки распространения: $EXECUTER_IP" >&2
        exit 1
    fi
}

# Инициализация логгирования
init_logging() {
    if [ -z "$LOG_FILE" ]; then
        LOG_FILE="setup_executor_$(date +%Y%m%d_%H%M%S).log"
    fi
    # Создаем директорию для логов если нужно
    local log_dir
    log_dir=$(dirname "$LOG_FILE")
    if [ "$log_dir" != "." ] && [ ! -d "$log_dir" ]; then
        mkdir -p "$log_dir"
    fi
    > "$LOG_FILE"
    exec > >(tee -a "$LOG_FILE") 2>&1
}


# Выполнение SSH команд с обработкой ошибок
execute_ssh_command() {
    local host="$1"
    local command="$2"
    local max_retries=3
    local retry_count=0
    local exit_code=0

    while [ $retry_count -lt $max_retries ]; do
        if sshpass -p "$PASSWORD" ssh -o LogLevel=ERROR -o ConnectTimeout=10 -o UserKnownHostsFile=/dev/null -o StrictHostKeyChecking=no "$REMOTE_USER@$host" "$command"; then
            return 0
        else
            exit_code=$?
            retry_count=$((retry_count + 1))
            if [ $retry_count -lt $max_retries ]; then
                log_message "WARNING: SSH command failed (attempt $retry_count/$max_retries), retrying..."
                sleep 2
            fi
        fi
    done

    log_message "ERROR: SSH command failed after $max_retries attempts: $command"
    return $exit_code
}

# Выполнение SSH команд с sudo
execute_ssh_command_with_sudo() {
    local host="$1"
    local command="$2"
    execute_ssh_command "$host" "echo '$PASSWORD' | sudo -S --prompt='' bash -c '$command'"
}

# Улучшенная проверка файлов с sudo и диагностикой
check_remote_file_exists() {
    local host="$1"
    local file_path="$2"

    # Сначала пробуем с sudo
    if execute_ssh_command_with_sudo "$host" "test -f '$file_path'"; then
        return 0
    fi

    # Если с sudo не получилось, пробуем без sudo для диагностики
    if execute_ssh_command "$host" "test -f '$file_path'"; then
        log_message "INFO: File exists but may require sudo: $file_path"
        return 0
    fi

    # Если файл не найден, получаем информацию о директории для диагностики
    local dir_path
    dir_path=$(dirname "$file_path")
    log_message "DEBUG: Checking directory contents: $dir_path"
    execute_ssh_command_with_sudo "$host" "ls -la '$dir_path' 2>/dev/null || echo 'Cannot access directory'"

    return 1
}

# Определение типа пакета
determine_package_type() {
    local distro="$1"
    case "$distro" in
        "Debian"|"Ubuntu"|"AstraLinux"|"debian"|"ubuntu"|"astra"|"Astra"|"Uncom"|"uncom")
            echo "DEB"
            ;;
        "RED SOFT"|"redos"|"Rosa"|"rosa"|"ALT"|"alt"|"MSVSphere"|"sphere"|"centos"|"rhel"|"fedora"|"rocky")
            echo "RPM"
            ;;
        *)
            echo "UNKNOWN"
            ;;
    esac
}

# Получение информации о дистрибутиве
get_distro_info() {
    local host="$1"
    execute_ssh_command "$host" "cat /etc/os-release 2>/dev/null | grep -E '^ID=' | head -1 | cut -d= -f2 | tr -d '\"' | tr '[:upper:]' '[:lower:]'"
}

# Проверка доступности устройств
check_device_availability() {
    log_only_entry "🔍 Проверяю доступность устройств..."

    local server_available=0
    local executer_available=0

    if ping -c 2 -W 2 "$SERVER_IP" &> /dev/null; then
        server_available=1
    else
        send_log_entry "❌ ОШИБКА: Сервер $SERVER_IP недоступен!"
    fi

    if ping -c 2 -W 2 "$EXECUTER_IP" &> /dev/null; then
        executer_available=1
    else
        send_log_entry "❌ ОШИБКА: Точка распространения $EXECUTER_IP недоступен!"
    fi

    if [ $server_available -eq 1 ] && [ $executer_available -eq 1 ]; then
        send_log_entry "✅ Оба устройства доступны"
        return 0
    else
        return 1
    fi
}

# Настройка Redis на сервере - упрощенная версия
setup_redis_on_server() {
    send_log_entry "🔧 Настраиваю Redis на сервере $SERVER_IP"

    local redis_conf="/etc/rudesktop/redis.conf"

    # Проверяем существование файла конфигурации Redis
    if ! check_remote_file_exists "$SERVER_IP" "$redis_conf"; then
        send_log_entry "❌ Файл $redis_conf не существует"
        return 1
    fi

    # Создаем резервную копию
    execute_ssh_command_with_sudo "$SERVER_IP" "cp '$redis_conf' '${redis_conf}.backup.$(date +%Y%m%d_%H%M%S)'"

    # Простой и надежный способ: создаем новый файл с нужным содержимым
    local temp_redis_conf="/tmp/redis_conf_$$.tmp"

    # Создаем новый конфиг на удаленной машине
    if execute_ssh_command_with_sudo "$SERVER_IP" "
        # Сначала копируем оригинальный конфиг
        cp \"$redis_conf\" \"$temp_redis_conf\"

        # Удаляем старые строки bind и requirepass если есть
        grep -v \"^bind\" \"$temp_redis_conf\" | grep -v \"^requirepass\" > \"$temp_redis_conf.tmp\"
        mv \"$temp_redis_conf.tmp\" \"$temp_redis_conf\"

        # Добавляем нужные строки
        echo \"bind 127.0.0.1 $SERVER_IP -::1\" >> \"$temp_redis_conf\"
        echo \"requirepass $REDIS_PASSWORD\" >> \"$temp_redis_conf\"
    "; then
        log_only_entry "✅ Новый конфиг Redis создан"
    else
        send_log_entry "❌ Ошибка создания нового конфига Redis"
        return 1
    fi

    # Перемещаем временный файл в постоянное место
    if execute_ssh_command_with_sudo "$SERVER_IP" "
        mv \"$temp_redis_conf\" \"$redis_conf\" && \
        chown root:root \"$redis_conf\" && \
        chmod 644 \"$redis_conf\"
    "; then
        log_only_entry "✅ Конфиг Redis обновлен"
    else
        log_only_entry "❌ Ошибка перемещения конфига Redis"
        execute_ssh_command_with_sudo "$SERVER_IP" "rm -f \"$temp_redis_conf\""
        return 1
    fi

    send_log_entry "✅ Redis на сервере настроен"
    return 0
}

# Настройка rudesktop на сервере
setup_rudesktop_on_server() {
    log_only_entry "🔧 Настраиваю конфиг rudesktop на сервере $SERVER_IP"

    local rudesktop_conf="/etc/default/rudesktop"

    # Удаляем строку REDIS_URL если уже есть в конфиге
    execute_ssh_command_with_sudo "$SERVER_IP" "sed -i '/^REDIS_URL=/d' '$rudesktop_conf'" || true

    # Добавляем REDIS_URL
    local redis_url="REDIS_URL='redis://:$REDIS_PASSWORD@127.0.0.1:32459'"

    if execute_ssh_command_with_sudo "$SERVER_IP" "echo '$redis_url' >> '$rudesktop_conf'"; then
        send_log_entry "✅ REDIS_URL добавлен в конфиг Rudesktop на сервере"
        return 0
    else
        send_log_entry "❌ Ошибка добавления REDIS_URL"
        return 1
    fi
}

# Получение пароля Postgres с сервера
get_server_postgres_password() {
    local password

    # Основной вариант поиска POSTGRES_PASSWORD='пароль'
    password=$(execute_ssh_command_with_sudo "$SERVER_IP" \
        "grep '^POSTGRES_PASSWORD=' /etc/default/rudesktop 2>/dev/null | \
         head -1 | sed \"s/^POSTGRES_PASSWORD='//;s/'$//\" | tr -d '\r\n'")

    if [ -n "$password" ]; then
        echo "$password"
        return 0
    fi

    # Альтернативный вариант с двойными кавычками
    password=$(execute_ssh_command_with_sudo "$SERVER_IP" \
        "grep '^POSTGRES_PASSWORD=' /etc/default/rudesktop 2>/dev/null | \
         head -1 | sed 's/^POSTGRES_PASSWORD=\"//;s/\"$//' | tr -d '\r\n'")

    if [ -n "$password" ]; then
        echo "$password"
        return 0
    fi

    send_log_entry "❌ ОШИБКА: Не удалось найти POSTGRES_PASSWORD в /etc/default/rudesktop на сервере"
    return 1
}

# Поиск конфигурационных файлов PostgreSQL
find_postgres_config_paths() {
    local host="$1"
    local package_type="$2"
    local postgres_version="$3"

    local postgresql_conf=""
    local pg_hba_conf=""

    case "$package_type" in
        "DEB")
            postgresql_conf="/etc/postgresql/$postgres_version/main/postgresql.conf"
            pg_hba_conf="/etc/postgresql/$postgres_version/main/pg_hba.conf"
            ;;
        "RPM"|"ALT")
            # Пробуем несколько возможных путей
            local possible_paths=(
                "/var/lib/pgsql/data/postgresql.conf"
                "/var/lib/pgsql/$postgres_version/data/postgresql.conf"
                "/etc/postgresql/$postgres_version/main/postgresql.conf"
                "/usr/local/pgsql/data/postgresql.conf"
            )

            for path in "${possible_paths[@]}"; do
                if check_remote_file_exists "$host" "$path"; then
                    postgresql_conf="$path"
                    pg_hba_conf="$(dirname "$path")/pg_hba.conf"
                    log_only_entry "📁 Найден конфиг PostgreSQL: $postgresql_conf"
                    break
                fi
            done
            ;;
    esac

    if [ -n "$postgresql_conf" ] && [ -n "$pg_hba_conf" ]; then
        echo "$postgresql_conf:$pg_hba_conf"
        return 0
    else
        return 1
    fi
}

# Настройка PostgreSQL на сервере - создаем конфиг сразу на удаленной машине
setup_postgres_on_server() {
    send_log_entry "🔧 Настраиваю PostgreSQL на сервере $SERVER_IP"

    # Определяем дистрибутив сервера
    local distro
    distro=$(get_distro_info "$SERVER_IP")
    log_only_entry "📦 Тип дистрибутива серверв: $distro"
    local package_type
    package_type=$(determine_package_type "$distro")

    if [ "$package_type" = "UNKNOWN" ]; then
        if execute_ssh_command "$SERVER_IP" "command -v apt >/dev/null 2>&1"; then
            package_type="DEB"
        elif execute_ssh_command "$SERVER_IP" "command -v dnf >/dev/null 2>&1"; then
            package_type="RPM"
        elif execute_ssh_command "$SERVER_IP" "command -v yum >/dev/null 2>&1"; then
            package_type="RPM"
        else
            send_log_entry "❌ ОШИБКА: Не удалось определить тип пакета на сервере!"
            return 1
        fi
    fi

    log_only_entry "📦 Тип пакета на сервере: $package_type"

    # Определяем версию PostgreSQL
    local postgres_version
    postgres_version=$(execute_ssh_command "$SERVER_IP" "psql --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+' | head -1 | cut -d. -f1")
    if [ -z "$postgres_version" ]; then
        send_log_entry "❌ Не удалось определить версию PostgreSQL"
        return 1
    fi

    log_only_entry "🔍 Версия PostgreSQL: $postgres_version"

    # Ищем конфигурационные файлы
    local config_paths
    if ! config_paths=$(find_postgres_config_paths "$SERVER_IP" "$package_type" "$postgres_version"); then
        send_log_entry "❌ Не удалось найти конфигурационные файлы PostgreSQL"
        send_log_entry "🔍 Ищу альтернативные пути..."
        execute_ssh_command_with_sudo "$SERVER_IP" "find / -name postgresql.conf 2>/dev/null | head -10"
        return 1
    fi

    local postgresql_conf="${config_paths%%:*}"
    local pg_hba_conf="${config_paths##*:}"

    send_log_entry "📁 Конфигурационные файлы: $postgresql_conf, $pg_hba_conf"

    # Проверяем существование файлов с улучшенной диагностикой
    if ! check_remote_file_exists "$SERVER_IP" "$postgresql_conf"; then
        send_log_entry "❌ Файл $postgresql_conf не существует или недоступен"
        return 1
    fi

    if ! check_remote_file_exists "$SERVER_IP" "$pg_hba_conf"; then
        send_log_entry "❌ Файл $pg_hba_conf не существует или недоступен"
        return 1
    fi

    # Создаем резервные копии
    execute_ssh_command_with_sudo "$SERVER_IP" "cp '$postgresql_conf' '${postgresql_conf}.backup.$(date +%Y%m%d_%H%M%S)'"
    execute_ssh_command_with_sudo "$SERVER_IP" "cp '$pg_hba_conf' '${pg_hba_conf}.backup.$(date +%Y%m%d_%H%M%S)'"

    # Настраиваем postgresql.conf - удаляем старые настройки и добавляем новые
    log_only_entry "⚙️ Настраиваю listen_addresses в PostgreSQL..."

    # Удаляем старые настройки listen_addresses если есть
    if execute_ssh_command_with_sudo "$SERVER_IP" "grep -q '^[[:space:]]*#*[[:space:]]*listen_addresses[[:space:]]*=' '$postgresql_conf'"; then
        if execute_ssh_command_with_sudo "$SERVER_IP" "grep -v '^[[:space:]]*#*[[:space:]]*listen_addresses[[:space:]]*=' '$postgresql_conf' > '$postgresql_conf.tmp' && mv '$postgresql_conf.tmp' '$postgresql_conf'"; then
            log_only_entry "✅ Удалены старые настройки listen_addresses из postgresql.conf"
        else
            send_log_entry "❌ Ошибка удаления старых настроек listen_addresses из postgresql.conf"
            return 1
        fi
    else
        log_only_entry "ℹ️ Старые настройки listen_addresses не найдены, пропускаю удаление"
    fi


    # Добавляем настройку listen_addresses в конец файла
    string="listen_addresses = '\''*'\''"
    execute_ssh_command_with_sudo "$SERVER_IP" "
        echo \"$string\" >> '$postgresql_conf'
    "

    # Проверяем, что настройка действительно добавлена
    if execute_ssh_command_with_sudo "$SERVER_IP" "grep -q \"listen_addresses = '*'\" '$postgresql_conf'"; then
        send_log_entry "✅ Добавлена настройка listen_addresses в postgresql.conf"
    else
        send_log_entry "❌ Ошибка добавления настройки listen_addresses в postgresql.conf"
        return 1
    fi

    # Добавляем запись в pg_hba.conf если ее нет
    log_only_entry "⚙️ Настраиваю аутентификацию в PostgreSQL..."

    # Удаляем строку с 127.0.0.1/32
    if execute_ssh_command_with_sudo "$SERVER_IP" "grep -q '^host[[:space:]]*all[[:space:]]*all[[:space:]]*127.0.0.1/32[[:space:]]*scram-sha-256' '$pg_hba_conf'"; then
        if execute_ssh_command_with_sudo "$SERVER_IP" "grep -v '^host[[:space:]]*all[[:space:]]*all[[:space:]]*127.0.0.1/32[[:space:]]*scram-sha-256' '$pg_hba_conf' > '$pg_hba_conf.tmp' && mv '$pg_hba_conf.tmp' '$pg_hba_conf'"; then
            send_log_entry "✅ Удалена запись 127.0.0.1/32 scram-sha-256 из pg_hba.conf"
        else
            send_log_entry "❌ Ошибка удаления записи 127.0.0.1/32 scram-sha-256 из pg_hba.conf"
            return 1
        fi
    else
        log_only_entry "ℹ️ Запись 127.0.0.1/32 scram-sha-256 не найдена, пропускаю удаление"
    fi

    # Добавляем строку с правильным форматированием
    send_log_entry "📝 Добавляю запись разрешения подключений в pg_hba.conf"

    execute_ssh_command_with_sudo "$SERVER_IP" "
        cat > /tmp/pg_hba_addition.txt << 'EOF'
host	all		all		0.0.0.0/0		md5
EOF
        cat /tmp/pg_hba_addition.txt >> '$pg_hba_conf'
        rm -f /tmp/pg_hba_addition.txt
    ";

    # Проверяем, что запись действительно добавлена
    if execute_ssh_command_with_sudo "$SERVER_IP" "grep -q '0.0.0.0/0.*md5' '$pg_hba_conf'"; then
        send_log_entry "✅ Добавлена запись в pg_hba.conf"
    else
        send_log_entry "❌ Ошибка выполнения команды добавления записи в pg_hba.conf"
        return 1
    fi

    # Перезапускаем PostgreSQL
    log_only_entry "🔄 Перезапускаю PostgreSQL..."
    if execute_ssh_command_with_sudo "$SERVER_IP" "systemctl restart postgresql"; then
        log_only_entry "✅ PostgreSQL перезапущен"
    elif execute_ssh_command_with_sudo "$SERVER_IP" "systemctl restart postgresql-$postgres_version"; then
        log_only_entry "✅ PostgreSQL перезапущен (альтернативное имя службы)"
    else
        send_log_entry "⚠️ Предупреждение: не удалось перезапустить PostgreSQL через systemctl"
        # Пробуем перезапустить через service
        execute_ssh_command_with_sudo "$SERVER_IP" "service postgresql restart" || true
    fi

    send_log_entry "✅ PostgreSQL на сервере настроен"
    return 0
}

# Настройка точки распространения
setup_executer() {
    send_log_entry "🔧 Настраиваю точку распространения $EXECUTER_IP"

    local server_postgres_passwd
    server_postgres_passwd=$(get_server_postgres_password)
    if [ -z "$server_postgres_passwd" ]; then
        send_log_entry "❌ Не удалось получить пароль Postgres с сервера"
        return 1
    fi

    local rudesktop_conf="/etc/default/rudesktop"

    # Упрощенное удаление старых настроек - разбиваем на отдельные команды
    log_only_entry "⚙️ Удаляю старые настройки из конфигурации..."

    # Проверяем существование файла
    if execute_ssh_command_with_sudo "$EXECUTER_IP" "test -f '$rudesktop_conf'"; then
        # Удаляем каждую настройку отдельной командой
        execute_ssh_command_with_sudo "$EXECUTER_IP" "sed -i '/^SETUP_SERVER=/d' '$rudesktop_conf'" || true
        execute_ssh_command_with_sudo "$EXECUTER_IP" "sed -i '/^REDIS_URL=/d' '$rudesktop_conf'" || true
        execute_ssh_command_with_sudo "$EXECUTER_IP" "sed -i '/^POSTGRES_HOST=/d' '$rudesktop_conf'" || true
        execute_ssh_command_with_sudo "$EXECUTER_IP" "sed -i '/^POSTGRES_PORT=/d' '$rudesktop_conf'" || true
        execute_ssh_command_with_sudo "$EXECUTER_IP" "sed -i '/^POSTGRES_DB=/d' '$rudesktop_conf'" || true
        execute_ssh_command_with_sudo "$EXECUTER_IP" "sed -i '/^POSTGRES_USER=/d' '$rudesktop_conf'" || true
        execute_ssh_command_with_sudo "$EXECUTER_IP" "sed -i '/^POSTGRES_PASSWORD=/d' '$rudesktop_conf'" || true
        log_only_entry "✅ Старые настройки удалены"
    else
        # Если файл не существует, создаем его
        execute_ssh_command_with_sudo "$EXECUTER_IP" "touch '$rudesktop_conf'"
        log_only_entry "📄 Создан новый конфиг файл"
    fi

    # Создаем временный файл с настройками на локальной машине
    local temp_config_file="/tmp/rudesktop_config_$$.tmp"
    cat > "$temp_config_file" << EOF

SETUP_SERVER='$SERVER_IP'
REDIS_URL='redis://:$REDIS_PASSWORD@$SERVER_IP:32459'
POSTGRES_HOST='$SERVER_IP'
POSTGRES_PORT='5432'
POSTGRES_DB='rudesktop'
POSTGRES_USER='rudesktop'
POSTGRES_PASSWORD=$server_postgres_passwd
EOF

    # Копируем временный файл на удаленную машину и добавляем в конфиг
    if sshpass -p "$PASSWORD" scp -o ConnectTimeout=10 -o UserKnownHostsFile=/dev/null -o StrictHostKeyChecking=no "$temp_config_file" "$REMOTE_USER@$EXECUTER_IP:/tmp/" 2>/dev/null; then
        if execute_ssh_command_with_sudo "$EXECUTER_IP" "cat '/tmp/$(basename "$temp_config_file")' >> '$rudesktop_conf' && rm -f '/tmp/$(basename "$temp_config_file")'"; then
            send_log_entry "✅ Настройки добавлены в конфиг точки распространения"
            rm -f "$temp_config_file"
        else
            send_log_entry "❌ Ошибка добавления настроек в конфиг точки распространения"
            execute_ssh_command_with_sudo "$EXECUTER_IP" "rm -f '/tmp/$(basename "$temp_config_file")'"
            rm -f "$temp_config_file"
            return 1
        fi
    else
        send_log_entry "❌ Ошибка копирования конфига на точку распространения"
        rm -f "$temp_config_file"
        return 1
    fi

    # Выполняем настройку сервера
    if execute_ssh_command_with_sudo "$EXECUTER_IP" "rude setup_server --skip-relay '$SERVER_IP'"; then
        log_only_entry "✅ Настройка сервера выполнена"
    else
        send_log_entry "❌ Ошибка выполнения rude setup_server"
        return 1
    fi

    log_only_entry "✅ Точка распространения настроена"
    return 0
}

# Перезапуск служб
restart_services() {
    send_log_entry "🔄 Перезапускаю службы..."

    # Перезапускаем сервер
    if execute_ssh_command_with_sudo "$SERVER_IP" "rude restart"; then
        log_only_entry "✅ Rudesktop на сервере перезапущен"
    else
        send_log_entry "⚠️ Предупреждение: не удалось перезапустить rudesktop на сервере"
    fi

    # Перезапускаем точку распространения
    if execute_ssh_command_with_sudo "$EXECUTER_IP" "rude restart"; then
        log_only_entry "✅ Rudesktop на точке распространения перезапущен"
    else
        send_log_entry "⚠️ Предупреждение: не удалось перезапустить rudesktop на точке распространения"
    fi

    return 0
}

# Основной процесс настройки
main() {
    parse_arguments "$@"
    init_logging

    log_only_entry "🚀 Начинаю настройку двух узлов: сервер $SERVER_IP и точка распространения $EXECUTER_IP"

    # Проверка доступности устройств
    if ! check_device_availability; then
        exit 1
    fi

    # Настройка сервера
    log_only_entry "🖥️  Настраиваю сервер $SERVER_IP"

    if ! setup_redis_on_server; then
        send_log_entry "❌ Ошибка настройки Redis на сервере"
        exit 1
    fi

    if ! setup_rudesktop_on_server; then
        send_log_entry "❌ Ошибка настройки rudesktop на сервере"
        exit 1
    fi

    if ! setup_postgres_on_server; then
        send_log_entry "❌ Ошибка настройки PostgreSQL на сервере"
        exit 1
    fi

    # Настройка точки распространения
    if ! setup_executer; then
        send_log_entry "❌ Ошибка настройки точки распространения"
        exit 1
    fi

    # Перезапуск служб
    if ! restart_services; then
        send_log_entry "⚠️ Настройка завершена с предупреждениями"
    else
        log_only_entry "✅ Настройка двух узлов успешно завершена!"
    fi

    # Очистка временных файлов
    rm -f "$CHAT_ID_FILE"

    exit 0
}

main "$@"