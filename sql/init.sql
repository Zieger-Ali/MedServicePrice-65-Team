-- =============================================================================
-- MedServicePrice.kz — PostgreSQL Database Initialization Script
-- Version      : 1.0.0
-- PostgreSQL   : 15+
-- Description  : Полная инициализация БД: схемы, типы, таблицы, индексы,
--                полнотекстовый поиск, триггеры и политика хранения сырых данных.
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 0. РАСШИРЕНИЯ
-- ---------------------------------------------------------------------------
-- pg_trgm  — триграммный индекс для ILIKE / фонетического поиска
-- pgcrypto — gen_random_uuid() без установки uuid-ossp
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ---------------------------------------------------------------------------
-- 1. СХЕМЫ
-- ---------------------------------------------------------------------------
-- raw   — необработанные данные (сырой слой, TTL 90 дней)
-- public — нормализованный слой (clinics, services, service_catalog)
CREATE SCHEMA IF NOT EXISTS raw;

-- ---------------------------------------------------------------------------
-- 2. ENUM-ТИПЫ
-- ---------------------------------------------------------------------------

-- 2.1 Категории медицинских услуг (раздел 2.2 ТЗ)
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'service_category') THEN
        CREATE TYPE public.service_category AS ENUM (
            'Лабораторная диагностика',
            'УЗИ',
            'Приемы врачей',
            'Рентгенология',
            'МРТ',
            'КТ',
            'Функциональная диагностика',
            'Стоматология',
            'Офтальмология',
            'Гинекология',
            'Урология',
            'Хирургия',
            'Косметология',
            'Физиотерапия',
            'Вакцинация',
            'Другое'
        );
    END IF;
END$$;

-- 2.2 Валюты (раздел 2.2 ТЗ)
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'currency_code') THEN
        CREATE TYPE public.currency_code AS ENUM (
            'KZT',
            'USD',
            'EUR',
            'RUB'
        );
    END IF;
END$$;

-- =============================================================================
-- 3. RAW-СЛОЙ (schema: raw)
-- =============================================================================
-- Таблица raw_scrapes хранит полный снимок страницы / API-ответа парсера.
-- Политика хранения: данные НЕ удаляются ранее 90 дней с момента записи
-- (реализовано через GENERATED ALWAYS retain_until + защитный триггер DELETE).
-- =============================================================================

-- 3.1 Основная таблица сырых скрейпов (секционирована по месяцам)
CREATE TABLE IF NOT EXISTS raw.raw_scrapes (
    -- Суррогатный первичный ключ
    id              UUID        NOT NULL DEFAULT gen_random_uuid(),

    -- Источник данных
    source_url      TEXT        NOT NULL,

    -- Название парсера / источника (invitro, kdl, olymp, …)
    parser_name     VARCHAR(100) NOT NULL,

    -- Город, если удалось определить на этапе скрейпинга
    city            VARCHAR(100),

    -- Полный сырой ответ (HTML, JSON, XML) — хранится в JSONB для индексации
    raw_payload     JSONB       NOT NULL,

    -- Оригинальный текстовый ответ (резервная копия, если JSONB-parse не удался)
    raw_text        TEXT,

    -- HTTP-статус ответа парсера
    http_status     SMALLINT,

    -- Признак успешности парсинга
    parse_ok        BOOLEAN     NOT NULL DEFAULT TRUE,

    -- Сообщение об ошибке (если parse_ok = FALSE)
    error_message   TEXT,

    -- Временная метка записи в БД (UTC)
    scraped_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- Временная метка «не удалять до» — гарантирует хранение >= 90 дней
    retain_until    TIMESTAMPTZ NOT NULL GENERATED ALWAYS AS (scraped_at + INTERVAL '90 days') STORED,

    CONSTRAINT raw_scrapes_pkey PRIMARY KEY (id, scraped_at)
) PARTITION BY RANGE (scraped_at);

-- 3.2 Ежемесячные партиции (создаём rolling-окно: 3 прошлых + текущий + 3 будущих)
DO $$
DECLARE
    partition_start DATE;
    partition_end   DATE;
    partition_name  TEXT;
    i               INTEGER;
