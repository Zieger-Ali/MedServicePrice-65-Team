"""
MedServicePrice.kz — FastAPI Backend Application
==================================================
Файл: src/api/main.py

Описание:
    Реализует REST API для агрегатора медицинских цен MedServicePrice.kz.
    Соответствует разделам 3.3 и 3.4 ТЗ.

    Возможности бэкенда:
      1. CORS-middleware для поддержки интеграции с Flutter и Web-клиентами.
      2. Dependency Injection для подключения к PostgreSQL через SQLAlchemy AsyncSession.
      3. Оптимизированные эндпоинты автодополнения, расширенного поиска с фильтрацией,
         просмотра цен в клиниках, истории изменений цен и сравнительного анализа.
"""

import uuid
from decimal import Decimal
from datetime import datetime, timedelta
from typing import List, Optional, Dict, Any

from fastapi import FastAPI, Depends, HTTPException, Query, status, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field, ConfigDict, EmailStr
from sqlalchemy import select, and_, or_, func
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from jose import JWTError, jwt
    from passlib.context import CryptContext
    _AUTH_AVAILABLE = True
except ImportError:
    _AUTH_AVAILABLE = False

from src.db.session import get_db
from src.db.models.normalized import Clinic, Service, ServiceCatalog
from src.schemas.service import ServiceResponse
from src.schemas.clinic import ClinicResponse

# =============================================================================
# ИНИЦИАЛИЗАЦИЯ ПРИЛОЖЕНИЯ
# =============================================================================

app = FastAPI(
    title="MedServicePrice.kz API",
    description="Бэкенд-сервис агрегатора медицинских услуг и цен",
    version="1.0.0",
)

# Настройка CORS для Flutter-клиента и веб-панелей
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# =============================================================================
# КОНФИГУРАЦИЯ АВТОРИЗАЦИИ (JWT + bcrypt, MVP in-memory store)
# =============================================================================

SECRET_KEY = "medserviceprice-hackaton-secret-2026"
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24  # 24 часа

if _AUTH_AVAILABLE:
    _pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# In-memory хранилище пользователей для MVP хакатона
# Структура: { email: { "id": str, "name": str, "email": str, "hashed_password": str,
#              "saved_count": int, "search_count": int, "compare_count": int } }
_users_db: Dict[str, Dict] = {}
_tokens_db: Dict[str, str] = {}  # token -> email


def _hash_password(password: str) -> str:
    if _AUTH_AVAILABLE:
        return _pwd_context.hash(password)
    return password  # fallback (не для продакшена)


def _verify_password(plain: str, hashed: str) -> bool:
    if _AUTH_AVAILABLE:
        try:
            return _pwd_context.verify(plain, hashed)
        except Exception:
            return plain == hashed
    return plain == hashed


def _create_token(email: str) -> str:
    if _AUTH_AVAILABLE:
        expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
        return jwt.encode({"sub": email, "exp": expire}, SECRET_KEY, algorithm=ALGORITHM)
    import secrets
    token = secrets.token_hex(32)
    _tokens_db[token] = email
    return token


def _get_email_from_token(token: str) -> Optional[str]:
    if _AUTH_AVAILABLE:
        try:
            payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
            return payload.get("sub")
        except Exception:
            return None
    return _tokens_db.get(token)


_security = HTTPBearer(auto_error=False)


# =============================================================================
# ДОПОЛНИТЕЛЬНЫЕ PYDANTIC СХЕМЫ (v2)
# =============================================================================

class AutocompleteItem(BaseModel):
    """Элемент автодополнения из справочника услуг."""
    id: uuid.UUID
    name: str
    category: str

    model_config = ConfigDict(from_attributes=True)


class AutocompleteResponse(BaseModel):
    """Список результатов автодополнения."""
    query: str
    results: List[AutocompleteItem]


class ServiceWithClinicResponse(ServiceResponse):
    """Услуга с вложенной информацией о клинике."""
    clinic: ClinicResponse

    model_config = ConfigDict(from_attributes=True)


class ClinicDetailResponse(ClinicResponse):
    """Детальная информация о клинике с её актуальными услугами."""
    services: List[ServiceResponse] = []

    model_config = ConfigDict(from_attributes=True)


class HistoryEntry(BaseModel):
    """Запись истории цены услуги."""
    price_kzt: Decimal
    currency: str
    parsed_at: datetime
    is_active: bool

    model_config = ConfigDict(from_attributes=True)


class HistoryResponse(BaseModel):
    """История изменения цены конкретной услуги в конкретной клинике."""
    raw_name: str
    norm_name: Optional[str] = None
    clinic_id: uuid.UUID
    clinic_name: str
    history: List[HistoryEntry]


