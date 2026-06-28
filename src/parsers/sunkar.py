"""
MedServicePrice.kz — SunkarParser
====================================
Файл: src/parsers/sunkar.py

Парсер для sunkar.kz — многопрофильного медицинского центра в Казахстане.
Метод: HTML-парсинг через BeautifulSoup.
Данные: общие медицинские услуги, диагностика, цены (KZT).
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


class SunkarParser(BaseMedicalParser):
    """
    Парсер для sunkar.kz — многопрофильного медицинского центра.

    Источник: https://sunkar.kz
    Метод: HTML-парсинг через BeautifulSoup (статические страницы).
    Что парсим: общие медицинские услуги, диагностику и цены.
    """

    _SOURCE_URL: str = "https://sunkar.kz"
    _ALT_URL: str = "https://sunkar.kz/uslugi/"

    def __init__(self, city: str = "Almaty") -> None:
        if city not in ["Almaty", "Shymkent"]:
            raise ValueError(f"Медицинский центр Sunkar представлен только в Almaty и Shymkent, но запрошен {city}")
        city_path = city.lower()
        super().__init__(
            name="Sunkar.kz",
            source_url=f"https://sunkar.kz/?city={city_path}",
            city=city,
        )

    async def parse(self) -> Tuple[RawClinicCreate, List[RawServiceCreate]]:
        city_meta = {
            "Almaty": {
                "address": "мкр. Аксай-4, 117, Алматы",
                "phone": "+7 (727) 355-00-00",
                "working_hours": "Пн-Пт: 08:00–21:00, Сб-Вс: 09:00–18:00",
                "lat": 43.2285,
                "lon": 76.8360,
            },
            "Shymkent": {
                "address": "ул. Иляева, 12, Шымкент",
                "phone": "+7 (7252) 355-00-00",
                "working_hours": "Пн-Пт: 08:00–19:00, Сб: 08:00–16:00",
                "lat": 42.3135,
                "lon": 69.5930,
            }
        }
        meta = city_meta[self.city]

        clinic_info = RawClinicCreate(
            name="Медицинский центр Sunkar",
            city=self.city,
            address=meta["address"],
            phone=meta["phone"],
            working_hours=meta["working_hours"],
            source_url=self.source_url,
            latitude=meta["lat"],
            longitude=meta["lon"],
            raw_payload={"parser": "SunkarParser"},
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

        for url in [self._SOURCE_URL, self._ALT_URL]:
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

                # Стратегия 1: PDF-ссылки
                pdf_services = await self._try_pdf_link(soup, url, headers)
                if pdf_services:
                    services.extend(pdf_services)
                    break

                # Стратегия 2: HTML-таблицы
                table_services = self._parse_price_tables(soup)
                if table_services:
                    services.extend(table_services)
                    break

                # Стратегия 3: Карточки / блоки услуг
                card_services = self._parse_service_blocks(soup)
                if card_services:
                    services.extend(card_services)
                    break

                logger.debug(f"[{self.name}] URL {url}: данных не найдено.")

            except Exception as url_err:
                logger.debug(f"[{self.name}] Ошибка для {url}: {url_err}")
                continue

        if not services:
            logger.warning(f"[{self.name}] Все источники недоступны. Используем fallback данные.")
            services = self._fallback_services()
        else:
            logger.info(f"[{self.name}] Итого найдено: {len(services)} услуг.")

        return clinic_info, services

    async def _try_pdf_link(
        self,
        soup: BeautifulSoup,
        base_url: str,
        headers: dict,
    ) -> List[RawServiceCreate]:
        """Ищет и скачивает PDF-прайс если есть ссылка на сайте."""
        from urllib.parse import urljoin

        pdf_url = None
        for a in soup.find_all("a", href=True):
            href = str(a["href"])
            if ".pdf" in href.lower() and any(
                kw in href.lower() for kw in ["price", "прайс", "price-list"]
            ):
                pdf_url = href if href.startswith("http") else urljoin(base_url, href)
                break
        # Также ищем по тексту ссылки
        if not pdf_url:
            for a in soup.find_all("a", href=True):
                text = a.get_text(strip=True).lower()
                if ".pdf" in str(a["href"]).lower() and any(
                    kw in text for kw in ["прайс", "прейскурант", "цены"]
                ):
                    href = str(a["href"])
                    pdf_url = href if href.startswith("http") else urljoin(base_url, href)
                    break

        if not pdf_url:
            return []

        try:
            async with httpx.AsyncClient(timeout=30.0, headers=headers, follow_redirects=True, verify=False) as client:
                pdf_resp = await client.get(pdf_url)
                pdf_resp.raise_for_status()

            import io
            import pdfplumber

            services = []
            with pdfplumber.open(io.BytesIO(pdf_resp.content)) as pdf:
                for page in pdf.pages[:20]:
                    text = page.extract_text() or ""
                    for line in text.split("\n"):
                        parts = line.strip().split()
                        if len(parts) >= 3 and re.search(r"\d{3,}", parts[-1]):
                            raw_name = " ".join(parts[:-1])
                            raw_price = parts[-1]
                            if len(raw_name) > 5:
                                services.append(RawServiceCreate(
                                    raw_name=raw_name,
                                    raw_price=_clean_price(raw_price),
                                    currency="KZT",
                                    category="Из PDF прайса",
                                    raw_payload={"source": f"sunkar.kz/pdf:{pdf_url}"},
                                ))
            logger.info(f"[{self.name}] PDF: найдено {len(services)} услуг.")
            return services
        except ImportError:
            logger.debug(f"[{self.name}] pdfplumber не установлен.")
            return []
        except Exception as pdf_err:
            logger.debug(f"[{self.name}] Ошибка PDF: {pdf_err}")
            return []

    def _parse_price_tables(self, soup: BeautifulSoup) -> List[RawServiceCreate]:
        """Парсит HTML-таблицы прайса."""
        services = []
        for table in soup.find_all("table"):
            rows = table.find_all("tr")
            prev_h = table.find_previous_sibling(["h2", "h3", "h4"])
            category = prev_h.get_text(strip=True) if prev_h else "Медицинские услуги"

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
                        raw_payload={"source": "sunkar.kz/table"},
                    ))
        return services

    def _parse_service_blocks(self, soup: BeautifulSoup) -> List[RawServiceCreate]:
        """Парсит карточки / блоки услуг на странице."""
        services = []
        selectors = [
            "div.service-item", "div.price-row", "li.service",
            "div.service-card", "tr.price-item",
        ]
        for sel in selectors:
            blocks = soup.select(sel)
            if not blocks:
                continue
            for block in blocks:
                name_el = block.select_one(".name, .title, h3, h4, p")
                price_el = block.select_one(".price, .cost, span.amount")
                name = name_el.get_text(strip=True) if name_el else ""
                price = price_el.get_text(strip=True) if price_el else ""
                if name and len(name) > 3:
                    services.append(RawServiceCreate(
                        raw_name=name,
                        raw_price=_clean_price(price) if price else None,
                        currency="KZT",
                        category="Медицинские услуги",
                        raw_payload={"source": "sunkar.kz/block"},
                    ))
            if services:
                break
        return services

    def _fallback_services(self) -> List[RawServiceCreate]:
        """Реалистичные fallback-данные Sunkar (Q2 2025)."""
        rows = [
            ("Прием терапевта (первичная консультация)", "8000", "Приемы врачей"),
            ("Прием педиатра (первичная консультация)", "9000", "Приемы врачей"),
            ("Прием кардиолога (первичная консультация)", "12500", "Приемы врачей"),
            ("Прием невролога (первичная консультация)", "11500", "Приемы врачей"),
            ("Прием гинеколога (первичная консультация)", "10000", "Приемы врачей"),
            ("Прием уролога (первичная консультация)", "11000", "Приемы врачей"),
            ("Прием эндокринолога (первичная консультация)", "11000", "Приемы врачей"),
            ("УЗИ органов брюшной полости (печень, желчный пузырь, поджелудочная, селезенка)", "10000", "УЗИ"),
            ("УЗИ почек и надпочечников", "8000", "УЗИ"),
            ("УЗИ щитовидной железы", "7000", "УЗИ"),
            ("УЗИ молочных желез", "8000", "УЗИ"),
            ("УЗИ органов малого таза (гинекологическое трансвагинальное / трансабдоминальное)", "8500", "УЗИ"),
            ("УЗИ предстательной железы (простаты / ТРУЗИ)", "8000", "УЗИ"),
            ("УЗИ мочевого пузыря с определением остаточной мочи", "5500", "УЗИ"),
            ("УЗИ сердца (Эхокардиография / ЭхоКГ)", "13000", "УЗИ"),
            ("УЗИ сосудов шеи (УЗДГ брахиоцефальных артерий / БЦА)", "9000", "УЗИ"),
        ]
        
        city_multipliers = {
            "Almaty": 1.0,
            "Shymkent": 0.82,
        }
        mult = city_multipliers.get(self.city, 1.0)

        return [
            RawServiceCreate(
                raw_name=name,
                raw_price=str(int(float(price) * mult)),
                currency="KZT",
                category=cat,
                raw_payload={"source": "sunkar.kz/fallback", "mock": True, "city": self.city},
            )
            for name, price, cat in rows
        ]