BEGIN
    FOR i IN -3..3 LOOP
        partition_start := DATE_TRUNC('month', NOW() + (i || ' months')::INTERVAL)::DATE;
        partition_end   := (partition_start + INTERVAL '1 month')::DATE;
        partition_name  := 'raw_scrapes_' || TO_CHAR(partition_start, 'YYYY_MM');

        IF NOT EXISTS (
            SELECT 1
            FROM   pg_class c
            JOIN   pg_namespace n ON n.oid = c.relnamespace
            WHERE  n.nspname = 'raw'
              AND  c.relname = partition_name
        ) THEN
            EXECUTE format(
                'CREATE TABLE IF NOT EXISTS raw.%I PARTITION OF raw.raw_scrapes
                 FOR VALUES FROM (%L) TO (%L)',
                partition_name,
                partition_start::TEXT,
                partition_end::TEXT
            );
        END IF;
    END LOOP;
END$$;

-- 3.3 Таблица нормализованных позиций из raw (до переноса в public)
--     Позволяет связать конкретные позиции с исходным скрейпом.
CREATE TABLE IF NOT EXISTS raw.raw_services (
    id              UUID        NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    scrape_id       UUID        NOT NULL,                  -- -> raw.raw_scrapes.id
    scraped_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),    -- дублируется для FK в партиции

    -- Сырые строковые данные «как есть»
    clinic_name     TEXT,
    clinic_address  TEXT,
    clinic_phone    TEXT,
    clinic_hours    TEXT,

    service_raw_name  TEXT,
    service_raw_price TEXT,
    service_currency  VARCHAR(20),
    service_category  VARCHAR(200),

    -- Полный JSON-объект одной позиции (для отладки и повторной нормализации)
    item_payload    JSONB,

    -- Временная метка «не удалять до»
    retain_until    TIMESTAMPTZ NOT NULL GENERATED ALWAYS AS (scraped_at + INTERVAL '90 days') STORED,

    CONSTRAINT fk_raw_services_scrape
        FOREIGN KEY (scrape_id, scraped_at)
        REFERENCES raw.raw_scrapes (id, scraped_at)
        ON DELETE CASCADE
        DEFERRABLE INITIALLY DEFERRED
);

-- =============================================================================
-- 4. НОРМАЛИЗОВАННЫЙ СЛОЙ (schema: public)
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 4.1 Справочник стандартных услуг (service_catalog)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.service_catalog (
    id          UUID                    NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    name        VARCHAR(500)            NOT NULL,
    category    public.service_category NOT NULL,

    -- Нормализованное имя в нижнем регистре для быстрого поиска
    name_lower  VARCHAR(500)
        GENERATED ALWAYS AS (LOWER(name)) STORED,

    -- tsvector для полнотекстового поиска (русский словарь)
    fts_name    TSVECTOR
        GENERATED ALWAYS AS (
            TO_TSVECTOR('russian', COALESCE(name, ''))
        ) STORED,

    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT uq_service_catalog_name UNIQUE (name)
);

COMMENT ON TABLE  public.service_catalog IS 'Нормативный справочник медицинских услуг MedServicePrice.kz';
COMMENT ON COLUMN public.service_catalog.fts_name IS 'Полнотекстовый вектор (словарь russian)';

