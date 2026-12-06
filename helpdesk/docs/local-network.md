# Локальный доступ по домену

1. Узнайте IP-адрес машины, на которой запущен Helpdesk в локальной сети.
2. Добавьте запись в файл `hosts`:

   Windows:

   ```text
   C:\Windows\System32\drivers\etc\hosts
   ```

   Linux/macOS:

   ```text
   /etc/hosts
   ```

   Пример записи:

   ```text
   192.168.50.16 helpdesk.local
   ```

## Добавление через терминал

### Windows PowerShell

Откройте PowerShell **от имени администратора** и выполните:

```powershell
$ip = "192.168.50.16"
$hosts = "$env:SystemRoot\System32\drivers\etc\hosts"
if (-not (Select-String -Path $hosts -Pattern "\shelpdesk\.local$" -Quiet)) {
    Add-Content -Path $hosts -Value "$ip`thelpdesk.local"
}
```

Замените `192.168.50.16` на IP машины с Helpdesk. Команда не добавит дубликат, если запись уже есть.

### Linux/macOS

```bash
IP=192.168.50.16
grep -qE '[[:space:]]helpdesk\.local$' /etc/hosts || \
  echo "$IP helpdesk.local" | sudo tee -a /etc/hosts
```

### Проверка

Windows:

```powershell
ping helpdesk.local
curl.exe -I http://helpdesk.local
```

Linux/macOS:

```bash
getent hosts helpdesk.local
curl -I http://helpdesk.local
```

3. Запустите приложение:

   ```powershell
   docker compose up -d --build
   ```

4. Откройте в браузере:

   ```text
   http://helpdesk.local
   ```

## Если порт 80 занят

Задайте другой внешний порт в `.env`:

```dotenv
HELPDESK_APP_PORT=8080
```

После перезапуска адрес будет:

```text
http://helpdesk.local:8080
```
