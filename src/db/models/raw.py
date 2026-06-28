"""
MedServicePrice.kz — SQLAlchemy 2.0 Models
============================================
Файл: src/db/models/raw.py

Описание:
    Модели сырого (raw) слоя. Соответствуют схеме raw в PostgreSQL.
    Хранят необработанные данные парсера строго в том виде, в котором
    они получены, без какой-либо нормализации.

Политика хранения:
    Данные удаляются НЕ ранее 90 дней с момента записи.
    В БД это обеспечивается:
      1. Колонкой retain_until (GENERATED ALWAYS AS scraped_at + 90 days).
      2. Триггером trg_raw_scrapes_retention, который блокирует DELETE.
    На уровне ORM — методом is_eligible_for_deletion() для явной проверки.

Примечание о партиционировании:
    raw.raw_scrapes секционирована по месяцам. SQLAlchemy работает с
    партиционированными таблицами прозрачно через родительскую таблицу.
    Составной PK (id, scraped_at) обязателен для совместимости с
    декларативным партиционированием PostgreSQL.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone, timedelta
from typing import TYPE_CHECKING, Any, Dict, Optional

from sqlalchemy import (
    Boolean,
    ForeignKeyConstraint,
    Index,
    SmallInteger,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.ext.hybrid import hybrid_property

from src.db.base import Base

if TYPE_CHECKING:
    from src.db.models.raw import RawService  # noqa: F401


# ---------------------------------------------------------------------------
# Константа политики хранения
# ---------------------------------------------------------------------------
RAW_RETENTION_DAYS: int = 90


class RawScrape(Base):
    """
    Полный снимок одного парсинг-запроса к источнику.

    Хранится в схеме raw (секционированная таблица raw.raw_scrapes).
    Каждая строка — результат одного HTTP-запроса парсера:
    полный raw_payload (JSONB), URL, статус, метка времени.

    Атрибуты:
        id           : UUID — первичный ключ (часть составного PK с scraped_at).
        scraped_at   : TIMESTAMPTZ — метка времени запроса (часть составного PK
                       для совместимости с range-партиционированием).
        source_url   : URL источника данных.
        parser_name  : Идентификатор парсера ('invitro', 'kdl', 'olymp', …).
        city         : Город, если определён на этапе парсинга.
        raw_payload  : Полный JSONB-ответ (обязательное поле).
        raw_text     : Резервный текстовый ответ (если JSONB-парсинг не удался).
        http_status  : HTTP-статус ответа источника.
        parse_ok     : True — парсинг успешен; False — ошибка.
        error_message: Текст ошибки (если parse_ok = False).
        retain_until : Вычисляется в БД как scraped_at + 90 дней.
                       Только для чтения — изменение запрещено триггером.
    """

    __tablename__ = "raw_scrapes"
    __table_args__ = (
        # Индексы объявляются в init.sql; здесь дублируем только критичные
        Index("ix_raw_scrapes_source_url", "source_url", "scraped_at"),
        Index("ix_raw_scrapes_retain_until", "retain_until"),
        {"schema": "raw"},
    )

    # Составной первичный ключ (требование range-партиции по scraped_at)
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        comment="UUID — суррогатный первичный ключ скрейпа",
    )
    scraped_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        primary_key=True,  # Составная часть PK для партиции
        server_default=func.now(),
        nullable=False,
        comment="Метка времени запроса (UTC); входит в составной PK для партиционирования",
    )

    # Источник данных
    source_url: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        comment="URL источника данных",
    )
    parser_name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        comment="Идентификатор парсера (invitro, kdl, olymp, …)",
    )
    city: Mapped[Optional[str]] = mapped_column(
        String(100),
        nullable=True,
        comment="Город, определённый на этапе скрейпинга",
    )

    # Полезная нагрузка
    raw_payload: Mapped[Dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        comment="Полный JSONB-ответ парсера (обязательное поле)",
    )
    raw_text: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="Резервный текстовый ответ (если JSONB-парсинг не удался)",
    )

    # Метаданные HTTP
    http_status: Mapped[Optional[int]] = mapped_column(
        SmallInteger,
        nullable=True,
        comment="HTTP-статус ответа источника",
    )
    parse_ok: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="TRUE",
        comment="True — парсинг успешен; False — произошла ошибка",
    )
    error_message: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="Текст ошибки парсинга (если parse_ok = False)",
    )

    # Политика хранения (вычисляется в БД, только для чтения в ORM)
    retain_until: Mapped[Optional[datetime]] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=True,  # nullable=True в ORM, т.к. значение вычисляется в БД
        comment=(
            "Нижняя граница хранения: scraped_at + 90 дней. "
            "GENERATED ALWAYS — изменение запрещено. "
            "Удаление до этой даты блокируется триггером trg_raw_scrapes_retention."
        ),
    )

    # Связь с позициями скрейпа
    raw_services: Mapped[list["RawService"]] = relationship(
        "RawService",
        back_populates="scrape",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    # ------------------------------------------------------------------
    # Вспомогательные методы
    # ------------------------------------------------------------------

    @property
    def retention_deadline(self) -> datetime:
        """
        Возвращает дату, после которой данная запись может быть удалена.
        Соответствует retain_until в БД (scraped_at + 90 дней).
        Используется для проверки без обращения к БД.
        """
        return self.scraped_at.replace(tzinfo=timezone.utc) + timedelta(days=RAW_RETENTION_DAYS)

    @property
    def is_eligible_for_deletion(self) -> bool:
        """
        True, если срок хранения истёк и запись может быть безопасно удалена.
        Проверяйте это свойство перед ручным DELETE, чтобы не получить
        исключение от триггера trg_raw_scrapes_retention.
        """
        return datetime.now(tz=timezone.utc) >= self.retention_deadline

    @property
    def name(self) -> str:
        """Compatibility property for legacy code mapping RawClinic.name."""
        if "raw_services" in self.__dict__ and self.raw_services:
            return self.raw_services[0].clinic_name or self.parser_name
        return self.parser_name

    @property
    def address(self) -> Optional[str]:
        """Compatibility property for legacy code mapping RawClinic.address."""
        if "raw_services" in self.__dict__ and self.raw_services:
            return self.raw_services[0].clinic_address
        return None

    @property
    def phone(self) -> Optional[str]:
        """Compatibility property for legacy code mapping RawClinic.phone."""
        if "raw_services" in self.__dict__ and self.raw_services:
            return self.raw_services[0].clinic_phone
        return None

    @property
    def working_hours(self) -> Optional[str]:
        """Compatibility property for legacy code mapping RawClinic.working_hours."""
        if "raw_services" in self.__dict__ and self.raw_services:
            return self.raw_services[0].clinic_hours
        return None

    def __repr__(self) -> str:
        return (
            f"<RawScrape id={self.id} parser={self.parser_name!r} "
            f"url={self.source_url!r} scraped_at={self.scraped_at!r}>"
        )


class RawService(Base):
    """
    Отдельная позиция из сырого скрейпа (одна строка прайса).

    Хранится в схеме raw (таблица raw.raw_services).
    Связана с RawScrape через составной FK (scrape_id, scraped_at),
    что совместимо с range-партиционированием raw_scrapes.

    Данные хранятся «как есть» — без нормализации цен, категорий и т.п.
    После нормализации соответствующая запись появляется в public.services.

    Атрибуты:
        id                : UUID — первичный ключ.
        scrape_id         : UUID → raw.raw_scrapes.id.
        scraped_at        : Дублирует scraped_at родителя (для составного FK в партиции).
        clinic_name       : Название клиники как спарсено.
        clinic_address    : Адрес клиники как спарсено.
        clinic_phone      : Телефон(ы) клиники как спарсено.
        clinic_hours      : Режим работы как спарсено.
        service_raw_name  : Название услуги как спарсено.
        service_raw_price : Цена как спарсено (строка, напр. '15 000 тг').
        service_currency  : Валюта как спарсено.
        service_category  : Категория как спарсено (сырая строка).
        item_payload      : JSONB-объект одной позиции (для отладки).
        retain_until      : Вычисляется в БД: scraped_at + 90 дней (только для чтения).
    """

    __tablename__ = "raw_services"
    __table_args__ = (
        # Составной FK на секционированную таблицу (ключи партиции обязательны)
        ForeignKeyConstraint(
            ["scrape_id", "scraped_at"],
            ["raw.raw_scrapes.id", "raw.raw_scrapes.scraped_at"],
            ondelete="CASCADE",
            deferrable=True,
            initially="DEFERRED",
            name="fk_raw_services_scrape",
        ),
        Index("ix_raw_services_scrape_id", "scrape_id"),
        {"schema": "raw"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        comment="UUID — первичный ключ позиции",
    )

    # Составной FK (scrape_id + scraped_at) — требование партиционирования
    scrape_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        comment="Ссылка на родительский скрейп (raw.raw_scrapes.id)",
    )
    scraped_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now(),
        comment="Дублирует scraped_at родителя — необходимо для составного FK в партиции",
    )

    # Сырые данные клиники
    clinic_name: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True, comment="Название клиники как спарсено"
    )
    clinic_address: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True, comment="Адрес клиники как спарсено"
    )
    clinic_phone: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True, comment="Телефон(ы) клиники как спарсено"
    )
    clinic_hours: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True, comment="Режим работы клиники как спарсено"
    )

    # Сырые данные услуги
    service_raw_name: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True, comment="Название услуги как спарсено"
    )
    service_raw_price: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True, comment="Цена как спарсено (строка, напр. '15 000 тг')"
    )
    service_currency: Mapped[Optional[str]] = mapped_column(
        String(20), nullable=True, comment="Валюта как спарсена (сырая строка)"
    )
    service_category: Mapped[Optional[str]] = mapped_column(
        String(200), nullable=True, comment="Категория как спарсена (сырая строка)"
    )

    # Полный JSON-объект позиции (для отладки и повторной нормализации)
    item_payload: Mapped[Optional[Dict[str, Any]]] = mapped_column(
        JSONB, nullable=True, comment="Полный JSONB-объект одной позиции прайса"
    )

    # Политика хранения (только для чтения, вычисляется в БД)
    retain_until: Mapped[Optional[datetime]] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=True,
        comment=(
            "Нижняя граница хранения: scraped_at + 90 дней. "
            "GENERATED ALWAYS — изменение запрещено."
        ),
    )

    # Связь с родительским скрейпом
    scrape: Mapped["RawScrape"] = relationship(
        "RawScrape",
        back_populates="raw_services",
        foreign_keys="[RawService.scrape_id, RawService.scraped_at]",
    )

    @property
    def is_eligible_for_deletion(self) -> bool:
        """True, если срок хранения истёк."""
        deadline = self.scraped_at.replace(tzinfo=timezone.utc) + timedelta(days=RAW_RETENTION_DAYS)
        return datetime.now(tz=timezone.utc) >= deadline

    @hybrid_property
    def raw_clinic_id(self) -> uuid.UUID:
        """Compatibility hybrid property mapping raw_clinic_id to scrape_id."""
        return self.scrape_id

    @raw_clinic_id.setter
    def raw_clinic_id(self, value: uuid.UUID) -> None:
        self.scrape_id = value

    @hybrid_property
    def raw_name(self) -> Optional[str]:
        """Compatibility hybrid property mapping raw_name to service_raw_name."""
        return self.service_raw_name

    @raw_name.setter
    def raw_name(self, value: Optional[str]) -> None:
        self.service_raw_name = value

    @hybrid_property
    def raw_price(self) -> Optional[str]:
        """Compatibility hybrid property mapping raw_price to service_raw_price."""
        return self.service_raw_price

    @raw_price.setter
    def raw_price(self, value: Optional[str]) -> None:
        self.service_raw_price = value

    @hybrid_property
    def currency(self) -> Optional[str]:
        """Compatibility hybrid property mapping currency to service_currency."""
        return self.service_currency

    @currency.setter
    def currency(self, value: Optional[str]) -> None:
        self.service_currency = value

    @hybrid_property
    def category(self) -> Optional[str]:
        """Compatibility hybrid property mapping category to service_category."""
        return self.service_category

    @category.setter
    def category(self, value: Optional[str]) -> None:
        self.service_category = value

    @hybrid_property
    def currency_code(self) -> Optional[str]:
        return self.service_currency

    def __repr__(self) -> str:
        return (
            f"<RawService id={self.id} scrape_id={self.scrape_id} "
            f"service={self.service_raw_name!r} price={self.service_raw_price!r}>"
        )

# Backward-compatibility alias
RawClinic = RawScrape
