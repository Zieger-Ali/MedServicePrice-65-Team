"""
MedServicePrice.kz — Скрипт импорта эталонного справочника услуг
==============================================================
Файл: src/scripts/seed_catalog.py

Описание:
    Выполняет очистку данных из файла "Справочник услуг.xlsx" и асинхронную
    загрузку уникальных записей в таблицу public.service_catalog базы данных PostgreSQL.
    Реализует автоматический маппинг специальностей на ENUM-категории.
"""

import os
import sys
import uuid
import asyncio
import pandas as pd
from typing import List, Dict, Any
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

# Добавляем путь к корню проекта для корректного импорта модулей src
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

from src.config import settings
from src.db.models.normalized import ServiceCategory

# Путь к файлу справочника
EXCEL_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../Справочник услуг.xlsx"))


def map_specialty_to_category(specialty: Any, name: Any) -> str:
    """
    Распределяет медицинские услуги из Excel по 16 строгим ENUM-категориям ServiceCategory.
    Анализирует как колонку 'Специальность', так и ключевые слова в названии услуги.
    """
    s_clean = str(specialty).lower().strip() if pd.notna(specialty) else ""
    n_clean = str(name).lower().strip() if pd.notna(name) else ""

    # 1. Стоматология
    if "стоматолог" in s_clean or "стоматолог" in n_clean:
        return ServiceCategory.DENTISTRY.value

    # 2. Лабораторная диагностика (наиболее частое направление)
    lab_keywords = [
        "ифа", "биохимия", "коагулология", "пцр", "общая клиника", "серология", 
        "ихл", "генетика", "гематология", "гистология", "иммуно", "цитогенетика", 
        "риф", "бактериологи", "онкомаркер", "цитолог", "соскоб", "мазок"
    ]
    if any(k in s_clean for k in lab_keywords):
        return ServiceCategory.LABORATORY.value
    if any(k in n_clean for k in ["анализ крови", "анализ мочи", "исследование крови", "пцр", "определение уровня"]):
        return ServiceCategory.LABORATORY.value

    # 3. УЗИ
    if "узи" in s_clean or "узи" in n_clean or "ультразвук" in n_clean:
        return ServiceCategory.ULTRASOUND.value

    # 4. МРТ
    if "мрт" in s_clean or "мрт" in n_clean or "резонанс" in n_clean:
        return ServiceCategory.MRI.value

    # 5. КТ
    if "кт" in s_clean or "кт" in n_clean or "компьютерн" in n_clean:
        return ServiceCategory.CT.value

    # 6. Рентгенология
    if "рентген" in s_clean or "рентген" in n_clean:
        return ServiceCategory.RADIOLOGY.value

    # 7. Функциональная диагностика
    func_keywords = ["функциональная диагностика", "экг", "эхокг", "холтер", "эспирограф", "ээг"]
    if any(k in s_clean for k in func_keywords):
        return ServiceCategory.FUNCTIONAL.value
    if any(k in n_clean for k in ["экг", "эхокардио", "спирограф"]):
        return ServiceCategory.FUNCTIONAL.value

    # 8. Косметология
    if "косметолог" in s_clean or "косметолог" in n_clean:
        return ServiceCategory.COSMETOLOGY.value

    # 9. Вакцинация
    if "вакцин" in s_clean or "вакцин" in n_clean or "прививк" in n_clean:
        return ServiceCategory.VACCINATION.value

    # 10. Физиотерапия
    if "физиотерап" in s_clean or "массаж" in s_clean or "физиотерап" in n_clean or "массаж" in n_clean:
        return ServiceCategory.PHYSIOTHERAPY.value

    # 11. Гинекология
    if any(k in s_clean for k in ["гинеколог", "акушер"]):
        if any(k in n_clean for k in ["прием", "консультация", "осмотр"]):
            return ServiceCategory.DOCTOR_VISIT.value
        return ServiceCategory.GYNECOLOGY.value

    # 12. Урология
    if any(k in s_clean for k in ["уролог", "андролог"]):
        if any(k in n_clean for k in ["прием", "консультация", "осмотр"]):
            return ServiceCategory.DOCTOR_VISIT.value
        return ServiceCategory.UROLOGY.value

    # 13. Офтальмология
    if any(k in s_clean for k in ["окулист", "офтальмолог"]):
        if any(k in n_clean for k in ["прием", "консультация", "осмотр"]):
            return ServiceCategory.DOCTOR_VISIT.value
        return ServiceCategory.OPHTHALMOLOGY.value

    # 14. Хирургия
    if any(k in s_clean for k in ["хирург", "ангиохирург"]):
        if any(k in n_clean for k in ["прием", "консультация", "осмотр"]):
            return ServiceCategory.DOCTOR_VISIT.value
        return ServiceCategory.SURGERY.value

    # 15. Общие приемы врачей узких специальностей
    doctor_specialties = [
        "врач", "кардиолог", "невропатолог", "невролог", "педиатр", "терапевт", 
        "эндокринолог", "маммолог", "гепатолог", "аллерголог", "пульмонолог", 
        "гастроэнтеролог", "дерматолог", "инфекционист", "онколог", "ортопед", 
        "оториноларинголог", "психиатр", "психотерапевт", "ревматолог", "проктолог"
    ]
    if any(k in s_clean for k in doctor_specialties):
        return ServiceCategory.DOCTOR_VISIT.value
    if any(k in n_clean for k in ["прием", "консультация", "осмотр"]):
        return ServiceCategory.DOCTOR_VISIT.value

    # 16. Другое (Всё остальное)
    return ServiceCategory.OTHER.value


