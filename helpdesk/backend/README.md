# Backend Helpdesk

Серверная часть Helpdesk: подключение к PostgreSQL, ORM-модели, схемы,
бизнес-логика заявок и работа с цепочкой статусов.

Интерфейс не обращается к моделям напрямую. Все операции проходят через
`frontend/data.py`, который использует функции этого пакета.

## Состав

```text
backend/
  database.py   подключение к PostgreSQL, движок и фабрика сессий
  models.py     ORM-модели: User, Category, Location, Ticket,
                StatusHistory, TicketMessage
  schemas.py    Pydantic-схемы для моделей и операций
  services.py   бизнес-логика: создание заявок, сообщения,
                смена статуса и проверка переходов
  init.sql      начальная схема, расширение pg_trgm, индексы и триггеры
  README.md
```

## Модели

- `User` — пользователь с ролью `REQUESTER`, `AGENT` или `ADMIN`.
- `Category` — категория оборудования. `sla_hours` задаёт срок закрытия
  заявки; при создании заявки категория выбирается, по умолчанию «Другое».
- `Location` — кабинет. Свои кабинеты помечаются `is_custom`.
- `Ticket` — заявка, её автор, исполнитель, статус, причина отклонения
  и планируемая дата закрытия `due_at`.
- `StatusHistory` — история переходов статусов.
- `TicketMessage` — сообщения чата заявки.

## Статусы

```text
NEW         Новая
IN_PROGRESS В работе
RESOLVED    Решена
CLOSED      Закрыта
REJECTED    Отклонена
```

Матрица переходов находится в `services.ALLOWED_TRANSITIONS`. Те же правила
защищены триггером БД `enforce_ticket_status_chain`.

Переходы:

```text
NEW         → IN_PROGRESS, REJECTED
IN_PROGRESS → RESOLVED, REJECTED
RESOLVED    → CLOSED
CLOSED      → нет
REJECTED    → нет
```

При отклонении обязательно заполняется `rejection_reason`.

## Категории и сроки

У категории есть `sla_hours` — срок закрытия в часах, целое больше нуля.
При создании заявки сервис фиксирует
`tickets.due_at = created_at + sla_hours` в UTC. Если категория не указана,
используется 48 часов.

Стандартные категории и сроки создаются в `init.sql`:

```text
Компьютер            8 ч
Принтер              24 ч
Проектор             48 ч
Интерактивная доска  72 ч
Другое               48 ч
```

Изменение `sla_hours` влияет только на новые заявки: у существующих
`due_at` не пересчитывается.

## Валидация

Проверки выполняются до записи в БД. Единый тип ошибки —
`ValidationError(field, message)`: поле и текст для пользователя.

Лимиты заданы в `services.py` и используются валидаторами:

```text
validate_ticket       тема 200, описание 4000
validate_message      сообщение 2000
validate_user         ФИО 200, email 150, пароль 6–128
validate_location     кабинет 200
validate_category     категория 100
validate_password     пароль 6–128
```

Валидаторы вызываются в слое данных до создания заявки, сообщения,
пользователя, кабинета и категории. Ошибки
`StringDataRightTruncation` / `DataError`, `IntegrityError` и
`SQLAlchemyError` перехватываются, транзакция откатывается, наружу
возвращается понятное сообщение без SQL и стектрейса.

## История статусов

История пишется сервисным слоем: `change_ticket_status()` создаёт запись
в `status_history` и меняет статус в одной транзакции. Триггер БД проверяет
переход, но не пишет историю. Один переход — одна запись.

Схема базы и стандартные категории задаются файлом `init.sql` и создаются
при первом запуске нового тома PostgreSQL. Приложение при запуске схему не
меняет: оно создаёт администратора из `.env` и, если включено, демо-данные.

Если схема изменилась, база пересоздаётся:

```powershell
docker compose down -v
docker compose up -d --build
```

Данные при этом удаляются. Отдельного инструмента миграций в проекте нет.

## Подключение

Параметры берутся из `.env` в корне проекта или из переменной `DATABASE_URL`.
Приоритет у `DATABASE_URL`.

```dotenv
POSTGRES_DB=helpdesk
POSTGRES_USER=helpdesk
POSTGRES_PASSWORD=helpdesk_secret
POSTGRES_PORT=5432
DATABASE_URL=postgresql+psycopg2://helpdesk:helpdesk_secret@localhost:5432/helpdesk
```

## Запуск БД

Только PostgreSQL, без приложения в контейнере:

```powershell
docker compose up -d db
docker compose ps db
```

Остановить базу:

```powershell
docker compose stop db
```

`init.sql` применяется автоматически при создании нового тома PostgreSQL.
Существующая база не обновляется автоматически: изменения схемы применяются
пересозданием базы.

Создать базу заново (данные удаляются):

```powershell
docker compose down -v
docker compose up -d db
```

В Docker приложение запускается отдельным сервисом `app`:

```powershell
docker compose up -d --build
docker compose logs -f app
```

## Проверка

```powershell
.\.venv\Scripts\python.exe -m black --check backend tests
.\.venv\Scripts\python.exe -m compileall backend
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Особенности

- Пароли хранятся как PBKDF2-SHA256-хеши.
- Время в БД хранится в UTC; интерфейс переводит его в локальный часовой пояс.
- Поиск использует полнотекстовый поиск PostgreSQL (`russian`) и `pg_trgm`.
- Администратор по умолчанию защищён от удаления и смены роли.
