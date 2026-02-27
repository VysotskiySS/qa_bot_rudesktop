#!/bin/bash

# run_virus_check.sh

# Загружаем все переменные (но они не экспортируются)
source .env

# Настройки

ARTIFACTS_DIR="/var/tmp/rudesktop_server/artifacts"
RESULTS_FILE="$ARTIFACTS_DIR/virus_check_results.json"
THREAT_COUNT=0  # Глобальная переменная для подсчета угроз

# Создаем директорию для артефактов
mkdir -p "$ARTIFACTS_DIR"
rm -rf "$ARTIFACTS_DIR"/*

# Логирование
log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1"
}

# Проверка аргументов
while [[ $# -gt 0 ]]; do
    case "$1" in
        --git-user-token)
            GITLAB_TOKEN="$2"
            shift 2
            ;;
        --pipeline-id)
            PIPELINE_ID="$2"
            shift 2
            ;;
        *)
            echo "Неизвестный параметр: $1"
            exit 1
            ;;
    esac
done

# Проверка обязательных параметров
if [[ -z "$PIPELINE_ID" && -z "$VERSION" ]]; then
    log "❌ Ошибка: Не указан источник для проверки"
    exit 1
fi

# Функция скачивания артефактов из GitLab
download_gitlab_artifacts() {
    local pipeline_id="$1"
    local artifacts_zip="$ARTIFACTS_DIR/artifacts.zip"

    log "🔍 Поиск job ID для pipeline $pipeline_id"

    # Получение JSON с информацией о job
    response=$(curl -s -H "PRIVATE-TOKEN: $GITLAB_TOKEN" \
        "https://dev.corp.rudesktop.ru/api/v4/projects/3/pipelines/$pipeline_id/jobs?scope=success")

    # Проверка успешности запроса
    if [ $? -ne 0 ]; then
        log "❌ Ошибка при запросе к API GitLab"
        exit 2
    fi

    # Проверка что ответ является JSON массивом
    if ! jq -e 'type == "array"' <<< "$response" >/dev/null; then
        log "❌ Неверный ответ от API GitLab: $response"
        exit 3
    fi

    # Извлечение job ID
    job_id=$(echo "$response" | jq -r '.[] | select(.name == "build-rudesktop-server") | .id')

    if [[ -z "$job_id" || "$job_id" == "null" ]]; then
        log "❌ Не удалось найти job ID для pipeline $pipeline_id"
        exit 4
    fi

    log "✅ Найден job ID: $job_id"

    # Скачивание артефактов с прогресс-баром
    log "⬇️ Скачивание артефактов (может занять несколько минут)..."

    wget --progress=dot:giga \
         --tries=3 \
         --timeout=60 \
         --waitretry=30 \
         --header="PRIVATE-TOKEN: $GITLAB_TOKEN" \
         -O "$artifacts_zip" \
         "https://dev.corp.rudesktop.ru/api/v4/projects/3/jobs/$job_id/artifacts"

    if [[ $? -ne 0 ]]; then
        log "❌ Ошибка скачивания артефактов"
        exit 5
    fi

    # Проверка существования файла
    if [[ ! -f "$artifacts_zip" ]]; then
        log "❌ Файл архива не найден после скачивания"
        exit 6
    fi

    # Проверка размера файла
    file_size=$(stat -c%s "$artifacts_zip" 2>/dev/null)
    if [[ $file_size -lt 1000 ]]; then
        log "❌ Размер архива подозрительно мал: ${file_size} байт"
        exit 7
    fi

    # Распаковка
    log "📦 Распаковка артефактов..."
    unzip -o "$artifacts_zip" -d "$ARTIFACTS_DIR" > /dev/null
    rm -f "$artifacts_zip"
    log "✅ Артефакты успешно скачаны и распакованы"
}

# Функция проверки файлов
run_virus_check() {
    log "🛡️ Запуск проверки на вирусы..."
    declare -A MASKS=(
        ["MSI_32"]="rudesktop--*-x32.msi"
        ["MSI_64"]="rudesktop--*-x64.msi"
        ["EXE_32"]="rudesktop--*-x32.exe"
        ["WIN7_PORTABLE"]="rudesktop--*-x32-win7.exe"
        ["PXE"]="rudesktop-pxe.exe"
#        ["DEB"]="rudesktop--*-amd64.deb"
#        ["DEB_HEADLESS"]="rudesktop-headless--*-amd64.deb"
#        ["RPM"]="rudesktop--*-x86_64.rpm"
#        ["ALT"]="rudesktop-alt--*-x86_64.rpm"
#        ["RPM_HEADLESS"]="rudesktop-headless--*-x86_64.rpm"
    )

    files_to_check=()
    log "🔍 Поиск файлов по маскам в директории: $ARTIFACTS_DIR"

    # Сначала выведем все файлы для отладки
    log "📁 Все файлы в директории:"
    find "$ARTIFACTS_DIR" -type f -exec ls -la {} \; | while read line; do
        log "    $line"
    done

    for mask_type in "${!MASKS[@]}"; do
        mask="${MASKS[$mask_type]}"
        log "  - Поиск по маске $mask_type: '$mask'"

        # Используем find с правильными опциями
        while IFS= read -r -d '' file; do
            if [[ -f "$file" ]]; then
                files_to_check+=("$file")
                log "    ✅ Найден: $(basename "$file")"
            fi
        done < <(find "$ARTIFACTS_DIR" -type f -name "$mask" -print0 2>/dev/null)

        # Альтернативный поиск если find не нашел
        if [[ ${#files_to_check[@]} -eq 0 ]] || ! find "$ARTIFACTS_DIR" -type f -name "$mask" | grep -q .; then
            log "    ℹ️  По маске '$mask' файлов не найдено"
        fi
    done

    # Дополнительный поиск всех exe, msi, deb, rpm файлов на всякий случай
    log "🔍 Дополнительный поиск всех установочных файлов:"
    while IFS= read -r -d '' file; do
        if [[ -f "$file" ]]; then
            filename=$(basename "$file")
            # Проверяем, что файл еще не добавлен
            if ! printf '%s\0' "${files_to_check[@]}" | grep -Fxqz -- "$file"; then
                files_to_check+=("$file")
                log "    ✅ Дополнительно найден: $filename"
            fi
        fi
    done < <(find "$ARTIFACTS_DIR" -type f \( -name "*.exe" -o -name "*.msi" -o -name "*.deb" -o -name "*.rpm" \) -print0 2>/dev/null)

    if [[ ${#files_to_check[@]} -eq 0 ]]; then
        log "❌ Не найдено файлов для проверки по заданным маскам"
        # Покажем какие файлы вообще есть
        log "📋 Доступные файлы в артефактах:"
        find "$ARTIFACTS_DIR" -type f -exec basename {} \; | while read filename; do
            log "    - $filename"
        done
        exit 6
    fi

    log "📋 Найдено файлов для проверки: ${#files_to_check[@]}"

    # Выведем список всех файлов для проверки
    log "📄 Список файлов для проверки:"
    for file in "${files_to_check[@]}"; do
        log "    - $(basename "$file")"
    done

    local results=()
    local threats=0

    for file in "${files_to_check[@]}"; do
        file_name=$(basename "$file")
        log "🔍 Обработка файла: $file_name"

        # Проверяем размер файла
        file_size=$(stat -c%s "$file" 2>/dev/null || stat -f%z "$file" 2>/dev/null)
        if [[ $file_size -eq 0 ]]; then
            log "⚠️  Файл $file_name пустой, пропускаем"
            continue
        fi

        log "⬆️ Отправка файла в Kaspersky..."
        response=$(curl -s -H "x-api-key: $API_TOKEN" \
            -H "Content-Type: application/octet-stream" \
            --data-binary @"$file" \
            "https://opentip.kaspersky.com/api/v1/scan/file?filename=$file_name")

        # Проверяем успешность запроса
        if [ $? -ne 0 ]; then
            log "❌ Ошибка при отправке файла $file_name в Kaspersky"
            continue
        fi

        # Извлечение хешей
        sha1=$(echo "$response" | jq -r '.FileGeneralInfo.Sha1')
        sha256=$(echo "$response" | jq -r '.FileGeneralInfo.Sha256')

        kasp_result=""
        if [[ -z "$sha1" || "$sha1" == "null" ]]; then
            log "❌ Не удалось извлечь SHA1 из ответа для файла $file_name"
        else
            log "ℹ️ SHA1: $sha1"
            log "ℹ️ SHA256: $sha256"

            # Запрос результатов сканирования
            log "⏳ Ожидание результатов анализа для $file_name (15 сек)..."
            sleep 15

            log "🔍 Запрос результатов анализа по SHA1: $sha1..."
            kasp_result=$(curl -s -H "x-api-key: $API_TOKEN" \
                "https://opentip.kaspersky.com/api/v1/scanresults?request=$sha1")
        fi

        # Формируем JSON для текущего файла
        file_result=$(jq -n \
            --arg name "$file_name" \
            --arg sha1 "$sha1" \
            --arg sha256 "$sha256" \
            --arg response "$response" \
            --arg result "$kasp_result" \
            '{
                file: $name,
                sha1: $sha1,
                sha256: $sha256,
                scan_response: (try ($response | fromjson) catch $response),
                scan_result: (try ($result | fromjson) catch $result)
            }')

        # Проверяем наличие угроз
        zone=$(echo "$kasp_result" | jq -r '.Zone // "Unknown"')
        if [[ "$zone" == "Red" ]]; then
            log "❌ ВНИМАНИЕ: Обнаружены угрозы в файле $file_name"
            threats=$((threats + 1))
        else
            log "✅ Файл $file_name чист (зона: $zone)"
        fi

        results+=("$file_result")
    done

    # Сохраняем итоговые результаты
    if [[ ${#results[@]} -gt 0 ]]; then
        printf '%s\n' "${results[@]}" | jq -s '.' > "$RESULTS_FILE"
        log "✅ Результаты сохранены в $RESULTS_FILE"
    else
        log "⚠️ Нет результатов для сохранения"
        exit 7
    fi

    log "📊 Итоговая статистика:"
    log "  Всего файлов: ${#results[@]}"
    log "  Обнаружено угроз: $threats"
    THREAT_COUNT=$threats  # Сохраняем в глобальную переменную
}

# Основной процесс
if [[ -n "$PIPELINE_ID" ]]; then
    download_gitlab_artifacts "$PIPELINE_ID"
elif [[ -n "$VERSION" ]]; then
    download_repo_package "$VERSION"
fi

run_virus_check

# Формирование итогового статуса
if [[ -f "$RESULTS_FILE" ]]; then
    if [[ $THREAT_COUNT -gt 0 ]]; then
        log "❌ Обнаружены угрозы: $THREAT_COUNT"
        exit 101
    else
        log "✅ Угроз не обнаружено"
        exit 0
    fi
else
    log "❌ Файл результатов не создан"
    exit 100
fi