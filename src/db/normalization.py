"""
MedServicePrice.kz — Модуль нормализации (совместимость)
=============================================================
Файл: src/db/normalization.py

Описание:
    Предоставляет обратную совместимость для старых импортов.
    Делегирует всю логику новому сервису MedicalNormalizationService
    в src/services/normalization.py.
"""

from src.services.normalization import (
    clean_text,
    find_best_catalog_match,
    run_normalization_pipeline,
    fuzz,
)

__all__ = [
    "clean_text",
    "find_best_catalog_match",
    "run_normalization_pipeline",
    "fuzz",
]
