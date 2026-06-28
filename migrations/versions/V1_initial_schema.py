"""
MedServicePrice.kz — Alembic Migration
=======================================
Файл    : migrations/versions/V1_initial_schema.py
Ревизия : V1_initial_schema
Создана : 2026-06-27
Описание: Начальная инициализация схемы БД.

Примечание:
    Эта миграция идемпотентна — использует IF NOT EXISTS во всех DDL-командах.
    Если вы запускаете init.sql напрямую через psql, эту миграцию можно
    пропустить, пометив её как применённую вручную:

        alembic stamp V1_initial_schema

    Миграция вызывает init.sql через op.execute(), что гарантирует
    идентичность схемы с SQL-файлом.
"""

from pathlib import Path

from alembic import op

# ---------------------------------------------------------------------------
# Идентификаторы ревизии
# ---------------------------------------------------------------------------
revision: str = "V1_initial_schema"
down_revision = None           # Базовая ревизия (нет предыдущей)
branch_labels = None
depends_on = None

# Путь к init.sql (относительно корня проекта)
INIT_SQL_PATH = Path(__file__).parents[2] / "sql" / "init.sql"


def upgrade() -> None:
    """
    Применяет полную начальную схему через init.sql.

    Содержимое init.sql идемпотентно (IF NOT EXISTS / ON CONFLICT DO NOTHING),
    поэтому повторный запуск безопасен.
    """
    sql_content = INIT_SQL_PATH.read_text(encoding="utf-8")
    op.execute(sql_content)


def downgrade() -> None:
    """
    Откат V1: удаление всех объектов в обратном порядке.

    ВНИМАНИЕ: Это деструктивная операция!
    Все данные в схемах raw и public будут УДАЛЕНЫ БЕЗВОЗВРАТНО.
    Перед выполнением убедитесь, что у вас есть актуальный бэкап.
    """
    # 1. Удаляем функции
    op.execute("DROP FUNCTION IF EXISTS raw.purge_expired_scrapes(BOOLEAN) CASCADE;")
    op.execute("DROP FUNCTION IF EXISTS raw.fn_protect_raw_services_retention() CASCADE;")
    op.execute("DROP FUNCTION IF EXISTS raw.fn_protect_raw_retention() CASCADE;")
    op.execute("DROP FUNCTION IF EXISTS public.fn_set_updated_at() CASCADE;")

    # 2. Удаляем таблицы нормализованного слоя
    op.execute("DROP TABLE IF EXISTS public.schema_migrations CASCADE;")
    op.execute("DROP TABLE IF EXISTS public.services CASCADE;")
    op.execute("DROP TABLE IF EXISTS public.clinics CASCADE;")
    op.execute("DROP TABLE IF EXISTS public.service_catalog CASCADE;")

    # 3. Удаляем таблицы сырого слоя (партиционированная — CASCADE убирает партиции)
    op.execute("DROP TABLE IF EXISTS raw.raw_services CASCADE;")
    op.execute("DROP TABLE IF EXISTS raw.raw_scrapes CASCADE;")

    # 4. Удаляем ENUM-типы
    op.execute("DROP TYPE IF EXISTS public.currency_code CASCADE;")
    op.execute("DROP TYPE IF EXISTS public.service_category CASCADE;")

    # 5. Удаляем схему raw
    op.execute("DROP SCHEMA IF EXISTS raw CASCADE;")