-- ---------------------------------------------------------------------------
-- 4.2 Клиники (clinics) — строго по разделу 2.2 ТЗ
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.clinics (
    -- UUID (раздел 2.2 ТЗ)
    id              UUID            NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,

    -- Название клиники (STRING, ТЗ 2.2)
    name            VARCHAR(500)    NOT NULL,

    -- Город (для составного индекса city + category + price_kzt, ТЗ)
    city            VARCHAR(100)    NOT NULL,

    -- Адрес (STRING, ТЗ 2.2)
    address         VARCHAR(1000),

    -- Контакты — телефон (STRING, ТЗ 2.2)
    phone           VARCHAR(200),

    -- URL источника — уникальный идентификатор для дедупликации
    source_url      VARCHAR(2000)   NOT NULL,

    -- Режим работы
    working_hours   VARCHAR(500),

    -- Нормализованное имя (нижний регистр) — для триграммного поиска
    name_lower      VARCHAR(500)
        GENERATED ALWAYS AS (LOWER(name)) STORED,

    -- tsvector: поиск по name + city + address
    fts_name        TSVECTOR
        GENERATED ALWAYS AS (
            TO_TSVECTOR('russian',
                COALESCE(name, '') || ' ' ||
                COALESCE(city, '') || ' ' ||
                COALESCE(address, '')
            )
        ) STORED,

    created_at      TIMESTAMPTZ     NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ     NOT NULL DEFAULT NOW(),

    CONSTRAINT uq_clinics_source_url UNIQUE (source_url)
);

COMMENT ON TABLE  public.clinics IS 'Нормализованный реестр медицинских клиник';
COMMENT ON COLUMN public.clinics.id         IS 'UUID — первичный ключ (ТЗ 2.2)';
COMMENT ON COLUMN public.clinics.phone      IS 'Контакты: телефон (STRING, ТЗ 2.2)';
COMMENT ON COLUMN public.clinics.source_url IS 'URL источника — суррогатный идентификатор клиники при скрейпинге';

-- ---------------------------------------------------------------------------
-- 4.3 Услуги (services) — строго по разделу 2.2 ТЗ
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.services (
    -- UUID (раздел 2.2 ТЗ)
    id                  UUID                    NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,

    -- Внешний ключ на клинику
    clinic_id           UUID                    NOT NULL,

    -- Необязательная привязка к нормативному справочнику
    catalog_service_id  UUID,

    -- Оригинальное сырое название (как спарсено)
    raw_name            VARCHAR(1000)           NOT NULL,

    -- Нормализованное название (после дедупликации / маппинга)
    norm_name           VARCHAR(500),

    -- Нормализованное имя в нижнем регистре (для триграммного индекса)
    norm_name_lower     VARCHAR(500)
        GENERATED ALWAYS AS (LOWER(COALESCE(norm_name, raw_name))) STORED,

    -- Категория (ENUM service_category, раздел 2.2 ТЗ)
    category            public.service_category,

    -- Цена в тенге (DECIMAL, раздел 2.2 ТЗ)
    price_kzt           NUMERIC(14, 2),

    -- Валюта (ENUM currency_code, раздел 2.2 ТЗ)
    currency            public.currency_code    NOT NULL DEFAULT 'KZT',

    -- Срок исполнения (рабочих дней)
    duration_days       SMALLINT,

    -- Флаг актуальности (BOOL, раздел 2.2 ТЗ)
    is_active           BOOLEAN                 NOT NULL DEFAULT TRUE,

    -- Временная метка парсинга данной позиции
    parsed_at           TIMESTAMPTZ             NOT NULL,

    -- Аудит
    created_at          TIMESTAMPTZ             NOT NULL DEFAULT NOW(),

    -- tsvector: поиск по norm_name + raw_name
    fts_name            TSVECTOR
        GENERATED ALWAYS AS (
            TO_TSVECTOR('russian',
                COALESCE(norm_name, '') || ' ' || COALESCE(raw_name, '')
            )
        ) STORED,

    -- Ограничения
    CONSTRAINT fk_services_clinic
        FOREIGN KEY (clinic_id)
        REFERENCES public.clinics (id)
        ON DELETE CASCADE
        DEFERRABLE INITIALLY DEFERRED,

    CONSTRAINT fk_services_catalog
        FOREIGN KEY (catalog_service_id)
        REFERENCES public.service_catalog (id)
        ON DELETE SET NULL
        DEFERRABLE INITIALLY DEFERRED,

    CONSTRAINT chk_services_price_positive
        CHECK (price_kzt IS NULL OR price_kzt >= 0),

    CONSTRAINT chk_services_duration_positive
        CHECK (duration_days IS NULL OR duration_days >= 0)
);

