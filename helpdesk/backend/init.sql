-- ENUM для ролей и статусов
CREATE TYPE user_role AS ENUM ('REQUESTER', 'AGENT', 'ADMIN');

CREATE TYPE ticket_status AS ENUM (
    'NEW',
    'IN_PROGRESS',
    'RESOLVED',
    'CLOSED',
    'REJECTED'
);

-- Таблица пользователей
CREATE TABLE users (
    id            SERIAL PRIMARY KEY,
    full_name     VARCHAR(200) NOT NULL,
    email         VARCHAR(150) UNIQUE NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    role          user_role NOT NULL DEFAULT 'REQUESTER',
    created_at    TIMESTAMP DEFAULT NOW()
);

-- Таблица категорий 
-- sla_accept_hours — норматив принятия заявки в часах,
-- sla_resolve_hours — норматив выполнения в часах, оба больше нуля.
-- От них считаются планируемые даты accept_due_at и resolve_due_at.
CREATE TABLE categories (
    id                SERIAL PRIMARY KEY,
    name              VARCHAR(100) UNIQUE NOT NULL,
    sla_accept_hours  INT NOT NULL DEFAULT 8
                      CONSTRAINT chk_categories_sla_accept
                      CHECK (sla_accept_hours > 0),
    sla_resolve_hours INT NOT NULL DEFAULT 48
                      CONSTRAINT chk_categories_sla_resolve
                      CHECK (sla_resolve_hours > 0)
);

-- Стандартные категории и сроки по умолчанию создаются при первом
-- запуске базы. Кабинеты остаются пустыми: их добавляет администратор.
INSERT INTO categories (name, sla_accept_hours, sla_resolve_hours) VALUES
    ('Компьютер', 2, 8),
    ('Принтер', 4, 24),
    ('Проектор', 8, 48),
    ('Интерактивная доска', 8, 72),
    ('Другое', 8, 48)
ON CONFLICT (name) DO NOTHING;

-- Таблица рабочего графика
-- Дни недели — рабочие или нет, начало и конец рабочего дня.
-- Хранится в UTC, отображается в HELPDESK_TIMEZONE.
CREATE TABLE work_schedule (
    id         SERIAL PRIMARY KEY,
    mon        BOOLEAN NOT NULL DEFAULT TRUE,
    tue        BOOLEAN NOT NULL DEFAULT TRUE,
    wed        BOOLEAN NOT NULL DEFAULT TRUE,
    thu        BOOLEAN NOT NULL DEFAULT TRUE,
    fri        BOOLEAN NOT NULL DEFAULT TRUE,
    sat        BOOLEAN NOT NULL DEFAULT FALSE,
    sun        BOOLEAN NOT NULL DEFAULT FALSE,
    work_start TIME NOT NULL DEFAULT '09:00',
    work_end   TIME NOT NULL DEFAULT '18:00'
);

-- Значения по умолчанию: понедельник–пятница, 9:00–18:00.
INSERT INTO work_schedule (mon, tue, wed, thu, fri, sat, sun, work_start, work_end)
VALUES (TRUE, TRUE, TRUE, TRUE, TRUE, FALSE, FALSE, '09:00', '18:00');

-- Таблица праздников
CREATE TABLE holidays (
    id           SERIAL PRIMARY KEY,
    holiday_date DATE UNIQUE NOT NULL,
    name         VARCHAR(200) NOT NULL,
    is_recurring BOOLEAN NOT NULL DEFAULT FALSE
);

-- Таблица мест (локаций)
CREATE TABLE locations (
    id        SERIAL PRIMARY KEY,
    name      VARCHAR(200) UNIQUE NOT NULL,
    is_custom BOOLEAN NOT NULL DEFAULT FALSE
);

-- Таблица заявок (Ticket)
CREATE TABLE tickets (
    id              SERIAL PRIMARY KEY,
    ticket_number   VARCHAR(50) UNIQUE NOT NULL,
    title           VARCHAR(200) NOT NULL,
    description     TEXT,
    category_id     INT REFERENCES categories(id) ON DELETE SET NULL,
    location_id     INT REFERENCES locations(id) ON DELETE SET NULL,
    requester_id    INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    agent_id        INT REFERENCES users(id) ON DELETE SET NULL,
    status          ticket_status NOT NULL DEFAULT 'NEW',
    rejection_reason TEXT,
    cancelled_by    INT REFERENCES users(id) ON DELETE SET NULL,
    cancelled_at    TIMESTAMP,
    created_at      TIMESTAMP DEFAULT NOW(),
    accept_due_at   TIMESTAMP,
    accepted_at     TIMESTAMP,
    resolve_due_at  TIMESTAMP,
    auto_close_at   TIMESTAMP,
    updated_at      TIMESTAMP DEFAULT NOW(),
    resolved_at     TIMESTAMP,
    closed_at       TIMESTAMP
);

