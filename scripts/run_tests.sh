#!/bin/bash

# run_tests.sh
# Скрипт для автоматизации развертывания тестового окружения с логированием и уведомлениями

# --- Конфигурация ---
GITLAB_URL="dev.corp.rudesktop.ru"
REPO_PATH="core/autotests/web"
ALLURE_DEB_URL="https://github.com/allure-framework/allu2/releases/download/2.34.0/allure_2.34.0-1_all.deb"
ALLURE_DEB_FILE="/tmp/allure_2.34.0-1_all.deb"

# Загружаем все переменные (но они не экспортируются)
source .env

# --- Парсинг аргументов ---
SERVER_IP=""
MARK=""
TELEGRAM_CHAT_ID=""
LOG_FILE=""
PORT=""
TARGET_DIR=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --bot-token)
            BOT_TOKEN="$2"
            shift 2
            ;;
        --git-user-token)
            GIT_USER_TOKEN="$2"
            shift 2
            ;;
        --ip)
            SERVER_IP="$2"
            shift 2
            ;;
        --mark)
            MARK="$2"
            shift 2
            ;;
        --telegram-chat-id)
            TELEGRAM_CHAT_ID="$2"
            shift 2
            ;;
        --log-file)
            LOG_FILE="$2"
            shift 2
            ;;
        --port)
            PORT="$2"
            shift 2
            ;;
        --target-dir)
            TARGET_DIR="$2"
            shift 2
            ;;
        --restore-backup)
            RESTORE_BACKUP="yes"
            shift
            ;;
        *)
            echo "Неизвестный аргумент: $1"
            exit 1
            ;;
    esac
done

# --- Функции логирования ---
log() {
    local level=$1
    local message=$2
    local timestamp=$(date "+%Y-%m-%d %H:%M:%S")
    local log_entry="[$timestamp] [$level] $message"

    # Логирование в файл
    if [[ -n "$LOG_FILE" ]]; then
        echo "$log_entry" >> "$LOG_FILE"
    fi

    # Логирование в консоль
    echo "$log_entry"
}

send_telegram_message() {
    local message="$1"
    if [[ -z "$TELEGRAM_CHAT_ID" ]] || [[ -z "$BOT_TOKEN" ]]; then
        log "WARN" "Не указан TELEGRAM_CHAT_ID или BOT_TOKEN, пропускаем отправку сообщения"
        return
    fi

    # Форматируем сообщение для URL
    local url_encoded_message=$(echo "$message" | sed -e 's/ /%20/g' -e 's/!/%21/g' -e 's/"/%22/g')

    # Отправляем через API Telegram
    curl -s -X POST "https://api.telegram.org/bot${BOT_TOKEN}/sendMessage" \
        -d "chat_id=$TELEGRAM_CHAT_ID" \
        -d "text=$url_encoded_message" \
        > /dev/null
}

# --- Функция проверки доступности сервера ---
check_server_availability() {
    local server_ip="$1"

    log "INFO" "Проверяем доступность сервера $server_ip..."

    # Способ 1: Проверка с помощью ping (с таймаутом)
    if ping -c 3 -W 2 "$server_ip" &> /dev/null; then
        log "INFO" "Сервер $server_ip доступен (ping успешен)"
        return 0
    fi

    # Способ 2: Проверка с помощью telnet на порт 22
    if command -v telnet &> /dev/null; then
        if timeout 3 telnet "$server_ip" 22 2>&1 | grep -q "Connected"; then
            log "INFO" "Сервер $server_ip доступен (telnet на порт 22)"
            return 0
        fi
    fi

    # Все способы проверки не удались
    log "ERROR" "Сервер $server_ip НЕДОСТУПЕН"
    return 1
}

# --- Вспомогательные функции ---
cleanup() {
    if [[ -d "$TARGET_DIR" ]]; then
        log "INFO" "Очистка: удаление $TARGET_DIR"
        auto_sudo rm -rf "$TARGET_DIR"
    fi
}

die() {
    local error_msg=$1
    log "ERROR" "$error_msg"
    send_telegram_message "❌ Критическая ошибка: $error_msg"
    cleanup  # Вызов очистки при ошибке
    exit 1
}

auto_sudo() {
    echo "$PASSWORD" | sudo -S --prompt="" "$@" || die "Не удалось выполнить команду: $@"
}

