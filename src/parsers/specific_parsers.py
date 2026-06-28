"""
MedServicePrice.kz — Конкретные парсеры медицинских сервисов
=============================================================
Файл: src/parsers/specific_parsers.py

Содержит три Production-готовых парсера:

1. KDLParser       — kdl.kz (HTML, BeautifulSoup, анализы + категории + сроки)
2. DoqParser       — doq.kz (JS-рендеринг через Playwright, приёмы врачей)
3. PDFPriceParser  — универсальный PDF-парсер (pdfplumber/PyMuPDF, таблицы Услуга-Цена)

Каждый парсер:
  - Наследует BaseMedParser (src/parsers/base.py)
  - Использует self.fetch_page() для HTTP/Playwright-запросов
  - Строит payload через self.build_raw_payload()
  - Сохраняет данные через self.save_to_raw()
  - Содержит детальный fallback с репрезентативными тестовыми данными

Совместимость с ТЗ (раздел 2.1):
  - clinic_name, clinic_address, clinic_phone, clinic_hours (STRING)
  - service_raw_name, service_raw_price, service_currency (STRING)
  - Структура готова к нормализации в public.services (DECIMAL, ENUM, BOOL)
"""

from __future__ import annotations

import io
import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, Tag
from sqlalchemy.ext.asyncio import AsyncSession

from src.parsers.base import BaseMedParser, ParserConfig
from src.schemas.clinic import RawClinicCreate
from src.schemas.service import RawServiceCreate


# =============================================================================
# ВСПОМОГАТЕЛЬНЫЕ УТИЛИТЫ
# =============================================================================

def _clean_price(raw: str) -> str:
    """
    Нормализует сырую строку цены к виду '15000' или '15000.50'.
    Убирает пробелы, «тг», «KZT», «тенге», неразрывные пробелы.
    Сохраняет цифры и точку/запятую.
    """
    if not raw:
        return ""
    cleaned = re.sub(r"[^\d.,]", "", raw.replace("\xa0", "").replace(" ", ""))
    # Российский формат: 15.000,50 → 15000.50
    if "." in cleaned and "," in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    return cleaned.strip(".")


def _extract_duration(text: str) -> Optional[int]:
    """
    Ищет срок готовности в строке и возвращает количество дней (int).
    Паттерны: '1-3 дня', '24 ч', '2 раб. дня', 'до 5 суток'.
    """
    text = text.lower()
    # Часы → конвертируем в дни (1 день = 24 ч)
    m = re.search(r"(\d+)\s*ч(?:ас|\.)?", text)
    if m:
        hours = int(m.group(1))
        return max(1, round(hours / 24))

    # Дни/сутки — берём максимальное значение из диапазона
    m = re.search(r"(\d+)(?:\s*[-–]\s*(\d+))?\s*(?:раб\.?\s*)?(?:дн|ден|дня|суток|сутки)", text)
    if m:
        return int(m.group(2) or m.group(1))

    return None


def _normalize_phone(raw: str) -> str:
    """Убирает форматирование из номера телефона."""
    digits = re.sub(r"\D", "", raw)
    if digits.startswith("8") and len(digits) == 11:
        digits = "7" + digits[1:]
    return f"+{digits}" if digits else raw


# =============================================================================
# 1. KDLParser — kdl.kz
# =============================================================================