-- Таблица истории статусов
CREATE TABLE status_history (
    id          SERIAL PRIMARY KEY,
    ticket_id   INT NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    from_status ticket_status,
    to_status   ticket_status NOT NULL,
    changed_by  INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    changed_at  TIMESTAMP DEFAULT NOW()
);

-- Таблица сообщений (TicketMessage)
CREATE TABLE ticket_messages (
    id          SERIAL PRIMARY KEY,
    ticket_id   INT NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    author_id   INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    content     TEXT NOT NULL,
    created_at  TIMESTAMP DEFAULT NOW()
);

-- Индексы
-- Расширение для нечёткого поиска (опечатки, неточные совпадения)
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE INDEX idx_tickets_requester_id ON tickets(requester_id);
CREATE INDEX idx_tickets_agent_id ON tickets(agent_id);
CREATE INDEX idx_tickets_status ON tickets(status);
CREATE INDEX idx_tickets_category_id ON tickets(category_id);
CREATE INDEX idx_tickets_location_id ON tickets(location_id);
CREATE INDEX idx_status_history_ticket_id ON status_history(ticket_id);
CREATE INDEX idx_ticket_messages_ticket_id ON ticket_messages(ticket_id);
CREATE INDEX idx_ticket_messages_author_id ON ticket_messages(author_id);

-- Триграммные индексы для поиска с опечатками
CREATE INDEX idx_tickets_title_trgm ON tickets USING gin (title gin_trgm_ops);
CREATE INDEX idx_tickets_description_trgm ON tickets USING gin (description gin_trgm_ops);
CREATE INDEX idx_ticket_messages_content_trgm ON ticket_messages USING gin (content gin_trgm_ops);

-- Функция для обновления updated_at
CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER tickets_updated_at
    BEFORE UPDATE ON tickets
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- Функция проверки цепочки статусов
-- Разрешённые переходы:
-- NEW         -> IN_PROGRESS, REJECTED
-- IN_PROGRESS -> RESOLVED, REJECTED
-- RESOLVED    -> CLOSED, IN_PROGRESS (закрытие - только заявитель, возврат в работу - только заявитель с комментарием; роли проверяет сервис, триггер проверяет только цепочку)
-- CLOSED      -> (нет переходов)
-- REJECTED    -> (нет переходов)
CREATE OR REPLACE FUNCTION check_ticket_status_transition()
RETURNS TRIGGER AS $$
BEGIN
    -- Проверка запрещённых переходов
    IF OLD.status = 'NEW' AND NEW.status NOT IN ('IN_PROGRESS', 'REJECTED') THEN
        RAISE EXCEPTION 'Запрещён переход из NEW в %. Разрешено: IN_PROGRESS, REJECTED', NEW.status;
    ELSIF OLD.status = 'IN_PROGRESS' AND NEW.status NOT IN ('RESOLVED', 'REJECTED') THEN
        RAISE EXCEPTION 'Запрещён переход из IN_PROGRESS в %. Разрешено: RESOLVED, REJECTED', NEW.status;
    ELSIF OLD.status = 'RESOLVED' AND NEW.status NOT IN ('CLOSED', 'IN_PROGRESS') THEN
        RAISE EXCEPTION 'Запрещён переход из RESOLVED в %. Разрешено: CLOSED, IN_PROGRESS', NEW.status;
    ELSIF OLD.status IN ('CLOSED', 'REJECTED') THEN
        RAISE EXCEPTION 'Нельзя изменить статус заявки со статусом %', OLD.status;
    END IF;

    -- Устанавливаются даты
    IF NEW.status = 'RESOLVED' AND OLD.status != 'RESOLVED' THEN
        NEW.resolved_at = NOW();
    END IF;

    IF NEW.status = 'CLOSED' AND OLD.status != 'CLOSED' THEN
        NEW.closed_at = NOW();
    END IF;

    -- Если отклонили заявку, то идёт проверка причины
    IF NEW.status = 'REJECTED' AND NEW.rejection_reason IS NULL THEN
        RAISE EXCEPTION 'При отклонении заявки необходимо указать причину';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER enforce_ticket_status_chain
    BEFORE UPDATE OF status ON tickets
    FOR EACH ROW
    EXECUTE FUNCTION check_ticket_status_transition();