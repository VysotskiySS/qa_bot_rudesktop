import subprocess
import shlex
from bot_utils import logger

def execute_ssh_command(remote_user, remote_host, password, command):
    """
    Выполняет команду на удаленной машине по SSH
    """
    try:
        cmd = [
            'sshpass', '-p', password,
            'ssh',
            '-o', 'LogLevel=ERROR',
            '-o', 'UserKnownHostsFile=/dev/null',
            '-o', 'StrictHostKeyChecking=no',
            f'{remote_user}@{remote_host}',
            command
        ]

        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        return result
    except subprocess.CalledProcessError as e:
        logger.error(f"SSH command error: {e.stderr}")
        raise


def execute_ssh_command_with_sudo(remote_user, remote_host, password, command):
    """
    Выполняет команду с sudo на удаленной машине по SSH
    """
    # Экранируем команду для безопасной передачи
    escaped_command = shlex.quote(command)
    sudo_command = f"echo {shlex.quote(password)} | sudo -S --prompt='' bash -c {escaped_command}"

    return execute_ssh_command(remote_user, remote_host, password, sudo_command)


def set_remote_hostname(remote_user, remote_host, password, new_hostname):
    """
    Устанавливает новый hostname на удаленной машине
    """
    try:
        # Проверяем текущий hostname
        current_hostname = execute_ssh_command(
            remote_user, remote_host, password, 'hostname'
        ).stdout.strip()
        logger.info(f"Текущий hostname: {current_hostname}")

        # Пытаемся изменить hostname через hostnamectl (предпочтительный способ)
        try:
            execute_ssh_command_with_sudo(
                remote_user, remote_host, password,
                f'hostnamectl set-hostname "{new_hostname}"'
            )
            logger.info(f"[+] Hostname изменен на '{new_hostname}' через hostnamectl")

        except subprocess.CalledProcessError:
            logger.info("[!] hostnamectl не доступен, пробую через файл /etc/hostname...")

            # Альтернативный способ: редактирование файла /etc/hostname
            execute_ssh_command_with_sudo(
                remote_user, remote_host, password,
                f'echo "{new_hostname}" > /etc/hostname'
            )

            # Применяем изменения без перезагрузки
            execute_ssh_command_with_sudo(
                remote_user, remote_host, password,
                f'sysctl kernel.hostname="{new_hostname}"'
            )
            logger.info(f"[+] Hostname изменен на '{new_hostname}' через файл /etc/hostname")

        # Проверяем новый hostname
        new_hostname_check = execute_ssh_command(
            remote_user, remote_host, password, 'hostname'
        ).stdout.strip()

        logger.info(f"Новый hostname: {new_hostname_check}")

        if new_hostname_check == new_hostname:
            logger.info("[+] Hostname успешно изменен и проверен")
            return True
        else:
            logger.warning("[!] Hostname не совпадает после изменения")
            return False

    except Exception as e:
        logger.error(f"[!] Ошибка при изменении hostname: {e}")
        return False