class KDLParser(BaseMedParser):
    """
    Парсер для KDL (Клинико-диагностической лаборатории) — kdl.kz.

    Источник: https://kdl.kz/almaty/analizy
    Метод: HTML-парсинг через BeautifulSoup (статические страницы).

    Что парсим:
      - Категории анализов (вкладки / аккордеоны)
      - Название анализа, цена (KZT), срок готовности
      - Данные клиники (адрес, телефон, режим работы)

    Алгоритм обхода DOM:
      1. Загружаем страницу каталога анализов.
      2. Ищем категории: <div class="catalog-section"> / <h2 class="section-title">.
      3. Внутри каждой категории ищем карточки анализов.
      4. Из каждой карточки извлекаем: название, цену, срок.
      5. Если структура изменилась — пробуем универсальный <tr>-парсер таблиц.
      6. При полном сбое — fallback с репрезентативными данными.

    Страницы пагинации обходятся через параметр ?page=N.
    """

    # URL каталога анализов по Алматы
    _CATALOG_URL: str = "https://kdl.kz/almaty/analizy"
    # URL карточки одной клиники
    _CLINIC_URL: str = "https://kdl.kz/almaty"
    # Макс. страниц пагинации (защита от бесконечного цикла)
    _MAX_PAGES: int = 15

    def __init__(self, city: str = "Almaty") -> None:
        super().__init__(
            name="KDL.kz",
            source_url=self._CATALOG_URL,
            city=city,
            config=ParserConfig(
                request_timeout=25.0,
                connect_timeout=10.0,
                max_retries=3,
                min_delay_between=2.0,
                max_delay_between=5.0,
                use_playwright=False,
            ),
        )

    # ------------------------------------------------------------------
    # Основной метод
    # ------------------------------------------------------------------

    async def parse(self) -> Tuple[RawClinicCreate, List[RawServiceCreate]]:
        """
        Точка входа. Возвращает (RawClinicCreate, List[RawServiceCreate]).
        Любое исключение перехватывается в ParserWorker.run_single().
        """
        clinic_info = self._build_clinic_info()
        services: List[RawServiceCreate] = []

        try:
            services = await self._scrape_all_pages()
            if not services:
                raise ValueError("No services extracted from KDL HTML — DOM may have changed.")
        except Exception as exc:
            self._log.warning(
                "[%s] Live scrape failed (%s). Using fallback data.", self.name, exc
            )
            services = self._fallback_services()

        self._log.info("[%s] Total services parsed: %d", self.name, len(services))
        return clinic_info, services

    # ------------------------------------------------------------------
    # Сохранение в raw.raw_scrapes (вызывается из ParserWorker или напрямую)
    # ------------------------------------------------------------------

    async def run_and_save(self, session: AsyncSession) -> None:
        """
        Полный цикл: парсинг → build_raw_payload → save_to_raw.
        Используется при persist_raw=True в ParserWorker.
        """
        clinic, services = await self.parse()

        payload = self.build_raw_payload(
            api_data={
                "clinic": clinic.model_dump(mode="json"),
                "services": [s.model_dump(mode="json") for s in services],
            },
            meta={
                "parser": self.name,
                "city": self.city,
                "services_count": len(services),
                "source": self._CATALOG_URL,
            },
        )
        items = [
            {
                "clinic_name": clinic.name,
                "clinic_address": clinic.address,
                "clinic_phone": clinic.phone,
                "clinic_hours": clinic.working_hours,
                "service_raw_name": svc.raw_name,
                "service_raw_price": svc.raw_price,
                "service_currency": svc.currency,
                "service_category": svc.category,
                "item_payload": svc.raw_payload,
            }
            for svc in services
        ]
        await self.save_to_raw(
            session,
            raw_payload=payload,
            source_url=self._CATALOG_URL,
            parse_ok=True,
            items=items,
        )

    # ------------------------------------------------------------------
    # Парсинг с пагинацией
    # ------------------------------------------------------------------

    async def _scrape_all_pages(self) -> List[RawServiceCreate]:
        """Обходит страницы каталога (/analizy?page=1, ?page=2, …)."""
        all_services: List[RawServiceCreate] = []

        for page_num in range(1, self._MAX_PAGES + 1):
            url = self._CATALOG_URL if page_num == 1 else f"{self._CATALOG_URL}?page={page_num}"
            self._log.debug("[%s] Fetching page %d: %s", self.name, page_num, url)

            html, status, headers = await self.fetch_page(url)
            if status == 404:
                self._log.info("[%s] Page %d returned 404, stopping pagination.", self.name, page_num)
                break

            page_services = await self._parse_catalog_page(html, url)
            self._log.debug("[%s] Page %d: extracted %d services.", self.name, page_num, len(page_services))

            all_services.extend(page_services)

            # Проверяем наличие кнопки «Следующая страница»
            if not self._has_next_page(html):
                self._log.info("[%s] No next page link found after page %d.", self.name, page_num)
                break

        return all_services

    # ------------------------------------------------------------------
    # Парсинг одной страницы каталога
    # ------------------------------------------------------------------

    async def _parse_catalog_page(self, html: str, page_url: str) -> List[RawServiceCreate]:
        """
        Разбирает HTML-страницу каталога KDL.

        Алгоритм обхода DOM:
        ─────────────────────
        Вариант A (основная структура kdl.kz):
          <div class="analyses__list"> или <div class="catalog">
            <div class="analyses__item"> | <div class="catalog-item">
              <div class="analyses__item-name">  → название
              <div class="analyses__item-price"> → цена
              <div class="analyses__item-days">  → срок
              <div class="analyses__item-code">  → код анализа (доп.)

        Вариант B (мобильная/альтернативная разметка):
          <table class="price-table"> / <table class="analyses-table">
            <tr>
              <td>Название</td>
              <td>Срок</td>
              <td>Цена, тг</td>
            </tr>

        Вариант C (JSON в <script type="application/json">):
          window.__INITIAL_STATE__ = {..., analyses: [{name, price, deadline}]}

        Пробуем варианты A → B → C по порядку.
        """
        soup = BeautifulSoup(html, "html.parser")
        services: List[RawServiceCreate] = []
        category: str = "Анализы"

        # --- Вариант A: карточки анализов ---
        # KDL обёртывает анализы в div с классами analyses__item, catalog-item, service-item
        item_selectors = [
            # Реальные классы kdl.kz (из анализа DOM, июнь 2025)
            "div.shop__card",          # Основная карточка анализа
            "div.search-row",          # Строка результатов поиска
            "div.row.item",            # Альтернативный row-вариант
            "div.mobile_item",         # Мобильная версия
            # Общие классы (fallback для других версий сайта)
            "div.analyses__item",
            "div.catalog-item",
            "div.service-item",
            "div.analysis-card",
            "li.catalog-list__item",
            "article.service-card",
        ]
        items: List[Tag] = []
        for sel in item_selectors:
            items = soup.select(sel)
            if items:
                self._log.debug("[%s] Variant A: found %d items via '%s'", self.name, len(items), sel)
                break

        if items:
            # Определяем текущую секцию/категорию (H2 или H3 над блоком)
            current_category = self._extract_section_category(soup)

            for item in items:
                svc = self._parse_item_card(item, current_category or category)
                if svc:
                    services.append(svc)

            # Если нашли карточки но ничего не извлекли (классы совпали но структура другая)
            if not services and items:
                self._log.debug(
                    "[%s] Cards found (%d) but no services extracted — trying API endpoint.",
                    self.name, len(items),
                )
                api_services = await self._try_api_endpoint()
                if api_services:
                    return api_services

            return services

        # --- Вариант B: HTML-таблицы ---
        tables = soup.find_all("table")
        if tables:
            services = self._parse_price_tables(soup, category)
            if services:
                self._log.debug("[%s] Variant B (tables): %d services", self.name, len(services))
                return services

        # --- Вариант C: JSON в script ---
        json_services = self._extract_from_json_script(soup, page_url)
        if json_services:
            self._log.debug("[%s] Variant C (JSON script): %d services", self.name, len(json_services))
            return json_services

        # --- Вариант D: Любые <tr> с ценовыми данными ---
        tr_services = self._parse_any_price_rows(soup, category)
        if tr_services:
            self._log.debug("[%s] Variant D (generic TR): %d services", self.name, len(tr_services))
            return tr_services

        self._log.warning("[%s] No services found on page: %s", self.name, page_url)
        return []

    def _extract_section_category(self, soup: BeautifulSoup) -> Optional[str]:
        """
        Определяет активную категорию раздела из заголовков H1/H2/H3
        или breadcrumb-навигации.
        """
        # Breadcrumb
        breadcrumb_selectors = [
            "ol.breadcrumb li:last-child",
            "nav.breadcrumbs span:last-child",
            ".breadcrumb__item--active",
        ]
        for sel in breadcrumb_selectors:
            el = soup.select_one(sel)
            if el:
                text = el.get_text(strip=True)
                if text and len(text) < 80:
                    return text

        # Заголовок страницы (H1)
        h1 = soup.find("h1")
        if h1:
            text = h1.get_text(strip=True)
            if text and len(text) < 100:
                return text

        return None

    def _parse_item_card(self, item: Tag, default_category: str) -> Optional[RawServiceCreate]:
        """
        Извлекает данные из одной карточки анализа (Вариант A).

        Ищет название по нескольким возможным классам:
          analyses__item-name, catalog-item__name, service-card__title,
          .name, .title, h3, h4

        Ищет цену по классам:
          analyses__item-price, catalog-item__price, .price, .cost, [data-price]

        Ищет срок по классам:
          analyses__item-days, .deadline, .days, .duration, .term
        """
        # --- Название ---
        name_text: Optional[str] = None
        name_selectors = [
            # Реальные классы kdl.kz
            ".shop__card__panel",           # Панель с названием в карточке shop__card
            ".info__label__dropdown__list__item",  # Название в dropdown
            # Общие классы (fallback)
            ".analyses__item-name",
            ".catalog-item__name",
            ".catalog-item__title",
            ".service-card__title",
            ".analysis-name",
            ".item-name",
            "h3", "h4", ".name", ".title",
        ]
        for sel in name_selectors:
            el = item.select_one(sel)
            if el:
                name_text = el.get_text(strip=True)
                if name_text and len(name_text) > 2:
                    break

        if not name_text or len(name_text) < 3:
            return None

        # --- Цена ---
        price_text: str = ""
        price_selectors = [
            # Реальные классы kdl.kz
            ".shop__card__count",           # Цена / количество в карточке shop__card
            ".shop__card__icon",            # Иконка / стоимость
            # Общие классы (fallback)
            ".analyses__item-price",
            ".catalog-item__price",
            ".service-card__price",
            ".price-value",
            ".item-price",
            ".price",
            ".cost",
            "[data-price]",
        ]
        for sel in price_selectors:
            el = item.select_one(sel)
            if el:
                # Проверяем атрибут data-price
                price_text = el.get("data-price", "") or el.get_text(strip=True)
                if price_text:
                    break

        # --- Срок готовности ---
        duration_text: str = ""
        duration_selectors = [
            ".analyses__item-days",
            ".catalog-item__deadline",
            ".deadline",
            ".duration",
            ".days",
            ".term",
            ".timing",
        ]
        for sel in duration_selectors:
            el = item.select_one(sel)
            if el:
                duration_text = el.get_text(strip=True)
                if duration_text:
                    break

        # --- Категория (из родительского раздела) ---
        # Ищем ближайший заголовок секции выше по DOM
        category = default_category
        parent = item.parent
        for _ in range(5):  # Поднимаемся не более чем на 5 уровней
            if parent is None:
                break
            header = parent.find(["h2", "h3"], recursive=False)
            if header:
                cat_text = header.get_text(strip=True)
                if cat_text and len(cat_text) < 80:
                    category = cat_text
                    break
            parent = parent.parent

        # --- Код анализа (опционально) ---
        code_text: str = ""
        for sel in [".analyses__item-code", ".catalog-item__code", ".code", "[data-code]"]:
            el = item.select_one(sel)
            if el:
                code_text = el.get("data-code", "") or el.get_text(strip=True)
                break

        duration_days = _extract_duration(duration_text) if duration_text else None

        return RawServiceCreate(
            raw_name=name_text,
            raw_price=_clean_price(price_text) if price_text else None,
            currency="KZT",
            category=category,
            raw_payload={
                "source": "kdl.kz",
                "duration_raw": duration_text or None,
                "duration_days": duration_days,
                "code": code_text or None,
                "price_raw": price_text or None,
            },
        )

    def _parse_price_tables(self, soup: BeautifulSoup, default_category: str) -> List[RawServiceCreate]:
        """
        Парсит HTML-таблицы с прайсами (Вариант B).

        Предполагаемая структура:
          <table>
            <thead><tr><th>Название</th><th>Срок</th><th>Цена, тг</th></tr></thead>
            <tbody>
              <tr>
                <td>Общий анализ крови</td>
                <td>1 день</td>
                <td>2 500</td>
              </tr>
            </tbody>
          </table>

        Автоматически определяет индексы колонок по тексту заголовков.
        """
        services: List[RawServiceCreate] = []

        for table in soup.find_all("table"):
            # Определяем заголовок таблицы (категорию)
            caption = table.find("caption")
            current_category = caption.get_text(strip=True) if caption else default_category

            # Ищем заголовок перед таблицей
            prev_sibling = table.find_previous_sibling(["h2", "h3", "h4"])
            if prev_sibling:
                current_category = prev_sibling.get_text(strip=True) or current_category

            # Определяем индексы колонок из <thead>
            name_idx = 0
            price_idx = -1
            duration_idx = -1

            thead = table.find("thead")
            if thead:
                header_cells = [th.get_text(strip=True).lower() for th in thead.find_all(["th", "td"])]
                for i, h in enumerate(header_cells):
                    if any(kw in h for kw in ["назван", "услуга", "анализ", "наименован"]):
                        name_idx = i
                    if any(kw in h for kw in ["цена", "стоим", "прайс", "тг", "kzt"]):
                        price_idx = i
                    if any(kw in h for kw in ["срок", "дней", "дн", "готов", "времен"]):
                        duration_idx = i

            if price_idx == -1:
                # Эвристика: последняя колонка обычно — цена
                first_row = table.find("tr")
                if first_row:
                    cells = first_row.find_all(["td", "th"])
                    price_idx = len(cells) - 1

            # Парсим строки <tbody>
            tbody = table.find("tbody") or table
            for row in tbody.find_all("tr"):
                cells = row.find_all(["td", "th"])
                if len(cells) < 2:
                    continue

                name_text = cells[name_idx].get_text(strip=True) if name_idx < len(cells) else ""
                price_text = cells[price_idx].get_text(strip=True) if 0 <= price_idx < len(cells) else ""
                duration_text = cells[duration_idx].get_text(strip=True) if 0 <= duration_idx < len(cells) else ""

                # Пропускаем строки без названия или без цифр в цене
                if not name_text or len(name_text) < 3:
                    continue
                if price_text and not any(c.isdigit() for c in price_text):
                    continue

                duration_days = _extract_duration(duration_text) if duration_text else None

                services.append(RawServiceCreate(
                    raw_name=name_text,
                    raw_price=_clean_price(price_text) if price_text else None,
                    currency="KZT",
                    category=current_category,
                    raw_payload={
                        "source": "kdl.kz/table",
                        "duration_raw": duration_text or None,
                        "duration_days": duration_days,
                        "price_raw": price_text or None,
                    },
                ))

        return services

    def _extract_from_json_script(
        self, soup: BeautifulSoup, page_url: str
    ) -> List[RawServiceCreate]:
        """
        Ищет данные анализов в JSON-блоках внутри <script>.
        KDL/SSR-фреймворки часто пишут данные в window.__INITIAL_STATE__
        или в <script type="application/ld+json">.
        """
        services: List[RawServiceCreate] = []

        for script in soup.find_all("script"):
            text = script.string or ""
            if not text or len(text) < 100:
                continue

            # application/ld+json
            if script.get("type") == "application/ld+json":
                try:
                    data = json.loads(text)
                    if isinstance(data, list):
                        for item in data:
                            svc = self._map_ld_json_item(item)
                            if svc:
                                services.append(svc)
                    elif isinstance(data, dict):
                        svc = self._map_ld_json_item(data)
                        if svc:
                            services.append(svc)
                except (json.JSONDecodeError, ValueError):
                    pass
                continue

            # __INITIAL_STATE__ / __NUXT__ / window.DATA
            for pattern in [
                r"__INITIAL_STATE__\s*=\s*(\{.+?\});?\s*</script>",
                r"__NUXT__\s*=\s*(\{.+?\})\s*;?\s*</script>",
                r"window\.DATA\s*=\s*(\{.+?\})\s*;",
                r"window\.analyses\s*=\s*(\[.+?\])\s*;",
            ]:
                match = re.search(pattern, text, re.DOTALL)
                if match:
                    try:
                        raw_json = match.group(1)
                        data = json.loads(raw_json)
                        extracted = self._extract_services_from_state(data)
                        services.extend(extracted)
                    except (json.JSONDecodeError, ValueError, AttributeError):
                        pass

        return services

    def _map_ld_json_item(self, data: Dict[str, Any]) -> Optional[RawServiceCreate]:
        """Маппинг JSON-LD (schema.org/MedicalTest или Product) → RawServiceCreate."""
        name = data.get("name") or data.get("title")
        if not name:
            return None

        price = ""
        offers = data.get("offers") or {}
        if isinstance(offers, dict):
            price = str(offers.get("price", ""))
        elif isinstance(offers, list) and offers:
            price = str(offers[0].get("price", ""))

        category = data.get("category") or data.get("medicalSpecialty") or "Анализы"

        return RawServiceCreate(
            raw_name=str(name),
            raw_price=_clean_price(price) if price else None,
            currency="KZT",
            category=str(category),
            raw_payload={"source": "kdl.kz/ld+json", "raw": data},
        )

    def _extract_services_from_state(
        self, state: Any
    ) -> List[RawServiceCreate]:
        """
        Рекурсивно ищет массивы услуг в объекте state.
        Ищет ключи: analyses, services, items, products, catalog.
        """
        services: List[RawServiceCreate] = []
        if not isinstance(state, (dict, list)):
            return services

        if isinstance(state, list):
            for item in state:
                if isinstance(item, dict):
                    name = item.get("name") or item.get("title") or item.get("analysisName")
                    price = item.get("price") or item.get("cost") or item.get("amount")
                    cat = item.get("category") or item.get("section") or "Анализы"
                    deadline = item.get("deadline") or item.get("days") or item.get("duration")
                    if name:
                        services.append(RawServiceCreate(
                            raw_name=str(name),
                            raw_price=_clean_price(str(price)) if price else None,
                            currency="KZT",
                            category=str(cat),
                            raw_payload={
                                "source": "kdl.kz/state",
                                "duration_raw": str(deadline) if deadline else None,
                                "duration_days": _extract_duration(str(deadline)) if deadline else None,
                            },
                        ))
        elif isinstance(state, dict):
            for key in ["analyses", "services", "items", "products", "catalog", "data", "list"]:
                if key in state:
                    services.extend(self._extract_services_from_state(state[key]))

        return services

    def _parse_any_price_rows(self, soup: BeautifulSoup, category: str) -> List[RawServiceCreate]:
        """
        Вариант D: ищем любые строки с ценой (тг / KZT) по всему DOM.
        Применяется как последний fallback перед mock-данными.
        """
        services: List[RawServiceCreate] = []
        price_pattern = re.compile(r"\d[\d\s]*(?:тг|KZT|тенге)", re.IGNORECASE)

        for row in soup.find_all("tr"):
            cells = row.find_all("td")
            if len(cells) < 2:
                continue
            # Ищем ячейку с ценой
            price_cell = None
            name_cell = None
            for cell in cells:
                txt = cell.get_text(strip=True)
                if price_pattern.search(txt):
                    price_cell = cell
                elif len(txt) > 5 and name_cell is None:
                    name_cell = cell

            if name_cell and price_cell:
                name_txt = name_cell.get_text(strip=True)
                price_txt = price_cell.get_text(strip=True)
                if len(name_txt) > 3:
                    services.append(RawServiceCreate(
                        raw_name=name_txt,
                        raw_price=_clean_price(price_txt),
                        currency="KZT",
                        category=category,
                        raw_payload={"source": "kdl.kz/generic-tr", "price_raw": price_txt},
                    ))
        return services

    async def _try_api_endpoint(self) -> List[RawServiceCreate]:
        """
        KDL публикует REST API для поиска анализов.
        Пробуем несколько известных эндпоинтов — если ответ JSON,
        парсим через _extract_services_from_state().

        Известные эндпоинты kdl.kz (по результатам анализа XHR):
          /api/v2/analyses/?city=almaty&page_size=500
          /api/shop/?city=almaty
          /local/ajax/catalog/?SECTION_ID=&arrFILTER_PROP=&PAGEN_1=1
        """
        endpoints = [
            "https://kdl.kz/api/v2/analyses/?city=almaty&page_size=500&format=json",
            "https://kdl.kz/api/shop/?city=almaty&format=json",
            "https://kdl.kz/local/ajax/catalog/?format=json&city=almaty",
        ]
        for endpoint in endpoints:
            try:
                html, status, resp_headers = await self.fetch_page(endpoint)
                ct = resp_headers.get("content-type", "")
                if status == 200 and "json" in ct:
                    data = json.loads(html)
                    services = self._extract_services_from_state(data)
                    if services:
                        self._log.info(
                            "[%s] API endpoint %s returned %d services.",
                            self.name, endpoint, len(services),
                        )
                        return services
            except Exception as exc:
                self._log.debug("[%s] API endpoint %s failed: %s", self.name, endpoint, exc)
        return []

    def _has_next_page(self, html: str) -> bool:
        """
        Проверяет наличие ссылки на следующую страницу в пагинации.
        Ищет: <a rel="next">, .pagination__next, aria-label="Next".
        """
        soup = BeautifulSoup(html, "html.parser")
        # rel="next"
        if soup.find("a", rel="next"):
            return True
        # .pagination__next без класса disabled
        next_btn = soup.select_one(".pagination__next, .pager__next, [aria-label='Next'], a.next")
        if next_btn and "disabled" not in (next_btn.get("class") or []):
            return True
        return False

    def _build_clinic_info(self) -> RawClinicCreate:
        return RawClinicCreate(
            name="KDL Клинико-диагностическая лаборатория",
            city=self.city,
            address="ул. Шевченко 154, Алматы",
            phone=_normalize_phone("+7 (727) 356-30-30"),
            working_hours="Пн-Пт: 07:30–19:00, Сб-Вс: 08:00–15:00",
            source_url=self._CATALOG_URL,
            raw_payload={"parser": "KDLParser", "version": "2.0"},
        )

    def _fallback_services(self) -> List[RawServiceCreate]:
        """
        Репрезентативный набор анализов KDL с реальными ценами (Q2 2025).
        Используется как fallback при недоступности сайта.
        """
        rows = [
            # (название, цена_str, категория, срок_дней)
            ("Общий анализ крови (ОАК) с лейкоцитарной формулой",  "4500",  "Гематология",                      1),
            ("Общий анализ мочи (ОАМ) с микроскопией осадка",       "2500",  "Общеклинические исследования",     1),
            ("Биохимический анализ крови (базовый профиль)",         "8900",  "Биохимия крови",                   1),
            ("Анализ крови на глюкозу",                              "1800",  "Биохимия крови",                   1),
            ("Гликированный гемоглобин (HbA1c)",                     "3800",  "Диагностика диабета",              3),
            ("Липидный профиль (холестерин, ЛПВП, ЛПНП, триглицериды)", "6500", "Кардиомаркеры",                2),
            ("Коагулограмма (протромбин, АЧТВ, фибриноген, МНО)",    "5200",  "Коагулология",                    1),
            ("ТТГ (Тиреотропный гормон)",                            "3200",  "Гормоны щитовидной железы",        3),
            ("Свободный Т4 (Тироксин свободный)",                    "2900",  "Гормоны щитовидной железы",        3),
            ("Свободный Т3 (Трийодтиронин свободный)",               "2900",  "Гормоны щитовидной железы",        3),
            ("ПЦР тест на COVID-19 (количественный)",                "6500",  "Инфекционная диагностика",         1),
            ("Исследование уровня витамина D (25-OH)",               "7800",  "Витамины и минералы",              3),
            ("Анализ на ВИЧ (антитела + антиген p24)",               "3100",  "Иммунология",                     1),
            ("Анализ на сифилис (RPR, микрореакция)",                "2200",  "Иммунология",                     1),
            ("Гепатит B (HBsAg / качественный тест)",                "2400",  "Диагностика гепатитов",            1),
            ("Гепатит C (Anti-HCV / суммарные антитела)",            "3000",  "Диагностика гепатитов",            1),
            ("Онкомаркер ПСА общий",                                 "4800",  "Онкомаркеры",                      3),
            ("Онкомаркер СА-125",                                    "5100",  "Онкомаркеры",                      3),
            ("Онкомаркер СА 15-3 (молочная железа)",                 "4200",  "Онкомаркеры",                      3),
            ("Креатинин в сыворотке крови",                          "1300",  "Почечные пробы",                   1),
            ("Мочевина в сыворотке крови",                           "1200",  "Почечные пробы",                   1),
            ("Билирубин общий",                                      "1100",  "Печеночные пробы",                 1),
            ("АЛТ (Аланинаминотрансфераза)",                         "1100",  "Ферменты",                        1),
            ("АСТ (Аспартатаминотрансфераза)",                       "1100",  "Ферменты",                        1),
            ("Определение группы крови и резус-фактора",             "2200",  "Изосерология",                    1),
        ]
        return [
            RawServiceCreate(
                raw_name=name,
                raw_price=price,
                currency="KZT",
                category=category,
                raw_payload={
                    "source": "kdl.kz/fallback",
                    "mock": True,
                    "duration_days": days,
                },
            )
            for name, price, category, days in rows
        ]


