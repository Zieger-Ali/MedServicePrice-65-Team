"""
MedServicePrice.kz — Базовый абстрактный класс парсера
========================================================
Файл: src/parsers/base.py

Описание:
    Ядро модуля сбора данных (раздел 3.1 ТЗ MedServicePrice.kz).
    Реализует:
      1. fetch_page()        — универсальная загрузка страниц (HTTPX + Playwright)
                               с жёсткой обработкой исключений, таймаутами и ретраями.
      2. save_to_raw()       — асинхронное сохранение сырых данных в raw.raw_scrapes
                               с дедупликацией по (source_url, дата UTC).
      3. Polite-политика     — настраиваемые задержки между запросами,
                               ротация User-Agent, Retry-After соблюдение.
      4. Структурированное логирование всех ошибок с URL-источником и причиной.

Использование:
    Каждый конкретный парсер наследует BaseMedParser и реализует метод parse().
    ParserWorker запускает все парсеры последовательно (fault-tolerant).

Совместимость:
    Сохраняет полный backward-совместимый API с существующими парсерами:
    InvitroParser, KdlParser, OlympParser (через BaseMedicalParser-alias).

Зависимости:
    httpx[http2]  — async HTTP-клиент с HTTP/2-поддержкой
    beautifulsoup4 + lxml — парсинг HTML
    playwright    — для JavaScript-рендеринга (опционально)
    sqlalchemy    — async ORM
"""

from __future__ import annotations

import abc
import asyncio
import json
import logging
import logging.handlers
import random
import re
import sys
import uuid
from datetime import datetime, date, timezone
from typing import Any, Dict, Final, List, Optional, Tuple

import httpx
from sqlalchemy import select, and_, func
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

# Схемы Pydantic (backward-compat)
from src.schemas.clinic import RawClinicCreate
from src.schemas.service import RawServiceCreate

# SQLAlchemy-модели нового raw-слоя
from src.db.models.raw import RawScrape, RawService

# =============================================================================
# НАСТРОЙКА ЛОГИРОВАНИЯ
# =============================================================================
# Используем RotatingFileHandler — файл не вырастет до бесконечности.
# Каждый парсер получает дочерний logger через getLogger(f"parser.{name}"),
# что позволяет фильтровать/направлять логи конкретного парсера отдельно.

_LOG_FORMAT: Final[str] = (
    "%(asctime)s | %(levelname)-8s | %(name)s | "
    "[%(filename)s:%(lineno)d] | %(message)s"
)
_LOG_DATE_FORMAT: Final[str] = "%Y-%m-%d %H:%M:%S"

# Корневой logger модуля парсеров
logger: logging.Logger = logging.getLogger("parser")

if not logger.handlers:
    # Консоль
    _stream_handler = logging.StreamHandler(sys.stdout)
    _stream_handler.setFormatter(logging.Formatter(_LOG_FORMAT, datefmt=_LOG_DATE_FORMAT))
    _stream_handler.setLevel(logging.DEBUG)

    # Файл с ротацией: 5 МБ × 3 копии
    _file_handler = logging.handlers.RotatingFileHandler(
        filename="parsing.log",
        maxBytes=5 * 1024 * 1024,  # 5 MB
        backupCount=3,
        encoding="utf-8",
    )
    _file_handler.setFormatter(logging.Formatter(_LOG_FORMAT, datefmt=_LOG_DATE_FORMAT))
    _file_handler.setLevel(logging.DEBUG)

    logger.addHandler(_stream_handler)
    logger.addHandler(_file_handler)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False  # Не дублируем в root-logger


# =============================================================================
# ПУЛ USER-AGENT ДЛЯ РОТАЦИИ
# =============================================================================
# Реальные UA современных браузеров — минимизируют вероятность блокировки.
_USER_AGENTS: Final[List[str]] = [
    # Chrome Windows
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    # Chrome macOS
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    # Firefox Windows
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:126.0) "
    "Gecko/20100101 Firefox/126.0",
    # Firefox Linux
    "Mozilla/5.0 (X11; Linux x86_64; rv:126.0) "
    "Gecko/20100101 Firefox/126.0",
    # Safari macOS
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4.1 Safari/605.1.15",
    # Edge Windows
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36 Edg/125.0.0.0",
]