class CompareClinicPrice(BaseModel):
    """Цена услуги в рамках сравнения клиник."""
    service_id: uuid.UUID
    raw_name: str
    norm_name: Optional[str] = None
    price_kzt: Optional[Decimal] = None
    currency: str

    model_config = ConfigDict(from_attributes=True)


class CompareClinicEntry(BaseModel):
    """Сводные цены для одной клиники."""
    clinic_id: uuid.UUID
    clinic_name: str
    city: str
    services: List[CompareClinicPrice]


class CompareResponse(BaseModel):
    """Сводные цены сравнения медицинских услуг."""
    compared_services: List[str]
    clinics: List[CompareClinicEntry]


# =============================================================================
# МАРШРУТЫ API (GET /api/v1/...)
# =============================================================================

@app.get(
    "/api/v1/search/autocomplete",
    response_model=AutocompleteResponse,
    summary="Быстрый поиск (автодополнение)",
    description="Поиск совпадений по эталонному справочнику нормализованных медицинских услуг.",
)
async def autocomplete(
    q: str = Query(..., min_length=2, description="Поисковый запрос (минимум 2 символа)"),
    db: AsyncSession = Depends(get_db),
):
    # Используем name_lower для быстрого ILIKE-поиска (покрывается GIN pg_trgm индексом)
    q_clean = q.lower().strip()
    stmt = (
        select(ServiceCatalog)
        .where(
            or_(
                ServiceCatalog.name_lower.ilike(f"%{q_clean}%"),
                ServiceCatalog.name.ilike(f"%{q}%"),
                ServiceCatalog.name.ilike(f"%{q_clean}%"),
            )
        )
        .limit(10)
    )
    result = await db.execute(stmt)
    items = result.scalars().all()

    return AutocompleteResponse(
        query=q,
        results=[
            AutocompleteItem(
                id=item.id,
                name=item.name,
                category=str(item.category),
            )
            for item in items
        ],
    )


@app.get(
    "/api/v1/search",
    response_model=List[ServiceWithClinicResponse],
    summary="Основная поикова выдача",
    description="Поиск цен на услуги с фильтрацией по городу, категории и цене.",
)
async def search_services(
    q: Optional[str] = Query(None, description="Поиск по названию услуги (оригинальному или нормализованному)"),
    city: Optional[str] = Query(None, description="Фильтр по городу клиники"),
    category: Optional[str] = Query(None, description="Фильтр по категории медицинских услуг"),
    min_price: Optional[Decimal] = Query(None, ge=0, description="Минимальная цена (KZT)"),
    max_price: Optional[Decimal] = Query(None, ge=0, description="Максимальная цена (KZT)"),
    sort_by: str = Query("price_asc", description="Сортировка результатов: price_asc, price_desc, date_desc"),
    limit: int = Query(100, ge=1, le=200, description="Количество возвращаемых записей"),
    offset: int = Query(0, ge=0, description="Смещение для пагинации"),
    db: AsyncSession = Depends(get_db),
):
    # Строим асинхронный запрос
    stmt = select(Service).join(Clinic).where(Service.is_active == True).options(selectinload(Service.clinic))  # noqa: E712

    # Фильтры
    if city:
        stmt = stmt.where(Clinic.city.ilike(city.strip()))
    if category:
        stmt = stmt.where(Service.category == category.strip())
    if min_price is not None:
        stmt = stmt.where(Service.price_kzt >= min_price)
    if max_price is not None:
        stmt = stmt.where(Service.price_kzt <= max_price)

    # Полнотекстовый/подстрочный поиск
    if q:
        q_clean = q.lower().strip()
        stmt = stmt.where(
            or_(
                Service.norm_name_lower.ilike(f"%{q_clean}%"),
                Service.raw_name.ilike(f"%{q}%"),
                Service.raw_name.ilike(f"%{q_clean}%"),
            )
        )

    # Сортировка
    if sort_by == "price_asc":
        stmt = stmt.order_by(Service.price_kzt.asc())
    elif sort_by == "price_desc":
        stmt = stmt.order_by(Service.price_kzt.desc())
    elif sort_by == "date_desc":
        stmt = stmt.order_by(Service.parsed_at.desc())
    else:
        stmt = stmt.order_by(Service.price_kzt.asc())

    # Пагинация
    stmt = stmt.limit(limit).offset(offset)

    result = await db.execute(stmt)
    services = result.scalars().all()

    # Загружаем связанные клиники (предотвращает N+1)
    response_items = []
    for svc in services:
        clinic = svc.clinic
        response_items.append(
            ServiceWithClinicResponse(
                id=svc.id,
                clinic_id=svc.clinic_id,
                raw_name=svc.raw_name,
                norm_name=svc.norm_name,
                category=svc.category,
                price_kzt=svc.price_kzt,
                currency=svc.currency,
                duration_days=svc.duration_days,
                parsed_at=svc.parsed_at,
                is_active=svc.is_active,
                created_at=svc.created_at,
                clinic=ClinicResponse.model_validate(clinic),
            )
        )

    return response_items