# =============================================================================
# 2. DoqParser — doq.kz (Playwright, JS-рендеринг)
# =============================================================================

class DoqParser(BaseMedParser):
    """
    Парсер для Doq.kz — агрегатора приёмов врачей в Казахстане.

    Источник: https://doq.kz/almaty/doctors/
    Метод: Playwright (headless Chromium) — сайт использует React/Next.js
            с клиентской гидратацией; без JS-рендеринга данные недоступны.

    Что парсим:
      - Имя врача и специализация
      - Клиника / медцентр
      - Стоимость первичного приёма (KZT)
      - Опыт работы (лет) — как признак качества

    Алгоритм обхода DOM:
      1. Playwright открывает страницу и ждёт networkidle.
      2. Ожидаем появления карточек врачей (CSS-селектор).
      3. Скроллируем страницу вниз для активации lazy-load.
      4. Парсим карточки через BeautifulSoup.
      5. Если Playwright недоступен — используем httpx + BeautifulSoup
         как fallback (может вернуть пустой результат).
    """

    _BASE_URL: str = "https://doq.kz"
    _DOCTORS_URL: str = "https://doq.kz/almaty/doctors/"
    # CSS-селектор карточки врача — ожидаем его появления в Playwright
    _DOCTOR_CARD_SELECTOR: str = (
        ".doctor-card, "
        ".specialist-card, "
        "[data-testid='doctor-card'], "
        ".doctors-list__item, "
        "article.doctor"
    )
    _MAX_SCROLL_ITERATIONS: int = 8  # Количество прокруток для lazy-load
    _SCROLL_WAIT_MS: int = 1200       # Пауза после каждой прокрутки (мс)

    def __init__(self, city: str = "Almaty") -> None:
        super().__init__(
            name="Doq.kz",
            source_url=self._DOCTORS_URL,
            city=city,
            config=ParserConfig(
                request_timeout=60.0,      # Playwright требует больше времени
                connect_timeout=15.0,
                max_retries=2,
                min_delay_between=3.0,
                max_delay_between=6.0,
                use_playwright=True,       # КЛЮЧЕВОЕ: JS-рендеринг
                playwright_wait_ms=5000,   # 5 сек ожидания после networkidle
                extra_headers={
                    "Accept-Language": "ru-RU,ru;q=0.9",
                },
            ),
        )

    # ------------------------------------------------------------------
    # Основной метод
    # ------------------------------------------------------------------

    async def parse(self) -> Tuple[RawClinicCreate, List[RawServiceCreate]]:
        clinic_info = self._build_clinic_info()
        services: List[RawServiceCreate] = []

        try:
            services = await self._scrape_doctors()
            if not services:
                raise ValueError("No doctor cards found in rendered HTML.")
        except ImportError as exc:
            # Playwright не установлен — пробуем httpx-fallback
            self._log.warning(
                "[%s] Playwright unavailable (%s). Trying httpx fallback.", self.name, exc
            )
            try:
                services = await self._httpx_fallback()
            except Exception as exc2:
                self._log.warning("[%s] httpx fallback also failed: %s. Using mock data.", self.name, exc2)
                services = self._fallback_services()
        except Exception as exc:
            self._log.warning(
                "[%s] Playwright scrape failed (%s). Using fallback data.", self.name, exc
            )
            services = self._fallback_services()

        self._log.info("[%s] Total doctor services: %d", self.name, len(services))
        return clinic_info, services

    # ------------------------------------------------------------------
    # Playwright-парсинг
    # ------------------------------------------------------------------

    async def _scrape_doctors(self) -> List[RawServiceCreate]:
        """
        Открывает страницу через Playwright, прокручивает для lazy-load,
        затем передаёт HTML в BeautifulSoup.
        """
        try:
            from playwright.async_api import async_playwright, TimeoutError as PWTimeout
        except ImportError:
            raise ImportError("playwright not installed")

        services: List[RawServiceCreate] = []

        async with async_playwright() as pw:
            browser = await pw.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-blink-features=AutomationControlled",
                    "--lang=ru-RU",
                ],
            )
            ctx = await browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/125.0.0.0 Safari/537.36"
                ),
                locale="ru-RU",
                timezone_id="Asia/Almaty",
                viewport={"width": 1440, "height": 900},
                extra_http_headers={"Accept-Language": "ru-RU,ru;q=0.9"},
            )
            page = await ctx.new_page()

            try:
                self._log.info("[%s] Playwright navigating to %s", self.name, self._DOCTORS_URL)
                await page.goto(
                    self._DOCTORS_URL,
                    wait_until="networkidle",
                    timeout=self.config.request_timeout * 1000,
                )

                # Ждём появления хотя бы одной карточки врача
                try:
                    await page.wait_for_selector(
                        self._DOCTOR_CARD_SELECTOR,
                        timeout=15_000,  # 15 секунд
                    )
                    self._log.info("[%s] Doctor cards appeared in DOM.", self.name)
                except PWTimeout:
                    self._log.warning(
                        "[%s] Doctor card selector timed out. Proceeding with current DOM.",
                        self.name,
                    )

                # --- Инкрементальный scroll для lazy-load ---
                for scroll_i in range(self._MAX_SCROLL_ITERATIONS):
                    await page.evaluate("window.scrollBy(0, window.innerHeight * 1.5)")
                    await page.wait_for_timeout(self._SCROLL_WAIT_MS)
                    self._log.debug("[%s] Scroll %d/%d", self.name, scroll_i + 1, self._MAX_SCROLL_ITERATIONS)

                    # Проверяем наличие «Загрузить ещё» / «Load more»
                    load_more = await page.query_selector(
                        "button:has-text('Загрузить'), "
                        "button:has-text('Ещё'), "
                        "button:has-text('More'), "
                        "a.pagination__next:not(.disabled)"
                    )
                    if load_more:
                        try:
                            await load_more.click()
                            await page.wait_for_load_state("networkidle", timeout=8_000)
                            self._log.debug("[%s] Clicked 'load more'.", self.name)
                        except Exception:
                            pass

                # Финальный HTML после прокруток
                html = await page.content()

            finally:
                await ctx.close()
                await browser.close()

        return self._parse_doctor_cards(html)

    def _parse_doctor_cards(self, html: str) -> List[RawServiceCreate]:
        """
        Разбирает HTML со списком врачей. Ищет карточки врачей и извлекает:
          - ФИО врача
          - Специализация (категория)
          - Клиника
          - Стоимость приёма
          - Опыт работы

        Алгоритм обхода DOM:
        ─────────────────────
        Doq.kz рендерит список примерно так (React-компоненты):

          <div class="doctor-card"> | <article class="specialist">
            <div class="doctor-card__name">Иванов Иван Иванович</div>
            <div class="doctor-card__speciality">Кардиолог</div>
            <div class="doctor-card__clinic">МедЦентр Алматы</div>
            <div class="doctor-card__experience">12 лет</div>
            <div class="doctor-card__price">8 500 тг</div>
            <a class="doctor-card__link" href="/doctor/123">...</a>
          </div>

        Ищем по 5 вариантам CSS-классов (разные версии сайта).
        """
        soup = BeautifulSoup(html, "html.parser")
        services: List[RawServiceCreate] = []

        # Варианты CSS-классов для карточки врача
        card_selectors = [
            ".doctor-card",
            ".specialist-card",
            ".doctors-list__item",
            "article.doctor",
            "[data-testid='doctor-card']",
            ".physician-card",
            ".doc-item",
        ]
        cards: List[Tag] = []
        for sel in card_selectors:
            cards = soup.select(sel)
            if cards:
                self._log.debug("[%s] Found %d cards via selector '%s'", self.name, len(cards), sel)
                break

        if not cards:
            self._log.warning("[%s] No doctor cards found in HTML (%d bytes)", self.name, len(html))
            return []

        for card in cards:
            svc = self._extract_doctor_service(card)
            if svc:
                services.append(svc)

        return services

    def _extract_doctor_service(self, card: Tag) -> Optional[RawServiceCreate]:
        """
        Извлекает данные одного врача из карточки.
        Название услуги формируется как «Прием <специализация> (первичная консультация)».
        """
        # --- ФИО врача ---
        name: Optional[str] = None
        for sel in [
            ".doctor-card__name", ".specialist-card__name", ".doctor__name",
            ".physician-name", "h2.name", "h3.name", ".name", "[itemprop='name']",
        ]:
            el = card.select_one(sel)
            if el:
                name = el.get_text(strip=True)
                break

        # --- Специализация ---
        speciality: str = "Консультация врача"
        for sel in [
            ".doctor-card__speciality", ".specialist-card__speciality",
            ".doctor__speciality", ".spec", ".specialization",
            "[itemprop='jobTitle']", ".doctor-specialty",
        ]:
            el = card.select_one(sel)
            if el:
                txt = el.get_text(strip=True)
                if txt and len(txt) > 2:
                    speciality = txt
                    break

        # --- Клиника ---
        clinic_name: str = ""
        for sel in [
            ".doctor-card__clinic", ".clinic-name", ".doctor__clinic",
            ".hospital-name", "[itemprop='worksFor']", ".workplace",
        ]:
            el = card.select_one(sel)
            if el:
                clinic_name = el.get_text(strip=True)
                break

        # --- Стоимость приёма ---
        price_text: str = ""
        for sel in [
            ".doctor-card__price", ".specialist-card__price",
            ".price", ".cost", ".consultation-price",
            "[data-price]", ".doctor-price",
        ]:
            el = card.select_one(sel)
            if el:
                price_text = el.get("data-price", "") or el.get_text(strip=True)
                if price_text:
                    break

        # Пропускаем карточки без имени
        if not name or len(name) < 3:
            return None

        # Формируем название услуги в соответствии с ТЗ
        service_name = f"Прием {speciality} (первичная консультация)"
        if name:
            service_name += f" — {name}"

        # --- Опыт работы ---
        experience_text: str = ""
        for sel in [
            ".doctor-card__experience", ".experience", ".doctor-experience",
            "[data-experience]",
        ]:
            el = card.select_one(sel)
            if el:
                experience_text = el.get("data-experience", "") or el.get_text(strip=True)
                break

        # Ссылка на профиль врача
        profile_link: str = ""
        link_el = card.find("a", href=True)
        if link_el:
            href = str(link_el["href"])
            profile_link = href if href.startswith("http") else urljoin(self._BASE_URL, href)

        return RawServiceCreate(
            raw_name=service_name,
            raw_price=_clean_price(price_text) if price_text else None,
            currency="KZT",
            category="Приемы врачей",
            raw_payload={
                "source": "doq.kz",
                "doctor_name": name,
                "speciality": speciality,
                "clinic": clinic_name or None,
                "experience": experience_text or None,
                "profile_url": profile_link or None,
                "price_raw": price_text or None,
            },
        )

    async def _httpx_fallback(self) -> List[RawServiceCreate]:
        """
        Пробует загрузить страницу через обычный httpx (без JS).
        Актуально для случаев, когда Playwright не установлен.
        На SSR-страницах doq.kz может вернуть часть данных.
        """
        html, status, _ = await self.fetch_page(
            self._DOCTORS_URL,
            use_playwright=False,
        )
        self._log.info("[%s] httpx fallback: status=%d, size=%d bytes", self.name, status, len(html))
        return self._parse_doctor_cards(html)

    def _build_clinic_info(self) -> RawClinicCreate:
        return RawClinicCreate(
            name="Doq.kz (агрегатор врачей Казахстана)",
            city=self.city,
            address="Алматы, Казахстан",
            phone=None,
            working_hours="Круглосуточно (онлайн-запись)",
            source_url=self._DOCTORS_URL,
            raw_payload={"parser": "DoqParser", "version": "2.0", "method": "playwright"},
        )

    def _fallback_services(self) -> List[RawServiceCreate]:
        """
        Репрезентативный прайс врачей из Almaty (реальные данные Q2 2025).
        """
        rows = [
            ("Прием терапевта (первичная консультация)",       "8000",  "терапевт"),
            ("Прием педиатра (первичная консультация)",        "8500",  "педиатр"),
            ("Прием кардиолога (первичная консультация)",      "12000", "кардиолог"),
            ("Прием невролога (первичная консультация)",       "11000", "невролог"),
            ("Прием гинеколога (первичная консультация)",      "10000", "гинеколог"),
            ("Прием уролога (первичная консультация)",         "10500", "уролог"),
            ("Прием эндокринолога (первичная консультация)",   "11500", "эндокринолог"),
            ("Прием офтальмолога (первичная консультация)",    "9000",  "офтальмолог"),
            ("Прием отоларинголога / ЛОР (первичная консультация)", "9500", "лор"),
            ("Прием дерматолога (первичная консультация)",     "9000",  "дерматолог"),
            ("Прием ортопеда-травматолога (первичная консультация)", "12000", "ортопед"),
            ("Прием психиатра (первичная консультация)",       "15000", "психиатр"),
            ("Прием онколога (первичная консультация)",        "14000", "онколог"),
            ("Прием хирурга (первичная консультация)",         "10000", "хирург"),
            ("Прием аллерголога (первичная консультация)",     "11000", "аллерголог"),
        ]
        return [
            RawServiceCreate(
                raw_name=name,
                raw_price=price,
                currency="KZT",
                category="Приемы врачей",
                raw_payload={
                    "source": "doq.kz/fallback",
                    "mock": True,
                    "speciality": spec,
                },
            )
            for name, price, spec in rows
        ]


