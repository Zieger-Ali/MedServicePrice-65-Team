"""
MedServicePrice.kz — Точка запуска парсеров
============================================
Файл: src/parsers/run.py

Запуск:
    python -m src.parsers.run                   # legacy-режим (raw.clinics)
    python -m src.parsers.run --new-raw         # новый режим (raw.raw_scrapes)
    python -m src.parsers.run --new-raw --dry   # dry-run (без записи в БД)
"""

import asyncio
import sys

from src.db.session import AsyncSessionLocal
from src.parsers.base import ParserWorker, logger
from src.parsers.kdl import KdlParser
from src.parsers.olymp import OlympParser
from src.parsers.invitro import InvitroParser


async def main(persist_raw: bool = False, dry_run: bool = False) -> None:
    logger.info(
        "Initializing medical service scrapers... "
        "persist_raw=%s, dry_run=%s",
        persist_raw, dry_run,
    )

    # 1. Экземпляры парсеров
    parsers = [
        KdlParser(city="Almaty"),
        OlympParser(city="Almaty"),
        InvitroParser(city="Almaty"),
    ]

    if dry_run:
        # Только парсим, без записи в БД
        logger.info("DRY RUN MODE — results will NOT be saved to DB.")
        for parser in parsers:
            try:
                clinic, services = await parser.parse()
                logger.info(
                    "[DRY] %s: clinic=%s, services=%d",
                    parser.name, clinic.name, len(services),
                )
            except Exception as exc:
                logger.error("[DRY] %s FAILED: %s", parser.name, exc, exc_info=True)
        return

    # 2. Оркестратор
    worker = ParserWorker(parsers, persist_raw=persist_raw)

    # 3. Запуск
    await worker.run_all(AsyncSessionLocal)
    logger.info("Parsing run finished successfully.")


if __name__ == "__main__":
    # Корректная кодировка на Windows-терминале
    if sys.platform.startswith("win"):
        import io
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8")

    _persist_raw = "--new-raw" in sys.argv
    _dry_run = "--dry" in sys.argv

    asyncio.run(main(persist_raw=_persist_raw, dry_run=_dry_run))