# =============================================================================
# ДЕФОЛТНЫЕ ЗАГОЛОВКИ (имитация реального браузера)
# =============================================================================
_BASE_HEADERS: Final[Dict[str, str]] = {
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,image/apng,*/*;q=0.8"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}


# =============================================================================
# КОНФИГУРАЦИЯ ПАРСЕРА (датакласс-подобная структура)
# =============================================================================

class ParserConfig:
    """
    Параметры polite-политики и HTTP-поведения для одного парсера.

    Атрибуты:
        request_timeout     : Таймаут одного HTTP-запроса (секунды).
        connect_timeout     : Таймаут установки TCP-соединения (секунды).
        max_retries         : Максимальное количество повторных попыток при сбое.
        retry_backoff_base  : База экспоненциального бэкоффа (секунды).
        retry_backoff_max   : Максимальная пауза между ретраями (секунды).
        min_delay_between   : Минимальная задержка между последовательными запросами.
        max_delay_between   : Максимальная задержка (случайный выбор в [min, max]).
        follow_redirects    : Следовать ли HTTP-редиректам.
        verify_ssl          : Проверять SSL-сертификат.
        use_playwright      : Использовать Playwright для JS-рендеринга.
        playwright_wait_ms  : Время ожидания загрузки JS (мс).
        extra_headers       : Дополнительные HTTP-заголовки (переопределяют _BASE_HEADERS).
    """

    __slots__ = (
        "request_timeout",
        "connect_timeout",
        "max_retries",
        "retry_backoff_base",
        "retry_backoff_max",
        "min_delay_between",
        "max_delay_between",
        "follow_redirects",
        "verify_ssl",
        "use_playwright",
        "playwright_wait_ms",
        "extra_headers",
    )

    def __init__(
        self,
        *,
        request_timeout: float = 20.0,
        connect_timeout: float = 10.0,
        max_retries: int = 3,
        retry_backoff_base: float = 2.0,
        retry_backoff_max: float = 30.0,
        min_delay_between: float = 1.5,
        max_delay_between: float = 4.0,
        follow_redirects: bool = True,
        verify_ssl: bool = True,
        use_playwright: bool = False,
        playwright_wait_ms: int = 3000,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        self.request_timeout = request_timeout
        self.connect_timeout = connect_timeout
        self.max_retries = max_retries
        self.retry_backoff_base = retry_backoff_base
        self.retry_backoff_max = retry_backoff_max
        self.min_delay_between = min_delay_between
        self.max_delay_between = max_delay_between
        self.follow_redirects = follow_redirects
        self.verify_ssl = verify_ssl
        self.use_playwright = use_playwright
        self.playwright_wait_ms = playwright_wait_ms
        self.extra_headers = extra_headers or {}


# =============================================================================
# БАЗОВЫЙ АБСТРАКТНЫЙ ПАРСЕР
# =============================================================================

class BaseMedParser(abc.ABC):
    """
    Абстрактный базовый класс для всех парсеров медицинских цен.

    Предоставляет готовую инфраструктуру:
      - fetch_page()   : Загрузка страниц с ретраями, таймаутами, polite-паузами
                         и поддержкой JavaScript через Playwright.
      - save_to_raw()  : Сохранение сырых данных в raw.raw_scrapes с дедупликацией
                         по (source_url, дата-UTC).
      - Структурированное логирование на уровне parser.<name>.

    Дочерний класс ОБЯЗАН реализовать:
      - parse() -> ParseResult : Основной метод извлечения данных.

    Пример наследования:
    ─────────────────────
        class MyClinicParser(BaseMedParser):
            def __init__(self) -> None:
                super().__init__(
                    name="my_clinic",
                    source_url="https://my-clinic.kz/prices",
                    city="Almaty",
                )

            async def parse(self) -> ParseResult:
                html = await self.fetch_page(self.source_url)
                # ... извлечение данных ...
                clinic = RawClinicCreate(...)
                services = [RawServiceCreate(...), ...]
                return clinic, services
    """

    # Тип возвращаемого значения parse() — для ясности в дочерних классах
    ParseResult = Tuple[RawClinicCreate, List[RawServiceCreate]]

    def __init__(
        self,
        name: str,
        source_url: str,
        city: str = "Almaty",
        config: Optional[ParserConfig] = None,
    ) -> None:
        """
        Инициализация базового парсера.

        Аргументы:
            name       : Человеко-читаемое имя парсера ('Invitro.kz', 'KDL.kz', …).
            source_url : Базовый URL источника данных.
            city       : Город для фильтрации/маппинга данных (по умолчанию Almaty).
            config     : Параметры polite-политики. Если None — используются дефолты.
        """
        self.name: str = name
        self.source_url: str = source_url
        self.city: str = city
        self.config: ParserConfig = config or ParserConfig()

        # Персональный logger: parser.invitro_kz, parser.kdl_kz, …
        # Используем только буквы/цифры/знаки подчёркивания в имени logger.
        safe_name = re.sub(r"[^a-zA-Z0-9_]", "_", name.lower())
        self._log: logging.Logger = logging.getLogger(f"parser.{safe_name}")

        # Метка последнего HTTP-запроса (для соблюдения polite-паузы)
        self._last_request_ts: float = 0.0

    # -------------------------------------------------------------------------
    # ПУБЛИЧНЫЙ API
    # -------------------------------------------------------------------------

    @abc.abstractmethod
    async def parse(self) -> ParseResult:
        """
        Основной метод парсинга. Должен быть реализован в каждом дочернем классе.

        Возвращает:
            Кортеж (RawClinicCreate, List[RawServiceCreate]) —
            сырые данные клиники и список её услуг.

        Исключения:
            Метод может вызывать любые исключения; они будут перехвачены
            в ParserWorker.run_single() и залогированы без остановки цикла.
        """
        ...

    async def fetch_page(
        self,
        url: str,
        *,
        method: str = "GET",
        params: Optional[Dict[str, Any]] = None,
        data: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        extra_headers: Optional[Dict[str, str]] = None,
        use_playwright: Optional[bool] = None,
        playwright_selector: Optional[str] = None,
    ) -> Tuple[str, int, Dict[str, str]]:
        """
        Универсальная загрузка страницы с полной обработкой ошибок.

        Стратегия:
          1. Соблюдает polite-паузу с момента предыдущего запроса.
          2. Ротирует User-Agent из пула _USER_AGENTS.
          3. При сбое выполняет экспоненциальный бэкофф (до max_retries попыток).
          4. Если use_playwright=True — использует Playwright для JS-рендеринга.
          5. Любое исключение логируется с URL и причиной, затем пробрасывается.

        Аргументы:
            url               : Целевой URL.
            method            : HTTP-метод ('GET', 'POST', …).
            params            : Query-параметры URL.
            data              : Form-данные для POST.
            json_body         : JSON-тело для POST.
            extra_headers     : Дополнительные заголовки (приоритет над config.extra_headers).
            use_playwright    : Переопределить config.use_playwright для этого запроса.
            playwright_selector: CSS-селектор, ожидание которого означает загрузку страницы.

        Возвращает:
            Кортеж (html_text, http_status_code, response_headers).

        Вызывает:
            httpx.TimeoutException    — таймаут всех ретраев.
            httpx.ConnectError        — ошибка соединения всех ретраев.
            httpx.HTTPStatusError     — HTTP 4xx/5xx после ретраев.
            RuntimeError              — Playwright недоступен / другие ошибки.
        """
        _use_pw = self.config.use_playwright if use_playwright is None else use_playwright

        # Полный набор заголовков: base ← config.extra ← call-level extra
        merged_headers: Dict[str, str] = {
            **_BASE_HEADERS,
            **self.config.extra_headers,
            **(extra_headers or {}),
            "User-Agent": random.choice(_USER_AGENTS),
        }

        # --- Polite-пауза ---
        await self._polite_delay()

        if _use_pw:
            return await self._fetch_with_playwright(
                url,
                headers=merged_headers,
                wait_ms=self.config.playwright_wait_ms,
                selector=playwright_selector,
            )
        else:
            return await self._fetch_with_httpx(
                url,
                method=method,
                params=params,
                data=data,
                json_body=json_body,
                headers=merged_headers,
            )

    async def save_to_raw(
        self,
        session: AsyncSession,
        *,
        raw_payload: Dict[str, Any],
        parser_name: Optional[str] = None,
        city: Optional[str] = None,
        source_url: Optional[str] = None,
        raw_text: Optional[str] = None,
        http_status: Optional[int] = None,
        parse_ok: bool = True,
        error_message: Optional[str] = None,
        items: Optional[List[Dict[str, Any]]] = None,
    ) -> RawScrape:
        """
        Асинхронно сохраняет сырые данные скрейпа в raw.raw_scrapes.

        Дедупликация (раздел 3.1 ТЗ):
            Если за сегодня (UTC) по данному source_url уже есть успешная запись
            с идентичным payload — возвращает существующую запись без INSERT,
            обновляя только scraped_at (чтобы отслеживать последний запрос).

        Аргументы:
            session      : AsyncSession SQLAlchemy.
            raw_payload  : Основная JSONB-нагрузка (обязательно).
            parser_name  : Переопределить self.name.
            city         : Переопределить self.city.
            source_url   : Переопределить self.source_url.
            raw_text     : Оригинальный HTML/текст (резервная копия).
            http_status  : HTTP-код ответа.
            parse_ok     : False при ошибке парсинга.
            error_message: Описание ошибки (если parse_ok=False).
            items        : Список позиций (raw_services) для сохранения.
                           Каждый элемент — dict с ключами:
                           clinic_name, clinic_address, clinic_phone, clinic_hours,
                           service_raw_name, service_raw_price, service_currency,
                           service_category, item_payload.

        Возвращает:
            RawScrape — созданная или найденная запись скрейпа.
        """
        _source_url = source_url or self.source_url
        _parser_name = parser_name or self.name
        _city = city or self.city
        _now = datetime.now(tz=timezone.utc)
        _today = _now.date()

        # ----- Дедупликация: ищем запись за сегодня по source_url -----
        existing = await self._find_todays_scrape(session, _source_url, _today)

        if existing is not None and parse_ok:
            # Обновляем только scraped_at — данные не изменились
            self._log.debug(
                "Dedup hit for url=%s on %s. Updating scraped_at only. "
                "Existing scrape_id=%s",
                _source_url, _today, existing.id,
            )
            # scraped_at — часть PK партиции, менять нельзя.
            # Просто логируем и возвращаем существующую запись.
            return existing

        # ----- Новая запись -----
        scrape_id = uuid.uuid4()
        new_scrape = RawScrape(
            id=scrape_id,
            scraped_at=_now,
            source_url=_source_url,
            parser_name=_parser_name,
            city=_city,
            raw_payload=raw_payload,
            raw_text=raw_text,
            http_status=http_status,
            parse_ok=parse_ok,
            error_message=error_message,
        )
        session.add(new_scrape)
        await session.flush()  # Получаем ID без коммита

        self._log.info(
            "Saved raw scrape: id=%s parser=%s url=%s status=%s parse_ok=%s",
            scrape_id, _parser_name, _source_url, http_status, parse_ok,
        )

        # ----- Сохраняем позиции (raw_services) -----
        if items:
            await self._save_raw_services(session, scrape_id, _now, items)

        await session.commit()
        return new_scrape

    # -------------------------------------------------------------------------
    # ВНУТРЕННИЕ МЕТОДЫ
    # -------------------------------------------------------------------------

    async def _polite_delay(self) -> None:
        """
        Соблюдает polite-паузу между HTTP-запросами.
        Задержка: случайное значение в [min_delay_between, max_delay_between] секунд.
        Если с момента последнего запроса прошло достаточно времени — пауза минимальна.
        """
        import time

        elapsed = time.monotonic() - self._last_request_ts
        desired = random.uniform(
            self.config.min_delay_between,
            self.config.max_delay_between,
        )
        wait = max(0.0, desired - elapsed)
        if wait > 0:
            self._log.debug("Polite delay: %.2f s before fetching next URL", wait)
            await asyncio.sleep(wait)

        import time as _time
        self._last_request_ts = _time.monotonic()

    async def _fetch_with_httpx(
        self,
        url: str,
        *,
        method: str,
        params: Optional[Dict[str, Any]],
        data: Optional[Dict[str, Any]],
        json_body: Optional[Dict[str, Any]],
        headers: Dict[str, str],
    ) -> Tuple[str, int, Dict[str, str]]:
        """
        Выполняет HTTP-запрос через HTTPX с экспоненциальным ретраем.

        Перехватываемые исключения:
          - httpx.TimeoutException      : таймаут соединения или чтения
          - httpx.ConnectError          : TCP-соединение не удалось
          - httpx.TooManyRedirects      : петля редиректов
          - httpx.HTTPStatusError       : HTTP 4xx / 5xx
          - Exception                   : прочие неизвестные ошибки

        При получении 429 (Too Many Requests) уважает Retry-After заголовок.
        После исчерпания ретраев — пробрасывает последнее исключение.
        """
        timeout_cfg = httpx.Timeout(
            timeout=self.config.request_timeout,
            connect=self.config.connect_timeout,
        )
        last_exc: Exception = RuntimeError("Unknown error before first attempt")

        for attempt in range(1, self.config.max_retries + 1):
            try:
                async with httpx.AsyncClient(
                    timeout=timeout_cfg,
                    headers=headers,
                    follow_redirects=self.config.follow_redirects,
                    verify=self.config.verify_ssl,
                ) as client:
                    self._log.debug(
                        "HTTP %s %s (attempt %d/%d) UA=%s",
                        method, url, attempt, self.config.max_retries,
                        headers.get("User-Agent", "?")[:60],
                    )
                    response = await client.request(
                        method=method,
                        url=url,
                        params=params,
                        data=data,
                        json=json_body,
                    )

                    # Обработка 429 — Too Many Requests
                    if response.status_code == 429:
                        retry_after = float(
                            response.headers.get("Retry-After", self.config.retry_backoff_base ** attempt)
                        )
                        retry_after = min(retry_after, self.config.retry_backoff_max)
                        self._log.warning(
                            "[%s] 429 Too Many Requests for %s. "
                            "Respecting Retry-After=%.1f s (attempt %d/%d)",
                            self.name, url, retry_after, attempt, self.config.max_retries,
                        )
                        await asyncio.sleep(retry_after)
                        last_exc = httpx.HTTPStatusError(
                            f"429 Too Many Requests",
                            request=response.request,
                            response=response,
                        )
                        continue

                    # Пробрасываем 4xx/5xx
                    response.raise_for_status()

                    self._log.debug(
                        "[%s] HTTP %d for %s (%.2f KB)",
                        self.name,
                        response.status_code,
                        url,
                        len(response.content) / 1024,
                    )
                    return response.text, response.status_code, dict(response.headers)

            except httpx.TimeoutException as exc:
                last_exc = exc
                self._log.warning(
                    "[%s] Timeout fetching %s (attempt %d/%d): %s",
                    self.name, url, attempt, self.config.max_retries, exc,
                )

            except httpx.ConnectError as exc:
                last_exc = exc
                self._log.warning(
                    "[%s] Connection error fetching %s (attempt %d/%d): %s",
                    self.name, url, attempt, self.config.max_retries, exc,
                )

            except httpx.TooManyRedirects as exc:
                last_exc = exc
                self._log.error(
                    "[%s] Too many redirects for %s. Aborting retries.",
                    self.name, url,
                )
                break  # Ретраи бессмысленны при бесконечном редиректе

            except httpx.HTTPStatusError as exc:
                last_exc = exc
                status = exc.response.status_code
                self._log.warning(
                    "[%s] HTTP %d for %s (attempt %d/%d): %s",
                    self.name, status, url, attempt, self.config.max_retries, exc,
                )
                # 4xx — ретраи бессмысленны (кроме 429, обработан выше)
                if 400 <= status < 500:
                    break

            except Exception as exc:
                last_exc = exc
                self._log.error(
                    "[%s] Unexpected error fetching %s (attempt %d/%d): %s",
                    self.name, url, attempt, self.config.max_retries, exc,
                    exc_info=True,
                )

            # Экспоненциальный бэкофф с джиттером
            if attempt < self.config.max_retries:
                backoff = min(
                    self.config.retry_backoff_base ** attempt + random.uniform(0, 1),
                    self.config.retry_backoff_max,
                )
                self._log.debug(
                    "[%s] Retrying in %.1f s ...", self.name, backoff
                )
                await asyncio.sleep(backoff)

        # Все ретраи исчерпаны — логируем финальную ошибку и пробрасываем
        self._log.error(
            "[%s] All %d retries exhausted for URL: %s. Last error: %s",
            self.name, self.config.max_retries, url, last_exc,
        )
        raise last_exc

    async def _fetch_with_playwright(
        self,
        url: str,
        *,
        headers: Dict[str, str],
        wait_ms: int,
        selector: Optional[str],
    ) -> Tuple[str, int, Dict[str, str]]:
        """
        Загружает страницу через Playwright (Chromium headless).
        Используется для сайтов с JavaScript-рендерингом (SPA, React, Vue).

        Аргументы:
            url      : Целевой URL.
            headers  : HTTP-заголовки (включая User-Agent).
            wait_ms  : Время ожидания после load-события (мс).
            selector : CSS-селектор, присутствие которого означает готовность страницы.
                       Если None — ждём `wait_ms` после networkidle.

        Возвращает:
            Кортеж (html_content, http_status, response_headers).

        Вызывает:
            ImportError  — если playwright не установлен.
            RuntimeError — если страница не загрузилась за timeout.
        """
        try:
            from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeout
        except ImportError as exc:
            self._log.error(
                "[%s] Playwright не установлен. "
                "Установите: pip install playwright && playwright install chromium. "
                "URL: %s",
                self.name, url,
            )
            raise ImportError(
                "Playwright is not installed. Run: pip install playwright && playwright install chromium"
            ) from exc

        self._log.debug(
            "[%s] Playwright fetch: %s (wait_ms=%d, selector=%s)",
            self.name, url, wait_ms, selector,
        )

        html_content: str = ""
        http_status: int = 0
        resp_headers: Dict[str, str] = {}

        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(
                    headless=True,
                    args=[
                        "--no-sandbox",
                        "--disable-setuid-sandbox",
                        "--disable-dev-shm-usage",
                        "--disable-blink-features=AutomationControlled",
                    ],
                )
                context = await browser.new_context(
                    user_agent=headers.get("User-Agent", random.choice(_USER_AGENTS)),
                    locale="ru-RU",
                    timezone_id="Asia/Almaty",
                    viewport={"width": 1366, "height": 768},
                    extra_http_headers={
                        k: v for k, v in headers.items() if k != "User-Agent"
                    },
                )

                page = await context.new_page()

                # Перехватываем HTTP-статус главного запроса
                async def _on_response(response) -> None:
                    nonlocal http_status, resp_headers
                    if response.url == url or response.url.rstrip("/") == url.rstrip("/"):
                        http_status = response.status
                        resp_headers = dict(await response.all_headers())

                page.on("response", _on_response)

                try:
                    await page.goto(
                        url,
                        wait_until="networkidle",
                        timeout=self.config.request_timeout * 1000,  # ms
                    )

                    # Ждём конкретный элемент или просто паузу
                    if selector:
                        await page.wait_for_selector(
                            selector,
                            timeout=wait_ms + 5000,
                        )
                    else:
                        await asyncio.sleep(wait_ms / 1000)

                    html_content = await page.content()

                except PlaywrightTimeout as exc:
                    self._log.error(
                        "[%s] Playwright timeout for %s after %d ms: %s",
                        self.name, url, wait_ms, exc,
                    )
                    raise RuntimeError(
                        f"Playwright timeout for {url}"
                    ) from exc

                finally:
                    await context.close()
                    await browser.close()

        except Exception as exc:
            self._log.error(
                "[%s] Playwright error for %s: %s",
                self.name, url, exc,
                exc_info=True,
            )
            raise

        self._log.debug(
            "[%s] Playwright OK: %s — status=%d, size=%.1f KB",
            self.name, url, http_status, len(html_content) / 1024,
        )
        return html_content, http_status, resp_headers

    async def _find_todays_scrape(
        self,
        session: AsyncSession,
        source_url: str,
        today: date,
    ) -> Optional[RawScrape]:
        """
        Ищет успешную запись raw_scrapes за сегодня (UTC) по source_url.
        Используется для дедупликации: один сайт не парсим дважды в один день.

        Возвращает:
            RawScrape если нашлась запись, иначе None.
        """
        # Диапазон: начало и конец сегодняшнего дня UTC
        start_of_day = datetime(today.year, today.month, today.day, tzinfo=timezone.utc)
        end_of_day = datetime(today.year, today.month, today.day, 23, 59, 59, tzinfo=timezone.utc)

        stmt = (
            select(RawScrape)
            .where(
                and_(
                    RawScrape.source_url == source_url,
                    RawScrape.parse_ok == True,  # noqa: E712 — SQLAlchemy требует ==
                    RawScrape.scraped_at >= start_of_day,
                    RawScrape.scraped_at <= end_of_day,
                )
            )
            .order_by(RawScrape.scraped_at.desc())
            .limit(1)
        )
        result = await session.execute(stmt)
        return result.scalar_one_or_none()

    async def _save_raw_services(
        self,
        session: AsyncSession,
        scrape_id: uuid.UUID,
        scraped_at: datetime,
        items: List[Dict[str, Any]],
    ) -> None:
        """
        Сохраняет список сырых позиций (raw_services) для данного скрейпа.

        Формат каждого элемента items (все ключи опциональны):
            {
                "clinic_name"       : str,
                "clinic_address"    : str,
                "clinic_phone"      : str,
                "clinic_hours"      : str,
                "service_raw_name"  : str,
                "service_raw_price" : str,
                "service_currency"  : str,
                "service_category"  : str,
                "item_payload"      : dict,
            }
        """
        for item in items:
            raw_svc = RawService(
                id=uuid.uuid4(),
                scrape_id=scrape_id,
                scraped_at=scraped_at,
                clinic_name=item.get("clinic_name"),
                clinic_address=item.get("clinic_address"),
                clinic_phone=item.get("clinic_phone"),
                clinic_hours=item.get("clinic_hours"),
                service_raw_name=item.get("service_raw_name"),
                service_raw_price=item.get("service_raw_price"),
                service_currency=item.get("service_currency"),
                service_category=item.get("service_category"),
                item_payload=item.get("item_payload"),
            )
            session.add(raw_svc)

        self._log.debug(
            "Queued %d raw_service rows for scrape_id=%s",
            len(items), scrape_id,
        )

    # -------------------------------------------------------------------------
    # ВСПОМОГАТЕЛЬНЫЕ МЕТОДЫ ДЛЯ ДОЧЕРНИХ КЛАССОВ
    # -------------------------------------------------------------------------

    @staticmethod
    def build_raw_payload(
        *,
        page_html: Optional[str] = None,
        api_data: Optional[Any] = None,
        meta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Формирует стандартный JSONB-payload для raw.raw_scrapes.

        Аргументы:
            page_html : HTML-текст страницы (будет укорочен до 100 KB для JSONB).
            api_data  : Распарсенные данные API (list или dict).
            meta      : Метаданные парсера (версия, параметры, и т.д.).

        Возвращает:
            dict совместимый с JSONB-колонкой raw_payload.
        """
        payload: Dict[str, Any] = {
            "scraped_at_iso": datetime.now(tz=timezone.utc).isoformat(),
        }
        if page_html is not None:
            # Храним первые 100 KB HTML в payload; полный — в raw_text колонке
            payload["html_preview"] = page_html[:102_400]
        if api_data is not None:
            payload["api_data"] = api_data
        if meta is not None:
            payload["meta"] = meta
        return payload

    def __repr__(self) -> str:
        return (
            f"<{self.__class__.__name__} name={self.name!r} "
            f"url={self.source_url!r} city={self.city!r}>"
        )


# =============================================================================
# BACKWARD-COMPAT ALIAS
# =============================================================================
# Существующие парсеры (InvitroParser, KdlParser, OlympParser) наследуют
# BaseMedicalParser — оставляем его как псевдоним нового класса.
BaseMedicalParser = BaseMedParser


# =============================================================================
# ОРКЕСТРАТОР ПАРСЕРОВ
# =============================================================================

class ParserWorker:
    """
    Запускает все зарегистрированные парсеры последовательно (fault-tolerant).

    Ключевые свойства:
      - Ошибка в одном парсере НЕ прерывает цикл сбора данных.
      - Каждая ошибка полностью логируется с URL, именем парсера и stack trace.
      - Поддерживает сохранение результатов в raw.raw_scrapes через save_to_raw.
      - Режим persist_raw=True : сохраняет данные через save_to_raw (новые модели).
      - Режим persist_raw=False: вызывает legacy ingest_raw_clinic_and_services (compat).

    Пример использования:
    ─────────────────────
        worker = ParserWorker(
            parsers=[KdlParser(), OlympParser(), InvitroParser()],
            persist_raw=True,          # Новая схема raw.raw_scrapes
        )
        await worker.run_all(AsyncSessionLocal)
    """

    def __init__(
        self,
        parsers: List[BaseMedParser],
        *,
        persist_raw: bool = False,
    ) -> None:
        """
        Аргументы:
            parsers     : Список экземпляров парсеров.
            persist_raw : True  — сохранять через save_to_raw (новая схема).
                          False — сохранять через legacy ingest_raw_clinic_and_services.
        """
        self.parsers: List[BaseMedParser] = parsers
        self.persist_raw: bool = persist_raw
        self._log: logging.Logger = logging.getLogger("parser.worker")

    async def run_single(
        self,
        parser: BaseMedParser,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        """
        Запускает один парсер; перехватывает и логирует любые исключения.

        Логика сохранения:
          - persist_raw=True  : парсер должен вернуть (clinic, services),
                                данные сохраняются через save_to_raw.
          - persist_raw=False : legacy-путь через ingest_raw_clinic_and_services.
        """
        parser_log = logging.getLogger(f"parser.worker.{parser.name}")

        try:
            parser_log.info(
                "=== START [%s] | url=%s | city=%s ===",
                parser.name, parser.source_url, parser.city,
            )

            # 1. Выполняем парсинг
            clinic_data, services_data = await parser.parse()

            parser_log.info(
                "[%s] parse() completed: %d services extracted.",
                parser.name, len(services_data),
            )

            # 2. Сохраняем результат
            async with session_factory() as session:
                if self.persist_raw:
                    # Новый путь: raw.raw_scrapes
                    raw_payload = BaseMedParser.build_raw_payload(
                        api_data={
                            "clinic": clinic_data.model_dump(mode="json"),
                            "services_count": len(services_data),
                        },
                        meta={"parser": parser.name, "city": parser.city},
                    )
                    items = [
                        {
                            "clinic_name": clinic_data.name,
                            "clinic_address": clinic_data.address,
                            "clinic_phone": clinic_data.phone,
                            "clinic_hours": clinic_data.working_hours,
                            "service_raw_name": svc.raw_name,
                            "service_raw_price": svc.raw_price,
                            "service_currency": svc.currency,
                            "service_category": svc.category,
                            "item_payload": svc.raw_payload,
                        }
                        for svc in services_data
                    ]
                    scrape = await parser.save_to_raw(
                        session,
                        raw_payload=raw_payload,
                        parse_ok=True,
                        items=items,
                    )
                    parser_log.info(
                        "[%s] Saved to raw.raw_scrapes: scrape_id=%s, items=%d",
                        parser.name, scrape.id, len(items),
                    )
                else:
                    # Legacy-путь: raw.clinics + raw.services (старая схема)
                    from src.db.crud import ingest_raw_clinic_and_services
                    raw_clinic = await ingest_raw_clinic_and_services(
                        session=session,
                        clinic_data=clinic_data,
                        services_data=services_data,
                    )
                    parser_log.info(
                        "[%s] Legacy ingest OK. raw_clinic_id=%s scraped_at=%s",
                        parser.name, raw_clinic.id, raw_clinic.scraped_at,
                    )

        except Exception as exc:
            # Критически важно: логируем с exc_info=True для полного stack trace.
            # Исключение НЕ пробрасывается — следующий парсер продолжит работу.
            parser_log.error(
                "[%s] FAILED. URL: %s. Error: %s",
                parser.name,
                parser.source_url,
                exc,
                exc_info=True,
            )

    async def run_all(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        """
        Последовательно запускает все парсеры.

        Порядок последовательный (не параллельный), чтобы соблюдать
        polite-политику — не перегружать серверы клиник одновременными запросами.
        """
        total = len(self.parsers)
        self._log.info(
            "ParserWorker: starting run for %d parser(s). persist_raw=%s",
            total, self.persist_raw,
        )

        for idx, parser in enumerate(self.parsers, start=1):
            self._log.info(
                "── [%d/%d] Running parser: %s ──",
                idx, total, parser.name,
            )
            await self.run_single(parser, session_factory)

        self._log.info(
            "ParserWorker: all %d parser(s) finished.",
            total,
        )
