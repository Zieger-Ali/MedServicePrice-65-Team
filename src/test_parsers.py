"""
MedServicePrice.kz — test_parsers.py
=======================================
Интеграционный тест и точка запуска парсеров.

Запуск:
    $env:PYTHONPATH="." ; python src/test_parsers.py

Что делает:
  1. Запускает KDLParser, InvivoParser, EmirmedParser, SunkarParser для городов Almaty, Astana, Shymkent.
  2. Сохраняет данные в PostgreSQL (raw-слой).
  3. Запускает нормализацию через MedicalNormalizationService.
  4. Выводит статистику по каждому парсеру.
"""

import asyncio
import sys
import os
from datetime import datetime, timezone

# Устанавливаем UTF-8 вывод для Windows
if sys.platform.startswith("win"):
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8")

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy import select, text
from src.db.base import Base
from src.config import settings


async def run_parsers_and_normalize() -> None:
    """
    Основной цикл:
      1. Подключение к БД.
      2. Последовательный запуск всех активных парсеров для 3-х городов.
      3. Нормализация собранных услуг через MedicalNormalizationService.
    """
    print("=" * 60)
    print("  MedServicePrice.kz — Запуск парсеров")
    print("=" * 60)

    # Импортируем парсеры
    from src.parsers.kdl import KdlParser
    from src.parsers.invivo import InvivoParser
    from src.parsers.emirmed import EmirmedParser
    from src.parsers.sunkar import SunkarParser
    from src.parsers.specific_parsers import DiveraParser, KuanishParser
    from src.parsers.olymp import OlympParser

    # Настраиваем запуск для пяти ключевых городов Казахстана
    cities = ["Almaty", "Astana", "Shymkent", "Karaganda", "Aktobe"]
    
    # Конфигурация: (КлассПарсера, [разрешенные города], НазваниеДляЛога)
    parser_configs = [
        (KdlParser, ["Almaty"], "KDL.kz"),
        (InvivoParser, ["Aktobe", "Astana"], "Invivo.kz"),
        (EmirmedParser, ["Almaty"], "Emirmed.kz"),
        (SunkarParser, ["Almaty", "Shymkent"], "Sunkar.kz"),
        (DiveraParser, ["Karaganda", "Astana"], "Divera"),
        (KuanishParser, ["Aktobe"], "Kuanish"),
        (OlympParser, ["Karaganda", "Shymkent"], "Olymp.kz"),
    ]

    active_parsers = []
    for parser_cls, allowed_cities, name in parser_configs:
        for city in cities:
            if city in allowed_cities:
                active_parsers.append(parser_cls(city=city))

    print(f"\nАктивных парсеров: {len(active_parsers)} (строго по разрешенным городам)")
    for parser_cls, allowed_cities, name in parser_configs:
        print(f"  • {name}: разрешен в городах {', '.join(allowed_cities)}")
    print()

    # Подключение к базе данных
    db_url = settings.DATABASE_URL
    print(f"📦 Подключение к БД: {db_url.split('@')[-1] if '@' in db_url else db_url}\n")

    engine = create_async_engine(db_url, echo=False)
    AsyncSessionFactory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    # Создаём схему raw и таблицы если ещё не существуют
    async with engine.begin() as conn:
        try:
            await conn.execute(text("CREATE SCHEMA IF NOT EXISTS raw;"))
        except Exception:
            pass
        await conn.run_sync(Base.metadata.create_all)

    # Импорт нормализации
    try:
        from src.services.normalization import MedicalNormalizationService
        normalizer = MedicalNormalizationService()
        has_normalizer = True
    except Exception as norm_err:
        print(f"⚠️  Нормализатор недоступен: {norm_err}")
        has_normalizer = False
        normalizer = None

    total_services = 0
    total_normalized = 0

    # Запуск каждого парсера
    for parser in active_parsers:
        print(f"🔍 Парсинг: {parser.name} для города {parser.city} ...")
        try:
            clinic_info, services = await parser.parse()
            count = len(services)
            total_services += count

            print(f"   ✅ Собрано услуг: {count}")
            if services:
                # Показываем первые 3 примера
                for svc in services[:3]:
                    price_str = f"{svc.raw_price} KZT" if svc.raw_price else "цена не указана"
                    print(f"      • {svc.raw_name[:55]}... — {price_str}")

            # Локальная оценка нормализации (без записи в БД)
            if has_normalizer and services:
                normalized_count = 0
                for svc in services:
                    try:
                        result = normalizer.normalize_one(svc.raw_name)
                        if result:
                            normalized_count += 1
                    except Exception:
                        pass
                pct = round(normalized_count / count * 100) if count > 0 else 0
                print(f"   🧠 Предварительно сопоставлено: {normalized_count}/{count} ({pct}%)")

            # Сохранение в raw-слой
            async with AsyncSessionFactory() as session:
                try:
                    payload = parser.build_raw_payload(
                        api_data={
                            "clinic": clinic_info.model_dump(mode="json"),
                            "services": [s.model_dump(mode="json") for s in services],
                        },
                        meta={
                            "parser": parser.name,
                            "city": parser.city,
                            "services_count": count,
                            "parsed_at": datetime.now(timezone.utc).isoformat(),
                        },
                    )
                    items = [
                        {
                            "clinic_name": clinic_info.name,
                            "clinic_address": clinic_info.address,
                            "clinic_phone": clinic_info.phone,
                            "clinic_hours": clinic_info.working_hours,
                            "service_raw_name": svc.raw_name,
                            "service_raw_price": svc.raw_price,
                            "service_currency": svc.currency,
                            "service_category": svc.category,
                            "item_payload": svc.raw_payload,
                        }
                        for svc in services
                    ]
                    await parser.save_to_raw(
                        session,
                        raw_payload=payload,
                        source_url=parser.source_url,
                        parse_ok=True,
                        items=items,
                    )
                    print(f"   💾 Сохранено в raw.raw_scrapes")
                except Exception as save_err:
                    print(f"   ⚠️  Ошибка сохранения: {save_err}")

        except Exception as exc:
            print(f"   ❌ Ошибка парсера {parser.name}: {exc}")
        print()

    # Запуск ETL-пайплайна для переноса и нормализации данных в public схему
    actual_normalized = 0
    async with AsyncSessionFactory() as session:
        print("⚙️ Запуск ETL-пайплайна нормализации (raw -> public)...")
        try:
            from src.services.normalization import MedicalNormalizationService
            svc = MedicalNormalizationService(threshold=80.0)
            stats = await svc.run_pipeline(session)
            actual_normalized = stats.get("services_auto_matched", 0)
            print(f"📊 Статистика нормализации: {stats}")
        except Exception as pipe_err:
            print(f"⚠️ Ошибка ETL-пайплайна: {pipe_err}")

    await engine.dispose()

    print("=" * 60)
    print(f"  ИТОГО: собрано {total_services} услуг")
    if has_normalizer:
        print(f"  Нормализовано (сопоставлено в БД): {actual_normalized} из {total_services}")
    print("  ✅ Парсинг завершён!")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(run_parsers_and_normalize())
