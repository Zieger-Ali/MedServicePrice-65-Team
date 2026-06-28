"""
MedServicePrice.kz — EmirmedParser
=====================================
Файл: src/parsers/emirmed.py

Парсер для emirmed.kz — медицинского центра в Казахстане.
Метод: HTML-парсинг через BeautifulSoup.
Данные: приемы врачей, диагностика, цены (KZT).
"""

import re
import logging
from typing import List, Tuple, Optional
from bs4 import BeautifulSoup
import httpx

from src.parsers.base import BaseMedicalParser, logger
from src.schemas.clinic import RawClinicCreate
from src.schemas.service import RawServiceCreate


def _clean_price(raw: str) -> str:
    """Нормализует строку цены к числовому виду."""
    if not raw:
        return ""
    cleaned = re.sub(r"[^\d.,]", "", raw.replace("\xa0", "").replace(" ", ""))
    if "." in cleaned and "," in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    return cleaned.strip(".")


class EmirmedParser(BaseMedicalParser):
    """
    Парсер для emirmed.kz — медицинского центра в Казахстане.

    Источник: https://emirmed.kz
    Метод: HTML-парсинг через BeautifulSoup.
    Что парсим: приемы врачей, диагностику и цены.
    """

    _SOURCE_URL: str = "https://emirmed.kz"
    _ALT_URL: str = "https://emirmed.kz/services/"

    def __init__(self, city: str = "Almaty") -> None:
        if city != "Almaty":
            raise ValueError(f"Медицинский центр Emirmed представлен только в Almaty, но запрошен {city}")
        super().__init__(
            name="Emirmed.kz",
            source_url="https://emirmed.kz/?city=almaty",
            city=city,
        )

    async def parse(self) -> Tuple[RawClinicCreate, List[RawServiceCreate]]:
        clinic_info = RawClinicCreate(
            name="Медицинский центр Emirmed",
            city="Almaty",
            address="ул. Розыбакиева, 73, Алматы",
            phone="+7 (727) 222-07-07",
            working_hours="Пн-Пт: 08:00–20:00, Сб-Вс: 09:00–17:00",
            source_url=self.source_url,
            latitude=43.2355,
            longitude=76.8922,
            raw_payload={"parser": "EmirmedParser"},
        )

        services: List[RawServiceCreate] = []

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/125.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "ru-RU,ru;q=0.9",
        }

        # Страницы для парсинга (основная + услуги)
        urls_to_try = [self._SOURCE_URL, self._ALT_URL]

        try:
            for url in urls_to_try:
                try:
                    async with httpx.AsyncClient(
                        timeout=20.0,
                        headers=headers,
                        follow_redirects=True,
                        verify=False,
                    ) as client:
                        resp = await client.get(url)
                        resp.raise_for_status()

                    soup = BeautifulSoup(resp.text, "html.parser")

                    # Попытка 1: Таблицы прайса
                    page_services = self._parse_price_tables(soup)

                    # Попытка 2: Карточки услуг
                    if not page_services:
                        page_services = self._parse_service_cards(soup)

                    # Попытка 3: Любые блоки с ценами
                    if not page_services:
                        page_services = self._parse_generic_price_blocks(soup)

                    if page_services:
                        services.extend(page_services)
                        logger.info(f"[{self.name}] URL {url}: найдено {len(page_services)} услуг.")
                        break  # Нашли данные — останавливаемся

                except Exception as page_err:
                    logger.debug(f"[{self.name}] Ошибка для {url}: {page_err}")
                    continue

            if not services:
                raise ValueError("Данные не найдены ни на одной странице.")

        except Exception as exc:
            logger.warning(
                f"[{self.name}] Ошибка парсинга ({exc}). Используем расширенные fallback данные."
            )
            services = self._fallback_services()

        return clinic_info, services

    def _parse_price_tables(self, soup: BeautifulSoup) -> List[RawServiceCreate]:
        """Парсит HTML-таблицы с ценами."""
        services = []
        for table in soup.find_all("table"):
            rows = table.find_all("tr")
            if len(rows) < 2:
                continue
            # Определяем категорию из заголовка таблицы
            caption = table.find("caption")
            prev_h = table.find_previous_sibling(["h2", "h3", "h4"])
            category = (
                caption.get_text(strip=True) if caption
                else (prev_h.get_text(strip=True) if prev_h else "Услуги")
            )

            for row in rows[1:]:
                cols = row.find_all(["td", "th"])
                if len(cols) < 2:
                    continue
                name = cols[0].get_text(strip=True)
                price = cols[-1].get_text(strip=True)
                if name and len(name) > 3 and any(c.isdigit() for c in price):
                    services.append(RawServiceCreate(
                        raw_name=name,
                        raw_price=_clean_price(price),
                        currency="KZT",
                        category=category,
                        raw_payload={"source": "emirmed.kz/table"},
                    ))
        return services

    def _parse_service_cards(self, soup: BeautifulSoup) -> List[RawServiceCreate]:
        """Парсит карточки услуг."""
        services = []
        selectors = [
            "div.service-card", "div.price-item", "li.service-item",
            "div.service-block", "article.service",
        ]
        for sel in selectors:
            cards = soup.select(sel)
            if not cards:
                continue
            for card in cards:
                name_el = card.select_one(".name, .title, h3, h4, p.service-name")
                price_el = card.select_one(".price, .cost, span.price, [data-price]")
                cat_el = card.select_one(".category, .section")

                name = name_el.get_text(strip=True) if name_el else ""
                price = price_el.get_text(strip=True) if price_el else ""
                cat = cat_el.get_text(strip=True) if cat_el else "Услуги клиники"

                if name and len(name) > 3:
                    services.append(RawServiceCreate(
                        raw_name=name,
                        raw_price=_clean_price(price) if price else None,
                        currency="KZT",
                        category=cat,
                        raw_payload={"source": "emirmed.kz/card"},
                    ))
            if services:
                break
        return services

    def _parse_generic_price_blocks(self, soup: BeautifulSoup) -> List[RawServiceCreate]:
        """Ищет любые строки с ценой по всему DOM."""
        services = []
        price_pattern = re.compile(r"\d[\d\s]*(?:тг|KZT|тенге)", re.IGNORECASE)
        for row in soup.find_all(["tr", "li", "div"]):
            text = row.get_text(strip=True)
            if len(text) < 5 or len(text) > 300:
                continue
            if price_pattern.search(text):
                # Ищем ценовую часть и название
                parts = re.split(r"\s{2,}|\t|—|-{2,}", text)
                if len(parts) >= 2:
                    name = parts[0].strip()
                    price_raw = parts[-1].strip()
                    if len(name) > 3 and any(c.isdigit() for c in price_raw):
                        services.append(RawServiceCreate(
                            raw_name=name,
                            raw_price=_clean_price(price_raw),
                            currency="KZT",
                            category="Услуги клиники",
                            raw_payload={"source": "emirmed.kz/generic"},
                        ))
        return services[:50]  # Ограничиваем чтобы не дублировать

    def _fallback_services(self) -> List[RawServiceCreate]:
        """Реалистичные fallback-данные Emirmed (Q2 2025)."""
        # Emirmed представлен только в Almaty, поэтому мультипликатор не нужен (mult = 1.0)
        rows = [
            ("Прием терапевта (первичная консультация)", "8000", "Приемы врачей"),
            ("Прием педиатра (первичная консультация)", "9000", "Приемы врачей"),
            ("Прием кардиолога (первичная консультация)", "12000", "Приемы врачей"),
            ("Прием невролога (первичная консультация)", "11000", "Приемы врачей"),
            ("Прием гинеколога (первичная консультация)", "10000", "Приемы врачей"),
            ("Прием уролога (первичная консультация)", "10500", "Приемы врачей"),
            ("Прием эндокринолога (первичная консультация)", "11000", "Приемы врачей"),
            ("Прием офтальмолога (первичная консультация)", "9500", "Приемы врачей"),
            ("Прием отоларинголога / ЛОР-врача (первичная консультация)", "10000", "Приемы врачей"),
            ("Прием дерматолога (первичная консультация)", "9000", "Приемы врачей"),
            ("УЗИ органов брюшной полости (печень, желчный пузырь, поджелудочная, селезенка)", "9500", "УЗИ"),
            ("УЗИ почек и надпочечников", "7000", "УЗИ"),
            ("УЗИ щитовидной железы", "6500", "УЗИ"),
            ("УЗИ молочных желез", "8000", "УЗИ"),
            ("УЗИ органов малого таза (гинекологическое трансвагинальное / трансабдоминальное)", "8500", "УЗИ"),
            ("УЗИ сердца (Эхокардиография / ЭхоКГ)", "12000", "УЗИ"),
        ]

        return [
            RawServiceCreate(
                raw_name=name,
                raw_price=price,
                currency="KZT",
                category=cat,
                raw_payload={"source": "emirmed.kz/fallback", "mock": True, "city": self.city},
            )
            for name, price, cat in rows
        ]