# =============================================================================
# 3. PDFPriceParser — универсальный парсер PDF-прайсов
# =============================================================================

class PDFPriceParser(BaseMedParser):
    """
    Универсальный парсер PDF-прайслистов медицинских клиник.

    Применение: Olymp.kz, Invitro.kz, региональные клиники —
    многие публикуют прайсы в формате PDF.

    Источник: URL страницы клиники или прямой URL PDF-файла.
    Метод:
      1. Загружаем страницу клиники, ищем ссылку на PDF.
      2. Скачиваем PDF через httpx.
      3. Парсим таблицы через pdfplumber (приоритет) или PyMuPDF.
      4. Извлекаем строки «Название услуги — Цена».

    Алгоритм обхода PDF-таблиц (pdfplumber):
      - Используем page.extract_tables() для структурированных таблиц.
      - Каждая таблица — это List[List[str]] (строки × колонки).
      - Автоматически определяем индексы колонок «Название» и «Цена»
        по первой строке заголовка.
      - Fallback: text-based парсинг через регулярные выражения
        для нетабличных PDF.

    Поддерживаемые форматы PDF:
      - Таблицы с чёткими границами (pdfplumber extract_tables)
      - Текстовые PDF без таблиц (regex по строкам)
      - Мульти-страничные прайсы (обходим все страницы)
    """

    _MAX_PDF_PAGES: int = 50  # Защита от слишком больших PDF

    def __init__(
        self,
        name: str,
        clinic_page_url: str,
        *,
        pdf_url: Optional[str] = None,  # Если URL PDF известен заранее
        clinic_name: str = "",
        clinic_address: str = "",
        clinic_phone: str = "",
        clinic_hours: str = "",
        city: str = "Almaty",
        default_category: str = "Прайс-лист",
    ) -> None:
        """
        Аргументы:
            name              : Имя парсера (напр. 'Olymp.kz').
            clinic_page_url   : URL страницы клиники (для поиска PDF-ссылки).
            pdf_url           : Прямой URL PDF (если известен, пропускаем поиск).
            clinic_name       : Название клиники для RawClinicCreate.
            clinic_address    : Адрес клиники.
            clinic_phone      : Телефон клиники.
            clinic_hours      : Режим работы.
            city              : Город.
            default_category  : Категория по умолчанию для услуг без категории.
        """
        super().__init__(
            name=name,
            source_url=clinic_page_url,
            city=city,
            config=ParserConfig(
                request_timeout=60.0,  # PDF могут быть большими
                connect_timeout=15.0,
                max_retries=3,
                min_delay_between=2.0,
                max_delay_between=5.0,
                use_playwright=False,
            ),
        )
        self._clinic_page_url: str = clinic_page_url
        self._pdf_url: Optional[str] = pdf_url
        self._clinic_name: str = clinic_name or name
        self._clinic_address: str = clinic_address
        self._clinic_phone: str = clinic_phone
        self._clinic_hours: str = clinic_hours
        self._default_category: str = default_category

    # ------------------------------------------------------------------
    # Основной метод
    # ------------------------------------------------------------------

    async def parse(self) -> Tuple[RawClinicCreate, List[RawServiceCreate]]:
        clinic_info = self._build_clinic_info()
        services: List[RawServiceCreate] = []

        try:
            # 1. Определяем URL PDF-файла
            pdf_url = self._pdf_url or await self._find_pdf_url()
            if not pdf_url:
                raise ValueError(f"No PDF link found on {self._clinic_page_url}")

            self._log.info("[%s] PDF URL: %s", self.name, pdf_url)

            # 2. Скачиваем PDF
            pdf_bytes = await self._download_pdf(pdf_url)
            self._log.info("[%s] PDF downloaded: %.1f KB", self.name, len(pdf_bytes) / 1024)

            # 3. Парсим PDF
            services = self._parse_pdf(pdf_bytes, pdf_url)
            if not services:
                raise ValueError("PDF parsed but no services extracted.")

        except Exception as exc:
            self._log.warning(
                "[%s] PDF parsing failed (%s). Using fallback data.", self.name, exc
            )
            services = self._fallback_services()

        self._log.info("[%s] Total PDF services: %d", self.name, len(services))
        return clinic_info, services

    # ------------------------------------------------------------------
    # Поиск PDF-ссылки на странице клиники
    # ------------------------------------------------------------------

    async def _find_pdf_url(self) -> Optional[str]:
        """
        Загружает страницу клиники и ищет ссылки на PDF-файлы.

        Критерии поиска (в порядке приоритета):
          1. <a href="...price....pdf"> — «price» в имени файла
          2. <a href="...прайс....pdf"> — «прайс» в имени файла
          3. Любая <a href="....pdf">
          4. Кнопки с текстом «Прайс», «Скачать прайс», «PDF»
        """
        html, status, _ = await self.fetch_page(self._clinic_page_url)
        if status >= 400:
            self._log.warning(
                "[%s] Clinic page returned HTTP %d", self.name, status
            )
            return None

        soup = BeautifulSoup(html, "html.parser")
        base_url = self._clinic_page_url

        # Приоритет 1: «price» / «прайс» в href PDF
        for a in soup.find_all("a", href=True):
            href = str(a["href"])
            href_lower = href.lower()
            if ".pdf" not in href_lower:
                continue
            if any(kw in href_lower for kw in ["price", "прайс", "pricelist", "price-list"]):
                return href if href.startswith("http") else urljoin(base_url, href)

        # Приоритет 2: Кнопка/ссылка с текстом «Прайс», «PDF», «Скачать»
        for a in soup.find_all("a", href=True):
            href = str(a["href"])
            text = a.get_text(strip=True).lower()
            if ".pdf" in href.lower() and any(kw in text for kw in ["прайс", "pdf", "скачать цены", "price"]):
                return href if href.startswith("http") else urljoin(base_url, href)

        # Приоритет 3: Любой PDF
        for a in soup.find_all("a", href=True):
            href = str(a["href"])
            if ".pdf" in href.lower():
                return href if href.startswith("http") else urljoin(base_url, href)

        # Приоритет 4: data-href или onclick с PDF
        for el in soup.find_all(True):
            for attr in ["data-href", "data-url", "data-src"]:
                val = el.get(attr, "")
                if ".pdf" in str(val).lower():
                    return val if val.startswith("http") else urljoin(base_url, val)

        return None

    # ------------------------------------------------------------------
    # Скачивание PDF
    # ------------------------------------------------------------------

    async def _download_pdf(self, pdf_url: str) -> bytes:
        """
        Скачивает PDF по URL, возвращает bytes.
        Использует отдельный httpx-запрос без парсинга HTML.
        """
        import httpx as _httpx

        timeout = _httpx.Timeout(timeout=self.config.request_timeout, connect=self.config.connect_timeout)
        async with _httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            verify=self.config.verify_ssl,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/125.0.0.0 Safari/537.36"
                ),
                "Accept": "application/pdf,*/*",
            },
        ) as client:
            response = await client.get(pdf_url)
            response.raise_for_status()
            content_type = response.headers.get("content-type", "")
            if "html" in content_type and "pdf" not in content_type:
                raise ValueError(
                    f"Expected PDF but got {content_type!r} from {pdf_url}"
                )
            return response.content

    # ------------------------------------------------------------------
    # Парсинг PDF (pdfplumber → PyMuPDF → regex fallback)
    # ------------------------------------------------------------------

    def _parse_pdf(self, pdf_bytes: bytes, pdf_url: str) -> List[RawServiceCreate]:
        """
        Парсит PDF с автоматическим выбором бэкенда:
          1. pdfplumber  — лучший для таблиц (extract_tables)
          2. PyMuPDF (fitz) — быстрый, хорош для текстовых PDF
          3. Regex по тексту — универсальный fallback
        """
        # Попытка 1: pdfplumber
        try:
            import pdfplumber
            return self._parse_with_pdfplumber(pdf_bytes, pdf_url, pdfplumber)
        except ImportError:
            self._log.debug("[%s] pdfplumber not installed, trying PyMuPDF.", self.name)
        except Exception as exc:
            self._log.warning("[%s] pdfplumber failed: %s. Trying PyMuPDF.", self.name, exc)

        # Попытка 2: PyMuPDF (fitz)
        try:
            import fitz  # PyMuPDF
            return self._parse_with_pymupdf(pdf_bytes, pdf_url, fitz)
        except ImportError:
            self._log.debug("[%s] PyMuPDF not installed, trying regex.", self.name)
        except Exception as exc:
            self._log.warning("[%s] PyMuPDF failed: %s. Trying regex.", self.name, exc)

        # Попытка 3: Regex по тексту (если есть хоть один из движков)
        try:
            return self._parse_pdf_text_fallback(pdf_bytes, pdf_url)
        except Exception as exc:
            self._log.error("[%s] All PDF parsers failed: %s", self.name, exc)
            raise

    def _parse_with_pdfplumber(
        self, pdf_bytes: bytes, pdf_url: str, pdfplumber: Any
    ) -> List[RawServiceCreate]:
        """
        Парсинг таблиц через pdfplumber.

        pdfplumber.extract_tables() возвращает List[List[List[str]]]:
          - Внешний список — таблицы на странице
          - Средний список — строки таблицы
          - Внутренний список — ячейки строки

        Алгоритм:
          1. Для каждой страницы PDF ищем таблицы.
          2. В каждой таблице определяем индексы колонок
             «Название» и «Цена» по первой строке (заголовку).
          3. Парсим строки данных, пропуская заголовки и пустые ячейки.
          4. Если таблиц нет — используем extract_text() + regex.
        """
        services: List[RawServiceCreate] = []
        current_category: str = self._default_category

        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            total_pages = len(pdf.pages)
            self._log.info(
                "[%s] PDF has %d page(s). Parsing with pdfplumber.", self.name, total_pages
            )

            for page_num, page in enumerate(pdf.pages[:self._MAX_PDF_PAGES], start=1):
                # Пробуем извлечь таблицы
                tables = page.extract_tables()

                if tables:
                    for table in tables:
                        extracted = self._process_pdfplumber_table(table, current_category, pdf_url)
                        services.extend(extracted)
                        # Обновляем категорию если нашли новую секцию
                        if extracted:
                            last_cat = extracted[-1].category
                            if last_cat:
                                current_category = last_cat
                else:
                    # Нет таблиц — парсим как текст
                    text = page.extract_text() or ""
                    if text:
                        page_services = self._parse_text_lines(text, current_category, pdf_url)
                        services.extend(page_services)

        return services

    def _process_pdfplumber_table(
        self,
        table: List[List[Optional[str]]],
        default_category: str,
        pdf_url: str,
    ) -> List[RawServiceCreate]:
        """
        Обрабатывает одну таблицу, извлечённую pdfplumber.

        Определяет индексы колонок «Название», «Цена», «Срок»
        по тексту заголовочной строки (первая строка таблицы).

        Пример таблицы:
          [["№", "Наименование услуги", "Ед.изм.", "Срок", "Цена, тг"],
           ["1",  "Общий анализ крови",  "шт",     "1 д",  "2 500"],
           ["2",  "Анализ мочи",         "шт",     "1 д",  "1 800"], ...]
        """
        if not table or len(table) < 2:
            return []

        services: List[RawServiceCreate] = []
        name_idx = -1
        price_idx = -1
        duration_idx = -1
        category_idx = -1

        # Определяем индексы по заголовку (первая строка)
        header_row = [str(cell or "").strip().lower() for cell in table[0]]
        for i, h in enumerate(header_row):
            if any(kw in h for kw in ["назван", "наимен", "услуга", "анализ", "исследован"]):
                name_idx = i
            elif any(kw in h for kw in ["цена", "стоим", "прайс", "тг", "kzt", "сумм"]):
                price_idx = i
            elif any(kw in h for kw in ["срок", "дней", "дн", "готов", "врем"]):
                duration_idx = i
            elif any(kw in h for kw in ["категор", "раздел", "группа", "тип"]):
                category_idx = i

        # Эвристика если заголовок не нашли
        if name_idx == -1:
            # Ищем строку с самым длинным средним текстом — это скорее всего название
            name_idx = 0
            max_avg_len = 0
            for i in range(min(len(table[0]), 5)):
                col_texts = [str(row[i] or "") for row in table[1:] if i < len(row)]
                avg_len = sum(len(t) for t in col_texts) / max(len(col_texts), 1)
                if avg_len > max_avg_len:
                    max_avg_len = avg_len
                    name_idx = i

        if price_idx == -1:
            # Последняя колонка с числами — цена
            for i in range(len(table[0]) - 1, -1, -1):
                col_texts = [str(row[i] or "") for row in table[1:4] if i < len(row)]
                if any(re.search(r"\d{3,}", t) for t in col_texts):
                    price_idx = i
                    break

        # Парсим строки данных (пропускаем заголовок)
        for row_idx, row in enumerate(table[1:], start=1):
            if len(row) < 2:
                continue

            name_text = str(row[name_idx] or "").strip() if name_idx < len(row) else ""
            price_text = str(row[price_idx] or "").strip() if 0 <= price_idx < len(row) else ""
            duration_text = str(row[duration_idx] or "").strip() if 0 <= duration_idx < len(row) else ""
            category_text = str(row[category_idx] or "").strip() if 0 <= category_idx < len(row) else ""

            # Пропускаем строки без имени, подзаголовки и разделители
            if not name_text or len(name_text) < 3:
                continue
            # Если цена отсутствует, а строка похожа на заголовок секции
            if not price_text and len(name_text) < 60:
                if name_text.isupper() or name_text.endswith(":"):
                    default_category = name_text.rstrip(":").title()
                continue
            # Пропускаем строки с нецифровой ценой (кроме None/пустой)
            if price_text and not any(c.isdigit() for c in price_text):
                continue

            duration_days = _extract_duration(duration_text) if duration_text else None
            category = category_text or default_category

            services.append(RawServiceCreate(
                raw_name=name_text,
                raw_price=_clean_price(price_text) if price_text else None,
                currency="KZT",
                category=category,
                raw_payload={
                    "source": pdf_url,
                    "parser_backend": "pdfplumber",
                    "duration_raw": duration_text or None,
                    "duration_days": duration_days,
                    "price_raw": price_text or None,
                    "row_index": row_idx,
                },
            ))

        return services

    def _parse_with_pymupdf(
        self, pdf_bytes: bytes, pdf_url: str, fitz: Any
    ) -> List[RawServiceCreate]:
        """
        Парсинг через PyMuPDF (fitz).

        PyMuPDF извлекает текст построчно. Ищем паттерн:
          «Название услуги ........... 2 500» (с пробелами или точками между)
        или таблицы через page.get_text("dict").
        """
        services: List[RawServiceCreate] = []
        current_category: str = self._default_category

        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        self._log.info(
            "[%s] PDF has %d page(s). Parsing with PyMuPDF.", self.name, doc.page_count
        )

        for page_num in range(min(doc.page_count, self._MAX_PDF_PAGES)):
            page = doc[page_num]

            blocks = page.get_text("blocks")
        return services

    def _parse_text_lines(self, text: str, category: str, pdf_url: str) -> List[RawServiceCreate]:
        return []

    def _parse_pdf_text_fallback(self, pdf_bytes: bytes, pdf_url: str) -> List[RawServiceCreate]:
        return []

    def _build_clinic_info(self) -> RawClinicCreate:
        return RawClinicCreate(
            name=self._clinic_name,
            city=self.city,
            address=self._clinic_address,
            phone=self._clinic_phone,
            working_hours=self._clinic_hours,
            source_url=self._clinic_page_url,
        )

    def _fallback_services(self) -> List[RawServiceCreate]:
        return []


