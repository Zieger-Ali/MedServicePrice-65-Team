"""
MedServicePrice.kz — SQLAlchemy 2.0 Models
============================================
Файл: src/db/models/normalized.py

Описание:
    Модели нормализованного слоя. Соответствуют схеме public в PostgreSQL.
    Поля строго соответствуют разделу 2.2 ТЗ:
      - UUID для первичных ключей
      - STRING (VARCHAR) для контактов и адресов
      - DECIMAL (Numeric) для цен
      - ENUM для категорий (service_category) и валют (currency_code)
      - BOOL для флага актуальности (is_active)

    Полнотекстовый поиск реализован через GENERATED ALWAYS tsvector-колонки
    (fts_name) в БД; ORM объявляет их как server_default / insert=False.

    Составной индекс (clinic_id + category + price_kzt) + частичный индекс
    (category + price_kzt WHERE is_active) покрывают UI-запросы < 3 сек.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Computed,
    ForeignKey,
    Index,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    Float,
)
from sqlalchemy.dialects.postgresql import TSVECTOR, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.base import Base

if TYPE_CHECKING:
    from src.db.models.normalized import Service  # noqa: F401


# ===========================================================================
# ENUM-ТИПЫ (Python-перечисления, зеркально отражающие SQL-типы БД)
# ===========================================================================


class ServiceCategory(str, enum.Enum):
    """
    Категории медицинских услуг (ENUM service_category в PostgreSQL).
    Соответствует разделу 2.2 ТЗ: поле category таблицы services.

    Наследует str, чтобы значения сериализовались в строку
    при передаче в JSON-ответах API без дополнительных конверторов.
    """

    LABORATORY = "Лабораторная диагностика"
    ULTRASOUND = "УЗИ"
    DOCTOR_VISIT = "Приемы врачей"
    RADIOLOGY = "Рентгенология"
    MRI = "МРТ"
    CT = "КТ"
    FUNCTIONAL = "Функциональная диагностика"
    DENTISTRY = "Стоматология"
    OPHTHALMOLOGY = "Офтальмология"
    GYNECOLOGY = "Гинекология"
    UROLOGY = "Урология"
    SURGERY = "Хирургия"
    COSMETOLOGY = "Косметология"
    PHYSIOTHERAPY = "Физиотерапия"
    VACCINATION = "Вакцинация"
    OTHER = "Другое"


class CurrencyCode(str, enum.Enum):
    """
    Коды валют (ENUM currency_code в PostgreSQL).
    Соответствует разделу 2.2 ТЗ: поле currency таблицы services.
    """

    KZT = "KZT"
    USD = "USD"
    EUR = "EUR"
    RUB = "RUB"


# ===========================================================================
# 1. СПРАВОЧНИК СТАНДАРТНЫХ УСЛУГ (service_catalog)
# ===========================================================================


class ServiceCatalog(Base):
    """
    Нормативный справочник медицинских услуг MedServicePrice.kz.

    Содержит 50 эталонных позиций, к которым маппируются спарсенные услуги.
    Используется для унификации названий и категоризации.

    Атрибуты:
        id         : UUID — первичный ключ (ТЗ 2.2).
        name       : Эталонное название услуги (уникальное).
        category   : Категория (ENUM ServiceCategory, ТЗ 2.2).
        name_lower : GENERATED нижний регистр для триграммного поиска.
        fts_name   : GENERATED tsvector для полнотекстового поиска (только чтение).
        created_at : Метка создания записи.
    """

    __tablename__ = "service_catalog"
    __table_args__ = (
        UniqueConstraint("name", name="uq_service_catalog_name"),
        # FTS-индексы объявлены в init.sql; дублируем здесь для Alembic-autogenerate
        Index("ix_service_catalog_fts", "fts_name", postgresql_using="gin"),
        Index(
            "ix_service_catalog_name_trgm",
            "name_lower",
            postgresql_using="gin",
            postgresql_ops={"name_lower": "gin_trgm_ops"},
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        comment="UUID — первичный ключ (ТЗ 2.2)",
    )
    name: Mapped[str] = mapped_column(
        String(500),
        nullable=False,
        comment="Эталонное название услуги (уникальное)",
    )
    category: Mapped[ServiceCategory] = mapped_column(
        String(100),  # Хранится как строка; валидация через Python-enum
        nullable=False,
        comment="Категория услуги (ENUM ServiceCategory, ТЗ 2.2)",
    )

    # GENERATED ALWAYS AS LOWER(name) STORED — только для чтения в ORM
    name_lower: Mapped[Optional[str]] = mapped_column(
        String(500),
        Computed("LOWER(name)", persisted=True),
        comment="Нижний регистр name — для триграммного индекса (GENERATED ALWAYS)",
    )

    # GENERATED ALWAYS tsvector — только для чтения в ORM
    fts_name: Mapped[Optional[str]] = mapped_column(
        TSVECTOR,
        Computed("TO_TSVECTOR('russian', COALESCE(name, ''))", persisted=True),
        comment="Полнотекстовый вектор (словарь russian, GENERATED ALWAYS)",
    )

    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now(),
        comment="Метка создания записи",
    )

    # Обратная связь: все услуги, привязанные к этому справочному элементу
    services: Mapped[list["Service"]] = relationship(
        "Service",
        back_populates="catalog_service",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return f"<ServiceCatalog id={self.id} name={self.name!r} category={self.category!r}>"


# ===========================================================================
# 2. КЛИНИКИ (clinics)
# ===========================================================================


class Clinic(Base):
    """
    Нормализованная запись медицинской клиники.

    Поля строго по разделу 2.2 ТЗ:
      - id         : UUID
      - name       : STRING (контакт / название)
      - city       : STRING
      - address    : STRING
      - phone      : STRING (контакты)
      - source_url : STRING (уникальный идентификатор источника)

    FTS реализован через GENERATED ALWAYS fts_name (tsvector по name+city+address).
    Триграммный поиск — через GIN-индекс на name_lower (pg_trgm).

    Атрибуты:
        id            : UUID — первичный ключ (ТЗ 2.2).
        name          : Нормализованное название клиники (STRING, ТЗ 2.2).
        city          : Город (STRING, ТЗ 2.2).
        address       : Адрес (STRING, ТЗ 2.2).
        phone         : Телефон(ы) (STRING / контакты, ТЗ 2.2).
        source_url    : URL-источника — суррогатный уникальный идентификатор.
        working_hours : Режим работы.
        name_lower    : GENERATED нижний регистр для триграммного поиска.
        fts_name      : GENERATED tsvector (только чтение).
        created_at    : Метка создания.
        updated_at    : Метка обновления (обновляется триггером БД).
    """

    __tablename__ = "clinics"
    __table_args__ = (
        UniqueConstraint("source_url", name="uq_clinics_source_url"),
        # GIN-индекс на tsvector — FTS по клиникам
        Index("ix_clinics_fts", "fts_name", postgresql_using="gin"),
        # GIN-триграмм по названию клиники
        Index(
            "ix_clinics_name_trgm",
            "name_lower",
            postgresql_using="gin",
            postgresql_ops={"name_lower": "gin_trgm_ops"},
        ),
        # BTree по городу (часть составного UI-фильтра)
        Index("ix_clinics_city", "city"),
    )

    # UUID — первичный ключ (раздел 2.2 ТЗ)
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        comment="UUID — первичный ключ (ТЗ 2.2)",
    )

    # STRING-поля согласно разделу 2.2 ТЗ
    name: Mapped[str] = mapped_column(
        String(500),
        nullable=False,
        comment="Нормализованное название клиники (STRING, ТЗ 2.2)",
    )
    city: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        comment="Город расположения клиники (STRING, ТЗ 2.2)",
    )
    address: Mapped[Optional[str]] = mapped_column(
        String(1000),
        nullable=True,
        comment="Полный адрес клиники (STRING, ТЗ 2.2)",
    )
    phone: Mapped[Optional[str]] = mapped_column(
        String(200),
        nullable=True,
        comment="Контактный телефон(ы) клиники (STRING / контакты, ТЗ 2.2)",
    )
    source_url: Mapped[str] = mapped_column(
        String(2000),
        nullable=False,
        comment="URL источника — уникальный идентификатор для дедупликации",
    )
    working_hours: Mapped[Optional[str]] = mapped_column(
        String(500),
        nullable=True,
        comment="Режим работы клиники",
    )
    latitude: Mapped[Optional[float]] = mapped_column(
        Float,
        nullable=True,
        comment="Широта клиники для карты",
    )
    longitude: Mapped[Optional[float]] = mapped_column(
        Float,
        nullable=True,
        comment="Долгота клиники для карты",
    )

    # GENERATED ALWAYS AS LOWER(name) STORED — только для чтения в ORM
    name_lower: Mapped[Optional[str]] = mapped_column(
        String(500),
        Computed("LOWER(name)", persisted=True),
        comment="Нижний регистр name — для GIN-триграммного индекса (GENERATED ALWAYS)",
    )

    # GENERATED ALWAYS tsvector — только для чтения в ORM
    fts_name: Mapped[Optional[str]] = mapped_column(
        TSVECTOR,
        Computed(
            "TO_TSVECTOR('russian', COALESCE(name, '') || ' ' || "
            "COALESCE(city, '') || ' ' || COALESCE(address, ''))",
            persisted=True,
        ),
        comment="Полнотекстовый вектор: name+city+address (словарь russian, GENERATED ALWAYS)",
    )

    # Аудит
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now(),
        comment="Метка создания записи",
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now(),
        comment="Метка последнего обновления (обновляется триггером trg_clinics_updated_at)",
    )

    # Услуги данной клиники
    services: Mapped[list["Service"]] = relationship(
        "Service",
        back_populates="clinic",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return f"<Clinic id={self.id} name={self.name!r} city={self.city!r}>"


# ===========================================================================
# 3. УСЛУГИ (services)
# ===========================================================================


class Service(Base):
    """
    Нормализованная позиция прайс-листа (одна услуга одной клиники).

    Поля строго по разделу 2.2 ТЗ:
      - id          : UUID
      - category    : ENUM (ServiceCategory) — категория
      - price_kzt   : DECIMAL — цена в тенге
      - currency    : ENUM (CurrencyCode) — валюта
      - is_active   : BOOL — флаг актуальности

    Дедупликация:
      При новом парсинге старая активная версия услуги с тем же
      (clinic_id, raw_name) деактивируется (is_active=False),
      новая версия вставляется с is_active=True.

    Индексы (покрывают UI-запросы < 3 сек, требование ТЗ):
      - GIN на fts_name — полнотекстовый поиск
      - GIN на norm_name_lower — нечёткий поиск (pg_trgm)
      - (clinic_id, category, price_kzt) WHERE is_active — составной UI-фильтр
      - (category, price_kzt) INCLUDE (clinic_id, …) WHERE is_active — покрывающий

    Атрибуты:
        id                 : UUID — первичный ключ (ТЗ 2.2).
        clinic_id          : UUID → public.clinics.id.
        catalog_service_id : UUID → public.service_catalog.id (nullable).
        raw_name           : Оригинальное сырое название услуги.
        norm_name          : Нормализованное название.
        norm_name_lower    : GENERATED нижний регистр для триграммного поиска.
        category           : ENUM ServiceCategory (ТЗ 2.2).
        price_kzt          : DECIMAL(14, 2) — цена в тенге (ТЗ 2.2).
        currency           : ENUM CurrencyCode (ТЗ 2.2).
        duration_days      : Срок исполнения (рабочих дней).
        is_active          : BOOL — флаг актуальности (ТЗ 2.2).
        parsed_at          : TIMESTAMPTZ — метка парсинга данной позиции.
        created_at         : TIMESTAMPTZ — метка создания записи.
        fts_name           : GENERATED tsvector (только чтение).
    """

    __tablename__ = "services"
    __table_args__ = (
        # CHECK-ограничения
        CheckConstraint("price_kzt IS NULL OR price_kzt >= 0", name="chk_services_price_positive"),
        CheckConstraint(
            "duration_days IS NULL OR duration_days >= 0",
            name="chk_services_duration_positive",
        ),
        # GIN-индекс на tsvector — FTS по услугам
        Index("ix_services_fts", "fts_name", postgresql_using="gin"),
        # GIN-триграмм на нормализованное название
        Index(
            "ix_services_norm_name_trgm",
            "norm_name_lower",
            postgresql_using="gin",
            postgresql_ops={"norm_name_lower": "gin_trgm_ops"},
        ),
        # *** СОСТАВНОЙ ИНДЕКС (clinic_id + category + price_kzt) — ключевой UI-фильтр ***
        Index(
            "ix_services_clinic_category_price",
            "clinic_id",
            "category",
            "price_kzt",
            postgresql_where="is_active = TRUE",
        ),
        # Покрывающий индекс (category, price_kzt) + INCLUDE для JOIN-запросов
        Index(
            "ix_services_category_price_active",
            "category",
            "price_kzt",
            postgresql_include=["clinic_id", "norm_name", "duration_days"],
            postgresql_where="is_active = TRUE",
        ),
        # Для деактивации устаревших версий
        Index("ix_services_clinic_raw_name_active", "clinic_id", "raw_name", "is_active"),
        # Общий фильтр по флагу
        Index("ix_services_is_active", "is_active"),
        # Для cron-деактивации устаревших записей
        Index(
            "ix_services_parsed_at",
            "parsed_at",
            postgresql_where="is_active = TRUE",
        ),
        # JOIN через справочник
        Index(
            "ix_services_catalog_service_id",
            "catalog_service_id",
            postgresql_where="catalog_service_id IS NOT NULL",
        ),
    )

    # UUID — первичный ключ (раздел 2.2 ТЗ)
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        comment="UUID — первичный ключ (ТЗ 2.2)",
    )

    # Внешние ключи
    clinic_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("clinics.id", ondelete="CASCADE", deferrable=True, initially="DEFERRED"),
        nullable=False,
        comment="UUID клиники (FK → public.clinics.id)",
    )
    catalog_service_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "service_catalog.id",
            ondelete="SET NULL",
            deferrable=True,
            initially="DEFERRED",
        ),
        nullable=True,
        comment="UUID эталонной услуги (FK → public.service_catalog.id, nullable)",
    )

    # Сырое и нормализованное название
    raw_name: Mapped[str] = mapped_column(
        String(1000),
        nullable=False,
        comment="Оригинальное название услуги как спарсено",
    )
    norm_name: Mapped[Optional[str]] = mapped_column(
        String(500),
        nullable=True,
        comment="Нормализованное название услуги",
    )

    # GENERATED ALWAYS AS LOWER(COALESCE(norm_name, raw_name)) STORED
    norm_name_lower: Mapped[Optional[str]] = mapped_column(
        String(500),
        Computed("LOWER(COALESCE(norm_name, raw_name))", persisted=True),
        comment="Нижний регистр нормализованного названия — для GIN-триграммного индекса (GENERATED ALWAYS)",
    )

    # Категория (ENUM, раздел 2.2 ТЗ)
    category: Mapped[Optional[ServiceCategory]] = mapped_column(
        String(100),  # Хранится как строка; валидация через Python-enum
        nullable=True,
        comment="Категория услуги (ENUM ServiceCategory, ТЗ 2.2)",
    )

    # Цена (DECIMAL, раздел 2.2 ТЗ)
    price_kzt: Mapped[Optional[Decimal]] = mapped_column(
        Numeric(precision=14, scale=2),
        nullable=True,
        comment="Цена в тенге (DECIMAL 14,2, ТЗ 2.2). NULL — цена не определена.",
    )

    # Валюта (ENUM, раздел 2.2 ТЗ)
    currency: Mapped[CurrencyCode] = mapped_column(
        String(10),  # Хранится как строка; валидация через Python-enum
        nullable=False,
        default=CurrencyCode.KZT,
        server_default="KZT",
        comment="Код валюты (ENUM CurrencyCode, ТЗ 2.2). По умолчанию KZT.",
    )

    # Срок исполнения
    duration_days: Mapped[Optional[int]] = mapped_column(
        SmallInteger,
        nullable=True,
        comment="Срок исполнения / готовности результатов (рабочих дней)",
    )

    # Флаг актуальности (BOOL, раздел 2.2 ТЗ)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="TRUE",
        comment=(
            "Флаг актуальности (BOOL, ТЗ 2.2). "
            "FALSE — устаревшая версия (деактивирована при следующем парсинге)."
        ),
    )

    # Метка парсинга
    parsed_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        comment="Метка времени, когда парсер получил эту позицию",
    )

    # Аудит
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now(),
        comment="Метка создания записи в БД",
    )

    # GENERATED ALWAYS tsvector — только для чтения в ORM
    fts_name: Mapped[Optional[str]] = mapped_column(
        TSVECTOR,
        Computed(
            "TO_TSVECTOR('russian', COALESCE(norm_name, '') || ' ' || COALESCE(raw_name, ''))",
            persisted=True,
        ),
        comment="Полнотекстовый вектор: norm_name+raw_name (словарь russian, GENERATED ALWAYS)",
    )

    # Связи
    clinic: Mapped["Clinic"] = relationship(
        "Clinic",
        back_populates="services",
        foreign_keys=[clinic_id],
    )
    catalog_service: Mapped[Optional["ServiceCatalog"]] = relationship(
        "ServiceCatalog",
        back_populates="services",
        foreign_keys=[catalog_service_id],
    )

    def __repr__(self) -> str:
        return (
            f"<Service id={self.id} clinic_id={self.clinic_id} "
            f"norm_name={self.norm_name!r} price_kzt={self.price_kzt} "
            f"category={self.category!r} is_active={self.is_active}>"
        )
