#!/bin/bash

# Загружаем все переменные (но они не экспортируются)
source .env

set -e  # Выход при ошибке

# Парсинг аргументов
parse_arguments() {
    while [[ $# -gt 0 ]]; do
        case $1 in
            --template-name)
                TEMPLATE_NAME="$2"
                shift; shift
                ;;
            --ip)
                REMOTE_HOST="$2"
                shift; shift
                ;;
            *)
                echo "Неизвестный аргумент: $1"
                exit 1
                ;;
        esac
    done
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

set_license() {
    local license="$1"

    # Записываем лицензию и перезапускаем службу
    execute_ssh_command_with_sudo "echo '$license' > /var/lib/rudesktop/ca/license && rude restart"

}

# Определение лицензии по ОС
determine_license() {
    local distro="$1"
    local license=""

    case "$distro" in
        "ubuntu-24.04")
            license="ef60Jq8WrOTcOJjXX+ge1nhC4V7/4Xook2r+eqrqPMkKED2GIAzr8RpzsBSEAMJ/9vgk/nj9OI6TB1/af4V+GlGrSCR6GzCjMNi2PUzAEZgmghAkgZXq90TwxvfgYZ+j/Y8qB3pJZqDM5uXPT5STPe9Hl3m8ipxJo35Sh5l4o7jT7xz+DgBr8Y85IQ8I1XQMBPWim0cLJYHFA7Swhwdnig=="
            ;;
        "redos-8.0")
            license="MXJnO/SnGfqrWJmawSq3QPt1PHxvCuCnHKG/E1DgWv9Tv8tujNNTUrECe6QvvfnbNRh9B5ly5hAiGqQb0i8vtvVMGEOwGWP/3WCsrNcGLlswzGKzCGJlMq7i20X4up3WWJ9KomF5q7iOUIoObNbzzZNnrvKiIlznO7RHwwypR94hXMDKoZWEPa60gbl5Snl1wtGHJ9TrbwZRYWlNXVT1eA=="
            ;;
        "redos-8.0-server")
            license="vakyPJJnh/pa+/SeZnXyDVYLTg+FZ5u2B+JnbQnvyF+IDX3F5niqv5UfqMFuAFAmIVZYYsiJxyzNNWE5bhxyz6Oa86SRvH/uQQ9s5/Usy+p2BvpBK+tJvkZFlOliEBrsCPPuYwNZcZHn3RWbttMD+fb8hL72Z0925o6aQYAKmwOL+z1CLpS18aJAxGqDrm8mS7TGG6XVhajwHiuaNH1oyQ=="
            ;;
        "redos-8.0.2")
            license="5oLrcw1+XBHljl9TyMp1wgm1YGwVpNd19Y3yC4BdUz3W/TB+pv6SFKCW1KIJ/IHFzpU6Fuk5nv1yZy6Q4GPi9qp5jpjOUoityLzvZ3wv/Ixj2v4/IMv59GbkUgrNwZdcTgq18y1PpmC+0G2NaAt6pWRXFplwzXAWinxGJefR3DnshOh2XVXfbBukDltQc4C5wwQRRVR/zhvKIEMvvwpGDg=="
            ;;
        "osnova-3.0.3")
            license="p4D3x0+iUQHH4QtKspOY8yf40KQn6zk0VriLS8o69+QGpbgLfNNTTj/Oo3QyYQzVsoL2Mnh2QYHqnBCoHLCBGWDsTWro75BYBUwOEoLnsAfGZzHAMFHRDi11Z8nqLlLpBeA7s3cI0jc6AtqtL9bwIsNe7WCIugedxSejBoFTuH8LGR9aIjd753JJMX7nCf1P3Yr2PzrfdwZCf7xIAE39Bw=="
            ;;
        "astra-1.8.3")
            license="CWbdUOCkjOPVU9aeKMzcxTfzoRborSdAI5+rL9/Gp0wu1YBDtaVPpxj0UgvD3iE+qAKJLe6Hw09ZbDwFVXD0IF3JUBpJO9g1nq4uClGyB6HHQfs4iIFtbLXEZp5OSvcbEc57RlZiuwN85rfwQNTXgDWXB4UzCrO+usQJyzFtt0BQzndJU6PooU49uzt4EnAQSoRXe/l/Xv/37cltUtHtOQ=="
            ;;
        "astra-1.8.1")
            license="Aiq0iOC5+M5Ebl/L98Ru8lWDOwp9SopHgzcIRpRVIEnux8OaEpUlg9MFQ2+FPUZaDGZfezonF/IPdKNjV05m47FWCwUrlngabUumGPN93CmtmtwD09DNNodXF06/LoRBzNNKyeTtF0DSkx3ZaQHL/3mkYJ4VIcll8p1X1iFrMrluLXm1fpJMrJGYlPrY2H1fLL5zqN5Ik7nCrfUCh+vk4g=="
            ;;
        "rocky-9.5")
            license="ATCb2WXMmMWNYIVPLd2LEvrH31bOWyZ6nHZD6eppQxDFD7lagItSnmKseixglt52iSpTEErJPldwoQWtowvn/T92ng+1+CFUE+KqFQOf78X0qxB7SIGK0cNau6BnHNQFxMQ46g5/GB6Le0keSqfA4qrHeCh+RRXfB1sGVehlp9fIVtRiTya8xeeWFWKBICvS3DB/pjjiy+jPco/CYdMiNg=="
            ;;
        "rosa-12.5.1-server")
            license="40g2W18Y+70GTL7bXykpV4sOk1ay11lgihUmnAFIXg6hOHo5xRMMYx5Q1OodzZGUTR49NDpHCXpI2/j+C5ttEV08Q0qbWV0V0s1fO6mdLenLKeKg7y4Tv98yxyWxpZH8OaIo6frbVPezxZ3RFvZ/OK6y62mzON3PPPL4XwKJh0NLKzzdcjc7oA/lbQGzRYEDOjw1Po7//S6mFRx8r39Ggw=="
            ;;
        "alt-10.4")
            license="e9gTm2tjSG4ZI5n2+vOhv1SIdTAOg76AGUJCvcpzSD45FzsiDCtIyT7vTKLCcY5dZrdt27HX6B3QRLL6JNX4iFSicL31wbQrqMvBrFfFkx0KgKCg6FF73VTfeZlLAZ3wXhe/Tkio1RMOYYeEtLtmfkBmTgvwAU5VYTVWvLSP3tdzcEJNvexMVGulaUsXemXLlFUQJmdtA8XmxY3eZaksLsHh1MYuSUDujJttGtdeGNc="
            ;;
        "alt-10.4k")
            license="6F4TI01PK1U0BPLgb9G8cqyYFN4bRiXDvHwoREm6lsIRWw1gNE1GQOmba2frY6TeSPNxO3pRPFd0Fj1zeJo3BfArNhNNKihAl9JtBqFlnAWm1n3uyFGvxbg3Bi2r72Tq2TqooC8BEHFp58LkApjmYpUtNdveNzFwRR3tNWpiVzwnsy3jINlKYCdXASTu5uWXhvIUpZ+hfQa9N84EhKKKig=="
            ;;
        "alt-11k")
            license="TVQ/ebKsbFDGaPMXAaq6VtBGfss8WlA+fDCT24j/z0WTP7a1jAf+ceBnEAErqzJNo+4ERD84OMnSZmjyrV3Og8AHXR8ZgQ43w7rnPt/Yj3q75AJ2xgYarif7PygxmC9DSXgFmtdukvr7SJARpb3gT4muoArjmCJ9BCcHUbVs9L3o/3RDZl73WXHJqmTLmjx/9N0d9D3FY9FGVY49FBaAhA=="
            ;;
        "almalinux-10")
            license="IjCL24xlBVYwvv5gZZ7sqxIFtb4IepBwNGx/8PDWUwV9udfX60ivclHXPSTx00pb33EImWCP3opCbCsu1TBeEJ3tdp/EZBR/8rX9BntO3x8os017J4lGacEqJUvuK80u8uPm+suSaf6BNIcHtq0lEJGTbmz7q02p6rS74Ad57FQw0Vv1rAGhTahXljQq2ZWkfgQUfoDEZ2liJF/W4x7cAQ=="
            ;;
        *)
            echo "UNKNOWN"
            return 1
            ;;
    esac

    echo "$license"
}

# Основной процесс
main() {
    parse_arguments "$@"

    if [[ -z "$REMOTE_HOST" ]]; then
        echo "Ошибка: Не указан удаленный хост"
        exit 1
    fi

    if [[ -z "$TEMPLATE_NAME" ]]; then
        echo "Ошибка: Не указано имя шаблона"
        exit 1
    fi

    echo "Активация лицензии для шаблона: $TEMPLATE_NAME на хосте: $REMOTE_HOST"

    # Определяем лицензию
    license=$(determine_license "$TEMPLATE_NAME")

    if [[ "$license" == "UNKNOWN" ]]; then
        echo "Ошибка: Неизвестный шаблон: $TEMPLATE_NAME"
        exit 1
    fi

    # Устанавливаем лицензию
    set_license "$license"

}

main "$@"