async def seed_catalog():
    print(f"1. Чтение файла Excel: {EXCEL_PATH}")
    if not os.path.exists(EXCEL_PATH):
        print(f"Ошибка: Файл не найден по пути {EXCEL_PATH}")
        return

    # Загружаем Excel с помощью pandas
    df = pd.read_excel(EXCEL_PATH)
    print(f"Исходных строк в файле: {len(df)}")

    # Очистка данных
    print("2. Очистка данных от дубликатов и пустых строк...")
    # Удаляем строки без названия услуги (Name_ru)
    df = df.dropna(subset=["Name_ru"])
    
    # Очищаем лишние пробелы по краям
    df["Name_ru"] = df["Name_ru"].astype(str).str.strip()
    df = df[df["Name_ru"] != ""]

    # Удаляем дубликаты по названию Name_ru
    df = df.drop_duplicates(subset=["Name_ru"])
    print(f"Строк после удаления пустых и дубликатов: {len(df)}")

    # Умный маппинг категорий
    print("3. Выполнение категоризации услуг...")
    df["Mapped_Category"] = df.apply(
        lambda row: map_specialty_to_category(row["Специальность"], row["Name_ru"]),
        axis=1
    )

    # Подготовка записей к импорту (UUID в строковом представлении для кросс-БД совместимости)
    records_to_insert = []
    for _, row in df.iterrows():
        records_to_insert.append({
            "id": str(uuid.uuid4()),
            "name": row["Name_ru"],
            "category": row["Mapped_Category"]
        })

    # Подключение к БД
    db_url = settings.DATABASE_URL
    print(f"4. Подключение к базе данных по адресу: {db_url}")
    engine = create_async_engine(db_url)

    # Запись в БД пакетами (батчами) по 500 записей
    batch_size = 500
    inserted_count = 0
    print(f"5. Начало загрузки пакетами по {batch_size} записей...")

    query = text("""
        INSERT INTO service_catalog (id, name, category)
        VALUES (:id, :name, :category)
        ON CONFLICT (name) DO NOTHING;
    """)

    async with engine.begin() as conn:
        for i in range(0, len(records_to_insert), batch_size):
            batch = records_to_insert[i:i + batch_size]
            result = await conn.execute(query, batch)
            inserted_count += len(batch)
            print(f"Загружено записей: {inserted_count} из {len(records_to_insert)}")

    print(f"\n[УСПЕХ] Загрузка эталонного каталога завершена. Обработано {len(records_to_insert)} записей.")
    await engine.dispose()


if __name__ == "__main__":
    if sys.platform.startswith("win"):
        # Настройка вывода кодировки в консоли Windows
        import io
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8")

    asyncio.run(seed_catalog())
