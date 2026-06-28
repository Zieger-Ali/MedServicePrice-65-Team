"""
src/db/models/__init__.py

Центральный импорт всех SQLAlchemy 2.0 моделей MedServicePrice.kz.

Порядок импортов важен: Base должен быть импортирован первым,
чтобы метаданные таблиц корректно регистрировались перед
вызовом Base.metadata.create_all() или alembic autogenerate.

Публичный API:
    Base           — DeclarativeBase (src.db.base)

    --- Raw-слой (schema: raw) ---
    RawScrape      — полный снимок одного парсинг-запроса
    RawService     — отдельная позиция из сырого скрейпа

    --- Нормализованный слой (schema: public) ---
    ServiceCatalog — нормативный справочник 50 эталонных услуг
    Clinic         — нормализованная запись клиники (UUID, STRING-поля)
    Service        — нормализованная позиция прайс-листа (DECIMAL, ENUM, BOOL)

    --- Enum-типы (Python-зеркала SQL ENUM) ---
    ServiceCategory — категории услуг (ТЗ 2.2)
    CurrencyCode    — коды валют (ТЗ 2.2)
"""

from src.db.base import Base

# Raw-слой
from src.db.models.raw import RawScrape, RawService, RawClinic, RAW_RETENTION_DAYS

# Нормализованный слой + enum-типы
from src.db.models.normalized import (
    Clinic,
    CurrencyCode,
    Service,
    ServiceCatalog,
    ServiceCategory,
)

__all__ = [
    # Base
    "Base",
    # Raw-слой
    "RawScrape",
    "RawService",
    "RawClinic",
    "RAW_RETENTION_DAYS",
    # Нормализованный слой
    "ServiceCatalog",
    "Clinic",
    "Service",
    # Enum-типы
    "ServiceCategory",
    "CurrencyCode",
]