COMMENT ON TABLE  public.services IS 'Нормализованный прайс-лист: одна запись = одна услуга одной клиники';
COMMENT ON COLUMN public.services.id          IS 'UUID — первичный ключ (ТЗ 2.2)';
COMMENT ON COLUMN public.services.price_kzt   IS 'Цена в тенге DECIMAL(14,2) — ТЗ 2.2';
COMMENT ON COLUMN public.services.currency    IS 'Код валюты ENUM currency_code — ТЗ 2.2';
COMMENT ON COLUMN public.services.category    IS 'Категория услуги ENUM service_category — ТЗ 2.2';
COMMENT ON COLUMN public.services.is_active   IS 'Флаг актуальности BOOL — ТЗ 2.2';
COMMENT ON COLUMN public.services.fts_name    IS 'Полнотекстовый вектор: norm_name || raw_name (словарь russian)';

-- =============================================================================
-- 5. ИНДЕКСЫ
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 5.1 RAW-СЛОЙ
-- ---------------------------------------------------------------------------

-- Поиск скрейпов по URL и дате (основной паттерн дедупликации)
CREATE INDEX IF NOT EXISTS ix_raw_scrapes_source_url
    ON raw.raw_scrapes (source_url, scraped_at DESC);

-- Быстрое удаление / архивирование истёкших данных
CREATE INDEX IF NOT EXISTS ix_raw_scrapes_retain_until
    ON raw.raw_scrapes (retain_until);

-- Поиск позиций по scrape_id
CREATE INDEX IF NOT EXISTS ix_raw_services_scrape_id
    ON raw.raw_services (scrape_id);

-- ---------------------------------------------------------------------------
-- 5.2 service_catalog: полнотекстовый поиск
-- ---------------------------------------------------------------------------

-- GIN-индекс на tsvector -> FTS по названиям услуг справочника
CREATE INDEX IF NOT EXISTS ix_service_catalog_fts
    ON public.service_catalog USING GIN (fts_name);

-- GIN-триграмм для ILIKE / нечёткого поиска (pg_trgm)
CREATE INDEX IF NOT EXISTS ix_service_catalog_name_trgm
    ON public.service_catalog USING GIN (name_lower gin_trgm_ops);

-- ---------------------------------------------------------------------------
-- 5.3 clinics: полнотекстовый поиск + фильтрация по городу
-- ---------------------------------------------------------------------------

-- GIN-индекс на tsvector -> FTS по клиникам (name + city + address)
CREATE INDEX IF NOT EXISTS ix_clinics_fts
    ON public.clinics USING GIN (fts_name);

-- GIN-триграмм для нечёткого поиска по названию клиники
CREATE INDEX IF NOT EXISTS ix_clinics_name_trgm
    ON public.clinics USING GIN (name_lower gin_trgm_ops);

-- BTree по городу (входит в составной UI-фильтр: city + category + price_kzt)
CREATE INDEX IF NOT EXISTS ix_clinics_city
    ON public.clinics (city);

-- ---------------------------------------------------------------------------
-- 5.4 services: ключевые индексы (время ответа UI < 3 сек, ТЗ)
-- ---------------------------------------------------------------------------

-- GIN-индекс на tsvector -> FTS по услугам (norm_name + raw_name)
CREATE INDEX IF NOT EXISTS ix_services_fts
    ON public.services USING GIN (fts_name);

-- GIN-триграмм для нечёткого поиска по нормализованному / сырому названию
CREATE INDEX IF NOT EXISTS ix_services_norm_name_trgm
    ON public.services USING GIN (norm_name_lower gin_trgm_ops);

-- *** СОСТАВНОЙ ИНДЕКС (clinic_id + category + price_kzt) — ключевой для UI ***
-- Покрывает запросы фильтрации: WHERE is_active AND clinic_id IN (...) AND category = :cat
-- ORDER BY price_kzt
CREATE INDEX IF NOT EXISTS ix_services_clinic_category_price
    ON public.services (clinic_id, category, price_kzt)
    WHERE is_active = TRUE;

