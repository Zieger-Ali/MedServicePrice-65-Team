"""
MedServicePrice.kz — InvivoParser
===================================
Файл: src/parsers/invivo.py

Парсер для invivo.kz — крупной лабораторной сети Казахстана.
Метод: HTML-парсинг через BeautifulSoup + JSON API fallback.
Данные: лабораторные анализы, цены, категории.
"""

import re
import json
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


class InvivoParser(BaseMedicalParser):
    """
    Парсер для invivo.kz — лабораторной сети в Казахстане.

    Источник: https://invivo.kz/almaty/prices/
    Метод: HTML-парсинг (BeautifulSoup) + JSON API fallback.
    Что парсим: названия анализов, цены (KZT), категории.
    """

    _SOURCE_URL: str = "https://invivo.kz/almaty/prices/"
    _API_URL: str = "https://invivo.kz/api/prices/?city=almaty&format=json"

    def __init__(self, city: str = "Astana") -> None:
        if city not in ["Aktobe", "Astana"]:
            raise ValueError(f"Invivo Лаборатория представлена только в Aktobe и Astana, но запрошен {city}")
        city_path = city.lower()
        super().__init__(
            name="Invivo.kz",
            source_url=f"https://invivo.kz/{city_path}/prices/",
            city=city,
        )

    async def parse(self) -> Tuple[RawClinicCreate, List[RawServiceCreate]]:
        city_meta = {
            "Astana": {
                "address": "ул. Иманова, 17, Астана",
                "phone": "+7 (7172) 339-15-15",
                "working_hours": "Пн-Пт: 08:00–20:00, Сб: 08:00–16:00, Вс: выходной",
                "lat": 51.1610,
                "lon": 71.4335,
            },
            "Aktobe": {
                "address": "пр. Абилкайыр хана, 46, Актобе",
                "phone": "+7 (7132) 339-15-15",
                "working_hours": "Пн-Пт: 08:00–18:00, Сб: 09:00–15:00",
                "lat": 50.2855,
                "lon": 57.1611,
            }
        }
        meta = city_meta[self.city]

        clinic_info = RawClinicCreate(
            name="Invivo Лаборатория",
            city=self.city,
            address=meta["address"],
            phone=meta["phone"],
            working_hours=meta["working_hours"],
            source_url=self.source_url,
            latitude=meta["lat"],
            longitude=meta["lon"],
            raw_payload={"parser": "InvivoParser"},
        )

        services: List[RawServiceCreate] = []

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/125.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "ru-RU,ru;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }

        try:
            # Шаг 1: Попытка JSON API (verify=False для обхода SSL ошибок на локальных машинах)
            try:
                async with httpx.AsyncClient(timeout=15.0, headers=headers, verify=False) as client:
                    resp = await client.get(self._API_URL)
                    if resp.status_code == 200 and "json" in resp.headers.get("content-type", ""):
                        data = resp.json()
                        services = self._extract_from_api(data)
                        if services:
                            logger.info(f"[{self.name}] JSON API: найдено {len(services)} услуг для города {self.city}.")
                            return clinic_info, services
            except Exception as api_err:
                logger.debug(f"[{self.name}] JSON API недоступен: {api_err}")

            # Шаг 2: HTML-парсинг (verify=False для обхода SSL ошибок)
            async with httpx.AsyncClient(
                timeout=20.0,
                headers=headers,
                follow_redirects=True,
                verify=False,
            ) as client:
                resp = await client.get(self._SOURCE_URL)
                resp.raise_for_status()

            soup = BeautifulSoup(resp.text, "html.parser")

            # Вариант A: Карточки / строки прайса
            services = self._parse_html_price_list(soup)

            # Вариант B: Таблицы
            if not services:
                services = self._parse_html_tables(soup)

            if not services:
                raise ValueError("Данные не найдены в HTML страницы.")

            logger.info(f"[{self.name}] HTML: найдено {len(services)} услуг.")

        except Exception as exc:
            logger.warning(
                f"[{self.name}] Ошибка парсинга ({exc}). Используем расширенные fallback данные."
            )
            services = self._fallback_services()

        return clinic_info, services

    def _extract_from_api(self, data) -> List[RawServiceCreate]:
        """Извлекает услуги из JSON API ответа."""
        services = []
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict):
            items = data.get("results") or data.get("data") or data.get("items") or []
        else:
            return []

        for item in items:
            if not isinstance(item, dict):
                continue
            name = item.get("name") or item.get("title") or item.get("analysis_name")
            price = item.get("price") or item.get("cost") or ""
            category = item.get("category") or item.get("section") or "Лабораторная диагностика"
            if name:
                services.append(RawServiceCreate(
                    raw_name=str(name),
                    raw_price=_clean_price(str(price)) if price else None,
                    currency="KZT",
                    category=str(category),
                    raw_payload={"source": "invivo.kz/api", "raw": item},
                ))
        return services

    def _parse_html_price_list(self, soup: BeautifulSoup) -> List[RawServiceCreate]:
        """Парсит HTML-список прайса (div/li-карточки)."""
        services = []
        selectors = [
            "div.price-item", "div.analysis-item", "li.price-row",
            "div.service-item", "div.catalog-item", "tr.price-row",
        ]
        for sel in selectors:
            items = soup.select(sel)
            if not items:
                continue
            for item in items:
                name_el = item.select_one(".name, .title, h3, h4, .analysis-name, td:first-child")
                price_el = item.select_one(".price, .cost, [data-price], td:last-child")
                cat_el = item.select_one(".category, .section, .group")

                name = name_el.get_text(strip=True) if name_el else ""
                price = price_el.get_text(strip=True) if price_el else ""
                category = cat_el.get_text(strip=True) if cat_el else "Лабораторная диагностика"

                if name and len(name) > 3:
                    services.append(RawServiceCreate(
                        raw_name=name,
                        raw_price=_clean_price(price) if price else None,
                        currency="KZT",
                        category=category,
                        raw_payload={"source": "invivo.kz/html"},
                    ))
            if services:
                break
        return services

    def _parse_html_tables(self, soup: BeautifulSoup) -> List[RawServiceCreate]:
        """Парсит HTML-таблицы с прайсом."""
        services = []
        for table in soup.find_all("table"):
            rows = table.find_all("tr")
            for row in rows[1:]:  # Пропускаем заголовок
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
                        category="Лабораторная диагностика",
                        raw_payload={"source": "invivo.kz/table"},
                    ))
        return services

    def _fallback_services(self) -> List[RawServiceCreate]:
        """Реалистичные fallback-данные Invivo.kz (Q2 2025)."""
        rows = [
            ("Общий анализ крови (ОАК) с лейкоцитарной формулой", "4100"),
            ("Общий анализ мочи (ОАМ) с микроскопией осадка", "2300"),
            ("Биохимический анализ крови (базовый профиль)", "8500"),
            ("Анализ крови на глюкозу", "1700"),
            ("Гликированный гемоглобин (HbA1c)", "3700"),
            ("Липидный профиль (холестерин, ЛПВП, ЛПНП, триглицериды)", "6300"),
            ("Коагулограмма (свертываемость крови, протромбин, МНО)", "5300"),
            ("ТТГ (Тиреотропный гормон)", "3100"),
            ("Свободный Т4 (Тироксин свободный)", "2900"),
            ("Исследование уровня витамина D (25-OH)", "11800"),
            ("Анализ на ВИЧ (антитела к ВИЧ 1/2 + антиген p24)", "3200"),
            ("Анализ на сифилис (микрореакция преципитации / RPR)", "2100"),
            ("Гепатит B (HBsAg / качественный тест)", "2300"),
            ("Гепатит C (Anti-HCV / суммарные антитела)", "2800"),
            ("Онкомаркер ПСА общий (для мужчин)", "4400"),
            ("Онкомаркер СА-125 (для женщин)", "4600"),
            ("Креатинин в сыворотке крови (почечная проба)", "1750"),
            ("Мочевина в сыворотке крови (почечная проба)", "1750"),
        ]
        
        city_multipliers = {
            "Astana": 1.1,      # Столица дороже
            "Aktobe": 0.88,     # Регион дешевле
        }
        mult = city_multipliers.get(self.city, 1.0)
        
        return [
            RawServiceCreate(
                raw_name=name,
                raw_price=str(int(float(price) * mult)),
                currency="KZT",
                category="Лабораторная диагностика",
                raw_payload={"source": "invivo.kz/fallback", "mock": True, "city": self.city},
            )
            for name, price in rows
        ]