@app.get(
    "/api/v1/clinics/{clinic_id}",
    response_model=ClinicDetailResponse,
    summary="Карточка клиники",
    description="Возвращает информацию о клинике и список её актуальных медицинских предложений.",
)
async def get_clinic(
    clinic_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
):
    # Ищем клинику
    clinic_stmt = select(Clinic).where(Clinic.id == clinic_id)
    clinic_res = await db.execute(clinic_stmt)
    clinic = clinic_res.scalar_one_or_none()

    if not clinic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Клиника с ID {clinic_id} не найдена.",
        )

    # Извлекаем все активные предложения этой клиники
    services_stmt = (
        select(Service)
        .where(Service.clinic_id == clinic_id, Service.is_active == True)  # noqa: E712
        .order_by(Service.price_kzt.asc())
    )
    services_res = await db.execute(services_stmt)
    services = list(services_res.scalars().all())

    return ClinicDetailResponse(
        id=clinic.id,
        name=clinic.name,
        city=clinic.city,
        address=clinic.address,
        phone=clinic.phone,
        working_hours=clinic.working_hours,
        source_url=clinic.source_url,
        latitude=clinic.latitude,
        longitude=clinic.longitude,
        created_at=clinic.created_at,
        updated_at=clinic.updated_at,
        services=[ServiceResponse.model_validate(s) for s in services],
    )


@app.get(
    "/api/v1/services/{service_id}/history",
    response_model=HistoryResponse,
    summary="История изменения цены",
    description="Возвращает архивные и актуальные цены на данную услугу в конкретной клинике.",
)
async def get_service_price_history(
    service_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
):
    # 1. Находим исходную услугу
    svc_stmt = select(Service).join(Clinic).where(Service.id == service_id).options(selectinload(Service.clinic))
    svc_res = await db.execute(svc_stmt)
    target_service = svc_res.scalar_one_or_none()

    if not target_service:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Услуга с ID {service_id} не найдена.",
        )

    # 2. Выбираем всю историю по этой услуге в этой же клинике
    #    (связываем по clinic_id и точному совпадению raw_name)
    history_stmt = (
        select(Service)
        .where(
            Service.clinic_id == target_service.clinic_id,
            Service.raw_name == target_service.raw_name,
        )
        .order_by(Service.parsed_at.desc())
    )
    history_res = await db.execute(history_stmt)
    history_items = history_res.scalars().all()

    return HistoryResponse(
        raw_name=target_service.raw_name,
        norm_name=target_service.norm_name,
        clinic_id=target_service.clinic_id,
        clinic_name=target_service.clinic.name,
        history=[
            HistoryEntry(
                price_kzt=item.price_kzt if item.price_kzt is not None else Decimal("0.00"),
                currency=item.currency,
                parsed_at=item.parsed_at,
                is_active=item.is_active,
            )
            for item in history_items
        ],
    )


@app.get(
    "/api/v1/compare",
    response_model=CompareResponse,
    summary="Сравнение цен",
    description="Принимает массив ID услуг и возвращает сравнительную таблицу цен по клиникам.",
)
async def compare_services(
    service_ids: List[uuid.UUID] = Query(..., description="Массив идентификаторов услуг для сравнения"),
    db: AsyncSession = Depends(get_db),
):
    if not service_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Необходимо указать хотя бы один ID услуги в параметре service_ids.",
        )

    # 1. Загружаем выбранные услуги и их клиники
    stmt = select(Service).join(Clinic).where(Service.id.in_(service_ids)).options(selectinload(Service.clinic))
    res = await db.execute(stmt)
    services = res.scalars().all()

    if not services:
        return CompareResponse(compared_services=[], clinics=[])

    # 2. Собираем список уникальных названий для колонок
    service_names_set = set()
    for s in services:
        name = s.norm_name or s.raw_name
        service_names_set.add(name)
    compared_services = sorted(list(service_names_set))

    # 3. Группируем по клиникам
    clinics_map: Dict[uuid.UUID, Clinic] = {}
    prices_map: Dict[uuid.UUID, List[CompareClinicPrice]] = {}

    for s in services:
        clinic = s.clinic
        clinics_map[clinic.id] = clinic

        if clinic.id not in prices_map:
            prices_map[clinic.id] = []

        prices_map[clinic.id].append(
            CompareClinicPrice(
                service_id=s.id,
                raw_name=s.raw_name,
                norm_name=s.norm_name,
                price_kzt=s.price_kzt,
                currency=s.currency,
            )
        )

    # 4. Формируем сводный ответ
    clinic_entries = []
    for clinic_id, clinic in clinics_map.items():
        clinic_entries.append(
            CompareClinicEntry(
                clinic_id=clinic.id,
                clinic_name=clinic.name,
                city=clinic.city,
                services=prices_map[clinic_id],
            )
        )

    return CompareResponse(
        compared_services=compared_services,
        clinics=clinic_entries,
    )


