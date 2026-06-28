"""
MedServicePrice.kz — Сервис нормализации медицинских услуг
=============================================================
Файл: src/services/normalization.py

Описание:
    Реализует раздел 3.2 ТЗ: «Нормализация и справочник услуг».

    MedicalNormalizationService — главный класс сервиса. Выполняет:
      1. Хранит встроенный расширенный справочник:
           - 50+ нормализованных позиций (анализы, УЗИ, приёмы врачей)
           - Словарь синонимов и аббревиатур (ОАК → «Общий анализ крови», …)
           - Словарь слов-стопов и лексических замен для очистки
      2. Трёхэтапный пайплайн нормализации:
           Этап 1: Очистка текста (lower, стопы, аббревиатуры, пунктуация)
           Этап 2: Точное/синонимическое совпадение (O(1), словарь)
           Этап 3: Нечёткий поиск через RapidFuzz (token_sort + partial)
                   + опциональное косинусное сходство (TF-IDF или SentenceTransformers)
      3. Оценка уверенности (Confidence Score 0–100):
           ≥ 80  → автоматическое сопоставление (service_name_norm заполняется)
           < 80  → запись в очередь ручной разметки (needs_manual_review=True)
      4. Async-интеграция с SQLAlchemy 2.0:
           - run_pipeline()    : полный ETL raw → public.services
           - normalize_one()   : нормализация одной записи без I/O
           - classify_batch()  : пакетная нормализация списка строк

Совместимость:
    Сохраняет полный backward-compat API с src/db/normalization.py:
    функции clean_text(), find_best_catalog_match(), run_normalization_pipeline()
    остаются работоспособными через алиасы.

Зависимости (все присутствуют в среде):
    rapidfuzz >= 3.0   — нечёткий поиск (fuzz.token_sort_ratio, cdist)
    sqlalchemy >= 2.0  — async ORM
    pydantic >= 2.0    — валидация (через существующие схемы)

Опциональные зависимости (graceful degradation если не установлены):
    scikit-learn       — TF-IDF косинусное сходство (Stage 3B)
    sentence-transformers + torch — семантические эмбеддинги (Stage 3C)
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Sequence, Tuple

from rapidfuzz import fuzz, process as fuzz_process, utils as fuzz_utils
from sqlalchemy import select, update, and_
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models.normalized import Clinic, Service, ServiceCatalog, ServiceCategory
from src.db.models.raw import RawScrape, RawService
from src.db.crud import normalize_and_upsert_clinic, parse_raw_price
from src.db.models.raw import RawClinic  # backward-compat

logger = logging.getLogger("normalization")

# =============================================================================
# КОНСТАНТЫ
# =============================================================================

# Порог уверенности по умолчанию (%)
DEFAULT_CONFIDENCE_THRESHOLD: float = 80.0

# Весовые коэффициенты при комбинировании скоров
_WEIGHT_TOKEN_SORT: float = 0.45
_WEIGHT_PARTIAL:    float = 0.30
_WEIGHT_TOKEN_SET:  float = 0.25


# =============================================================================
# ВСТРОЕННЫЙ РАСШИРЕННЫЙ СПРАВОЧНИК МЕДИЦИНСКИХ УСЛУГ
# =============================================================================
# Структура: (нормализованное_название, категория, список_синонимов)
# Категории строго из ServiceCategory enum (ТЗ 2.2)

_BUILTIN_CATALOG: List[Tuple[str, str, List[str]]] = [
    # ─────────────────────────────────────────────────────────────────
    # ЛАБОРАТОРНАЯ ДИАГНОСТИКА (25 позиций)
    # ─────────────────────────────────────────────────────────────────
    (
        "Общий анализ крови (ОАК) с лейкоцитарной формулой",
        ServiceCategory.LABORATORY,
        ["оак", "клинический анализ крови", "как", "общий анализ крови", "CBC",
         "cbc", "клинический ак", "анализ крови общий", "гемограмма",
         "развёрнутый анализ крови", "развернутый анализ крови",
         "анализ крови клинический", "complete blood count"],
    ),
    (
        "Общий анализ мочи (ОАМ) с микроскопией осадка",
        ServiceCategory.LABORATORY,
        ["оам", "анализ мочи общий", "моча общий", "общий анализ мочи",
         "клинический анализ мочи", "urinalysis", "ua", "ОАМ"],
    ),
    (
        "Биохимический анализ крови (базовый профиль)",
        ServiceCategory.LABORATORY,
        ["биохимия крови", "биохимический анализ", "биохимия", "бх крови",
         "biochemistry", "basic metabolic panel", "bmp", "базовая биохимия",
         "биохим анализ крови"],
    ),
    (
        "Анализ крови на глюкозу",
        ServiceCategory.LABORATORY,
        ["глюкоза крови", "сахар крови", "глюкоза", "blood glucose",
         "glucose test", "fasting glucose", "натощак глюкоза",
         "сахар в крови", "определение глюкозы"],
    ),
    (
        "Гликированный гемоглобин (HbA1c)",
        ServiceCategory.LABORATORY,
        ["hba1c", "гликогемоглобин", "гликированный гемоглобин", "HbA1c",
         "a1c", "гликозилированный гемоглобин", "hemoglobin a1c",
         "гликированный hb"],
    ),
    (
        "Липидный профиль (холестерин, ЛПВП, ЛПНП, триглицериды)",
        ServiceCategory.LABORATORY,
        ["липидный профиль", "холестерин", "липиды крови", "lipid panel",
         "triglycerides", "cold panel", "лпвп лпнп", "hdl ldl",
         "cholesterol total", "lipid profile", "профиль липидов"],
    ),
    (
        "Коагулограмма (свертываемость крови, протромбин, МНО)",
        ServiceCategory.LABORATORY,
        ["коагулограмма", "свёртываемость крови", "свертываемость крови",
         "протромбин", "мно", "птв", "inr", "coagulation", "ачтв",
         "фибриноген", "гемостаз", "коагуляция", "coagulogram"],
    ),
    (
        "ТТГ (Тиреотропный гормон)",
        ServiceCategory.LABORATORY,
        ["ттг", "TSH", "тиреотропный гормон", "тиреотропин",
         "thyroid stimulating hormone", "ttg", "гормон щитовидной железы ттг"],
    ),
    (
        "Свободный Т4 (Тироксин свободный)",
        ServiceCategory.LABORATORY,
        ["свободный т4", "т4 свободный", "тироксин свободный", "free T4",
         "ft4", "fT4", "тироксин", "t4"],
    ),
    (
        "Свободный Т3 (Трийодтиронин свободный)",
        ServiceCategory.LABORATORY,
        ["свободный т3", "т3 свободный", "трийодтиронин свободный", "free T3",
         "ft3", "fT3", "трийодтиронин", "t3"],
    ),
    (
        "ПЦР тест на COVID-19 (количественный)",
        ServiceCategory.LABORATORY,
        ["пцр ковид", "пцр covid", "covid-19 пцр", "pcr covid",
         "коронавирус пцр", "COVID ПЦР", "тест на ковид пцр",
         "пцр коронавирус", "SARS-CoV-2 PCR", "анализ на covid"],
    ),
    (
        "Исследование уровня витамина D (25-OH)",
        ServiceCategory.LABORATORY,
        ["витамин d", "витамин д", "25-oh витамин d", "25-hydroxyvitamin D",
         "25(OH)D", "холекальциферол", "vitamin d test", "вит д",
         "25 он витамин д"],
    ),
    (
        "Анализ на ВИЧ (антитела к ВИЧ 1/2 + антиген p24)",
        ServiceCategory.LABORATORY,
        ["вич", "ВИЧ", "hiv", "HIV", "антитела к вич", "анализ на вич",
         "hiv test", "спид анализ", "иммунодефицит анализ", "вич p24"],
    ),
    (
        "Анализ на сифилис (микрореакция преципитации / RPR)",
        ServiceCategory.LABORATORY,
        ["сифилис", "RPR", "rpr", "микрореакция преципитации", "реакция вассермана",
         "RW", "rw", "анализ на сифилис", "treponema pallidum", "ИФА сифилис"],
    ),
    (
        "Гепатит B (HBsAg / качественный тест)",
        ServiceCategory.LABORATORY,
        ["гепатит б", "гепатит b", "hbsag", "HBsAg", "hepatitis b",
         "поверхностный антиген гепатита б", "anti-hbs", "гепатит в"],
    ),
    (
        "Гепатит C (Anti-HCV / суммарные антитела)",
        ServiceCategory.LABORATORY,
        ["гепатит с", "гепатит c", "anti-hcv", "Anti-HCV", "hepatitis c",
         "антитела к гепатиту с", "HCV", "hcv"],
    ),
    (
        "Онкомаркер ПСА общий (для мужчин)",
        ServiceCategory.LABORATORY,
        ["пса", "PSA", "пса общий", "простата специфический антиген",
         "prostate specific antigen", "пса тотальный", "онкомаркер простаты"],
    ),
    (
        "Онкомаркер СА-125 (для женщин)",
        ServiceCategory.LABORATORY,
        ["са 125", "CA-125", "ca125", "СА-125", "онкомаркер яичников",
         "cancer antigen 125", "маркер яичников"],
    ),
    (
        "Онкомаркер СА 15-3 (молочная железа)",
        ServiceCategory.LABORATORY,
        ["са 15-3", "CA 15-3", "ca15-3", "СА 15-3", "маркер молочной железы",
         "breast cancer marker", "онкомаркер груди"],
    ),
    (
        "Креатинин в сыворотке крови (почечная проба)",
        ServiceCategory.LABORATORY,
        ["креатинин", "creatinine", "почечная проба", "крeatinine serum",
         "srum creatinine", "creatin", "почки анализ"],
    ),
    (
        "Мочевина в сыворотке крови (почечная проба)",
        ServiceCategory.LABORATORY,
        ["мочевина", "urea", "BUN", "bun", "азот мочевины", "blood urea nitrogen",
         "мочевина крови"],
    ),
    (
        "Билирубин общий (печеночная проба)",
        ServiceCategory.LABORATORY,
        ["билирубин общий", "билирубин", "bilirubin", "total bilirubin",
         "печёночная проба", "печеночная проба", "желтуха маркер"],
    ),
    (
        "АЛТ (Аланинаминотрансфераза)",
        ServiceCategory.LABORATORY,
        ["алт", "АЛТ", "ALT", "аlt", "аланинаминотрансфераза",
         "аланин аминотрансфераза", "alanine aminotransferase",
         "sgpt", "SGPT", "фермент алт"],
    ),
    (
        "АСТ (Аспартатаминотрансфераза)",
        ServiceCategory.LABORATORY,
        ["аст", "АСТ", "AST", "аспартатаминотрансфераза",
         "аспартат аминотрансфераза", "aspartate aminotransferase",
         "sgot", "SGOT", "фермент аст"],
    ),
    (
        "Определение группы крови и резус-фактора",
        ServiceCategory.LABORATORY,
        ["группа крови", "резус фактор", "группа крови резус",
         "blood type", "blood group", "ABO", "rh factor",
         "резус конфликт", "abo rh"],
    ),
    (
        "С-реактивный белок (СРБ / hs-CRP)",
        ServiceCategory.LABORATORY,
        ["срб", "СРБ", "CRP", "crp", "с-реактивный белок",
         "hs-CRP", "high sensitivity CRP", "высокочувствительный СРБ",
         "воспалительный маркер"],
    ),
    # ─────────────────────────────────────────────────────────────────
    # УЗИ (15 позиций)
    # ─────────────────────────────────────────────────────────────────
    (
        "УЗИ органов брюшной полости (печень, желчный пузырь, поджелудочная, селезенка)",
        ServiceCategory.ULTRASOUND,
        ["узи брюшной полости", "узи животика", "узи живота", "узи бп",
         "abdominal ultrasound", "узи органов живота", "ультразвук брюшной полости",
         "узи печень желчный", "узи абдоминальное"],
    ),
    (
        "УЗИ почек и надпочечников",
        ServiceCategory.ULTRASOUND,
        ["узи почек", "узи почки", "ультразвук почек", "kidney ultrasound",
         "renal ultrasound", "узи надпочечников", "узи почки надпочечники"],
    ),
    (
        "УЗИ щитовидной железы",
        ServiceCategory.ULTRASOUND,
        ["узи щитовидки", "узи щитовидной железы", "ультразвук щитовидки",
         "thyroid ultrasound", "узи щитовидной", "узи шеи щитовидка",
         "узи тиреоид"],
    ),
    (
        "УЗИ молочных желез",
        ServiceCategory.ULTRASOUND,
        ["узи молочных желез", "узи груди", "узи молочная железа",
         "breast ultrasound", "маммография узи", "узи мж"],
    ),
    (
        "УЗИ органов малого таза (гинекологическое трансвагинальное / трансабдоминальное)",
        ServiceCategory.ULTRASOUND,
        ["узи малого таза", "узи гинекологическое", "узи матки", "узи яичников",
         "гинеко узи", "трансвагинальное узи", "ТВ узи", "pelvic ultrasound",
         "узи омт", "узи матка яичники"],
    ),
    (
        "УЗИ предстательной железы (простаты / ТРУЗИ)",
        ServiceCategory.ULTRASOUND,
        ["трузи", "узи простаты", "узи предстательной железы",
         "transrectal ultrasound", "проstate ultrasound", "ТРУЗИ",
         "узи простата", "ультразвук простаты"],
    ),
    (
        "УЗИ мочевого пузыря с определением остаточной мочи",
        ServiceCategory.ULTRASOUND,
        ["узи мочевого пузыря", "узи мп", "bladder ultrasound",
         "ультразвук мочевого пузыря", "узи мочевик"],
    ),
    (
        "УЗИ сердца (Эхокардиография / ЭхоКГ)",
        ServiceCategory.ULTRASOUND,
        ["эхокг", "эхокардиография", "узи сердца", "эхокардиограмма",
         "echocardiography", "echo", "cardiac ultrasound", "ЭхоКГ",
         "сердечное узи", "кардио узи"],
    ),
    (
        "УЗИ сосудов шеи (УЗДГ брахиоцефальных артерий / БЦА)",
        ServiceCategory.ULTRASOUND,
        ["уздг бца", "узи сосудов шеи", "узи брахиоцефальных артерий",
         "carotid ultrasound", "bca", "дуплексное сканирование шеи",
         "УЗДГ бца", "узи шейных сосудов"],
    ),
    (
        "УЗИ вен нижних конечностей (дуплексное сканирование)",
        ServiceCategory.ULTRASOUND,
        ["узи вен ног", "дуплексное сканирование вен", "узи вен нижних конечностей",
         "venous ultrasound", "дуплекс вен", "УЗДГ вен ног", "флебология узи"],
    ),
    (
        "УЗИ суставов (коленные / тазобедренные / плечевые)",
        ServiceCategory.ULTRASOUND,
        ["узи суставов", "узи колена", "узи тазобедренного сустава",
         "узи плечевого сустава", "joint ultrasound", "узи коленного сустава",
         "ультразвук суставов"],
    ),
    (
        "УЗИ лимфатических узлов (одна анатомическая зона)",
        ServiceCategory.ULTRASOUND,
        ["узи лимфоузлов", "узи лимфатических узлов", "lymph node ultrasound",
         "ультразвук лимфоузлов"],
    ),
    (
        "УЗИ мягких тканей",
        ServiceCategory.ULTRASOUND,
        ["узи мягких тканей", "soft tissue ultrasound", "ультразвук мягких тканей"],
    ),
    (
        "УЗИ плода при беременности (первый триместр скрининг)",
        ServiceCategory.ULTRASOUND,
        ["узи беременность", "узи плода", "акушерское узи", "скрининг беременность",
         "obstetric ultrasound", "узи 1 триместр", "узи при беременности",
         "пренатальный скрининг узи"],
    ),
    (
        "УЗИ слюнных желез",
        ServiceCategory.ULTRASOUND,
        ["узи слюнных желез", "salivary gland ultrasound", "ультразвук слюнных желез"],
    ),
    # ─────────────────────────────────────────────────────────────────
    # ПРИЁМЫ ВРАЧЕЙ (15 позиций)
    # ─────────────────────────────────────────────────────────────────
    (
        "Прием терапевта (первичная консультация)",
        ServiceCategory.DOCTOR_VISIT,
        ["терапевт", "консультация терапевта", "прием терапевта",
         "первичный прием терапевта", "врач терапевт", "общий врач",
         "general practitioner", "GP", "internist"],
    ),
    (
        "Прием педиатра (первичная консультация)",
        ServiceCategory.DOCTOR_VISIT,
        ["педиатр", "консультация педиатра", "детский врач",
         "детская консультация", "прием педиатра", "pediatrician",
         "pediatrics"],
    ),
    (
        "Прием кардиолога (первичная консультация)",
        ServiceCategory.DOCTOR_VISIT,
        ["кардиолог", "консультация кардиолога", "прием кардиолога",
         "сердечный врач", "cardiologist", "cardiology",
         "консультация врача кардиолога"],
    ),
    (
        "Прием невролога (первичная консультация)",
        ServiceCategory.DOCTOR_VISIT,
        ["невролог", "невропатолог", "консультация невролога", "прием невролога",
         "neurologist", "neurology", "консультация невропатолога",
         "первичная консультация невролога", "врач-невролог"],
    ),
    (
        "Прием гинеколога (первичная консультация)",
        ServiceCategory.DOCTOR_VISIT,
        ["гинеколог", "консультация гинеколога", "прием гинеколога",
         "женский врач", "gynecologist", "gynecology", "акушер-гинеколог"],
    ),
    (
        "Прием уролога (первичная консультация)",
        ServiceCategory.DOCTOR_VISIT,
        ["уролог", "консультация уролога", "прием уролога",
         "urologist", "urology", "консультация врача уролога"],
    ),
    (
        "Прием эндокринолога (первичная консультация)",
        ServiceCategory.DOCTOR_VISIT,
        ["эндокринолог", "консультация эндокринолога", "прием эндокринолога",
         "endocrinologist", "endocrinology", "врач эндокринолог"],
    ),
    (
        "Прием офтальмолога (первичная консультация)",
        ServiceCategory.DOCTOR_VISIT,
        ["офтальмолог", "окулист", "консультация офтальмолога",
         "прием офтальмолога", "глазной врач", "ophthalmologist",
         "optometrist", "eye doctor"],
    ),
    (
        "Прием отоларинголога / ЛОР-врача (первичная консультация)",
        ServiceCategory.DOCTOR_VISIT,
        ["лор", "ЛОР", "отоларинголог", "консультация лор", "прием лора",
         "ухо горло нос", "otolaryngologist", "ENT", "ent", "ent specialist",
         "врач лор", "первичная консультация лор"],
    ),
    (
        "Прием дерматолога (первичная консультация)",
        ServiceCategory.DOCTOR_VISIT,
        ["дерматолог", "консультация дерматолога", "прием дерматолога",
         "кожный врач", "dermatologist", "dermatology"],
    ),
    (
        "Прием ортопеда-травматолога (первичная консультация)",
        ServiceCategory.DOCTOR_VISIT,
        ["ортопед", "травматолог", "ортопед-травматолог", "костный врач",
         "orthopedist", "traumatologist", "orthopedic surgeon",
         "консультация ортопеда"],
    ),
    (
        "Прием психиатра (первичная консультация)",
        ServiceCategory.DOCTOR_VISIT,
        ["психиатр", "консультация психиатра", "прием психиатра",
         "psychiatrist", "psychiatry", "психическое здоровье врач"],
    ),
    (
        "Прием онколога (первичная консультация)",
        ServiceCategory.DOCTOR_VISIT,
        ["онколог", "консультация онколога", "прием онколога",
         "oncologist", "oncology", "врач онколог"],
    ),
    (
        "Прием хирурга (первичная консультация)",
        ServiceCategory.DOCTOR_VISIT,
        ["хирург", "консультация хирурга", "прием хирурга",
         "surgeon", "surgery", "врач хирург"],
    ),
    (
        "Прием аллерголога (первичная консультация)",
        ServiceCategory.DOCTOR_VISIT,
        ["аллерголог", "консультация аллерголога", "прием аллерголога",
         "allergist", "allergy specialist", "врач аллерголог"],
    ),
]

# =============================================================================
# РАСШИРЕННЫЙ СЛОВАРЬ АББРЕВИАТУР И СИНОНИМОВ (для Этапа 1 очистки)
# =============================================================================
_ABBREVIATION_MAP: Dict[str, str] = {
    # Анализы
    r"\bоак\b":  "общий анализ крови",
    r"\bоам\b":  "общий анализ мочи",
    r"\bбх\b":   "биохимия",
    r"\bcbc\b":  "общий анализ крови",
    r"\bua\b":   "анализ мочи",
    r"\btsh\b":  "тиреотропный гормон",
    r"\bттг\b":  "тиреотропный гормон",
    r"\bft4\b":  "свободный т4",
    r"\bft3\b":  "свободный т3",
    r"\balt\b":  "аланинаминотрансфераза",
    r"\bast\b":  "аспартатаминотрансфераза",
    r"\bалт\b":  "аланинаминотрансфераза",
    r"\bаст\b":  "аспартатаминотрансфераза",
    r"\bcrp\b":  "с-реактивный белок",
    r"\bсрб\b":  "с-реактивный белок",
    r"\bpsa\b":  "простата специфический антиген",
    r"\bпса\b":  "простата специфический антиген",
    r"\bhba1c\b": "гликированный гемоглобин",
    r"\ba1c\b":  "гликированный гемоглобин",
    r"\binr\b":  "международное нормализованное отношение",
    r"\bмно\b":  "международное нормализованное отношение",
    r"\bвич\b":  "вирус иммунодефицита человека",
    r"\bhiv\b":  "вирус иммунодефицита человека",
    r"\brpr\b":  "микрореакция преципитации сифилис",
    r"\brw\b":   "реакция вассермана сифилис",
    # УЗИ
    r"\bузи\b":  "ультразвуковое исследование",
    r"\bуздг\b": "ультразвуковая допплерография",
    r"\bэхокг\b": "эхокардиография ультразвуковое исследование сердца",
    r"\bтрузи\b": "трансректальное ультразвуковое исследование простаты",
    # Приёмы
    r"\bлор\b":  "отоларинголог",
    r"\bент\b":  "отоларинголог",
    r"\bgp\b":   "терапевт",
    r"\bент\b":  "лор",
}

# Стоп-слова, которые не несут смысловой нагрузки при матчинге
_STOP_WORDS: frozenset = frozenset({
    "анализ", "исследование", "тест", "определение", "изучение",
    "диагностика", "проба", "обследование", "измерение", "контроль",
    "first", "primary", "первичный", "первичная", "первичное",
    "консультация", "прием", "осмотр", "посещение",
    "срочный", "экспресс", "стандартный", "базовый", "комплексный",
    "качественный", "количественный", "суммарный",
    "кровь", "сыворотка", "плазма",  # только при нечётком поиске
})


# =============================================================================
# ДАТАКЛАСС РЕЗУЛЬТАТА НОРМАЛИЗАЦИИ
# =============================================================================

@dataclass
class NormalizationResult:
    """
    Результат нормализации одной записи услуги.

    Атрибуты:
        raw_name         : Исходное сырое название.
        cleaned_name     : Название после Этапа 1 (очистка текста).
        norm_name        : Нормализованное название из справочника (None если < порога).
        category         : Нормализованная категория (из ServiceCategory enum).
        catalog_item     : Объект ServiceCatalog если нашли в БД, иначе None.
        confidence       : Оценка уверенности 0.0–100.0.
        match_stage      : Этап, на котором найдено совпадение:
                           'exact'   — точное/синонимическое (Этап 2)
                           'fuzzy'   — нечёткий поиск RapidFuzz (Этап 3A)
                           'tfidf'   — косинусное сходство TF-IDF (Этап 3B)
                           'semantic'— семантические эмбеддинги (Этап 3C)
                           'none'    — совпадение не найдено
        needs_review     : True если confidence < threshold (очередь ручной разметки).
        duration_days    : Срок готовности если удалось извлечь.
    """
    raw_name: str
    cleaned_name: str
    norm_name: Optional[str] = None
    category: Optional[str] = None
    catalog_item: Optional[ServiceCatalog] = None
    confidence: float = 0.0
    match_stage: str = "none"
    needs_review: bool = True
    duration_days: Optional[int] = None
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_log_str(self) -> str:
        status = "✓ MATCHED" if not self.needs_review else "✗ REVIEW"
        return (
            f"{status} [{self.match_stage:8s}] {self.confidence:5.1f}% "
            f"| {self.raw_name!r:40s} → {self.norm_name or '—'!r}"
        )


# =============================================================================
# ГЛАВНЫЙ КЛАСС СЕРВИСА НОРМАЛИЗАЦИИ
# =============================================================================

class MedicalNormalizationService:
    """
    Сервис нормализации медицинских услуг MedServicePrice.kz.

    Реализует раздел 3.2 ТЗ: трёхэтапный пайплайн нормализации
    с оценкой уверенности и очередью ручной разметки.

    Архитектура:
    ┌───────────────────────────────────────────────────────┐
    │  raw_name (строка из парсера)                        │
    │       ↓                                              │
    │  Этап 1: Очистка текста                              │
    │    lower + аббревиатуры + стоп-слова + пунктуация   │
    │       ↓                                              │
    │  Этап 2: Точное / синонимическое совпадение          │
    │    O(1) lookup по словарю синонимов                  │
    │    confidence = 100.0 (точное) / 95.0 (синоним)     │
    │       ↓ (если не нашли)                              │
    │  Этап 3A: RapidFuzz нечёткий поиск                  │
    │    token_sort_ratio × 0.45                           │
    │  + partial_ratio × 0.30                              │
    │  + token_set_ratio × 0.25                            │
    │    cdist() по всему каталогу одновременно            │
    │       ↓ (если confidence < 80)                       │
    │  Этап 3B: TF-IDF + косинусное сходство (sklearn)    │
    │    (опционально, если sklearn установлен)            │
    │       ↓ (если confidence < 80)                       │
    │  Этап 3C: SentenceTransformers (опционально)        │
    │       ↓                                              │
    │  confidence ≥ 80  → norm_name + category             │
    │  confidence < 80  → needs_review = True              │
    └───────────────────────────────────────────────────────┘

    Использование:
        svc = MedicalNormalizationService(threshold=80.0)
        await svc.load_catalog(session)   # Загрузить справочник из БД

        result = svc.normalize_one("ОАК")
        # → NormalizationResult(norm_name="Общий анализ крови (ОАК)...", confidence=100.0)

        stats = await svc.run_pipeline(session)
        # → PipelineStats(clinics_processed=3, services_matched=245, ...)
    """

    def __init__(
        self,
        threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
        use_tfidf: bool = True,
        use_semantic: bool = False,
        semantic_model_name: str = "paraphrase-multilingual-MiniLM-L12-v2",
    ) -> None:
        """
        Аргументы:
            threshold          : Порог уверенности (0–100). По умолчанию 80%.
            use_tfidf          : Включить TF-IDF косинусное сходство (Этап 3B).
            use_semantic       : Включить SentenceTransformers (Этап 3C, требует torch).
            semantic_model_name: Имя модели HuggingFace для семантических эмбеддингов.
        """
        self.threshold: float = threshold
        self.use_tfidf: bool = use_tfidf
        self.use_semantic: bool = use_semantic
        self._semantic_model_name: str = semantic_model_name

        # --- Справочник (загружается из встроенного каталога + опционально из БД) ---
        # Список нормализованных названий в том же порядке, что и _catalog_objects
        self._catalog_names: List[str] = []
        # Список объектов ServiceCatalog (None для встроенных записей без БД)
        self._catalog_objects: List[Optional[ServiceCatalog]] = []
        # Список категорий для каждой позиции
        self._catalog_categories: List[str] = []
        # Очищенные названия (для нечёткого поиска)
        self._catalog_names_clean: List[str] = []

        # --- Словарь синонимов → индекс в каталоге ---
        # ключ: очищенный синоним, значение: индекс в _catalog_names
        self._synonym_index: Dict[str, int] = {}

        # --- Опциональные ML-модели ---
        self._tfidf_vectorizer: Any = None  # sklearn TfidfVectorizer
        self._tfidf_matrix: Any = None      # sparse matrix для каталога
        self._semantic_model: Any = None    # SentenceTransformer
        self._semantic_embeddings: Any = None  # np.array для каталога

        # --- Состояние ---
        self._is_loaded: bool = False

        # Инициализируем встроенный каталог немедленно (без БД)
        self._load_builtin_catalog()

    # -------------------------------------------------------------------------
    # ИНИЦИАЛИЗАЦИЯ КАТАЛОГА
    # -------------------------------------------------------------------------

    def _load_builtin_catalog(self) -> None:
        """
        Загружает встроенный каталог из _BUILTIN_CATALOG.
        Строит индекс синонимов для O(1)-поиска на Этапе 2.
        """
        self._catalog_names.clear()
        self._catalog_objects.clear()
        self._catalog_categories.clear()
        self._catalog_names_clean.clear()
        self._synonym_index.clear()

        for idx, (norm_name, category, synonyms) in enumerate(_BUILTIN_CATALOG):
            # Сохраняем в основные списки
            cat_value = category.value if isinstance(category, ServiceCategory) else str(category)
            self._catalog_names.append(norm_name)
            self._catalog_categories.append(cat_value)
            self._catalog_objects.append(None)  # Нет объекта БД до load_catalog()
            self._catalog_names_clean.append(clean_text(norm_name))

            # Индексируем синонимы
            self._synonym_index[clean_text(norm_name)] = idx
            for syn in synonyms:
                cleaned_syn = clean_text(syn)
                if cleaned_syn:
                    self._synonym_index[cleaned_syn] = idx

        self._is_loaded = True
        logger.info(
            "Built-in catalog loaded: %d positions, %d synonym mappings.",
            len(self._catalog_names), len(self._synonym_index),
        )

    async def load_catalog(self, session: AsyncSession) -> int:
        """
        Обогащает каталог записями из БД (public.service_catalog).
        Для каждой записи БД сохраняем реальный ServiceCatalog-объект,
        чтобы можно было заполнить FK catalog_service_id в public.services.

        Возвращает:
            Количество записей из БД, добавленных/обновлённых в каталоге.
        """
        q = await session.execute(select(ServiceCatalog))
        db_items: List[ServiceCatalog] = list(q.scalars().all())

        updated = 0
        for db_item in db_items:
            # Ищем соответствие в встроенном каталоге по нормализованному имени
            cleaned_db = clean_text(db_item.name)
            if cleaned_db in self._synonym_index:
                idx = self._synonym_index[cleaned_db]
                self._catalog_objects[idx] = db_item  # Привязываем ORM-объект
                updated += 1
            else:
                # Новая позиция только из БД — добавляем
                cat_value = str(db_item.category) if db_item.category else "Другое"
                idx = len(self._catalog_names)
                self._catalog_names.append(db_item.name)
                self._catalog_categories.append(cat_value)
                self._catalog_objects.append(db_item)
                self._catalog_names_clean.append(cleaned_db)
                self._synonym_index[cleaned_db] = idx
                updated += 1

        logger.info(
            "DB catalog merged: %d db items → %d total catalog entries.",
            len(db_items), len(self._catalog_names),
        )

        # Перестраиваем ML-индексы после обновления каталога
        if self.use_tfidf:
            self._build_tfidf_index()
        if self.use_semantic:
            self._build_semantic_index()

        return updated

    def _build_tfidf_index(self) -> None:
        """Строит TF-IDF матрицу для всего каталога (Этап 3B)."""
        try:
            from sklearn.feature_extraction.text import TfidfVectorizer
            from sklearn.preprocessing import normalize as sk_normalize
            self._tfidf_vectorizer = TfidfVectorizer(
                analyzer="char_wb",   # символьные n-граммы — устойчивы к опечаткам
                ngram_range=(2, 4),
                max_features=20_000,
                sublinear_tf=True,
            )
            self._tfidf_matrix = self._tfidf_vectorizer.fit_transform(
                self._catalog_names_clean
            )
            logger.info("TF-IDF index built: %d documents.", len(self._catalog_names_clean))
        except ImportError:
            logger.debug("sklearn not installed — TF-IDF (Stage 3B) disabled.")
            self.use_tfidf = False
        except Exception as exc:
            logger.warning("TF-IDF index build failed: %s", exc)
            self.use_tfidf = False

    def _build_semantic_index(self) -> None:
        """Загружает SentenceTransformer и строит эмбеддинги для каталога (Этап 3C)."""
        try:
            from sentence_transformers import SentenceTransformer
            import numpy as np
            self._semantic_model = SentenceTransformer(self._semantic_model_name)
            self._semantic_embeddings = self._semantic_model.encode(
                self._catalog_names_clean,
                batch_size=64,
                show_progress_bar=False,
                normalize_embeddings=True,
            )
            logger.info(
                "Semantic index built: model=%s, embeddings=%s",
                self._semantic_model_name,
                getattr(self._semantic_embeddings, "shape", "?"),
            )
        except ImportError:
            logger.debug("sentence-transformers / torch not installed — Semantic (Stage 3C) disabled.")
            self.use_semantic = False
        except Exception as exc:
            logger.warning("Semantic index build failed: %s", exc)
            self.use_semantic = False

    # -------------------------------------------------------------------------
    # ПАЙПЛАЙН НОРМАЛИЗАЦИИ ОДНОЙ ЗАПИСИ
    # -------------------------------------------------------------------------

    def normalize_one(
        self,
        raw_name: str,
        *,
        raw_category: Optional[str] = None,
        duration_raw: Optional[str] = None,
    ) -> NormalizationResult:
        """
        Нормализует одно сырое название услуги через трёхэтапный пайплайн.

        Аргументы:
            raw_name      : Сырое название из парсера.
            raw_category  : Сырая категория (используется если совпадение не найдено).
            duration_raw  : Сырая строка срока готовности ('1-3 дня', '24 ч', …).

        Возвращает:
            NormalizationResult с заполненными полями.
        """
        if not raw_name or not raw_name.strip():
            return NormalizationResult(
                raw_name=raw_name or "",
                cleaned_name="",
                needs_review=True,
                match_stage="none",
            )

        # Этап 1: Очистка текста
        cleaned = clean_text(raw_name)

        result = NormalizationResult(
            raw_name=raw_name,
            cleaned_name=cleaned,
            category=raw_category,
            duration_days=_extract_duration(duration_raw) if duration_raw else None,
        )

        # Этап 2: Точное / синонимическое совпадение
        matched_idx = self._stage2_exact_match(cleaned)
        if matched_idx is not None:
            return self._build_result(result, matched_idx, confidence=100.0, stage="exact")

        # Этап 3A: RapidFuzz нечёткий поиск
        idx_3a, score_3a = self._stage3a_rapidfuzz(cleaned)
        if idx_3a is not None and score_3a >= self.threshold:
            return self._build_result(result, idx_3a, confidence=score_3a, stage="fuzzy")

        # Этап 3B: TF-IDF косинусное сходство (если доступно)
        if self.use_tfidf and self._tfidf_vectorizer is not None:
            idx_3b, score_3b = self._stage3b_tfidf(cleaned)
            if idx_3b is not None and score_3b >= self.threshold:
                return self._build_result(result, idx_3b, confidence=score_3b, stage="tfidf")
            # Комбинируем с RapidFuzz-скором если оба выше 50
            if idx_3a is not None and idx_3b is not None and idx_3a == idx_3b:
                combined = score_3a * 0.6 + score_3b * 0.4
                if combined >= self.threshold:
                    return self._build_result(result, idx_3a, confidence=combined, stage="fuzzy+tfidf")

        # Этап 3C: Семантические эмбеддинги (если доступны)
        if self.use_semantic and self._semantic_model is not None:
            idx_3c, score_3c = self._stage3c_semantic(cleaned)
            if idx_3c is not None and score_3c >= self.threshold:
                return self._build_result(result, idx_3c, confidence=score_3c, stage="semantic")

        # Ни один этап не дал уверенного совпадения → очередь разметки
        best_score = max(
            score_3a if idx_3a is not None else 0.0,
            0.0,
        )
        result.confidence = best_score
        result.match_stage = "none"
        result.needs_review = True
        result.category = raw_category or "Другое"
        return result

    def classify_batch(
        self,
        raw_names: List[str],
        raw_categories: Optional[List[Optional[str]]] = None,
    ) -> List[NormalizationResult]:
        """
        Пакетная нормализация списка сырых названий.

        Оптимизация: RapidFuzz cdist() вычисляет матрицу сходства
        для всего батча разом (существенно быстрее цикла).

        Аргументы:
            raw_names      : Список сырых названий.
            raw_categories : Список сырых категорий (параллельный список, опционально).

        Возвращает:
            List[NormalizationResult] в том же порядке.
        """
        if not raw_names:
            return []

        cats = raw_categories or ([None] * len(raw_names))
        cleaned_batch = [clean_text(n) for n in raw_names]

        # Массовый нечёткий поиск через cdist
        batch_scores = self._cdist_batch(cleaned_batch)

        results: List[NormalizationResult] = []
        for i, (raw, cleaned, raw_cat) in enumerate(zip(raw_names, cleaned_batch, cats)):
            # Сначала проверяем точное совпадение (Этап 2)
            exact_idx = self._stage2_exact_match(cleaned)
            if exact_idx is not None:
                r = NormalizationResult(raw_name=raw, cleaned_name=cleaned, category=raw_cat)
                results.append(self._build_result(r, exact_idx, 100.0, "exact"))
                continue

            # Берём лучший скор из cdist
            scores_row = batch_scores[i] if batch_scores is not None else None
            if scores_row is not None and len(scores_row) > 0:
                best_idx = int(scores_row.argmax())
                best_score = float(scores_row[best_idx])
            else:
                best_idx, best_score = self._stage3a_rapidfuzz(cleaned)
                if best_idx is None:
                    best_score = 0.0

            r = NormalizationResult(raw_name=raw, cleaned_name=cleaned, category=raw_cat)
            if best_score >= self.threshold:
                results.append(self._build_result(r, best_idx, best_score, "fuzzy"))
            else:
                r.confidence = best_score
                r.match_stage = "none"
                r.needs_review = True
                r.category = raw_cat or "Другое"
                results.append(r)

        return results

    # -------------------------------------------------------------------------
    # ЭТАПЫ НОРМАЛИЗАЦИИ (внутренние методы)
    # -------------------------------------------------------------------------

    def _stage2_exact_match(self, cleaned_name: str) -> Optional[int]:
        """
        Этап 2: O(1) поиск по словарю синонимов.
        Возвращает индекс в каталоге или None.
        """
        return self._synonym_index.get(cleaned_name)

    def _stage3a_rapidfuzz(self, cleaned_name: str) -> Tuple[Optional[int], float]:
        """
        Этап 3A: Взвешенный RapidFuzz-поиск по всему каталогу.

        Комбинирует три метрики:
          token_sort_ratio : нечувствителен к порядку слов (вес 0.45)
          partial_ratio    : находит подстроки (вес 0.30)
          token_set_ratio  : игнорирует дублирующиеся токены (вес 0.25)

        Использует rapidfuzz.process.extract() с scorer=fuzz.WRatio как
        быстрый первый проход, затем точный расчёт для топ-5 кандидатов.
        """
        if not cleaned_name or not self._catalog_names_clean:
            return None, 0.0

        # Быстрый проход: WRatio по всему каталогу
        candidates = fuzz_process.extract(
            cleaned_name,
            self._catalog_names_clean,
            scorer=fuzz.WRatio,
            limit=5,
            score_cutoff=40,  # Отсекаем заведомо плохие совпадения
        )
        if not candidates:
            return None, 0.0

        # Детальный расчёт по топ-5 кандидатам
        best_idx: Optional[int] = None
        best_score: float = 0.0

        for _, _, cand_idx in candidates:
            cand = self._catalog_names_clean[cand_idx]
            score = (
                fuzz.token_sort_ratio(cleaned_name, cand) * _WEIGHT_TOKEN_SORT
                + fuzz.partial_ratio(cleaned_name, cand) * _WEIGHT_PARTIAL
                + fuzz.token_set_ratio(cleaned_name, cand) * _WEIGHT_TOKEN_SET
            )
            if score > best_score:
                best_score = score
                best_idx = cand_idx

        return best_idx, best_score

    def _stage3b_tfidf(self, cleaned_name: str) -> Tuple[Optional[int], float]:
        """
        Этап 3B: TF-IDF + косинусное сходство (sklearn).

        Возвращает индекс лучшего совпадения и score 0–100.
        Если sklearn недоступен — возвращает (None, 0.0).
        """
        try:
            import numpy as np
            query_vec = self._tfidf_vectorizer.transform([cleaned_name])
            # Косинусное сходство: query × catalog^T
            cos_sim = (query_vec @ self._tfidf_matrix.T).toarray()[0]
            best_idx = int(np.argmax(cos_sim))
            score = float(cos_sim[best_idx]) * 100.0  # Нормируем к 0–100
            return best_idx, score
        except Exception:
            return None, 0.0

    def _stage3c_semantic(self, cleaned_name: str) -> Tuple[Optional[int], float]:
        """
        Этап 3C: Косинусное сходство через SentenceTransformers-эмбеддинги.

        Модель paraphrase-multilingual-MiniLM-L12-v2 поддерживает русский язык
        и работает без GPU (CPU-инференс ~5–20 мс на запрос).

        Возвращает индекс лучшего совпадения и score 0–100.
        """
        try:
            import numpy as np
            query_emb = self._semantic_model.encode(
                [cleaned_name],
                normalize_embeddings=True,
                show_progress_bar=False,
            )
            cos_sim = (query_emb @ self._semantic_embeddings.T)[0]
            best_idx = int(np.argmax(cos_sim))
            score = float(cos_sim[best_idx]) * 100.0
            return best_idx, score
        except Exception:
            return None, 0.0

    def _cdist_batch(self, cleaned_names: List[str]) -> Any:
        """
        Вычисляет матрицу сходства batch × catalog через rapidfuzz.process.cdist().
        Используется в classify_batch() для оптимизации.
        Возвращает np.ndarray[n_queries, n_catalog] или None при ошибке.
        """
        try:
            from rapidfuzz import process as rfp
            matrix = rfp.cdist(
                cleaned_names,
                self._catalog_names_clean,
                scorer=fuzz.WRatio,
                workers=-1,  # Многопоточность
                score_cutoff=0,
            )
            return matrix
        except Exception as exc:
            logger.debug("cdist batch failed: %s", exc)
            return None

    def _build_result(
        self,
        result: NormalizationResult,
        catalog_idx: int,
        confidence: float,
        stage: str,
    ) -> NormalizationResult:
        """
        Заполняет NormalizationResult данными из каталога по индексу.
        """
        result.norm_name = self._catalog_names[catalog_idx]
        result.category = self._catalog_categories[catalog_idx]
        result.catalog_item = self._catalog_objects[catalog_idx]
        result.confidence = confidence
        result.match_stage = stage
        result.needs_review = confidence < self.threshold
        return result

    # -------------------------------------------------------------------------
    # ASYNC ИНТЕГРАЦИЯ С БД: ПОЛНЫЙ ETL-ПАЙПЛАЙН
    # -------------------------------------------------------------------------

    async def run_pipeline(
        self,
        session: AsyncSession,
        *,
        threshold: Optional[float] = None,
        source_url_filter: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Полный ETL-пайплайн: raw.raw_scrapes/raw_services → public.services.

        Шаги:
          1. Загружаем каталог из БД (если ещё не загружен).
          2. Читаем необработанные скрейпы из raw.raw_scrapes.
          3. Для каждой клиники: normalize_and_upsert_clinic().
          4. Для каждой услуги: normalize_one() → insert в public.services.
          5. Деактивируем старые версии (is_active=False).
          6. Коммитим всё в одной транзакции.

        Аргументы:
            session           : AsyncSession SQLAlchemy.
            threshold         : Переопределить self.threshold для этого запуска.
            source_url_filter : Обрабатывать только скрейпы с данным URL (для тестов).

        Возвращает:
            Dict со статистикой пайплайна.
        """
        _threshold = threshold if threshold is not None else self.threshold
        stats: Dict[str, Any] = {
            "clinics_processed": 0,
            "scrapes_processed": 0,
            "services_processed": 0,
            "services_auto_matched": 0,
            "services_unmatched_queue": 0,
            "services_by_stage": {"exact": 0, "fuzzy": 0, "tfidf": 0, "semantic": 0, "none": 0},
            "avg_confidence": 0.0,
            "threshold_used": _threshold,
        }

        # Загружаем каталог из БД (обогащает встроенный, получаем FK-объекты)
        await self.load_catalog(session)

        # Читаем сырые скрейпы (новая схема: raw.raw_scrapes)
        q_scrapes = select(RawScrape).where(RawScrape.parse_ok == True)  # noqa: E712
        if source_url_filter:
            q_scrapes = q_scrapes.where(RawScrape.source_url == source_url_filter)
        q_scrapes = q_scrapes.order_by(RawScrape.scraped_at.desc())

        scrape_result = await session.execute(q_scrapes)
        scrapes: List[RawScrape] = list(scrape_result.scalars().all())

        if not scrapes:
            logger.info("No raw scrapes found. Pipeline finished with no work.")
            return stats

        logger.info("Pipeline: processing %d scrapes with threshold=%.0f%%", len(scrapes), _threshold)
        confidence_sum = 0.0
        processed_count = 0

        for scrape in scrapes:
            stats["scrapes_processed"] += 1

            # Получаем позиции этого скрейпа
            q_items = select(RawService).where(RawService.scrape_id == scrape.id)
            items_result = await session.execute(q_items)
            raw_items: List[RawService] = list(items_result.scalars().all())
            if not raw_items:
                continue

            # Определяем клинику (из первой позиции скрейпа)
            first_item = raw_items[0]
            clinic_name = first_item.clinic_name or scrape.parser_name
            clinic = await self._get_or_create_clinic(
                session, scrape, first_item, clinic_name
            )
            if not clinic:
                continue
            stats["clinics_processed"] += 1

            # Собираем raw_name для bulk-деактивации
            service_raw_names = [
                i.service_raw_name for i in raw_items if i.service_raw_name
            ]
            if service_raw_names:
                await session.execute(
                    update(Service)
                    .where(
                        and_(
                            Service.clinic_id == clinic.id,
                            Service.raw_name.in_(service_raw_names),
                            Service.is_active == True,  # noqa: E712
                        )
                    )
                    .values(is_active=False)
                )

            # Нормализуем каждую позицию
            for item in raw_items:
                if not item.service_raw_name:
                    continue

                stats["services_processed"] += 1

                # Цена
                price_kzt = _parse_price(item.service_raw_price)
                if item.service_currency and item.service_currency.upper() == "USD":
                    from src.config import settings
                    price_kzt = price_kzt * Decimal(str(settings.USD_TO_KZT_RATE))

                # Нормализация
                norm_result = self.normalize_one(
                    item.service_raw_name,
                    raw_category=item.service_category,
                    duration_raw=(item.item_payload or {}).get("duration_raw") if item.item_payload else None,
                )

                logger.debug(norm_result.to_log_str())

                # Статистика
                stats["services_by_stage"][norm_result.match_stage] += 1
                if not norm_result.needs_review:
                    stats["services_auto_matched"] += 1
                    confidence_sum += norm_result.confidence
                    processed_count += 1
                else:
                    stats["services_unmatched_queue"] += 1

                # Определяем category для записи в БД
                db_category = norm_result.category
                # Валидируем через ServiceCategory enum
                if db_category:
                    try:
                        db_category = ServiceCategory(db_category).value
                    except ValueError:
                        db_category = None  # Хранится как NULL если не из enum

                # Создаём запись в public.services
                new_service = Service(
                    id=uuid.uuid4(),
                    clinic_id=clinic.id,
                    catalog_service_id=(
                        norm_result.catalog_item.id
                        if norm_result.catalog_item else None
                    ),
                    raw_name=item.service_raw_name.strip(),
                    norm_name=norm_result.norm_name,
                    category=db_category,
                    price_kzt=price_kzt,
                    currency="KZT",
                    duration_days=norm_result.duration_days,
                    parsed_at=scrape.scraped_at,
                    is_active=True,
                )
                session.add(new_service)

        await session.commit()

        stats["avg_confidence"] = (
            round(confidence_sum / processed_count, 2) if processed_count > 0 else 0.0
        )

        logger.info(
            "Pipeline completed: clinics=%d scrapes=%d services=%d "
            "matched=%d review=%d avg_conf=%.1f%%",
            stats["clinics_processed"],
            stats["scrapes_processed"],
            stats["services_processed"],
            stats["services_auto_matched"],
            stats["services_unmatched_queue"],
            stats["avg_confidence"],
        )
        return stats

    # -------------------------------------------------------------------------
    # ПАЙПЛАЙН ДЛЯ LEGACY-СХЕМЫ (raw.clinics + raw.services) — compat
    # -------------------------------------------------------------------------

    async def run_pipeline_legacy(
        self,
        session: AsyncSession,
        threshold: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Backward-compat пайплайн для старой схемы (raw.clinics, raw.services).
        Используется тестами test_normalization.py.
        """
        _threshold = threshold if threshold is not None else self.threshold
        stats: Dict[str, Any] = {
            "clinics_processed": 0,
            "services_processed": 0,
            "services_auto_matched": 0,
            "services_unmatched_queue": 0,
        }

        # Загружаем каталог
        await self.load_catalog(session)

        # Читаем старые raw clinics
        try:
            q_clinics = await session.execute(select(RawClinic))
        except Exception:
            # RawClinic может не существовать в новой схеме
            return stats

        raw_clinics: List[RawClinic] = list(q_clinics.scalars().all())
        if not raw_clinics:
            return stats

        from src.db.models.raw import RawService as OldRawService

        for r_clinic in raw_clinics:
            norm_clinic = await normalize_and_upsert_clinic(session, r_clinic)
            stats["clinics_processed"] += 1

            q_svcs = await session.execute(
                select(OldRawService).where(OldRawService.raw_clinic_id == r_clinic.id)
            )
            raw_services: List[OldRawService] = list(q_svcs.scalars().all())

            raw_names = [s.raw_name for s in raw_services if s.raw_name]
            if raw_names:
                await session.execute(
                    update(Service)
                    .where(
                        and_(
                            Service.clinic_id == norm_clinic.id,
                            Service.raw_name.in_(raw_names),
                            Service.is_active == True,  # noqa: E712
                        )
                    )
                    .values(is_active=False)
                )

            for raw_s in raw_services:
                if not raw_s.raw_name:
                    continue
                stats["services_processed"] += 1

                price_kzt = parse_raw_price(raw_s.raw_price)
                if raw_s.currency and raw_s.currency.upper() == "USD":
                    from src.config import settings
                    price_kzt = price_kzt * Decimal(str(settings.USD_TO_KZT_RATE))

                norm_result = self.normalize_one(raw_s.raw_name, raw_category=raw_s.category)

                db_category = norm_result.category
                if db_category:
                    try:
                        db_category = ServiceCategory(db_category).value
                    except ValueError:
                        db_category = norm_result.category  # Оставляем как есть

                if not norm_result.needs_review:
                    stats["services_auto_matched"] += 1
                else:
                    stats["services_unmatched_queue"] += 1

                db_service = Service(
                    id=uuid.uuid4(),
                    clinic_id=norm_clinic.id,
                    catalog_service_id=(
                        norm_result.catalog_item.id
                        if norm_result.catalog_item else None
                    ),
                    raw_name=raw_s.raw_name.strip(),
                    norm_name=norm_result.norm_name,
                    category=db_category,
                    price_kzt=price_kzt,
                    currency="KZT",
                    duration_days=None,
                    parsed_at=raw_s.scraped_at,
                    is_active=True,
                )
                session.add(db_service)

        await session.commit()
        return stats

    # -------------------------------------------------------------------------
    # ВСПОМОГАТЕЛЬНЫЕ МЕТОДЫ
    # -------------------------------------------------------------------------

    async def _get_or_create_clinic(
        self,
        session: AsyncSession,
        scrape: RawScrape,
        item: RawService,
        clinic_name: str,
    ) -> Optional[Clinic]:
        """
        Находит или создаёт запись клиники в public.clinics.
        Дедупликация по source_url.
        """
        source_url = scrape.source_url

        q = await session.execute(
            select(Clinic).where(Clinic.source_url == source_url)
        )
        existing = q.scalar_one_or_none()

        # Extract coordinates from raw_payload (parsers store them at root level or under api_data)
        latitude = None
        longitude = None
        if scrape.raw_payload:
            payload = scrape.raw_payload
            # Path 1: root level (parsers using RawClinicCreate put lat/lon at root)
            latitude = payload.get("latitude") or payload.get("lat")
            longitude = payload.get("longitude") or payload.get("lon")
            # Path 2: nested under api_data.clinic (legacy path)
            if not latitude and "api_data" in payload:
                api_data = payload["api_data"]
                if isinstance(api_data, dict) and "clinic" in api_data:
                    clinic_meta = api_data["clinic"]
                    if isinstance(clinic_meta, dict):
                        latitude = clinic_meta.get("latitude")
                        longitude = clinic_meta.get("longitude")

        if existing:
            # Update coords if they were NULL before
            if latitude and longitude and (existing.latitude is None or existing.longitude is None):
                existing.latitude = latitude
                existing.longitude = longitude
            return existing

        clinic = Clinic(
            id=uuid.uuid4(),
            name=clinic_name.strip()[:500] if clinic_name else scrape.parser_name,
            city=scrape.city or "Almaty",
            address=(item.clinic_address or "")[:1000] or None,
            phone=(item.clinic_phone or "")[:200] or None,
            working_hours=(item.clinic_hours or "")[:500] or None,
            source_url=source_url,
            latitude=latitude,
            longitude=longitude,
        )
        session.add(clinic)
        await session.flush()
        return clinic


    def get_stats(self) -> Dict[str, Any]:
        """Возвращает статистику текущего каталога."""
        return {
            "catalog_size": len(self._catalog_names),
            "synonym_count": len(self._synonym_index),
            "tfidf_enabled": self.use_tfidf and self._tfidf_matrix is not None,
            "semantic_enabled": self.use_semantic and self._semantic_model is not None,
            "threshold": self.threshold,
        }


# =============================================================================
# МОДУЛЬНЫЕ УТИЛИТЫ (также доступны как самостоятельные функции)
# =============================================================================

def clean_text(text: str) -> str:
    """
    Этап 1: Очистка и нормализация текста для нечёткого поиска.

    Порядок операций:
      1. Приводим к нижнему регистру.
      2. Заменяем аббревиатуры по _ABBREVIATION_MAP (regex).
      3. Убираем пунктуацию, скобки, тире (кроме дефисов внутри слов).
      4. Нормализуем пробелы.
    """
    if not text:
        return ""

    result = text.lower().strip()

    # Замена аббревиатур
    for pattern, replacement in _ABBREVIATION_MAP.items():
        result = re.sub(pattern, replacement, result, flags=re.IGNORECASE)

    # Убираем "врач-" и "врача-"
    result = re.sub(r"\bврача?\b[- ]?", "", result)

    # Убираем содержимое скобок (часто уточнения, мешающие матчингу)
    # ОСТОРОЖНО: не убираем, если в скобках аббревиатура (ОАК, HbA1c)
    result = re.sub(r"\([^)]{15,}\)", " ", result)  # Длинные пояснения в скобках

    # Пунктуация → пробелы (оставляем дефисы и буквы)
    result = re.sub(r"[^\w\s\-]", " ", result)

    # Нормализация пробелов
    result = re.sub(r"\s+", " ", result).strip()

    return result


def _parse_price(raw_price: Optional[str]) -> Decimal:
    """Парсинг сырой строки цены → Decimal."""
    if not raw_price:
        return Decimal("0.00")
    cleaned = re.sub(r"[^\d.,]", "", raw_price.replace("\xa0", "").replace(" ", ""))
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        return Decimal(cleaned) if cleaned else Decimal("0.00")
    except InvalidOperation:
        return Decimal("0.00")


def _extract_duration(text: str) -> Optional[int]:
    """Извлекает срок готовности (дней) из строки."""
    if not text:
        return None
    text_lower = text.lower()
    m = re.search(r"(\d+)\s*ч(?:ас|\.)?", text_lower)
    if m:
        return max(1, round(int(m.group(1)) / 24))
    m = re.search(r"(\d+)(?:\s*[-–]\s*(\d+))?\s*(?:раб\.?\s*)?(?:дн|ден|дня|суток|сутки)", text_lower)
    if m:
        return int(m.group(2) or m.group(1))
    return None


def find_best_catalog_match(
    raw_name: str,
    catalog_items: List[ServiceCatalog],
    threshold: float = 85.0,
) -> Tuple[Optional[ServiceCatalog], float]:
    """
    Backward-compat функция для src/db/normalization.py и тестов.
    Использует внутреннюю логику MedicalNormalizationService.
    """
    if not raw_name or not catalog_items:
        return None, 0.0

    cleaned_raw = clean_text(raw_name)
    catalog_names_clean = [clean_text(item.name) for item in catalog_items]

    best_score = 0.0
    best_idx: Optional[int] = None

    for i, cand in enumerate(catalog_names_clean):
        score = (
            fuzz.token_sort_ratio(cleaned_raw, cand) * _WEIGHT_TOKEN_SORT
            + fuzz.partial_ratio(cleaned_raw, cand) * _WEIGHT_PARTIAL
            + fuzz.token_set_ratio(cleaned_raw, cand) * _WEIGHT_TOKEN_SET
        )
        if score > best_score:
            best_score = score
            best_idx = i

    if best_idx is not None and best_score >= threshold:
        return catalog_items[best_idx], best_score

    return None, best_score


async def run_normalization_pipeline(
    session: AsyncSession,
    threshold: float = 85.0,
) -> Dict[str, Any]:
    """
    Backward-compat обёртка для существующих тестов (test_normalization.py).
    Использует MedicalNormalizationService.run_pipeline_legacy().
    """
    svc = MedicalNormalizationService(threshold=threshold)
    return await svc.run_pipeline_legacy(session, threshold=threshold)


# =============================================================================
# СИНГЛТОН ДЛЯ ИСПОЛЬЗОВАНИЯ В FastAPI / фоновых задачах
# =============================================================================

_default_service: Optional[MedicalNormalizationService] = None


def get_normalization_service(
    threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
    use_tfidf: bool = True,
    use_semantic: bool = False,
) -> MedicalNormalizationService:
    """
    Возвращает синглтон MedicalNormalizationService.
    Первый вызов создаёт экземпляр; последующие возвращают тот же.

    Использование в FastAPI:
        from src.services.normalization import get_normalization_service
        svc = get_normalization_service()
        result = svc.normalize_one("ОАК с лейкоцитарной формулой")
    """
    global _default_service
    if _default_service is None:
        _default_service = MedicalNormalizationService(
            threshold=threshold,
            use_tfidf=use_tfidf,
            use_semantic=use_semantic,
        )
    return _default_service