-- Составной индекс по (category, price_kzt) с покрытием clinic_id для JOIN-запросов
-- Применяется при поиске: WHERE s.is_active AND c.city = :city AND s.category = :cat
-- ORDER BY s.price_kzt  — полностью покрывает без обращения к heap
CREATE INDEX IF NOT EXISTS ix_services_category_price_active
    ON public.services (category, price_kzt)
    INCLUDE (clinic_id, norm_name, duration_days)
    WHERE is_active = TRUE;

-- Индекс для быстрой деактивации устаревших версий услуги клиники
CREATE INDEX IF NOT EXISTS ix_services_clinic_raw_name_active
    ON public.services (clinic_id, raw_name, is_active);

-- Общий фильтр всех UI-запросов
CREATE INDEX IF NOT EXISTS ix_services_is_active
    ON public.services (is_active);

-- Для cron-джоба деактивации устаревших записей
CREATE INDEX IF NOT EXISTS ix_services_parsed_at
    ON public.services (parsed_at DESC)
    WHERE is_active = TRUE;

-- Для JOIN-запросов через catalog
CREATE INDEX IF NOT EXISTS ix_services_catalog_service_id
    ON public.services (catalog_service_id)
    WHERE catalog_service_id IS NOT NULL;

-- =============================================================================
-- 6. ТРИГГЕРЫ
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 6.1 Автоматическое обновление clinics.updated_at
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.fn_set_updated_at()
RETURNS TRIGGER
LANGUAGE plpgsql AS
$$
BEGIN
    NEW.updated_at := NOW();
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_clinics_updated_at ON public.clinics;
CREATE TRIGGER trg_clinics_updated_at
    BEFORE UPDATE ON public.clinics
    FOR EACH ROW
    EXECUTE FUNCTION public.fn_set_updated_at();

-- ---------------------------------------------------------------------------
-- 6.2 Защита от удаления сырых данных раньше срока (retain_until)
--     Политика хранения: данные хранятся >= 90 дней (Raw-слой ТЗ)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION raw.fn_protect_raw_retention()
RETURNS TRIGGER
LANGUAGE plpgsql AS
$$
BEGIN
    IF OLD.retain_until > NOW() THEN
        RAISE EXCEPTION
            'Удаление запрещено: raw_scrapes id=% не достиг срока хранения retain_until=%. '
            'Политика: минимум 90 дней.',
            OLD.id, OLD.retain_until;
    END IF;
    RETURN OLD;
END;
$$;

DROP TRIGGER IF EXISTS trg_raw_scrapes_retention ON raw.raw_scrapes;
CREATE TRIGGER trg_raw_scrapes_retention
    BEFORE DELETE ON raw.raw_scrapes
    FOR EACH ROW
    EXECUTE FUNCTION raw.fn_protect_raw_retention();

-- Аналогичная защита для raw_services
CREATE OR REPLACE FUNCTION raw.fn_protect_raw_services_retention()
RETURNS TRIGGER
LANGUAGE plpgsql AS
$$
BEGIN
    IF OLD.retain_until > NOW() THEN
        RAISE EXCEPTION
            'Удаление запрещено: raw_services id=% не достиг срока хранения retain_until=%. '
            'Политика: минимум 90 дней.',
            OLD.id, OLD.retain_until;
    END IF;
    RETURN OLD;
END;
$$;

DROP TRIGGER IF EXISTS trg_raw_services_retention ON raw.raw_services;
CREATE TRIGGER trg_raw_services_retention
    BEFORE DELETE ON raw.raw_services
    FOR EACH ROW
    EXECUTE FUNCTION raw.fn_protect_raw_services_retention();