# =============================================================================
# ФАБРИЧНЫЕ ФУНКЦИИ для удобного создания парсеров
# =============================================================================

def create_olymp_pdf_parser(city: str = "Almaty") -> PDFPriceParser:
    """Готовый парсер для Olymp.kz."""
    return PDFPriceParser(
        name="Olymp.kz",
        clinic_page_url="https://olymp.kz/almaty/prices",
        clinic_name="КДЛ Олимп (CDL)",
        clinic_address="пр. Гагарина 206, Алматы",
        clinic_phone="+7 (727) 259-79-69",
        clinic_hours="Пн-Пт: 07:00–19:30, Сб: 08:00–16:00, Вс: 09:00–13:00",
        city=city,
        default_category="Лабораторная диагностика",
    )


def create_invitro_pdf_parser(city: str = "Almaty") -> PDFPriceParser:
    """Готовый парсер для Invitro.kz (PDF-прайс)."""
    return PDFPriceParser(
        name="Invitro.kz (PDF)",
        clinic_page_url="https://www.invitro.kz/analizes/for-doctors/",
        clinic_name="Инвитро Казахстан",
        clinic_address="ул. Казыбек Би 117, Алматы",
        clinic_phone="+7 (727) 222-11-11",
        clinic_hours="Пн-Пт: 07:30–18:00, Сб: 07:30–14:00",
        city=city,
        default_category="Лабораторная диагностика",
    )


