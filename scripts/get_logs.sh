#!/bin/bash

# get_logs.sh
# Универсальный скрипт для скачивания логов (серверных или клиентских)
# Параметры: <IP> <тип (server|client)> <локальный_путь_архива>

# Загружаем все переменные (но они не экспортируются)
source .env

# Проверка аргументов
if [ $# -ne 3 ]; then
    echo "❌ Ошибка: Необходимо указать IP, тип логов (server|client) и путь для сохранения!"
    exit 1
fi

# Параметры
REMOTE_HOST="$1"
LOG_TYPE="$2"
LOCAL_PATH="$3"
ARCHIVE_NAME="rudesktop_${LOG_TYPE}_logs.tar.gz"

# Создание директории для сохранения
mkdir -p "$(dirname "$LOCAL_PATH")"

# Определение ОС (только для клиентских логов)
if [ "$LOG_TYPE" = "client" ]; then
    OS_NAME=$(sshpass -p "$PASSWORD" ssh -o StrictHostKeyChecking=no "$REMOTE_USER@$REMOTE_HOST" \
        "uname -s | tr '[:upper:]' '[:lower:]' || echo 'windows'")
fi

# Функция для выполнения команд с sudo
remote_exec() {
    local cmd="$1"
    sshpass -p "$PASSWORD" ssh -o StrictHostKeyChecking=no "$REMOTE_USER@$REMOTE_HOST" \
        "echo '$PASSWORD' | sudo -S bash -c '$cmd'"
}

# Обработка разных типов логов
if [ "$LOG_TYPE" = "server" ]; then
    # Серверные логи
    REMOTE_DIR="/var/log/rudesktop"

    # Архивирование логов на удаленном сервере
    archive_cmd="echo '$PASSWORD' | sudo -S tar -czf /tmp/$ARCHIVE_NAME -C $(dirname "$REMOTE_DIR") $(basename "$REMOTE_DIR")"
    sshpass -p "$PASSWORD" ssh -o StrictHostKeyChecking=no "$REMOTE_USER@$REMOTE_HOST" "$archive_cmd"

    # Проверка успешности архивации
    if [ $? -ne 0 ]; then
        echo "❌ Ошибка при архивации логов на сервере!"
        exit 2
    fi

    # Скачивание архива
    sshpass -p "$PASSWORD" scp -o StrictHostKeyChecking=no "$REMOTE_USER@$REMOTE_HOST:/tmp/$ARCHIVE_NAME" "$LOCAL_PATH"

    # Удаление временного архива на сервере
    delete_cmd="echo '$PASSWORD' | sudo -S rm /tmp/$ARCHIVE_NAME"
    sshpass -p "$PASSWORD" ssh -o StrictHostKeyChecking=no "$REMOTE_USER@$REMOTE_HOST" "$delete_cmd"

elif [ "$LOG_TYPE" = "client" ]; then
    # Клиентские логи

    # Подготовка временных директорий
    remote_exec "mkdir -p /tmp/remote_collect/{root_{logs,configs},user_{logs,configs}}"

    # Обработка разных ОС
    case "$OS_NAME" in
        linux)
            ROOT_LOGS="/root/.local/share/logs/RuDesktop"
            ROOT_CONFIGS="/root/.config/RuDesktop"
            USER_LOGS="/home/$REMOTE_USER/.local/share/logs/RuDesktop"
            USER_CONFIGS="/home/$REMOTE_USER/.config/RuDesktop"

            remote_exec "
                [ -d '$ROOT_LOGS' ] && cp -r '$ROOT_LOGS'/* /tmp/remote_collect/root_logs/
                [ -d '$ROOT_CONFIGS' ] && cp -r '$ROOT_CONFIGS'/* /tmp/remote_collect/root_configs/
                [ -d '$USER_LOGS' ] && cp -r '$USER_LOGS'/* /tmp/remote_collect/user_logs/
                [ -d '$USER_CONFIGS' ] && cp -r '$USER_CONFIGS'/* /tmp/remote_collect/user_configs/
            "
            ;;
        darwin)
            ROOT_LOGS="/private/var/root/Library/Logs/RuDesktop"
            ROOT_CONFIGS="/private/var/root/Library/Preferences/ru.desktop.RuDesktop"
            USER_LOGS="/Users/$REMOTE_USER/Library/Logs/RuDesktop"
            USER_CONFIGS="/Users/$REMOTE_USER/Library/Preferences/ru.desktop.RuDesktop"

            remote_exec "
                [ -d '$ROOT_LOGS' ] && cp -r '$ROOT_LOGS'/* /tmp/remote_collect/root_logs/
                [ -d '$ROOT_CONFIGS' ] && cp -r '$ROOT_CONFIGS'/* /tmp/remote_collect/root_configs/
                [ -d '$USER_LOGS' ] && cp -r '$USER_LOGS'/* /tmp/remote_collect/user_logs/
                [ -d '$USER_CONFIGS' ] && cp -r '$USER_CONFIGS'/* /tmp/remote_collect/user_configs/
            "
            ;;
        windows*)
            ROOT_LOGS='C:\Windows\ServiceProfiles\LocalService\AppData\Roaming\RuDesktop'
            USER_LOGS="%AppData%\RuDesktop"

            sshpass -p "$PASSWORD" ssh -o StrictHostKeyChecking=no "$REMOTE_USER@$REMOTE_HOST" \
                "powershell -Command \"
                # Root logs and configs
                if (Test-Path '$ROOT_LOGS') {
                    Copy-Item -Path '$ROOT_LOGS\*' -Destination 'C:\tmp\remote_collect\root_logs\' -Recurse -Force
                    Copy-Item -Path '$ROOT_LOGS\*' -Destination 'C:\tmp\remote_collect\root_configs\' -Recurse -Force
                }

                # User logs and configs
                \$userLogs = [Environment]::ExpandEnvironmentVariables('$USER_LOGS')
                if (Test-Path \$userLogs) {
                    New-Item -ItemType Directory -Force -Path 'C:\tmp\remote_collect\user_logs' | Out-Null
                    New-Item -ItemType Directory -Force -Path 'C:\tmp\remote_collect\user_configs' | Out-Null
                    Copy-Item -Path \"\$userLogs\*\" -Destination 'C:\tmp\remote_collect\user_logs\' -Recurse -Force
                    Copy-Item -Path \"\$userLogs\*\" -Destination 'C:\tmp\remote_collect\user_configs\' -Recurse -Force
                }
                \""
            ;;
        *)
            echo "Unsupported OS: $OS_NAME"
            exit 1
            ;;
    esac

    # Создание архива
    if [ "$OS_NAME" = "windows" ]; then
        sshpass -p "$PASSWORD" ssh -o StrictHostKeyChecking=no "$REMOTE_USER@$REMOTE_HOST" \
            "powershell -Command \"
            Compress-Archive -Path 'C:\tmp\remote_collect\*' -DestinationPath 'C:\tmp\\$ARCHIVE_NAME' -Force
            \""
    else
        remote_exec "tar -czf /tmp/$ARCHIVE_NAME -C /tmp/remote_collect ."
    fi

    # Скачивание архива
    if [ "$OS_NAME" = "windows" ]; then
        sshpass -p "$PASSWORD" scp -o StrictHostKeyChecking=no \
            "$REMOTE_USER@$REMOTE_HOST:/C:/tmp/$ARCHIVE_NAME" "$LOCAL_PATH"
    else
        sshpass -p "$PASSWORD" scp -o StrictHostKeyChecking=no \
            "$REMOTE_USER@$REMOTE_HOST:/tmp/$ARCHIVE_NAME" "$LOCAL_PATH"
    fi

    # Очистка временных файлов
    if [ "$OS_NAME" = "windows" ]; then
        sshpass -p "$PASSWORD" ssh -o StrictHostKeyChecking=no "$REMOTE_USER@$REMOTE_HOST" \
            "powershell -Command \"
            Remove-Item -Recurse -Force 'C:\tmp\remote_collect', 'C:\tmp\\$ARCHIVE_NAME'
            \""
    else
        remote_exec "rm -rf /tmp/remote_collect /tmp/$ARCHIVE_NAME"
    fi
else
    echo "❌ Неизвестный тип логов: $LOG_TYPE. Допустимые значения: server, client."
    exit 1
fi

# Проверка скачивания
if [ $? -ne 0 ]; then
    echo "❌ Ошибка при скачивании логов!"
    exit 3
fi

echo "✅ Логи успешно скачаны в $LOCAL_PATH"
exit 0