-- =============================================================================
-- 7. ФУНКЦИЯ ОЧИСТКИ УСТАРЕВШИХ RAW-ДАННЫХ (для cron / pg_cron)
-- =============================================================================
-- Вызов: SELECT * FROM raw.purge_expired_scrapes();
-- Рекомендуется запускать еженедельно:
--   SELECT cron.schedule('purge-raw', '0 3 * * 0', $$SELECT raw.purge_expired_scrapes()$$);
-- =============================================================================
CREATE OR REPLACE FUNCTION raw.purge_expired_scrapes(
    p_dry_run BOOLEAN DEFAULT FALSE
)
RETURNS TABLE (
    deleted_scrapes  BIGINT,
    deleted_services BIGINT,
    oldest_remaining TIMESTAMPTZ
)
LANGUAGE plpgsql AS
$$
DECLARE
    v_scrapes  BIGINT := 0;
    v_services BIGINT := 0;
    v_oldest   TIMESTAMPTZ;
BEGIN
    IF p_dry_run THEN
        -- Только показать, что будет удалено (без изменений)
        SELECT COUNT(*) INTO v_scrapes
        FROM   raw.raw_scrapes
        WHERE  retain_until <= NOW();

        SELECT COUNT(*) INTO v_services
        FROM   raw.raw_services
        WHERE  retain_until <= NOW();
    ELSE
        -- Подсчитываем raw_services до удаления (CASCADE уберёт их автоматически)
        SELECT COUNT(*) INTO v_services
        FROM   raw.raw_services
        WHERE  retain_until <= NOW();

        -- Реальное удаление (CASCADE очищает raw_services)
        WITH del_scrapes AS (
            DELETE FROM raw.raw_scrapes
            WHERE retain_until <= NOW()
            RETURNING id
        )
        SELECT COUNT(*) INTO v_scrapes FROM del_scrapes;
    END IF;

    SELECT MIN(scraped_at) INTO v_oldest FROM raw.raw_scrapes;

    RETURN QUERY SELECT v_scrapes, v_services, v_oldest;
END;
$$;

COMMENT ON FUNCTION raw.purge_expired_scrapes IS
    'Удаляет записи raw_scrapes с истёкшим retain_until (>= 90 дней). '
    'p_dry_run=TRUE — только отчёт без изменений данных.';

-- =============================================================================
-- 8. СТАНДАРТНЫЙ СПРАВОЧНИК УСЛУГ (seed data)
-- =============================================================================