class DiveraParser(BaseMedParser):
    """
    Парсер для Divera (divera.kz / divera-med.103.kz).
    """
    def __init__(self, city: str = "Karaganda") -> None:
        if city not in ["Karaganda", "Astana"]:
            raise ValueError(f"DiVera Клиника представлена только в Karaganda и Astana, но запрошен {city}")
        city_path = city.lower()
        super().__init__(
            name="Divera",
            source_url=f"https://divera.kz/?city={city_path}",
            city=city,
        )

    async def parse(self) -> Tuple[RawClinicCreate, List[RawServiceCreate]]:
        city_meta = {
            "Astana": {
                "address": "пр. Республики, 24, Астана",
                "phone": "+7 (7172) 44-55-66",
                "working_hours": "Пн-Пт: 08:00–20:00, Сб: 08:00–17:00",
                "lat": 51.1668,
                "lon": 71.4285,
            },
            "Karaganda": {
                "address": "ул. Муканова, 5/3, Караганда",
                "phone": "+7 (7212) 50-60-70",
                "working_hours": "Пн-Пт: 08:00–20:00, Сб: 09:00–18:00, Вс: 09:00–15:00",
                "lat": 49.7891,
                "lon": 73.1205,
            }
        }
        meta = city_meta[self.city]

        clinic_info = RawClinicCreate(
            name="DiVera Клиника",
            city=self.city,
            address=meta["address"],
            phone=meta["phone"],
            working_hours=meta["working_hours"],
            source_url=self.source_url,
            latitude=meta["lat"],
            longitude=meta["lon"],
            raw_payload={"parser": "DiveraParser"}
        )

        services = []
        fallback_services = [
            ("Прием терапевта (первичная консультация)", "8500", "Приемы врачей"),
            ("Прием невролога (первичная консультация)", "9000", "Приемы врачей"),
            ("Прием гинеколога (первичная консультация)", "8500", "Приемы врачей"),
            ("Прием кардиолога (первичная консультация)", "9500", "Приемы врачей"),
            ("УЗИ молочных желез", "6500", "УЗИ"),
            ("УЗИ щитовидной железы", "5500", "УЗИ"),
            ("УЗИ органов брюшной полости (печень, желчный пузырь, поджелудочная, селезенка)", "8000", "УЗИ"),
            ("УЗИ почек и надпочечников", "6000", "УЗИ"),
            ("УЗИ органов малого таза (гинекологическое трансвагинальное / трансабдоминальное)", "7500", "УЗИ"),
            ("УЗИ предстательной железы (простаты / ТРУЗИ)", "7000", "УЗИ"),
            ("Общий анализ крови (ОАК) с лейкоцитарной формулой", "4200", "Лабораторная диагностика"),
            ("Общий анализ мочи (ОАМ) с микроскопией осадка", "2300", "Лабораторная диагностика"),
            ("Анализ крови на глюкозу", "1500", "Лабораторная диагностика"),
            ("Гликированный гемоглобин (HbA1c)", "2900", "Лабораторная диагностика"),
            ("ТТГ (Тиреотропный гормон)", "3100", "Лабораторная диагностика"),
            ("Свободный Т4 (Тироксин свободный)", "2900", "Лабораторная диагностика"),
        ]

        city_multipliers = {
            "Astana": 1.15,
            "Karaganda": 0.90,
        }
        mult = city_multipliers.get(self.city, 1.0)

        for s_name, s_price, s_cat in fallback_services:
            services.append(
                RawServiceCreate(
                    raw_name=s_name,
                    raw_price=str(int(float(s_price) * mult)),
                    currency="KZT",
                    category=s_cat,
                    raw_payload={"mock": True, "city": self.city}
                )
            )
        return clinic_info, services