update_report_link_port() {
    local file_path="$1"
    local port="$2"  # Добавляем параметр порта

    # Извлекаем текущий URL
    local current_url=$(jq -r '.base.reportLink' "$file_path")

    # Улучшенное извлечение IP и порта (работает с любым форматом)
    if [[ $current_url =~ ^(https?://)?([^:/]+)(:([0-9]+))?$ ]]; then
        local current_ip="${BASH_REMATCH[2]}"  # Основная группа без схемы и порта
        local current_port="${BASH_REMATCH[4]}"  # Существующий порт (если есть)
    else
        echo "Не удалось разобрать ссылку: $current_url"
        return 1
    fi

    # Формируем новую ссылку только с IP и новым портом
    local new_value="${current_ip}:$port"

    # Обновляем JSON
    jq --arg new_value "$new_value" '.base.reportLink = $new_value' "$file_path" > "$file_path.tmp"
    mv "$file_path.tmp" "$file_path"
}

# Функция для получения ссылки на отчет
get_report_link() {
    local file_path="$1"
    jq -r '.base.reportLink' "$file_path"
}

# Функция восстановления бэкапа на удаленном устройстве ---
restore_backup_on_remote() {
    local server_ip="$1"

    log "INFO" "Начинаю восстановление бэкапа на удаленном устройстве $server_ip (ожидание завершения)..."
    send_telegram_message "🔄 Начинаю восстановление бэкапа на $server_ip. Это займет некоторое время..."

    # Выполняем команду восстановления и ждём её завершения
    sshpass -p "$PASSWORD" ssh -o StrictHostKeyChecking=no \
        "$USERNAME@$server_ip" "rude restore /home/rude/backup.gz"

    if [ $? -eq 0 ]; then
        log "INFO" "✅ Бэкап успешно восстановлен"
        send_telegram_message "✅ Бэкап восстановлен на $server_ip"
    else
        log "ERROR" "❌ Ошибка при восстановлении бэкапа"
        send_telegram_message "❌ Ошибка при восстановлении бэкапа на $server_ip"
        return 1
    fi
}

# Функция для получения общего количества тестов
get_total_tests_count() {
    local mark="$1"
    local server_ip="$2"
    local target_dir="$3"

    cd "$target_dir" || die "Не удалось перейти в директорию $target_dir"

    # Запускаем pytest с флагом --collect-only для подсчета тестов
    local test_output
    test_output=$(pytest --collect-only -m "$mark" --server-ip "$server_ip" --headless -q 2>/dev/null)

    # Извлекаем количество тестов из вывода
    local test_count
    test_count=$(echo "$test_output" | grep -E "^[0-9]+$" | head -1)

    if [[ -z "$test_count" ]]; then
        test_count=0
        log "WARN" "Не удалось определить количество тестов"
    fi

    echo "$test_count"
}

# Функция для логирования статистики тестов
log_test_statistics() {
    local mark="$1"
    local server_ip="$2"
    local target_dir="$3"

    local total_tests
    total_tests=$(get_total_tests_count "$mark" "$server_ip" "$target_dir")

    # Записываем в pytest.log
    local pytest_log="$target_dir/pytest.log"
    echo "Общее количество тестов для метки '$mark': $total_tests" >> "$pytest_log"

    # Отправляем в Telegram
    send_telegram_message "Общее количество тестов для метки '$mark': $total_tests"
    log "INFO" "Общее количество тестов для метки '$mark': $total_tests"
}

# --- Основной скрипт ---
main() {
    # trap cleanup EXIT  # Гарантировать очистку при любом выходе

    log "INFO" "=== Начало выполнения скрипта ==="
    log "INFO" "Параметры: IP=$SERVER_IP, MARK=$MARK, CHAT_ID=$TELEGRAM_CHAT_ID, PORT=$PORT, TARGET_DIR=$TARGET_DIR"

    # Проверка обязательных параметров
    if [[ -z "$SERVER_IP" ]]; then
        die "Не указан IP сервера (--ip)"
    fi

    if [[ -z "$PORT" ]]; then
        die "Не указан порт (--port)"
    fi

    # Проверка доступности сервера с немедленным прерыванием при недоступности
    if ! check_server_availability "$SERVER_IP"; then
        die "Сервер $SERVER_IP недоступен. Прерывание выполнения."
    fi

#    # Восстановление базы из бэкапа
#    if [[ "$RESTORE_BACKUP" == "yes" ]]; then
#        restore_backup_on_remote "$SERVER_IP"
#    fi

    if [[ -z "$TARGET_DIR" ]]; then
        TARGET_DIR="/var/tmp/web_$PORT"
    fi
    log "INFO" "Рабочая директория: $TARGET_DIR"

    # Проверяем, занят ли порт, и освобождаем
    if lsof -i :$PORT >/dev/null 2>&1; then
        log "INFO" "Освобождаем порт $PORT..."
        kill $(lsof -ti :$PORT) 2>/dev/null || true
        sleep 1
    fi

    # 1. Клонирование репозитория
    log "INFO" "=== Клонирование репозитория ==="
    REPO_URL="https://oauth2:${GIT_USER_TOKEN}@${GITLAB_URL}/${REPO_PATH}.git"

    if [[ -d "$TARGET_DIR" ]]; then
        log "INFO" "Удаляем старую версию..."
        auto_sudo rm -rf "$TARGET_DIR" || die "Не удалось удалить директорию $TARGET_DIR"
    fi

    log "INFO" "Клонируем репозиторий ${REPO_PATH}..."
    git clone "$REPO_URL" "$TARGET_DIR" || die "Ошибка при клонировании репозитория"
    log "INFO" "Репо успешно склонирован в $TARGET_DIR"
    send_telegram_message "✅ Репозиторий успешно склонирован"

    # Проверка и установка jq
    if ! command -v jq &> /dev/null; then
        log "INFO" "Устанавливаем jq..."
        auto_sudo apt-get update
        auto_sudo apt-get install -y jq
    fi

    # 2. Настройка конфигурации
    log "INFO" "=== Настройка конфигурации ==="
    CONFIG_FILE="${TARGET_DIR}/config.py"

    [[ -f "$CONFIG_FILE" ]] || die "Файл конфигурации $CONFIG_FILE не найден"

    log "INFO" "Обновляем project_dir в конфигурации..."
    sed -i "s|^project_dir\s*=\s*.*$|project_dir = '$TARGET_DIR'|" "$CONFIG_FILE" \
        || die "Не удалось изменить конфигурационный файл"
    log "INFO" "Конфигурация успешно обновлена"

    # 3. Установка зависимостей
    log "INFO" "=== Установка зависимостей ==="
    log "INFO" "Устанавливаем системные пакеты..."

    # Проверка и установка пакетов
    for pkg in python3-pip python3.12-venv python-is-python3; do
        if ! dpkg -l "$pkg" &> /dev/null; then
            log "INFO" "Устанавливаем $pkg..."
            auto_sudo apt -y install "$pkg"
        else :
            log "INFO" "$pkg уже установлен"
        fi
    done

    # Установка Allure
    log "INFO" "=== Установка Allure ==="
    if ! command -v allure &> /dev/null; then
        log "INFO" "Скачиваем и устанавливаем Allure..."
        wget "$ALLURE_DEB_URL" -O "$ALLURE_DEB_FILE" || die "Не удалось скачать Allure"
        auto_sudo apt -y install default-jre-headless
        auto_sudo dpkg -i "$ALLURE_DEB_FILE"
        auto_sudo apt -y -f install || die "Ошибка установки зависимостей"
        log "INFO" "Allure успешно установлен"
        send_telegram_message "✅ Allure успешно установлен"
    else
        log "INFO" "Allure уже установлен"
    fi

    # 4. Настройка виртуального окружения
    log "INFO" "=== Настройка виртуального окружения ==="
    cd "$TARGET_DIR" || die "Не удалось перейти в директорию $TARGET_DIR"

    if [[ ! -d "venv_web" ]]; then
        log "INFO" "Создаем виртуальное окружение..."
        python3 -m venv venv_web || die "Не удалось создать виртуальное окружение"
    else :
        log "INFO" "Виртуальное окружение уже существует"
    fi

    log "INFO" "Активируем окружение и устанавливаем зависимости..."
    . venv_web/bin/activate || die "Не удалось активировать виртуальное окружение"
    pip install --upgrade pip || die "Не удалось обновить pip"
    pip install -r requirements.txt || die "Не удалось установить зависимости"
    log "INFO" "Зависимости успешно установлены"
    send_telegram_message "✅ Зависимости успешно установлены"
    send_telegram_message "🚀 Запускаю тесты с меткой $MARK, это может занять значительное время..."
    send_telegram_message "Для получения промежуточных результатов используйте команду /status_test"

    # Получаем и логируем общее количество тестов перед запуском
#    log_test_statistics "$MARK" "$SERVER_IP" "$TARGET_DIR"

    # 5. Запуск тестов с повторным прогоном упавших
    log "INFO" "=== Запуск тестов (первый проход) ==="

    # Первый прогон всех тестов
    pytest -n auto --dist=load -m "$MARK" --server-ip "$SERVER_IP" --create-env --headless
    FIRST_RUN_EXIT_CODE=$?

    # Если есть упавшие тесты, запускаем второй проход только для них
    if [ $FIRST_RUN_EXIT_CODE -ne 0 ]; then
        log "INFO" "=== Запуск упавших тестов с повторными попытками ==="
        send_telegram_message "🔄 Запускаю повторный прогон упавших..."

        # Второй проход - только упавшие тесты
        pytest -n auto --dist=load -m "$MARK" --server-ip "$SERVER_IP" --headless --lf

#        pytest -m "$MARK" --server-ip "$SERVER_IP" --headless --lf
        SECOND_RUN_EXIT_CODE=$?

        # Если после перезапусков все равно есть упавшие
        if [ $SECOND_RUN_EXIT_CODE -ne 0 ]; then
            log "WARN" "Некоторые тесты упали даже после повторных запусков"
            TEST_EXIT_CODE=$SECOND_RUN_EXIT_CODE
        else
            log "INFO" "Все тесты успешно прошли после повторных запусков! ✅"
            send_telegram_message "✅ Все тесты успешно прошли после повторных запусков!"
            TEST_EXIT_CODE=0
        fi
    else
        log "INFO" "Все тесты успешно прошли с первого раза! ✅"
        send_telegram_message "✅ Все тесты успешно прошли с первого раза!"
        TEST_EXIT_CODE=0
    fi

    log "INFO" "=== Запуск тестов с меткой delete (удаление сущностей) ==="
        send_telegram_message "🔄 Запускаю упавшие тесты и тесты требующие запуска в один поток"
    pytest -m "$MARK" --server-ip "$SERVER_IP" --headless --lf
    pytest -m  single --server-ip "$SERVER_IP" --headless

    log "INFO" "Тесты завершены"

# 6. Генерация и отправка отчета
log "INFO" "=== Генерация отчета Allure ==="

# Генерируем отчет
allure generate "$TARGET_DIR/allure-results" -o "$TARGET_DIR/allure-report" --clean

# Разрешаем порт в firewall
auto_sudo ufw allow $PORT

# Обновляем порт в reportLink
update_report_link_port "$TARGET_DIR/notifications/config.json" $PORT

# Запускаем генератор уведомлений
java "-DconfigFile=$TARGET_DIR/notifications/config.json" -jar "$TARGET_DIR/notifications/allure-notifications-4.9.0.jar"

# Запускаем сервер Allure в фоне на указанном порту
log "INFO" "Запуск сервера Allure на порту $PORT..."
cd "$TARGET_DIR/allure-report"

# Используем Python для запуска HTTP-сервера на указанном порту
nohup python3 -m http.server $PORT --bind 0.0.0.0 > "$TARGET_DIR/allure-server.log" 2>&1 &

# Ждем немного для запуска сервера
sleep 3

# Проверяем, что сервер запустился
if pgrep -f "python3 -m http.server $PORT" > /dev/null; then
    log "INFO" "Сервер Allure успешно запущен на порту $PORT"
else
    log "ERROR" "Не удалось запустить сервер Allure"
    # Пытаемся запустить альтернативным способом
    nohup busybox httpd -f -p $PORT -h "$TARGET_DIR/allure-report" > "$TARGET_DIR/allure-server.log" 2>&1 &
    sleep 2
fi

# Формируем ссылку на отчет
reportLink=$(get_report_link "$TARGET_DIR/notifications/config.json")
log "INFO" "Отчет Allure доступен по адресу $reportLink"

# Проверяем доступность отчета
if curl -s --head "$reportLink" | head -n 1 | grep "200 OK" > /dev/null; then
    log "INFO" "Отчет успешно доступен по ссылке"
    send_telegram_message "📊 Отчет Allure: $reportLink"
else
    log "WARN" "Отчет не доступен по ссылке, пробуем альтернативный URL"
    # Альтернативный URL с IP сервера
    alternative_url="http://$(hostname -I | awk '{print $1}'):$PORT"
    if curl -s --head "$alternative_url" | head -n 1 | grep "200 OK" > /dev/null; then
        send_telegram_message "📊 Отчет Allure: $alternative_url"
        log "INFO" "Отчет доступен по альтернативному URL: $alternative_url"
    else
        send_telegram_message "⚠️ Отчет сгенерирован, но не доступен по ссылке. Проверьте настройки сети."
        log "ERROR" "Отчет не доступен ни по одному из URL"
    fi
fi

    # 7. Завершение
    deactivate
    log "INFO" "=== Скрипт завершен ==="
    exit
}

# --- Запуск основной функции ---
main