INSERT INTO public.service_catalog (name, category) VALUES
    -- Лабораторная диагностика (25 позиций)
    ('Общий анализ крови (ОАК) с лейкоцитарной формулой',         'Лабораторная диагностика'),
    ('Общий анализ мочи (ОАМ) с микроскопией осадка',             'Лабораторная диагностика'),
    ('Биохимический анализ крови (базовый профиль)',               'Лабораторная диагностика'),
    ('Анализ крови на глюкозу',                                    'Лабораторная диагностика'),
    ('Гликированный гемоглобин (HbA1c)',                           'Лабораторная диагностика'),
    ('Липидный профиль (холестерин, ЛПВП, ЛПНП, триглицериды)',   'Лабораторная диагностика'),
    ('Коагулограмма (свертываемость крови, протромбин, МНО)',      'Лабораторная диагностика'),
    ('ТТГ (Тиреотропный гормон)',                                  'Лабораторная диагностика'),
    ('Свободный Т4 (Тироксин свободный)',                          'Лабораторная диагностика'),
    ('Свободный Т3 (Трийодтиронин свободный)',                     'Лабораторная диагностика'),
    ('ПЦР тест на COVID-19 (количественный)',                      'Лабораторная диагностика'),
    ('Исследование уровня витамина D (25-OH)',                     'Лабораторная диагностика'),
    ('Анализ на ВИЧ (антитела к ВИЧ 1/2 + антиген p24)',          'Лабораторная диагностика'),
    ('Анализ на сифилис (микрореакция преципитации / RPR)',        'Лабораторная диагностика'),
    ('Гепатит B (HBsAg / качественный тест)',                      'Лабораторная диагностика'),
    ('Гепатит C (Anti-HCV / суммарные антитела)',                  'Лабораторная диагностика'),
    ('Онкомаркер ПСА общий (для мужчин)',                          'Лабораторная диагностика'),
    ('Онкомаркер СА-125 (для женщин)',                             'Лабораторная диагностика'),
    ('Онкомаркер СА 15-3 (молочная железа)',                       'Лабораторная диагностика'),
    ('Креатинин в сыворотке крови (почечная проба)',               'Лабораторная диагностика'),
    ('Мочевина в сыворотке крови (почечная проба)',                'Лабораторная диагностика'),
    ('Билирубин общий (печеночная проба)',                         'Лабораторная диагностика'),
    ('АЛТ (Аланинаминотрансфераза)',                               'Лабораторная диагностика'),
    ('АСТ (Аспартатаминотрансфераза)',                             'Лабораторная диагностика'),
    ('Определение группы крови и резус-фактора',                  'Лабораторная диагностика'),
    -- УЗИ (15 позиций)
    ('УЗИ органов брюшной полости (печень, желчный пузырь, поджелудочная, селезенка)', 'УЗИ'),
    ('УЗИ почек и надпочечников',                                  'УЗИ'),
    ('УЗИ щитовидной железы',                                      'УЗИ'),
    ('УЗИ молочных желез',                                         'УЗИ'),
    ('УЗИ органов малого таза (гинекологическое трансвагинальное / трансабдоминальное)', 'УЗИ'),
    ('УЗИ предстательной железы (простаты / ТРУЗИ)',               'УЗИ'),
    ('УЗИ мочевого пузыря с определением остаточной мочи',        'УЗИ'),
    ('УЗИ сердца (Эхокардиография / ЭхоКГ)',                       'УЗИ'),
    ('УЗИ сосудов шеи (УЗДГ брахиоцефальных артерий / БЦА)',      'УЗИ'),
    ('УЗИ вен нижних конечностей (дуплексное сканирование)',       'УЗИ'),
    ('УЗИ суставов (коленные / тазобедренные / плечевые)',         'УЗИ'),
    ('УЗИ лимфатических узлов (одна анатомическая зона)',          'УЗИ'),
    ('УЗИ мягких тканей',                                          'УЗИ'),
    ('УЗИ плода при беременности (первый триместр скрининг)',      'УЗИ'),
    ('УЗИ слюнных желез',                                          'УЗИ'),
    -- Приемы врачей (10 позиций)
    ('Прием терапевта (первичная консультация)',                   'Приемы врачей'),
    ('Прием педиатра (первичная консультация)',                    'Приемы врачей'),
    ('Прием кардиолога (первичная консультация)',                  'Приемы врачей'),
    ('Прием невролога (первичная консультация)',                   'Приемы врачей'),
    ('Прием гинеколога (первичная консультация)',                  'Приемы врачей'),
    ('Прием уролога (первичная консультация)',                     'Приемы врачей'),
    ('Прием эндокринолога (первичная консультация)',               'Приемы врачей'),
    ('Прием офтальмолога (первичная консультация)',                'Приемы врачей'),
    ('Прием отоларинголога / ЛОР-врача (первичная консультация)', 'Приемы врачей'),
    ('Прием дерматолога (первичная консультация)',                 'Приемы врачей')
ON CONFLICT (name) DO NOTHING;

-- =============================================================================
-- 9. ТАБЛИЦА ВЕРСИЙ МИГРАЦИЙ
-- =============================================================================
CREATE TABLE IF NOT EXISTS public.schema_migrations (
    version         VARCHAR(50)     NOT NULL PRIMARY KEY,
    description     VARCHAR(500)    NOT NULL,
    applied_at      TIMESTAMPTZ     NOT NULL DEFAULT NOW(),
    checksum        VARCHAR(64)                -- SHA-256 файла миграции
);

INSERT INTO public.schema_migrations (version, description) VALUES
    ('V1', 'Initial schema: raw layer (raw_scrapes partitioned, raw_services), '
            'normalized layer (clinics, services, service_catalog), '
            'ENUMs (service_category, currency_code), '
            'FTS indexes (GIN tsvector + pg_trgm), '
            'composite indexes (clinic_id/category/price_kzt), '
            'retention triggers (90 days), seed data (50 services)')
ON CONFLICT (version) DO NOTHING;

-- =============================================================================
-- КОНЕЦ ФАЙЛА init.sql
-- =============================================================================