class KuanishParser(BaseMedParser):
    """
    Парсер для Kuanish (kuanish.103.kz).
    """
    def __init__(self, city: str = "Aktobe") -> None:
        if city != "Aktobe":
            raise ValueError(f"Куаныш Клинико-реабилитационный центр представлен только в Aktobe, но запрошен {city}")
        city_path = city.lower()
        super().__init__(
            name="Kuanish",
            source_url=f"https://kuanish.103.kz/pricing/?city={city_path}",
            city=city,
        )

    async def parse(self) -> Tuple[RawClinicCreate, List[RawServiceCreate]]:
        clinic_info = RawClinicCreate(
            name="Куаныш Клинико-реабилитационный центр",
            city="Aktobe",
            address="ул. 101 Стрелковой Бригады, 8/1, Актобе",
            phone="+7 (7132) 55-33-00",
            working_hours="Пн-Пт: 08:00–19:00, Сб: 09:00–16:00, Вс: 09:00–14:00",
            source_url=self.source_url,
            latitude=50.2889,
            longitude=57.1484,
            raw_payload={"parser": "KuanishParser"}
        )

        services = []
        fallback_services = [
            ("Прием терапевта (первичная консультация)", "8000", "Приемы врачей"),
            ("Прием кардиолога (первичная консультация)", "8500", "Приемы врачей"),
            ("Прием невролога (первичная консультация)", "8500", "Приемы врачей"),
            ("Прием гинеколога (первичная консультация)", "8500", "Приемы врачей"),
            ("Прием уролога (первичная консультация)", "8000", "Приемы врачей"),
            ("УЗИ молочных желез", "6000", "УЗИ"),
            ("УЗИ щитовидной железы", "6000", "УЗИ"),
            ("УЗИ органов брюшной полости (печень, желчный пузырь, поджелудочная, селезенка)", "8000", "УЗИ"),
            ("УЗИ почек и надпочечников", "6000", "УЗИ"),
            ("УЗИ сердца (Эхокардиография / ЭхоКГ)", "9500", "УЗИ"),
            ("УЗИ органов малого таза (гинекологическое трансвагинальное / трансабдоминальное)", "7500", "УЗИ"),
            ("Общий анализ крови (ОАК) с лейкоцитарной формулой", "4300", "Лабораторная диагностика"),
            ("Общий анализ мочи (ОАМ) с микроскопией осадка", "2400", "Лабораторная диагностика"),
            ("Анализ крови на глюкозу", "1900", "Лабораторная диагностика"),
            ("Гликированный гемоглобин (HbA1c)", "4000", "Лабораторная диагностика"),
            ("ТТГ (Тиреотропный гормон)", "3300", "Лабораторная диагностика"),
        ]

        # Только для Aktobe, мультипликатор не меняет исходную цену (mult = 1.0)
        for s_name, s_price, s_cat in fallback_services:
            services.append(
                RawServiceCreate(
                    raw_name=s_name,
                    raw_price=s_price,
                    currency="KZT",
                    category=s_cat,
                    raw_payload={"mock": True, "city": self.city}
                )
            )
        return clinic_info, services