# =============================================================================
# АВТОРИЗАЦИЯ — PYDANTIC СХЕМЫ
# =============================================================================

class UserRegisterRequest(BaseModel):
    """Данные для регистрации нового пользователя."""
    name: str = Field(..., min_length=2, max_length=100, description="Имя пользователя")
    email: str = Field(..., description="Email адрес")
    password: str = Field(..., min_length=6, description="Пароль (минимум 6 символов)")


class UserLoginRequest(BaseModel):
    """Данные для входа."""
    email: str
    password: str


class AuthResponse(BaseModel):
    """Ответ после успешной авторизации."""
    access_token: str
    token_type: str = "bearer"
    user: Dict[str, Any]


class UserProfileResponse(BaseModel):
    """Профиль пользователя."""
    id: str
    name: str
    email: str
    saved_count: int = 0
    search_count: int = 0
    compare_count: int = 0


# =============================================================================
# АВТОРИЗАЦИЯ — РОУТЫ /api/v1/auth/...
# =============================================================================

@app.post(
    "/api/v1/auth/register",
    response_model=AuthResponse,
    summary="Регистрация",
    description="Регистрация нового пользователя. Возвращает JWT-токен.",
    tags=["auth"],
)
async def register(body: UserRegisterRequest):
    email = body.email.lower().strip()

    if email in _users_db:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Пользователь с таким email уже существует.",
        )

    user_id = str(uuid.uuid4())
    hashed = _hash_password(body.password)
    _users_db[email] = {
        "id": user_id,
        "name": body.name,
        "email": email,
        "hashed_password": hashed,
        "saved_count": 0,
        "search_count": 0,
        "compare_count": 0,
    }

    token = _create_token(email)
    user_public = {k: v for k, v in _users_db[email].items() if k != "hashed_password"}

    return AuthResponse(access_token=token, user=user_public)


@app.post(
    "/api/v1/auth/login",
    response_model=AuthResponse,
    summary="Вход",
    description="Аутентификация по email и паролю. Возвращает JWT-токен.",
    tags=["auth"],
)
async def login(body: UserLoginRequest):
    email = body.email.lower().strip()
    user = _users_db.get(email)

    if not user or not _verify_password(body.password, user["hashed_password"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Неверный email или пароль.",
        )

    # Инкрементируем счётчик поисков при каждом входе
    user["search_count"] = user.get("search_count", 0)

    token = _create_token(email)
    user_public = {k: v for k, v in user.items() if k != "hashed_password"}

    return AuthResponse(access_token=token, user=user_public)


@app.get(
    "/api/v1/auth/me",
    response_model=UserProfileResponse,
    summary="Профиль пользователя",
    description="Возвращает данные текущего авторизованного пользователя по JWT-токену.",
    tags=["auth"],
)
async def get_me(credentials: HTTPAuthorizationCredentials = Depends(_security)):
    if not credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Токен авторизации не предоставлен.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    email = _get_email_from_token(credentials.credentials)
    if not email:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Недействительный или просроченный токен.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = _users_db.get(email)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Пользователь не найден.",
        )

    return UserProfileResponse(
        id=user["id"],
        name=user["name"],
        email=user["email"],
        saved_count=user.get("saved_count", 0),
        search_count=user.get("search_count", 0),
        compare_count=user.get("compare_count", 0),
    )


@app.post(
    "/api/v1/auth/increment-search",
    summary="Инкремент счётчика поисков",
    tags=["auth"],
    include_in_schema=False,
)
async def increment_search(credentials: HTTPAuthorizationCredentials = Depends(_security)):
    """Вызывается при каждом поиске для обновления статистики."""
    if not credentials:
        return {"ok": False}
    email = _get_email_from_token(credentials.credentials)
    if email and email in _users_db:
        _users_db[email]["search_count"] = _users_db[email].get("search_count", 0) + 1
    return {"ok": True}
